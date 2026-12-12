![HIS Gym — an illustrated hospital with a reception desk, a clinic and a laboratory](docs/assets/cover.webp)

<div align="center">

**A benchmark for AI agents operating hospital information systems**

[中文](README.zh-CN.md) · [v0.1](https://github.com/Haoqin860/HIS-Gym/releases/tag/v0.1) · [Tasks](docs/tasks.md) · [Agents](docs/agents.md) · [Native HIS](docs/native.md)

</div>

Two patients share a name. A receptionist needs to correct one phone number. Can an agent choose the right chart, save the change, and leave every other record intact?

**HIS Gym** tests these decisions through the GUI. The agent sees a role, an instruction and screenshots. It acts with a mouse and keyboard. A separate verifier checks what the hospital system actually recorded.

| Stacks | Sites | Tasks | With evidence |
| :---: | :---: | :---: | :---: |
| **9** | **54** | **500** | **336** |

## Choose a starting point

- **Explore the benchmark.** [Download the offline Atlas](https://github.com/Haoqin860/HIS-Gym/releases/download/v0.1/HIS-Gym-Atlas-v0.1.html) and open it in a browser. Search Chinese task descriptions, role assignments, scoring criteria and hospital bindings. No installation required.
- **Test an agent locally.** Run **7 synthetic practice cases** in Chromium. Try a two-role handoff, a wrong-patient control or a read-only review. The public desk uses local SQLite and ships with its own synthetic records.
- **Evaluate on native HIS software.** The [operator bridge](docs/native.md) exposes **20 cases** covering **7 task IDs**, **13 sites** and **3 products**. It requires the controlled installation, including the original site assets and role provisioning.

## First run

Use Python 3.11+ in a fresh virtual environment. Run the following commands from the repository root.

```bash
python -m pip install ".[browser]"
python -m playwright install chromium
python -m hisgym check
python -m hisgym demo --case contact --out runs/first
```

Already have Google Chrome? Skip the browser download and add `--channel chrome` to the demo. Use a fresh output directory for each run.

The expected scores are **[1, 0, 1]**. A scripted client updates the intended chart, writes to the other same-name chart in a fresh episode, then repeats the correct edit after reset. Each trial records the screenshots, actions and independent outcome. The sequence tests the harness. Measure a model separately with [the agent guide](docs/agents.md).

<p align="center">
  <img src="docs/assets/practice.png" width="780" alt="Synthetic practice desk showing two Riley Park records with different birth dates and a saved edit on chart B204">
</p>

## From one task to a benchmark

```bash
python -m hisgym demo --out runs/controls
python -m hisgym explore --out atlas.html
python -m hisgym list native
```

With a **local vision model** serving Chat Completions, set `HISGYM_MODEL` to its served name and `HISGYM_PORT` to its port. Then run all seven practice cases under the same budget.

```bash
python -m hisgym suite --track practice --steps 32 --seconds 420 \
  --model-label "$HISGYM_MODEL" --agent "python examples/vision_agent.py" \
  --out runs/practice
```

Each planned attempt stays in the denominator. The [scoring guide](docs/scoring.md) explains how to report a wrong answer, an invalid action, a protected-record change or an unavailable environment. Keep practice and native results separate.

## Inside the catalog

[![Offline task explorer showing per-task scoring criteria, evidence filters and hospital mappings](docs/assets/atlas.webp)](https://github.com/Haoqin860/HIS-Gym/releases/download/v0.1/HIS-Gym-Atlas-v0.1.html)

- **[500 original entries](hisgym/data/tasks.csv)** span 458 workflow objectives and 42 scenarios, grouped into 12 categories and 73 workflows. The [336 evidence-backed entries](hisgym/data/evidenced.csv) each have a public [task definition](hisgym/data/cards.jsonl) and [scoring design](hisgym/data/rubrics.jsonl). For 320 of these entries, an API workflow establishes feasibility on at least one implementation. GUI support is tracked separately.
- **[9 environments](hisgym/data/environments.json)** across 8 software products each have six [hospital profiles](hisgym/data/hospitals.csv). OpenHIS appears in two deployment families. Together they define 54 virtual hospitals. The [historical site matrix](hisgym/data/frozen_bindings.csv) records individual task–site pairs.
- **[20 native cases](hisgym/data/native_cases.csv)** cover contact correction, identity verification, duplicate review, arrival, missed appointments, visit documentation and laboratory results. Thirteen cases test contact correction. [See the exact scope and limitations](docs/catalog.md).

## Release boundaries

v0.1 publishes the catalog, practice workstation, model protocol, checks and native bridge. Operators retain databases, credentials, native screenshots and full episode traces. A public checkout runs the practice track. The nine deployment profiles describe provisioned environments and require separate access to reproduce.

[Release notes](CHANGELOG.md) · [Data provenance and attribution](NOTICE.md) · [Report a reproducibility issue](https://github.com/Haoqin860/HIS-Gym/issues)

<sub>The cover is an AI-generated concept illustration. The other images show the public practice desk and offline Atlas.</sub>
