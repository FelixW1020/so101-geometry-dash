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
MID = (296, 204)               # for finding the word "ATTEMPT"
WORD = cv2.imread(str(HERE / "assets" / "attempt_word.png"), cv2.IMREAD_GRAYSCALE)  # cut from a 15:25 frame
WORD_ROWS = (36, 76)           # rows of the 296x204 picture searched for the word
WORD_X0 = 106.8                # its left edge (px of 296) while it waits at the start (3-digit counter; 2-digit ~119);
                               # it sits there a frame or two before the level moves
WORD_V = 0.602 * 296           # its scroll speed, px per second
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


def find_word(g_mid: np.ndarray) -> tuple[float, float]:
    """Best match of the word ATTEMPT: (score 0-1, left edge in px of 296). Scores ~0.9 when shown,
    under ~0.56 otherwise (21 Dec recordings): death flashes and glowing blocks don't look like it."""
    r = cv2.matchTemplate(g_mid[WORD_ROWS[0]:WORD_ROWS[1]], WORD, cv2.TM_CCOEFF_NORMED)
    _, mx, _, loc = cv2.minMaxLoc(r)
    x = float(loc[0])
    if 0 < loc[0] < r.shape[1] - 1:  # sub-pixel: parabola through the peak and its neighbours
        a, b, c = r[loc[1], loc[0] - 1], r[loc[1], loc[0]], r[loc[1], loc[0] + 1]
        den = a - 2 * b + c
        if den < 0:
            x += 0.5 * (a - c) / den
    return float(mx), x


def cube_top(g: np.ndarray) -> float:
    """Highest bright pixel in the cube's columns, above the ground line (fraction of height; smaller = higher)."""
    H, W = g.shape
    win = g[int(CUBE_ROWS[0] * H):int(CUBE_ROWS[1] * H), int(CUBE_COLS[0] * W):int(CUBE_COLS[1] * W)] > 150
    rows = np.where(win.sum(1) > 0)[0]
    return float("nan") if not len(rows) else (rows.min() + CUBE_ROWS[0] * H) / H


RESPAWN = 0.99  # s from a death to the next attempt's start (12 deaths, 21 Dec 15:25)


class Tuner:
    """Learns the key from its own deaths. After each attempt the death time (next start - start -
    RESPAWN) says which press failed: the last one before the death, or the next one if the cube
    had already landed (> 0.55 s after it). That press is tried shifted by +30, -30, +60 ... ms in
    turn, around the best key so far; a key that gets further (by > 0.15 s) becomes the best."""

    SHIFTS = [0.03, -0.03, 0.06, -0.06, 0.09, -0.09, 0.12, -0.12]

    def __init__(self, presses, log: "Log", path: Path, tune_from: int = 1):
        self.best = [list(p) for p in presses]
        self.current = [list(p) for p in presses]
        self.best_death, self.idx, self.k = -1.0, None, -1
        self.log, self.path = log, path
        self.tune_from = tune_from - 1  # presses before this one are left alone (deaths there are noise)

    def blame(self, t_death: float) -> int:
        downs = [p[0] for p in self.current]
        before = [i for i, t in enumerate(downs) if t < t_death - 0.02]
        if not before:
            return 0
        i = before[-1]
        return i + 1 if t_death - downs[i] > 0.55 else i

    def plausible(self, t_death: float, horizon: float) -> bool:
        """A missed restart merges two attempts and reads as a long survival. Without more presses
        than the key has, the cube cannot live long past the key's last press: with the section-1 key
        (last press 22.3 s) every full clear crashed in the ship section at 30.2-30.8 s (21 Dec 16:30),
        so the default allowance is 10 s past the last press."""
        return 0.3 < t_death < horizon

    def update(self, t_death: float):
        improved = t_death > self.best_death + 0.15
        if improved:
            self.best_death, self.best = t_death, [list(p) for p in self.current]
        i = self.blame(t_death)
        if i < self.tune_from:
            self.log("tune", death=round(t_death, 3), best=round(self.best_death, 3), blamed=i, shift=None,
                     note="before --tune-from: left alone")
            return [tuple(p) for p in self.current], i, None
        self.k = 0 if (i != self.idx or improved) else (self.k + 1) % len(self.SHIFTS)
        self.idx = i
        self.current = [list(p) for p in self.best]
        shift = None
        if i < len(self.current):
            shift = self.SHIFTS[self.k]
            self.current[i] = [self.current[i][0] + shift, self.current[i][1] + shift]
        self.log("tune", death=round(t_death, 3), best=round(self.best_death, 3), blamed=i, shift=shift)
        self.path.write_text(json.dumps({"best_death_s": self.best_death, "presses": [
            {"t_down": round(a, 4), "t_up": round(b, 4)} for a, b in self.best]}, indent=1))
        return [tuple(p) for p in self.current], i, shift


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
    ap.add_argument("--release-delay", type=float, default=0.04,
                    help="s added to each release: a touch registers ~52 ms after its command, a release ~10 ms "
                         "after its command, so without this every hold comes out ~42 ms short")
    ap.add_argument("--tune", action="store_true", help="learn the key from the deaths (needs --key)")
    ap.add_argument("--tune-from", type=int, default=1, help="only adjust presses from this number on (1-based)")
    ap.add_argument("--horizon", type=float, default=10.0,
                    help="s the cube can run past the key's last press before a death reading is called a missed restart")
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
    if args.tune and not args.key:
        sys.exit("--tune needs --key")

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
        tuner = Tuner(presses, log, out / "key_tuned.json", args.tune_from) if args.tune else None
        t0_prev = None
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
            g_mid = cv2.cvtColor(rectify(f, corners, size=MID), cv2.COLOR_BGR2GRAY)
            g = cv2.resize(g_mid, SMALL, interpolation=cv2.INTER_AREA)
            score, xw = find_word(g_mid)
            seen.append(score)
            # A new attempt: the word is there now and was absent for the last 10 frames (~0.33 s).
            new_text = score >= 0.7 and max(seen[-11:-1] or [0]) < 0.6
            if state == "wait":
                if new_text:  # (a death burst is also sudden and bright, but nowhere near x 0.77)
                    sched.set_plan([])
                    state, track, t_seen = "track", [], tf
                    log("attempt_text", t_frame=tf)
            elif state == "track":
                if tf - t_seen > 1.2 and len(track) < 6:  # it never scrolled: a menu title, not an attempt
                    log("not_text", reason="did not scroll", moving_frames=len(track))
                    state = "wait"
                    continue
                # moving frames only (every ~3rd frame scores low: skipped), and only where the word can be:
                # left of the previous position by 0-40 px (stray matches elsewhere in the band are dropped)
                if score >= 0.7 and xw < WORD_X0 - 1.0 and (not track or track[-1][1] - 40 <= xw <= track[-1][1] + 2):
                    track.append((tf, xw))
                if len(track) >= 6:
                    tt, xx = np.array(track).T
                    v = np.polyfit(tt, xx, 1)[0]
                    est = tt + (xx - WORD_X0) / WORD_V      # each frame's own estimate, at the known speed
                    inl = np.abs(est - np.median(est)) < 0.015
                    est = est[inl] if inl.sum() >= 5 else est
                    t0 = float(np.median(est))
                    if not (-230 < v < -130) or np.std(est) > 0.02:   # not the word scrolling: start over
                        log("not_text", speed=v, spread=float(np.std(est)))
                        state = "wait"
                        continue
                    attempts += 1
                    t_death = None if t0_prev is None else t0 - t0_prev - RESPAWN
                    horizon = max(p[1] for p in presses) + args.horizon
                    if tuner and t_death is not None and not tuner.plausible(t_death, horizon):
                        log("tune_skip", death=round(t_death, 3), horizon=horizon)
                        print(f"  previous attempt read {t_death:.2f} s: a restart was missed, not learning from it", flush=True)
                    elif tuner and t_death is not None:
                        presses, i_bl, sh = tuner.update(t_death)
                        print(f"  previous attempt died at {t_death:.2f} s (best {tuner.best_death:.2f} s); "
                              + (f"trying press {i_bl + 1} shifted {sh * 1000:+.0f} ms" if sh is not None
                                 else (f"press {i_bl + 1} is before --tune-from: left alone" if i_bl < len(presses)
                                       else "past the key's last press")), flush=True)
                    t0_prev = t0
                    plan = []
                    for i, (td, tu) in enumerate(presses):
                        plan += [(t0 + td - args.offset, True, i), (t0 + tu - args.offset + args.release_delay, False, i)]
                    sched.set_plan([p for p in plan if p[0] > time.time()])
                    late = [i for i, (td, _) in enumerate(presses) if t0 + td - args.offset <= time.time()]
                    log("attempt", n=attempts, t0_cam=t0, speed=v, spread_ms=round(1000 * float(np.std(est)), 1), skipped=late)
                    print(f"attempt {attempts}: start {t0:.3f} (scroll {v:+.3f}/s); {len(presses)} presses scheduled"
                          + (f", {len(late)} already too late" if late else ""), flush=True)
                    state, cube = "play", []
            elif state == "play":
                cube.append((tf - t0, cube_top(g)))
                if new_text:   # next attempt's text: the last one ended
                    sched.set_plan([])  # its remaining presses must not spill into the new attempt
                    results.append(cube)
                    state, track, t_seen = "track", [], tf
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
