# Catalog and evidence guide

[Home](../README.md) · [中文首页](../README.zh-CN.md) · [Site inventory](native.md) · [Attribution](../NOTICE.md)

This release uses the December 12, 2026 evidence review. All counts below are distinct original IDs. There are **458 workflow goals** and **42 scenarios**. An entry, an implementation, a task–site pair and a replay are different units.

## 12 categories and 73 workflows

| ID | Category | Catalog | Business evidence | API subset | Native GUI task IDs |
| --- | --- | ---: | ---: | ---: | ---: |
| A | Patient identity, registration and outpatient flow | 44 | 38 | 35 | 5 |
| B | Admissions and bed management | 25 | 22 | 22 | 0 |
| C | Documentation, referrals and handoffs | 33 | 25 | 25 | 1 |
| D | Nursing and bedside monitoring | 27 | 20 | 16 | 0 |
| E | Laboratory, specimens and pathology | 35 | 30 | 29 | 1 |
| F | Imaging, surgery and technical services | 38 | 28 | 25 | 0 |
| G | Orders, clinical pharmacy and dispensing | 35 | 24 | 23 | 0 |
| H | Specialty care, rehabilitation and follow-up | 53 | 46 | 44 | 0 |
| I | Prevention and public health | 32 | 15 | 14 | 0 |
| J | Billing, settlement and insurance | 89 | 20 | 20 | 0 |
| K | Purchasing, inventory and equipment | 34 | 21 | 20 | 0 |
| L | Operations, statistics and master data | 55 | 47 | 47 | 0 |
| **All** | | **500** | **336** | **320** | **7** |

Open the [complete task list](tasks.md) or download the [offline Atlas](https://github.com/Haoqin860/HIS-Gym/releases/download/v0.1/HIS-Gym-Atlas-v0.1.html) to see the exact titles in each category. Alternatively, install the base package with `python -m pip install .` and use the following commands.

```bash
python -m hisgym check
python -m hisgym explore --out atlas.html
python -m hisgym list tasks --evidence api --search A01
python -m hisgym list cards --search S017
python -m hisgym list rules --search S017
python -m hisgym list hospitals --search community
python -m hisgym list native --search openhospital
```

## Reading the data

- [tasks.csv](../hisgym/data/tasks.csv) contains the complete inventory. `id` is stable. `kind` distinguishes goals from scenarios. `category` and `workflow` identify the two classification levels. D1–D4 are design estimates, not observed model difficulty.
- [evidenced.csv](../hisgym/data/evidenced.csv) contains 327 goals and 9 scenarios. `api` records a traceable successful business API path. `business_only` records other successful workflow evidence with API provenance still unconfirmed. These labels only establish evidence for at least one implementation. `pending` entries stay outside this subset.
- [cards.jsonl](../hisgym/data/cards.jsonl) publishes objective and role definitions. Some goals are short templates. A concrete episode also needs a scoped site, actor, initial state, task-specific inputs and verifier. The native adapter supplies these under controlled access.
- [rubrics.jsonl](../hisgym/data/rubrics.jsonl) joins by `id`. Of 336 public designs, 63 have task-specific checkpoints and 273 use a shared structure. Checkpoint points total 100 per design. Safety gates are listed separately. [How outcomes are computed](scoring.md).
- [issues.csv](../hisgym/data/issues.csv) lists 35 of the 164 pending originals. The recorded problems are missing functionality in the target deployment (27), a failed business recheck (5), or insufficient historical linkage between operation and outcome (3). [Two separately identified alternatives](../hisgym/data/alternates.jsonl) have API evidence. They leave the 500 originals and their counts unchanged.
- [frozen_bindings.csv](../hisgym/data/frozen_bindings.csv) links 257 historical goals to 1,380 observed task–site pairs and 1,517 instances. This matrix predates later evidence additions. Join `site` to [hospitals.csv](../hisgym/data/hospitals.csv) and `environment` to [environments.json](../hisgym/data/environments.json). Missing pairs indicate missing frozen coverage.
- [native_cases.csv](../hisgym/data/native_cases.csv) maps each GUI selector to `task`, `site` and `start`. Contact correction contributes 13 cases. Identity review, duplicate review, arrival, absence and notes contribute one each. Laboratory work contributes two. The 20 cases cover 13 sites. The separate practice cases are synthetic exercises and add no native coverage.

## Limits on interpretation

The title of a task alone does not establish that every implementation is available. Inventory, workflow feasibility, native GUI coverage and actual agent performance answer separate questions. A broken launch should appear in the availability report. A model choosing the wrong patient on a healthy deployment should appear in its outcome and safety report.

The practice fixtures are public and deterministic. Their purpose is to debug policies and evaluation plumbing. Use a controlled split with unseen task inputs for claims about generalization. The catalog contains operational tasks and simulated data, and provides no guidance for real clinical care.
