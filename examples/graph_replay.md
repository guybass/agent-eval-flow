# Following a change through a graph

An intervention asks how a particular change propagates on a fixed input. This
offline example changes an extractor that dropped a zero from a bid bond. The
terms branch can reuse its stored result. Both the eligibility check and the
final decision consume the amount and must see the change.

Run the example in an installed checkout, using a fresh history file.

```sh
python examples/graph_replay.py --history tender-history.sqlite3
```

Inspect the printed comparison. The original decision rejected the tender with
a EUR 25,000 bond. The revised decision accepts it with the correct EUR 250,000
bond. The example checks the selective replay against a separate full execution
and reopens the saved experiment. One synthetic tender exercises the adapter and
comparison mechanics. [Runnable example](graph_replay.py)

## Binding a runtime

- Give each logical invocation site a stable node ID. Put the effective node
  configuration in `Node.config`, including prompt/template and tool revisions,
  resolved model/provider parameters and sampling settings where applicable.
  Shared public task inputs, environment revisions and adapter revision are
  explicit replay arguments. Bind `execute(node, *, inputs, environment, incoming)`
  to the runtime. It returns a `NodeResult` with the output, named fragments,
  their provenance, observed tool calls and invocation metadata. Capture actual
  transformations and source locations in lineage, including filtering and
  summarization that affect a delivered fragment.
- Declare every consumed dependency using an `Edge`. Information, merge,
  control and feedback edges carry the parent output or a named fragment.
  Execution edges express readiness. Model feedback by unrolling successive
  iterations as distinct nodes, such as `review-1` and `review-2`. Independent
  branches can share parents and join later. The reference runner visits nodes
  in deterministic topological order.
- Compute the potential downstream impact before execution with
  `graph.affected(("extract",))`. Capture a baseline, change the node
  configuration, and call `replay(..., baseline=baseline)`. Compare the recorded
  reused and executed invocations. Set `reuse_safe=True` only when the adapter
  accounts for its effective dependencies and cached execution is safe. Pin
  retrieval snapshots, tool state, environment and stochastic settings as
  applicable. For side effects, use a disposable simulation or a recorded
  boundary. For stochastic systems, report repeated paired runs and uncertainty.
  Use `force_full=True` for an independent end-to-end check.
- Pass observed task checks to `compare_experiment`. `Outcome` records a scope,
  subject, metric, grader version and the two observed values. Use them to
  distinguish a local extraction failure from a change at a join or a final
  decision. A recorded difference describes the controlled replay under the
  stated conditions. Additional trials are needed to estimate an effect in
  deployment. Graders, diagnosis and the next proposed change remain with the
  application or human operator.

## Retaining and reusing the trace

`ExperimentHistory(path).append(experiment)` records both traces with the
intervention. Use a different experiment ID for the next trial. Reopen
`ExperimentHistory(path).get(experiment_id).trial` to resume from a saved
boundary with the same runtime binding and revisions. Keep the history with
other private evaluator artifacts when it contains task context.

To attach graph evidence to an existing AEF run, a caller-owned backend can
write the trace through its `ArtifactCache` and hand the resulting typed
reference to its `RunRecorder`. For example, inside the adapter's run method:

```python
data = json.dumps(trace.to_dict(), ensure_ascii=False, allow_nan=False).encode("utf-8")
artifact = cache.write_bytes("graph-replay", data, "application/json")
recorder.record_artifact("graph-replay", artifact)
```

Include the same artifact in the returned run's `artifacts`. Native evidence,
study-level outcomes and repeated task comparisons continue to use the ordinary
AEF capture and evaluation APIs.
