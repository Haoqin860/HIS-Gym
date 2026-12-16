"""Restore the original H30 card and database under the original pilot restrictions."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import tempfile
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from hisgym.bundle import digest, require

from . import profile_material as pm

PILOT_PINS = {
    "marley.py": "c9441ef704477b4f67f4da7a207cd259acb86ae586df10eb0234c3c39ff85893",
    "marley_note.py": "a5b471eefae5302fd3b174994e07b8e63d5f683ff2fb886131eab2f7f0fc79e8",
    "openhospital.py": "5d1e06d0b6dd31e72b80dfc16d42f90189393f3dd9c480bf611c1d87e0f759df",
    "openhospital_lab.py": "56b473dad6fb7e924f3dabbcf50b26669466a3a0e8ea122dd65847d657239f50",
    "runner.py": "b5380370e33c1aa490424647c5f533036a9c9fdeaa49a564b4ce609186873da8",
}


@dataclass(frozen=True, repr=False)
class Instance:
    product: str
    profile: int
    hospital: str
    source: str
    card_sha: str
    cold_sha: str
    binding: str
    cold: Path
    given: dict

    def note(self):
        require(self.product == pm.M, "recording_product")
        return dict(
            patient=self.given["patient_id"],
            practitioner=self.given["practitioner"],
            reference_doc="Patient Encounter",
            reference_name=self.given["source_encounter"],
            note=self.given["note_text"],
        )

    def actor(self):
        require(self.product == pm.M, "recording_product")
        return "hisgym." + self.hospital.lower() + ".notes@example.invalid"


def original(root, product, profile, binding, materials):
    require(product in pm.TASKS and type(profile) is int and 1 <= profile <= 6, "recording_identity")
    from pilot import runner

    for name, pin in PILOT_PINS.items():
        require(digest(Path(runner.__file__).resolve().with_name(name)) == pin, "recording_pilot")
    details, stamp, cold, card = pm.match(root, product, profile, materials)
    require(stamp == binding and cold and details["line"] and details["same_id"], "recording_cold")
    if product == pm.M:
        require(details["one_cold"], "recording_note_material")
    else:
        require(all(details[k] for k in ("time", "ascii", "original_material")), "recording_lab_material")
    selected, books = materials
    mapping, pin, _ = selected[product, profile]
    blob = books[product][1][mapping["source_line"] - 1]
    hospital = f"H30-{product.upper()}-P{profile:02d}"
    item = Instance(
        product,
        profile,
        hospital,
        card["task_id"],
        sha256(blob).hexdigest(),
        pin,
        stamp,
        cold,
        card["learner_input"]["public_instruction"]["given"],
    )
    require(
        item.source.startswith(hospital + "-") and item.source == mapping["source_card"].removeprefix("h30/"),
        "recording_card",
    )
    return item


def lab_module(item, baseline):
    """Load unedited pilot privately. Set only the site-specific input constants."""
    from pilot import openhospital_lab as lab

    path = Path(lab.__file__).resolve()
    require(
        item.product == pm.O
        and digest(path) == PILOT_PINS[path.name]
        and re.fullmatch(r"[0-9a-f]{64}", baseline),
        "recording_lab_pin",
    )
    spec = importlib.util.spec_from_file_location("pilot._site_lab", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    require(m.Adapter.same_name is False and m.Adapter.derivation == "unchanged", "recording_lab_derivation")
    m.SOURCE = "h30/" + item.source
    m.CARD = item.card_sha
    m.DUMP = item.cold_sha
    m.ORIGINAL = baseline
    m.Adapter.source_case_id = m.SOURCE
    m.Adapter.source_card_sha = m.CARD
    m.Adapter.fixture_sha = m.DUMP
    m.Adapter.case_id = m.SOURCE + "-gui-value-v1"
    m.Adapter.derived_projection_sha = baseline
    return m


def notes_process(adapter, item, worker):
    """Use a new mount, network and PID namespace per cold restore."""
    from pilot import marley, marley_note

    root = adapter.root
    marley._check_work_directory(root, adapter.work)
    require(
        item.product == pm.M
        and marley._CONTACT_CASES[f"p{item.profile:02d}-contact"].hospital == item.hospital,
        "recording_marley_site",
    )
    adapter.scratch = tempfile.TemporaryDirectory(prefix="marley-", dir=adapter.work)
    sandbox = Path(adapter.scratch.name)
    sibling = root.parent / "yangwang"
    preflight = root / "benchmarks/his-gym-preflight-20261201/h30"
    legacy = preflight / "native_mysql_worker.py"
    require(
        digest(legacy) == marley.WORKER_SHA and digest(item.cold) == item.cold_sha, "recording_marley_pin"
    )
    template = sibling / "marley-hospitals/h01"
    runtime = preflight / "marley"
    app = marley._cached_runtime(
        runtime / "cache-location-private.json",
        marley.APP_CACHE_SHA,
        {
            "apps": sibling / "five-his-marley-task-rebind-20261120/executors/marley-task-v1/bench/apps",
            "deps": template / "bench/env/lib/python3.12/site-packages",
        },
    )
    engine = marley._cached_runtime(
        runtime / "engine-location-private.json",
        marley.ENGINE_CACHE_SHA,
        {"engine": root / "runtime/cpu-jail/usr", "redis": template / "runtime/redis-server"},
    )
    assets = template / "bench/sites/assets"
    browser = marley._browser_runtime(root)
    marley_note._stage_cjk_font(root, sandbox)
    mounts = {
        **{Path(path): path for path in ("/usr", "/etc", "/lib", "/lib64", "/proc")},
        engine["engine"]: "/engine",
        engine["redis"]: "/runtime/redis-server",
        item.cold: "/cold/input.gz",
        legacy: "/native_mysql_worker.py",
        Path(marley.__file__).resolve(): "/pilot_marley.py",
        Path(marley_note.__file__).resolve(): "/pilot_marley_note.py",
        worker: "/entry.py",
        app["apps"]: "/apps",
        assets: "/assets",
        app["deps"]: "/deps",
        browser / "opt/firefox": "/opt/firefox",
        browser / "usr/bin/geckodriver": "/driver/geckodriver",
        sandbox / "fonts": "/usr/local/share/fonts",
    }
    for name in ("frappe", "erpnext", "healthcare"):
        public = (assets / name).resolve(strict=True)
        require(public.is_relative_to(template.resolve()), "recording_assets")
        mounts[public] = str(public)
    (sandbox / "private.json").write_text('{"family":"marley"}', encoding="utf-8")
    cmd = [
        sibling / "his-remote-desktop-20261116/runtime/usr/bin/bwrap",
        "--unshare-user",
        "--unshare-net",
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
        "--new-session",
        "--die-with-parent",
        "--uid",
        "65534",
        "--gid",
        "65534",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "PYTHONDONTWRITEBYTECODE",
        "1",
    ]
    for src, dst in mounts.items():
        cmd.extend(("--ro-bind", src, dst))
    cmd.extend(
        (
            "--symlink",
            "usr/bin",
            "/bin",
            "--symlink",
            "usr/sbin",
            "/sbin",
            "--dev",
            "/dev",
            "--tmpfs",
            "/dev/shm",
            "--tmpfs",
            "/tmp",
            "--bind",
            sandbox,
            "/work",
            "--chdir",
            "/work",
            "--",
            "/usr/bin/python3",
            "-Bu",
            "/entry.py",
        )
    )
    adapter.process = subprocess.Popen(
        cmd,
        cwd=sandbox,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        start_new_session=True,
    )


def witness(item, baseline):
    from hisgym.rubric import fingerprint

    case_id = "h30/" + item.source
    if item.product == pm.O:
        lab = lab_module(item, baseline)
        case_id = lab.Adapter.case_id
        initial = lab.Adapter.initial_pin()
    else:
        initial = baseline
    return initial, fingerprint([case_id, item.card_sha, item.cold_sha, baseline, initial])
