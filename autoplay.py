"""Play Geometry Dash from an answer key: presses at fixed times after each attempt starts, with the
start found by the scene camera.

    source ~/so101/config.sh
    $PY autoplay.py --calibrate 1.0          # one press 1.0 s into each attempt; measures when the cube really jumps
    $PY autoplay.py --key answer_key/stereo_madness.json --attempts 5 --record

How the start is found: when an attempt (re)starts, Geometry Dash shows "ATTEMPT N" in the level and
it scrolls left with the level at a steady ~0.60 screen widths per second. Each new frame is
straightened (screen.rectify, rig.json's screen corners) and shrunk to 148x102 grey; the text is the
only near-white blob in the band 25-55% down the screen. Its right edge starts at 0.770 of the width
and falls linearly once the level moves; a line through its first ~10 moving frames gives the frame
time at which it was at 0.770: the attempt's start as the camera saw it (t0_cam). In the recording of
21 Dec 15:25, 13 attempts timed this way died 1.68-1.73 s, 3.15 s and 4.64 s after t0_cam, matching
the level file's spikes at 1.68, 3.13-3.23 and 4.67 s at 311.58 units/s: this clock is the game's.

When a press must be commanded: a press meant for game time T is commanded at t0_cam + T - offset.
offset = the arm's delay (command to touch, ~52 ms) + the screen-to-camera delay (~0.235 s, the
camera sees the start that late). Both cancel when measuring in the game: --calibrate commands a
press at T and finds, in the same camera, when the cube leaves the ground (T_seen, on the same
t0_cam clock). The offset to use is then offset + (T_seen - T) for that press, averaged.

The press motion is play.Tapper with the mesh-stylus settings (straight down at 85 deg, hover 1.8 cm,
press 0.6 cm over 80 ms, no settle, minimum hold 0.1 s). Ends after --attempts or on Esc / Ctrl-C;
the arm stays at hover. Logs: runs/autoplay/<stamp>/events.jsonl (+ scene.mp4 and frames.csv with
--record).
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from arm import Arm, load_rig  # noqa: E402
from cams import Cam  # noqa: E402
from play import Log, Tapper  # noqa: E402
from screen import rectify  # noqa: E402
from snap import camera_indices  # noqa: E402
from tap_test import measured_height, poses  # noqa: E402

SMALL = (148, 102)
TEXT_BAND = (0.25, 0.55)      # rows where the ATTEMPT text runs
X0 = 0.770                     # right edge of the text when the attempt starts
V_TEXT = 0.602                 # its scroll speed, screen widths per second (13 attempts on 21 Dec)
CUBE_COLS = (0.25, 0.45)       # where the cube sits once the level is moving
CUBE_ROWS = (0.35, 0.69)       # above the ground line (~0.71)


def text_right_edge(g: np.ndarray) -> tuple[int, float]:
    H, W = g.shape
    band = g[int(TEXT_BAND[0] * H):int(TEXT_BAND[1] * H)] > 200
    n = int(band.sum())
    if n < 30:
        return n, float("nan")
    return n, float(np.where(band.sum(0) > 0)[0].max() / W)


def cube_top(g: np.ndarray) -> float:
    """Highest bright pixel in the cube's columns, above the ground line (fraction of height; smaller = higher)."""
    H, W = g.shape
    win = g[int(CUBE_ROWS[0] * H):int(CUBE_ROWS[1] * H), int(CUBE_COLS[0] * W):int(CUBE_COLS[1] * W)] > 150
    rows = np.where(win.sum(1) > 0)[0]
    return float("nan") if not len(rows) else (rows.min() + CUBE_ROWS[0] * H) / H


class Scheduler(threading.Thread):
    """Sets the tapper's key at given Mac times; a new schedule replaces the old one."""

    def __init__(self, tapper: Tapper, log: Log):
        super().__init__(daemon=True)
        self.tapper, self.log = tapper, log
        self.plan: list[tuple[float, bool, int]] = []
        self.lock = threading.Lock()
        self.stopping = False

    def set_plan(self, plan):
        with self.lock:
            self.plan = sorted(plan)
            self.tapper.set_key(False)

    def run(self):
        while not self.stopping:
            with self.lock:
                due = [p for p in self.plan if p[0] <= time.time()]
                self.plan = [p for p in self.plan if p[0] > time.time()]
            for t, down, i in due:
                self.tapper.set_key(down)
                self.log("key_down" if down else "key_up", key="schedule", i=i, late_ms=round(1000 * (time.time() - t), 1))
            time.sleep(0.001)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--key", help="answer key JSON with presses [{t_down, t_up}, ...] in seconds of game time")
    ap.add_argument("--calibrate", type=float, help="instead of a key: one press at this game time in every attempt")
    ap.add_argument("--offset", type=float, default=0.287, help="s: arm delay + screen-to-camera delay")
    ap.add_argument("--attempts", type=int, default=5)
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--hover", type=float, default=1.8)
    ap.add_argument("--press", type=float, default=0.6)
    ap.add_argument("--press-ms", type=float, default=80)
    ap.add_argument("--release-ms", type=float, default=80)
    ap.add_argument("--min-hold", type=float, default=0.1)
    args = ap.parse_args()
    if not args.key and args.calibrate is None:
        sys.exit("give --key or --calibrate")

    rig = load_rig()
    tap = rig.get("tap")
    st_ = rig.get("stylus") or {}
    if not tap or not rig.get("stylus_held") or st_.get("measured", "") > tap.get("saved", ""):
        sys.exit("Needs fresh tap poses (tap_setup.py after the last stylus measurement) and the stylus held.")
    corners = np.array(rig["screen"]["corners_hd"], float)
    if args.key:
        key = json.loads(Path(args.key).read_text())["presses"]
        presses = [(p["t_down"], p["t_up"]) for p in key]
    else:
        presses = [(args.calibrate, args.calibrate + 0.12)]
    hover, press, above = poses(tap, args.hover, args.press, 0.0)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    out = HERE / "runs" / "autoplay" / stamp
    out.mkdir(parents=True, exist_ok=True)
    log = Log(out / "events.jsonl")
    (out / "meta.json").write_text(json.dumps({"args": vars(args), "presses": presses, "tap": tap,
                                                "screen": rig["screen"]}, indent=1))
    cam = Cam("scene", camera_indices()["scene"], out / "scene.mp4" if args.record else None)
    cam.start()
    arm = Arm()
    tapper = sched = None
    results = []
    try:
        arm.start()
        arm.check_heat()
        arm.move_raw(hover, "to hover", speed=150)
        time.sleep(0.5)
        log("ready", h_meas=round(measured_height(arm), 3))
        tapper = Tapper(arm, hover, press, above, log, -1e-6, args.press_ms, args.release_ms, 100, args.min_hold)
        tapper.start()
        sched = Scheduler(tapper, log)
        sched.start()
        print(f"Watching for attempts (logging to {out}). Ctrl-C to stop.", flush=True)

        state, seen, track, t0 = "wait", [], [], None
        last_frame, attempts, cube = None, 0, []
        while attempts < args.attempts:
            if tapper.error:
                raise tapper.error
            f = cam.latest
            if f is None or f is last_frame:
                time.sleep(0.002)
                continue
            last_frame = f
            tf = cam.times[-1]
            g = cv2.cvtColor(rectify(f, corners, size=SMALL), cv2.COLOR_BGR2GRAY)
            n, xr = text_right_edge(g)
            seen.append(n)
            # The text's right edge starts at ~0.77 (one digit more, "ATTEMPT 1xx", moves it out ~0.03);
            # death debris can leave a few bright pixels in the band, so "new" means it was mostly empty.
            new_text = n > 80 and max(seen[-4:-1] or [0]) < 0.35 * n and 0.70 <= xr <= 0.86
            if state == "wait":
                if new_text:  # (a death burst is also sudden and bright, but nowhere near x 0.77)
                    state, track = "track", []
                    log("attempt_text", t_frame=tf)
            elif state == "track":
                if not track:
                    x_start = xr if not np.isnan(xr) else X0
                if not np.isnan(xr) and xr < x_start - 0.005:
                    track.append((tf, xr))
                if len(track) >= 8:
                    tt, xx = np.array(track).T
                    v = np.polyfit(tt, xx, 1)[0]
                    est = tt + (xx - x_start) / V_TEXT     # each frame's own estimate, at the known speed
                    t0 = float(np.median(est))
                    if not (-0.75 < v < -0.45) or np.std(est) > 0.02:   # not the text scrolling: start over
                        log("not_text", speed=v, spread=float(np.std(est)))
                        state = "wait"
                        continue
                    attempts += 1
                    plan = []
                    for i, (td, tu) in enumerate(presses):
                        plan += [(t0 + td - args.offset, True, i), (t0 + tu - args.offset, False, i)]
                    sched.set_plan([p for p in plan if p[0] > time.time()])
                    late = [i for i, (td, _) in enumerate(presses) if t0 + td - args.offset <= time.time()]
                    log("attempt", n=attempts, t0_cam=t0, speed=v, spread_ms=round(1000 * float(np.std(est)), 1), skipped=late)
                    print(f"attempt {attempts}: start {t0:.3f} (scroll {v:+.3f}/s); {len(presses)} presses scheduled"
                          + (f", {len(late)} already too late" if late else ""), flush=True)
                    state, cube = "play", []
            elif state == "play":
                cube.append((tf - t0, cube_top(g)))
                if new_text:   # next attempt's text: the last one ended
                    results.append(cube)
                    state, track = "track", []
                    log("attempt_text", t_frame=tf)
        t_end = time.time() + 3.0
        while time.time() < t_end and state == "play":  # keep the last attempt's cube track too
            f = cam.latest
            if f is not None and f is not last_frame:
                last_frame = f
                g = cv2.cvtColor(rectify(f, corners, size=SMALL), cv2.COLOR_BGR2GRAY)
                cube.append((cam.times[-1] - t0, cube_top(g)))
            time.sleep(0.005)
        if state == "play":
            results.append(cube)
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    finally:
        if sched:
            sched.stopping = True
        if tapper:
            tapper.stopping = True
            tapper.set_key(False)
            tapper.join(timeout=3)
        arm.bus.disconnect(disable_torque=False)
        cam.stopping = True
        cam.join(timeout=5)
        if args.record and cam.times:
            with open(out / "frames.csv", "w") as fh:
                fh.write("camera,frame,t\n")
                for i, t in enumerate(cam.times):
                    fh.write(f"scene,{i},{t:.4f}\n")
        log("end")

    if args.calibrate is not None and results:
        seen_t = []
        for cube in results:
            c = np.array([p for p in cube if not np.isnan(p[1])])
            if len(c) < 10:
                continue
            base = np.median(c[(c[:, 0] > 0.5) & (c[:, 0] < args.calibrate - 0.1), 1]) if np.any((c[:, 0] > 0.5) & (c[:, 0] < args.calibrate - 0.1)) else np.nan
            up = [t for t, y in c if t > args.calibrate - 0.3 and y < base - 0.04]
            if up and not np.isnan(base):
                seen_t.append(up[0])
        if seen_t:
            d = np.array(seen_t) - args.calibrate
            print(f"cube left the ground {np.median(d) * 1000:+.0f} ms after the intended {args.calibrate:.2f} s "
                  f"(per attempt: {', '.join(f'{x * 1000:+.0f}' for x in d)} ms, first camera frame showing it).")
            print(f"so use --offset {args.offset + float(np.median(d)) - 1 / 60:.3f} (half a camera frame taken off)")
        (out / "calibration.json").write_text(json.dumps({"seen_minus_intended_s": seen_t and (np.array(seen_t) - args.calibrate).tolist()}))


if __name__ == "__main__":
    main()
