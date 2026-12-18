![HIS-Hub · A benchmark for GUI agents operating hospital information systems](docs/assets/his-hub.webp)

<div align="center">

**A GUI benchmark for agents operating hospital information systems**

**English**　·　[简体中文](README.zh-CN.md)　·　[Offline Atlas](https://github.com/Haoqin860/HIS-Hub/releases/download/v0.2.0/HIS-Hub-Atlas-v0.2.0.html)　·　[500 tasks](docs/tasks.md)　·　[Scoring](docs/scoring.md)　·　[Agent guide](docs/agents.md)

[![Public kit checks](https://github.com/Haoqin860/HIS-Hub/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/Haoqin860/HIS-Hub/actions/workflows/check.yml)
[![Release v0.2.0](https://img.shields.io/badge/HIS--Hub-v0.2.0-06796e)](https://github.com/Haoqin860/HIS-Hub/releases/tag/v0.2.0)
[![Python 3.11 or newer](https://img.shields.io/badge/Python-3.11%2B-184660)](pyproject.toml)

</div>

A patient wants to move an appointment. The agent finds the right booking and picks the right day, but saves the wrong time. How much credit should it get? What if it also changes someone else's record?

**HIS-Hub** evaluates what the agent actually changed, read or handed over. The agent sees a task and screenshots, then uses a mouse and keyboard. An independent verifier checks the resulting records, the requested answer and protected data.

| HIS deployments | Virtual hospitals | Tasks | Categories | Workflows | Conditions |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **9** | **54** | **500** | **12** | **73** | **1,856** |

The **9 deployments cover 8 distinct HIS products**. OpenHIS runs in two configurations. Each deployment has **6 hospital profiles**, from community care to specialist settings. All 500 original tasks have at least one assignment.

> **[Download the bilingual Task Atlas](https://github.com/Haoqin860/HIS-Hub/releases/download/v0.2.0/HIS-Hub-Atlas-v0.2.0.html)** and open the HTML file in a browser. Search in English or Chinese, filter hospitals and try a scoring rule. It works offline without installing Python.

## What the 500 tasks cover

The bank combines **458 workflow objectives** and **42 scenarios**. Select a category to see its workflows, task IDs, titles and hospital coverage.

| Category | Tasks | Workflows | Category | Tasks | Workflows |
| --- | ---: | ---: | --- | ---: | ---: |
| [A · Identity, registration & outpatient care](docs/tasks.md#cat-a) | 44 | 7 | [G · Orders, pharmacy & dispensing](docs/tasks.md#cat-g) | 35 | 5 |
| [B · Admissions & bed management](docs/tasks.md#cat-b) | 25 | 3 | [H · Specialty care, rehab & follow-up](docs/tasks.md#cat-h) | 53 | 7 |
| [C · Clinical notes, referrals & handoffs](docs/tasks.md#cat-c) | 33 | 6 | [I · Prevention & public health](docs/tasks.md#cat-i) | 32 | 5 |
| [D · Nursing & bedside monitoring](docs/tasks.md#cat-d) | 27 | 6 | [J · Billing, settlement & insurance](docs/tasks.md#cat-j) | 89 | 9 |
| [E · Lab, specimens & pathology](docs/tasks.md#cat-e) | 35 | 5 | [K · Procurement, inventory & equipment](docs/tasks.md#cat-k) | 34 | 6 |
| [F · Imaging, surgery & procedures](docs/tasks.md#cat-f) | 38 | 7 | [L · Operations, reporting & master data](docs/tasks.md#cat-l) | 55 | 7 |

[![HIS-Hub Task Atlas showing all 12 categories, an appointment task and its 45-point rubric preview](docs/assets/atlas-en.webp)](https://github.com/Haoqin860/HIS-Hub/releases/download/v0.2.0/HIS-Hub-Atlas-v0.2.0.html)

**Try it in the Atlas.** Open the appointment example, select **All pass**, then clear the check protecting other records. A safety violation overrides all 100 content points. English titles help with navigation. The benchmark preserves the original Chinese tasks.

## How 54 hospitals are used

The same task can be straightforward in one system and require a different sequence of steps in another. HIS-Hub assigns tasks to hospitals with the relevant services. **314 tasks** target a single hospital. **186** span hospitals, including **42** across deployments and **3** at every hospital.

[![Distinct tasks at all 54 hospitals, with unique task totals and planned runs for each of the nine HIS deployments](docs/assets/hospitals-en.svg)](hishub/data/hospitals.csv)

The six profiles are community, secondary general, tertiary general, traditional Chinese medicine (TCM), maternal and child health (MCH), and rehabilitation. The grid contains **1,688 task–hospital pairs**. Some pairs have multiple variants, yielding **1,856 planned conditions** per model.

- **Hold the task fixed.** The same-task analysis asks how often an agent succeeds in two different settings. There are 9,604 hospital pairs across the 186 eligible tasks.
- **Separate the interface from the backend.** 438 tasks use native HIS services. The other 62 use explicit hospital extensions. The report separates all three interfaces below.
- **Keep each task equally important.** Each original task contributes **1/500** to the overall score. Repeating a task across hospitals does not give it extra weight.

| Interface presented to the agent | Business backend | Tasks¹ | Conditions |
| --- | --- | ---: | ---: |
| Original HIS interface | Native | 164 | 1,004 |
| Role-specific workbench | Native | 280 | 770 |
| Hospital extension | Extension | 62 | 82 |
| **Full benchmark** | | **500** | **1,856** |

¹ Six tasks use both native-backed interfaces. Each condition belongs to exactly one row. [Allocation and matched comparisons](docs/catalog.md) · [500 × 54 matrix](hishub/data/site-matrix.csv)

## Try the public kit

Python 3.11+ is sufficient for the catalog, rubric calculations and reports. These commands use the standard library from a source checkout.

```bash
git clone https://github.com/Haoqin860/HIS-Hub.git
cd HIS-Hub
python3 -m venv .venv
source .venv/bin/activate
python -m hishub check
python -m hishub example
python -m hishub explore --out atlas.html
```

The example is [task UT-5E87757DC5AF](docs/tasks.md#cat-a) at the OpenClinic GA community hospital. The correct booking earns 20 points and the correct date earns 25. The time and calendar checks fail, leaving **45/100 points and a strict score of 0**.

<details>
<summary><strong>Inspect one task, audit every rubric or recompute a report</strong></summary>

```bash
python -m hishub list tasks --category J
python -m hishub show UT-5E87757DC5AF --site dx24/openclinicga/com
python -m hishub audit-rules
python -m hishub fixture --out fixture.json
python -m hishub score fixture.json > report.json
```

The fixture is a deterministic test of arithmetic. The [outcome format](docs/scoring.md) also supports paired comparisons of two compatible, de-identified exports.

</details>

<details>
<summary><strong>Connect a local model to the seven synthetic practice cases</strong></summary>

```bash
python -m pip install ".[browser]"
python -m playwright install chromium
python -m hishub demo --case contact --out runs/first
```

Use a new output directory each time. The scripted contact control expects **[1, 0, 1]** for a correct edit, a wrong-chart edit and the correct edit after reset. Follow the [agent guide](docs/agents.md) to replace the scripted client with a local vision model.

</details>

## What the verification covers

The study uses **518 scoring rules** with **7,444 checkpoint applications** and **7,134 safety checks**. A strict pass depends on the assigned verifier. Partial credit helps diagnose failures. In the negative controls, 452 conditions earned at least 75 points and still failed the strict check.

| Control | Expected strict score | Conditions meeting expectation |
| --- | :---: | ---: |
| Correct completion | 1 | 1,856 / 1,856 |
| Near miss, omission or rejection | 0 | 1,856 / 1,856 |
| Correct completion after reset | 1 | 1,856 / 1,856 |
| No action | 0 | 1,856 / 1,856 |

These are backend and scoring controls. They establish neither universal GUI reachability nor a model success rate. The [validation notes](docs/validation.md) describe shared references, challenge tests and limits.

## Release scope

**Public v0.2.0** includes the bilingual index, assignments, rubrics, scoring and comparison code, offline Atlas and practice harness. The [legacy native bridge](docs/native.md) supports 20 selectors on a separately provisioned installation.

**Formal evaluation** uses the controlled hospital installations and private state verifiers. During a run the model receives only the role, instruction, screenshot and interaction context. Backend APIs serve setup and verification. The public package excludes hospital snapshots, credentials, reference answers and private traces. No model leaderboard is published in this release.

[Release notes](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Citation](CITATION.cff) · [Source credits and licensing](NOTICE.md) · [Artwork](docs/assets/artwork.md)
