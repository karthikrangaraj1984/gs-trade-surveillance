import json

from surv import agent, cases
from surv.agent import SurvTools, TOOL_SPECS, stream_turn
from tests.fake_claude import FakeClient


def test_every_tool_runs(conn):
    tools = SurvTools(conn)
    args = {"draft_alert_report": {"alert_id": "ALR-1214-01", "summary": "s", "recommendation": "escalate",
                                   "key_evidence": ["e"]},
            "submit_for_review": {"case_id": "CASE-1214-01-1"}, "get_case": {"case_id": "CASE-1214-01-1"},
            "get_market_data": {"symbol": "HXRB", "start": "09:45:00", "end": "09:50:00"},
            "get_account_profile": {"account_id": "IND-7731"}, "get_trading_history": {"account_id": "HF-2207"}}
    for spec in TOOL_SPECS:
        a = args.get(spec["name"], {"alert_id": "ALR-1214-09"} if "alert_id" in spec["input_schema"]["properties"] else {})
        out = json.loads(tools.call(spec["name"], a))
        assert not (isinstance(out, dict) and "error" in out), (spec["name"], out)
    assert "error" in json.loads(tools.call("get_alert", {"alert_id": "ALR-9999-99"}))


def test_no_decision_tool():
    names = {t["name"] for t in TOOL_SPECS}
    assert not any(w in n for n in names for w in ("close", "escalate", "decide", "decision", "approve", "report_sar"))


def test_loop_with_scripted_claude(conn):
    client, messages = FakeClient(), [{"role": "user", "content": "Investigate ALR-1214-07"}]
    events = list(stream_turn(client, SurvTools(conn), messages))
    assert [e["name"] for e in events if e["type"] == "tool"] == ["get_alert", "get_account_profile",
                                                                  "draft_alert_report", "submit_for_review"]
    assert events[-1]["type"] == "text"
    assert client.requests[0]["model"] == agent.DEFAULT_MODEL
    assert cases.get_case("CASE-1214-07-1", conn=conn)["status"] == "pending_review"
