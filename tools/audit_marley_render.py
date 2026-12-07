"""Check the native Save label using an audited reference screenshot, without exporting pixels."""
import hashlib
import io
from pathlib import Path
import sys

from pilot.marley import CJK_FONT_SHA, GUI_REVISION, SCORE_REVISION, SCORE_SETTLE_SECONDS
from tools.audit_gui_runs import audit_episode, json_lines, protected_state, read_json, require


# Foreground mask of 保存 in the pinned native Firefox before committing the P01 source demo.
# The missing-glyph cells in the prior rendering give a different mask.
SAVE_LABEL_MASK = "87f93c13f68bd037c95da4e6da66d45c6463b2ceb316573644d107c45112fd7c"


def verify_save_label(folder, project):
    try:
        from PIL import Image
    except ImportError:
        sys.path.insert(0, str(project / "envs/qwen35-4b-v1/site-packages"))
        from PIL import Image
    trace = json_lines((folder / "steps.jsonl").read_bytes())
    require(len(trace) >= 2 and trace[-1]["action"]["type"] == "finish"
            and trace[-2]["action"]["type"] == "click", "Native pre-save frame is missing")
    step = trace[-2]
    raw = (folder / step["screenshot"]).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == step["sha256"], "Native pre-save frame was modified")
    x, y = step["action"]["x"], step["action"]["y"]
    with Image.open(io.BytesIO(raw)) as image:
        face = image.convert("L").crop((x-19, y-9, x+20, y+9))
        mask = bytes(pixel >= 120 for pixel in face.tobytes())
    require(hashlib.sha256(mask).hexdigest() == SAVE_LABEL_MASK, "Native Chinese Save label did not render")


def certify_render(project, folder, names):
    summary = read_json(folder / "summary.json")
    exports = {r["episode"]: r for r in json_lines((folder / "rollouts.jsonl").read_bytes())}
    require(summary["mode"] == "reference" and len(names) == len(set(names)), "Reference inventory differs")
    for name in names:
        case = summary["cases"][name]
        require(case["ready"] and case["scores"] == [1,0,1], "Three reference controls are required")
        for trial, reward in enumerate((1,0,1), start=1):
            directory = f"{name.replace(':','--')}-{trial:02d}"
            episode_root = folder / directory
            episode = read_json(episode_root / "episode.json")
            require(episode["case_id"] == case["case_id"] and episode["initial_sha256"] == case["initial_sha256"]
                    and episode["mode"] == "reference" and episode["status"] == "scored"
                    and episode["negative_control"] is (trial == 2) and episode["cleanup_complete"],
                    "Native calibration identity or control differs")
            metrics, verifier = audit_episode(episode_root, episode, exports[directory])
            provenance = verifier["provenance"]
            expected_reason = "contact_corrected" if reward else "different_mobile_committed"
            require(metrics["independent_score"] == reward and verifier["reason"] == expected_reason
                    and protected_state("marley", verifier) == "preserved"
                    and provenance["gui_revision"] == GUI_REVISION
                    and provenance["staged_cjk_font_sha256"] == CJK_FONT_SHA
                    and provenance.get("score_revision") == SCORE_REVISION
                    and provenance.get("observation_delay_seconds") == SCORE_SETTLE_SECONDS
                    and provenance.get("observed_delay_seconds", 0) >= SCORE_SETTLE_SECONDS,
                    "Reference font, role, native state or sealed score differs")
            verify_save_label(episode_root, project)
    return {"reference_run": folder.name, "cases": len(names), "controls": len(names)*3,
            "native_save_glyph_sha256": SAVE_LABEL_MASK, "font_sha256": CJK_FONT_SHA,
            "gui_revision": GUI_REVISION, "score_revision": SCORE_REVISION,
            "observation_delay_seconds": SCORE_SETTLE_SECONDS}
