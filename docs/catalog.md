# The HIS-Hub 500 catalog

[Home](../README.md) · [中文](../README.zh-CN.md) · [Task index](tasks.md) · [Scoring](scoring.md) · [Validation](validation.md)

The unit of scientific interest is the **original task**. A **condition** is one planned execution of a task in a particular hospital, with a specific starting surface, role configuration and scoring rule. A **deployment** is an installation family of an HIS product. A **hospital** is a deployment paired with a hospital profile.

## Where tasks run

The allocation covers 9 deployments of 8 products. The DX24 and H30 versions of OpenHIS are distinct configurations of one product. Bahmni and Ozone use the OpenMRS stack. Comparisons by product, deployment and software stack therefore answer different questions.

![Hospital allocation](assets/hospitals-en.svg)

Each deployment contains a community, secondary general, tertiary general, traditional Chinese medicine, maternal and child health, and rehabilitation profile. Each of the 54 sites has a distinct identifier and at least one original-interface condition. Site IDs are public pseudonyms for virtual installations.

| Mutually exclusive scope | Original tasks | Interpretation |
| --- | ---: | --- |
| `targeted` | 314 | One assigned hospital |
| `within_deployment` | 144 | Multiple hospitals on one deployment |
| `cross_deployment` | 39 | Multiple deployments, fewer than 54 hospitals |
| `all_hospitals` | 3 | All 54 hospitals |
| **Total** | **500** | **1,688 occupied task–hospital cells, 1,856 conditions** |

The 500 × 54 matrix represents 27,000 possible cells. A zero marks an unscheduled combination. It contributes no failure to the score. A missing result for a **scheduled** condition stays in the denominator. A value above one indicates multiple variants. Cell totals equal the numbers of conditions in the hospital table.

Three tasks run everywhere. Linking an encounter to the right patient (`UT-3972D48426CE`) has 56 conditions, correcting contact details (`UT-3E7D1B7FE5A3`) has 67, and checking identity and chart information (`UT-E306548A4C97`) has 91. Together they cover 162 cells and 214 conditions. A fourth task, vital sign completeness, covers nine deployments and 53 hospitals.

### The same task in different settings

- **186 tasks** can be compared across hospitals, **42** across deployments and **42** across products. These yield 9,604 hospital pairs, 199 deployment pairs and 167 product pairs. Each pair is an unordered combination within the same task. These pairs reuse observations and are statistically dependent.
- **125 tasks** cover all six hospital profiles somewhere in the study. The stricter [six-profile panels](../hishub/data/matched-profiles.csv) contain 112 sets of six original-interface conditions within a deployment. A task may contribute several panels.
- The [matched deployment file](../hishub/data/matched-systems.csv) enumerates 240 original-interface comparisons in 144 blocks on 18 tasks. A block fixes the task and hospital profile and may include several deployments. This is a narrower comparison than all 42 cross-deployment tasks. The same pair of deployment names may recur in different profiles.
- **24 conditions on four tasks** use two explicit role stages. These cover appointment arrivals, purchase receipts, purchase returns and inventory review. A job title mentioned in a task does not by itself indicate a separate interactive stage.

## Interfaces and backend provenance

An original interface is the product's own GUI. A role workbench presents a scoped operator interface connected to existing HIS services. A hospital extension supplies a distinct service to cover a missing workflow. In all three cases the policy uses screens and input devices. Privileged API access belongs to the evaluator.

| Interface | Backend | Unique task IDs | Conditions | Share of primary weight |
| --- | --- | ---: | ---: | ---: |
| `native` | `native_backend` | 164 | 1,004 | 32.178% |
| `integrated` | `native_backend` | 280 | 770 | 55.422% |
| `extension` | `hospital_extension` | 62 | 82 | 12.400% |

The first two rows share six task IDs and jointly cover 438 tasks. The remaining 62 use extensions. Among the 82 extension conditions, 54 use added services, 24 an installed lab system, two an examination service addition, one hybrid billing and one a custom tariff. Each condition has a single interface and backend group.

The design labels D1–D4 contain 231, 206, 57 and 6 tasks respectively. These labels have no measured model difficulty attached. There are 458 workflow objectives and 42 scenarios. [Source credits](../NOTICE.md) identify 27 adapted entries spanning 117 conditions. Absence from that list does not establish that a model has never seen related material.

## File guide

All filenames below are in [hishub/data](../hishub/data). Text files use UTF-8. Join by the indicated keys rather than row position.

| File | Key | Contents |
| --- | --- | --- |
| [tasks.csv](../hishub/data/tasks.csv) | `id` | Chinese title, role, workflow, design level, scope, counts and task weight |
| [labels.csv](../hishub/data/labels.csv) | `id` | English navigation label for every Chinese task |
| [categories.csv](../hishub/data/categories.csv) · [workflows.csv](../hishub/data/workflows.csv) | `code` | Bilingual names and counts for 12 categories and 73 workflows |
| [cards.jsonl](../hishub/data/cards.jsonl) | `id` | Public objective summaries without case-specific prompts or values |
| [environments.json](../hishub/data/environments.json) · [hospitals.csv](../hishub/data/hospitals.csv) | deployment / `site` | Products, components, profiles, current coverage and historical asset digests |
| [site-matrix.csv](../hishub/data/site-matrix.csv) | `task` | One column per site, one count per cell |
| [conditions.csv](../hishub/data/conditions.csv) | `unit` | Frozen position, task, site, surface, service, rule, reference scope, blank-credit bounds and exact rational weight |
| [rubrics.jsonl](../hishub/data/rubrics.jsonl) | `rule` | Applied criteria, prerequisites, evidence labels and safety gates. The task ID alone can be ambiguous. |
| [release.json](../hishub/data/release.json) | `release` | Study fingerprint, budget, aggregate controls and challenge counts |
| [checksums.json](../hishub/data/checksums.json) | filename | SHA-256 of every other packaged catalog file |
| [attribution.csv](../hishub/data/attribution.csv) | `id` | Source revision, link and license label for adapted entries |

The rule key is the identifier exported by the study. A local fact sheet also carries a digest of the **public projection** of that rule. The study release fingerprint, file digests, task IDs, condition IDs and rule IDs serve different purposes.

### Historical compatibility

The files [frozen_bindings.csv](../hishub/data/frozen_bindings.csv), [native_cases.csv](../hishub/data/native_cases.csv), [integrity.json](../hishub/data/integrity.json) and [adapter-lock.json](../hishub/data/adapter-lock.json) support the [v0.1 bridge](native.md). Its 1,517 historical instances and 20 selectors are separate from the current condition schedule. Fields prefixed with `frozen_` refer to that earlier inventory.

## Inspect without a hospital

```bash
python -m hishub check
python -m hishub list categories
python -m hishub list workflows --search appointment
python -m hishub list tasks --search reschedule
python -m hishub list tasks --category E
python -m hishub list conditions --site dx24/openclinicga/com
python -m hishub show UT-5E87757DC5AF --site dx24/openclinicga/com
```

Use `python -m tools.render_catalog` in the source checkout to regenerate the static task index and both heatmaps from the checked catalog. The [offline Atlas](https://github.com/Haoqin860/HIS-Hub/releases/download/v0.2.0/HIS-Hub-Atlas-v0.2.0.html) is generated by `python -m hishub explore --out atlas.html`. Open it locally in a browser with JavaScript enabled. Press `/` to search, or append `#537` to the local file URL to open the scheduling example directly.
