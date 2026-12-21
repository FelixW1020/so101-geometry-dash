"""The press classifier: a small CNN from the last K straightened screen pictures (and optionally the
wrist camera's) to the probability that the human holds the key `lead` seconds later, with one output
per lead (so the lead can be chosen, or swept, without retraining).

Input: float tensors in [0, 1], scene (B, K*C, 112, 160), wrist (B, K, 72, 128) (sizes from the dataset,
fixed per model). The features keep the coarse grid the convolutions end on (7x10 for the scene, 5x8 for
the wrist) instead of averaging over the picture: where an obstacle is, relative to the player (who stays
at a fixed x), is what says when to press.
"""

from __future__ import annotations

from pathlib import Path

import torch
from torch import nn


def _half(n: int) -> int:
    return (n + 1) // 2  # a stride-2 convolution with 'same' padding


class Trunk(nn.Module):
    def __init__(self, c_in: int, widths=(32, 48, 64, 96), in_hw=(112, 160)):
        super().__init__()
        layers, c = [], c_in
        for i, w in enumerate(widths):
            k = 5 if i == 0 else 3
            layers += [nn.Conv2d(c, w, k, stride=2, padding=k // 2, bias=False), nn.BatchNorm2d(w), nn.ReLU(inplace=True)]
            c = w
        layers += [nn.Conv2d(c, c, 3, padding=1, bias=False), nn.BatchNorm2d(c), nn.ReLU(inplace=True)]
        self.convs = nn.Sequential(*layers)
        h, w = in_hw
        for _ in widths:
            h, w = _half(h), _half(w)
        self.grid = (h, w)
        self.n_out = c * h * w

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.convs(x).flatten(1)


class PressNet(nn.Module):
    """cfg: k, color, leads, wrist (bool), scene_hw, wrist_hw, widths, hidden, dropout."""

    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = dict(cfg)
        widths = tuple(cfg.get("widths", (32, 48, 64, 96)))
        c = cfg["k"] * (3 if cfg.get("color") else 1)
        self.scene = Trunk(c, widths, tuple(cfg.get("scene_hw", (112, 160))))
        n = self.scene.n_out
        self.wrist = None
        if cfg.get("wrist"):
            self.wrist = Trunk(cfg["k"], widths, tuple(cfg.get("wrist_hw", (72, 128))))
            n += self.wrist.n_out
        hidden = cfg.get("hidden", 128)
        self.head = nn.Sequential(nn.Dropout(cfg.get("dropout", 0.3)), nn.Linear(n, hidden), nn.ReLU(inplace=True),
                                  nn.Dropout(cfg.get("dropout", 0.3)), nn.Linear(hidden, len(cfg["leads"])))

    def forward(self, scene: torch.Tensor, wrist: torch.Tensor | None = None) -> torch.Tensor:
        f = self.scene((scene - 0.5) / 0.25)
        if self.wrist is not None:
            f = torch.cat([f, self.wrist((wrist - 0.5) / 0.25)], 1)
        return self.head(f)  # logits, one per lead


def pick_device(name: str = "auto") -> torch.device:
    if name != "auto":
        return torch.device(name)
    return torch.device("mps" if torch.backends.mps.is_available() else "cpu")


def save(path: Path, model: PressNet, extra: dict) -> None:
    torch.save({"cfg": model.cfg, "state": {k: v.detach().cpu() for k, v in model.state_dict().items()}, **extra}, path)


def load(path: Path, device: torch.device | str = "cpu") -> tuple[PressNet, dict]:
    ck = torch.load(Path(path), map_location="cpu", weights_only=True)
    model = PressNet(ck["cfg"])
    model.load_state_dict(ck["state"])
    model.eval().to(device)
    return model, ck
