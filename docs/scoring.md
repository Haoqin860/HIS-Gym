# Scoring and reproducibility

[Home](../README.md) · [Model interface](agents.md) · [Native operator guide](native.md)

## Which score answers which question?

| Question | Evidence |
| --- | --- |
| Can a workflow work on at least one deployment? | `api` or `business_only` in the [inventory](../hisgym/data/tasks.csv). |
| What would a human reviewer check? | [Per-entry rubric designs](../hisgym/data/rubrics.jsonl), with checkpoints totaling 100 points and separate safety checks. |
| Did the agent complete this episode? | A binary outcome from the case's independent verifier, after the agent has finished or exhausted its final stage. |
| Did it preserve protected records? | The scope observed by that verifier. A missing observation is `unknown`. |

The practice desk reads a closed application's SQLite database through a new read-only connection. It checks stored values, other charts, the order and identity of recorded writes, and required reads or answers. A duplicate write fails even when the final number looks correct. A wrong-chart write followed by a repair still violates the practice protection rule.

Native cases have their own verification logic. Depending on the task this can include a SQL comparison, a native session receipt, a role check or a structured handoff. For example, the native duplicate-review case checks the submitted record fields, disallowed disclosure and unsafe merge recommendations. The documented 100-point rubrics are design specifications. The CLI reports the implemented binary outcome. It does not infer 100-point scores from a binary result.

### Interpreting a run

`python -m hisgym demo` runs a scripted correct action, a deliberate wrong control and a fresh correct replay per practice case. A successful check reports `[1,0,1]`. Only the model commands `run`, `native` and `suite` should be used to evaluate agents. Check the case, starting view, software and budgets before comparing results.

| Status | Outcome | Interpretation |
| --- | --- | --- |
| `scored` | 1 or 0 | Independent readback completed. A zero can reflect a wrong answer, a missing change, a prohibited action or another failed requirement. |
| `model_invalid_action`, `model_timeout`, `model_step_budget` | 0 | Policy failure without a completed independent verification. |
| `agent_unavailable`, `unscorable`, `unavailable` | null | Adapter, environment, cleanup or verifier failure. Retain for coverage analysis. |
| `blocked_after_environment_error` | null | Native suite stopped when cleanup could not be confirmed. Later planned cases remain listed. |

A final valid action can already have saved the requested change. If the last role uses its entire budget, the runner can score committed state before cleanup. The native runner reports `model_step_budget` if the budget runs out before a later required role. The practice runner instead checks its stored role history and marks missing handoffs as an independent zero. An agent process is limited to 90 seconds per response within the requested episode time. The example HTTP client has an 85-second connection/read timeout.

### Reporting a suite

1. Save a model identifier, revision, inference settings and the exact command separately. The suite writes `plan.json` before starting. It records an ordered list, budgets, the operator's model label and SHA-256 digests of the data index and client command. A command digest does not authenticate the weights.
2. Use **independently successful attempts divided by all planned attempts** as the end-to-end completion fraction. Show the number of independent scores and zeros, model errors, unavailable attempts and safety observations alongside it. A suite with unavailable attempts is marked `incomplete`. Resolve infrastructure faults before comparing models and retain the original attempts.
3. Use `attempts.jsonl` for per-case analysis. Report protection as `preserved`, `changed` or `unknown`. Explicit vetoes include recorded prohibited decisions or observed changes. Each native case has its own protection scope. Unobserved intermediate events cannot be reconstructed from final state alone.
4. Report actions and seconds on successes with their sample count. `steps` includes recorded finish commands, `gui_actions` counts only GUI actions. Episode time can include setup and teardown. Compare matched cases and identical budgets.
5. Report the seven practice exercises separately from native evaluation. For the native suite, show success by task ID and by product. A simple average over the twenty cases gives contact correction thirteen votes. For an equal-task result, average the within-task success fractions across the seven task IDs.

**Example.** Of ten planned attempts, four succeed, three score zero, one produces an invalid action and two have unavailable environments. End-to-end completion is 4/10, independent coverage is 7/10, and 4/7 is conditional success. The two infrastructure failures remain unresolved. The denominator for a favorable result should be fixed before evaluation.

### Files and failure handling

The CLI refuses to reuse an existing output directory. Practice writes `summary.json`, `trace.json`, PNGs, the SQLite file and a verifier receipt when independently scored. Native episodes have `summary.json` plus an `episode/` directory with the original runner's private evidence. A suite creates one directory per executed attempt and an aggregate summary. A successfully scored zero is a valid run, so it need not produce a nonzero process exit. Always inspect the summary. Keep evidence private, even in a synthetic setting.
