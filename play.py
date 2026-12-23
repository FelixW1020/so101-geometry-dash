"""Play Geometry Dash through the arm: hold the space bar to press, let go to lift. Records both
cameras and every key press, for learning *when* to press from the pictures.

    source ~/so101/config.sh
    $PY play.py                  # a session: the arm waits at hover and follows the space bar; Esc ends it
    $PY play.py --selftest 60    # 60 made-up presses on the test page (tap mode), scored from its touch log

Keys: space (or right Shift) presses while held; Esc ends the session. Click the preview window first so
it has the keyboard: then the space bar types nowhere else. The keys are read system-wide (pynput), so
they work whichever window is in front.

The tap is setting B from tap_test.py: the press eased onto the glass to 4 mm past first touch (a
full-speed hit bounces); the lift to 6 mm above hover and then down to hover (gear friction leaves the
arm low when it comes *up* to a pose, and a stylus resting on the glass is a held touch). Positions are
tracked along the hover-press line (s: 0 = hover, 1 = press, below 0 = above hover) and every ramp moves
at the same speed, so a press that starts above hover takes a little longer but lands as gently. A
press is held at least `--min-hold` s; a new press waits until the lift has passed hover, so every
release reaches the glass as a release.

Output, runs/play/<date_time>/: scene.mp4 and wrist.mp4 (1280x720, 30 fps), frames.csv (camera, frame,
time), events.jsonl (key_down/key_up from the keyboard, press/held/lift/settle/hover from the arm),
meta.json (settings and tap poses). Times are the Mac's clock (time.time()).
"""

from __future__ import annotations

import argparse
import json
import random
import statistics as st
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kin  # noqa: E402
import page  # noqa: E402
from arm import Arm, level_roll, load_rig  # noqa: E402
from cams import Cam  # noqa: E402
from snap import camera_indices  # noqa: E402
from tap_test import measured_height, poses  # noqa: E402

TICK = 0.02  # s between goal writes during a ramp (as in tap_test)


class Log:
    def __init__(self, path: Path | None):
        self.f = open(path, "a") if path else None
        self.rows: list[dict] = []
        self.lock = threading.Lock()

    def __call__(self, kind: str, **kw) -> None:
        row = {"t": time.time(), "kind": kind, **kw}
        with self.lock:
            self.rows.append(row)
            if self.f:
                # default=float: numpy numbers (23 Dec: a float32 in "word_start_position" crashed a run)
                self.f.write(json.dumps(row, default=float) + "\n")
                self.f.flush()


class Tapper(threading.Thread):
    """Follows `want` (key held or not) with setting B's motion, writing arm goals every TICK."""

    def __init__(self, arm: Arm, hover: dict, press: dict, above: dict, log: Log, s_above: float,
                 press_ms: float, release_ms: float, settle_ms: float, min_hold: float):
        super().__init__(daemon=True)
        self.arm, self.hover, self.press, self.above, self.log = arm, hover, press, above, log
        self.s_above = s_above                       # e.g. -0.5: 6 mm above hover on a 12 mm hover-press line
        self.v_press = 1.0 / (press_ms / 1000)       # s units per second
        self.v_lift = (1.0 - s_above) / (release_ms / 1000)
        self.v_settle = (0.0 - s_above) / (settle_ms / 1000)
        self.min_hold = min_hold
        self.want = False
        self.s = 0.0
        self.phase = "hover"
        self.t_held = 0.0
        self.presses = 0
        self.wake = threading.Event()
        self.stopping = False
        self.error: BaseException | None = None
        self.last_heat = time.time()

    # -- called from the keyboard thread
    def set_key(self, down: bool) -> None:
        if down != self.want:
            self.want = down
            self.wake.set()

    # -- motion
    def goal_at(self, s: float) -> dict:
        if s >= 0:
            a, b, f = self.hover, self.press, s
        else:
            a, b, f = self.hover, self.above, s / self.s_above
        return {j: round(a[j] + (b[j] - a[j]) * f) for j in kin.ARM}

    def write(self) -> None:
        self.arm.goal.update(self.goal_at(self.s))
        try:
            self.arm.bus.sync_write("Goal_Position", self.arm.goal, normalize=False)
        except Exception:  # noqa: BLE001  a dropped packet: the next tick writes again
            pass

    def decide(self) -> bool:
        """Start a new ramp if the key asks for one. Returns True if the phase changed."""
        now = time.time()
        if self.want and (self.phase in ("hover", "settle") or (self.phase == "lift" and self.s <= 0)):
            self.phase = "press"
            self.presses += 1
            self.log("press", s=round(self.s, 3), n=self.presses)
            return True
        if not self.want and self.phase == "held" and now - self.t_held >= self.min_hold:
            self.phase = "lift"
            self.log("lift")
            return True
        return False

    def step(self, dt: float) -> None:
        if self.phase == "press":
            self.s = min(1.0, self.s + self.v_press * dt)
            if self.s >= 1.0:
                self.phase, self.t_held = "held", time.time()
                self.log("held")
        elif self.phase == "lift":
            self.s = max(self.s_above, self.s - self.v_lift * dt)
            if self.s <= self.s_above:
                self.phase = "settle"
                self.log("settle")
        elif self.phase == "settle":
            self.s = min(0.0, self.s + self.v_settle * dt)
            if self.s >= 0.0:
                self.phase = "hover"
                self.log("hover")

    def run(self) -> None:
        try:
            next_t = time.perf_counter()
            while not self.stopping or self.phase not in ("hover",):
                if self.stopping:
                    self.want = False
                self.wake.wait(max(0.0, next_t - time.perf_counter()))
                self.wake.clear()
                if self.decide():  # a new ramp starts now, not at the next tick
                    self.step(TICK)
                    self.write()
                    next_t = time.perf_counter() + TICK
                    continue
                if time.perf_counter() < next_t:
                    continue
                next_t += TICK
                if self.phase in ("press", "lift", "settle"):
                    self.step(TICK)
                    self.write()
                elif self.phase == "hover" and not self.want and time.time() - self.last_heat > 20:
                    self.last_heat = time.time()
                    self.arm.check_heat()
                    next_t = time.perf_counter() + TICK
        except BaseException as e:  # noqa: BLE001
            self.error = e
            self.log("error", text=str(e))


def preview(cams: list[Cam], tapper: Tapper, t0: float) -> np.ndarray:
    tiles = []
    for c in cams:
        f = c.latest if c.latest is not None else np.zeros((720, 1280, 3), np.uint8)
        tiles.append(cv2.resize(f, (480, 270)))
    img = cv2.hconcat(tiles)
    bar = np.full((40, img.shape[1], 3), 32, np.uint8)
    held = "PRESSING" if tapper.want else "-"
    text = f"space = press   Esc = end   |  {held:8s}  arm: {tapper.phase:6s}  presses {tapper.presses}  {time.time() - t0:5.0f} s"
    cv2.putText(bar, text, (10, 27), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (235, 235, 235), 1, cv2.LINE_AA)
    return cv2.vconcat([img, bar])


def selftest_schedule(n: int, seed: int = 0) -> list[tuple[float, float]]:
    """(press time, hold) pairs like real play: single taps, ship-style bursts, long holds."""
    rng = random.Random(seed)
    t, out = 1.0, []
    while len(out) < n:
        kind = rng.random()
        if kind < 0.55:  # single tap, cube jump
            out.append((t, rng.uniform(0.04, 0.25)))
            t += out[-1][1] + rng.uniform(0.35, 0.9)
        elif kind < 0.85:  # burst of quick taps (ship)
            for _ in range(rng.randint(3, 6)):
                out.append((t, rng.uniform(0.06, 0.15)))
                t += out[-1][1] + rng.uniform(0.08, 0.2)
            t += 0.5
        else:  # long hold
            out.append((t, rng.uniform(0.8, 2.0)))
            t += out[-1][1] + rng.uniform(0.4, 0.8)
    return out[:n]


def score_selftest(log: Log, log_start: int) -> dict:
    """Each key press should give exactly one touch on the page: delay from key down to touch down,
    and from key up to touch up."""
    keys = [r for r in log.rows if r["kind"] in ("key_down", "key_up")]
    touches = []
    for line in page.LOG.read_text()[log_start:].splitlines():
        if not line.strip():
            continue
        e = json.loads(line)
        if e.get("type") in ("down", "up", "cancel") and e.get("t_mac"):
            touches.append((e["t_mac"] / 1000.0, e["type"]))
    touches.sort()
    downs = [r["t"] for r in keys if r["kind"] == "key_down"]
    ups = [r["t"] for r in keys if r["kind"] == "key_up"]
    per = []
    for i, kd in enumerate(downs):
        end = downs[i + 1] if i + 1 < len(downs) else kd + 5
        ku = next((u for u in ups if u > kd), None)
        mine = [(t, ty) for t, ty in touches if kd <= t < end]
        td = [t for t, ty in mine if ty == "down"]
        tu = [t for t, ty in mine if ty != "down"]
        per.append({"hold": None if ku is None else ku - kd, "touches": len(td),
                    "down_ms": 1000 * (td[0] - kd) if td else None,
                    "up_ms": 1000 * (tu[-1] - ku) if tu and ku else None,
                    "gap_before": None if i == 0 or not ups else kd - max([u for u in ups if u < kd], default=kd)})
    n = [p["touches"] for p in per]
    d = sorted(p["down_ms"] for p in per if p["down_ms"] is not None)
    u = sorted(p["up_ms"] for p in per if p["up_ms"] is not None)
    out = {"presses": len(per), "touch_counts": {k: n.count(k) for k in sorted(set(n))}, "per_press": per}
    if d:
        out.update(down_median_ms=st.median(d), down_p10=d[int(0.1 * (len(d) - 1))], down_p90=d[int(0.9 * (len(d) - 1))])
    if u:
        out.update(up_median_ms=st.median(u), up_p10=u[int(0.1 * (len(u) - 1))], up_p90=u[int(0.9 * (len(u) - 1))])
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", type=int, default=0, help="made-up presses on the test page instead of the keyboard")
    ap.add_argument("--no-cameras", action="store_true")
    ap.add_argument("--no-preview", action="store_true")
    ap.add_argument("--hover", type=float, default=0.8)
    ap.add_argument("--press", type=float, default=0.4)
    ap.add_argument("--settle", type=float, default=0.6)
    ap.add_argument("--press-ms", type=float, default=60)
    ap.add_argument("--release-ms", type=float, default=80)
    ap.add_argument("--settle-ms", type=float, default=100)
    ap.add_argument("--min-hold", type=float, default=0.05)
    args = ap.parse_args()

    rig = load_rig()
    tap = rig.get("tap")
    if not tap or not rig.get("stylus_held"):
        sys.exit("Needs tap poses (tap_setup.py) and the stylus held (arm.py grip).")
    st_ = rig.get("stylus") or {}
    if st_.get("measured", "") > tap.get("saved", ""):
        sys.exit(f"The tap poses (saved {tap.get('saved')}) are older than the stylus's last measurement "
                 f"({st_.get('measured')}): the stylus changed. Run tap_setup.py --pitch {tap.get('pitch', 65):g} first.")
    hover, press, above = poses(tap, args.hover, args.press, args.settle)
    s_above = -args.settle / (args.hover + args.press)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    out = HERE / "runs" / ("selftest" if args.selftest else "play") / stamp
    out.mkdir(parents=True, exist_ok=True)
    log = Log(out / "events.jsonl")
    meta = {"started": stamp, "args": vars(args), "tap": tap, "s_above": s_above,
            "screen": rig.get("screen")}  # the screen's corners when this session began (the iPad moves)
    (out / "meta.json").write_text(json.dumps(meta, indent=1))

    cams: list[Cam] = []
    if not args.no_cameras and not args.selftest:
        idx = camera_indices()
        cams = [Cam("scene", idx["scene"], out / "scene.mp4"), Cam("wrist", idx["wrist"], out / "wrist.mp4")]
        for c in cams:
            c.start()

    arm = Arm()
    log_start = page.LOG.stat().st_size if page.LOG.exists() else 0
    tapper = None
    listener = None
    try:
        arm.start()
        arm.check_heat()
        log("approach")
        arm.move_raw(above, "above the tap spot", speed=150)  # come down to hover from above
        arm.move_raw(hover, "to hover", speed=150)
        time.sleep(0.5)
        log("ready", h_meas=round(measured_height(arm), 3))
        tapper = Tapper(arm, hover, press, above, log, s_above, args.press_ms, args.release_ms,
                        args.settle_ms, args.min_hold)
        tapper.start()
        t0 = time.time()

        if args.selftest:
            page.set_mode("tap")
            time.sleep(0.5)
            for t_press, hold in selftest_schedule(args.selftest):
                while time.time() < t0 + t_press:
                    time.sleep(0.001)
                log("key_down", key="selftest")
                tapper.set_key(True)
                while time.time() < t0 + t_press + hold:
                    time.sleep(0.001)
                log("key_up", key="selftest")
                tapper.set_key(False)
                if tapper.error:
                    raise tapper.error
            time.sleep(1.5)
        else:
            from pynput import keyboard
            done = threading.Event()
            press_keys = {keyboard.Key.space, keyboard.Key.shift_r}

            def on_press(key):
                if key in press_keys and not tapper.want:
                    log("key_down", key=str(key))
                    tapper.set_key(True)
                elif key == keyboard.Key.esc:
                    done.set()

            def on_release(key):
                if key in press_keys and tapper.want:
                    log("key_up", key=str(key))
                    tapper.set_key(False)

            listener = keyboard.Listener(on_press=on_press, on_release=on_release)
            listener.start()
            print(f"Recording to {out}. Hold space to press, Esc to end.", flush=True)
            show = not args.no_preview
            while not done.is_set():
                if tapper.error:
                    raise tapper.error
                if show:
                    try:
                        cv2.imshow("Geometry Dash recorder", preview(cams, tapper, t0))
                        if cv2.waitKey(30) & 0xFF == 27:
                            done.set()
                    except cv2.error:
                        show = False
                else:
                    time.sleep(0.05)
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    finally:
        if listener:
            listener.stop()
        if tapper:
            tapper.stopping = True
            tapper.set_key(False)
            tapper.join(timeout=3)
        log("end")
        f, l, h, p = arm.tip_now()
        for dz in (3.0, 2.0, 1.5):  # out of the way of hands on the iPad; 3 cm can be out of reach here
            try:
                arm.line_to(f, l, h + dz, p, tap.get("roll", level_roll()), label=f"up {dz:g} cm, out of the way")
                break
            except Exception as e:  # noqa: BLE001
                print(f"(lift {dz:g} cm at the end: {e})")
        arm.bus.disconnect(disable_torque=False)
        for c in cams:
            c.stopping = True
        for c in cams:
            c.join(timeout=5)
        if cams:
            with open(out / "frames.csv", "w") as fh:
                fh.write("camera,frame,t\n")
                for c in cams:
                    for i, t in enumerate(c.times):
                        fh.write(f"{c.name},{i},{t:.4f}\n")
        try:
            cv2.destroyAllWindows()
        except cv2.error:
            pass

    presses = sum(1 for r in log.rows if r["kind"] == "key_down")
    print(f"{presses} presses; saved {out}")
    for c in cams:
        if len(c.times) > 1:
            print(f"  {c.name}: {len(c.times)} frames, {len(c.times) / (c.times[-1] - c.times[0]):.1f} fps")
    if args.selftest:
        time.sleep(0.5)
        res = score_selftest(log, log_start)
        (out / "selftest.json").write_text(json.dumps(res, indent=1))
        print(f"touches per press {res['touch_counts']}; key down to touch: median {res.get('down_median_ms', float('nan')):.0f} ms "
              f"({res.get('down_p10', float('nan')):.0f}-{res.get('down_p90', float('nan')):.0f}); key up to lift: median "
              f"{res.get('up_median_ms', float('nan')):.0f} ms ({res.get('up_p10', float('nan')):.0f}-{res.get('up_p90', float('nan')):.0f})")


if __name__ == "__main__":
    main()
