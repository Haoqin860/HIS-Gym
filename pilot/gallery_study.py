"""Compare Qwen policies with and without one audited, source-site GUI example."""
import hashlib
import io
import json
from pathlib import Path
from uuid import UUID

from . import training
from .marley import CJK_FONT_SHA, GUI_REVISION
from .marley_gallery import CASES
from .model import MODEL, REVISION, ROLE_PROMPT, QwenPolicy
from .runner import write_json
from .site_study import METHOD as TRAIN_METHOD, SUPPORT, TEST as PREVIOUS_TEST, digest, evaluate_groups
from .study import load_study, require, validate_checkpoint
from tools.audit_gui_runs import audit_episode, json_lines, protected_state, read_json
from tools.build_seed_data import examples
from tools.audit_marley_render import certify_render


METHOD = "one-gui-example-v1"
ARMS = ("mixed-alone", "frozen-example", "mixed-example")
SUPPORT_CASE = SUPPORT[0]
BUDGET = 12
EDIT_INSTRUCTION = (
    "For a requested change, check the current screenshot and your actual prior actions before "
    "reporting that it was saved. Use the current task's values. If a historical example is "
    "provided, its screenshots and coordinates refer to a different episode."
)


def selector(case):
    return "marley_gallery:" + case.name


def example_rows(folder, source, expected_initial):
    directory = "marley_site--" + source.name + "-01"
    exports = [r for r in json_lines((folder / "rollouts.jsonl").read_bytes()) if r["episode"] == directory]
    require(len(exports) == 1 and exports[0]["source"] == "reference", "Source example export differs")
    run = folder / directory
    episode = read_json(run / "episode.json")
    require(episode["mode"] == "reference" and episode["negative_control"] is False
            and episode["case_id"] == source.case_id and episode["score"] == 1
            and episode["initial_sha256"] == expected_initial and episode["cleanup_complete"] is True,
            "Source example initialization or role differs")
    metrics, verifier = audit_episode(run, episode, exports[0])
    require(metrics["independent_score"] == 1 and protected_state("marley_site", verifier) == "preserved"
            and verifier["provenance"]["gui_revision"] == GUI_REVISION
            and verifier["provenance"]["staged_cjk_font_sha256"] == CJK_FONT_SHA
            and verifier["provenance"]["request_split"] == "support"
            and verifier["provenance"]["request_sha256"] == source.request_sha256
            and verifier["reason"] == "contact_corrected", "Source example failed the native verifier")
    rows = list(examples(run, json_lines((run / "steps.jsonl").read_bytes()),
                         {"case_id": source.case_id, "reference_run": folder.name}))
    require(len({r["role"] for r in rows}) == 1 and rows[-1]["action"]["type"] == "finish"
            and [r["action"]["text"] for r in rows if r["action"]["type"] == "type"] == [source.mobile],
            "Source example action trace differs")
    return rows, exports[0]["trace_sha256"]


def render_example(rows):
    from PIL import Image, ImageDraw

    clicks = [r for r in rows if r["action"]["type"] == "click"]
    require(len(clicks) >= 2, "Source example lacks two pointer observations")
    panels = []
    for row in (clicks[0], clicks[-1]):
        png = Path(row["image"]).read_bytes()
        require(hashlib.sha256(png).hexdigest() == row["image_sha256"], "Source screenshot changed")
        with Image.open(io.BytesIO(png)) as source:
            panel = source.convert("RGB")
        panel.thumbnail((760, 540), Image.Resampling.LANCZOS)
        point = row["action"]
        x = round(point["x"] * (panel.width - 1) / 999)
        y = round(point["y"] * (panel.height - 1) / 999)
        draw = ImageDraw.Draw(panel)
        draw.ellipse((x-11, y-11, x+11, y+11), outline="white", width=4)
        draw.ellipse((x-10, y-10, x+10, y+10), outline="#db2353", width=2)
        panels.append(panel)
    sheet = Image.new("RGB", (sum(p.width for p in panels) + 6, max(p.height for p in panels)), "white")
    sheet.paste(panels[0], (0, 0))
    sheet.paste(panels[1], (panels[0].width + 6, 0))
    labels = []
    for row in rows:
        action = dict(row["action"])
        if action["type"] == "type":
            require(action["text"] in row["instruction"], "Demonstration is not an instruction copy")
            action["text"] = "<value requested in that task>"
        if action["type"] == "finish":
            action = {"type": "finish"}
        labels.append(action)
    caption = ("Historical reference. Left panel: the first demonstrated click. Right panel: the final "
               "demonstrated click. Circles mark actual clicks in those source screenshots. Its source "
               "actions in time order were " + json.dumps(labels, ensure_ascii=False) + ".")
    return sheet, caption


class ExamplePolicy(QwenPolicy):
    def encode_prompt(self, role, instruction, png, prior):
        with self.image.open(io.BytesIO(png)) as frame:
            screen = frame.convert("RGB")
        content = []
        if self.show_example:
            content.extend([{"type": "text", "text": self.example_caption},
                            {"type": "image", "image": self.example_sheet}])
        content.extend([
            {"type": "text", "text": f"Current role: {role}\nCurrent task: {instruction}\n"
             f"Current episode's previous actions: {json.dumps(prior, ensure_ascii=False)}\nCurrent screenshot:"},
            {"type": "image", "image": screen},
        ])
        messages = [{"role": "system", "content": [{"type": "text", "text": ROLE_PROMPT + "\n" + EDIT_INSTRUCTION}]},
                    {"role": "user", "content": content}]
        return self.processor.apply_chat_template(messages, add_generation_prompt=True, tokenize=True,
                                                 return_dict=True, return_tensors="pt",
                                                 enable_thinking=False).to(self.model.device)


def load_mixed(policy, folder, checksum, support_run):
    from safetensors import safe_open

    saved = folder / "checkpoint.safetensors"
    info = read_json(folder / "checkpoint.json")
    parent = read_json(folder / "config.json")
    required = {"format": TRAIN_METHOD, "model": MODEL, "revision": REVISION, "reference_run": support_run,
                "source_examples_sha256": training.EXAMPLES_SHA, "rank": str(training.RANK),
                "alpha": str(training.ALPHA), "update_order_sha256": parent["update_order_sha256"]}
    require(not folder.is_symlink() and not saved.is_symlink() and saved.stat().st_mode & 0o077 == 0
            and hashlib.sha256(saved.read_bytes()).hexdigest() == checksum and info == {
                **required, "sha256": checksum, "reload_equal": True}
            and parent["source_updates"] == parent["support_updates"] == 28 and parent["updates"] == 56,
            "Mixed checkpoint provenance differs")
    head = training._head(policy.torch, policy.model.lm_head)
    with safe_open(str(saved), framework="pt", device="cpu") as stored, policy.torch.no_grad():
        require(stored.metadata() == required and set(stored.keys()) == {"a", "b"}, "Mixed adapter metadata differs")
        for key in ("a", "b"):
            tensor = stored.get_tensor(key)
            weight = getattr(head, key)
            require(tensor.dtype == weight.dtype and tensor.shape == weight.shape and tensor.isfinite().all().item(),
                    "Mixed adapter tensor differs")
            weight.copy_(tensor)
    return head.requires_grad_(False).eval()


def run(project, output, evidence, config, emit, load_adapters, adapter_digests, calibration_initial_states):
    study, study_sha, _ = load_study()
    support_run, test_run = config["support_reference_run"], config["test_reference_run"]
    checkpoint = config["mixed_checkpoint"]
    validate_checkpoint(checkpoint)
    require(set(config) == {"mode", "release", "manifest_sha256", "support_reference_run",
                            "test_reference_run", "mixed_checkpoint"}
            and config["mode"] == "gallery_transfer" and config["release"] == study["release"]
            and config["manifest_sha256"] == study["manifest_sha256"]
            and all(str(UUID(run)) == run for run in (support_run, test_run))
            and len({c.mobile for c in (*SUPPORT, *PREVIOUS_TEST, *CASES)}) == len(SUPPORT)+len(PREVIOUS_TEST)+len(CASES),
            "Experimental request or release differs")
    emit(phase="preflight", step=0, of=3, unit="checks")
    selectors = [selector(c) for c in CASES]
    source = "marley_site:" + SUPPORT_CASE.name
    modules, factories = load_adapters([source, *selectors])
    shas = adapter_digests(modules, [source, *selectors])
    initial = calibration_initial_states(output, {"release": config["release"],
            "calibration_runs": {source: support_run, **dict.fromkeys(selectors, test_run)}}, factories, shas)
    require(initial[source] not in [initial[n] for n in selectors]
            and len({initial[n] for n in selectors}) == len(CASES), "Support and test native states overlap")
    source_render = certify_render(project, output / support_run, [source])
    test_render = certify_render(project, output / test_run, selectors)
    source_rows, trace_hash = example_rows(output / support_run, SUPPORT_CASE, initial[source])
    emit(step=1)
    print(f"gallery_study={METHOD} source_episodes=1 arms={','.join(ARMS)} sites={len(CASES)} max_steps={BUDGET}", flush=True)
    policy = ExamplePolicy(project, study["model"], study["seed"])
    base = policy.model.lm_head
    policy.example_sheet, policy.example_caption = render_example(source_rows)
    description = {"source_case": SUPPORT_CASE.case_id, "source_reference_run": support_run,
                   "source_trace_sha256": trace_hash, "example_rgb_sha256": hashlib.sha256(policy.example_sheet.tobytes()).hexdigest(),
                   "caption_sha256": digest(policy.example_caption)}
    emit(step=2)
    mixed = load_mixed(policy, output / checkpoint["run_id"], checkpoint["sha256"], support_run)
    settings = {"mode": "model", "release": study["release"], "adapters": selectors, "split": "one-example-site-test",
                "attempts": 1, "seed": study["seed"], "max_steps": BUDGET, "episode_seconds": study["episode_seconds"],
                "max_new_tokens": study["model"]["max_new_tokens"], "adapter_source_sha256": {s: shas[s] for s in selectors},
                "initial_sha256": {s: initial[s] for s in selectors}, "reference_run": test_run}
    policies = {arm: {"checkpoint_sha256": None if arm == "frozen-example" else checkpoint["sha256"],
                      "show_demo": arm != "mixed-alone", "example": None if arm == "mixed-alone" else description}
                for arm in ARMS}
    write_json(evidence / "config.json", {**config, "protocol": METHOD, "study_sha256": study_sha,
                                         "comparison": settings, "example": description, "arms": policies,
                                         "source_render": source_render, "test_render": test_render})
    emit(step=3)

    def activate(arm):
        policy.show_example = policies[arm]["show_demo"]
        policy.model.lm_head = base if arm == "frozen-example" else mixed

    measured = evaluate_groups(project, evidence, settings, CASES, selector, factories, policy, policies, activate, emit)
    write_json(evidence / "comparison.json", {"protocol": METHOD, "example": description,
                                              "mixed_checkpoint": checkpoint, "arms": measured})
    emit(step=len(ARMS)+1, m={a.replace("-", "_")+"_success": r["success"] for a,r in measured.items()})
    print("GALLERY_SUMMARY " + json.dumps({a:{k:v for k,v in r.items() if k != "by_case"}
                                           for a,r in measured.items()}), flush=True)
    return 0 if all(r["cleanup"] == len(CASES) and r["independent_scores"] == len(CASES) for r in measured.values()) else 1
