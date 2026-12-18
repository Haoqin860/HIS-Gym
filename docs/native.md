# Legacy native bridge · operator guide

[Home](../README.md) · [Catalog](catalog.md) · [Agent interface](agents.md) · [Scoring](scoring.md)

> **Scope** · This compatibility guide covers the 20 original GUI selectors from v0.1. The [current 500-task allocation](catalog.md) uses its own controlled operator installation. Historical site instances and selectors below are separate from the current 1,856 conditions.

HIS-Hub has two deployment families. **DX24** contains four software configurations and **H30** contains five. OpenHIS appears in both. Each configuration has six virtual hospitals. They represent community, secondary general, tertiary general, traditional Chinese medicine, maternal and child health, and rehabilitation settings.

| Environment | Stack recorded in the deployment inventory | Sites | Historical instances | Legacy GUI cases |
| --- | --- | ---: | ---: | ---: |
| `dx24/carecode` | CareCode OpenHMIS · Payara / MySQL | 6 | 36 | 0 |
| `dx24/gnuhealth` | GNU Health 5.0.6 · Tryton 7.0.58 / Sao 7.0.59 | 6 | 183 | 2 |
| `dx24/openclinicga` | OpenClinic GA · Tomcat / MySQL / Orthanc | 6 | 36 | 0 |
| `dx24/openhis` | OpenHIS · web client / API / PostgreSQL | 6 | 273 | 0 |
| `h30/bahmni` | Bahmni · OpenMRS 2.5.14 component | 6 | 120 | 0 |
| `h30/marley` | Marley · Frappe 15.122.0 / ERPNext 15.122.0 / Healthcare 15.2.4 | 6 | 183 | 7 |
| `h30/openhis` | OpenHIS 2.0.8 with project extensions | 6 | 339 | 0 |
| `h30/openhospital` | OpenHospital Core / Swing 1.15.1 · API 0.1.0 | 6 | 256 | 11 |
| `h30/ozone` | Ozone · OpenMRS 2.7.7 component | 6 | 91 | 0 |
| **Total** | **8 products** | **54** | **1,517** | **20** |

Historical instances can have API or other native evidence. A zero in the last column means that v0.1 offers no native GUI selector there. Profiles describe the research deployment. They do not install the nine upstream systems.

**Files.** [Environment stacks](../hishub/data/environments.json) · [All 54 site IDs and component digests](../hishub/data/hospitals.csv) · [Historical scope](../hishub/data/frozen_bindings.csv) · [GUI selectors](../hishub/data/native_cases.csv)

## 1. Public preflight

The bridge uses a [fixed research snapshot](https://github.com/Haoqin860/HIS-Hub/tree/92019e258f1367b84896cb6d3e8d9113632c90a2). Download it to a separate directory. The public check works without the hospital installation. Run these commands from the kit’s repository root on Linux or macOS.

```bash
python -m pip install .
mkdir -p runs
export HIS_SOURCE="$(mktemp -d "$PWD/runs/legacy.XXXXXXXX")"
rev=92019e258f1367b84896cb6d3e8d9113632c90a2
curl -fsSL "https://codeload.github.com/Haoqin860/HIS-Hub/tar.gz/$rev" \
  -o "$HIS_SOURCE/source.tar.gz"
tar -xzf "$HIS_SOURCE/source.tar.gz" -C "$HIS_SOURCE" --strip-components=1
python -m hishub native-check --source "$HIS_SOURCE"
python -m hishub list native --search gnuhealth
```

Expect `source_verified` equal to **20**. The bridge copies only the [locked source files](../hishub/data/adapter-lock.json) to a private temporary directory. It verifies file hashes before importing them, then checks the public task, site, starting surface, adapter digest and case identity against both original registries. The command does not contact any hospital.

## 2. Controlled-site checks

The following steps apply only to an authorized operator **on the provisioned Linux host**. The public package excludes native databases, original cards with patient values, role material, user directories and third-party runtime binaries. A new installation of an upstream product alone is insufficient. Use the [practice track](agents.md) if these assets are unavailable.

Set `HIS_ROOT` to the existing operator root containing the frozen release under `benchmarks/`, the original asset layout, and the installed adapter dependencies. Keep all source and runtime mounts under operator control. The historical manifest references absolute host paths. Copying only its index to a new machine does not relocate those objects.

```bash
release=his-gym-preflight-r81455a73371a9c08-20261201
python -m hishub native-check --source "$HIS_SOURCE" \
  --bundle "$HIS_ROOT/benchmarks/$release" --hash
```

The check pins the top-level manifest, verifies the two recovery indexes, joins their site IDs and component digests, then reads unique recovery files. With `--hash` it compares all file hashes. Without it the check covers readability and declared sizes where present. [The release-time audit](../hishub/data/integrity.json) matched **1,664 unique files across 54 sites**. It did not test service availability, account privileges or GUI reachability. The native command rechecks the manifest and the selected case's initial state.

| Product | Additional dependencies on this deployment | Initial surface |
| --- | --- | --- |
| OpenHospital | Pinned distribution and JRE, MariaDB tools, staged CJK font, Xvfb, ffmpeg and X11/XTest. Use `HIS_GYM_XVFB` for an operator-provided executable. | Main menu |
| GNU Health | Native PostgreSQL tools, provisioned service user, Python 3.12 ABI and packaged Tryton / Sao runtime, Firefox and GeckoDriver. The runtime preparer can stage a host-local cache. | Sao workbench |
| Marley | Original Frappe site resources, isolated MariaDB and Redis, bubblewrap and Firefox / GeckoDriver. The notes case also needs the pinned CJK font. | Patient or encounter chart |

Use a disposable evaluation host with adequate operator-controlled scratch and evidence space. Native screenshots stay within this host. Historical paths and identifiers remain unchanged so that the locked digests are reproducible. Confirm that the host permits the existing sandbox isolation and that no live hospital services are connected. Run each policy client as trusted operator code with a separately isolated inference service.

## 3. Run one selector before a suite

```bash
python -m hishub native --source "$HIS_SOURCE" --root "$HIS_ROOT" \
  --case openhospital --steps 100 --seconds 420 \
  --agent "python examples/finish.py" --out runs/native-link
```

Inspect the private summary for a clean teardown and an independent zero. A null score indicates an unavailable attempt. Resolve that condition and record the failed attempt before scheduling model comparisons.

```bash
python -m hishub suite --track native --source "$HIS_SOURCE" --root "$HIS_ROOT" \
  --cases openhospital marley --steps 100 --seconds 420 \
  --agent "python examples/vision_agent.py" --model-label "$HISHUB_MODEL" \
  --out runs/native-pair
```

Omit `--cases` to run all 20 selectors serially. The full run spans different task types and initial screens. OpenHospital starts at the menu while Marley contact tasks start at a chart. These two attempts do not isolate the difficulty of editing alone.

Each case starts with a separate restoration, exact fingerprint check and scoped login. The policy receives screenshots via the same [action protocol](agents.md) as the practice track. The original adapters handle GUI input, verification and cleanup. A native cleanup failure blocks further launches in that suite. Review the private episode evidence before retrying.

## What has been checked

The two fixed registries cover 18 general cases and 2 lab cases. Historical native reference checks included a correct attempt, a negative control and a reset replay for each. These 60 controls test the case implementations. They are separate from model results, from the public synthetic controls and from narrower chart-only comparisons. v0.1 release validation checked the public bridge against the pinned source and the deployment files against their checksums. It did not repeat live native model episodes through the new command.
