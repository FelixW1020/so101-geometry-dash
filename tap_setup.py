"""Find where the stylus meets the iPad glass at the tap spot, and save hover and press poses.

    $PY tap_setup.py --probe        # lower straight down from where the arm is; measure where the tip lands
    $PY tap_setup.py                # go to the ring (default: bottom strip, right of centre), touch, correct, save
    $PY tap_setup.py --u 0.75 --v 0.9 --pitch 5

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
    if q is None:
        return None, h_start, "no arm pose at the start of the descent"
    time.sleep(0.3)
    events.poll()  # drop reports from before this approach (e.g. chatter as the stylus left the glass)
    # Approach in straight lines: one line straight to the start if every step of it is reachable,
    # else up first (if lower), then across and tilt, then down. line_to checks the whole path
    # before moving, so a refused plan costs no motion.
    try:
        arm.line_to(fwd, left, h_start, pitch, roll, label="to the start")
    except RuntimeError as ex:
        if "refused" not in str(ex):
            raise
        f0, l0, h0, p0 = arm.tip_now()
        high = max(h0, h_start)
        if h0 < high:
            arm.line_to(f0, l0, high, p0, roll, label="up")
        arm.line_to(fwd, left, high, pitch, roll, label="across")
        if high > h_start:
            arm.line_to(fwd, left, h_start, pitch, roll, label="down to the start")
    time.sleep(1.0)
    early = [e for e in events.poll() if e.get("type") == "down"]
    if early:  # the stylus touched the glass while getting into position: the approach is wrong
        return None, h_start, f"the stylus touched the glass while moving into position (at {early[0]['x']:.2f}, {early[0]['y']:.2f})"
    log = []
    h = h_start
    t0 = time.perf_counter()
    k = 0
    why = ""
    while True:
        h -= STEP_CM
        k += 1
        q_next = joints_for(fwd, left, h, pitch, roll, seed=q[1:4])
        if q_next is None:
            why = "no arm pose below this height"
            break
        q = q_next
        low = float(kin.fk(q)[2] - kin.TABLE_Z)
        if low < GLASS_CM + JAW_CLEAR_CM:
            why = f"jaws/wrist would come within {JAW_CLEAR_CM} cm of the glass"
            break
        arm.goal.update(kin.to_raw(q, kin.ARM))
        arm.bus.sync_write("Goal_Position", arm.goal, normalize=False)
        time.sleep(max(0.0, t0 + k / RATE - time.perf_counter()))
        for e in events.poll():
            if e.get("type") == "down":
                return e, h, "touch"
        if k % 3 == 0:
            # A push shows as the measured height no longer falling while the goal keeps falling. (The
            # arm always trails a moving goal by 0.3-0.5 cm at this speed, so the gap alone means nothing.)
            log.append((round(h, 2), round(measured_height(arm), 3)))
            if len(log) >= 5:
                falls = [log[i - 1][1] - log[i][1] for i in (-2, -1)]
                if all(f < 0.08 for f in falls):
                    why = f"pressing on something but no touch registered (goal, measured: {log[-4:]})"
                    break
    # The arm trails its goal and touch reports take a few ms over Wi-Fi: a touch can arrive just after
    # the loop stops (first probe, 21 Dec: touch 0.1 s after the last step). Wait for one.
    late = events.wait(("down",), 0.6)
    if late:
        return late, h + STEP_CM, "touch (arrived as the descent stopped)"
    return None, h + STEP_CM, why


def commanded_tip(arm: Arm):
    """Where the arm is aiming the tip (its goal, not where it sagged to): fwd, left, height, pitch."""
    d = kin.to_deg(arm.goal)
    (r, z, pitch), xyz, _ = kin.fk(d[:5])
    return float(xyz[0] - kin.PAN_X), float(xyz[1]), float(z - kin.TABLE_Z), float(pitch)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pitch", type=float, default=45.0, help="how far the fingers point below level (deg)")
    ap.add_argument("--roll", type=float, default=None, help="wrist roll (deg); default: jaws open sideways")
    ap.add_argument("--u", type=float, default=0.8, help="tap spot across the screen, 0 = left edge")
    ap.add_argument("--v", type=float, default=0.9, help="tap spot down the screen, 0 = top edge")
    ap.add_argument("--probe", action="store_true", help="only measure where the stylus tip lands, from here")
    ap.add_argument("--tries", type=int, default=4)
    ap.add_argument("--lift", type=float, default=0.0, help="probe: first lift straight up this many cm")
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
    roll = args.roll if args.roll is not None else level_roll()

    arm = Arm()
    events = page.Events()
    try:
        arm.start()
        arm.check_heat()
        stylus = rig.get("stylus")
        if args.probe or not stylus or stylus.get("pitch") != args.pitch:
            # 1. Probe: straight down from where the arm is, to see where the stylus tip lands.
            if args.lift > 0:  # start from the same height every time (gear friction leaves the arm where it came from)
                f_, l_, h_, p_ = arm.tip_now()
                arm.line_to(f_, l_, h_ + args.lift, p_, roll, label="up")
            fwd0, left0, h0, _ = commanded_tip(arm)
            print(f"Probe: tip point at {fwd0:.1f} fwd, {left0:+.1f} left, {h0:.1f} cm up; lowering at pitch {args.pitch:.0f}, roll {roll:.0f}")
            e, h, why = descend(arm, fwd0, left0, args.pitch, roll, h0, events)
            if e is None:
                f_, l_, h_, p_ = arm.tip_now()
                arm.line_to(f_, l_, h_ + 2.0, p_, roll, label="lift")
                sys.exit(f"Probe stopped at tip-point height {h:.1f} cm: {why}. Lifted 2 cm, holding.")
            got = to_table(e["x"], e["y"])
            pan = np.arctan2(left0, fwd0)
            d = got - np.array([fwd0, left0])
            along = float(d[0] * np.cos(pan) + d[1] * np.sin(pan))
            side = float(-d[0] * np.sin(pan) + d[1] * np.cos(pan))
            stylus = {"pitch": args.pitch, "roll": roll, "offset_fwd": round(float(d[0]), 2),
                      "offset_left": round(float(d[1]), 2), "offset_along": round(along, 2),
                      "offset_side": round(side, 2), "h_touch": round(h, 2),
                      "kind": e.get("kind"), "measured": time.strftime("%Y-%m-%d %H:%M:%S")}
            save_rig(stylus=stylus)
            print(f"Touch at screen ({e['x']:.3f}, {e['y']:.3f}) [{e.get('kind')}]: the stylus tip lands "
                  f"{stylus['offset_fwd']:+.1f} cm forward and {stylus['offset_left']:+.1f} cm left of the tip point, "
                  f"which was {h:.1f} cm above the table at the touch.")
            f_, l_, h_, p_ = arm.tip_now()
            arm.line_to(f_, l_, h_ + 2.0, p_, roll, label="lift")
            if args.probe:
                print("Holding 2 cm above the glass.")
                return
        # 2. Aim the stylus tip at the ring: the tip point goes to the ring minus the offset.
        if "offset_along" in stylus:  # the stylus points along the arm's heading: turn the offset with it
            p = target.copy()
            for _ in range(5):
                pan = np.arctan2(p[1], p[0])
                off = np.array([stylus["offset_along"] * np.cos(pan) - stylus["offset_side"] * np.sin(pan),
                                stylus["offset_along"] * np.sin(pan) + stylus["offset_side"] * np.cos(pan)])
                p = target - off
            fwd, left = p.tolist()
        else:
            fwd, left = (target - np.array([stylus["offset_fwd"], stylus["offset_left"]])).tolist()
        h_start = stylus["h_touch"] + 2.0
        if joints_for(fwd, left, h_start, args.pitch, roll) is None or joints_for(fwd, left, stylus["h_touch"] - 0.5, args.pitch, roll) is None:
            sys.exit(f"The ring at ({args.u}, {args.v}) needs the tip point at {fwd:.1f} fwd, {left:+.1f} left, "
                     f"{stylus['h_touch']:.1f} cm up, which the arm can't reach at pitch {args.pitch:.0f}. Try another spot.")
        print(f"Ring at screen ({args.u:.2f}, {args.v:.2f}) = {target[0]:.1f} fwd, {target[1]:+.1f} left; tip point goes to {fwd:.1f}, {left:+.1f}.")
        cur = arm.tip_now()
        arm.line_to(cur[0], cur[1], max(h_start, cur[2]), cur[3], roll, label="up")
        arm.line_to(fwd, left, max(h_start, cur[2]), args.pitch, roll, label="over the ring")
        for attempt in range(1, args.tries + 1):
            e, h, why = descend(arm, fwd, left, args.pitch, roll, h_start, events)
            if e is None:
                f_, l_, h_, p_ = arm.tip_now()
                arm.line_to(f_, l_, h_ + 2.0, p_, roll, label="lift")
                sys.exit(f"Stopped at tip-point height {h:.1f} cm: {why}. Lifted 2 cm and holding.")
            got = to_table(e["x"], e["y"])
            miss = target - got
            print(f"try {attempt}: touch at ({e['x']:.3f}, {e['y']:.3f}) with the tip point at {h:.2f} cm; "
                  f"{np.hypot(*miss):.1f} cm from the ring")
            h_start = h + 2.0
            arm.line_to(fwd, left, h_start, args.pitch, roll, label="lift")
            if np.hypot(*miss) < 0.4:
                break
            fwd, left = fwd + float(miss[0]), left + float(miss[1])
        hover = joints_for(fwd, left, h + HOVER_CM, args.pitch, roll)
        press = joints_for(fwd, left, h - PRESS_CM, args.pitch, roll, seed=hover[1:4])
        arm.line_to(fwd, left, h + HOVER_CM, args.pitch, roll, label="to hover")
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
