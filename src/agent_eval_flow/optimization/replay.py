"""Run one public task through a DAG or reuse compatible deterministic invocations.

The adapter owns native execution. Set reuse_safe only for side-effect-free,
repeatable calls with every relevant dependency captured in inputs, environment,
node configuration or adapter_revision. Use force_full for a fresh observation.
Persisted fingerprints detect inconsistent evidence; they do not attest who
created a trace.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Protocol
from uuid import uuid4

from ..objects.identity import plain, semantic_fingerprint
from .graph import Edge, Graph, Node, NodeResult, snapshot_json


@dataclass(frozen=True)
class Incoming:
    """A declared input, in graph order. Execution edges carry no payload."""

    edge: Edge
    value: object
    lineage: object


class NodeExecutor(Protocol):
    def __call__(self, node: Node, *, inputs: Mapping, environment: Mapping,
                 incoming: tuple[Incoming, ...]) -> NodeResult: ...


@dataclass(frozen=True)
class Invocation:
    id: str
    node_id: str
    signature: str
    result: NodeResult
    result_digest: str
    reused_from: str | None


class ReplayExecutionError(RuntimeError):
    """Request preparation or adapter failure with its cause and preceding work retained."""

    def __init__(self, trace_id, node_id, completed, cause):
        super().__init__(f"Replay {trace_id} failed at node {node_id!r}: {cause}")
        self.trace_id = trace_id
        self.node_id = node_id
        self.completed = tuple(completed)


def _context(inputs, environment, adapter_revision, reuse_safe):
    if not isinstance(inputs, Mapping) or not isinstance(environment, Mapping):
        raise ValueError("inputs and environment must be JSON objects")
    if not isinstance(adapter_revision, str) or not adapter_revision.strip():
        raise ValueError("adapter_revision must identify the executor implementation")
    if type(reuse_safe) is not bool:
        raise ValueError("reuse_safe must be a boolean")
    return semantic_fingerprint("replay-context-v1", [inputs, environment, adapter_revision, reuse_safe])


def _request(node, edges, prior, context):
    incoming, dependencies = [], []
    for edge in edges:
        parent = prior[edge.source]
        result = parent.result
        if edge.kind == "execution":
            value = lineage = None
        elif edge.fragment is None:
            value, lineage = result.output, result.lineage
        else:
            if edge.fragment not in result.fragments:
                raise ValueError(f"Missing fragment {edge.fragment!r} on edge {edge.source!r} -> {edge.target!r}")
            value, lineage = result.fragments[edge.fragment], result.lineage[edge.fragment]
        item = Incoming(edge, value, lineage)
        incoming.append(item)
        # Propagate all upstream configuration changes, even on order-only edges.
        dependencies.append((parent.signature, item))
    signature = semantic_fingerprint("replay-request-v1", [context, node, dependencies])
    return tuple(incoming), signature


def _record(record_type, value):
    if not isinstance(value, Mapping) or set(value) != {f.name for f in fields(record_type)}:
        raise ValueError(f"Invalid serialized {record_type.__name__} fields")
    return dict(value)


def _array(value):
    if not isinstance(value, (list, tuple)):
        raise ValueError("Invalid trace array")
    return value


@dataclass(frozen=True)
class ReplayTrace:
    id: str
    baseline_id: str | None
    graph: Graph
    inputs: Mapping
    environment: Mapping
    adapter_revision: str
    reuse_safe: bool
    force_full: bool
    invocations: tuple[Invocation, ...]

    def __post_init__(self):
        object.__setattr__(self, "inputs", snapshot_json(self.inputs))
        object.__setattr__(self, "environment", snapshot_json(self.environment))
        object.__setattr__(self, "invocations", tuple(_array(self.invocations)))
        self.validate()

    @property
    def executed(self):
        return tuple(row.node_id for row in self.invocations if row.reused_from is None)

    @property
    def reused(self):
        return tuple(row.node_id for row in self.invocations if row.reused_from is not None)

    def validate(self):
        """Rebuild every request using the saved graph, context and earlier results."""
        if not isinstance(self.graph, Graph):
            raise ValueError("Invalid replay graph")
        if type(self.force_full) is not bool:
            raise ValueError("force_full must be a boolean")
        for trace_id in (self.id,) if self.baseline_id is None else (self.id, self.baseline_id):
            if not isinstance(trace_id, str) or len(trace_id) != 32 or any(c not in "0123456789abcdef" for c in trace_id):
                raise ValueError("Invalid replay ID")
        if self.id == self.baseline_id:
            raise ValueError("A trace cannot use itself as a baseline")
        if not all(isinstance(row, Invocation) for row in self.invocations):
            raise ValueError("Invalid invocation record")
        if tuple(row.node_id for row in self.invocations) != tuple(self.graph.order()):
            raise ValueError("Expected exactly one invocation per node in graph order")
        context = _context(self.inputs, self.environment, self.adapter_revision, self.reuse_safe)
        nodes = {node.id: node for node in self.graph.nodes}
        prior = {}
        for row in self.invocations:
            if row.id != f"{self.id}/{row.node_id}":
                raise ValueError("Invocation ID does not identify this trace and node")
            if row.reused_from is not None and (
                self.force_full or not self.reuse_safe or self.baseline_id is None
                or row.reused_from != f"{self.baseline_id}/{row.node_id}"
            ):
                raise ValueError("Invalid reused invocation source")
            _, signature = _request(nodes[row.node_id], self.graph.parents(row.node_id), prior, context)
            if row.signature != signature:
                raise ValueError(f"Request signature mismatch at {row.node_id!r}")
            if not isinstance(row.result, NodeResult) or row.result_digest != semantic_fingerprint(
                "replay-result-v1", (signature, row.result)
            ):
                raise ValueError(f"Result digest mismatch at {row.node_id!r}")
            prior[row.node_id] = row

    def to_dict(self):
        return {"version": 1, **plain(self)}

    @classmethod
    def from_dict(cls, payload):
        if not isinstance(payload, Mapping) or type(payload.get("version")) is not int or payload["version"] != 1:
            raise ValueError("Unsupported replay trace version")
        data = _record(cls, {key: value for key, value in payload.items() if key != "version"})
        graph = _record(Graph, data["graph"])
        data["graph"] = Graph(tuple(Node(**_record(Node, node)) for node in _array(graph["nodes"])),
                              tuple(Edge(**_record(Edge, edge)) for edge in _array(graph["edges"])))
        invocations = []
        for entry in _array(data["invocations"]):
            row = _record(Invocation, entry)
            row["result"] = NodeResult(**_record(NodeResult, row["result"]))
            invocations.append(Invocation(**row))
        return cls(**{**data, "invocations": tuple(invocations)})


def replay(graph: Graph, *, inputs: Mapping, environment: Mapping, execute: NodeExecutor,
           adapter_revision: str, reuse_safe: bool = False, baseline: ReplayTrace | None = None,
           force_full: bool = False) -> ReplayTrace:
    """Run each node once in DAG order. Both traces must opt in for reuse.

    Each non-execution edge delivers the named fragment or the parent's whole
    output and its lineage. Control and feedback values are interpreted by the
    adapter. Changed upstream requests invalidate their downstream closure.
    """
    if not isinstance(graph, Graph) or type(force_full) is not bool:
        raise ValueError("Expected a Graph and a boolean force_full")
    inputs, environment = snapshot_json(inputs), snapshot_json(environment)
    context = _context(inputs, environment, adapter_revision, reuse_safe)
    reusable = {}
    if baseline is not None:
        if not isinstance(baseline, ReplayTrace):
            raise ValueError("Deserialize a saved baseline with ReplayTrace.from_dict")
        baseline.validate()
        if reuse_safe and baseline.reuse_safe and not force_full:
            reusable = {row.node_id: row for row in baseline.invocations}
    trace_id = uuid4().hex
    nodes = {node.id: node for node in graph.nodes}
    current = {}
    for node_id in graph.order():
        node = nodes[node_id]
        try:
            incoming, signature = _request(node, graph.parents(node_id), current, context)
            old = reusable.get(node_id)
            if old is not None and old.signature == signature:
                result, source = old.result, old.id
            else:
                result = execute(node, inputs=inputs, environment=environment, incoming=incoming)
                if not isinstance(result, NodeResult):
                    raise TypeError("Node executor must return a NodeResult")
                source = None
        except Exception as exc:
            raise ReplayExecutionError(trace_id, node_id, current.values(), exc) from exc
        current[node_id] = Invocation(f"{trace_id}/{node_id}", node_id, signature, result,
                                      semantic_fingerprint("replay-result-v1", (signature, result)), source)
    return ReplayTrace(trace_id, baseline.id if baseline is not None else None, graph, inputs,
                       environment, adapter_revision, reuse_safe, force_full, tuple(current.values()))
