"""Alert reviews and the human decision workflow, stored in SQLite with a full audit trail.

    draft ──submit──▶ pending_review ──close────────▶ closed (no further action)
                           │      ──escalate─────▶ escalated (to compliance investigations)
                           │      ──request_info─▶ info_requested (from the desk supervisor)
                           │      ──report───────▶ pending_second_approval ──report (2nd person)──▶ reported
                           │
                           └─ closing an alert the analyst recommended escalating or reporting also needs a
                              second person: pending_second_approval ──close (2nd person)──▶ closed

The agent can draft and submit an alert review. Only a named person can record a decision: the agent has no tool
for it, `record_decision` refuses the agent's identity, and a trader named in the alert cannot review it."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from . import config
from .data import account
from .investigate import get_alert

AGENT_ACTOR = "surveillance-agent"
DECISIONS = {"close", "escalate", "report", "request_info"}
RECOMMENDATIONS = DECISIONS
DECISION_LABEL = {"close": "Close: no further action", "escalate": "Escalate to compliance investigations",
                  "report": "Report: file a suspicious activity report (SAR/STOR)",
                  "request_info": "Request information from the desk supervisor"}
OPEN = ("draft", "pending_review", "pending_second_approval")
FINAL = {"close": "closed", "escalate": "escalated", "report": "reported", "request_info": "info_requested"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
  case_id TEXT PRIMARY KEY, alert_id TEXT NOT NULL, version INTEGER NOT NULL, created_at TEXT NOT NULL,
  created_by TEXT NOT NULL, status TEXT NOT NULL, rule TEXT, symbol TEXT, priority TEXT, score INTEGER,
  recommendation TEXT, summary TEXT, key_evidence TEXT, mitigating_factors TEXT, open_items TEXT, markdown TEXT,
  pending_decision TEXT, involved_traders TEXT);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT NOT NULL, ts TEXT NOT NULL, actor TEXT NOT NULL,
  actor_type TEXT NOT NULL, action TEXT NOT NULL, from_status TEXT, to_status TEXT, note TEXT);
"""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def connect(path=None) -> sqlite3.Connection:
    path = path or config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _log(conn, case_id, actor, action, frm, to, note="", actor_type=None):
    conn.execute("INSERT INTO events (case_id, ts, actor, actor_type, action, from_status, to_status, note) "
                 "VALUES (?,?,?,?,?,?,?,?)", (case_id, _now(), actor,
                                              actor_type or ("agent" if actor == AGENT_ACTOR else "human"),
                                              action, frm, to, note))


def _row(conn, case_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM cases WHERE case_id = ?", ((case_id or "").strip().upper(),)).fetchone()
    if row is None:
        raise LookupError(f"No case {case_id}")
    return row


def _fmt(v) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:,.2f}"
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, dict):
        return "; ".join(f"{k}: {_fmt(x)}" for k, x in v.items()) or "none"
    if isinstance(v, list):
        if v and isinstance(v[0], dict):
            return "; ".join(", ".join(f"{k} {x}" for k, x in d.items()) for d in v)
        return ", ".join(str(x) for x in v) or "none"
    return str(v) if v not in (None, "") else "n/a"


def render_report(alert: dict, summary: str, recommendation: str, evidence: list[str], mitigating: list[str],
                  open_items: list[str], case_id: str, created_by: str) -> str:
    out = [f"# Alert review {case_id}", "",
           f"**Alert:** {alert['alert_id']} · {alert['rule_name']} · {alert['symbol']}  ",
           f"**Accounts:** {', '.join(alert['accounts'])} · **Traders:** {', '.join(alert['traders']) or 'none'}  ",
           f"**Trade date:** {config.TRADE_DATE:%d %b %Y} · **Review date:** {config.REVIEW_DATE:%d %b %Y} · "
           f"**Rules-engine priority:** {alert['priority']} ({alert['score']}/100)  ",
           f"**Prepared by:** {created_by} · **Status at drafting:** draft, for human review", "",
           "> Synthetic data for a demonstration. Not a real account, trader or regulatory filing.", "",
           "## Summary", "", summary.strip() or "_No analyst summary provided._", "",
           "## Recommendation", "", f"**{DECISION_LABEL.get(recommendation, recommendation)}**", "",
           "## Evidence", ""]
    out += [f"- {x}" for x in evidence] or ["- None given."]
    out += ["", "## Mitigating factors and alternative explanations", ""]
    out += [f"- {x}" for x in mitigating] or ["- None identified."]
    out += ["", "## What the rule saw", "", f"_{alert['rule_definition']}_", "", f"{alert['headline']}.", "",
            "| Metric | Value |", "|---|---|"]
    out += [f"| {k.replace('_', ' ')} | {_fmt(v)} |" for k, v in alert["metrics"].items()]
    out += ["", "## Accounts", ""]
    for a in alert["accounts"]:
        p = account(a)
        out.append(f"- **{a}** {p['name']} ({p['type'].replace('_', ' ')}, {p['desk']}). {p['notes']}")
    out += ["", "## Open items", ""]
    out += [f"- [ ] {x}" for x in open_items] or ["- None."]
    out += ["", "## Decision", "",
            "To be recorded by a named reviewer in the decision queue, with a written rationale. A trader named in the "
            "alert cannot review it. Filing a report needs two different reviewers, and so does closing an alert "
            "that the analyst recommended escalating or reporting."]
    return "\n".join(out)


# ── Workflow ──────────────────────────────────────────────────────────────────────────────────────────────────

def draft_alert_report(alert_id: str, summary: str, recommendation: str, key_evidence: list[str] | None = None,
                       mitigating_factors: list[str] | None = None, open_items: list[str] | None = None,
                       created_by: str = AGENT_ACTOR, conn=None) -> dict:
    """Save an alert review as a draft. An open review of the same alert is marked superseded."""
    conn = conn or connect()
    rec = (recommendation or "").strip().lower().replace(" ", "_")
    if rec not in RECOMMENDATIONS:
        raise ValueError(f"recommendation must be one of {sorted(RECOMMENDATIONS)}")
    alert = get_alert(alert_id)
    clean = lambda xs: [x.strip() for x in (xs or []) if x and x.strip()]
    evidence, mitigating, items = clean(key_evidence), clean(mitigating_factors), clean(open_items)
    version = conn.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM cases WHERE alert_id = ?",
                           (alert["alert_id"],)).fetchone()[0]
    case_id = f"CASE-{alert['alert_id'][4:]}-{version}"
    md = render_report(alert, summary, rec, evidence, mitigating, items, case_id, created_by)
    for old in conn.execute("SELECT case_id, status FROM cases WHERE alert_id = ? AND status IN (?,?,?)",
                            (alert["alert_id"], *OPEN)).fetchall():
        conn.execute("UPDATE cases SET status = 'superseded' WHERE case_id = ?", (old["case_id"],))
        _log(conn, old["case_id"], created_by, "superseded", old["status"], "superseded", f"Replaced by {case_id}")
    involved = alert["traders"]
    conn.execute("INSERT INTO cases VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (case_id, alert["alert_id"], version, _now(), created_by, "draft", alert["rule"], alert["symbol"],
                  alert["priority"], alert["score"], rec, summary, json.dumps(evidence), json.dumps(mitigating),
                  json.dumps(items), md, None, json.dumps(involved)))
    _log(conn, case_id, created_by, "drafted", None, "draft", f"Recommendation: {rec}")
    conn.commit()
    return {"case_id": case_id, "status": "draft", "alert_id": alert["alert_id"], "recommendation": rec,
            "next_step": "Call submit_for_review to send it to the human decision queue."}


def submit_for_review(case_id: str, actor: str = AGENT_ACTOR, note: str = "", conn=None) -> dict:
    conn = conn or connect()
    row = _row(conn, case_id)
    if row["status"] != "draft":
        raise ValueError(f"{row['case_id']} is {row['status']}; only a draft can be submitted")
    conn.execute("UPDATE cases SET status = 'pending_review' WHERE case_id = ?", (row["case_id"],))
    _log(conn, row["case_id"], actor, "submitted", "draft", "pending_review", note)
    conn.commit()
    return {"case_id": row["case_id"], "status": "pending_review",
            "message": "Submitted. A named reviewer must now close, escalate, report or request information."}


def record_decision(case_id: str, decision: str, reviewer: str, rationale: str, conn=None) -> dict:
    """A person's decision. Enforces: a named reviewer who is not the agent and not a trader in the alert, a written
    rationale, two different people to file a report, and two to close against the analyst's advice."""
    conn = conn or connect()
    row = _row(conn, case_id)
    decision = (decision or "").strip().lower()
    reviewer, rationale = (reviewer or "").strip(), (rationale or "").strip()
    if decision not in DECISIONS:
        raise ValueError(f"Decision must be one of {sorted(DECISIONS)}")
    if not reviewer or reviewer.lower() == AGENT_ACTOR:
        raise PermissionError("A decision must be recorded by a named person, not the agent")
    for t in json.loads(row["involved_traders"] or "[]"):
        name = t.split(" (")[0]
        if reviewer.lower() in (name.lower(), t.lower()) or reviewer.lower() == t.split("(")[-1].rstrip(")").lower():
            raise PermissionError(f"{reviewer} is named in this alert and cannot review it (conflict of interest)")
    if len(rationale) < 10:
        raise ValueError("Give a rationale of at least 10 characters")
    status = row["status"]
    if status not in ("pending_review", "pending_second_approval"):
        raise ValueError(f"{row['case_id']} is {status}; decisions can only be made on cases pending review")
    needs_two = decision == "report" or (decision == "close" and row["recommendation"] in ("escalate", "report"))
    pending = None
    if needs_two:
        if status == "pending_second_approval" and row["pending_decision"] == decision:
            first = conn.execute("SELECT actor FROM events WHERE case_id = ? AND action = ? ORDER BY id DESC LIMIT 1",
                                 (row["case_id"], decision)).fetchone()
            if first and first["actor"].strip().lower() == reviewer.lower():
                raise PermissionError("This decision needs a second reviewer who is not the first reviewer")
            new = FINAL[decision]
        else:
            new, pending = "pending_second_approval", decision
    else:
        new = FINAL[decision]
    conn.execute("UPDATE cases SET status = ?, pending_decision = ? WHERE case_id = ?", (new, pending, row["case_id"]))
    _log(conn, row["case_id"], reviewer, decision, status, new, rationale)
    conn.commit()
    out = {"case_id": row["case_id"], "status": new, "decided_by": reviewer}
    if pending:
        out["message"] = f"First approval to {decision} recorded. A different reviewer must confirm it."
    return out


def get_case(case_id: str, conn=None) -> dict:
    conn = conn or connect()
    row = _row(conn, case_id)
    out = {k: row[k] for k in row.keys()}
    for k in ("key_evidence", "mitigating_factors", "open_items", "involved_traders"):
        out[k] = json.loads(row[k] or "[]")
    out["history"] = audit_trail(row["case_id"], conn=conn)
    return out


def list_cases(status: str | None = None, conn=None) -> list[dict]:
    conn = conn or connect()
    q, args = ("SELECT case_id, alert_id, version, created_at, created_by, status, rule, symbol, priority, score, "
               "recommendation, pending_decision FROM cases"), []
    if status:
        q += " WHERE status = ?"
        args.append(status)
    return [dict(r) for r in conn.execute(q + " ORDER BY created_at DESC, case_id DESC", args)]


def audit_trail(case_id: str | None = None, conn=None) -> list[dict]:
    conn = conn or connect()
    if case_id:
        rows = conn.execute("SELECT * FROM events WHERE case_id = ? ORDER BY id", (case_id.strip().upper(),))
    else:
        rows = conn.execute("SELECT * FROM events ORDER BY id DESC")
    return [dict(r) for r in rows]
