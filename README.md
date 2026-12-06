# HIS Gym pilot

The pilot runs the sandbox cases selected by `pilot/config.json` against the pinned 2026-12-01 release. The tracked entry point is `bash run.sh`. Local contract tests run with `python3 -B -m unittest discover -s tests -v`.

| Case | Native GUI operation |
| --- | --- |
| Marley P01–P06 | Correct a contact number in the patient chart |
| OpenHospital P01–P06 | Correct a contact number in the desktop patient chart |
| OpenHospital P01 · patient identity | Resolve a same-name patient before correcting the telephone |
| GNU Health COM | Check in at the front desk and independently verify arrival as a doctor |
| GNU Health COM · no-show | Record the no-show on the original appointment and read back the state |

The reference run restores each case three times and expects `[1, 0, 1]` for correct, controlled incorrect, and a fresh correct replay. A case must record native GUI actions, a matching initial fingerprint, an independent score, and successful cleanup in every control. An unscorable setup prevents the dependent controls from being counted. The GNU Health chain uses separate browser sessions and native application state for the handoff.

Run evidence stays under `his-gym-experiments/evidence/<run-id>` in the server project. Each eligible rollout has a reward, trace digest, episode receipt, role instructions and screenshot references. The export uses the `calibration` split. Analysis of model performance and curriculum updates require separate frozen case groups. The source restore material and private evidence can contain credentials or sandbox records and should stay on the server.

A model variant uses the same entry point and changes `pilot/config.json`. Set `mode` to `model`, select calibrated adapters, and supply `calibration_run`, `attempts`, `seed`, and `model` with `minimum_free_mib` and `max_new_tokens`. The runner checks each selected adapter against its verified restore receipt and source digest. The Qwen policy requires the verified `Qwen3.8-27B` snapshot pinned in the downloader manifest and an idle GPU among physical devices 0, 1 and 2. It runs offline with a single visible device. The model receives task text, role-local action history and GUI pixels.

A reference run can select several instances of one adapter using entries such as
`openhospital:patient-identity` or `gnuhealth:no-show`. Each instance has its own
case identifier, initial fingerprint, action trace, and score. Named variants
share the underlying module and runtime, with separate disposable databases and
sessions. Episode paths use a filesystem-safe spelling for variant names.
The additional contact sites use selectors `marley:p02-contact` through
`marley:p06-contact` and `openhospital:p02-contact` through
`openhospital:p06-contact`. Every site has a separately pinned card and restore.

A model run can use `calibration_runs`, a mapping from every selected adapter
entry to its reference run ID. The runner checks the case identifier, adapter
digest, initial fingerprint, and all three control scores against the archived
reference. The single `calibration_run` configuration is still accepted.
`pilot/data/calibration-registry.json` lists the sealed calibration for all 15
selectors. Use the run IDs for the selected subset of cases. When the model
uses its final action during the final role, the verifier reads native state
before teardown and the receipt retains the budget stop reason. If a later
required role was never entered, there is no independently scored rollout.

`tools/audit_task_bank.py` reads a frozen task release and emits coverage counts
or a CSV with one row per business goal. Use `--gui-index` to supplement the
historical native verification evidence with matching GUI reference receipts.
The GUI index header is `source_instance,gui_case,run_id,state`. The source
instance represents the task's business goal, including when a derived GUI
fixture uses input from a different card. GUI receipts are read from the run
evidence directory; task cards and raw traces stay in the private project store.

Run `python3 tools/audit_gui_runs.py RUN_EVIDENCE [RUN_EVIDENCE ...]` where the
private evidence is stored. It checks screenshot, trace, and verifier digests and
emits CSV metrics without screen content, instruction text, or typed input. The
CSV includes episode time (including setup and teardown), restore time, action
counts, and exact screenshot recurrences within a role. It reports separately
whether the native verifier observed changes within its protected-state scope.
If an episode ends before native readback, its protected state is `unknown`.

Build imitation inputs on the evidence host using
`python3 -m tools.build_seed_data EVIDENCE_ROOT COHORT_JSON > PRIVATE_EXAMPLES.jsonl`.
The cohort identifies positive reference episodes and held-out sites. The
exporter checks independent scores, frame hashes, and disjoint case, fixture,
and HIS identities. Its JSONL contains role-scoped instructions, screenshots,
recent actions and the next action in the policy's 0–999 coordinate space.
Store it beside the private evidence and use only the images it names. Reward
controls remain separate from these positive imitation examples.

The OpenHospital adapter verifies and mounts a private copy of the CJK font.
Stage the pinned Noto Sans CJK SC 2.004 asset and SIL OFL notice under
`native_parallel/openhospital/fonts` in the server project.

## Frozen contact-transfer study

Use `python3 -B -m pilot.study --prepare` to inspect the recorded plans. Each
tracked experiment uses `bash run.sh` with its own committed `pilot/config.json`.

| Stage | Request in the config | Evidence |
| --- | --- | --- |
| Check study inputs | `{"mode":"study_preflight", ...}` with the pinned release and manifest | Validated calibration links, cohort, private seeds and model receipt |
| Frozen policy evaluation | `{"study_arm":"baseline"}` | Five held-out Marley contact cases |
| Initial training | `{"study_arm":"train-seed"}` | One pass over 56 verified action examples, with an output-head LoRA checkpoint |
| Updated policy evaluation | `seed-sft` with the completed training run ID and checkpoint SHA-256 | Same cases, starting states and budgets as the frozen policy |
| Collect development feedback | `feedback-rollout` with the full seed checkpoint | Verified successful model trajectories from the seven OpenHospital training cases |
| Continue from the same seed | `continue-static-control` or `continue-feedback` with the seed checkpoint and development run ID | Matched 56-update schedules. The feedback arm replaces alternate seed updates with verified development actions |
| Compare continuation policies | `static-control` and `feedback` with the corresponding completed checkpoints | A paired held-out evaluation |

Each checkpoint selection is an object with `run_id` and `sha256`. Smoke arms
are limited to the Marley P01 development case, and only a smoke evaluation
can load a smoke checkpoint. Held-out cases are outside training and
feedback sampling. A completed development batch with zero eligible positive
trajectories yields `insufficient_feedback` and leaves both continuation arms
at zero updates.

On the evidence host, run `python3 -B -m tools.check_study_ready` for a
read-only check, optionally with `--gpu` to observe the current GPU gate.
Compare complete model runs with `python3 -B -m pilot.study BASELINE_DIR
UPDATED_DIR`. Add `--continuation` for the continuation pair. The audit checks
the shared policy and scorer implementation, uses all planned attempts as
the denominator, and includes independently verified outcomes, agent
failures, unscorable episodes and observed protection state.

The pilot is a single-goal, single-direction comparison. Keep measurements
at the case level. Step-level training examples and repeat trials do not add
independent cases. End-state guards cover declared native records. Unknown
protection is reported when readback evidence is unavailable.
