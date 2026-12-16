from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "app.py")
ALERTS = [f"ALR-1214-{i:02d}" for i in range(1, 13)]


@pytest.mark.parametrize("page", ["Alerts", "Decisions", "Audit trail"])
def test_pages_render(page):
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["page"] = page
    at.run()
    assert not at.exception, at.exception


@pytest.mark.parametrize("alert", ALERTS)
def test_investigate_every_alert(alert):
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["page"] = "Investigate"
    at.session_state["inv_alert"] = alert
    at.run()
    assert not at.exception, at.exception


def test_draft_then_decide_in_ui():
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["page"] = "Investigate"
    at.session_state["inv_alert"] = "ALR-1214-12"
    at.run()
    next(b for b in at.button if b.label.startswith("Draft and submit")).click().run()
    assert not at.exception
    at.session_state["page"] = "Decisions"
    at.run()
    at.text_input(key="reviewer").input("Test Reviewer").run()
    at.radio[0].set_value("request_info").run()
    at.text_area[0].input("Ask the adviser for the model portfolio list.").run()
    next(b for b in at.button if b.label == "Record decision").click().run()
    assert not at.exception
    assert any("Information requested" in s.value for s in at.success)


def test_chat_with_scripted_claude(monkeypatch):
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["page"] = "Ask the analyst"
    at.session_state["pending_question"] = "Investigate ALR-1214-07"
    import surv.agent
    from tests.fake_claude import FakeClient
    monkeypatch.setattr(surv.agent, "make_client", lambda: FakeClient())
    at.run()
    assert not at.exception, at.exception
    transcript = at.session_state["transcript"]
    assert transcript[-1]["role"] == "assistant" and len(transcript[-1]["tools"]) == 4
