"""The tool surface shared by the Claude agent, the MCP server and the web app. Each function returns plain
JSON-ready data. There is deliberately no tool that closes, escalates or reports an alert: that is a human step."""
from __future__ import annotations

from . import cases, config
from .investigate import (get_account_profile, get_alert, get_client_orders, get_market_data, get_news,
                          get_order_timeline, get_trading_history)
from .rules import alerts as _alerts


def list_alerts(rule: str | None = None, priority: str | None = None, conn=None) -> dict:
    """Today's alerts with priority, accounts and the latest review status of each."""
    latest = {}
    for c in reversed(cases.list_cases(conn=conn)):
        latest[c["alert_id"]] = c
    rows = []
    for a in _alerts():
        if rule and a["rule"] != rule.strip().upper():
            continue
        if priority and a["priority"].lower() != priority.strip().lower():
            continue
        c = latest.get(a["alert_id"])
        rows.append({"alert_id": a["alert_id"], "rule": a["rule_name"], "symbol": a["symbol"],
                     "accounts": a["accounts"], "priority": a["priority"], "score": a["score"],
                     "headline": a["headline"], "case_id": c["case_id"] if c else None,
                     "case_status": c["status"] if c else "not started"})
    return {"trade_date": config.TRADE_DATE.isoformat(), "review_date": config.REVIEW_DATE.isoformat(),
            "count": len(rows), "alerts": rows, "note": "All data is synthetic."}


def draft_alert_report(alert_id: str, summary: str, recommendation: str, key_evidence: list[str] | None = None,
                       mitigating_factors: list[str] | None = None, open_items: list[str] | None = None,
                       conn=None) -> dict:
    return cases.draft_alert_report(alert_id, summary, recommendation, key_evidence, mitigating_factors,
                                    open_items, conn=conn)


def submit_for_review(case_id: str, note: str = "", conn=None) -> dict:
    return cases.submit_for_review(case_id, note=note, conn=conn)


def get_case(case_id: str, conn=None) -> dict:
    return cases.get_case(case_id, conn=conn)


def list_cases(status: str | None = None, conn=None) -> dict:
    return {"cases": cases.list_cases(status, conn=conn)}


# name -> (function, needs a database connection)
REGISTRY = {
    "list_alerts": (list_alerts, True),
    "get_alert": (get_alert, False),
    "get_order_timeline": (get_order_timeline, False),
    "get_market_data": (get_market_data, False),
    "get_account_profile": (get_account_profile, False),
    "get_trading_history": (get_trading_history, False),
    "get_news": (get_news, False),
    "get_client_orders": (get_client_orders, False),
    "draft_alert_report": (draft_alert_report, True),
    "submit_for_review": (submit_for_review, True),
    "get_case": (get_case, True),
    "list_cases": (list_cases, True),
}
