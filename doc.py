"""Make the write-up's pictures and clips from camera snapshots and recordings.

    $PY doc.py still 03_handoff runs/snaps/113259_handoff_scene.jpg [runs/snaps/113259_handoff_wrist.jpg] \
        --caption "Handoff pose: gripper level, jaws open"
    $PY doc.py clip 04_grip docs/media/raw_scene.mp4 [docs/media/raw_wrist.mp4] --caption "..." [--start 2 --end 12]
    $PY doc.py record NAME SECONDS      # record both cameras (scene 1280x720, wrist 640x480) to runs/rec/

Stills go to docs/img/NAME.jpg (scene and wrist side by side, caption bar). Clips go to
docs/media/NAME.mp4 (H.264); --gif also makes docs/media/NAME.gif. Barcodes on the
shipping boxes behind the arm are blurred in every scene picture (they may be tracking numbers),
and the wrist view is blurred above the table when it looks into the room.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
IMG, MEDIA, REC = HERE / "docs" / "img", HERE / "docs" / "media", HERE / "runs" / "rec"

# Barcode / QR areas in the 1280x720 scene picture (x0, y0, x1, y1), boxes as placed 21 Dec.
SCENE_BLUR = [(325, 0, 440, 62), (465, 0, 510, 80), (378, 68, 420, 112), (0, 318, 55, 425),
              (225, 478, 285, 540), (862, 485, 920, 532)]
FONT = cv2.FONT_HERSHEY_SIMPLEX


HD_TO_640 = np.array([[0.6008, 0.0009, -63.569], [-0.0009, 0.6008, 22.384]])  # see rig_check.py


def blur_scene(img: np.ndarray) -> np.ndarray:
    """Blur the box barcodes. The regions are measured in the 1280x720 picture; a 4:3 picture
    (the camera's 640x480 mode) frames the scene differently, so its regions are mapped across."""
    out = img.copy()
    h, w = img.shape[:2]
    four_three = abs(w / h - 4 / 3) < 0.05
    for x0, y0, x1, y1 in SCENE_BLUR:
        if four_three:
            (a, b), (c, d) = (np.array([[x0, y0], [x1, y1]], float) @ HD_TO_640[:, :2].T + HD_TO_640[:, 2]) * (w / 640)
            a, b, c, d = int(a) - 3, int(b) - 3, int(c) + 3, int(d) + 3
        else:
            a, b, c, d = int(x0 * w / 1280), int(y0 * h / 720), int(x1 * w / 1280), int(y1 * h / 720)
        a, c = min(max(a, 0), w), min(max(c, 0), w)
        b, d = min(max(b, 0), h), min(max(d, 0), h)
        if c - a < 2 or d - b < 2:  # the region lies outside this picture
            continue
        roi = out[b:d, a:c]
        if roi.size:
            out[b:d, a:c] = cv2.GaussianBlur(cv2.resize(cv2.resize(roi, (4, 4)), roi.shape[1::-1]), (0, 0), 3)
    return out


def blur_room(wrist: np.ndarray) -> np.ndarray:
    """For wrist pictures that look into the room rather than at the table: blur the whole picture
    (it shows the room, not the task), keeping only the general shapes."""
    h, w = wrist.shape[:2]
    return cv2.GaussianBlur(cv2.resize(cv2.resize(wrist, (w // 24, h // 24)), (w, h)), (0, 0), 4)


WRIST_BOXES: list[tuple[int, int, int, int]] = []  # set by --wrist-blur


def blur_boxes(img: np.ndarray, boxes) -> np.ndarray:
    """Pixelate boxes given in 640x480 terms (e.g. Safari's tab titles on the iPad in the wrist view)."""
    out = img.copy()
    h, w = img.shape[:2]
    for x0, y0, x1, y1 in boxes:
        a, c = (min(max(int(v * w / 640), 0), w) for v in (x0, x1))
        b, d = (min(max(int(v * h / 480), 0), h) for v in (y0, y1))
        roi = out[b:d, a:c]
        if roi.size:
            out[b:d, a:c] = cv2.GaussianBlur(cv2.resize(cv2.resize(roi, (6, 3)), roi.shape[1::-1]), (0, 0), 3)
    return out


def caption_bar(width: int, text: str) -> np.ndarray:
    """Caption in one or more lines, wrapped to the picture's width."""
    scale, lines, line = 0.6, [], ""
    for word in text.split():
        trial = (line + " " + word).strip()
        if cv2.getTextSize(trial, FONT, scale, 1)[0][0] > width - 20 and line:
            lines.append(line)
            line = word
        else:
            line = trial
    lines.append(line)
    bar = np.full((14 + 26 * len(lines), width, 3), 32, np.uint8)
    for i, t in enumerate(lines):
        cv2.putText(bar, t, (10, 30 + 26 * i), FONT, scale, (235, 235, 235), 1, cv2.LINE_AA)
    return bar


def label(img: np.ndarray, text: str) -> np.ndarray:
    out = img.copy()
    cv2.rectangle(out, (0, 0), (12 + 11 * len(text), 26), (0, 0, 0), -1)
    cv2.putText(out, text, (6, 19), FONT, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
    return out


def compose(scene: np.ndarray, wrist: np.ndarray | None, caption: str, room: bool, h: int = 360) -> np.ndarray:
    s = label(cv2.resize(blur_scene(scene), (round(scene.shape[1] * h / scene.shape[0]), h)), "scene camera")
    parts = [s]
    if wrist is not None:
        w = blur_room(wrist) if room else blur_boxes(wrist, WRIST_BOXES)
        parts.append(label(cv2.resize(w, (round(w.shape[1] * h / w.shape[0]), h)), "wrist camera"))
    row = cv2.hconcat(parts)
    return cv2.vconcat([row, caption_bar(row.shape[1], caption)]) if caption else row


def still(name: str, scene_path: str, wrist_path: str | None, caption: str, room: bool) -> Path:
    IMG.mkdir(parents=True, exist_ok=True)
    out = compose(cv2.imread(scene_path), cv2.imread(wrist_path) if wrist_path else None, caption, room)
    p = IMG / f"{name}.jpg"
    cv2.imwrite(str(p), out, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return p


def clip(name: str, scene_path: str, wrist_path: str | None, caption: str, room: bool,
         start: float = 0.0, end: float | None = None, fps: float = 15.0, gif: bool = False) -> tuple[Path, ...]:
    """Side-by-side clip at `fps`, taking for each output frame the nearest frame of each input
    (the two cameras may record at different rates)."""
    MEDIA.mkdir(parents=True, exist_ok=True)
    caps = [cv2.VideoCapture(scene_path)] + ([cv2.VideoCapture(wrist_path)] if wrist_path else [])
    rates = [c.get(cv2.CAP_PROP_FPS) or 30.0 for c in caps]
    lengths = [c.get(cv2.CAP_PROP_FRAME_COUNT) / r for c, r in zip(caps, rates)]
    end = min([end or 1e9, *lengths])
    frames, last = [], [None] * len(caps)
    t = start
    while t < end:
        for i, (c, r) in enumerate(zip(caps, rates)):
            c.set(cv2.CAP_PROP_POS_FRAMES, int(t * r))
            ok, f = c.read()
            if ok:
                last[i] = f
        if all(x is not None for x in last):
            frames.append(compose(last[0], last[1] if len(last) > 1 else None, caption, room))
        t += 1.0 / fps
    tmp = REC / f"{name}_tmp.mp4"
    REC.mkdir(parents=True, exist_ok=True)
    h, w = frames[0].shape[:2]
    vw = cv2.VideoWriter(str(tmp), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    for f in frames:
        vw.write(f)
    vw.release()
    mp4, gif_path = MEDIA / f"{name}.mp4", MEDIA / f"{name}.gif"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(tmp), "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-crf", "26", "-preset", "slow", "-movflags", "+faststart", str(mp4)], check=True)
    if gif:  # grainy camera footage makes big GIFs (1.5 MB+ for 8 s); only for key moments
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(tmp), "-vf",
                        "fps=6,scale=560:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=64[p];[b][p]paletteuse=dither=bayer:bayer_scale=3",
                        str(gif_path)], check=True)
    tmp.unlink()
    return (mp4, gif_path) if gif else (mp4,)


def record(name: str, seconds: float) -> list[Path]:
    """Both cameras through ffmpeg at their native rates (scene 1280x720 runs at 10 fps in this
    mode; wrist 640x480 at 30)."""
    REC.mkdir(parents=True, exist_ok=True)
    outs, procs = [], []
    for cam, dev, size, rate in (("scene", "Astra Pro HD Camera", "1280x720", "3M"), ("wrist", "USB2.0_CAM1", "640x480", "2M")):
        p = REC / f"{name}_{cam}.mp4"
        procs.append(subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "avfoundation",
                                       "-framerate", "30", "-video_size", size, "-i", f"{dev}:none", "-t", str(seconds),
                                       "-c:v", "h264_videotoolbox", "-b:v", rate, str(p)],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        outs.append(p)
    for pr in procs:
        pr.wait()
    return outs


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", choices=["still", "clip", "record"])
    ap.add_argument("name")
    ap.add_argument("inputs", nargs="*")
    ap.add_argument("--caption", default="")
    ap.add_argument("--room", action="store_true", help="blur the room in the wrist view")
    ap.add_argument("--wrist-blur", action="append", default=[], metavar="X0,Y0,X1,Y1",
                    help="pixelate this box of the wrist view (640x480 terms); repeatable")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=None)
    ap.add_argument("--gif", action="store_true", help="also make a GIF (big for camera footage)")
    a = ap.parse_args()
    WRIST_BOXES[:] = [tuple(int(v) for v in b.split(",")) for b in a.wrist_blur]
    if a.kind == "still":
        print(still(a.name, a.inputs[0], a.inputs[1] if len(a.inputs) > 1 else None, a.caption, a.room))
    elif a.kind == "clip":
        print(*clip(a.name, a.inputs[0], a.inputs[1] if len(a.inputs) > 1 else None, a.caption, a.room, a.start, a.end, gif=a.gif))
    else:
        print(*record(a.name, float(a.inputs[0])))


if __name__ == "__main__":
    main()
