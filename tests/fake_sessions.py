"""Fake play.py sessions, for testing dataset.py, train.py and policy.py without the rig.

    $PY tests/fake_sessions.py OUT_DIR [--n 3] [--seconds 45] [--wrist]

A game-like screen is drawn upright (dark blue sky, a ground line, a square player at a fixed x,
black spikes and blocks scrolling left at a constant speed, dim scenery scrolling slower, a
pulsing background), then warped into a 1280x720 scene frame at rig.json's screen corners, so it
appears upside down and slanted as the real iPad does, inside a dark bezel on a wood-coloured
table, with camera noise and a white Pencil whose tip sits on the tap spot and dips while pressing.

The "human" presses when an obstacle's front edge reaches a fixed x (+/-20 ms of jitter) and
holds 80-160 ms; the player jumps 56 ms after each press (the arm's delay). Each frame shows the
game as it was `cam_latency` s before its timestamp (the camera's own delay), and frame times
have 2 ms of jitter and ~1% dropped frames.

Written exactly like play.py: scene.mp4 (and wrist.mp4 with --wrist), frames.csv (camera, frame,
t), events.jsonl (approach, ready, key_down/key_up, press/held/lift/settle/hover, end), meta.json
(plus "screen" corners, which play.py does not save yet, except in sessions made with
rig_corners_only=True, which test the rig.json fallback).

(Named fake_sessions.py: tests/synth.py belongs to the screen/progress tests.)
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dataset import expand_quad  # noqa: E402

GW, GH = 590, 410                  # the game picture, upright
GROUND = int(0.72 * GH)
PLAYER_X = int(0.28 * GW)
SIZE = 34                          # player and obstacle size, px
SPEED = 0.55 * GW                  # scroll speed, px per second
PRESS_X = PLAYER_X + int(0.25 * GW)  # the human presses when an obstacle's front edge reaches this x
TOUCH_DELAY = 0.056                # key down -> Pencil on the glass
JUMP_T, JUMP_H = 0.42, 80
FPS = 30.0
FALLBACK_CORNERS = [[773.0, 580.0], [443.0, 595.0], [460.0, 446.0], [742.0, 435.0]]  # rig.json, 21 Dec 11:55


def rig_setup() -> tuple[np.ndarray, list, dict]:
    rig = json.loads((ROOT / "rig.json").read_text()) if (ROOT / "rig.json").exists() else {}
    corners = np.float32((rig.get("screen") or {}).get("corners_hd") or FALLBACK_CORNERS)
    tap = rig.get("tap") or {"spot_uv": [0.8, 0.9]}
    return corners, tap.get("spot_uv", [0.8, 0.9]), tap


def make_level(rng, t0: float, t1: float) -> list[tuple[float, str]]:
    """(time the obstacle's front edge crosses PRESS_X, kind), game time."""
    out, t = [], t0
    while True:
        t += rng.uniform(2.0, 3.0) if rng.random() < 0.1 else rng.uniform(0.45, 1.6)
        if t > t1:
            return out
        out.append((t, str(rng.choice(["spike", "spike", "block", "double"]))))


def human_presses(rng, level, game0: float, jitter: float = 0.02) -> list[tuple[float, float]]:
    """(key_down, key_up) Mac times, one press per obstacle."""
    out, last_up = [], -1e9
    for tc, _ in level:
        down = game0 + tc + rng.uniform(-jitter, jitter)
        down = max(down, last_up + 0.1)
        up = down + rng.uniform(0.08, 0.16)
        out.append((down, up))
        last_up = up
    return out


def render_game(tau: float, level, jumps: np.ndarray, deco, level_len: float) -> np.ndarray:
    img = np.empty((GH, GW, 3), np.uint8)
    pulse = 1.0 + 0.08 * math.sin(2 * math.pi * tau / 0.47)
    img[:GROUND] = np.clip(np.array([150, 62, 28]) * pulse, 0, 255).astype(np.uint8)
    img[GROUND:] = (105, 45, 22)
    for x0, y0, s in deco:  # scenery, slower than the obstacles
        x = (x0 - 0.3 * SPEED * tau) % (GW + 200) - 100
        cv2.rectangle(img, (int(x), int(y0)), (int(x + s), int(y0 + s)), (175, 85, 45), -1)
    cv2.line(img, (0, GROUND), (GW, GROUND), (250, 250, 250), 2)
    for tc, kind in level:
        x = PRESS_X + SPEED * (tc - tau)
        if x < -2 * SIZE - 5 or x > GW + 5:
            continue
        if kind == "block":
            p0, p1 = (int(x), GROUND - SIZE), (int(x + SIZE), GROUND)
            cv2.rectangle(img, p0, p1, (10, 10, 10), -1)
            cv2.rectangle(img, p0, p1, (240, 240, 240), 2)
        else:
            for k in range(2 if kind == "double" else 1):
                xs = x + k * SIZE
                pts = np.int32([[xs, GROUND], [xs + SIZE / 2, GROUND - SIZE], [xs + SIZE, GROUND]])
                cv2.fillConvexPoly(img, pts, (10, 10, 10))
                cv2.polylines(img, [pts], True, (240, 240, 240), 2)
    j = jumps[(jumps <= tau) & (jumps > tau - JUMP_T)]
    h = 0.0
    if len(j):
        f = (tau - j.min()) / JUMP_T
        h = 4 * JUMP_H * f * (1 - f)
    y = int(GROUND - SIZE - h)
    cv2.rectangle(img, (PLAYER_X, y), (PLAYER_X + SIZE, y + SIZE), (40, 225, 190), -1)
    cv2.rectangle(img, (PLAYER_X + 9, y + 9), (PLAYER_X + SIZE - 9, y + SIZE - 9), (200, 120, 20), -1)
    cv2.rectangle(img, (0, 4), (int(GW * min(1.0, max(0.0, tau / level_len))), 9), (230, 230, 230), -1)
    return cv2.GaussianBlur(img, (3, 3), 0)


def jump_starts(presses, game0: float) -> np.ndarray:
    """Game times at which the player leaves the ground (a touch while in the air does nothing)."""
    out = []
    for down, _ in presses:
        t = down + TOUCH_DELAY - game0
        if not out or t >= out[-1] + JUMP_T:
            out.append(t)
    return np.array(out)


class Composer:
    """Upright game picture -> 1280x720 scene frame."""

    def __init__(self, corners: np.ndarray, spot_uv, rng):
        self.M = cv2.getPerspectiveTransform(np.float32([[0, 0], [GW, 0], [GW, GH], [0, GH]]), corners)
        xs, ys = corners[:, 0], corners[:, 1]
        x0, y0 = int(max(0, xs.min() - 60)), int(max(0, ys.min() - 140))
        x1, y1 = int(min(1280, xs.max() + 60)), int(min(720, ys.max() + 40))
        self.roi = (x0, y0, x1, y1)
        self.Mr = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1]], float) @ self.M
        small = rng.normal(0, 1, (18, 32, 3))
        tex = cv2.resize(small, (1280, 720), interpolation=cv2.INTER_CUBIC) * 12
        grain = rng.normal(0, 5, (720, 1280, 1))
        bg = np.clip(np.array([70, 120, 175]) + tex + grain, 0, 255).astype(np.uint8)
        cv2.fillConvexPoly(bg, expand_quad(corners, 0.05, 0.09).astype(np.int32), (24, 24, 24))
        self.bg = bg
        w, h = x1 - x0, y1 - y0
        self.inside = (cv2.warpPerspective(np.full((GH, GW), 255, np.uint8), self.Mr, (w, h)) > 127)[:, :, None]
        self.noise = [rng.normal(0, 4, (h, w, 3)).astype(np.int16) for _ in range(8)]
        p = cv2.perspectiveTransform(np.float32([[[spot_uv[0] * GW, spot_uv[1] * GH]]]), self.M)[0, 0]
        self.spot = (float(p[0]), float(p[1]))

    def frame(self, game: np.ndarray, i: int, pressing: bool, gain: float) -> np.ndarray:
        out = self.bg.copy()
        x0, y0, x1, y1 = self.roi
        warped = cv2.warpPerspective(game, self.Mr, (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR)
        roi = out[y0:y1, x0:x1]
        np.copyto(roi, warped, where=self.inside)
        tx, ty = self.spot[0], self.spot[1] + (2 if pressing else -3)
        cv2.line(out, (int(tx), int(ty)), (int(tx + 30), int(ty - 115)), (225, 225, 225), 6, cv2.LINE_AA)
        r = out[y0:y1, x0:x1].astype(np.int16)
        r = (r * gain).astype(np.int16) + self.noise[i % len(self.noise)]
        out[y0:y1, x0:x1] = np.clip(r, 0, 255).astype(np.uint8)
        return out


def wrist_frame(game: np.ndarray, pressing: bool, Mw: np.ndarray, base: np.ndarray) -> np.ndarray:
    out = base.copy()
    cv2.warpPerspective(game, Mw, (1280, 720), dst=out, borderMode=cv2.BORDER_TRANSPARENT)
    dy = 14 if pressing else 0
    cv2.fillConvexPoly(out, np.int32([[560, 720], [640, 560 + dy], [720, 720]]), (15, 15, 15))
    return out


def make_session(out_dir: Path, seconds: float = 45.0, seed: int = 0, cam_latency: float = 0.07,
                 t_base: float = 1.8e9, wrist: bool = False, rig_corners_only: bool = False,
                 jitter: float = 0.02, drop: float = 0.01) -> Path:
    rng = np.random.default_rng(seed)
    corners, spot, tap = rig_setup()
    t_video0 = t_base + 100_000 * seed
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(t_video0))
    folder = Path(out_dir) / stamp
    folder.mkdir(parents=True, exist_ok=True)

    ready = t_video0 + 1.0
    game0 = ready + 0.3
    end = t_video0 + seconds - 0.4
    level = make_level(rng, 1.0, end - game0 - 1.5)
    presses = human_presses(rng, level, game0, jitter)
    jumps = jump_starts(presses, game0)
    deco = [(rng.uniform(0, GW + 200), rng.uniform(20, GROUND - 120), rng.uniform(25, 70)) for _ in range(6)]

    # frame times: 30 fps, 2 ms jitter, ~1% dropped
    slots = np.arange(int(seconds * FPS))
    slots = slots[rng.random(len(slots)) > drop]
    t_frames = t_video0 + slots / FPS + rng.normal(0, 0.002, len(slots))
    t_frames = np.maximum.accumulate(t_frames)

    def arm_down(t: float) -> bool:  # the Pencil is low from key_down + 30 ms to key_up + 60 ms
        return any(d + 0.03 <= t < u + 0.06 for d, u in presses)

    comp = Composer(corners, spot, rng)
    vw = cv2.VideoWriter(str(folder / "scene.mp4"), cv2.VideoWriter_fourcc(*"avc1"), 30, (1280, 720))
    ww = None
    if wrist:
        ww = cv2.VideoWriter(str(folder / "wrist.mp4"), cv2.VideoWriter_fourcc(*"avc1"), 30, (1280, 720))
        Mw = cv2.getPerspectiveTransform(np.float32([[0, 0], [GW, 0], [GW, GH], [0, GH]]),
                                         np.float32([[150, 60], [1050, 20], [1130, 600], [110, 640]]))
        wbase = np.full((720, 1280, 3), (60, 100, 150), np.uint8)
    for i, t in enumerate(t_frames):
        tau = max(0.0, t - cam_latency - game0)
        game = render_game(tau, level, jumps, deco, seconds)
        pressing = arm_down(t - cam_latency)
        gain = 1.0 + 0.03 * math.sin(i * 0.37) + rng.normal(0, 0.01)
        vw.write(comp.frame(game, i, pressing, gain))
        if ww is not None:
            ww.write(wrist_frame(game, pressing, Mw, wbase))
    vw.release()
    if ww is not None:
        ww.release()

    with open(folder / "frames.csv", "w") as fh:
        fh.write("camera,frame,t\n")
        for i, t in enumerate(t_frames):
            fh.write(f"scene,{i},{t:.4f}\n")
        if wrist:
            for i, t in enumerate(t_frames):
                fh.write(f"wrist,{i},{t:.4f}\n")

    ev = [{"t": t_video0 + 0.1, "kind": "approach"}, {"t": ready, "kind": "ready", "h_meas": 8.65}]
    for n, (d, u) in enumerate(presses, 1):
        ev += [{"t": d, "kind": "key_down", "key": "Key.space"}, {"t": d + 0.0005, "kind": "press", "s": 0.0, "n": n},
               {"t": d + 0.061, "kind": "held"}, {"t": u, "kind": "key_up", "key": "Key.space"},
               {"t": u + 0.0005, "kind": "lift"}, {"t": u + 0.081, "kind": "settle"}, {"t": u + 0.181, "kind": "hover"}]
    ev.append({"t": end, "kind": "end"})
    ev.sort(key=lambda e: e["t"])
    with open(folder / "events.jsonl", "w") as fh:
        for e in ev:
            fh.write(json.dumps(e) + "\n")

    meta = {"started": stamp,
            "args": {"selftest": 0, "no_cameras": False, "no_preview": True, "hover": 0.8, "press": 0.4, "settle": 0.6,
                     "press_ms": 60, "release_ms": 80, "settle_ms": 100, "min_hold": 0.05},
            "tap": tap, "s_above": -0.5,
            "synthetic": {"seed": seed, "cam_latency": cam_latency, "jitter": jitter, "speed_px_s": SPEED,
                          "press_x": PRESS_X, "game_size": [GW, GH], "presses": len(presses)}}
    if not rig_corners_only:
        meta["screen"] = {"corners_hd": corners.tolist()}
    (folder / "meta.json").write_text(json.dumps(meta, indent=1))
    return folder


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out")
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--seconds", type=float, default=45)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--latency", type=float, default=0.07)
    ap.add_argument("--wrist", action="store_true")
    args = ap.parse_args()
    for k in range(args.n):
        t0 = time.time()
        f = make_session(Path(args.out), args.seconds, seed=args.seed + k, cam_latency=args.latency, wrist=args.wrist)
        print(f"{f} ({time.time() - t0:.1f} s)")


if __name__ == "__main__":
    main()
