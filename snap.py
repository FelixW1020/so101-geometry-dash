"""Grab one picture from each camera by name (scene = Astra, wrist = USB2.0_CAM1) and save it.

    $PY snap.py [tag] [--hd]      -> runs/snaps/<time>_<tag>_scene.jpg and _wrist.jpg
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import cv2

HERE = Path(__file__).resolve().parent
NAMES = {"scene": "Astra Pro HD Camera", "wrist": "USB2.0_CAM1"}


def camera_indices() -> dict[str, int]:
    """OpenCV's index for each named camera. OpenCV on macOS numbers cameras in the order of their
    unique IDs (checked 21 Dec: wrist 0, scene 1, FaceTime 2), which change when a plug moves, so
    look the names up instead of trusting fixed numbers."""
    out = subprocess.run(["system_profiler", "SPCameraDataType"], capture_output=True, text=True).stdout
    cams, name = [], None
    for line in out.splitlines():
        s = line.strip()
        if s.endswith(":") and not s.startswith(("Model ID", "Unique ID")) and line.startswith("    ") and not line.startswith("      "):
            name = s[:-1]
        elif s.startswith("Unique ID:") and name:
            cams.append((s.split(":", 1)[1].strip(), name))
    order = [n for _, n in sorted(cams)]
    return {k: order.index(v) for k, v in NAMES.items() if v in order}


def grab(index: int, hd: bool = False):
    cap = cv2.VideoCapture(index)
    w, h = (1280, 720) if hd else (640, 480)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
    for _ in range(20):
        cap.read()
    ok, f = cap.read()
    cap.release()
    return f if ok else None


if __name__ == "__main__":
    tag = next((a for a in sys.argv[1:] if not a.startswith("--")), "snap")
    hd = "--hd" in sys.argv
    idx = camera_indices()
    stamp = time.strftime("%H%M%S")
    for k, i in idx.items():
        f = grab(i, hd=hd and k == "scene")
        if f is None:
            print(k, "no picture")
            continue
        p = HERE / "runs" / "snaps" / f"{stamp}_{tag}_{k}.jpg"
        cv2.imwrite(str(p), f)
        print(k, i, f.shape, p)
