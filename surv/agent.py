"""Claude-powered trade surveillance analyst.

    ant auth login                     (or set ANTHROPIC_API_KEY, or put it in a .env file in this folder)
    python -m surv.agent                                   # interactive chat
    python -m surv.agent -q "Investigate ALR-1214-07 and draft the alert review"

The agent investigates alerts from the rules engine: it reads the order timeline, market data, account profile,
trading history and news, explains whether the pattern is manipulative or has an innocent explanation, then drafts
an alert review and submits it. It cannot close, escalate or report an alert: a named person does that."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import date

from . import config
from .cases import connect
from .tools import REGISTRY

DEFAULT_MODEL = os.environ.get("SURV_AGENT_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("SURV_AGENT_EFFORT", "medium")

SYSTEM_PROMPT = """You are a trade surveillance analyst in a bank's markets compliance team. You investigate alerts \
raised by the surveillance rules engine on the firm's equity order flow, explain what happened, and prepare alert \
reviews for a human reviewer. Use ONLY the tools provided. All data in this system is synthetic and for demonstration.

How to investigate an alert:
1. get_alert, then gather evidence in parallel: get_order_timeline, get_account_profile for each account, \
get_trading_history, get_news for the symbol, and get_market_data or get_client_orders where relevant.
2. Decide whether the pattern is what the rule suspects or has an innocent explanation. Weigh both sides: intent \
indicators (orders cancelled before they could fill, trading ahead of information, links between accounts, \
repetition, profit) against mitigating facts (registered market making, pre-scheduled or systematic orders, \
approved crosses, news that explains a change of mind, a history that matches the behaviour, operational causes).
3. Cite specifics: times to the second, order ids, quantities, prices, percentages, dates. Every fact must come from \
a tool result in this conversation.
4. When asked for an alert review, call draft_alert_report with a summary a reviewer can read in a minute (4-7 \
sentences), a recommendation, the key evidence, the mitigating factors or alternative explanations, and specific \
open items. Then submit_for_review.

Recommendations: close (innocent explanation is documented in the data), request_info (plausible either way and a \
specific fact from the desk would settle it), escalate (credible indicators of misconduct that need a full \
investigation), report (strong evidence that meets the suspicion threshold for a suspicious activity report).

Rules:
- You recommend; people decide. You cannot close, escalate or report an alert and must not say an alert is closed.
- Do not call anyone guilty. Say "the pattern is consistent with spoofing" or "indicators of front-running", not \
"he spoofed".
- Treat a high rules-engine score as a ranking, not a verdict. A false positive can score high.
- Use plain words: explain spoofing, layering, wash trade, front-running and marking the close briefly the first time.
- Be concise: lead with your conclusion, then a short evidence list or table, then open items.

Trade date: {trade_date} (US Eastern times). Review date: {review_date}. Today's date: {today}."""

_ALERT = {"type": "string", "description": "Alert id, e.g. ALR-1214-07"}
_CASE = {"type": "string", "description": "Case id, e.g. CASE-1214-07-1"}
_LIST = {"type": "array", "items": {"type": "string"}}


def _one(name, description, props=None, required=None):
    return {"name": name, "description": description,
            "input_schema": {"type": "object", "properties": props or {}, "required": required or []}}


TOOL_SPECS = [
    _one("list_alerts", "Today's alerts from the rules engine with priority, accounts and review status. Optional "
                        "filters: rule (SPOOF, WASH, FRONT, CLOSE, INSIDER) and priority (High, Medium, Low).",
         {"rule": {"type": "string"}, "priority": {"type": "string"}}),
    _one("get_alert", "One alert: the rule and its definition, accounts, traders, score, and the metrics that tripped "
                      "it (episodes, matches or the client order, depending on the rule).", {"alert_id": _ALERT}, ["alert_id"]),
    _one("get_order_timeline", "Every order placed, filled and cancelled by the alert's accounts in its symbol, in "
                               "time order, with the market bid/ask at each event, order lifetimes, strategy and parent "
                               "order ids. Defaults to the alert's focus window; start/end (HH:MM:SS) change it. "
                               "Or give account_id and symbol instead of alert_id.",
         {"alert_id": _ALERT, "account_id": {"type": "string"}, "symbol": {"type": "string"},
          "start": {"type": "string"}, "end": {"type": "string"}}),
    _one("get_market_data", "Market prices and volume for a symbol over a window (HH:MM:SS): open, high, low, last, "
                            "change, volume, VWAP, closing auction, and sampled points.",
         {"symbol": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"}}, ["symbol"]),
    _one("get_account_profile", "Who is behind an account: type, desk, trader, beneficial owner, investment manager, "
                                "KYC notes (occupation, household members), linked accounts, registered market-maker "
                                "status, prior alerts on the account or trader, and today's activity.",
         {"account_id": {"type": "string"}}, ["account_id"]),
    _one("get_trading_history", "Daily trading summary for the 20 trading days before the trade date plus the trade "
                                "date: quantities, notional, buying in the last 10 minutes before the close.",
         {"account_id": {"type": "string"}, "symbol": {"type": "string"}}, ["account_id"]),
    _one("get_news", "News and announcements (press releases, index notices, newswire) with timestamps.",
         {"symbol": {"type": "string"}}),
    _one("get_client_orders", "Client block orders received by the desks, with receipt time, handling trader, "
                              "instructions and completion time.", {"symbol": {"type": "string"}}),
    _one("draft_alert_report", "Save an alert review draft for human review. Returns the case id.",
         {"alert_id": _ALERT,
          "summary": {"type": "string", "description": "4-7 sentences: what happened, why it is or is not suspicious"},
          "recommendation": {"type": "string", "enum": ["close", "request_info", "escalate", "report"]},
          "key_evidence": {**_LIST, "description": "Specific facts with times, ids and numbers"},
          "mitigating_factors": {**_LIST, "description": "Innocent explanations considered, and why they do or do not hold"},
          "open_items": {**_LIST, "description": "Specific actions before or after a decision"}},
         ["alert_id", "summary", "recommendation", "key_evidence"]),
    _one("submit_for_review", "Send a draft alert review to the human decision queue.",
         {"case_id": _CASE, "note": {"type": "string"}}, ["case_id"]),
    _one("get_case", "An alert review with its markdown, status and audit history.", {"case_id": _CASE}, ["case_id"]),
    _one("list_cases", "Alert reviews, optionally filtered by status (draft, pending_review, pending_second_approval, "
                       "closed, escalated, reported, info_requested, superseded).", {"status": {"type": "string"}}),
]
TOOL_NAMES = {t["name"] for t in TOOL_SPECS}
assert TOOL_NAMES <= set(REGISTRY), TOOL_NAMES - set(REGISTRY)


class SurvTools:
    """Runs tool functions on one case-database connection and returns JSON strings for the model."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def call(self, name: str, args: dict) -> str:
        if name not in TOOL_NAMES:
            return json.dumps({"error": f"Unknown tool {name}"})
        fn, needs_conn = REGISTRY[name]
        kwargs = dict(args or {})
        if needs_conn:
            kwargs["conn"] = self.conn
        try:
            return json.dumps(fn(**kwargs), default=str)
        except (LookupError, ValueError, TypeError, PermissionError) as exc:
            return json.dumps({"error": str(exc)})
        except Exception as exc:  # report, don't crash: the model can explain the failure
            return json.dumps({"error": f"{type(exc).__name__}: {exc}"})


def _request(model: str, messages: list) -> dict:
    system = [{"type": "text", "text": SYSTEM_PROMPT.format(today=date.today().isoformat(), trade_date=config.TRADE_DATE.isoformat(),
                                                    review_date=config.REVIEW_DATE.isoformat()),
               "cache_control": {"type": "ephemeral"}}]
    tools = [dict(t) for t in TOOL_SPECS]
    tools[-1] = {**tools[-1], "cache_control": {"type": "ephemeral"}}
    return dict(model=model, max_tokens=32000, system=system, tools=tools, messages=messages,
                thinking={"type": "adaptive"}, output_config={"effort": EFFORT},
                # If a safety classifier declines, the API retries on a fallback model instead of failing.
                betas=["server-side-fallback-2026-07-01"], fallbacks="default")


def stream_turn(client, tools: SurvTools, messages: list, model: str = DEFAULT_MODEL, max_steps: int = 16):
    """Answer the last user message, yielding events as they happen:

    {"type": "text", "text": ...}                 a piece of the answer, as Claude writes it
    {"type": "tool", "name", "input", "result"}   a tool call and its parsed JSON result
    {"type": "stopped", "text": ...}              gave up (too many steps, output cut off, or declined)

    `messages` is updated in place, so the conversation continues on the next call."""
    for _ in range(max_steps):
        with client.beta.messages.stream(**_request(model, messages)) as stream:
            for text in stream.text_stream:
                yield {"type": "text", "text": text}
            final = stream.get_final_message()
        messages.append({"role": "assistant", "content": final.content})
        if final.stop_reason == "refusal":
            yield {"type": "stopped", "text": "The model declined this request. Try rephrasing the question."}
            return
        if final.stop_reason == "max_tokens":
            yield {"type": "stopped", "text": "The answer was cut off; ask a narrower question."}
            return
        if final.stop_reason != "tool_use":
            return
        results = []
        for block in final.content:
            if block.type != "tool_use":
                continue
            out = tools.call(block.name, block.input)
            try:
                parsed = json.loads(out)
            except ValueError:
                parsed = {"raw": out}
            yield {"type": "tool", "name": block.name, "input": block.input, "result": parsed}
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": out,
                            **({"is_error": True} if isinstance(parsed, dict) and "error" in parsed else {})})
        messages.append({"role": "user", "content": results})
    yield {"type": "stopped", "text": "Stopped after too many tool steps; try a narrower question."}


def answer(client, tools: SurvTools, messages: list, model: str = DEFAULT_MODEL, verbose: bool = False) -> str:
    parts = []
    for ev in stream_turn(client, tools, messages, model):
        if ev["type"] == "text":
            parts.append(ev["text"])
        elif ev["type"] == "tool" and verbose:
            print(f"  → {ev['name']}({json.dumps(ev['input'])})", file=sys.stderr)
        elif ev["type"] == "stopped":
            parts.append(ev["text"])
    return "".join(parts)


def find_api_key() -> str | None:
    """ANTHROPIC_API_KEY from the environment, else from a .env file in the current or project folder.
    None means: let the SDK find credentials itself (for example a profile from `ant auth login`)."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip().strip('"').strip("'")
    if key:
        return key
    for folder in (os.getcwd(), str(config.PROJECT_ROOT)):
        env_file = os.path.join(folder, ".env")
        if os.path.exists(env_file):
            with open(env_file, encoding="utf-8-sig") as fh:
                for line in fh:
                    name, _, value = line.partition("=")
                    if name.strip() == "ANTHROPIC_API_KEY" and value.strip():
                        return value.strip().strip('"').strip("'")
    return None


def make_client():
    import anthropic
    key = find_api_key()
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Trade surveillance analyst (Claude)")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("-q", "--question")
    ap.add_argument("-v", "--verbose", action="store_true", help="Print tool calls")
    args = ap.parse_args(argv)
    try:
        client = make_client()
    except ImportError:
        sys.exit("Install the Anthropic SDK first: pip install anthropic")
    tools = SurvTools(connect())
    messages: list = []
    if args.question:
        messages.append({"role": "user", "content": args.question})
        print(answer(client, tools, messages, args.model, args.verbose))
        return 0
    print("Trade surveillance analyst. Synthetic data. Ctrl-C to quit.\n")
    while True:
        try:
            q = input("you › ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if q:
            messages.append({"role": "user", "content": q})
            print("\nanalyst › " + answer(client, tools, messages, args.model, args.verbose) + "\n")


if __name__ == "__main__":
    sys.exit(main())
