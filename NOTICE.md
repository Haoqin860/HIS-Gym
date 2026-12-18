# Source and attribution notes

The [per-entry attribution table](hishub/data/attribution.csv) lists 27 source tasks together with their original URLs, immutable revisions and license labels. HIS-Hub adapted selected workflow concepts and steps, rewrote instructions in Chinese and defined local roles, synthetic starting states, outcomes and error controls. Original demonstration accounts, patient files, answer keys and model trajectories are excluded.

| Source | Credit and changes | Included notice |
| --- | --- | --- |
| [SaaS-Bench](https://github.com/UniPat-AI/SaaS-Bench/tree/bc95ed489aa4fc5bc74b0a227568ccd2d1a39756/tasks/uni-m/Healthcare) · 16 entries | Kean Shi et al., UniPat-AI. Selected HIS operations from the healthcare workflows. For example, S017 focuses on review before a possible duplicate-record merge. | [Task data notice](licenses/SaaS-Bench-LICENSE-DATA.txt) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| [χ-Bench](https://huggingface.co/datasets/actava/chi-bench/tree/984e15af6409205fe402d0c689c72ac67693241c) · 8 entries | Haolin Chen et al., actAVA. Adapted referral, routing and review steps using locally defined simulated rules. The separately distributed managed-care handbook is excluded. | [Apache 2.0](licenses/chi-bench-APACHE-2.0.txt) |
| [HealthAdminBench](https://github.com/som-shahlab/health-admin-bench/tree/cf57beb462e9261e667b4204dc97f88abb8276bf) · 3 entries | Stanford Shah Lab and contributors. Adapted appeals, document delivery and authorization writeback into outcomes that can be checked against local records. | [Apache 2.0](licenses/HealthAdminBench-LICENSE.txt) |

The demo hospital and its sample records are synthetic. The [cover illustration](docs/assets/artwork.md) was generated for this project. Product names identify the evaluated software. No endorsement by upstream authors, hospitals or software vendors is implied.

The upstream notices apply to their respective materials. This release makes no blanket licensing grant for original HIS-Hub materials or for third-party hospital software. The controlled deployment assets and native evidence are excluded from the release.
