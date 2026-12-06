"""Private positive-action supervision for the pinned Qwen policy."""
import hashlib
import json
import math
import os
from pathlib import Path
import random

from .model import MODEL, REVISION, QwenPolicy
from tools.build_seed_data import RUN_ID, build_examples


SEED_RUN = "8282676b-3ad0-4e59-883b-449d23f4d953"
COHORT_SHA = "030c72d3ab880a1e0cb7660e0cb7d846f585024283e873da4a32945827bd868c"
EXAMPLES_SHA = "cbbcd72d92bbf8a5e8643a6fcda4529ad8ec74d7c9bf4a4ddff992ae4b76b46e"
CHECKPOINT = "checkpoint.safetensors"
RANK = 8
ALPHA = 8


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def verified_rows(root, release):
    cohort_bytes = Path(__file__).with_name("data").joinpath("contact-transfer-cohort.json").read_bytes()
    if _sha(cohort_bytes) != COHORT_SHA:
        raise RuntimeError("Seed cohort digest differs from the approved pilot")
    cohort = json.loads(cohort_bytes)
    if cohort["release"] != release:
        raise RuntimeError("Seed cohort release differs from the run")
    expected = {
        "mode": "seed_data", "release": release, "cohort_sha256": COHORT_SHA,
        "examples_sha256": EXAMPLES_SHA, "training_cases": 7, "examples": 56,
        "held_out_sites": 5,
    }
    try:
        directory = root / SEED_RUN
        receipt = json.loads((directory / "summary.json").read_bytes())
        sealed = (directory / "seed-examples.jsonl").read_bytes()
        if receipt != expected or _sha(sealed) != EXAMPLES_SHA:
            raise ValueError("seed seal differs")
        rows = build_examples(root, cohort)
        rebuilt = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode()
        if rebuilt != sealed or len(rows) != expected["examples"]:
            raise ValueError("verified episodes differ from seed seal")
    except Exception:
        raise RuntimeError("Private seed artifacts failed verification") from None
    return rows


def _head(torch, base):
    class OutputLoRA(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.base = base
            factory = {"device": base.weight.device, "dtype": torch.float32}
            self.a = torch.nn.Parameter(torch.empty(RANK, base.in_features, **factory))
            self.b = torch.nn.Parameter(torch.zeros(base.out_features, RANK, **factory))
            torch.nn.init.kaiming_uniform_(self.a, a=math.sqrt(5))

        def forward(self, hidden):
            logits = self.base(hidden)
            features = torch.nn.functional.linear(hidden.float(), self.a)
            delta = torch.nn.functional.linear(features, self.b) * (ALPHA / RANK)
            return logits.float() + delta

    return OutputLoRA()


def _metadata(release, smoke):
    return {
        "format": "his-gym-output-lora-v1", "model": MODEL, "revision": REVISION,
        "release": release, "seed_run": SEED_RUN, "cohort_sha256": COHORT_SHA,
        "examples_sha256": EXAMPLES_SHA, "rank": str(RANK), "alpha": str(ALPHA),
        "smoke": "true" if smoke else "false",
    }


def _checkpoint_path(output_root, checkpoint):
    if output_root is None or not isinstance(checkpoint, dict):
        raise RuntimeError("Checkpoint needs a private output root")
    run_id = checkpoint.get("run_id")
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise RuntimeError("Invalid checkpoint run ID")
    path = output_root / run_id / CHECKPOINT
    if path.is_symlink() or path.parent.is_symlink() or path.stat().st_mode & 0o077:
        raise RuntimeError("Checkpoint is not private")
    if _sha(path.read_bytes()) != checkpoint.get("sha256"):
        raise RuntimeError("Checkpoint digest mismatch")
    return path


def _verify_receipts(path, digest, metadata):
    receipt = json.loads((path.parent / "checkpoint.json").read_bytes())
    summary = json.loads((path.parent / "summary.json").read_bytes())
    smoke = metadata["smoke"] == "true"
    continuation = json.loads(metadata["continuation"]) if "continuation" in metadata else None
    epochs = summary.get("epochs")
    if continuation is None:
        if type(epochs) is not int or not 1 <= epochs <= 10:
            raise RuntimeError("Invalid seed training epochs")
        updates = 1 if smoke else epochs * 56
    else:
        updates = continuation["updates"]
    if (receipt != {**metadata, "checkpoint_sha256": digest}
            or summary.get("status") != "complete"
            or summary.get("mode") != ("train" if continuation is None else "continue_train")
            or summary.get("continuation") != continuation
            or summary.get("release") != metadata["release"]
            or summary.get("cohort_sha256") != COHORT_SHA
            or summary.get("examples_sha256") != EXAMPLES_SHA
            or summary.get("seed_run") != SEED_RUN
            or summary.get("checkpoint_sha256") != digest
            or summary.get("smoke") is not smoke
            or summary.get("weights_changed") is not True
            or summary.get("reload_equal") is not True
            or summary.get("examples") != 56
            or summary.get("updates") != updates):
        raise RuntimeError("Checkpoint lacks a matching completed training receipt")


def verify_full_seed(output_root, checkpoint, release):
    """Verify the first-round parent before initializing the GPU stack."""
    path = _checkpoint_path(output_root, checkpoint)
    with path.open("rb") as file:
        size = int.from_bytes(file.read(8), "little")
        if not 0 < size <= 65536:
            raise RuntimeError("Invalid seed checkpoint header size")
        metadata = json.loads(file.read(size)).get("__metadata__")
    if metadata != _metadata(release, False):
        raise RuntimeError("Feedback requires a full initial seed checkpoint")
    _verify_receipts(path, checkpoint["sha256"], metadata)


def load_checkpoint(policy, output_root, checkpoint, release, *, allow_smoke=False,
                    expected_arm="seed-sft"):
    return _load_checkpoint(policy, output_root, checkpoint, release,
                            allow_smoke=allow_smoke, require_complete=True,
                            expected_arm=expected_arm)


def _load_checkpoint(policy, output_root, checkpoint, release, *, allow_smoke,
                     require_complete, expected_arm="seed-sft"):
    from safetensors import safe_open

    if not release:
        raise RuntimeError("Checkpoint release is required")
    path = _checkpoint_path(output_root, checkpoint)
    head = _head(policy.torch, policy.model.lm_head)
    with safe_open(str(path), framework="pt", device="cpu") as file:
        metadata = file.metadata() or {}
        base_metadata = {key: value for key, value in metadata.items() if key != "continuation"}
        valid = [_metadata(release, False)]
        if allow_smoke and expected_arm == "seed-sft":
            valid.append(_metadata(release, True))
        if "continuation" in metadata:
            continuation = json.loads(metadata["continuation"])
            arm = continuation["arm"]
            if arm not in {"static-control", "feedback"}:
                raise RuntimeError("Invalid continuation arm")
        else:
            arm = "seed-sft"
        if base_metadata not in valid or arm != expected_arm:
            raise RuntimeError("Checkpoint lineage or experiment scope mismatch")
        if require_complete:
            _verify_receipts(path, checkpoint["sha256"], metadata)
        if set(file.keys()) != {"a", "b"}:
            raise RuntimeError("Unexpected checkpoint tensors")
        with policy.torch.no_grad():
            for name, weight in (("a", head.a), ("b", head.b)):
                value = file.get_tensor(name)
                if (value.shape != weight.shape or value.dtype != weight.dtype
                        or not value.isfinite().all()):
                    raise RuntimeError("Invalid checkpoint tensor")
                weight.copy_(value)
    policy.model.lm_head = head.requires_grad_(False).eval()
    return head


def _append_target(torch, prompt, target):
    """Extend the inference prefix with text-only teacher-forced tokens."""
    start = prompt.input_ids.shape[1]
    text_fields = {"attention_mask": 1, "mm_token_type_ids": 0, "token_type_ids": 0}
    for key, fill in text_fields.items():
        if key in prompt:
            field = prompt[key]
            if field.shape != prompt.input_ids.shape:
                raise RuntimeError("Processor returned an unexpected token field shape")
            suffix = field.new_full(target.shape, fill)
            prompt[key] = torch.cat((field, suffix), dim=1)
    prompt["input_ids"] = torch.cat((prompt.input_ids, target), dim=1)
    return start


def _features(policy, row):
    torch = policy.torch
    png = Path(row["image"]).read_bytes()
    if _sha(png) != row["image_sha256"]:
        raise RuntimeError("Training frame digest mismatch")
    with torch.no_grad():
        prompt = policy.encode_prompt(row["role"], row["instruction"], png, row["history"])
        tokenizer = policy.processor.tokenizer
        action = json.dumps(row["action"], ensure_ascii=False, separators=(",", ":"))
        end = tokenizer.convert_tokens_to_ids("<|im_end|>")
        if tokenizer.convert_ids_to_tokens(end) != "<|im_end|>":
            raise RuntimeError("Pinned assistant terminator is unavailable")
        tokens = tokenizer.encode(action, add_special_tokens=False)
        target = prompt.input_ids.new_tensor([tokens + [end]])
        start = _append_target(torch, prompt, target)
        states = policy.model.model(**prompt, use_cache=False, return_dict=True).last_hidden_state
        hidden = states[:, start - 1:-1, :].clone()
    return hidden, target


def train(project, output_root, evidence, config, emit):
    settings = config["training"]
    smoke = settings["smoke"]
    epochs = settings.get("epochs", 1)
    lr = settings.get("learning_rate", 0.001)
    if (type(smoke) is not bool or type(epochs) is not int or not 1 <= epochs <= 10
            or type(lr) not in (float, int) or not 0 < lr <= 0.01
            or "checkpoint" in config["model"]):
        raise RuntimeError("Invalid seed training configuration")
    release = config["release"]
    rows = verified_rows(output_root, release)
    emit(step=2)
    policy = QwenPolicy(project, config["model"], config["seed"])
    emit(step=3)
    torch = policy.torch
    policy.model.requires_grad_(False)
    base = policy.model.lm_head
    head = _head(torch, base)
    order = list(range(len(rows)))
    shuffle = random.Random(config["seed"])
    plan = []
    for _ in range(1 if smoke else epochs):
        shuffle.shuffle(order)
        plan.extend(rows[index] for index in (order[:1] if smoke else order))
    losses, hidden = _fit(policy, head, plan, lr, emit)
    with torch.no_grad():
        changed_logits = not torch.equal(head(hidden).cpu(), base(hidden).float().cpu())
    if not changed_logits:
        raise RuntimeError("The learned adapter did not change the action logits")
    summary = {
        "mode": config["mode"], "seed": config["seed"], "smoke": smoke,
        "epochs": 1 if smoke else epochs, "learning_rate": lr,
    }
    return _save(policy, head, hidden, losses, output_root, evidence,
                 _metadata(release, smoke), summary, emit)


def _fit(policy, head, plan, lr, emit):
    torch = policy.torch
    optimizer = torch.optim.AdamW((head.a, head.b), lr=lr, weight_decay=0)
    emit(phase="train", step=0, of=len(plan), unit="updates")
    losses = []
    for row in plan:
        try:
            hidden, target = _features(policy, row)
        except Exception:
            raise RuntimeError("Private action features could not be encoded") from None
        optimizer.zero_grad(set_to_none=True)
        logits = head(hidden)
        loss = torch.nn.functional.cross_entropy(logits.flatten(0, 1), target.flatten())
        if not loss.isfinite():
            raise RuntimeError("Nonfinite action loss")
        loss.backward()
        gradients = (head.a.grad, head.b.grad)
        if any(g is None or not g.isfinite().all() for g in gradients):
            raise RuntimeError("Nonfinite or missing output adapter gradient")
        if not any(g.count_nonzero() for g in gradients):
            raise RuntimeError("Zero output adapter gradient")
        optimizer.step()
        losses.append(loss.item())
        emit(step=len(losses), m={"loss": losses[-1]})
    if not head.b.count_nonzero() or not all(w.isfinite().all() for w in (head.a, head.b)):
        raise RuntimeError("The output adapter did not acquire finite learned weights")
    return losses, hidden[:, -1:].clone()


def _save(policy, head, hidden, losses, output_root, evidence, metadata, summary, emit):
    from safetensors.torch import save_file

    torch = policy.torch
    with torch.no_grad():
        expected = head(hidden).cpu()
    emit(phase="export", step=0, of=3, unit="files")
    path = evidence / CHECKPOINT
    temp = path.with_suffix(".tmp")
    save_file({"a": head.a.detach().cpu(), "b": head.b.detach().cpu()},
              str(temp), metadata=metadata)
    temp.chmod(0o600)
    os.replace(temp, path)
    digest = _sha(path.read_bytes())
    arm = summary.get("continuation", {}).get("arm", "seed-sft")
    release = metadata["release"]
    reloaded = _load_checkpoint(policy, output_root, {"run_id": evidence.name, "sha256": digest},
                                release, allow_smoke=summary["smoke"], require_complete=False,
                                expected_arm=arm)
    with torch.no_grad():
        actual = reloaded(hidden).cpu()
        equal = (torch.equal(head.a, reloaded.a) and torch.equal(head.b, reloaded.b)
                 and torch.allclose(expected, actual, rtol=1e-6, atol=1e-6))
    if not equal:
        raise RuntimeError("Reloaded adapter differs from the trained policy")
    emit(step=1)
    receipt = {**metadata, "checkpoint_sha256": digest}
    (evidence / "checkpoint.json").write_text(json.dumps(receipt, indent=2) + "\n")
    emit(step=2)
    summary.update({
        "status": "complete", "release": release, "seed_run": SEED_RUN,
        "cohort_sha256": COHORT_SHA, "examples_sha256": EXAMPLES_SHA,
        "checkpoint_sha256": digest, "updates": len(losses), "examples": 56,
        "first_loss": losses[0], "last_loss": losses[-1],
        "weights_changed": True, "reload_equal": True,
    })
    _write_summary(evidence, summary)
    emit(step=3, m={"updates": len(losses), "loss": losses[-1]})
    return summary


def _write_summary(evidence, summary):
    (evidence / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


def _sample_stream(rows, seed):
    order = list(range(len(rows)))
    rng = random.Random(seed)
    while True:
        rng.shuffle(order)
        for index in order:
            yield rows[index]


def continue_train(project, output_root, evidence, config, emit):
    from .feedback import select_feedback

    settings = config["training"]
    arm, updates = settings["arm"], settings["updates"]
    lr = settings.get("learning_rate", 0.001)
    release, seed = config["release"], config["seed"]
    if (config["mode"] != "continue_train" or arm not in {"static-control", "feedback"}
            or type(updates) is not int or not 2 <= updates <= 560 or updates % 2
            or type(lr) not in (float, int) or not 0 < lr <= 0.01
            or "checkpoint" in config["model"] or settings.get("smoke", False) is not False):
        raise RuntimeError("Invalid matched continuation settings")
    parent = settings["seed_checkpoint"]
    rows, selection = select_feedback(output_root, settings["rollout_run_id"], parent, release)
    sealed = output_root / selection["rollout_run_id"] / "feedback-selection.json"
    if (not sealed.is_file() or sealed.is_symlink()
            or json.loads(sealed.read_bytes()) != selection
            or settings.get("feedback_sha256", selection["feedback_sha256"]) != selection["feedback_sha256"]):
        raise RuntimeError("Feedback selection differs from the completed sampling receipt")
    continuation = {
        "arm": arm, "seed_checkpoint": parent, "rollout_run_id": selection["rollout_run_id"],
        "feedback_sha256": selection["feedback_sha256"], "updates": updates,
        "seed": seed, "learning_rate": lr, "schedule": "alternating-v1",
        "seed_updates": updates if arm == "static-control" else updates // 2,
        "feedback_updates": 0 if arm == "static-control" else updates // 2,
    }
    summary = {
        "mode": "continue_train", "release": release, "seed": seed, "smoke": False,
        "learning_rate": lr, "continuation": continuation, "feedback_selection": selection,
    }
    if not rows:
        emit(step=2)
        emit(phase="export", step=0, of=1, unit="files")
        summary.update(status="insufficient_feedback", updates=0)
        _write_summary(evidence, summary)
        emit(step=1, m={"updates": 0, "eligible_episodes": 0})
        return summary

    seed_rows = verified_rows(output_root, release)
    emit(step=2)
    policy = QwenPolicy(project, config["model"], seed)
    policy.model.requires_grad_(False)
    head = load_checkpoint(policy, output_root, parent, release)
    policy.model.lm_head = head.base
    head.a.requires_grad_(True)
    head.b.requires_grad_(True)
    initial = (head.a.detach().clone(), head.b.detach().clone())
    emit(step=3)
    seed_stream = _sample_stream(seed_rows, seed)
    feedback_stream = _sample_stream(rows, seed + 1)
    plan = []
    for index in range(updates):
        seed_row = next(seed_stream)
        plan.append(next(feedback_stream) if arm == "feedback" and index % 2 else seed_row)
    losses, hidden = _fit(policy, head, plan, lr, emit)
    if all(policy.torch.equal(before, after) for before, after in zip(initial, (head.a, head.b))):
        raise RuntimeError("Continuation did not change the parent adapter weights")
    metadata = {
        **_metadata(release, False),
        "continuation": json.dumps(continuation, sort_keys=True, separators=(",", ":")),
    }
    return _save(policy, head, hidden, losses, output_root, evidence, metadata, summary, emit)
