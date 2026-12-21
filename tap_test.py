"""Tap the iPad with fixed timing and score every tap afterwards from the page's full event log.

    $PY tap_test.py                                   # 30 taps, hover 1.5 cm, release ramped over 80 ms
    $PY tap_test.py --n 50 --hover 0.8 --release-ms 0 # the first test's settings (21 Dec): bounced

Each tap: write the press goal in one step (full motor speed), hold `--hold` seconds, lift back to
hover (in one step, or ramped over `--release-ms`), pause 0.45-0.75 s. Hover and press heights are
measured from the first-touch height found by tap_setup.py, along the same straight line.

Scoring (analyze()): for each command, the delay to the first touch (page time on the Mac's clock),
how many separate touches it made (bounces after lift-off count; in the game each one is a jump
input), and how long the first touch lasted. Results: runs/tap_test_<time>.json.

First test, 21 Dec (hover 0.8 cm, press 0.25 cm, step release): 50/50 registered, ~80 ms command
to touch, but 2-4 touches per tap: the arm rings after the lift-off step and the stylus re-touches.

Fourth test, 21 Dec (Pencil taped to the jaws): 50/50 registered but 2-6 touches per tap. The stylus
came back down 60-100 ms after each lift-off and rested on the glass until the next tap: coming UP
to hover, gear friction stops the arm short (elbow 3.3 deg below its goal, tip point 1 cm low), so
"hover" was on the glass. Coming DOWN to hover it stops high. Hence --settle: lift past hover, then
come down to it. The tip height the encoders measure just before each press is logged (h_meas).
"""

from __future__ import annotations

import argparse
import json
import random
import statistics as st
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kin  # noqa: E402
import page  # noqa: E402
from arm import Arm, load_rig  # noqa: E402


def poses(tap: dict, hover_cm: float, press_cm: float, settle_cm: float = 0.0) -> tuple[dict, dict, dict]:
    """Raw joint goals for hover, press and 'above' (hover + settle_cm, the top of the lift)."""
    h = tap["h_touch"]
    hover = kin.solve(tap["fwd"], tap["left"], h + hover_cm, tap["pitch"])
    if hover is None:
        sys.exit("hover pose out of reach")
    press = kin.solve(tap["fwd"], tap["left"], h - press_cm, tap["pitch"], seed=hover[1:])
    above = kin.solve(tap["fwd"], tap["left"], h + hover_cm + settle_cm, tap["pitch"], seed=hover[1:])
    if press is None or above is None:
        sys.exit("press or lift pose out of reach for these heights")
    raw = lambda q: kin.to_raw([*q, tap["roll"]], kin.ARM)
    return raw(hover), raw(press), raw(above)


def measured_height(arm: Arm) -> float:
    """Tip-point height above the table from the encoders (where the arm is, not where it is told to be)."""
    return float(kin.fk(kin.to_deg(arm.raw())[:5])[0][1] - kin.TABLE_Z)


def ramp(arm: Arm, a: dict, b: dict, ms: float) -> None:
    steps = max(1, int(round(ms / 20)))
    for k in range(1, steps + 1):
        s = k / steps
        arm.goal.update({j: round(a[j] + (b[j] - a[j]) * s) for j in kin.ARM})
        arm.bus.sync_write("Goal_Position", arm.goal, normalize=False)
        if k < steps:
            time.sleep(0.02)


def analyze(rows: list[dict], log_start: int) -> dict:
    lines = (page.LOG.read_text()[log_start:]).splitlines()
    events = []
    for l in lines:
        if not l.strip():
            continue
        e = json.loads(l)
        if e.get("type") not in ("down", "up", "cancel"):
            continue
        e["recv"] /= 1000.0
        e["t"] = e["t_mac"] / 1000.0 if e.get("t_mac") else e["recv"]
        events.append(e)
    events.sort(key=lambda e: e["t"])
    out = []
    for i, r in enumerate(rows):
        end = rows[i + 1]["t_cmd"] if i + 1 < len(rows) else r["t_rel"] + 1.0
        mine = [e for e in events if r["t_cmd"] - 0.03 <= e["t"] < end - 0.03]
        downs = [e for e in mine if e["type"] == "down"]
        first = downs[0] if downs else None
        up_after = [e for e in mine if e["type"] in ("up", "cancel") and first and e["t"] >= first["t"]]
        out.append({"delay_ms": None if not first else 1000 * (first["t"] - r["t_cmd"]),
                    "recv_delay_ms": None if not first else 1000 * (first["recv"] - r["t_cmd"]),
                    "touches": len(downs),
                    "first_len_ms": None if not up_after else 1000 * (up_after[0]["t"] - first["t"]),
                    "lift_ms": None if not up_after else 1000 * (up_after[0]["t"] - r["t_rel"])})
    ok = [o for o in out if o["delay_ms"] is not None]
    d = sorted(o["delay_ms"] for o in ok)
    q = lambda xs, p: xs[int(p * (len(xs) - 1))]
    n = [o["touches"] for o in out]
    summary = {"taps": len(out), "registered": len(ok), "single_touch": n.count(1),
               "touch_counts": {k: n.count(k) for k in sorted(set(n))}}
    if d:
        summary.update({"delay_median_ms": st.median(d), "delay_p10_ms": q(d, .1), "delay_p90_ms": q(d, .9),
                        "delay_std_ms": st.pstdev(d)})
    lifts = [o["lift_ms"] for o in ok if o["lift_ms"] is not None]
    if lifts:
        summary["lift_median_ms"] = st.median(lifts)
    return {"summary": summary, "per_tap": out}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--hover", type=float, default=1.5, help="cm above first touch")
    ap.add_argument("--press", type=float, default=0.25, help="cm past first touch")
    ap.add_argument("--hold", type=float, default=0.12, help="seconds the press goal is held")
    ap.add_argument("--release-ms", type=float, default=80, help="ramp the lift-off over this long (0 = one step)")
    ap.add_argument("--max-misses", type=int, default=3, help="stop after this many taps in a row with no touch")
    ap.add_argument("--page-mode", default="tap", help="test page display: tap (black, white while touched) or white")
    ap.add_argument("--press-ms", type=float, default=0, help="ramp the press over this long (0 = one step at full motor speed)")
    ap.add_argument("--settle", type=float, default=0.6, help="cm to lift past hover before coming down to it (0 = straight to hover)")
    ap.add_argument("--settle-ms", type=float, default=100, help="how long the come-down to hover takes")
    args = ap.parse_args()

    rig = load_rig()
    tap = rig.get("tap")
    if not tap:
        sys.exit("No tap poses in rig.json: run tap_setup.py first.")
    st_ = rig.get("stylus") or {}
    if st_.get("measured", "") > tap.get("saved", ""):
        sys.exit(f"The tap poses (saved {tap.get('saved')}) are older than the stylus's last measurement "
                 f"({st_.get('measured')}): the stylus changed. Run tap_setup.py --pitch {tap.get('pitch', 65):g} first.")
    hover, press, above = poses(tap, args.hover, args.press, args.settle)
    page.set_mode(args.page_mode)
    arm = Arm()
    rows = []
    log_start = page.LOG.stat().st_size
    events = page.Events()
    misses = 0
    try:
        arm.start()
        arm.check_heat()
        if args.settle > 0:  # arrive at hover from above, like every tap will
            arm.move_raw(above, "above hover", speed=150)
        arm.move_raw(hover, "to hover", speed=150)
        time.sleep(0.8)
        for i in range(args.n):
            h_meas = measured_height(arm)
            t_cmd = time.time()
            if args.press_ms > 0:
                ramp(arm, hover, press, args.press_ms)  # ease the stylus onto the glass (a full-speed hit bounces)
            else:
                arm.goal.update(press)
                arm.bus.sync_write("Goal_Position", arm.goal, normalize=False)
            time.sleep(args.hold)
            t_rel = time.time()
            if args.settle > 0:
                ramp(arm, press, above, args.release_ms)   # lift past hover...
                ramp(arm, above, hover, args.settle_ms)    # ...and come down to it
            else:
                ramp(arm, press, hover, args.release_ms)
            rows.append({"i": i, "t_cmd": t_cmd, "t_rel": t_rel, "h_meas": round(h_meas, 3)})
            if i % 10 == 9:
                arm.check_heat()
            pause_end = time.time() + random.uniform(0.45, 0.75)
            time.sleep(0.3)  # touch reports arrive within ~0.15 s
            touched = any(e.get("type") == "down" for e in events.poll())
            misses = 0 if touched else misses + 1
            if misses >= args.max_misses:
                print(f"\n{misses} taps in a row registered no touch: stopping. Is the stylus connected to the "
                      f"iPad, the page open, and the stylus where it was (slow touch-down: tap_setup.py --probe)?")
                break
            time.sleep(max(0.0, pause_end - time.time()))
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        arm.goal.update(hover)
        arm.bus.sync_write("Goal_Position", arm.goal, normalize=False, num_retry=3)
        arm.bus.disconnect(disable_torque=False)
    time.sleep(1.0)
    res = analyze(rows, log_start)
    s = res["summary"]
    print(f"hover {args.hover} cm, press {args.press} cm over {args.press_ms:.0f} ms, hold {args.hold} s, release ramp {args.release_ms:.0f} ms, "
          f"settle {args.settle} cm over {args.settle_ms:.0f} ms")
    hm = [r["h_meas"] - tap["h_touch"] for r in rows]
    if hm:
        print(f"tip point before each press, measured, relative to first touch: first {hm[0]:+.2f} cm, "
              f"median {st.median(hm):+.2f}, lowest {min(hm):+.2f} (commanded {args.hover:+.2f})")
    print(f"{s['registered']} of {s['taps']} taps registered; single touch {s['single_touch']}; touches per tap {s['touch_counts']}")
    if "delay_median_ms" in s:
        print(f"command to touch: median {s['delay_median_ms']:.0f} ms, 10-90% {s['delay_p10_ms']:.0f}-{s['delay_p90_ms']:.0f}, "
              f"std {s['delay_std_ms']:.0f}; lift-off {s.get('lift_median_ms', float('nan')):.0f} ms after release")
    out = HERE / "runs" / f"tap_test_{time.strftime('%H%M%S')}.json"
    out.write_text(json.dumps({"args": vars(args), "tap": tap, "rows": rows, **res}, indent=1))
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
