"""Runs inside one isolated cold restore. Never initialize a site or a login."""

import importlib.util
import json
import os
import sys


def main():
    import pilot_marley_note as notes

    out = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    with open(os.devnull, "w") as sink:
        os.dup2(sink.fileno(), sys.stdout.fileno())
    os.umask(0o077)
    phase = "startup"
    spec = importlib.util.spec_from_file_location("marley_native", "/native_mysql_worker.py")
    base = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(base)
    try:
        req = json.loads(sys.stdin.readline())
        notes._require(set(req) == {"operation", "note"} and req["operation"] == "probe", "probe")
        phase = "database"

        def serve(cfg, env, password, sql, reset, fingerprint, initial):
            nonlocal phase
            phase = "schema"
            notes._require(len(initial) == 806 and sql("SELECT @@datadir") == "/work/data/", "schema")
            digest = notes._sha(json.dumps(initial, sort_keys=True).encode())
            phase = "anchor"
            oracle = notes._NoteOracle(sql, base.DB, req["note"])
            notes._require(oracle.before == oracle.protected() and not oracle.committed(), "anchor")
            return digest

        answers = []

        def measure(*args):
            answers.append(serve(*args))

        base.from_marley = measure
        base.main()
        notes._require(len(answers) == 1, "results")
        result = {"value": answers[0]}
    except Exception:
        result = {"error": "recording_" + phase}
    finally:
        for proc in reversed(base.children):
            base.stop(proc)
    notes._send(out, result)
    out.close()


if __name__ == "__main__":
    main()
