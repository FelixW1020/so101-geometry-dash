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


def poses(tap: dict, hover_cm: float, press_cm: float) -> tuple[dict, dict]:
    h = tap["h_touch"]
    hover = kin.solve(tap["fwd"], tap["left"], h + hover_cm, tap["pitch"])
    press = kin.solve(tap["fwd"], tap["left"], h - press_cm, tap["pitch"], seed=hover[1:])
    if hover is None or press is None:
        sys.exit("hover or press pose out of reach for these heights")
    return kin.to_raw([*hover, tap["roll"]], kin.ARM), kin.to_raw([*press, tap["roll"]], kin.ARM)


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
    args = ap.parse_args()

    rig = load_rig()
    tap = rig.get("tap")
    if not tap:
        sys.exit("No tap poses in rig.json: run tap_setup.py first.")
    hover, press = poses(tap, args.hover, args.press)
    page.set_mode("tap")
    arm = Arm()
    rows = []
    log_start = page.LOG.stat().st_size
    try:
        arm.start()
        arm.check_heat()
        arm.move_raw(hover, "to hover", speed=150)
        time.sleep(0.8)
        steps = max(1, int(round(args.release_ms / 20)))
        for i in range(args.n):
            arm.goal.update(press)
            t_cmd = time.time()
            arm.bus.sync_write("Goal_Position", arm.goal, normalize=False)
            time.sleep(args.hold)
            t_rel = time.time()
            for k in range(1, steps + 1):  # ramp back to hover
                s = k / steps
                arm.goal.update({j: round(press[j] + (hover[j] - press[j]) * s) for j in kin.ARM})
                arm.bus.sync_write("Goal_Position", arm.goal, normalize=False)
                if k < steps:
                    time.sleep(0.02)
            rows.append({"i": i, "t_cmd": t_cmd, "t_rel": t_rel})
            if i % 10 == 9:
                arm.check_heat()
            time.sleep(random.uniform(0.45, 0.75))
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        arm.goal.update(hover)
        arm.bus.sync_write("Goal_Position", arm.goal, normalize=False, num_retry=3)
        arm.bus.disconnect(disable_torque=False)
    time.sleep(1.0)
    res = analyze(rows, log_start)
    s = res["summary"]
    print(f"hover {args.hover} cm, press {args.press} cm, hold {args.hold} s, release ramp {args.release_ms:.0f} ms")
    print(f"{s['registered']} of {s['taps']} taps registered; single touch {s['single_touch']}; touches per tap {s['touch_counts']}")
    if "delay_median_ms" in s:
        print(f"command to touch: median {s['delay_median_ms']:.0f} ms, 10-90% {s['delay_p10_ms']:.0f}-{s['delay_p90_ms']:.0f}, "
              f"std {s['delay_std_ms']:.0f}; lift-off {s.get('lift_median_ms', float('nan')):.0f} ms after release")
    out = HERE / "runs" / f"tap_test_{time.strftime('%H%M%S')}.json"
    out.write_text(json.dumps({"args": vars(args), "tap": tap, "rows": rows, **res}, indent=1))
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
