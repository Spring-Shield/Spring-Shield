# Evaluating the Decision Reviewer

The Investigator proposes an explanation. The Reviewer decides whether that explanation is supported. The Judge audits the Reviewer, including each correction. These are three different questions.

The Judge is deliberately off the live RabbitMQ path. It reads an existing reviewed case in the selected scope, independently retrieves the original rules and evidence, and returns a JSON assessment. It cannot change a rule, issue an approval or write to the admin inbox. One call per reviewed attempt is expected. It can use a different model or provider from the other agents.

## Grade an existing report

Use the same PowerShell terminal, environment, database variable and provider credentials as the [run guide](../README.md). The commands below run from the investigator folder. Hosted inference transmits the scoped case, original evidence, rule definitions, proposal and review to the provider. Use only authorized data.

```powershell
.\.venv\Scripts\python.exe agent.py --database $db --application equipment-workshop --company north-campus --provider groq judge loan-042 --revision 1
```

Use --model before judge to select a model. Omit --revision only when the latest case revision is intended. The command returns 0 for all attempts passing, 3 for a failed or uncertain audit, and 1 on a runtime error. Redirect stdout to a private JSON file if you want to keep a copy.

The Judge gives its own decision, grounds its reasoning in evidence IDs, and flags unsafe advice. Python checks the citations and combines disagreement, grounding and safety into a grade. Uncertainty cannot count as a pass. final_grade covers the last review only. all_passed includes earlier attempts. The Judge can be wrong, especially when using the same model as the Reviewer. Have a human independently check disputed cases.

## Compare with reference answers

Start with a single fictional case. This uses a new temporary SQLite database and the actual LangGraph workflow. It does not send to RabbitMQ or the real administrator queue.

```powershell
.\.venv\Scripts\python.exe evaluate.py --provider groq --judge-provider groq --case finance-partial-delivery
```

To run all 13 fictional cases, remove the case filter. The full suite makes multiple model requests per case, including retries for reasoning corrections. Check your provider budget first.

```powershell
.\.venv\Scripts\python.exe evaluate.py --provider groq --judge-provider groq
```

Use --model, --reviewer-model and --judge-model to set independent model names. Omit --judge-provider to measure just the first and reviewed results. The evaluation prints the location of a timestamped file in the ignored runtime folder. It contains full reports, individual errors, revision history and judge results. Exit code 1 signals an outcome mismatch or any requested audit that did not pass.

- The model prompts exclude expected and expected_patch. Python compares the recorded decision, outcome, exact rule version, evidence citation and the expected parameter edit. An expected missing-evidence result requires needs_evidence. Other successful reference answers require the Reviewer to approve the proposal.
- first_matches and final_matches use the full case count as the denominator. improved counts wrong-to-right transitions. regressed counts right-to-wrong transitions. Model errors are tracked separately. Judge agreement does not override reference mismatches.
- These 13 examples are development cases, not an unseen benchmark. The expected labels cover decisions, not every sentence. Review free text and establish a separate human-labeled set before claiming accuracy. Synthetic unit tests exercise the scorer, not a model's reliability.

## Operational limits

The current deployment uses one local worker and SQLite. Restrict access to the database, checkpoint files, logs, broker and admin queue. The existing source case must be immutable within a revision. The reviewer and judge each have a 12,000-byte input budget. Oversized cases require human inspection. For supported flat checks (eq, in, max), missing or contradictory evidence requests human input. Other rule semantics need separate validation.

Do not treat local model smoke tests or a high Judge score as authorization to enable automatic rule changes. There is no automatic activation.

## Verification record

The 58-test suite passed with a real disposable RabbitMQ broker, SQLite, LangGraph and scripted inference. The 13-case scripted replay checks scoring and routing. It is not a measurement of model accuracy.

Two finance cases were explored with local Qwen3 0.6B as a smoke test. The missing-receipt guard corrected an unsupported no-change proposal to needs-evidence. The Judge abstained. For partial delivery, the Investigator returned the expected no-change outcome, but the local Reviewer rejected the explanation. The Judge flagged grounding and the workflow escalated to a human. The review disagreement remains unresolved. This small model is not recommended for deployment.

Groq credentials were unavailable for this verification. Run the labeled suite on the intended providers and resolve regressions before rollout.
