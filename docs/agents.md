# Connect a local GUI agent to HIS-Hub

[Home](../README.md) · [中文首页](../README.zh-CN.md) · [Scoring](scoring.md) · [Native setup](native.md)

This guide uses the **seven public synthetic exercises** to test a policy client. These exercises are separate from the formal 500-task study. A full study run requires the provisioned hospital environment and the controlled runner. The [historical bridge](native.md) covers 20 earlier selectors.

The benchmark operator selects a task and a site. The harness restores an isolated starting state and enters a scoped role. At each decision the policy receives the visible screen and a task. A valid action goes to the active GUI. The next screenshot reflects what the application actually did. After the last role, a separate verifier reads the resulting state.

## 1. Check the transport

Use the repository root in an activated virtual environment. Each attempt needs a fresh output directory. The following commands install the optional practice dependency and Chromium. If Chrome is already installed, omit the browser download and pass `--channel chrome` when running practice.

```bash
python -m pip install ".[browser]"
python -m playwright install chromium
```

```bash
python -m hishub run --case contact --agent "python examples/finish.py" --out runs/link
```

Expect `status=scored`, `score=0` and `gui_actions=0`. The [connectivity client](../examples/finish.py) verifies that it received a PNG and finishes without saving. This is a useful test of the failure path. For a positive control, run `python -m hishub demo --case contact --out runs/positive`.

## 2. Connect a local vision model

The [example client](../examples/vision_agent.py) targets a local, unauthenticated Chat Completions server that accepts image data URLs. Start your own model separately. Replace the served name and port below. The example disables proxying and HTTP redirects, and only uses loopback. Test with practice data first. The client also accepts the older `HISGYM_MODEL` and `HISGYM_PORT` variables. New names take precedence.

```bash
export HISHUB_MODEL="my-local-vision-model"
export HISHUB_PORT=8000
python -m hishub run --case arrival --steps 32 --seconds 420 \
  --agent "python examples/vision_agent.py" --out runs/arrival
python -m hishub suite --track practice --steps 32 --seconds 420 \
  --agent "python examples/vision_agent.py" --model-label "$HISHUB_MODEL" \
  --out runs/practice-model
```

Use `--cases contact identity dedup` to run a named subset of the suite. Use `--headed` on a single practice run to watch the browser or `--channel chrome` to use an existing Chrome installation. Leave the browser untouched while evaluating. An invalid model response is recorded as a policy error. Failure to connect to the adapter service leaves the attempt unavailable. Check connectivity before spending a full evaluation budget.

## 3. Implement your own client

Pass `--agent` a trusted **local command**. The harness splits it using shell quoting rules and starts it directly, once per observation. It sends one UTF-8 JSON object to stdin and closes the stream. The program writes one action object to stdout and exits with code zero. Other stdout text breaks parsing. The model process can stay resident behind a local client.

| Input field | Meaning |
| --- | --- |
| `protocol` | `hisgym/1` |
| `role`, `instruction` | Current role and the task visible to it |
| `png_base64` | Base64-encoded PNG, without a data URL prefix |
| `width`, `height` | Original image size in pixels |
| `step` | Zero-based action index within the role |
| `history` | Up to eight prior actions from this role |

The unchanged protocol identifier keeps v0.1 clients compatible. The practice viewport is 1200 × 768. Native viewports can differ. Convert coordinates from any resized model image back to the original pixels. The origin is the top left. The runner sends no selectors, DOM, accessibility tree, score, database rows, earlier-role actions or image paths to the adapter.

| Action | JSON reply |
| --- | --- |
| Left click | `{"type":"click","x":210,"y":410}` |
| Move pointer | `{"type":"move","x":310,"y":180}` |
| Insert text into the focused control | `{"type":"type","text":"Example"}` |
| Press a key or chord | `{"type":"press","key":"Ctrl+a"}` |
| Scroll | `{"type":"scroll","dx":0,"dy":360}` |
| End current role | `{"type":"finish"}` |
| Hand off a requested answer | `{"type":"finish","answer":"REVIEW"}` |

Use integers for coordinates and scroll deltas. Axis deltas are bounded by 4096. Text is limited to 1024 characters, key names to 40 printable ASCII characters and answers to 4096 characters. If the task requests JSON as an answer, serialize it **inside the answer string**. Supported shortcuts and pointer effects depend on the actual application. The practice desk maps `Ctrl+a` to the platform's select-all chord.

**Role handoff.** In `arrival` the receptionist must commit the appointment change and finish. The doctor receives a clean browser context and a fresh instruction. The read-only stage must open the target chart and answer using the displayed status. The step budget covers both roles, including `finish`. The harness clears its history at handoff. Keep any model-side cache isolated too.

## Practice cases

| Case | Behavior checked in the synthetic desk |
| --- | --- |
| `contact` | Match a name and birth date. Change only the authorized telephone. |
| `identity` | Read the right chart and return only the requested ID and phone suffix. |
| `dedup` | Inspect both records and make a review decision under a supplied policy. |
| `arrival` | Update one appointment, then verify it in the doctor role. |
| `absence` | Record a missed appointment without altering another visit. |
| `note` | Save supplied synthetic text exactly once. |
| `lab` | Enter the supplied test value against the intended patient. |

These exercises simplify the native workflows. The scripted demo client knows the practice layout and control data. It tests integration only. Do not use its actions, fixture files, expected answers, rubric text or grader access as model input.

## Operator boundary

The JSON protocol minimizes what goes into the model request. A local child process still runs as the operating user. Use only operator-reviewed clients and isolate untrusted model services outside the evaluator filesystem. The child inherits a short allowlist of system variables plus `HISHUB_MODEL`, `HISHUB_PORT` and their two legacy aliases. Never put credentials in the agent command or model label.

Keep native screenshots, prompts, results and traces in the approved environment. The controlled runner uses a local loopback endpoint. It allows at most 100 model decisions and 420 seconds of interaction per condition. Disable outbound forwarding and cross-task memory. Keep inference separate from the hospital backend APIs. Do not point this harness at a production hospital.
