# Evaluate a retained session

## Establish the episode

Use the session the user identified. If it is the open chat, locate its retained messages and tool results using the harness's history/export facility. Search by the project and task when the identifier is missing. Read message bodies, including subsequent corrections. A chat title or memory summary is sufficient only for locating a candidate session. Record the task boundary, who supplied each instruction, and where the delivered artifact and terminal state came from. A multi-turn repair can be one task. A clarification or retry is rarely an independent trial.

Keep the original export, relevant tool inputs/results, intermediate outputs, final artifacts and failure receipts locally under the user's retention rules. Give each input a hash and each observation a stable locator (turn + item, JSON pointer, or line number). Distinguish the user's request, the prompt assembled by the harness, and the model input where those are separately recorded. Record truncation, unsupported records, unavailable attachments and missing boundaries. A line in search output shows that the tool returned that line. Stronger claims about its later use require additional evidence.

## Run the included example

Use [grade_session.py](../scripts/grade_session.py) in the Python environment containing AEF. Resolve the script relative to this skill's directory. The command examples below assume that directory is the working directory and that the input files are there. In a real project pass absolute paths and write the output to a new evaluator-owned directory. The bundle may contain the original conversation, other turns in the source file, and private expectations.

The example grades a job which **asked for a final JSON object**. It compares the expected top-level fields with the delivered values and allows extra top-level fields. Apply it only when this was a real delivery requirement. For code, PDFs, free text or an external action, replace the quality evaluator with a check of that artifact or action.

**Worked case.** A tender asks for a EUR 250,000 bond. The agent dropped a zero. Save this as `session.json` for the synthetic one-task example.

```json
{
  "status": "completed",
  "messages": [
    {"role": "user", "content": "The bid bond is EUR 250,000. Return a JSON object with currency and bond_amount."},
    {"role": "assistant", "content": "{\"currency\":\"EUR\",\"bond_amount\":25000}"}
  ]
}
```

Save the independent expected fields as `expected.json`.

```json
{"currency":"EUR","bond_amount":250000}
```

```sh
python scripts/grade_session.py --session session.json --expected expected.json --output tender-review
```

Inspect the `required_fields` measurement and follow it to the delivered answer. The expected decision for this fixture is fail. Omitting `--expected` leaves the quality check missing. The count of captured events describes this export. It carries no quality credit.

For a supported local **Codex rollout JSONL** with a completed turn, supply the original uncompressed export and the exact turn ID from its records. An example command, with the turn ID to be replaced by the one in the file, is

```sh
python scripts/grade_session.py --session rollout.jsonl --turn-id TURN_ID --expected expected.json --output turn-review
```

This grades the selected turn's delivered JSON under the same contract. Check earlier turns for inherited constraints. When the task or its acceptance depends on several turns, map the **whole episode**. For an unsupported schema, an interrupted attempt, or a richer task, use the procedure below. Preserve the original source if a view or redacted export is needed, subject to the user's retention rules, and record how that view was derived.

## Adapt the importer or grader

- **Already saved by AEF.** Load with `a.EvaluationResult.load(result_dir)` or `a.RunSet.load(run_dir)`. Reopen a report directly from the saved result. To grade again, reuse the captured runs and a compatible study. Inspecting a case and revising its rubric makes that analysis exploratory.
- **Native export.** Start with the included importer or `examples/archive_review.py` from an AEF checkout. Implement the caller's `read(source, *, plan)` mapper. Join each episode to the planned task, candidate and repeat by stable identifiers. Retain the raw bytes and expose source-linked events, output, status, projection version and omitted fields through `ImportedCapture`. Keep unknown environment, cost and inventory explicit. The archive example's `--trajectory` expects its specific SWE-agent format. The native Codex execution backend starts a new invocation.
- **Different deliverable.** Read the independent artifact or receipt belonging to that attempt. For a patch, apply it to the exact base in a disposable workspace, run the predeclared behavioral checks, retain outputs and distinguish this later verification from checks the agent ran. For a research answer, check whether each required claim is supported by its cited passage. Missing source bytes limit rechecking. An assessed task can have both observed and unknown requirements.

The calls below show the AEF boundary after the application supplies its study, importer, grader bindings and output paths.

```python
import agent_eval_flow as a

study.validate().raise_for_errors()
capture = a.RunSet.import_from(source, plan=study.plan(), importer=importer)
result = a.EvaluationPipeline(study=study, evaluators=evaluators).eval(runs=capture)
study.save(out / "study")
result.save(out / "result")
loaded = a.EvaluationResult.load(out / "result")
assert loaded.runs.id == capture.id
loaded.report(out / "report.html")
```

**Worked research case.** In the checkout's GPT Researcher example, competing award winners appeared in early sources. The recorded answer matched the wrong award. Inspect the evidence for the initial result, the writer's supplied context and the delivered answer individually. A regression that carries the source into the writer establishes a repaired handoff. Answer accuracy under the changed system needs new executions. Where the bundled curated capture is present, `python examples/gpt_researcher_review.py --output demo-output/research-review` imports and reports the existing judgments. Some originals were omitted from the public projection. Report the resulting evidentiary limit.
