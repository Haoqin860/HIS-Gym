"""Boot one original note using the pinned role, application and native verifier.

Only the immutable site identifiers and file/projection pins vary. This program
is run inside a per-episode namespace, never in the operator interpreter.
"""

import importlib.util
import json
import os
import re
import sys
from pathlib import Path


def bind(module, settings):
    i = settings["profile"]
    module._require(type(i) is int and 2 <= i <= 6, "Marley invalid profile")
    hospital = f"H30-MARLEY-P{i:02d}"
    module._require(
        set(settings) == {"profile", "source", "baseline", "card", "cold"}
        and settings["source"].startswith(hospital + "-")
        and all(re.fullmatch("[a-f0-9]{64}", settings[k]) for k in ("baseline", "card", "cold")),
        "Marley note identity mismatch",
    )
    module.HOSPITAL = hospital
    module.SOURCE = settings["source"]
    module.ACTOR = f"hisgym.{hospital.lower()}.notes@example.invalid"
    module.BASELINE_SHA = settings["baseline"]
    module.CARD_SHA = settings["card"]
    module.COLD_SHA = settings["cold"]


def main():
    import pilot_marley_note as impl

    out = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    with open(os.devnull, "w") as sink:
        os.dup2(sink.fileno(), sys.stdout.fileno())
    os.umask(0o077)
    spec = importlib.util.spec_from_file_location("marley_native", "/native_mysql_worker.py")
    base = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(base)
    try:
        req = json.loads(sys.stdin.readline())
        impl._require(req["operation"] == "restore", "Marley missing restore")
        bind(impl, req.pop("settings"))

        def serve(cfg, env, password, sql, reset, fingerprint, initial):
            return impl._run_native(base, env, password, sql, initial, req, out)

        base.from_marley = serve
        base.main()
    except Exception as exc:
        stage = impl.marley._native_phase(Path("/work"))
        code = (
            str(exc)
            if isinstance(exc, (RuntimeError, TimeoutError)) and str(exc).startswith("Marley ")
            else f"Marley note {stage} failed ({type(exc).__name__})"
        )
        impl._send(out, {"error": code})
    finally:
        for proc in reversed(base.children):
            base.stop(proc)
        out.close()


if __name__ == "__main__":
    main()
