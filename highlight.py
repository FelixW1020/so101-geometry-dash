"""Make a highlight clip of one autoplay attempt: the game straightened out of the scene camera (big),
the scene camera itself and the wrist camera (small), with the attempt clock and a marker on every
press the arm made.

    $PY highlight.py runs/autoplay/<stamp> --attempt 4 --wrist runs/rec/autoplay_wrist_<hhmmss>.mp4 \
        --name 22_first_section_clear --caption "..." [--seconds 32]

The scene camera's frames.csv and the wrist recording's .csv (same name) give each frame's Mac time,
so the three views are matched by time, not by frame number. Barcodes on the shipping boxes are
blurred as in doc.py. Writes docs/media/<name>.mp4 (H.264).
"""

from __future__ import annotations

import argparse
import bisect
import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from doc import MEDIA, REC, blur_scene, caption_bar, label  # noqa: E402
from screen import rectify  # noqa: E402


class Reader:
    """Frames of a recording looked up by Mac time (nearest earlier frame), read sequentially."""

    def __init__(self, video: Path, csv: Path, camera: str | None = None):
        rows = [l.split(",") for l in csv.read_text().splitlines()[1:]]
        self.t = [float(r[2]) for r in rows if camera is None or r[0] == camera]
        self.cap = cv2.VideoCapture(str(video))
        self.i, self.frame = -1, None

    def at(self, t: float):
        k = max(0, bisect.bisect_right(self.t, t) - 1)
        if k < self.i:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, k)
            self.i = k - 1
        while self.i < k:
            ok, f = self.cap.read()
            if not ok:
                break
            self.i += 1
            self.frame = f
        return self.frame


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session")
    ap.add_argument("--attempt", type=int, required=True)
    ap.add_argument("--wrist", help="wrist recording .mp4 with a .csv of the same name")
    ap.add_argument("--name", required=True)
    ap.add_argument("--caption", default="")
    ap.add_argument("--seconds", type=float, default=32.0)
    ap.add_argument("--before", type=float, default=0.6)
    a = ap.parse_args()

    d = Path(a.session)
    rows = [json.loads(l) for l in (d / "events.jsonl").read_text().splitlines()]
    att = next(r for r in rows if r["kind"] == "attempt" and r["n"] == a.attempt)
    t0 = att["t0_cam"]
    meta = json.loads((d / "meta.json").read_text())
    corners = np.array(meta["screen"]["corners_hd"], float)
    offset = meta["args"]["offset"]
    # press times as the camera shows them: commanded + offset (the camera sees everything that late)
    # this attempt's presses: those logged after its "attempt" line and before the next one (a dead
    # attempt's leftover presses come before the next "attempt" line)
    i0 = next(i for i, r in enumerate(rows) if r["kind"] == "attempt" and r["n"] == a.attempt)
    i1 = next((i for i, r in enumerate(rows) if i > i0 and r["kind"] == "attempt"), len(rows))
    presses = [r["t"] + offset for r in rows[i0:i1] if r["kind"] == "key_down"]

    scene = Reader(d / "scene.mp4", d / "frames.csv")
    wrist = Reader(Path(a.wrist), Path(a.wrist).with_suffix(".csv")) if a.wrist else None

    W_BIG, H_BIG = 640, 444
    W_SM, H_SM = 360, 203
    tmp = REC / f"{a.name}_tmp.mp4"
    REC.mkdir(parents=True, exist_ok=True)
    fps = 30.0
    out = None
    n = int((a.seconds + a.before) * fps)
    for k in range(n):
        t = t0 - a.before + k / fps
        fs = scene.at(t)
        if fs is None:
            continue
        game = cv2.resize(rectify(fs, corners, size=(590, 410)), (W_BIG, H_BIG))
        game = label(game, "game (straightened from the scene camera)")
        T = t - t0
        recent = [p for p in presses if 0 <= t - p < 0.25]
        clock = f"attempt clock {max(T, 0):5.2f} s   presses so far {sum(p <= t for p in presses)}"
        cv2.rectangle(game, (0, H_BIG - 34), (W_BIG, H_BIG), (0, 0, 0), -1)
        cv2.putText(game, clock, (10, H_BIG - 11), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 255), 1, cv2.LINE_AA)
        if recent:
            cv2.circle(game, (W_BIG - 26, H_BIG - 17), 10, (0, 220, 255), -1)
            cv2.putText(game, "TAP", (W_BIG - 80, H_BIG - 11), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 220, 255), 2, cv2.LINE_AA)
        sm1 = label(cv2.resize(blur_scene(fs), (W_SM, H_SM)), "scene camera")
        fw = wrist.at(t) if wrist else None
        sm2 = label(cv2.resize(fw, (W_SM, H_SM)), "wrist camera") if fw is not None else np.zeros((H_SM, W_SM, 3), np.uint8)
        right = cv2.vconcat([sm1, sm2, np.zeros((H_BIG - 2 * H_SM, W_SM, 3), np.uint8)])
        frame = cv2.hconcat([game, right])
        if a.caption:
            frame = cv2.vconcat([frame, caption_bar(frame.shape[1], a.caption)])
        if out is None:
            h, w = frame.shape[:2]
            out = cv2.VideoWriter(str(tmp), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
        out.write(frame)
    out.release()
    MEDIA.mkdir(parents=True, exist_ok=True)
    dst = MEDIA / f"{a.name}.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(tmp), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-crf", "28", "-preset", "veryfast", "-movflags", "+faststart", str(dst)], check=True)
    tmp.unlink(missing_ok=True)
    print(dst, f"{dst.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
