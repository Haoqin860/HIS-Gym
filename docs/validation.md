# Validation and limitations

[Home](../README.md) · [中文](../README.zh-CN.md) · [Task allocation](catalog.md) · [Scoring](scoring.md)

The [public study record](../hishub/data/release.json) summarizes reference evidence for the frozen 500-task allocation. No model or human performance measurement is included.

## What was tested

| Layer | Coverage | Interpretation |
| --- | --- | --- |
| Assignment | 500 task IDs, 54 sites, 1,688 occupied cells, 1,856 conditions | Every original task and every hospital participates. |
| Backend evidence | 852 conditions linked to 684 historical task–hospital references, 1,004 with condition-level evidence | Business operations and relevant state can be checked on the selected deployments. Some variants share reference material. |
| Strict controls | 1,856 positives, 1,856 negatives, 1,856 reset positives and 1,856 blanks | Expected strict verdicts were 1, 0, 1 and 0 for each condition. These are recorded control outcomes with differing collection methods. |
| Rubric arithmetic | 518 definitions, 2,062 checkpoint definitions, 1,993 gate definitions | Content dependencies and safety vetoes can be recomputed from observed facts. |
| Applied checks | 7,444 checkpoints and 7,134 safety gates | Reused rules count once per assigned condition. |
| Single changes | 20,312 probes on the 965 added conditions | No challenge received a strict pass. The challenges cover a specified subset of possible mistakes. |

The 1,004 condition-level references and the 1,004 original-interface conditions count different properties. The former describe the scope of backend evidence. The latter describe what the model will see.

### Reference and reset controls

The 891 earlier conditions comprise 852 task–hospital links and 39 additional condition-level checks. The 965 additions cover 716 writes, 244 lookups and five output operations. The controlled study used fresh copies to check successful completion, reset behavior and defined errors. Blank controls use the unchanged state or empty response as appropriate. The controls are not four full GUI runs per condition.

Among the negative controls 1,386 had nonzero partial credit and 452 reached at least 75 points. None passed strictly. In 27 cases the starting state itself yields positive partial points. One blank point value and 11 blank safety states remain unknown. Twenty earlier conditions have only binary positive and negative outcomes. Unknown observations stay unknown. See [net progress and bounds](scoring.md).

### Sensitivity to individual changes

| Challenge | Count |
| --- | ---: |
| Write commitment | 19,045 |
| Surrogate omission of a read | 1,131 |
| Lookup omission | 96 |
| Output flag | 40 |
| **Total** | **20,312** |

Some challenges alter evidence presented to a checker or simulate a missing observation. They do not all replay an independent business transaction. The results measure sensitivity to the listed perturbations. They cannot establish detection of every wrong answer, unregistered side effect or alternative workflow.

## Checks anyone can repeat

Run from the source checkout with Python 3.11 or newer.

```bash
python -m hishub check
python -m hishub audit-rules
python -m unittest discover -s tests
```

- `check` validates file hashes, joins, the full 500 × 54 matrix, every task's exact weight and the matched comparison inventories.
- `audit-rules` evaluates 9,146 assertions for positive facts, missing observations and individual reversals. A separate enumeration covers 43,614 content states and 37,692 safety states. It checks each axis separately against complete binary possibilities.
- The tests exercise synthetic state checks, allocation, the CLI, outcome validation, missing-data behavior, safety overrides, the offline export and documentation generation.

The public release was compared against the controlled implementation using four synthetic outcome ledgers and their six pairwise comparisons. The comparison checked the 500 original IDs and titles, assignment order and weights, registered rules, per-condition bounds, task-level aggregates, grouped reports, context statistics and paired intervals. Reproducing the comparison to private records requires the controlled installation.

## Limits of interpretation

1. **Interface reachability.** An API path establishes a backend capability. A human or model may still encounter missing controls, a different starting page, permission issues or timeouts. The full allocation has not been independently completed through the GUI.
2. **Provenance.** A role workbench connects to a native backend but changes the interface. An extension changes the service. Report the three surfaces and the two backend groups separately.
3. **Time-sensitive cases.** The controlled scheduling tasks have fixed dates. The current operator plan calls for completing the affected evaluations before **15 April 2027**. Later evaluations require a separately versioned, rebound and revalidated schedule.
4. **Evidence access.** The public catalog contains aggregate checks and abstract rules. Independent reruns of live verification need the private virtual hospital states, application instances and trusted verifiers. The public tool cannot authenticate a model result from a JSON file alone.
5. **Generalization.** Hospital profiles are research configurations. Shared code, records, workflows and reused checks mean that conditions are not independent samples. The task set measures software operation in these environments. It provides no clinical competency or deployment certification.
