"""A scripted stand-in for the Anthropic client, so the agent loop and chat page run without an API key."""
from types import SimpleNamespace as NS


class _Stream:
    def __init__(self, msg):
        self.msg = msg
        self.text_stream = [b.text for b in msg.content if b.type == "text"]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.msg


class FakeClient:
    """Investigates ALR-1214-07: pulls evidence, drafts a review, submits it, then answers in text."""

    SCRIPT = [
        [NS(type="text", text="Looking at the timeline. "),
         NS(type="tool_use", id="t1", name="get_alert", input={"alert_id": "ALR-1214-07"}),
         NS(type="tool_use", id="t2", name="get_account_profile", input={"account_id": "STAFF-T03"})],
        [NS(type="tool_use", id="t3", name="draft_alert_report",
            input={"alert_id": "ALR-1214-07", "summary": "Staff account bought 38 s after the client block arrived.",
                   "recommendation": "escalate", "key_evidence": ["10:14:40 buy 15,000 TRLW"],
                   "open_items": ["Interview the trader"]})],
        [NS(type="tool_use", id="t4", name="submit_for_review", input={"case_id": "CASE-1214-07-1"})],
        [NS(type="text", text="CASE-1214-07-1 is with a reviewer. I recommend escalation.")],
    ]
    def __init__(self):
        self.requests = []
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kw):
        self.requests.append(kw)
        step = self.SCRIPT[(len(self.requests) - 1) % len(self.SCRIPT)]
        last = step is self.SCRIPT[-1]
        return _Stream(NS(stop_reason="end_turn" if last else "tool_use", content=step))
