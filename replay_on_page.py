"""Replay an answer key's presses on the iPad test page (no game) and measure, press by press, when the
iPad registered each touch and each release against when the arm was told to.

Why (21 Dec 19:20): with identical arm commands, press 90 (the first touch after the 0.7 s hold that
keeps the ship against the hanging block, 0.21 s later) acted up to ~90 ms early or late in the game.
This shows whether some presses -- e.g. right after a long hold, or after a short gap -- register
differently from the rest, with the game out of the loop.

    $PY replay_on_page.py --key answer_key/completed_level.json            # the whole level, once
    $PY replay_on_page.py --key ... --from-s 73 --to-s 84 --repeats 3      # just the last ship part

Same motion and settings as autoplay.py (hover 1.8, press 0.6, 80 ms ramps, min hold 0.1 s, release
delay 0.04 s). Touch times come from the page (its clock synced to the Mac's); touch lengths use the
page's own timestamps at both ends, so they do not depend on that sync at all.
"""

from __future__ import annotations

import argparse
import json
import statistics as st
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import page  # noqa: E402
from arm import Arm, load_rig  # noqa: E402
from autoplay import Scheduler  # noqa: E402
from play import Log, Tapper  # noqa: E402
from tap_test import measured_height, poses  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--key", required=True)
    ap.add_argument("--from-s", type=float, default=0.0, help="replay presses starting at or after this key time")
    ap.add_argument("--to-s", type=float, default=1e9, help="... and ending before this key time")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--release-delay", type=float, default=0.04)
    ap.add_argument("--hover", type=float, default=1.8)
    ap.add_argument("--press", type=float, default=0.6)
    ap.add_argument("--press-ms", type=float, default=80)
    ap.add_argument("--release-ms", type=float, default=80)
    ap.add_argument("--min-hold", type=float, default=0.1)
    args = ap.parse_args()

    if not page.server_up():
        sys.exit("The test page server is not running (node tap_page/server.js 8765 runs/tap_events.jsonl).")
    rig = load_rig()
    tap = rig.get("tap")
    st_ = rig.get("stylus") or {}
    if not tap or not rig.get("stylus_held") or st_.get("measured", "") > tap.get("saved", ""):
        sys.exit("Needs fresh tap poses (tap_setup.py after the last stylus measurement) and the stylus held.")
    key = json.loads(Path(args.key).read_text())["presses"]
    sel = [(i, p["t_down"], p["t_up"]) for i, p in enumerate(key) if p["t_down"] >= args.from_s and p["t_up"] < args.to_s]
    if not sel:
        sys.exit("no presses in that range")
    hover, press, above = poses(tap, args.hover, args.press, 0.0)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_path = HERE / "runs" / f"replay_page_{stamp}.json"
    log = Log(HERE / "runs" / f"replay_page_{stamp}.jsonl")
    page.set_mode("tap")
    ev = page.Events()
    arm = Arm()
    tapper = sched = None
    rows = []
    try:
        arm.start(unfold=False)
        arm.check_heat()
        arm.move_raw(hover, "to hover", speed=150)
        time.sleep(0.5)
        log("ready", h_meas=round(measured_height(arm), 3))
        tapper = Tapper(arm, hover, press, above, log, -1e-6, args.press_ms, args.release_ms, 100, args.min_hold)
        tapper.start()
        sched = Scheduler(tapper, log)
        sched.start()
        span = sel[-1][2] - sel[0][1]
        for rep in range(args.repeats):
            t0 = time.time() + 2.0 - sel[0][1]          # first press 2 s from now
            plan = []
            for i, td, tu in sel:
                plan += [(t0 + td, True, i), (t0 + tu + args.release_delay, False, i)]
            print(f"repeat {rep + 1}/{args.repeats}: {len(sel)} presses over {span:.1f} s", flush=True)
            sched.set_plan(plan)
            end = t0 + sel[-1][2] + args.release_delay + 0.8
            while time.time() < end:
                if tapper.error:
                    raise tapper.error
                time.sleep(0.05)
            for i, td, tu in sel:
                rows.append({"rep": rep, "i": i, "cmd_down": t0 + td, "cmd_up": t0 + tu + args.release_delay})
            time.sleep(0.5)
    finally:
        if sched:
            sched.stopping = True
        if tapper:
            tapper.set_key(False)
            tapper.stopping = True
            tapper.join(timeout=3)
        arm.bus.disconnect(disable_torque=False)

    time.sleep(1.0)
    events = ev.poll()
    downs = [e for e in events if e.get("type") == "down" and e.get("t_mac")]
    ups = [e for e in events if e.get("type") == "up" and e.get("t_mac")]
    used = set()
    for r in rows:
        cand = [k for k, e in enumerate(downs) if k not in used and r["cmd_down"] - 0.1 <= e["t_mac"] <= r["cmd_down"] + 0.45]
        r["touches"] = len(cand)
        if not cand:
            continue
        k = cand[0]
        used.add(k)
        d = downs[k]
        u = [e for e in ups if e["t_mac"] > d["t_mac"]]
        r["reg_down"] = d["t_mac"]
        r["down_ms"] = round(1000 * (d["t_mac"] - r["cmd_down"]), 1)
        if u:
            r["reg_up"] = u[0]["t_mac"]
            r["up_ms"] = round(1000 * (u[0]["t_mac"] - r["cmd_up"]), 1)
            r["len_err_ms"] = round(1000 * ((u[0]["t_mac"] - d["t_mac"]) - (r["cmd_up"] - r["cmd_down"])), 1)
    by_i = {}
    for r in rows:
        by_i.setdefault(r["i"], []).append(r)
    prev_up = {}
    lines = []
    for n, (i, td, tu) in enumerate(sel):
        if n:
            pi, ptd, ptu = sel[n - 1]
            prev_up[i] = (td - (ptu + args.release_delay), (ptu + args.release_delay) - ptd)
    print(f"\n{'press':>5} {'key time':>9} {'prev hold':>9} {'gap':>6} | touch-down vs command (ms) | release vs command (ms) | length error (ms)")
    for i, td, tu in sel:
        rs = by_i[i]
        dd = [r["down_ms"] for r in rs if "down_ms" in r]
        uu = [r["up_ms"] for r in rs if "up_ms" in r]
        ll = [r["len_err_ms"] for r in rs if "len_err_ms" in r]
        miss = sum(1 for r in rs if not r.get("touches"))
        ph, gap = prev_up.get(i, (None, None))[::-1] if i in prev_up else (None, None)
        line = (f"{i + 1:5d} {td:9.2f} {'' if ph is None else f'{ph:.2f}':>9} {'' if gap is None else f'{gap:.2f}':>6} | "
                f"{' '.join(f'{x:+.0f}' for x in dd):26s} | {' '.join(f'{x:+.0f}' for x in uu):22s} | {' '.join(f'{x:+.0f}' for x in ll)}"
                + (f"  MISSED x{miss}" if miss else ""))
        lines.append(line)
        print(line)
    alld = [r["down_ms"] for r in rows if "down_ms" in r]
    alll = [r["len_err_ms"] for r in rows if "len_err_ms" in r]
    summary = {"presses": len(rows), "registered": len(alld), "missed": sum(1 for r in rows if not r.get("touches")),
               "down_median_ms": st.median(alld) if alld else None, "down_sd_ms": st.pstdev(alld) if len(alld) > 1 else None,
               "len_err_median_ms": st.median(alll) if alll else None, "len_err_sd_ms": st.pstdev(alll) if len(alll) > 1 else None}
    print("\n" + json.dumps(summary))
    out_path.write_text(json.dumps({"args": vars(args), "rows": rows, "summary": summary}, indent=1))
    print(f"Saved {out_path}")


if __name__ == "__main__":
    main()
