from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from agent_eval_flow.objects.identity import canonical_bytes, plain
from agent_eval_flow.optimization.graph import Edge, Graph, Node, NodeResult


def test_topology_and_replay_closure_are_independent_of_declaration_order():
    nodes = [Node(name, {}) for name in ("vote", "draft", "review", "revise", "source")]
    edges = [
        Edge("source", "draft", "information", "text"),
        Edge("source", "review", "execution"),
        Edge("draft", "revise", "feedback", "draft"),
        Edge("review", "revise", "control"),
        Edge("review", "revise", "information", "notes"),
        Edge("review", "vote", "merge"),
        Edge("revise", "vote", "merge"),
    ]
    graph = Graph(nodes, edges)
    reordered = Graph(tuple(reversed(nodes)), tuple(reversed(edges)))
    assert canonical_bytes(graph) == canonical_bytes(reordered)
    assert graph.order() == reordered.order() == ("source", "draft", "review", "revise", "vote")
    assert graph.parents("revise") == (edges[2], edges[3], edges[4])
    assert graph.parents("source") == ()
    assert graph.affected(["draft", "draft"]) == ("draft", "revise", "vote")
    assert graph.affected(("review", "draft")) == ("draft", "review", "revise", "vote")
    assert graph.affected(()) == ()
    assert graph.affected("source") == graph.order()
    assert set(plain(graph)) == {"nodes", "edges"}
    with pytest.raises(ValueError, match="Unknown node ID"):
        graph.affected(["missing"])
    with pytest.raises(ValueError, match="Unknown node ID"):
        graph.parents("missing")


@pytest.mark.parametrize(("build", "error"), [
    (lambda: Graph([Node("a", {}), Node("a", {})], []), "Duplicate node"),
    (lambda: Graph([Node("a", {}), Node("b", {})], [Edge("a", "b", "merge")] * 2), "Duplicate edge"),
    (lambda: Graph([Node("a", {})], [Edge("a", "missing", "control")]), "unknown endpoint"),
    (lambda: Graph([Node("a", {})], [Edge("a", "a", "feedback")]), "unroll"),
    (lambda: Graph([Node("a", {}), Node("b", {})], [Edge("a", "b", "execution"), Edge("b", "a", "feedback")]), "unroll"),
    (lambda: Edge("a", "b", "execution", "output"), "cannot select"),
    (lambda: Edge("a", "b", "unknown"), "Unknown edge kind"),
    (lambda: Edge("a", "b", "control", ""), "fragment"),
    (lambda: Node("  ", {}), "ID"),
])
def test_invalid_graphs_and_edges_are_rejected(build, error):
    with pytest.raises(ValueError, match=error):
        build()


def test_trace_and_runtime_inputs_are_detached_immutable_snapshots():
    config = {"runtime": {"flags": ["first"]}}
    nodes = [Node("one", config)]
    graph = Graph(nodes, [])
    origin = {"source": [{"node": "one", "fragment": "evidence"}]}
    result = NodeResult(output={"saved": [True]}, fragments={"source": [1]}, lineage=origin,
                        tool_calls=[{"name": "search", "args": config}], metadata={"observed": config})
    config["runtime"]["flags"].append("later")
    nodes.clear()
    origin["source"].clear()
    assert graph.nodes[0].config == {"runtime": {"flags": ("first",)}}
    assert result.tool_calls[0]["args"] == result.metadata["observed"] == graph.nodes[0].config
    assert result.lineage["source"] == ({"node": "one", "fragment": "evidence"},)
    with pytest.raises(TypeError):
        result.output["saved"] = ()
    with pytest.raises(FrozenInstanceError):
        graph.nodes[0].config = {}
    assert canonical_bytes(result.output) != canonical_bytes({"saved": [1]})


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), Decimal("0.1"), {1: "x"}, {"unord"}, b"x", "\ud800"])
def test_unstable_or_non_json_material_cannot_enter_identity(bad):
    with pytest.raises((TypeError, ValueError)):
        Node("test", {"nested": [bad]})
    with pytest.raises((TypeError, ValueError)):
        NodeResult(output=1, tool_calls=[{"nested": bad}])


def test_cycles_in_evidence_fail_but_shared_json_subtrees_are_safe():
    shared = []
    assert NodeResult(output=[shared, shared]).output == ((), ())
    shared.append(shared)
    with pytest.raises(ValueError, match="cycle"):
        NodeResult(output=shared)


@pytest.mark.parametrize("lineage", [{}, {"fragment": []}, {"fragment": " "}, {"fragment": False}])
def test_named_fragments_require_a_source(lineage):
    with pytest.raises(ValueError, match="lineage"):
        NodeResult(output="answer", fragments={"fragment": "quote"}, lineage=lineage)
