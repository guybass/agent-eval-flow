"""A finite, unrolled workflow graph and the native results captured at its nodes."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
import heapq
import math
from typing import Literal, get_args

from ..objects.identity import FrozenDict
from ..objects.records import JSONValue


EdgeKind = Literal["execution", "information", "merge", "control", "feedback"]


def _name(value, field_name):
    if type(value) is not str or not value.strip():
        raise ValueError(f"{field_name} must be a nonempty string")
    value.encode("utf-8")


def snapshot_json(value: JSONValue) -> JSONValue:
    """Detach a JSON tree, sort mapping keys, and preserve integer/float/bool identity."""
    return _snapshot(value, set())


def _snapshot(value, ancestors):
    if value is None or type(value) in (bool, int):
        return value
    if type(value) is str:
        value.encode("utf-8")
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("JSON numbers must be finite")
        return value
    if not isinstance(value, Mapping) and type(value) not in (tuple, list):
        raise TypeError(f"Unsupported JSON value {type(value).__name__}")
    identity = id(value)
    if identity in ancestors:
        raise ValueError("JSON value contains a cycle")
    ancestors.add(identity)
    try:
        if isinstance(value, Mapping):
            if any(type(key) is not str for key in value):
                raise TypeError("JSON mapping keys must be strings")
            for key in value:
                key.encode("utf-8")
            return FrozenDict({key: _snapshot(value[key], ancestors) for key in sorted(value)})
        return tuple(_snapshot(item, ancestors) for item in value)
    finally:
        ancestors.remove(identity)


def _mapping(value, field_name):
    if not isinstance(value, Mapping):
        raise TypeError(f"{field_name} must be a JSON object")
    return snapshot_json(value)


@dataclass(frozen=True)
class Node:
    """One invocation in the unrolled graph. Pin effective runtime settings and revisions in config."""

    id: str
    config: Mapping[str, JSONValue]

    def __post_init__(self):
        _name(self.id, "Node ID")
        object.__setattr__(self, "config", _mapping(self.config, "config"))


@dataclass(frozen=True)
class Edge:
    """A dependency from source to target. A fragment names a key in the upstream NodeResult."""

    source: str
    target: str
    kind: EdgeKind
    fragment: str | None = None

    def __post_init__(self):
        _name(self.source, "Edge source")
        _name(self.target, "Edge target")
        if type(self.kind) is not str or self.kind not in get_args(EdgeKind):
            raise ValueError(f"Unknown edge kind {self.kind!r}")
        if self.fragment is not None:
            _name(self.fragment, "Edge fragment")
            if self.kind == "execution":
                raise ValueError("An execution edge orders invocations and cannot select a fragment")


@dataclass(frozen=True)
class Graph:
    """A DAG with stable node-ID tie breaks. Represent feedback by separate iteration nodes."""

    nodes: tuple[Node, ...]
    edges: tuple[Edge, ...]

    def __post_init__(self):
        if not isinstance(self.nodes, (list, tuple)) or not all(isinstance(n, Node) for n in self.nodes):
            raise TypeError("nodes must be an array of Node records")
        if not isinstance(self.edges, (list, tuple)) or not all(isinstance(e, Edge) for e in self.edges):
            raise TypeError("edges must be an array of Edge records")
        nodes = tuple(sorted(self.nodes, key=lambda n: n.id))
        edges = tuple(sorted(self.edges, key=lambda e: (e.source, e.target, e.kind, e.fragment or "")))
        parents = {node.id: [] for node in nodes}
        if len(parents) != len(nodes):
            raise ValueError("Duplicate node ID")
        if len(set(edges)) != len(edges):
            raise ValueError("Duplicate edge")
        children = {node.id: [] for node in nodes}
        for edge in edges:
            if edge.source not in parents or edge.target not in parents:
                raise ValueError(f"Edge has an unknown endpoint: {edge.source!r} -> {edge.target!r}")
            parents[edge.target].append(edge)
            children[edge.source].append(edge.target)
        incoming = {key: len(value) for key, value in parents.items()}
        ready = [key for key, count in incoming.items() if count == 0]
        heapq.heapify(ready)
        order = []
        while ready:
            node_id = heapq.heappop(ready)
            order.append(node_id)
            for child in children[node_id]:
                incoming[child] -= 1
                if incoming[child] == 0:
                    heapq.heappush(ready, child)
        if len(order) != len(nodes):
            raise ValueError("Graph contains a cycle; unroll feedback into separate iteration nodes")
        object.__setattr__(self, "nodes", nodes)
        object.__setattr__(self, "edges", edges)
        object.__setattr__(self, "_parents", FrozenDict({key: tuple(value) for key, value in parents.items()}))
        object.__setattr__(self, "_order", tuple(order))

    def order(self) -> tuple[str, ...]:
        return self._order

    def parents(self, node_id: str) -> tuple[Edge, ...]:
        if node_id not in self._parents:
            raise ValueError(f"Unknown node ID {node_id!r}")
        return self._parents[node_id]

    def affected(self, node_ids: Iterable[str]) -> tuple[str, ...]:
        """Return the seeds and every downstream dependent in topological order."""
        affected = {node_ids} if isinstance(node_ids, str) else set(node_ids)
        if not affected.issubset(self._parents):
            raise ValueError("Unknown node ID in affected set")
        for node_id in self._order:
            if any(edge.source in affected for edge in self._parents[node_id]):
                affected.add(node_id)
        return tuple(node_id for node_id in self._order if node_id in affected)


@dataclass(frozen=True)
class NodeResult:
    """Native output with optional named fragments, provenance, tools and runtime observations.

    For each named fragment, supply a lineage entry with a native source locator or upstream
    references, e.g. {"summary": [{"node": "research", "fragment": "citations"}]}. Other
    lineage entries can document whole outputs. The runtime adapter owns their interpretation.
    """

    output: JSONValue
    fragments: Mapping[str, JSONValue] = field(default_factory=dict)
    lineage: Mapping[str, JSONValue] = field(default_factory=dict)
    tool_calls: tuple[JSONValue, ...] = ()
    metadata: Mapping[str, JSONValue] = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "output", snapshot_json(self.output))
        for key in ("fragments", "lineage", "metadata"):
            object.__setattr__(self, key, _mapping(getattr(self, key), key))
        if not isinstance(self.tool_calls, (tuple, list)):
            raise TypeError("tool_calls must be a JSON array")
        object.__setattr__(self, "tool_calls", snapshot_json(self.tool_calls))
        for fragment in self.fragments:
            _name(fragment, "Fragment name")
            origin = self.lineage.get(fragment)
            if isinstance(origin, str):
                origin = origin.strip()
            if not origin or not isinstance(origin, (str, Mapping, tuple)):
                raise ValueError(f"Fragment {fragment!r} requires an explicit lineage entry")
