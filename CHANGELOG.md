# HIS-Hub releases

## [v0.2.0](https://github.com/Haoqin860/HIS-Hub/releases/tag/v0.2.0) · HIS-Hub 500

Released 2026-12-18.

- Renamed the project and repository to **HIS-Hub**. The canonical Python module is `hishub` and the package is `his-hub`. `python -m hisgym` and the `hisgym/1` wire format remain available for existing integrations.
- Preserved all 500 original task IDs and Chinese titles. Added English search labels for the 500 tasks and 73 workflows, a [bilingual index](docs/tasks.md) and a [standalone Atlas](https://github.com/Haoqin860/HIS-Hub/releases/download/v0.2.0/HIS-Hub-Atlas-v0.2.0.html).
- Published the study allocation across 9 deployments, 8 products and 54 hospitals. It includes 1,688 distinct task–hospital pairs, 1,856 conditions, exact weights and matched comparison lists.
- Published 518 applicable scoring rules, a 45-point near miss, safety checks, independent arithmetic tests and aggregate verification counts. See [validation](docs/validation.md) for the evidence limits.
- Added de-identified outcome analysis, including paired model comparisons, uncertainty intervals, missing-outcome bounds and two-context consistency. Separate the native backend from extension services in every report.
- Kept the seven synthetic practice cases and the v0.1 native bridge separate from the formal evaluation. No model scores, credentials, hospital images, deployment snapshots or reference answers are included.

### Migrating from v0.1

Replace `hisgym/data/` paths with `hishub/data/`. The new tasks and conditions tables replace the historical evidence and issue lists. Multiple scoring rules may now belong to a single ID. Use the `rule` column of `conditions.csv` to choose the applicable record in `rubrics.jsonl`. Use a clean virtual environment to avoid an earlier installation shadowing the compatibility alias.

```bash
git remote set-url origin https://github.com/Haoqin860/HIS-Hub.git
python -m hishub check
```

## [v0.1](https://github.com/Haoqin860/HIS-Hub/releases/tag/v0.1) · HIS Gym benchmark kit

The first kit cataloged 500 entries and listed 336 with historical evidence. Its 1,517 instances, seven synthetic practice tasks and 20 native selectors describe the earlier release. See the [archived documentation](https://github.com/Haoqin860/HIS-Hub/tree/v0.1) to reproduce that inventory.
