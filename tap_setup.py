"""Find where the stylus meets the iPad glass at the tap spot, and save hover and press poses.

    $PY tap_setup.py --pitch 40            # descend at the default spot, correct sideways, save
    $PY tap_setup.py --pitch 40 --u 0.12 --v 0.25

Needs: the test page full screen on the iPad (rig_check.py --save done), the stylus gripped
(arm.py grip). The page shows a ring at the tap spot. The arm holds the tip at the chosen pitch,
comes down slowly (straight down, so the stylus moves straight down too, whatever its length)
and stops at the first touch the page reports, or when the motors show the stylus is pressing on
something without a touch registering (measured height stops following the command by 3 mm), or
when the jaws would come within 2 cm of the glass. Then it lifts, moves sideways by how far the
touch landed from the ring, and repeats until within 4 mm.

Saved in rig.json["tap"]: the spot, pitch, roll, tip position, the tip height at first touch, and
joint goals for HOVER (stylus 8 mm above the glass) and PRESS (2.5 mm past first touch).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kin  # noqa: E402
import page  # noqa: E402
from arm import Arm, level_roll, load_rig, save_rig  # noqa: E402

HOVER_CM = 0.8
PRESS_CM = 0.25
STEP_CM = 0.1
RATE = 12            # descent steps per second (1.2 cm/s)
GLASS_CM = 0.7       # the iPad's glass above the table, roughly
JAW_CLEAR_CM = 2.0   # never bring jaws or wrist nearer the glass than this


def screen_to_table(rig: dict):
    import cv2
    c = np.float32(rig["screen"]["corners_table_cm"])
    H = cv2.getPerspectiveTransform(np.float32([[0, 0], [1, 0], [1, 1], [0, 1]]), c)

    def f(u, v):
        p = H @ [u, v, 1.0]
        return p[:2] / p[2]
    return f


def joints_for(fwd, left, h, pitch, roll, seed=None):
    q4 = kin.solve(fwd, left, h, pitch, seed=seed)
    return None if q4 is None else np.array([*q4, roll])


def measured_height(arm: Arm) -> float:
    d = kin.to_deg(arm.raw())
    return float(kin.fk(d[:5])[0][1] - kin.TABLE_Z)


def descend(arm: Arm, fwd, left, pitch, roll, h_start, events: page.Events):
    """Straight down from h_start until a touch, a push without touch, or the clearance floor.
    Returns (event or None, commanded tip height at the stop, reason)."""
    q = joints_for(fwd, left, h_start, pitch, roll)
    arm.move_joints(dict(zip(kin.ARM, q)), "above the spot")
    time.sleep(0.5)
    events.poll()  # forget anything before the descent
    offset0 = measured_height(arm) - h_start  # sag: the arm hangs a little below its goal
    h = h_start
    t0 = time.perf_counter()
    k = 0
    while True:
        h -= STEP_CM
        k += 1
        q = joints_for(fwd, left, h, pitch, roll, seed=q[1:4])
        if q is None:
            return None, h + STEP_CM, "no arm pose below this height"
        low = float(kin.fk(q)[2] - kin.TABLE_Z)
        if low < GLASS_CM + JAW_CLEAR_CM:
            return None, h + STEP_CM, f"jaws/wrist would come within {JAW_CLEAR_CM} cm of the glass"
        arm.goal.update(kin.to_raw(q, kin.ARM))
        arm.bus.sync_write("Goal_Position", arm.goal, normalize=False)
        time.sleep(max(0.0, t0 + k / RATE - time.perf_counter()))
        for e in events.poll():
            if e.get("type") == "down":
                return e, h, "touch"
        if k % 3 == 0 and measured_height(arm) - h - offset0 > 0.3:
            return None, h, "pressing on something but no touch registered"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pitch", type=float, required=True, help="how far the fingers point below level (deg)")
    ap.add_argument("--roll", type=float, default=None, help="wrist roll (deg); default: jaws close sideways")
    ap.add_argument("--u", type=float, default=0.12, help="tap spot across the screen, 0 = left edge")
    ap.add_argument("--v", type=float, default=0.25, help="tap spot down the screen, 0 = top edge")
    ap.add_argument("--start", type=float, default=16.0, help="tip height to start descending from (cm)")
    ap.add_argument("--tries", type=int, default=4)
    args = ap.parse_args()

    rig = load_rig()
    if "screen" not in rig or not rig["screen"].get("corners_table_cm"):
        sys.exit("No screen in rig.json: run `rig_check.py --save` first.")
    if not rig.get("stylus_held"):
        sys.exit("rig.json says no stylus is held: `arm.py handoff`, put it in, `arm.py grip`.")
    if not page.server_up():
        sys.exit("The test page server isn't running: node tap_page/server.js 8765 runs/tap_events.jsonl")
    to_table = screen_to_table(rig)
    target = to_table(args.u, args.v)
    page.set_mode("target", x=args.u, y=args.v)

    arm = Arm()
    events = page.Events()
    try:
        arm.start()
        fwd, left = float(target[0]), float(target[1])
        q4 = kin.solve(fwd, left, args.start, args.pitch)
        if q4 is None:
            sys.exit(f"Can't hold the tip over the spot ({fwd:.1f} fwd, {left:+.1f} left) at pitch {args.pitch}.")
        roll = args.roll if args.roll is not None else level_roll(q4)
        print(f"Tap spot ({args.u:.2f}, {args.v:.2f}) of the screen = {fwd:.1f} cm forward, {left:+.1f} cm left. "
              f"Pitch {args.pitch:.0f}, roll {roll:.0f}.")
        h_start = args.start
        for attempt in range(1, args.tries + 1):
            e, h, why = descend(arm, fwd, left, args.pitch, roll, h_start, events)
            if e is None:
                arm.move_joints(dict(zip(kin.ARM, joints_for(fwd, left, h + 3.0, args.pitch, roll))), "lift")
                sys.exit(f"Stopped at tip height {h:.1f} cm: {why}. Lifted 3 cm and holding.")
            got = to_table(e["x"], e["y"])
            miss = target - got
            print(f"try {attempt}: touch at ({e['x']:.3f}, {e['y']:.3f}) [{e.get('kind')}] with the tip at {h:.2f} cm; "
                  f"{np.hypot(*miss):.1f} cm from the ring")
            h_start = h + 2.0
            arm.move_joints(dict(zip(kin.ARM, joints_for(fwd, left, h_start, args.pitch, roll))), "lift")
            if np.hypot(*miss) < 0.4:
                break
            fwd, left = fwd + float(miss[0]), left + float(miss[1])
        hover = joints_for(fwd, left, h + HOVER_CM, args.pitch, roll)
        press = joints_for(fwd, left, h - PRESS_CM, args.pitch, roll, seed=hover[1:4])
        arm.move_joints(dict(zip(kin.ARM, hover)), "to hover")
        save_rig(tap={"spot_uv": [args.u, args.v], "pitch": args.pitch, "roll": roll, "fwd": round(fwd, 2),
                      "left": round(left, 2), "h_touch": round(h, 2), "hover_deg": hover.round(2).tolist(),
                      "press_deg": press.round(2).tolist(), "touch_kind": e.get("kind"),
                      "saved": time.strftime("%Y-%m-%d %H:%M:%S")})
        print(f"Saved: hover {HOVER_CM} cm above first touch, press {PRESS_CM} cm past it. Holding at hover.")
    except (RuntimeError, KeyboardInterrupt) as ex:
        print(f"\n{ex or 'Interrupted'}\nThe arm is HOLDING where it is.")
        sys.exit(1)
    finally:
        arm.bus.disconnect(disable_torque=False)


if __name__ == "__main__":
    main()
