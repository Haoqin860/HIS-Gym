"""Fit a finite low-level GUI action vocabulary from visible demonstrations."""

import hashlib
import io
import json
import os
from pathlib import Path

import numpy as np
from PIL import Image

from .study import require

GRID = (256, 144)
MIN_SCREEN_CORRELATION = 0.70
MIN_PATCH_CORRELATION = 0.80
RIDGE = 0.08


def screen_array(png):
    with Image.open(io.BytesIO(png)) as image:
        return np.asarray(image.convert("L").resize(GRID, Image.Resampling.BILINEAR), dtype=np.uint8)


def symbol(action):
    kind = action["type"]
    if kind == "click":
        return f"click/{action['x']}/{action['y']}"
    if kind == "press":
        return "press/" + action["key"]
    if kind in {"finish", "type"}:
        return kind
    raise ValueError("Unsupported demonstration action")


def learn_slot(rows):
    pairs = []
    for row in rows:
        action = row["action"]
        if action["type"] == "type":
            text = action["text"]
            require(
                bool(text) and row["instruction"].count(text) == 1,
                "Demonstrated text has no unique instruction span",
            )
            left, right = row["instruction"].split(text, 1)
            pairs.append((left, right, text))
    require(len({p[2] for p in pairs}) > 1, "A copy span needs different demonstrated values")
    left = os.path.commonprefix([p[0][::-1] for p in pairs])[::-1][-8:]
    right = os.path.commonprefix([p[1] for p in pairs])[:8]
    require(bool(left and right), "No common visible text boundaries")
    require(
        all(copy_value(a + t + b, (left, right)) == t for a, b, t in pairs),
        "Copy span differs across demonstrations",
    )
    return left, right


def copy_value(instruction, markers):
    left, right = markers
    if instruction.count(left) != 1:
        return None
    suffix = instruction.split(left, 1)[1]
    if suffix.count(right) != 1:
        return None
    value = suffix.split(right, 1)[0]
    return value if 0 < len(value) <= 1024 and "\x00" not in value else None


def unit(vectors):
    return vectors / np.maximum(np.linalg.norm(vectors, axis=-1, keepdims=True), 1e-8)


def screen_similarity(screen, examples):
    a = screen.astype(np.float32).reshape(-1)
    b = examples.astype(np.float32).reshape(len(examples), -1)
    return float(np.max(unit(b - b.mean(axis=1, keepdims=True)) @ unit(a - a.mean())))


def ground_pointer(screen, source, x, y):
    """Locate a demonstrated region in the current screenshot by normalized correlation."""
    w, h = GRID
    u, v = round(x * (w - 1) / 999), round(y * (h - 1) / 999)
    x0, x1 = max(0, u - 23), min(w, u + 24)
    y0, y1 = max(0, v - 8), min(h, v + 9)
    template = source[y0:y1, x0:x1].astype(np.float32)
    template -= template.mean()
    scale = float(np.linalg.norm(template))
    if scale < 20:
        return None
    left, top = max(0, x0 - 37), max(0, y0 - 22)
    search = screen[top : min(h, y1 + 22), left : min(w, x1 + 37)].astype(np.float32)
    windows = np.lib.stride_tricks.sliding_window_view(search, template.shape)
    corr = np.einsum("ijkl,kl->ij", windows, template)

    # Integral images avoid materializing all overlapping windows to compute their variance.
    def sums(image):
        integral = np.pad(image.astype(np.float64).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        th, tw = template.shape
        return integral[th:, tw:] - integral[:-th, tw:] - integral[th:, :-tw] + integral[:-th, :-tw]

    variance = np.maximum(sums(search * search) - sums(search) ** 2 / template.size, 1.0)
    corr /= scale * np.sqrt(variance)
    yy, xx = np.indices(corr.shape)
    distance = ((xx + left - x0) / 37.0) ** 2 + ((yy + top - y0) / 22.0) ** 2
    j, i = np.unravel_index(np.argmax(corr - 0.035 * distance), corr.shape)
    quality = float(corr[j, i])
    if quality < MIN_PATCH_CORRELATION:
        return None
    px = int(np.clip(round(x + (left + i - x0) * 999 / (w - 1)), 0, 999))
    py = int(np.clip(round(y + (top + j - y0) * 999 / (h - 1)), 0, 999))
    return quality, px, py


class Readout:
    def __init__(self, labels, markers, mean, weights, screens, classes):
        self.labels = tuple(labels)
        self.markers = tuple(markers)
        self.mean = mean
        self.weights = weights
        self.screens = screens
        self.classes = classes

    def features(self, hidden, previous):
        qwen = unit(np.asarray(hidden, dtype=np.float64) - self.mean)
        last = np.zeros(len(self.labels) + 1)
        index = self.labels.index(previous) if previous in self.labels else len(self.labels)
        last[index] = 0.8
        return np.r_[qwen, last, 1.0]

    @classmethod
    def fit(cls, rows, hidden, screens):
        actions = [symbol(r["action"]) for r in rows]
        labels = sorted(set(actions))
        classes = np.array([labels.index(a) for a in actions], dtype=np.int32)
        model = cls(
            labels,
            learn_slot(rows),
            np.mean(hidden, axis=0, dtype=np.float64),
            None,
            np.stack(screens),
            classes,
        )
        previous = [symbol(r["history"][-1]) if r["history"] else None for r in rows]
        x = np.stack([model.features(h, p) for h, p in zip(hidden, previous)])
        y = np.eye(len(labels))[classes]
        model.weights = x.T @ np.linalg.solve(x @ x.T + RIDGE * np.eye(len(x)), y)
        require(np.isfinite(model.weights).all(), "Fitted readout contains a nonfinite parameter")
        return model

    def choose(self, hidden, screen, previous, instruction):
        index = int(np.argmax(self.features(hidden, previous) @ self.weights))
        label = self.labels[index]
        training_screens = self.screens[self.classes == index]
        if screen_similarity(screen, training_screens) < MIN_SCREEN_CORRELATION:
            return None, None
        if label == "finish":
            return {"type": "finish", "answer": ""}, label
        if label.startswith("press/"):
            return {"type": "press", "key": label.split("/", 1)[1]}, label
        if label == "type":
            value = copy_value(instruction, self.markers)
            return ({"type": "type", "text": value}, label) if value else (None, None)
        _, x, y = label.split("/")
        matches = [ground_pointer(screen, frame, int(x), int(y)) for frame in training_screens]
        accepted = [m for m in matches if m is not None]
        if not accepted:
            return None, None
        _, x, y = max(accepted, key=lambda m: m[0])
        return {"type": "click", "x": x, "y": y}, label

    def save_and_reload(self, folder):
        # Pixel features are private training evidence and are sealed with the fitted head.
        info = json.dumps(
            {"labels": self.labels, "markers": self.markers, "grid": GRID}, ensure_ascii=False
        ).encode()
        path = Path(folder) / "action-readout.npz"
        temp = path.with_suffix(".tmp")
        with temp.open("xb") as file:
            os.fchmod(file.fileno(), 0o600)
            np.savez_compressed(
                file,
                definition=np.frombuffer(info, dtype=np.uint8),
                mean=self.mean,
                weights=self.weights,
                screens=self.screens,
                classes=self.classes,
            )
        os.replace(temp, path)
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        loaded = self.load(path, checksum)
        require(
            loaded.labels == self.labels
            and loaded.markers == self.markers
            and all(
                np.array_equal(getattr(loaded, k), getattr(self, k))
                for k in ("mean", "weights", "screens", "classes")
            ),
            "Readout reload differs",
        )
        return loaded, checksum

    @classmethod
    def load(cls, path, expected_sha256):
        path = Path(path)
        require(
            path.is_file() and not path.is_symlink() and path.stat().st_mode & 0o077 == 0,
            "Readout must be a private regular file",
        )
        contents = path.read_bytes()
        require(
            hashlib.sha256(contents).hexdigest() == expected_sha256, "Readout checkpoint digest differs"
        )
        with np.load(io.BytesIO(contents), allow_pickle=False) as data:
            require(
                set(data.files) == {"definition", "mean", "weights", "screens", "classes"},
                "Readout checkpoint contents differ",
            )
            definition = json.loads(data["definition"].tobytes())
            require(
                set(definition) == {"labels", "markers", "grid"} and tuple(definition["grid"]) == GRID,
                "Readout vocabulary format differs",
            )
            model = cls(
                definition["labels"],
                definition["markers"],
                data["mean"],
                data["weights"],
                data["screens"],
                data["classes"],
            )
        require(
            len(set(model.labels)) == len(model.labels) > 1
            and len(model.markers) == 2
            and model.mean.ndim == 1
            and model.weights.shape == (model.mean.size + len(model.labels) + 2, len(model.labels))
            and model.screens.shape == (len(model.classes), GRID[1], GRID[0])
            and set(model.classes.tolist()) == set(range(len(model.labels)))
            and np.isfinite(model.weights).all()
            and np.isfinite(model.mean).all(),
            "Invalid fitted readout dimensions or values",
        )
        return model
