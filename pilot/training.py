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


def load_checkpoint(policy, output_root, checkpoint, release, *, allow_smoke=False):
    return _load_checkpoint(policy, output_root, checkpoint, release,
                            allow_smoke=allow_smoke, require_complete=True)


def _load_checkpoint(policy, output_root, checkpoint, release, *, allow_smoke, require_complete):
    from safetensors import safe_open

    if output_root is None or not release or not isinstance(checkpoint, dict):
        raise RuntimeError("Checkpoint needs a private output root and release")
    run_id = checkpoint.get("run_id")
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise RuntimeError("Invalid checkpoint run ID")
    path = output_root / run_id / CHECKPOINT
    if path.is_symlink() or path.parent.is_symlink() or path.stat().st_mode & 0o077:
        raise RuntimeError("Checkpoint is not private")
    digest = _sha(path.read_bytes())
    if digest != checkpoint.get("sha256"):
        raise RuntimeError("Checkpoint digest mismatch")
    head = _head(policy.torch, policy.model.lm_head)
    with safe_open(str(path), framework="pt", device="cpu") as file:
        metadata = file.metadata()
        valid = [_metadata(release, False)]
        if allow_smoke:
            valid.append(_metadata(release, True))
        if metadata not in valid:
            raise RuntimeError("Checkpoint lineage or experiment scope mismatch")
        if require_complete:
            receipt = json.loads((path.parent / "checkpoint.json").read_bytes())
            summary = json.loads((path.parent / "summary.json").read_bytes())
            smoke = metadata["smoke"] == "true"
            epochs = summary.get("epochs")
            if (receipt != {**metadata, "checkpoint_sha256": digest}
                    or summary.get("status") != "complete"
                    or summary.get("mode") != "train"
                    or summary.get("release") != release
                    or summary.get("cohort_sha256") != COHORT_SHA
                    or summary.get("examples_sha256") != EXAMPLES_SHA
                    or summary.get("seed_run") != SEED_RUN
                    or summary.get("checkpoint_sha256") != digest
                    or summary.get("smoke") is not smoke
                    or summary.get("weights_changed") is not True
                    or summary.get("reload_equal") is not True
                    or summary.get("examples") != 56
                    or type(epochs) is not int or not 1 <= epochs <= 10
                    or summary.get("updates") != (1 if smoke else epochs * 56)):
                raise RuntimeError("Checkpoint lacks a matching completed training receipt")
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
    from safetensors.torch import save_file

    torch = policy.torch
    policy.model.requires_grad_(False)
    base = policy.model.lm_head
    head = _head(torch, base)
    optimizer = torch.optim.AdamW((head.a, head.b), lr=lr, weight_decay=0)
    order = list(range(len(rows)))
    shuffle = random.Random(config["seed"])
    total = 1 if smoke else epochs * len(rows)
    emit(phase="train", step=0, of=total, unit="updates")
    losses = []
    for _ in range(1 if smoke else epochs):
        shuffle.shuffle(order)
        for index in order[:1] if smoke else order:
            try:
                hidden, target = _features(policy, rows[index])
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
    with torch.no_grad():
        expected = head(hidden[:, -1:]).cpu()
        changed_logits = not torch.equal(expected, base(hidden[:, -1:]).float().cpu())
    if not changed_logits:
        raise RuntimeError("The learned adapter did not change the action logits")

    emit(phase="export", step=0, of=3, unit="files")
    path = evidence / CHECKPOINT
    temp = path.with_suffix(".tmp")
    save_file({"a": head.a.detach().cpu(), "b": head.b.detach().cpu()},
              str(temp), metadata=_metadata(release, smoke))
    temp.chmod(0o600)
    os.replace(temp, path)
    digest = _sha(path.read_bytes())
    reloaded = _load_checkpoint(policy, output_root, {"run_id": evidence.name, "sha256": digest},
                                release, allow_smoke=smoke, require_complete=False)
    with torch.no_grad():
        equal = (torch.equal(head.a, reloaded.a) and torch.equal(head.b, reloaded.b)
                 and torch.equal(expected, reloaded(hidden[:, -1:]).cpu()))
    if not equal:
        raise RuntimeError("Reloaded adapter differs from the trained policy")
    emit(step=1)
    receipt = {**_metadata(release, smoke), "checkpoint_sha256": digest}
    (evidence / "checkpoint.json").write_text(json.dumps(receipt, indent=2) + "\n")
    emit(step=2)
    summary = {
        "mode": config["mode"], "status": "complete", "release": release, "seed_run": SEED_RUN,
        "cohort_sha256": COHORT_SHA, "examples_sha256": EXAMPLES_SHA,
        "checkpoint_sha256": digest, "smoke": smoke, "updates": len(losses),
        "examples": len(rows), "first_loss": losses[0], "last_loss": losses[-1],
        "weights_changed": True, "reload_equal": True,
        "seed": config["seed"], "epochs": 1 if smoke else epochs, "learning_rate": lr,
    }
    (evidence / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    emit(step=3, m={"updates": len(losses), "loss": losses[-1]})
    return summary
