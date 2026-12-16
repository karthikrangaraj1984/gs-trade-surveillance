"""Command line for the trade surveillance agent.

    python -m surv.cli alerts                       # today's alerts
    python -m surv.cli show-alert ALR-1214-07       # metrics for one alert
    python -m surv.cli timeline ALR-1214-01         # order timeline around the alert
    python -m surv.cli draft ALR-1214-07            # draft a review from the rules engine only (no Claude)
    python -m surv.cli cases --status pending_review
    python -m surv.cli show CASE-1214-07-1          # print an alert review
    python -m surv.cli decide CASE-1214-07-1 escalate --reviewer "J. Smith" --rationale "Staff trade ahead of client"
    python -m surv.cli audit
    python -m surv.cli reset                        # delete all reviews and the audit trail
"""
from __future__ import annotations

import argparse
import json
import sys

from . import cases, config
from .investigate import get_alert, get_order_timeline
from .tools import list_alerts


def _print_table(rows: list[dict], cols: list[str]):
    if not rows:
        print("(none)")
        return
    widths = {c: max(len(c), *(len(str(r.get(c) if r.get(c) is not None else "")) for r in rows)) for c in cols}
    print("  ".join(c.ljust(widths[c]) for c in cols))
    print("  ".join("-" * widths[c] for c in cols))
    for r in rows:
        print("  ".join(str(r.get(c) if r.get(c) is not None else "").ljust(widths[c]) for c in cols))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Trade surveillance agent (synthetic data)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create the case database")
    p = sub.add_parser("alerts"); p.add_argument("--rule"); p.add_argument("--priority")
    p = sub.add_parser("show-alert"); p.add_argument("alert_id")
    p = sub.add_parser("timeline"); p.add_argument("alert_id"); p.add_argument("--start"); p.add_argument("--end")
    p = sub.add_parser("draft"); p.add_argument("alert_id"); p.add_argument("--submit", action="store_true")
    p = sub.add_parser("cases"); p.add_argument("--status")
    p = sub.add_parser("show"); p.add_argument("case_id")
    p = sub.add_parser("decide")
    p.add_argument("case_id"); p.add_argument("decision", choices=sorted(cases.DECISIONS))
    p.add_argument("--reviewer", required=True); p.add_argument("--rationale", required=True)
    p = sub.add_parser("audit"); p.add_argument("--case")
    sub.add_parser("reset")
    a = ap.parse_args(argv)
    conn = cases.connect()
    try:
        if a.cmd == "init":
            print(f"Case database ready at {config.DB_PATH}. Trade date {config.TRADE_DATE}, review date {config.REVIEW_DATE}.")
        elif a.cmd == "alerts":
            rows = list_alerts(a.rule, a.priority, conn=conn)["alerts"]
            for r in rows:
                r["accounts"] = ", ".join(r["accounts"])
            _print_table(rows, ["alert_id", "rule", "symbol", "accounts", "priority", "score", "case_status"])
        elif a.cmd == "show-alert":
            al = get_alert(a.alert_id)
            print(f"{al['alert_id']} {al['rule_name']} {al['symbol']} · {al['priority']} ({al['score']}/100)")
            print(al["headline"])
            print(f"Rule: {al['rule_definition']}\n")
            for k, v in al["metrics"].items():
                print(f"  {k:<40} {json.dumps(v) if isinstance(v, (dict, list)) else v}")
        elif a.cmd == "timeline":
            t = get_order_timeline(a.alert_id, start=a.start, end=a.end)
            print(f"{t['symbol']} {', '.join(t['accounts'])} {t['window'][0]}-{t['window'][1]} ET "
                  f"({t['event_count']} events{', first 80 shown' if t['truncated'] else ''})")
            _print_table(t["events"], ["time", "event", "account", "order_id", "side", "qty", "limit", "fill_qty",
                                       "fill_price", "bid", "ask", "life_s"])
        elif a.cmd == "draft":
            al = get_alert(a.alert_id)
            rec = {"High": "escalate", "Medium": "request_info", "Low": "close"}[al["priority"]]
            summary = (f"Rules-engine draft without an analyst narrative. {al['headline']}. "
                       f"Priority {al['priority']} ({al['score']}/100).")
            out = cases.draft_alert_report(a.alert_id, summary, rec, created_by="cli", conn=conn)
            print(f"Drafted {out['case_id']} (recommendation {rec}).")
            if a.submit:
                cases.submit_for_review(out["case_id"], actor="cli", conn=conn)
                print("Submitted for review.")
        elif a.cmd == "cases":
            _print_table(cases.list_cases(a.status, conn=conn),
                         ["case_id", "alert_id", "rule", "symbol", "status", "recommendation", "created_by", "created_at"])
        elif a.cmd == "show":
            print(cases.get_case(a.case_id, conn=conn)["markdown"])
        elif a.cmd == "decide":
            out = cases.record_decision(a.case_id, a.decision, a.reviewer, a.rationale, conn=conn)
            print(f"{out['case_id']} is now {out['status']} (by {out['decided_by']}). {out.get('message', '')}".strip())
        elif a.cmd == "audit":
            _print_table(cases.audit_trail(a.case, conn=conn),
                         ["ts", "case_id", "actor", "actor_type", "action", "from_status", "to_status", "note"])
        elif a.cmd == "reset":
            conn.executescript("DELETE FROM cases; DELETE FROM events;")
            print("All alert reviews and audit events deleted.")
    except (LookupError, ValueError, PermissionError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
