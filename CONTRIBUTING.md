# Contribute to HIS-Hub

[Overview](README.md) · [中文首页](README.zh-CN.md) · [Task index](docs/tasks.md) · [Scoring](docs/scoring.md)

## Report an issue

Use the [issue tracker](https://github.com/Haoqin860/HIS-Hub/issues) for public catalog, scoring or tooling issues. Include the release, task ID, condition position if relevant, command and the smallest synthetic example that reproduces the problem. For a translation correction, quote the public Chinese title and the suggested English label.

Keep screenshots from hospital systems, patient information, login details, API keys, private traces, expected outputs and raw model transcripts out of public issues and pull requests. A fabricated example with the same structure is usually sufficient.

## Check a change locally

With Python 3.11 or newer, start at the repository root in a virtual environment.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m hishub check
python -m hishub audit-rules
python -m unittest discover -s tests
```

A change to catalog navigation should keep the [static index](docs/tasks.md), both homepages and the [offline Atlas](hishub/data/explorer.html) consistent. Use `python -m tools.render_catalog` to rebuild the index and maps from the checked inventory.

The released assignments, scoring rules, weights and original task IDs are versioned study data. A change that affects scientific results should describe the old and new behavior, the affected tasks and how to compare versions. Keep demonstration scores clearly labeled and separate from formal results.
