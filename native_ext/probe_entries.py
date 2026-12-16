"""Double cold-read, fresh disposable database each time, before creating any GUI role."""

import json
import os
import re
import shutil
import tempfile
import traceback
from pathlib import Path

from hisgym.bundle import require
from hisgym.rubric import fingerprint
from pilot import marley_note as mn
from pilot import openhospital_lab as oh
from pilot.__main__ import PROJECT, emit

from . import entry_environment as env
from . import profile_material as pm
from .recovery import enforce_idle

PINS = {
    "marley": [
        "81c17c2515b965292b0e6e48c925aea9a4a48de99411ae48b0039f0b13a1d0be",
        "b4871091f1a4258ff1f6a1a33c936c8476a67ea9476dc439f0d76e253a9a39e3",
        "0f3ced934c2add04f4b7091cbdb7b9330a7194bcadc6f8428c810d4a61dc7ee1",
        "2c80bf183162ce1ffae56f149c59b7d28e12e5a9cb4314bfca8ad88e9f7be6aa",
        "90ebd7bdb6279aec488498858a8b24130b694a6b43be9c55e6891eb4d0af49a0",
        "27fc8cc7c9aeb59cd841ec9589ca9b501c2e1299ac6de485be1aa00c5b500807",
    ],
    "openhospital": [
        "4c3aa6ec70c7e414b86a070c83cb5a8e27cd53c6f0b1078f6f9afebb02a406b2",
        "ef7b2279475b25e8dca7c07e3a065af77e8b0172c6b355e8691b868706b86dd2",
        "8c5234f73a1e5c558a0e77ef21ec4f33f42539dbb14e28619e150f63c25d5487",
        "d43f676dda7f5295c535dce3600a8b0e0229c3b9ea15a54c0ff101d2a6631316",
        "c1ec0eff7348d6a00d7a00d20d0d8794833303d086f172bb043bd0cb7e469dc1",
        "08ed7da2f8098271f8a51726be6a27c21fa6dc15969f1f61ed703cb217310295",
    ],
}


class ProjectionReady(Exception):
    pass


def laboratory(item, work):
    # Original state validation occurs in the pinned lab implementation. A private
    # instance holds the measured checksum only while evaluating the static guard.
    m = env.lab_module(item, "0" * 64)

    class SourceCheck(m.Adapter):
        def _derive_initial(self, source):
            self.pin = m.oh.digest(m.oh.projection_bytes(source))
            m.ORIGINAL = self.pin
            require(
                self.given == item.given
                and super()._derive_initial(source) is source
                and self.decoy_id is None,
                "recording_lab_source",
            )
            require(self._snapshot() == source, "recording_lab_drift")
            # Stop here, before creating any actor, grant or derivative.
            raise ProjectionReady

    check = SourceCheck(PROJECT, work)
    try:
        check.reset()
    except ProjectionReady:
        return check.pin
    finally:
        check.close()
        require(check.session is None and not check.services, "recording_lab_cleanup")
    raise ValueError("recording_unexpected")


def notes(item, work):
    adapter = mn.Adapter(PROJECT, work)
    try:
        env.notes_process(adapter, item, Path(__file__).resolve().with_name("probe_notes.py"))
        digest = adapter._call("probe", timeout=180, note=item.note())
        require(adapter.process.wait(timeout=15) == 0, "recording_note_worker")
        return digest
    finally:
        adapter.close()
        require(adapter.process is None and adapter.scratch is None, "recording_note_cleanup")


def run(product, i, materials):
    item = env.original(PROJECT, product, i, PINS[product][i - 1], materials)
    with tempfile.TemporaryDirectory(prefix="hisg.", dir="/tmp") as temp:
        work = Path(temp) / "work"
        work.mkdir(mode=0o700)
        try:
            baseline = notes(item, work) if product == pm.M else laboratory(item, work)
        finally:
            require(not any(work.iterdir()), "recording_scratch")
    require(re.fullmatch(r"[0-9a-f]{64}", baseline), "recording_projection")
    if i == 1:
        require(baseline == (mn.BASELINE_SHA if product == pm.M else oh.ORIGINAL), "recording_p01")
    return baseline, *env.witness(item, baseline)


def main():
    os.umask(0o077)
    emit(phase="preflight", step=0, of=1, unit="checks")
    enforce_idle()
    launcher = PROJECT / "his-gym-experiments/runtime/xvfb-21.1.12-1ubuntu1.5/launch"
    if not os.getenv("HIS_GYM_XVFB") and not shutil.which("Xvfb") and os.access(launcher, os.X_OK):
        os.environ["HIS_GYM_XVFB"] = str(launcher)
    materials = pm.sources(PROJECT)
    pairs = [(p, n) for p in pm.TASKS for n in range(1, 7) if PINS[p][n - 1]]
    print(
        "COLD_CONFIG",
        json.dumps(
            dict(
                revision=os.environ["ORX_COMMIT"],
                planned=len(pairs) * 2,
                restores=2,
                inputs=fingerprint(PINS),
                gui=0,
                requests=0,
                logins=0,
            )
        ),
    )
    emit(step=1, m={"scheduled": len(pairs) * 2})
    emit(phase="rollout", step=0, of=len(pairs) * 2, unit="databases")
    rows = []
    qualified = 0
    for p, i in pairs:
        group = []
        for k in [1, 2]:
            a = dict(product=p, profile=i, restore=k, passed=False, attempted=False, clean=False)
            if k == 2 and not group:
                a["gate"] = "blocked_prior_restore"
                a["clean"] = True
            else:
                a["attempted"] = True
                try:
                    digest = run(p, i, materials)
                    require(k == 1 or group == [digest], "recording_repeat")
                    a.update(passed=True, projection=digest[0], initial=digest[1], witness=digest[2])
                    group.append(digest)
                except Exception as exc:
                    trace = traceback.extract_tb(exc.__traceback__)
                    gate = str(exc) if re.fullmatch(r"recording_[a-z_]+", str(exc)) else type(exc).__name__
                    a.update(
                        gate=gate,
                        at=[
                            [Path(x.filename).stem, x.lineno]
                            for x in trace
                            if Path(x.filename).stem
                            in {
                                "probe_entries",
                                "entry_environment",
                                "profile_material",
                                "openhospital_lab",
                                "openhospital",
                                "marley",
                                "marley_note",
                            }
                        ],
                    )
                    if gate in ("recording_scratch", "recording_lab_cleanup", "recording_note_cleanup"):
                        print("COLD_STOP", json.dumps(a))
                        raise SystemExit(1)
                enforce_idle()
                a["clean"] = True
            rows.append(a)
            print("COLD_ROW", json.dumps(a, sort_keys=True))
            emit(
                step=len(rows),
                m=dict(
                    verified=sum(r["passed"] for r in rows), unresolved=sum(not r["passed"] for r in rows)
                ),
            )
        qualified += int(len(group) == 2)
    emit(phase="export", step=0, of=1, unit="checks")
    enforce_idle()
    print(
        "COLD_AUDIT",
        json.dumps(dict(planned=len(pairs), qualified=qualified, summary=fingerprint(rows), requests=0)),
    )
    emit(step=1, m={"complete": qualified})


if __name__ == "__main__":
    main()
