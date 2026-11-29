"""Compare two amount extractors on the same synthetic tender, entirely offline."""
import argparse
from dataclasses import replace
import json
from pathlib import Path

from agent_eval_flow.optimization import (
    Edge, ExperimentHistory, Graph, Node, NodeResult, Outcome, compare_experiment, replay,
)


def execute(node, *, inputs, environment, incoming):
    if node.id == "terms":
        return NodeResult(output=inputs["minimum_eur"])
    if node.id == "extract":
        amount = int(inputs["printed_eur"].replace(",", "")) // node.config["divisor"]
        return NodeResult(
            output=amount, fragments={"amount": amount},
            lineage={"amount": {"source": "tender-01/page-3/box-42", "parser": node.config["version"]}},
        )
    parents = {item.edge.source: item.value for item in incoming}
    if node.id == "check":
        return NodeResult(output=parents["extract"] >= parents["terms"],
                          metadata={"received_eur": parents["extract"]})
    if node.id == "decision":
        return NodeResult(output={"accepted": parents["check"], "bond_eur": parents["extract"]})
    raise ValueError(f"Unexpected node {node.id}")


def demonstrate(history_path):
    graph = Graph(
        nodes=(Node("extract", {"version": "v1", "divisor": 10}), Node("terms", {}),
               Node("check", {}), Node("decision", {})),
        edges=(Edge("extract", "check", "merge", "amount"), Edge("terms", "check", "merge"),
               Edge("extract", "decision", "information", "amount"), Edge("check", "decision", "control")),
    )
    settings = dict(inputs={"case": "tender-01", "printed_eur": "250,000", "minimum_eur": 100000},
                    environment={"fixture": "tender-v1"}, execute=execute,
                    adapter_revision="offline-tender-v1", reuse_safe=True)
    baseline = replay(graph, **settings)
    candidate = replace(graph, nodes=tuple(
        Node("extract", {"version": "v2", "divisor": 1}) if node.id == "extract" else node
        for node in graph.nodes
    ))
    trial = replay(candidate, baseline=baseline, **settings)
    full = replay(candidate, baseline=baseline, force_full=True, **settings)
    if {row.node_id: row.result_digest for row in full.invocations} != {
        row.node_id: row.result_digest for row in trial.invocations
    }:
        raise ValueError("Selective replay disagrees with a fresh full run")

    def results(trace):
        return {row.node_id: row.result for row in trace.invocations}

    before, after = results(baseline), results(trial)
    expected = {"accepted": True, "bond_eur": 250000}
    measurements = [
        Outcome("node", "extract", "amount_exact", "tender-checks-v1",
                before["extract"].output == expected["bond_eur"], after["extract"].output == expected["bond_eur"]),
        Outcome("edge", Edge("extract", "check", "merge", "amount"), "amount_received", "tender-checks-v1",
                before["check"].metadata["received_eur"] == expected["bond_eur"],
                after["check"].metadata["received_eur"] == expected["bond_eur"]),
        Outcome("merge", "check", "sufficient_bond", "tender-checks-v1", before["check"].output, after["check"].output),
        Outcome("end_to_end", "task", "correct_decision", "tender-checks-v1",
                before["decision"].output == expected, after["decision"].output == expected),
    ]
    experiment = compare_experiment("bond-amount-v2", baseline, trial, measurements=measurements)
    history = ExperimentHistory(history_path)
    history.append(experiment)
    return history.get("bond-amount-v2").report()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", required=True, type=Path, help="SQLite experiment history path")
    args = parser.parse_args()
    print(json.dumps(demonstrate(args.history), ensure_ascii=False, indent=2))
