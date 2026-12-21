"""Camera recording shared by play.py and doc.py: one thread per camera, every frame timestamped.

OpenCV's AVFoundation reader gets 30 fps from both cameras at 1280x720 (ffmpeg got only 10 fps from
the scene camera in that mode). At 1280x720 the scene camera shows a 16:9 crop of its view (1.66x
the detail of its 640x480 mode); the wrist camera shows its whole view (its 640x480 mode is a crop).
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import cv2
import numpy as np


class Cam(threading.Thread):
    """Reads one camera as fast as it delivers, timestamps each frame (time.time() as the read
    returns) and writes it to an H.264 mp4."""

    def __init__(self, name: str, index: int, path: Path | None, w: int = 1280, h: int = 720):
        super().__init__(daemon=True)
        self.name = name
        self.cap = cv2.VideoCapture(index, cv2.CAP_AVFOUNDATION)
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
        self.cap.set(cv2.CAP_PROP_FPS, 30)
        self.writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"avc1"), 30, (w, h)) if path else None
        self.size = (w, h)
        self.times: list[float] = []
        self.latest: np.ndarray | None = None
        self.stopping = False

    def run(self) -> None:
        fails = 0
        while not self.stopping:
            ok, f = self.cap.read()
            t = time.time()
            if not ok:
                fails += 1
                if fails > 100:
                    break
                continue
            if f.shape[1::-1] != self.size:
                f = cv2.resize(f, self.size)
            self.times.append(t)  # published before encoding, so a live reader is not held up by it
            self.latest = f
            if self.writer:
                self.writer.write(f)
        self.cap.release()
        if self.writer:
            self.writer.release()


def record(paths: dict[str, Path], indices: dict[str, int], seconds: float) -> dict[str, list[float]]:
    """Record the named cameras for `seconds`; returns each camera's frame times."""
    cams = [Cam(n, indices[n], p) for n, p in paths.items()]
    for c in cams:
        c.start()
    time.sleep(seconds)
    for c in cams:
        c.stopping = True
    for c in cams:
        c.join(timeout=5)
    return {c.name: c.times for c in cams}
