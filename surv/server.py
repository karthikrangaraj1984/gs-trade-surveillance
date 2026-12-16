"""MCP server: the trade surveillance tools, for Claude Desktop or Claude Code.

Run:  python -m surv.server        (stdio transport)

Like the chat agent, it can draft and submit alert reviews but cannot close, escalate or report an alert. Decisions
are recorded by a named person in the web app (Decisions page) or with `python -m surv.cli decide`."""
from __future__ import annotations

import json
from typing import Optional

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from . import investigate as iv
from . import tools as t

INSTRUCTIONS = """Trade surveillance on synthetic equity order flow (trade date 14 Dec 2026, US Eastern). Alerts for
spoofing/layering, wash trades, front-running, marking the close and insider dealing; evidence tools for the order
timeline, market data, accounts, history, news and client orders; alert reviews for human decision. You can draft
and submit a review; you cannot close, escalate or report an alert."""

mcp = _Server("trade-surveillance-agent", instructions=INSTRUCTIONS)


def _j(x) -> str:
    return json.dumps(x, default=str, indent=1, ensure_ascii=False)


@mcp.tool()
def list_alerts(rule: Optional[str] = None, priority: Optional[str] = None) -> str:
    """Today's alerts with priority, accounts and review status. Filters: rule (SPOOF, WASH, FRONT, CLOSE, INSIDER), priority."""
    return _j(t.list_alerts(rule, priority))


@mcp.tool()
def get_alert(alert_id: str) -> str:
    """One alert: rule and definition, accounts, traders, score and the metrics that tripped it."""
    return _j(iv.get_alert(alert_id))


@mcp.tool()
def get_order_timeline(alert_id: Optional[str] = None, account_id: Optional[str] = None, symbol: Optional[str] = None,
                       start: Optional[str] = None, end: Optional[str] = None) -> str:
    """Orders placed, filled and cancelled by the alert's accounts, with the bid/ask at each event. start/end: HH:MM:SS."""
    return _j(iv.get_order_timeline(alert_id, account_id, symbol, start, end))


@mcp.tool()
def get_market_data(symbol: str, start: Optional[str] = None, end: Optional[str] = None) -> str:
    """Prices and volume for a symbol over a window (HH:MM:SS), with the closing auction."""
    return _j(iv.get_market_data(symbol, start, end))


@mcp.tool()
def get_account_profile(account_id: str) -> str:
    """Account owner, desk, trader, KYC notes, linked accounts, market-maker status, prior alerts, today's activity."""
    return _j(iv.get_account_profile(account_id))


@mcp.tool()
def get_trading_history(account_id: str, symbol: Optional[str] = None) -> str:
    """Daily trading summary for the 20 trading days before the trade date and the trade date."""
    return _j(iv.get_trading_history(account_id, symbol))


@mcp.tool()
def get_news(symbol: Optional[str] = None) -> str:
    """News and announcements with timestamps."""
    return _j(iv.get_news(symbol))


@mcp.tool()
def get_client_orders(symbol: Optional[str] = None) -> str:
    """Client block orders received by the desks, with receipt time and handling trader."""
    return _j(iv.get_client_orders(symbol))


@mcp.tool()
def draft_alert_report(alert_id: str, summary: str, recommendation: str, key_evidence: Optional[list[str]] = None,
                       mitigating_factors: Optional[list[str]] = None, open_items: Optional[list[str]] = None) -> str:
    """Save an alert review draft. recommendation: close, request_info, escalate or report."""
    return _j(t.draft_alert_report(alert_id, summary, recommendation, key_evidence, mitigating_factors, open_items))


@mcp.tool()
def submit_for_review(case_id: str, note: str = "") -> str:
    """Send a draft alert review to the human decision queue."""
    return _j(t.submit_for_review(case_id, note))


@mcp.tool()
def get_case(case_id: str) -> str:
    """An alert review with markdown, status and audit history."""
    return _j(t.get_case(case_id))


@mcp.tool()
def list_cases(status: Optional[str] = None) -> str:
    """Alert reviews, optionally filtered by status."""
    return _j(t.list_cases(status))


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
