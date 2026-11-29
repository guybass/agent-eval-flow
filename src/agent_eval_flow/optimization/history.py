"""Paired diagnostics and durable experiment records for one fixed public task."""
from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
import json
from math import isfinite
from pathlib import Path
import sqlite3
from typing import Literal

from ..objects.identity import canonical_bytes, plain
from .graph import Edge
from .replay import ReplayTrace


@dataclass(frozen=True)
class Outcome:
    """One explicitly graded baseline/trial pair from the same evaluator revision."""

    scope: Literal["node", "edge", "merge", "end_to_end"]
    subject: str | Edge
    metric: str
    evaluator_revision: str
    baseline: bool | int | float | str
    trial: bool | int | float | str

    def __post_init__(self):
        if self.scope not in ("node", "edge", "merge", "end_to_end"):
            raise ValueError("Unknown outcome scope")
        if self.scope == "edge":
            if not isinstance(self.subject, Edge):
                raise ValueError("An edge outcome requires the declared Edge as its subject")
        elif not isinstance(self.subject, str) or not self.subject.strip():
            raise ValueError("An outcome requires a nonempty subject")
        if self.scope == "end_to_end" and self.subject != "task":
            raise ValueError("The end_to_end subject is 'task'")
        for label in (self.metric, self.evaluator_revision):
            if not isinstance(label, str) or not label.strip():
                raise ValueError("An outcome requires a metric and evaluator revision")
        for value in (self.baseline, self.trial):
            if type(value) not in (bool, int, float, str) or (type(value) is float and not isfinite(value)):
                raise ValueError("Outcome values must be finite JSON scalars")


@dataclass(frozen=True)
class Experiment:
    """Two paired traces and the evaluator results supplied for this comparison."""

    id: str
    baseline: ReplayTrace
    trial: ReplayTrace
    measurements: tuple[Outcome, ...] = ()

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("An experiment requires a nonempty ID")
        if not isinstance(self.baseline, ReplayTrace) or not isinstance(self.trial, ReplayTrace):
            raise TypeError("An experiment requires two ReplayTrace records")
        if self.trial.baseline_id != self.baseline.id or self.trial.id == self.baseline.id:
            raise ValueError("Trial must be a replay of the supplied baseline")
        for field in ("inputs", "environment", "adapter_revision"):
            if canonical_bytes(getattr(self.baseline, field)) != canonical_bytes(getattr(self.trial, field)):
                raise ValueError(f"Paired traces must have the same {field}")
        graph = self.trial.graph
        old_graph = self.baseline.graph
        if (set(graph.order()) != set(old_graph.order()) or
                any(graph.parents(node) != old_graph.parents(node) for node in graph.order())):
            raise ValueError("Config experiments require the same nodes and incoming edges")
        before = {item.node_id: item for item in self.baseline.invocations}
        for item in self.trial.invocations:
            if item.reused_from is not None:
                old = before[item.node_id]
                if (not self.baseline.reuse_safe or
                        (item.reused_from, item.signature, item.result_digest) != (old.id, old.signature, old.result_digest)):
                    raise ValueError(f"Reused invocation for {item.node_id} must match the baseline")
        object.__setattr__(self, "measurements", tuple(self.measurements))
        keys = set()
        for row in self.measurements:
            if not isinstance(row, Outcome):
                raise TypeError("Measurements must be Outcome records")
            if row.scope == "edge" and row.subject not in graph.edges:
                raise ValueError("Unknown edge outcome subject")
            if row.scope in ("node", "merge") and row.subject not in before:
                raise ValueError("Unknown node outcome subject")
            if row.scope == "merge":
                sources = {edge.source for edge in graph.parents(row.subject) if edge.kind != "execution"}
                if len(sources) < 2:
                    raise ValueError("A merge outcome requires payloads from at least two distinct upstream nodes")
            key = (row.scope, row.subject, row.metric, row.evaluator_revision)
            if key in keys:
                raise ValueError("Duplicate outcome for the same subject, metric and evaluator")
            keys.add(key)

    def report(self) -> dict:
        """Return navigable evidence. Grading is opt-in and carries its own labels."""
        before = {item.node_id: item for item in self.baseline.invocations}
        old_config = {node.id: node.config for node in self.baseline.graph.nodes}
        graph = self.trial.graph
        interventions = {
            node.id: {"baseline": plain(old_config[node.id]), "trial": plain(node.config)}
            for node in graph.nodes if canonical_bytes(old_config[node.id]) != canonical_bytes(node.config)
        }
        nonterminals = {edge.source for edge in graph.edges}
        changed, terminal = {}, {}
        for item in self.trial.invocations:
            old = before[item.node_id].result.output
            new = item.result.output
            changed_output = canonical_bytes(old) != canonical_bytes(new)
            if changed_output or item.node_id not in nonterminals:
                pair = {"baseline": plain(old), "trial": plain(new)}
                if changed_output:
                    changed[item.node_id] = pair
                if item.node_id not in nonterminals:
                    terminal[item.node_id] = {**pair, "changed": changed_output}
        return {
            "id": self.id, "baseline_id": self.baseline.id, "trial_id": self.trial.id,
            "interventions": interventions, "affected": list(graph.affected(interventions)),
            "executed": list(self.trial.executed), "reused": list(self.trial.reused),
            "changed_outputs": changed, "terminal_decisions": terminal,
            "measurements": [plain(row) for row in self.measurements],
            "qualification": "Paired observations on the recorded public input. Output changes "
                             "and replay scope are diagnostics. Quality judgments use the supplied measurements.",
        }


def compare_experiment(experiment_id: str, baseline: ReplayTrace, trial: ReplayTrace, *,
                       measurements: Iterable[Outcome] = ()) -> Experiment:
    return Experiment(experiment_id, baseline, trial, tuple(measurements))


class ExperimentHistory:
    """SQLite-backed append-only history. Each experiment is committed in one transaction."""

    def __init__(self, path: str | Path):
        if str(path) == ":memory:":
            raise ValueError("Durable experiment history requires a filesystem path")
        self.path = Path(path).absolute()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS optimization_experiments "
                       "(id TEXT PRIMARY KEY NOT NULL, record TEXT NOT NULL)")
            for action in ("UPDATE", "DELETE"):
                db.execute(f"CREATE TRIGGER IF NOT EXISTS optimization_no_{action} "
                           f"BEFORE {action} ON optimization_experiments "
                           "BEGIN SELECT RAISE(ABORT, 'Experiment history is append-only'); END")
            # SQLite REPLACE can delete a conflicting row without firing DELETE triggers.
            db.execute("CREATE TRIGGER IF NOT EXISTS optimization_no_replace "
                       "BEFORE INSERT ON optimization_experiments "
                       "WHEN EXISTS (SELECT 1 FROM optimization_experiments WHERE id = NEW.id) "
                       "BEGIN SELECT RAISE(IGNORE); END")
            db.execute("CREATE TRIGGER IF NOT EXISTS optimization_no_rowid_replace "
                       "BEFORE INSERT ON optimization_experiments "
                       "WHEN EXISTS (SELECT 1 FROM optimization_experiments WHERE rowid = NEW.rowid) "
                       "BEGIN SELECT RAISE(IGNORE); END")

    def append(self, experiment: Experiment) -> None:
        record = {
            "schema_version": 1, "id": experiment.id, "baseline": experiment.baseline.to_dict(),
            "trial": experiment.trial.to_dict(), "measurements": [plain(row) for row in experiment.measurements],
        }
        payload = json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        with closing(sqlite3.connect(self.path)) as db, db:
            # Supply the row ID explicitly. SQLite leaves NEW.rowid undefined in a
            # BEFORE INSERT trigger if the statement delegates its selection to SQLite.
            added = db.execute("INSERT INTO optimization_experiments (rowid, id, record) "
                               "SELECT COALESCE(MAX(rowid), 0) + 1, ?, ? FROM optimization_experiments",
                               (experiment.id, payload))
            if added.rowcount == 0:
                raise ValueError(f"Experiment already exists: {experiment.id}")

    def get(self, experiment_id: str) -> Experiment:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT record FROM optimization_experiments WHERE id = ?", (experiment_id,)).fetchone()
        if row is None:
            raise KeyError(experiment_id)
        data = json.loads(row[0])
        if data["schema_version"] != 1 or data["id"] != experiment_id:
            raise ValueError("Unsupported or inconsistent experiment record")
        measurements = []
        for item in data["measurements"]:
            if item["scope"] == "edge":
                item["subject"] = Edge(**item["subject"])
            measurements.append(Outcome(**item))
        return compare_experiment(experiment_id, ReplayTrace.from_dict(data["baseline"]),
                                  ReplayTrace.from_dict(data["trial"]), measurements=measurements)

    def ids(self) -> tuple[str, ...]:
        """Return experiment IDs in insertion order."""
        with closing(sqlite3.connect(self.path)) as db:
            return tuple(row[0] for row in db.execute("SELECT id FROM optimization_experiments ORDER BY rowid"))
