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
import shipfb  # noqa: E402
from shipfb import icon_mask  # noqa: E402

SMALL = (148, 102)
MID = (296, 204)               # for finding the word "ATTEMPT"
WORD = cv2.imread(str(HERE / "assets" / "attempt_word.png"), cv2.IMREAD_GRAYSCALE)  # cut from a 15:25 frame
WORD_ROWS = (36, 76)           # rows of the 296x204 picture searched for the word
WORD_X0 = 106.8                # its left edge (px of 296) while it waits at the start (3-digit counter; 2-digit ~119);
                               # it sits there a frame or two before the level moves
WORD_V = 0.602 * 296           # its scroll speed, px per second
TEXT_R0 = 231.4                # right end of "ATTEMPT N" when an attempt starts (px of 296). The text is anchored
                               # at its right end (2 digits: 232.3, 3 digits: 231.4), so this holds for any counter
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


def text_right(g_mid: np.ndarray, x: float, row: int) -> float:
    """Right end of the text "ATTEMPT N" in the word's rows: the last bright column continuing from the
    word with gaps under 14 px (the number; 10 px missed narrow or open digits such as 4 and 7 after the game's
    counter restarted at 1, 21 Dec 19:22). Returns the word's own end if no number was found."""
    band = g_mid[WORD_ROWS[0] + row: WORD_ROWS[0] + row + WORD.shape[0], :] > 190
    cols = np.where(band.any(0))[0]
    last = end = int(x) + WORD.shape[1] - 4
    for c in cols[cols >= end]:
        if c - last > 14 or c > end + 70:
            break
        last = c
    return float(last)


def find_word(g_mid: np.ndarray, with_right: bool = False):
    """Best match of the word ATTEMPT: (score 0-1, left edge in px of 296[, right end of the text]).
    Scores ~0.9 when shown, under ~0.56 otherwise (21 Dec recordings): death flashes and glowing blocks
    don't look like it."""
    r = cv2.matchTemplate(g_mid[WORD_ROWS[0]:WORD_ROWS[1]], WORD, cv2.TM_CCOEFF_NORMED)
    _, mx, _, loc = cv2.minMaxLoc(r)
    x = float(loc[0])
    if 0 < loc[0] < r.shape[1] - 1:  # sub-pixel: parabola through the peak and its neighbours
        a, b, c = r[loc[1], loc[0] - 1], r[loc[1], loc[0]], r[loc[1], loc[0] + 1]
        den = a - 2 * b + c
        if den < 0:
            x += 0.5 * (a - c) / den
    if with_right:
        return float(mx), x, text_right(g_mid, loc[0], loc[1])
    return float(mx), x


def cube_top(g: np.ndarray) -> float:
    """Highest bright pixel in the cube's columns, above the ground line (fraction of height; smaller = higher)."""
    H, W = g.shape
    win = g[int(CUBE_ROWS[0] * H):int(CUBE_ROWS[1] * H), int(CUBE_COLS[0] * W):int(CUBE_COLS[1] * W)] > 150
    rows = np.where(win.sum(1) > 0)[0]
    return float("nan") if not len(rows) else (rows.min() + CUBE_ROWS[0] * H) / H


def cube_height(c_mid: np.ndarray, icon: str = "green") -> float:
    """Height of the cube (0 bottom .. 1 top of the 296x204 picture) from its colour in its columns
    (green: Felix's usual icon; white: for levels with green backgrounds, such as Jumper)."""
    m = icon_mask(c_mid[:, 74:134], icon)
    ys = np.where(m)[0]
    return 1 - float(np.median(ys)) / c_mid.shape[0] if len(ys) >= 8 else float("nan")


HALF_AIR = 0.2085   # s from take-off to the top of a ground jump (417 ms air time, 8 filmed jumps)


def takeoff_lag(T: np.ndarray, H: np.ndarray, tk: float) -> float | None:
    """Take-off time minus key time for a jump from rest at key time tk, from the peak of a parabola fitted
    to the cube's height (sub-frame). None if the cube was not resting before it or did not jump."""
    pre = H[(T >= tk - 0.10) & (T <= tk - 0.01)]
    pre = pre[pre == pre]
    if len(pre) < 2 or pre.max() - pre.min() > 0.015:
        return None
    w = (T > tk + 0.08) & (T < tk + 0.36) & (H == H)
    if w.sum() < 5:
        return None
    j = int(np.argmax(np.where(w, H, -1)))
    tp = T[j]
    sel = (np.abs(T - tp) <= 0.09) & (H == H)
    if sel.sum() < 5 or H[j] - np.median(pre) < 0.08:
        return None
    c = np.polyfit(T[sel] - tp, H[sel], 2)
    if c[0] >= 0:
        return None
    return float(tp - c[1] / (2 * c[0]) - HALF_AIR - tk)


RESPAWN = 0.99  # s from a death to the next attempt's start (12 deaths, 21 Dec 15:25)


class Tuner:
    """Learns the key from its own deaths. After each attempt the death time (next start - start -
    RESPAWN) says which press failed: the last one before the death, or the next one if the cube
    had already landed (> 0.55 s after it). That press is tried shifted by +30, -30, +60 ... ms in
    turn, around the best key so far; a key that gets further (by > 0.15 s) becomes the best."""

    SHIFTS = [-0.03, 0.03, -0.06, 0.06, -0.09, 0.09, -0.12, 0.12]  # earlier first: late jumps were the usual failure
    FRONTIER_S = 1.5  # deaths more than this before the best death are noise, not a press to fix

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
        if not improved and t_death < self.best_death - self.FRONTIER_S:
            # Died well before the furthest point reached: that stretch has been flown with the best
            # key, so this was scatter (21 Dec 18:39: a lone death at press 61 dropped the work on
            # presses 91-92). Keep the key and any shift being tried.
            self.log("tune", death=round(t_death, 3), best=round(self.best_death, 3), blamed=i, shift=None,
                     note="before the furthest point: left alone")
            return [tuple(p) for p in self.current], i, None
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

    def shift(self, dt: float) -> None:
        with self.lock:
            self.plan = sorted((t + dt, down, i) for t, down, i in self.plan)

    def set_plan(self, plan):
        with self.lock:
            self.plan = sorted(plan)
            self.tapper.set_key(False)

    def when(self, i: int, down: bool) -> float | None:
        """Mac time at which press i's touch-down (down=True) or release is due; None once sent."""
        with self.lock:
            for t, d, j in self.plan:
                if j == i and d == down:
                    return t
        return None

    def adjust(self, i: int, down: bool, dt: float) -> bool:
        """Move one event (press i's touch-down or release) by dt seconds if it has not been sent."""
        with self.lock:
            for k, (t, d, j) in enumerate(self.plan):
                if j == i and d == down:
                    self.plan[k] = (t + dt, d, j)
                    self.plan.sort()
                    return True
        return False

    def run(self):
        while not self.stopping:
            with self.lock:
                # One clock reading for both lists. (Until 21 Dec 19:55 each comparison read the clock again, so an
                # event that came due between the two passes was in neither list and was silently dropped: 32 of
                # ~10,000 events that day, 17% of attempts. A dropped release left the touch held -- the cube
                # re-jumped on every landing -- and a dropped press was a missed jump.)
                now = time.time()
                due = [p for p in self.plan if p[0] <= now]
                self.plan = [p for p in self.plan if p[0] > now]
            for t, down, i in due:
                self.tapper.set_key(down)
                self.log("key_down" if down else "key_up", key="schedule", i=i, late_ms=round(1000 * (time.time() - t), 1))
            time.sleep(0.001)


# ---------------------------------------------------------------------------------------------
# Geometry clock (22 Dec, Jumper): the start read from the scrolling "ATTEMPT" text was 30-60 ms
# behind the game there. Known block edges (from the level file, stored in the key as
# clock_edges) are found in the top band of the picture; where they are on screen, relative to
# the player's fixed column, gives the game time directly.
# ---------------------------------------------------------------------------------------------
GEO_XC = 106.6                 # the player's screen column (px of 296): the game's camera keeps it there
GEO_K = 180.0 / 311.58         # px of 296 per level unit (the level scrolls ~180 px/s at 311.58 units/s)
GEO_U = 311.58                 # level units per second
GEO_WIN_S, GEO_MIN_N, GEO_STEP_S = 3.0, 60, 0.005   # re-anchor from 3 s of edges, >= 60 of them, in >= 5 ms steps
GEO_LO_S, GEO_HI_S = 0.02, 0.12                     # the correction stays in this range (22 Dec: +20..+90 ms)


def geo_clock_errors(c_mid: np.ndarray, edges: np.ndarray, tau: float, win: float = 6.0) -> list[float]:
    """For one frame whose game time is believed to be tau: how far ahead (s) the game really is,
    from every known edge visible in the top band (one value per matched edge)."""
    hsv = cv2.cvtColor(c_mid[1:66], cv2.COLOR_BGR2HSV)
    prof = ((hsv[..., 1] < 80) & (hsv[..., 2] > 160)).sum(axis=0).astype(float)
    sx_pred = GEO_XC + GEO_K * (edges - GEO_U * tau)
    out = []
    for sp in sx_pred[(sx_pred > 8) & (sx_pred < 288)]:
        lo, hi = int(sp - win), int(sp + win) + 1
        seg = prof[lo:hi]
        if seg.max() < 5:
            continue
        j = int(np.argmax(seg))
        if 0 < j < len(seg) - 1:
            a, b, c = seg[j - 1], seg[j], seg[j + 1]
            den = a - 2 * b + c
            if den != 0:
                j = j + 0.5 * (a - c) / den
        out.append(float((sp - (lo + j)) / (GEO_K * GEO_U)))
    return out


def ship_feedback_step(fb: dict, tg: float, c_mid: np.ndarray, args, sched: "Scheduler", log) -> None:
    """One camera frame for one ship section's filter: measure the ship (inside the section), then
    decide the shift of every touch of the section that is about to be sent."""
    filt = fb["filt"]
    if fb["t_from"] - 0.02 <= tg <= fb["t_to"]:
        fb["n_frames"] = fb.get("n_frames", 0) + 1
        if fb["n_frames"] <= 6:            # the game's camera is still swinging into ship mode
            return_now = True
        else:
            return_now = False
        # The game's ship-mode view is the same in every level: fixed rows (22 Dec: detecting the dark
        # floor/ceiling bands live gave 8-14 / 169-183 between runs; the frames show 19-20 / 188).
        rows = (shipfb.ROW_CEIL, shipfb.ROW_FLOOR)
        yr = filt.y_ref_at(tg)
        if yr is not None and not return_now and rows is not None:
            row_pred = shipfb.level_row(yr + float(filt.d[0]), rows)
            meas_sd, how = None, "colour"
            if shipfb.background_matches(c_mid, args.icon):
                # 22 Dec: Jumper's background turns the icon's colour (pure green) at the first flip
                ib = int(round((tg - fb["t_from"]) * fb["blocked_hz"]))
                blk = fb["blocked"][ib] if 0 <= ib < len(fb["blocked"]) else []
                row = shipfb.find_ship_row_contrast(c_mid, row_pred, blocked=blk)
                meas_sd, how = 4.0, "contrast"
            else:
                row = shipfb.find_ship_row(c_mid, args.icon, row_pred)
            y = shipfb.level_y(row, rows) if row is not None else float("nan")
            innov = filt.update(tg, [y], meas_sd=meas_sd)
            log("ship_meas", sec=fb["name"], how=how, t=round(tg, 4), row=None if row is None else round(row, 2),
                y=None if y != y else round(y, 2), yref=round(yr, 2),
                innov=None if innov is None or innov[0] != innov[0] else round(float(innov[0]), 2),
                d=round(float(filt.d[0]), 2), v=round(float(filt.v[0]), 1), b_ms=round(1000 * float(filt.b[0]), 1),
                dl_ms=round(1000 * float(filt.dl[0]), 1), rows=[round(r, 1) for r in rows])
    now = time.time()
    while fb["pending"]:
        j, f = fb["pending"][0]
        i_g = fb["j0"] + j
        t_send = sched.when(i_g, f == 0)
        if t_send is None:                  # already sent (or the attempt's plan was cleared)
            filt.assume(j, f, 0.0)
            fb["pending"].pop(0)
            log("ship_shift", sec=fb["name"], i=i_g, release=bool(f), missed=True)
            continue
        if t_send - now > args.fb_lead:
            break
        delta = float(filt.decide(j, f, apply=not args.fb_dry_run)[0])
        if not args.fb_dry_run:
            sched.adjust(i_g, f == 0, delta)
        fb["pending"].pop(0)
        log("ship_shift", sec=fb["name"], i=i_g, release=bool(f), shift_ms=round(1000 * delta, 2),
            applied=not args.fb_dry_run, d=round(float(filt.d[0]), 2), v=round(float(filt.v[0]), 1))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--key", help="answer key JSON with presses [{t_down, t_up}, ...] in seconds of game time")
    ap.add_argument("--calibrate", type=float, help="instead of a key: one press at this game time in every attempt")
    ap.add_argument("--offset", type=float, default=0.287, help="s: arm delay + screen-to-camera delay")
    ap.add_argument("--attempts", type=int, default=5)
    ap.add_argument("--level-s", type=float, default=84.7, help="level length; no restart 10 s past it = completed")
    ap.add_argument("--release-delay", type=float, default=0.04,
                    help="s added to each release: a touch registers ~52 ms after its command, a release ~10 ms "
                         "after its command, so without this every hold comes out ~42 ms short")
    ap.add_argument("--tune", action="store_true", help="learn the key from the deaths (needs --key)")
    ap.add_argument("--tune-from", type=int, default=1, help="only adjust presses from this number on (1-based)")
    ap.add_argument("--horizon", type=float, default=10.0,
                    help="s the cube can run past the key's last press before a death reading is called a missed restart")
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--live-timing", action="store_true",
                    help="time every ground jump's take-off from the camera and shift the remaining presses so the "
                         "median take-off stays at --target-lag (the iPad's delay drifts 10-30 ms in a session)")
    ap.add_argument("--target-lag", type=float, default=-0.003,
                    help="s: take-off minus key time to hold (median of the 16:44-17:31 runs that led to the completion)")
    ap.add_argument("--hover", type=float, default=1.8)
    ap.add_argument("--press", type=float, default=0.6)
    ap.add_argument("--press-ms", type=float, default=80)
    ap.add_argument("--release-ms", type=float, default=80)
    ap.add_argument("--min-hold", type=float, default=0.1)
    ap.add_argument("--icon", choices=["green", "white"], default="green", help="the player's colour on camera")
    ap.add_argument("--ship-feedback", action="store_true",
                    help="steer the ship sections from the camera (the key needs ship_feedback, as jumper.json)")
    ap.add_argument("--fb-dry-run", action="store_true",
                    help="with --ship-feedback: compute and log the shifts but send every touch unshifted")
    ap.add_argument("--fb-lead", type=float, default=0.05,
                    help="s: decide a ship touch's shift this long before it is sent")
    ap.add_argument("--geo-clock", action="store_true",
                    help="correct the clock from where known block edges are on screen (key needs clock_edges)")
    ap.add_argument("--geo-prior", type=float, default=0.045,
                    help="s: how far ahead of the text-based start the game is assumed to be until measured")
    args = ap.parse_args()
    if not args.key and args.calibrate is None:
        sys.exit("give --key or --calibrate")

    rig = load_rig()
    tap = rig.get("tap")
    st_ = rig.get("stylus") or {}
    if not tap or not rig.get("stylus_held") or st_.get("measured", "") > tap.get("saved", ""):
        sys.exit("Needs fresh tap poses (tap_setup.py after the last stylus measurement) and the stylus held.")
    corners = np.array(rig["screen"]["corners_hd"], float)
    ship_fb = []
    geo_edges = np.zeros(0)
    press_section: list[str] = []
    if args.key:
        key_full = json.loads(Path(args.key).read_text())
        key = key_full["presses"]
        presses = [(p["t_down"], p["t_up"]) for p in key]
        press_section = [p.get("section", "") for p in key]
        if args.geo_clock:
            geo_edges = np.array(key_full.get("clock_edges") or [], dtype=float)
            if not len(geo_edges):
                sys.exit("--geo-clock: this key has no clock_edges")
        if args.ship_feedback:
            ship_fb = key_full.get("ship_feedback") or []
            if not ship_fb:
                sys.exit("--ship-feedback: this key has no ship_feedback data")
    else:
        presses = [(args.calibrate, args.calibrate + 0.12)]
        if args.ship_feedback:
            sys.exit("--ship-feedback needs --key")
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
        fbs: list[dict] = []
        geo_corr, geo_buf = 0.0, []
        w_text = None           # width of "ATTEMPT N" (word left edge to number's right end), last measured
        off_eff = args.offset   # offset in use; --live-timing moves it with the measured take-offs
        u_hist: list[float] = []
        press_off: dict[int, float] = {}
        hist_t: list[float] = []
        hist_h: list[float] = []
        next_meas = 0
        x0_known = WORD_X0      # where the word waits at the start; moves with the counter's digit count
        pre = []                # (t, x) of the word's first frames in this attempt, still or moving
        last_frame, attempts, cube, completed = None, 0, [], False
        while attempts < args.attempts:
            if tapper.error:
                raise tapper.error
            f = cam.latest
            if f is None or f is last_frame:
                time.sleep(0.002)
                continue
            last_frame = f
            tf = cam.times[-1]
            c_mid = rectify(f, corners, size=MID)
            g_mid = cv2.cvtColor(c_mid, cv2.COLOR_BGR2GRAY)
            g = cv2.resize(g_mid, SMALL, interpolation=cv2.INTER_AREA)
            score, xw, xr_text = find_word(g_mid, with_right=True)
            seen.append(score)
            # A new attempt: the word is there now and was absent for the last 10 frames (~0.33 s).
            new_text = score >= 0.7 and max(seen[-11:-1] or [0]) < 0.7
            if state == "wait":
                if new_text:  # (a death burst is also sudden and bright, but nowhere near x 0.77)
                    sched.set_plan([])
                    state, track, t_seen, pre = "track", [], tf, []
                    log("attempt_text", t_frame=tf)
            elif state == "track":
                if tf - t_seen > 1.2 and len(track) < 6:  # it never scrolled: a menu title, not an attempt
                    log("not_text", reason="did not scroll", moving_frames=len(track))
                    state = "wait"
                    continue
                # moving frames only (every ~3rd frame scores low: skipped), and only where the word can be:
                # left of the previous position by 0-40 px (stray matches elsewhere in the band are dropped)
                if score >= 0.7 and len(pre) < 3:
                    pre.append((tf, xw))
                    # two frames 1 frame apart at the same place: the word is waiting at its start position
                    if len(pre) >= 2 and abs(pre[-1][1] - pre[-2][1]) < 1.5 and pre[-1][0] - pre[-2][0] < 0.05:
                        if abs((pre[-1][1] + pre[-2][1]) / 2 - x0_known) > 0.8:
                            log("word_start_position", x0=round((pre[-1][1] + pre[-2][1]) / 2, 2), was=round(x0_known, 2))
                        x0_known = (pre[-1][1] + pre[-2][1]) / 2
                x0_gate = TEXT_R0 - w_text if w_text is not None else x0_known   # where this text waits
                if score >= 0.7 and xw < x0_gate - 1.0 and (not track or track[-1][1] - 40 <= xw <= track[-1][1] + 2):
                    track.append((tf, xw, xr_text))
                if len(track) >= 6:
                    tt, xx, rr = np.array(track).T
                    v = np.polyfit(tt, xx, 1)[0]
                    # The text is anchored at its right end (TEXT_R0), so the word starts at TEXT_R0 - width, where
                    # width = word's left edge to the number's right end: ~125 px with 3 digits, ~114 with 2, ~102 with 1.
                    # Use the width measured in any frame of this attempt, else the previous attempt's. (Before 21 Dec
                    # 19:45 a missing number fell back to the 3-digit start: with a 1-digit counter that made the start
                    # 120-130 ms late and killed attempts at press 2.)
                    wid = (rr - xx)[((rr - xx) > 95) & ((rr - xx) < 140)]
                    if len(wid):
                        w_text = float(np.median(wid))
                    w_use = w_text if w_text is not None else TEXT_R0 - x0_known
                    est = tt + (xx + w_use - TEXT_R0) / WORD_V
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
                                 else (f"press {i_bl + 1} is before --tune-from: left alone" if i_bl < tuner.tune_from
                                       else "past the key's last press" if i_bl >= len(presses)
                                       else f"press {i_bl + 1} was flown before, so this was scatter: left alone")), flush=True)
                    t0_prev = t0
                    plan = []
                    for i, (td, tu) in enumerate(presses):
                        plan += [(t0 + td - off_eff, True, i), (t0 + tu - off_eff + args.release_delay, False, i)]
                    sched.set_plan([p for p in plan if p[0] > time.time()])
                    late = [i for i, (td, _) in enumerate(presses) if t0 + td - off_eff <= time.time()]
                    press_off = {i: off_eff for i in range(len(presses))}   # offset each press was planned with
                    hist_t, hist_h, next_meas = [], [], 0
                    geo_corr, geo_buf = 0.0, []
                    if args.geo_clock and args.geo_prior:
                        sched.shift(-args.geo_prior)      # the game is ahead of the text's start
                        geo_corr = args.geo_prior
                    fbs = []
                    for sfb in ship_fb:   # one filter per ship section, fresh for every attempt
                        j0, nj = sfb["first_event"], sfb["n_events"]
                        filt = shipfb.ShipFilter(1, sfb["y_ref"], sfb["k0"], sfb["hz"], presses[j0:j0 + nj],
                                                 sfb["sensitivity"], sfb["landings_t"], sfb["flips_t"],
                                                 sfb.get("controller"))
                        fbs.append({"name": sfb["section"], "filt": filt, "j0": j0,
                                    "blocked": sfb.get("blocked", []), "blocked_hz": sfb.get("blocked_hz", 60),
                                    "t_from": sfb["k0"] / sfb["hz"],
                                    "t_to": (sfb["k0"] + len(sfb["y_ref"])) / sfb["hz"], "rows": [],
                                    "pending": [(j, f) for j in range(nj) for f in (0, 1)]})
                    log("attempt", n=attempts, t0_cam=t0, speed=v, spread_ms=round(1000 * float(np.std(est)), 1), skipped=late)
                    print(f"attempt {attempts}: start {t0:.3f} (scroll {v:+.3f}/s); {len(presses)} presses scheduled"
                          + (f", {len(late)} already too late" if late else ""), flush=True)
                    state, cube = "play", []
            elif state == "play":
                cube.append((tf - t0, cube_top(g)))
                if args.live_timing:
                    hist_t.append(tf - t0)
                    hist_h.append(cube_height(c_mid, args.icon))
                    while next_meas < len(presses) and tf - t0 > presses[next_meas][0] + 0.47:
                        i_m = next_meas
                        next_meas += 1
                        if press_section and press_section[i_m].startswith("ship"):
                            continue          # a ship touch is not a jump
                        lag = takeoff_lag(np.array(hist_t), np.array(hist_h), presses[i_m][0])
                        if lag is None:
                            continue
                        u = lag - args.target_lag + (press_off[i_m] - args.offset)   # drift vs the starting offset
                        recent = [x for x in u_hist[-9:]]
                        if len(recent) >= 5 and abs(u - float(np.median(recent))) > 0.04:
                            log("timing", i=i_m, lag_ms=round(1000 * lag, 1), skipped="outlier")
                            continue
                        u_hist.append(u)
                        new_off = args.offset + float(np.median(u_hist[-9:])) if len(u_hist) >= 3 else off_eff
                        log("timing", i=i_m, lag_ms=round(1000 * lag, 1), u_ms=round(1000 * u, 1), offset=round(new_off, 4))
                        if abs(new_off - off_eff) >= 0.003:
                            sched.shift(-(new_off - off_eff))        # a larger offset means pressing earlier
                            now_ = time.time()
                            for j in range(len(presses)):           # only presses not yet sent
                                if t0 + presses[j][0] - off_eff > now_:
                                    press_off[j] = new_off
                            off_eff = new_off
                if args.geo_clock and len(geo_edges):
                    tau = tf - t0 + geo_corr
                    errs = geo_clock_errors(c_mid, geo_edges, tau)
                    geo_buf += [(tau, e) for e in errs]
                    geo_buf = [q for q in geo_buf if q[0] > tau - GEO_WIN_S]
                    if len(geo_buf) >= GEO_MIN_N:
                        vals = np.array([e for _, e in geo_buf])
                        vals = vals[np.abs(vals - np.median(vals)) < 0.012]   # drop stray matches
                        if len(vals) >= GEO_MIN_N // 2:
                            est = float(np.mean(vals))
                            if GEO_STEP_S <= abs(est) < 0.08:
                                new = min(max(geo_corr + est, GEO_LO_S), GEO_HI_S)
                                est = new - geo_corr
                                if abs(est) > 1e-6:
                                    sched.shift(-est)         # the game is ahead by est: press earlier
                                    geo_corr = new
                                    geo_buf = [(t_, e_ - est) for t_, e_ in geo_buf]
                                    log("geo_clock", t=round(tau, 3), step_ms=round(1000 * est, 1),
                                        corr_ms=round(1000 * geo_corr, 1), n=int(len(vals)))
                for fb in fbs:
                    ship_feedback_step(fb, tf - t0 + geo_corr, c_mid, args, sched, log)
                if tf - t0 > args.level_s + 10:   # no death, no restart: the level was completed
                    log("level_complete", n=attempts, t0_cam=t0)
                    print(f"attempt {attempts}: no restart {args.level_s + 10:.0f} s after its start - LEVEL COMPLETE", flush=True)
                    completed = True
                    break
                if new_text:   # next attempt's text: the last one ended
                    sched.set_plan([])  # its remaining presses must not spill into the new attempt
                    results.append(cube)
                    state, track, t_seen, pre = "track", [], tf, []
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
