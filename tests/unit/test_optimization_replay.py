import json

import pytest

from agent_eval_flow.optimization.graph import Edge, Graph, Node, NodeResult
from agent_eval_flow.optimization.replay import ReplayExecutionError, ReplayTrace, replay


def workflow(prompt="search"):
    return Graph(
        [Node("fetch", {"prompt": prompt}), Node("independent", {}), Node("merge", {}), Node("report", {})],
        [Edge("fetch", "merge", "information", "fact"), Edge("independent", "merge", "merge"),
         Edge("merge", "report", "execution")],
    )


def execute(node, *, inputs, environment, incoming):
    if node.id == "fetch":
        return NodeResult("original document", {"fact": inputs["query"]}, {"fact": ["document:2"]},
                          tool_calls=[{"name": "search"}], metadata={"source": "recorded"})
    if node.id == "independent":
        return NodeResult("directory", lineage={"output": ["fixture:11"]})
    if node.id == "merge":
        assert [(i.value, i.lineage) for i in incoming] == [
            (inputs["query"], ("document:2",)), ("directory", {"output": ("fixture:11",)})]
        return NodeResult([i.value for i in incoming])
    assert len(incoming) == 1 and incoming[0].value is None and incoming[0].lineage is None
    return NodeResult("done")


def run(graph=None, **overrides):
    params = dict(inputs={"query": "Q"}, environment={"runtime": 1}, execute=execute,
                  adapter_revision="native-adapter-1", reuse_safe=True)
    return replay(graph or workflow(), **{**params, **overrides})


def test_changed_node_recomputes_affected_closure_even_when_value_stays_equal():
    baseline = run()
    calls = []

    def count(node, **kwargs):
        calls.append(node.id)
        return execute(node, **kwargs)

    replayed = run(workflow("search and verify"), baseline=baseline, execute=count)
    assert replayed.executed == ("fetch", "merge", "report") == tuple(calls)
    assert replayed.reused == ("independent",)
    assert replayed.baseline_id == baseline.id
    assert replayed.invocations[1].reused_from == baseline.invocations[1].id
    assert set(i.id for i in baseline.invocations).isdisjoint(i.id for i in replayed.invocations)
    assert replayed.invocations[-1].result == run(workflow("search and verify")).invocations[-1].result


@pytest.mark.parametrize("change", [
    {"inputs": {"query": "other"}}, {"environment": {"runtime": True}},
    {"adapter_revision": "native-adapter-2"}, {"force_full": True}, {"reuse_safe": False},
])
def test_full_execution_on_context_or_policy_change(change):
    baseline = run()
    changed = run(baseline=baseline, **change)
    assert changed.executed == baseline.executed
    assert not changed.reused


def test_forced_fresh_run_policy_survives_round_trip_and_disallows_reuse():
    baseline = run()
    fresh = run(baseline=baseline, force_full=True)
    loaded = ReplayTrace.from_dict(json.loads(json.dumps(fresh.to_dict())))
    assert loaded.force_full and loaded.baseline_id == baseline.id and not loaded.reused
    cached = run(baseline=baseline).to_dict()
    cached["force_full"] = True
    with pytest.raises(ValueError, match="Invalid reused invocation source"):
        ReplayTrace.from_dict(cached)
    for invalid in (0, "false"):
        cached["force_full"] = invalid
        with pytest.raises(ValueError, match="force_full must be a boolean"):
            ReplayTrace.from_dict(cached)


def test_both_captures_require_determinism_opt_in_and_inputs_are_snapshots():
    public = {"query": "Q"}
    baseline = run(inputs=public, reuse_safe=False)
    public["query"] = "changed"
    assert baseline.inputs["query"] == "Q"
    renewed = run(baseline=baseline)
    assert not renewed.reused
    restored = ReplayTrace.from_dict(json.loads(json.dumps(renewed.to_dict())))
    cached = run(baseline=restored, execute=lambda *args, **kwargs: pytest.fail("unexpected execution"))
    assert cached.reused == workflow().order() and cached.executed == ()
    assert all(new.reused_from == old.id for new, old in zip(cached.invocations, restored.invocations))
    with pytest.raises(TypeError):
        restored.inputs["query"] = "different"


@pytest.mark.parametrize("key,value", [
    ("signature", "stale"), ("result_digest", "stale"), ("reused_from", "detached/id"), ("id", "wrong/node"),
])
def test_invalid_serialized_invocation_rejected(key, value):
    raw = run().to_dict()
    raw["invocations"][0][key] = value
    with pytest.raises(ValueError):
        ReplayTrace.from_dict(raw)


def test_result_context_topology_and_lineage_tampering_rejected():
    for change in ("result", "lineage", "environment", "topology", "missing_record"):
        raw = run().to_dict()
        if change == "result":
            raw["invocations"][-1]["result"]["output"] = "forged"
        elif change == "lineage":
            raw["invocations"][0]["result"]["lineage"]["fact"] = ["wrong source"]
        elif change == "environment":
            raw["environment"]["runtime"] = True
        elif change == "topology":
            raw["graph"]["edges"] = {}
        else:
            raw["invocations"].pop()
        with pytest.raises(ValueError):
            ReplayTrace.from_dict(raw)


def test_selected_fragment_must_exist_and_change_invalidates_consumer():
    nodes = [Node("pick", {}), Node("use", {})]

    def adapter(node, *, incoming, **_):
        if node.id == "pick":
            return NodeResult(None, {"x": "same", "y": "same"}, {"x": "line:1", "y": "line:2"})
        return NodeResult(incoming[0].lineage)

    def choose(fragment, baseline=None):
        return run(Graph(nodes, [Edge("pick", "use", "control", fragment)]), execute=adapter, baseline=baseline)

    trace = choose("y", choose("x"))
    assert trace.reused == ("pick",) and trace.executed == ("use",)
    assert trace.invocations[-1].result.output == "line:2"
    with pytest.raises(ReplayExecutionError, match="Missing fragment") as failure:
        choose("absent", baseline=trace)
    assert isinstance(failure.value.__cause__, ValueError)
    assert failure.value.node_id == "use"
    assert [row.node_id for row in failure.value.completed] == ["pick"]
    assert failure.value.completed[0].reused_from == trace.invocations[0].id


@pytest.mark.parametrize("fragment", [None, "fact"])
def test_cached_child_cannot_claim_another_parents_lineage(fragment):
    graph = Graph([Node("input", {}), Node("output", {})],
                  [Edge("input", "output", "information", fragment)])

    def capture(locator):
        def adapter(node, **_):
            if node.id == "input":
                return NodeResult("same", {"fact": "same"}, {"fact": locator})
            return NodeResult("done")
        return run(graph, execute=adapter).to_dict()

    first = capture("document-A")
    other_parent = capture("document-B")["invocations"][0]
    # Both parent receipts are individually consistent. The child of A must
    # still reject a trace assembled with B's output provenance.
    for key in ("result", "result_digest"):
        first["invocations"][0][key] = other_parent[key]
    with pytest.raises(ValueError, match="Request signature mismatch at 'output'"):
        ReplayTrace.from_dict(first)


def test_adapter_failure_retains_completed_work_and_cause():
    def broken(node, **kwargs):
        if node.id == "merge":
            raise TimeoutError("native deadline")
        return execute(node, **kwargs)

    with pytest.raises(ReplayExecutionError) as failure:
        run(execute=broken)
    assert failure.value.node_id == "merge"
    assert isinstance(failure.value.__cause__, TimeoutError)
    assert [row.node_id for row in failure.value.completed] == ["fetch", "independent"]
