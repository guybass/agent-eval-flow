---
name: agent-eval-flow
description: Use Agent Eval Flow (AEF) to evaluate a deployed agent on a user's task, dataset, retained chat or session, or a completion task derived from a finished artifact. Use for evidence-linked grading, running a native harness, and comparing agent configurations.
---

# Run Agent Eval Flow

Start in the user's project. Find the job the agent was asked to do, who uses its result, and one observable condition that would settle whether it delivered. Use the project's own artifacts and the agent's actual deployment. A recorded failure can suggest a particularly informative test. Pick a test that could also disprove your explanation.

## Choose the evidence

| The user has | What to do | What the result describes |
| --- | --- | --- |
| A session, transcript, or saved AEF result | Locate the original request, later corrections, delivered output and any receipts for that same attempt. Import or reopen the capture. | The performance of this recorded attempt on verifiable requirements. |
| Tasks and a dataset | Run the deployed harness on public task inputs and grade the outputs privately. | The configured system on the sampled tasks under the recorded conditions. |
| A finished repository, document, or other artifact | Use it to design a fresh task in the agent's domain. A coding agent can complete a masked module. A translation agent can translate the source tender while its finished translation stays private. | Performance in the **new reconstruction session**. The original artifact supplies a reference. |

If several apply, begin with the user's immediate question. For “where did this session go wrong?”, inspect that session before proposing another run. If the user supplies both a session and a finished repo, establish the artifact revision attributable to the session before grading it. A later fix can supply an evaluator-only reference for a separate trial.

Read [retained sessions](references/retained-sessions.md) for import, partial evidence, regrading and an executable example. Read [new studies and masked artifacts](references/new-studies.md) to prepare a dataset, stage a reconstruction or compare configurations.

## Operate from the project

1. **Identify the candidate.** Record the native entry point, source revision and local changes, requested and resolved model when available, instructions/skills, tool access, memory, permissions and budgets relevant to this task. Establish what the deployed agent actually received. In the OpenSRE example a native prompt builder clipped an appended instruction at 512 characters. Inspecting the submitted template alone would have assigned the failure to the wrong component.
2. **Choose evidence and a grader together.** For “store this fact”, read the resulting record by its original entity ID. For “fix the bug”, run independent behavioral checks on the delivered revision. For “cite a source”, follow the claim to the cited passage. Tool requests, completion messages and agent-written tests help diagnose what happened. Each quality measurement should identify the requirement, observed result, evidence location and any uncertainty.
3. **Use the available AEF installation.** Locate the Python environment and, for checkout examples, the AEF source root independently of the project being evaluated. Check the installed version and exposed APIs. These recipes use the Python API in AEF 0.6.0. From a source checkout the setup is `python -m pip install -e ".[cli]"` in that environment. The offline installation check is `python examples/archive_review.py --output demo-output/archive-check` from the checkout. Use a fresh destination. Its one archived task yields 12 actions and three observations mentioning `SyntaxError`. Use the user's inputs for the actual evaluation.
4. **Complete the requested run.** Save the study, capture or result, render the HTML report, reopen the saved result and follow at least one measurement back to its source. A chat review with limited evidence can still yield an answer on the claims it supports. If execution needs a missing snapshot, runtime or credential, finish the possible checks and identify exactly which conclusion is pending.

## Report the result

Lead with the user's question and the observed answer. Give the scored requirement, numerator/denominator and an evidence locator or artifact link. Distinguish the outcome, trace coverage, process observations and resource use. A missing receipt makes a check unknown. A retained receipt can establish a failure even in an interrupted session. Record evaluation costs separately from agent costs when available.

For a study, name the task population, selection, families, repeats, configurations, split, contamination risks and untested capabilities. Keep inspected cases in development. For one historical session, say explicitly which episode was assessed and what remains unverified. Give the paths to the saved result and report, the invocation that produced them, and whether any new agent calls occurred. Attribute findings to the evidence and the evaluated system.
