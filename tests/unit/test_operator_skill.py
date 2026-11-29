"""Check the shipped operator skill against two turns from a single export."""
import json
from pathlib import Path
import subprocess
import sys

from agent_eval_flow import EvaluationResult


SCRIPT = Path(__file__).resolve().parents[2] / "skills/agent-eval-flow/scripts/grade_session.py"


def event(turn_id, kind, **fields):
    return {"type": "event_msg", "payload": {"type": kind, "turn_id": turn_id, **fields}}


def test_grade_selected_delivery_and_keep_the_evidence(tmp_path):
    source = tmp_path / "session.jsonl"
    events = []
    for turn, answer in (("first", True), ("second", 1)):
        events.append(event(turn, "item_completed", item={"type": "UserMessage", "content": [
            {"type": "text", "text": "Return the bid count of one as a JSON number in field count."}]}))
        events.append(event(turn, "task_complete", last_agent_message=json.dumps({"count": answer})))
    source.write_text("\n".join(map(json.dumps, events)), encoding="utf-8")
    reference = tmp_path / "expected.json"
    reference.write_text('{"count":1}', encoding="utf-8")

    for name, turn, has_reference, decision, locator in (
        ("wrong-type", "first", True, "fail", "line:2"),
        ("correct", "second", True, "pass", "line:4"),
        ("no-key", "second", False, "unknown", "line:4"),
    ):
        out = tmp_path / name
        args = [sys.executable, str(SCRIPT), "--session", str(source), "--turn-id", turn, "--output", str(out)]
        if has_reference:
            args.extend(["--expected", str(reference)])
        receipt = json.loads(subprocess.check_output(args, text=True))
        assert receipt["decision"] == decision
        assert receipt["new_agent_invocations"] == 0
        result = EvaluationResult.load(out / "result")
        quality, = (row for row in result.measurements if row.metric == "required_fields")
        assert locator in {ref.locator for ref in quality.evidence}
        assert (out / "report.html").is_file()
