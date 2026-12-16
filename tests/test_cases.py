import pytest

from surv import cases


def _submit(conn, alert="ALR-1214-07", rec="escalate"):
    out = cases.draft_alert_report(alert, "summary", rec, ["evidence"], conn=conn)
    cases.submit_for_review(out["case_id"], conn=conn)
    return out["case_id"]


def test_agent_and_involved_trader_cannot_decide(conn):
    cid = _submit(conn)
    with pytest.raises(PermissionError):
        cases.record_decision(cid, "escalate", cases.AGENT_ACTOR, "looks bad enough", conn=conn)
    with pytest.raises(PermissionError):
        cases.record_decision(cid, "close", "Ryan Kessler", "nothing to see here", conn=conn)
    with pytest.raises(ValueError):
        cases.record_decision(cid, "escalate", "A. Reviewer", "short", conn=conn)


def test_report_needs_two_people(conn):
    cid = _submit(conn)
    assert cases.record_decision(cid, "report", "A. Reviewer", "staff trade ahead of block", conn=conn)["status"] == "pending_second_approval"
    with pytest.raises(PermissionError):
        cases.record_decision(cid, "report", "A. Reviewer", "again, same person", conn=conn)
    assert cases.record_decision(cid, "report", "B. Second", "agree, threshold met", conn=conn)["status"] == "reported"


def test_closing_against_advice_needs_two_people(conn):
    cid = _submit(conn, rec="escalate")
    assert cases.record_decision(cid, "close", "A. Reviewer", "explained by the desk", conn=conn)["status"] == "pending_second_approval"
    assert cases.record_decision(cid, "close", "B. Second", "agree with closure", conn=conn)["status"] == "closed"


def test_close_when_recommended_is_one_step(conn):
    cid = _submit(conn, alert="ALR-1214-02", rec="close")
    assert cases.record_decision(cid, "close", "A. Reviewer", "registered market maker", conn=conn)["status"] == "closed"


def test_new_draft_supersedes(conn):
    first = _submit(conn)
    second = cases.draft_alert_report("ALR-1214-07", "s2", "report", conn=conn)["case_id"]
    assert cases.get_case(first, conn=conn)["status"] == "superseded" and second.endswith("-2")
    with pytest.raises(ValueError):
        cases.draft_alert_report("ALR-1214-07", "s", "approve", conn=conn)
