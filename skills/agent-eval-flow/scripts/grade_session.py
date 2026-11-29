"""Grade one delivered JSON answer offline with Agent Eval Flow.

Input is a UTF-8 JSON object with status "completed" and messages containing
exactly one user text followed by one delivered assistant text. Each message
has exactly role and content. Alternatively, pass --turn-id for a specific
completed turn of an uncompressed Codex rollout JSONL. Provide --expected
only if the original task called for a JSON object and the private file
specifies its required top-level fields.
"""
import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from typing import NamedTuple

import agent_eval_flow as a
from agent_eval_flow.objects.values import unknown, zero_resources
from agent_eval_flow.storage.artifacts import ArtifactCache


class DuplicateField(ValueError):
    pass


def parse_json(text):
    def unique_keys(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise DuplicateField(f"Duplicate JSON field {json.dumps(key, ensure_ascii=False)}")
            obj[key] = value
        return obj

    def invalid_constant(value):
        raise ValueError(f"{value} is not a JSON number")

    return json.loads(text, parse_constant=invalid_constant, parse_float=Decimal, parse_int=Decimal,
                      object_pairs_hook=unique_keys)


class Projection(NamedTuple):
    task: str
    answer: str
    events: list[tuple[str, str, dict]]
    task_locator: str
    answer_locator: str


def read_session(raw, turn_id):
    if turn_id is not None:
        from codex_turn import read_codex_turn
        return Projection(*read_codex_turn(raw, turn_id))
    doc = parse_json(raw.decode("utf-8-sig"))
    if not isinstance(doc, dict) or set(doc) != {"status", "messages"}:
        raise ValueError("Use an export with exactly status and messages, or supply its native importer.")
    messages = doc["messages"]
    if doc["status"] != "completed" or not isinstance(messages, list) or len(messages) != 2:
        raise ValueError("Cannot grade this export: need one completed request and its delivered answer.")
    for item, role in zip(messages, ("user", "assistant")):
        if (not isinstance(item, dict) or set(item) != {"role", "content"} or item["role"] != role
                or not isinstance(item["content"], str) or not item["content"].strip()):
            raise ValueError(f"Expected a nonempty {role} message with exactly role and content.")
    events = [("exported.message", f"json:/messages/{i}", msg) for i, msg in enumerate(messages)]
    return Projection(messages[0]["content"], messages[1]["content"], events,
                      "json:/messages/0/content", "json:/messages/1/content")


class MessageImporter:
    ref = a.VersionRef(name="skill.session-import", revision="1")

    def __init__(self, cache, projection, turn_id):
        self.cache = cache
        self.projection = projection
        self.turn_id = turn_id

    def read(self, source, *, plan):
        assignment, = plan.assignments
        raw = Path(source).read_bytes()
        codex = self.turn_id is not None
        artifact = self.cache.write_bytes("session", raw, "application/x-ndjson" if codex else "application/json")
        if artifact.sha256 != assignment.unit["session_id"]:
            raise ValueError("Session changed between planning and import.")
        run_id = f"archived/{artifact.sha256}"
        if codex:
            run_id += "/" + self.turn_id
        execution_id = f"{run_id}/exchange"
        absent = unknown("No complete, attributable runtime accounting in this projection")
        resources = a.Resources(cost_usd=absent, cost_scope=("model",), input_tokens=absent,
                                output_tokens=absent, human_minutes=absent)
        execution = a.Execution(id=execution_id, slot="archive", retry_index=0, parent_id=None,
                                status="completed", started_at=None, ended_at=None,
                                effective_config=absent, resources=resources)
        events = tuple(a.Event(
            id=f"{execution_id}/{i}", execution_id=execution_id, kind=kind, at=None, fields=fields,
            source=a.EvidenceRef(artifact=artifact, locator=locator, description="Selected session record"),
        ) for i, (kind, locator, fields) in enumerate(self.projection.events))
        locators = {"request": self.projection.task_locator, "answer": self.projection.answer_locator}
        if codex:
            locators["turn_id"] = self.turn_id
        run = a.Run(
            id=run_id, assignment_id=assignment.id, status="completed", cost_scope=("model",),
            output=self.projection.answer, output_state="available", output_sources=(execution_id,),
            executions=(execution,), events=events, artifacts={"session": artifact}, native_refs=locators,
            started_at=None, ended_at=None, environment=absent, execution_inventory_complete=absent,
        )
        return a.ImportedCapture(
            runs=(run,), grading_inventory_complete=absent,
            projections=(a.ProjectionReport(
                mapper=self.ref, sources=(artifact,),
                source_format=a.VersionRef(name="codex-rollout" if codex else "completed-message-pair",
                                           revision=None if codex else "1"),
                omitted_fields=("other turns", "native records outside the selected projection") if codex else (),
            ),),
        )


def json_equal(left, right):
    # JSON has one number type. Python considers True == 1, even in containers.
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    return left == right


def check_fields(answer_text, required):
    try:
        answer = parse_json(answer_text)
    except DuplicateField as exc:
        return False, str(exc)
    except ValueError:
        return False, "Delivered answer is invalid JSON"
    if not isinstance(answer, dict):
        return False, "Delivered JSON must be an object"
    missing = [key for key in required if key not in answer]
    mismatched = [key for key in required if key in answer and not json_equal(answer[key], required[key])]
    issues = []
    if missing:
        issues.append("Missing required fields " + json.dumps(missing, ensure_ascii=False))
    if mismatched:
        issues.append("Mismatched values for fields " + json.dumps(mismatched, ensure_ascii=False))
    return (False, ". ".join(issues)) if issues else (True, "Required fields match")


class SessionMetrics:
    ref = a.VersionRef(name="skill.session-json-fields", revision="1")

    def compute(self, spec, context, run):
        status = "ok"
        if spec.id == "captured_events":
            value, reason = len(run.events), "Selected records projected from this exchange"
            evidence = tuple(event.source for event in run.events)
        else:
            evidence = tuple(a.EvidenceRef(artifact=run.artifacts["session"], locator=run.native_refs[name],
                                           description=f"Recorded {name}") for name in ("request", "answer"))
            references = context.references.get("answer_key", ())
            if not references:
                value, status, reason = None, "missing", "No independent expected fields supplied"
            else:
                reference, = references
                expected_artifact = a.ArtifactRef(uri=reference["uri"], sha256=reference["sha256"],
                                                  media_type="application/json")
                evidence += (a.EvidenceRef(artifact=expected_artifact, description="Private required field values"),)
                value, reason = check_fields(run.output, parse_json(reference["expected_json"]))
        row = a.Measurement(run_id=run.id, metric=spec.id, value=value, status=status,
                            basis="observed" if status == "ok" else None, reason=reason, evidence=evidence)
        return a.MetricOutput(task=row, evaluation_resources=zero_resources())


def grade(session, expected, output, turn_id=None):
    raw = session.read_bytes()
    projection = read_session(raw, turn_id)
    unit = {"session_id": hashlib.sha256(raw).hexdigest()}
    if turn_id is not None:
        unit["turn_id"] = turn_id
    key = tuple(unit)
    references = {}
    if expected is not None:
        expected_bytes = expected.read_bytes()
        expected_json = expected_bytes.decode("utf-8-sig")
        fields = parse_json(expected_json)
        if not isinstance(fields, dict) or not fields:
            raise ValueError("--expected must contain a nonempty JSON object of required fields.")
    output.mkdir(parents=True, exist_ok=False)
    if expected is not None:
        reference = ArtifactCache(output / "private-references").write_bytes("expected", expected_bytes, "application/json")
        row = {**unit, "expected_json": expected_json, "uri": reference.uri, "sha256": reference.sha256}
        references["answer_key"] = a.DataTable(
            rows=(row,), key=key, schema=dict.fromkeys(row, "str"))
    dataset = a.EvalDataset.from_records(
        id="one-session", units=[{**unit, "request": projection.task}], unit_key=key,
        input_columns={"units": ("request",)}, references=references)
    candidate = a.Candidate(id="archived-agent", backend=MessageImporter.ref, components={},
                            settings={"capture_identity": unit},
                            description="Agent represented by this exchange; effective configuration unknown")
    grader = SessionMetrics()
    source = a.EvaluatorSource(ref=grader.ref)
    suite = a.EvalSuite(id="json-delivery", version="1", metrics=(
        a.MetricSpec(id="required_fields", source=source, output_type="bool", role="quality"),
        a.MetricSpec(id="captured_events", source=source, output_type="int", role="diagnostic"),
    ), summaries=(), acceptance=a.AcceptanceRule(
        all_of=(a.Threshold(metric="required_fields", op="==", value=True),)))
    study = a.Study(id="session-review", project_id="archived-session", dataset=dataset,
                    question="Did the delivered JSON satisfy the specified fields in this exchange?",
                    candidates={candidate.id: candidate}, suite=suite,
                    execution=a.ExecutionPolicy(budget=a.Budget(wall_time_s=60)))
    runs = a.RunSet.import_from(session, plan=study.plan(),
                                importer=MessageImporter(ArtifactCache(output / "evidence"), projection, turn_id))
    result = a.EvaluationPipeline(study=study, evaluators={grader.ref.name: grader}).eval(runs=runs)
    study.save(output / "study")
    result.save(output / "result")
    loaded = a.EvaluationResult.load(output / "result")
    report = loaded.report(output / "report.html")
    return {"report": str(report), "decision": loaded.task_scores[0].acceptance,
            "new_agent_invocations": 0, "measurements": {
        row.metric: {"value": row.value, "status": row.status, "reason": row.reason}
        for row in loaded.measurements if row.key is None}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--turn-id", help="Use the selected turn of an uncompressed native Codex rollout")
    parser.add_argument("--expected", type=Path, help="Private JSON file of required fields")
    parser.add_argument("--output", type=Path, required=True, help="New private directory for evidence and results")
    args = parser.parse_args()
    try:
        print(json.dumps(grade(args.session, args.expected, args.output.resolve(), args.turn_id), indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Session evaluation could not be completed: {exc}\n")
