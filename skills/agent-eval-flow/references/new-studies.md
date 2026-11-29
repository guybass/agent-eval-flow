# Run a new study in the deployed harness

## From a task and dataset

Choose the unit that the user actually delegates. For translating tenders the unit is one document. Page and polygon IDs identify records within that unit. Preserve them so a reviewer can inspect an amount, translation or layout defect at its source. Split by document family, including language variants and before/after copies. For code, group related issue variants and commits. Prefer different source projects across development and holdout where possible.

For example, a public input can contain a source document, polygons and a domain glossary used in deployment. The evaluator can keep the reference monetary values, layout bounds and acceptance rules. One check normalizes currencies and numeric separators and verifies the bid bond. Another checks rendered glyphs against the region and minimum legible type size. A linguist can adjudicate terminology in context when multiple translations are plausible. Link each judgment to a page crop and keyed source row. Grade the autonomous deliverable before any human repair, and use timed edit receipts to measure human effort when available. A correctly translated amount can still be clipped in the delivered PDF. Hundreds of polygons still describe one tender.

In AEF 0.6.0 assemble public `units` and, where needed, keyed `DataTable` records. Use `EvalDataset.from_records(..., unit_key=("doc_id",), input_columns=..., references=...)`. The agent receives the unit key as well as the columns allowed by `input_columns`. Use a public opaque document ID and put expected answers under `references`. Inspect `dataset.agent_input({"doc_id": ...})` and the actual runtime payload on a development case. The native adapter must also isolate the filesystem, history, tools and memory visible to the candidate.

Declare a versioned `Candidate`, `EvalSuite` with outcome and diagnostic metrics, and `ExecutionPolicy` with the agreed budget and repeats. Bind the user's native runtime through its matching adapter or a caller-owned backend. Preserve the usual tool loop and working context. Record any differences in permissions, skill loading, memory, provider, budget or environment as limits on deployment parity. The checkout's Codex CLI backend launches an ephemeral CLI with its own configuration and rules flags. Use a matching deployment binding or scope the claim to that CLI configuration.

Calibrate the task, importer and graders on development cases. Freeze task inputs, expected outcomes, checker code and rules, source and candidate revisions, split assignments, hashes, repeats and budget **before held-out inference**. Use fresh agent state per independent task and repeat, retaining normal within-task context and any declared initial memory snapshot. Select cases by the stated sampling rule. Keep inspected development tasks out of the holdout. If held-out findings drive a change, use a fresh holdout to evaluate that change. A single reconstruction or retrospective on a selected failure can stand on its own as a case study.

With the application's study and bindings in hand, use the split capture/grade path. This allows recovery or regrading from saved runs without repeating agent work.

```python
import agent_eval_flow as a

study.validate().raise_for_errors()
plan = study.plan()
print("Planned assignments", len(plan.assignments))
study.save(out / "study")
runs = study.run(backends=backends)
runs.save(out / "runs")
saved_runs = a.RunSet.load(out / "runs")
result = a.EvaluationPipeline(study=study, evaluators=evaluators).eval(runs=saved_runs)
result.save(out / "result")
loaded = a.EvaluationResult.load(out / "result")
loaded.report(out / "report.html")
```

In a checkout, `tests/e2e/test_toy_pipeline.py` and `tests/e2e/support.py` show complete runnable bindings for an offline process and keyed private data. `python -m pytest tests/e2e/test_toy_pipeline.py -k small_harness_to_consumable_result -q` exercises the example when test dependencies are installed. Use the deployment's real binding for a quality study. `examples/project_configuration/README.md`, where present, shows how to pin sources and verify configured collectors. A logging request or a source hash alone cannot establish which bytes reached the agent.

## From a finished repository

First establish what the deployment does. If the repository **implements** a translator, its code pins the runtime. Give that agent a source tender and grade its delivered PDF against private reference facts and layout checks. Mask a translated page only if filling in partial documents is a real task for that deployment. Mask Python code when evaluating a coding agent. When all you have is a delivered PDF, its rendered readability can be inspected directly. Fidelity of the bond amount also requires the original tender or a trusted independent record of the amount. Attribution to the historical session requires linking that PDF to its delivery.

1. Pick a behavior callers rely on and identify the smallest coherent piece to hide. Read the contract, existing tests and constraints before choosing the mask. Write a task a competent maintainer could solve with the remaining information. Resolve contradictions such as a legacy regression test that requires the very behavior the task asks to change.
2. Pin the original revision or hash the actual final tree, including relevant uncommitted files. Keep the reference in an evaluator-only location. Populate a fresh candidate workspace from an allowlist of public files, applying a reproducible mask during staging. Keep the user's working tree intact. Check reachable history, alternate branches/remotes, packages, compiled artifacts, vendored copies, caches, sibling mounts and prior chats for copies of the answer. Masking a file in the evaluator's own open chat still leaves the full solution in that chat's context. Use an independent candidate session with access only to the public snapshot and normal declared task tools.
3. Give the candidate the remaining code, intended interface and realistic request. On development data, confirm in the same environment that the intact reference passes the private behavior checks and the masked baseline fails the target check for the intended reason. Verify unrelated controls still run. Pin the mask, public snapshot, dependency versions and grader. Admit the case only if an independently written correct implementation could pass.
4. Have the native integration stage the masked inputs at preparation and retain the final diff or output before the disposable workspace is cleaned. The checkout's `examples/integrations/local_cli.py` illustrates the scenario `prepare` and `finish` hooks. Exercise candidate output in a separate grading environment with private tests and record the exact revision, command, exit status, and individual check receipts. A timeout can still leave a scorable patch. Record workflow completion separately.

**Example task.** Hide the body of a binary-classifier adapter that accepts either two-class probabilities or a log-odds score and returns the positive-class probability. Leave the public shape, class ordering, required precision and callers visible. Create two private estimator fixtures for the same distribution, one exposing each interface. At a probability of `0.8`, the corresponding score is `log(4)`. Require both paths to give `0.8` within the declared tolerance. Include values on either side of `0.5`, batched inputs and an unrelated caller as controls if the public contract covers them. A function that always returns `0.5` passes range checks and fails equivalence to the known values. A different implementation with the right behavior can pass. Report “this candidate passed X of Y checks on the masked snapshot” and retain the new session ID. This is an illustrative development exercise.

## When the user wants to compare configurations

Pair baseline and challenger on the same frozen units and repeats. Declare exactly which component changed and how to verify that it reached the runtime. Compare outcome, resources, trace coverage and failures side by side. Report by task family and show the discordant pairs. Use `result.compare(baseline_id, challenger_id, metrics=(summary_id,))` for compatible candidates within one result. An improvement on a selected failure supports local regression repair. A claim about deployment-wide benefit requires a population and sampling design that support it.
