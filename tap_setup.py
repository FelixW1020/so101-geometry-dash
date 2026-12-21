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
STEP_CM = 0.025      # descent: 0.25 mm steps 50 times a second (1.25 cm/s; was 1 mm steps at 12 Hz,
RATE = 50            # which moved the arm in visible jerks)
GLASS_CM = 0.7       # the iPad's glass above the table, roughly
JAW_CLEAR_CM = 2.0   # never bring jaws or wrist nearer the glass than this
MAX_BELOW_CM = 0.6   # never aim the tip point more than this below the last measured first touch
MAX_DROP_CM = 3.0    # with no first touch measured yet (new mount): at most this far below the start
LOAD_JOINTS = ("shoulder_lift", "elbow_flex", "wrist_flex")
LOAD_JUMP = 60       # 0.1% units: a load change this big from the free-air start means pushing on something
# 21 Dec 13:55: with the Pencil not registering, a descent with only the jaw-clearance limit went 4.5 cm
# past the glass and bent the Pencil before the "height stops falling" check tripped (the Pencil and its
# tape gave way, so the arm kept sinking). The floor and the load check above are the fix.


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


def descend(arm: Arm, fwd, left, pitch, roll, h_start, events: page.Events, floor_h: float, trace: list | None = None):
    """Straight down from h_start until a touch, or one of three stops: the floor (`floor_h`, the
    lowest tip-point height this descent may command), a load jump on the lifting joints, or the
    measured height no longer following the command. Returns (event or None, commanded tip height
    at the stop, reason). `trace` (if given) collects (goal h, measured h, loads) for tuning."""
    q = joints_for(fwd, left, h_start, pitch, roll)
    if q is None:
        return None, h_start, "no arm pose at the start of the descent"
    if floor_h >= h_start:
        return None, h_start, f"the start ({h_start:.1f} cm) is already at or below the floor ({floor_h:.1f} cm)"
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
    heights = []   # (goal h, measured h) every 12 steps (3 mm of goal travel)
    base, jumps = [], 0
    # The load baseline is taken only once the arm is really moving down (measured 3 mm below where it
    # started): right after an approach the arm can sit ~1 cm below its goal and still be settling,
    # and the loads then swing by 6-8% with no contact at all (21 Dec 15:03, a false stop).
    h_meas0 = measured_height(arm)
    moving = False
    h = h_start
    t0 = time.perf_counter()
    k = 0
    why = ""
    while True:
        h -= STEP_CM
        k += 1
        if h < floor_h:
            why = (f"reached the safety floor ({floor_h:.2f} cm) without a touch: the stylus is not registering, "
                   f"or it has moved in the mount (then measure afresh with --new-mount)")
            break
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
        for e in events.poll():
            if e.get("type") == "down":
                return e, h, "touch"
        if k % 5 == 0 and not moving:
            moving = measured_height(arm) < h_meas0 - 0.3
        if k % 5 == 0 and moving:  # loads at 10 Hz: the first 6 readings once moving are the baseline
            load = arm.bus.sync_read("Present_Load", normalize=False, num_retry=2)
            ld = {j: int(load[j]) for j in LOAD_JOINTS}
            if trace is not None:
                trace.append({"goal_h": round(h, 3), "loads": ld})
            if len(base) < 6:
                base.append(ld)
            else:
                ref = {j: float(np.median([b[j] for b in base])) for j in LOAD_JOINTS}
                big = {j: ld[j] - ref[j] for j in LOAD_JOINTS if abs(ld[j] - ref[j]) > LOAD_JUMP}
                jumps = jumps + 1 if big else 0
                if jumps >= 2:
                    why = f"pushing on something: load changed by {big} (0.1% units) with no touch registered"
                    break
        if k % 12 == 0:
            # A push also shows as the measured height no longer falling while the goal keeps falling.
            # (The arm always trails a moving goal by a few mm at this speed, so the gap alone means nothing.)
            heights.append((round(h, 2), round(measured_height(arm), 3)))
            if trace is not None:
                trace.append({"goal_h": round(h, 3), "measured_h": heights[-1][1]})
            if len(heights) >= 5:
                falls = [heights[i - 1][1] - heights[i][1] for i in (-2, -1)]
                if all(f < 0.08 for f in falls):
                    why = f"pressing on something but no touch registered (goal, measured: {heights[-4:]})"
                    break
        time.sleep(max(0.0, t0 + k / RATE - time.perf_counter()))
    # The arm trails its goal and touch reports take a few ms over Wi-Fi: a touch can arrive just after
    # the loop stops (first probe, 21 Dec: touch 0.1 s after the last step). Wait for one. (The goal
    # stays where the loop stopped, at most MAX_BELOW_CM under the last first touch.)
    late = events.wait(("down",), 0.6)
    if late:
        return late, h + STEP_CM, "touch (arrived as the descent stopped)"
    return None, h + STEP_CM, why


def lift_clear(arm: Arm, roll: float, known: float | None) -> None:
    """After a stop: straight up to at least 1.5 cm above the last first-touch height (and 2 cm above
    the stop), so the stylus cannot be left pressing; smaller lifts if the arm can't reach that."""
    f_, l_, h_, p_ = arm.tip_now()
    target = max(h_ + 2.0, (known if known is not None else h_) + 1.5)
    for t in (target, h_ + 1.5, h_ + 1.0):
        try:
            arm.line_to(f_, l_, t, p_, roll, label="lift clear")
            return
        except RuntimeError as ex:
            if "refused" not in str(ex):
                raise
    raise RuntimeError("could not lift clear: lift the arm by hand-guided command (`arm.py lift 1`)")


def save_trace(trace: list, why: str) -> None:
    out = HERE / "runs" / f"descent_{time.strftime('%H%M%S')}.json"
    out.write_text(json.dumps({"why": why, "load_jump": LOAD_JUMP, "trace": trace}))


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
    ap.add_argument("--new-mount", action="store_true",
                    help="the stylus was re-mounted: ignore the last first-touch height; the probe may go --max-drop below its start")
    ap.add_argument("--max-drop", type=float, default=MAX_DROP_CM)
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
        known = stylus.get("h_touch") if stylus and stylus.get("pitch") == args.pitch and not args.new_mount else None
        trace: list = []
        if args.probe or not stylus or stylus.get("pitch") != args.pitch:
            # 1. Probe: straight down from where the arm is, to see where the stylus tip lands.
            f_, l_, h_, p_ = arm.tip_now()
            lift = args.lift
            if known is not None and h_ + lift < known + 1.5:  # the load check needs ~1 cm of free air first
                lift = known + 2.0 - h_
            if lift > 0:  # start from the same height every time (gear friction leaves the arm where it came from)
                arm.line_to(f_, l_, h_ + lift, p_, roll, label="up")
            fwd0, left0, h0, _ = commanded_tip(arm)
            floor_h = known - MAX_BELOW_CM if known is not None else h0 - args.max_drop
            print(f"Floor: the tip point goes no lower than {floor_h:.2f} cm "
                  f"({'last first touch ' + format(known, '.2f') + ' cm - ' + str(MAX_BELOW_CM) if known is not None else 'new mount: start - ' + str(args.max_drop)})")
            print(f"Probe: tip point at {fwd0:.1f} fwd, {left0:+.1f} left, {h0:.1f} cm up; lowering at pitch {args.pitch:.0f}, roll {roll:.0f}")
            e, h, why = descend(arm, fwd0, left0, args.pitch, roll, h0, events, floor_h, trace)
            save_trace(trace, why)
            if e is None:
                lift_clear(arm, roll, known)
                sys.exit(f"Probe stopped at tip-point height {h:.2f} cm: {why}. Lifted clear, holding.")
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
        high = max(h_start, cur[2])
        try:  # up (if below the start height), then across at that height
            arm.line_to(cur[0], cur[1], high, cur[3], roll, label="up")
            arm.line_to(fwd, left, high, args.pitch, roll, label="over the ring")
        except RuntimeError as ex:
            if "refused" not in str(ex) or high <= h_start:
                raise
            # 21 Dec 14:41: across at the arm's current height (11.3 cm) was out of reach. h_start is 2 cm
            # above the last first touch, so coming down to it where the arm is touches nothing.
            arm.line_to(cur[0], cur[1], h_start, cur[3], roll, label="down to the start height")
            arm.line_to(fwd, left, h_start, args.pitch, roll, label="over the ring")
        for attempt in range(1, args.tries + 1):
            e, h, why = descend(arm, fwd, left, args.pitch, roll, h_start, events, stylus["h_touch"] - MAX_BELOW_CM, trace)
            save_trace(trace, why)
            if e is None:
                lift_clear(arm, roll, stylus["h_touch"])
                sys.exit(f"Stopped at tip-point height {h:.2f} cm: {why}. Lifted clear, holding.")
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
