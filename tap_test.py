"""Tap the iPad again and again from the saved hover pose; measure how reliably and how fast.

    $PY tap_test.py                 # 50 taps
    $PY tap_test.py --n 20 --hold 0.15

For each tap the press goal is written in one step (the motors move at full speed), the script
waits for the page to report the touch, holds, writes the hover goal and waits for the release.
Delay = touch time on the Mac's clock (from the page's clock sync, good to a few ms) minus the
moment the command was written. Results go to runs/tap_test_<time>.json.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kin  # noqa: E402
import page  # noqa: E402
from arm import Arm, load_rig  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--hold", type=float, default=0.08, help="seconds to stay down after the touch registers")
    ap.add_argument("--timeout", type=float, default=0.6)
    args = ap.parse_args()

    tap = load_rig().get("tap")
    if not tap:
        sys.exit("No tap poses in rig.json: run tap_setup.py first.")
    hover = kin.to_raw(tap["hover_deg"], kin.ARM)
    press = kin.to_raw(tap["press_deg"], kin.ARM)
    page.set_mode("tap")
    arm = Arm()
    events = page.Events()
    rows = []
    try:
        arm.start()
        arm.move_raw(hover, "to hover")
        time.sleep(0.5)
        events.poll()
        for i in range(args.n):
            arm.goal.update(press)
            t_cmd = time.time()
            arm.bus.sync_write("Goal_Position", arm.goal, normalize=False)
            down = events.wait(("down",), args.timeout)
            if down:
                time.sleep(args.hold)
            arm.goal.update(hover)
            t_rel = time.time()
            arm.bus.sync_write("Goal_Position", arm.goal, normalize=False)
            up = events.wait(("up", "cancel"), args.timeout) if down else None
            extra = [e for e in events.poll() if e.get("type") == "down"]
            row = {"i": i, "t_cmd": t_cmd, "t_rel": t_rel,
                   "down": None if not down else (down.get("t_mac") or down["recv"]),
                   "down_recv": None if not down else down["recv"],
                   "up": None if not up else (up.get("t_mac") or up["recv"]), "extra_downs": len(extra),
                   "kind": None if not down else down.get("kind")}
            rows.append(row)
            lat = "MISSED" if not down else f"{1000 * (row['down'] - t_cmd):5.0f} ms"
            rel = "" if not up else f"  release {1000 * (row['up'] - t_rel):4.0f} ms"
            print(f"tap {i + 1:2d}: touch {lat}{rel}" + (f"  +{len(extra)} extra touches" if extra else ""))
            time.sleep(random.uniform(0.25, 0.5))
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        arm.goal.update(hover)
        arm.bus.sync_write("Goal_Position", arm.goal, normalize=False, num_retry=3)
        arm.bus.disconnect(disable_torque=False)

    ok = [r for r in rows if r["down"]]
    lat = np.array([r["down"] - r["t_cmd"] for r in ok]) * 1000
    rel = np.array([r["up"] - r["t_rel"] for r in ok if r["up"]]) * 1000
    print(f"\n{len(ok)} of {len(rows)} taps registered; {sum(r['extra_downs'] for r in rows)} extra touches")
    if len(lat):
        print(f"command to touch: median {np.median(lat):.0f} ms, 10-90% {np.percentile(lat, 10):.0f}-{np.percentile(lat, 90):.0f}, "
              f"max {lat.max():.0f}; spread (std) {lat.std():.0f} ms")
    if len(rel):
        print(f"release command to lift-off: median {np.median(rel):.0f} ms, max {rel.max():.0f}")
    out = HERE / "runs" / f"tap_test_{time.strftime('%H%M%S')}.json"
    out.write_text(json.dumps({"args": vars(args), "tap": load_rig().get("tap"), "rows": rows}, indent=1))
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
