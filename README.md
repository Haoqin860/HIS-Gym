# HIS Gym pilot

The pilot runs three named sandbox cases against the pinned 2026-12-01 release. The tracked entry point is `bash run.sh`. Local contract tests run with `python3 -B -m unittest discover -s tests -v`.

| Case | Native GUI operation |
| --- | --- |
| Marley P01 | Correct a contact number in the patient chart |
| OpenHospital P01 | Correct a contact number in the desktop patient chart |
| GNU Health COM | Check in at the front desk and independently verify arrival as a doctor |

The reference run restores each case three times and expects `[1, 0, 1]` for correct, controlled incorrect, and a fresh correct replay. A case must record native GUI actions, a matching initial fingerprint, an independent score, and successful cleanup in every control. An unscorable setup prevents the dependent controls from being counted. The GNU Health chain uses separate browser sessions and native application state for the handoff.

Run evidence stays under `his-gym-experiments/evidence/<run-id>` in the server project. Each eligible rollout has a reward, trace digest, episode receipt, role instructions and screenshot references. The export uses the `calibration` split. Analysis of model performance and curriculum updates require separate frozen case groups. The source restore material and private evidence can contain credentials or sandbox records and should stay on the server.

A model variant uses the same entry point and changes `pilot/config.json`. Set `mode` to `model`, select calibrated adapters, and supply `calibration_run`, `attempts`, `seed`, and `model` with `minimum_free_mib` and `max_new_tokens`. The runner checks each selected adapter against its verified restore receipt and source digest. The Qwen policy requires the verified `Qwen3.8-27B` snapshot pinned in the downloader manifest and an idle GPU among physical devices 0, 1 and 2. It runs offline with a single visible device. The model receives task text, role-local action history and GUI pixels.
