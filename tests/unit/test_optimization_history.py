from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import json
import sqlite3
from threading import Barrier

import pytest

from agent_eval_flow.optimization.graph import Edge, Graph, Node, NodeResult
from agent_eval_flow.optimization.history import ExperimentHistory, Outcome, compare_experiment
from agent_eval_flow.optimization.replay import replay


def triage_graph(minimum):
    return Graph(
        (Node("check", {"minimum": minimum}), Node("note", {}), Node("decide", {})),
        (Edge("check", "decide", "control", "eligible"), Edge("note", "decide", "merge")),
    )


def triage(node, *, inputs, environment, incoming):
    if node.id == "check":
        eligible = inputs["units"] >= node.config["minimum"]
        return NodeResult(eligible, {"eligible": eligible}, {"eligible": "intake#units"})
    if node.id == "note":
        return NodeResult("note")
    values = {item.edge.source: item.value for item in incoming}
    return NodeResult({"decision": "accept" if values["check"] else "defer", "note": values["note"]})


@pytest.fixture
def context():
    return dict(inputs={"units": 2}, environment={"fixture": "intake@1"}, adapter_revision="triage@1",
                execute=triage, reuse_safe=True)


def test_restored_history_retains_typed_evidence_and_is_replayable(tmp_path, context):
    baseline = replay(triage_graph(3), **context)
    trial = replay(triage_graph(2), baseline=baseline, **context)
    rows = (
        Outcome("node", "check", "eligible", "review@1", False, True),
        Outcome("edge", Edge("check", "decide", "control", "eligible"), "delivered", "review@1", True, True),
        Outcome("merge", "decide", "note retained", "review@1", True, True),
        Outcome("end_to_end", "task", "eligible accepted", "review@1", False, True),
    )
    experiment = compare_experiment("lower-minimum", baseline, trial, measurements=rows)
    report = experiment.report()
    assert report["interventions"] == {"check": {"baseline": {"minimum": 3}, "trial": {"minimum": 2}}}
    assert report["affected"] == report["executed"] == ["check", "decide"]
    assert report["reused"] == ["note"]
    assert report["changed_outputs"]["check"] == {"baseline": False, "trial": True}
    assert report["terminal_decisions"] == {"decide": {
        "baseline": {"decision": "defer", "note": "note"}, "trial": {"decision": "accept", "note": "note"},
        "changed": True}}
    assert [row["scope"] for row in report["measurements"]] == ["node", "edge", "merge", "end_to_end"]
    path = tmp_path / "new" / "experiment-directory" / "experiments.sqlite"
    ExperimentHistory(path).append(experiment)
    history = ExperimentHistory(path)
    restored = history.get("lower-minimum")
    assert restored == experiment
    assert json.loads(json.dumps(restored.report())) == report
    later = replay(trial.graph, baseline=restored.trial, **context)
    assert later.reused == trial.graph.order()
    second = compare_experiment("no-change", restored.trial, later)
    assert second.report()["terminal_decisions"]["decide"]["changed"] is False
    assert second.report()["measurements"] == []
    history.append(second)
    assert history.ids() == ("lower-minimum", "no-change")
    with pytest.raises(KeyError):
        history.get("missing")


@pytest.mark.parametrize("changes", [{"inputs": {"units": 2.0}}, {"environment": {"fixture": "v2"}},
                                    {"adapter_revision": "other@1"}])
def test_rejects_unpaired_inputs_environment_or_adapter(context, changes):
    baseline = replay(triage_graph(3), **context)
    trial = replay(triage_graph(2), baseline=baseline, **{**context, **changes})
    with pytest.raises(ValueError, match=next(iter(changes))):
        compare_experiment("different-case", baseline, trial)


def test_rejects_unrelated_baseline_and_incompatible_graph(context):
    graph = triage_graph(3)
    baseline = replay(graph, **context)
    unrelated = replay(graph, **context)
    trial = replay(triage_graph(2), baseline=unrelated, **context)
    with pytest.raises(ValueError, match="supplied baseline"):
        compare_experiment("wrong-run", baseline, trial)
    extra = replay(Graph(graph.nodes + (Node("extra", {}),), graph.edges),
                   baseline=baseline, **{**context, "execute": lambda *a, **kw: NodeResult(True)})
    with pytest.raises(ValueError, match="same nodes"):
        compare_experiment("changed-graph", baseline, extra)


def test_rejects_reused_result_from_a_different_execution(context):
    graph = triage_graph(3)
    baseline = replay(graph, **context)
    trial = replay(graph, **{**context, "execute": lambda *a, **kw: NodeResult(
        True, {"eligible": True}, {"eligible": "fixture"})})
    # The alternate trace is internally consistent but its result came from a fresh execution.
    first = replace(trial.invocations[0], reused_from=baseline.invocations[0].id)
    forged = replace(trial, baseline_id=baseline.id, invocations=(first, *trial.invocations[1:]))
    with pytest.raises(ValueError, match="match the baseline"):
        compare_experiment("false-reuse", baseline, forged)


def test_validates_measurement_subjects_and_duplicate_keys(context):
    graph = triage_graph(3)
    baseline = replay(graph, **context)
    trial = replay(graph, baseline=baseline, **context)
    bad = [Outcome("edge", Edge("note", "check", "information"), "m", "v1", 1, 1),
           Outcome("merge", "note", "m", "v1", 1, 1), Outcome("node", "absent", "m", "v1", 1, 1)]
    for row in bad:
        with pytest.raises(ValueError):
            compare_experiment("bad", baseline, trial, measurements=[row])
    row = Outcome("node", "note", "kept", "grader@1", True, True)
    with pytest.raises(ValueError, match="Duplicate"):
        compare_experiment("duplicate", baseline, trial, measurements=[row, row])


def test_merge_grade_requires_payloads_from_distinct_parent_nodes(context):
    graph = Graph((Node("a", {}), Node("b", {}), Node("combine", {})), (
        Edge("a", "combine", "information"), Edge("a", "combine", "merge", "eligible"),
        Edge("b", "combine", "execution"),
    ))
    def execute(node, **kwargs):
        return NodeResult(True, {"eligible": True}, {"eligible": "source"})

    context = {**context, "execute": execute}
    baseline = replay(graph, **context)
    trial = replay(graph, baseline=baseline, **context)
    row = Outcome("merge", "combine", "agreement", "check@1", True, True)
    with pytest.raises(ValueError, match="distinct upstream nodes"):
        compare_experiment("one-contributing-source", baseline, trial, measurements=[row])


def test_concurrent_appends_with_same_id_commit_exactly_one_record(tmp_path, context):
    baseline = replay(triage_graph(3), **context)
    path = tmp_path / "experiments.sqlite"
    barrier = Barrier(2)

    def append(minimum):
        trial = replay(triage_graph(minimum), baseline=baseline, **context)
        record = compare_experiment("one-identifier", baseline, trial)
        history = ExperimentHistory(path)
        barrier.wait(timeout=10)
        try:
            history.append(record)
        except ValueError as exc:
            assert "already exists" in str(exc)
            return None
        return trial.id

    with ThreadPoolExecutor(2) as workers:
        winners = [value for value in workers.map(append, (1, 2)) if value is not None]
    assert winners == [ExperimentHistory(path).get("one-identifier").trial.id]
    with closing(sqlite3.connect(path)) as db, db:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("UPDATE optimization_experiments SET record='{}'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("DELETE FROM optimization_experiments")
        db.execute("INSERT OR REPLACE INTO optimization_experiments VALUES ('one-identifier', '{}')")
    assert ExperimentHistory(path).get("one-identifier").trial.id == winners[0]


def test_existing_history_slot_cannot_be_reassigned_to_another_experiment(tmp_path, context):
    baseline = replay(triage_graph(3), **context)
    trial = replay(triage_graph(2), baseline=baseline, **context)
    original = compare_experiment("first", baseline, trial)
    path = tmp_path / "experiments.sqlite"
    history = ExperimentHistory(path)
    history.append(original)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA recursive_triggers = OFF")
        db.execute("INSERT OR REPLACE INTO optimization_experiments (rowid, id, record) "
                   "SELECT rowid, ?, record FROM optimization_experiments WHERE id = ?", ("other", original.id))
    restored = ExperimentHistory(path)
    assert restored.get("first") == original
    restored.append(compare_experiment("second", baseline, trial))
    assert restored.ids() == ("first", "second")
