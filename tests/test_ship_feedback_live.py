"""Live-loop test of the ship feedback without camera or arm (real time, ~11 s per trial).

autoplay's Scheduler sends one ship section's touches to a fake tapper; a simulated ship (gdship)
flies from the times the touches go out (plus a registration delay and noise); a fake camera
shows the ship's height 0.24 s late at 30 fps; autoplay.ship_feedback_step decides the shifts.
Checks: every touch is decided before it is sent, and the ship survives more often with the
feedback than without. Run: $PY -I tests/test_ship_feedback_live.py answer_key/jumper.json [trials]
"""
import json
import math
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import numpy as np  # noqa: E402

import gdsim as g  # noqa: E402
import gdship as gs  # noqa: E402
import shipfb  # noqa: E402

REG = 0.05        # touch -> game registration delay in this test
L_CAM = 0.24      # a frame shows the game this long before it arrives


class FakeTapper:
    def __init__(self):
        self.log = []

    def set_key(self, down):
        self.log.append((time.time(), bool(down)))


class Args:
    icon = "green"
    fb_dry_run = False
    fb_lead = 0.05


def trial(keyd, sname, feedback, seed, verbose=False):
    import autoplay
    lv, name, objs = g.load_level(os.path.join(HERE, "answer_key", "jumper.gmd"))
    sfb = [s for s in keyd["ship_feedback"] if s["section"] == sname][0]
    presses = [(p["t_down"], p["t_up"]) for p in keyd["presses"]]
    j0, nj = sfb["first_event"], sfb["n_events"]
    ev = presses[j0:j0 + nj]
    hz, k0 = sfb["hz"], sfb["k0"]
    rng = np.random.default_rng(seed)
    jit = rng.normal(0, 0.006, (nj, 2))
    # the true ship's entry: the noise-free entry (this test is about the loop, not the entry). 22 Dec:
    # when the key was planned from an entry measured on the iPad, the true ship starts there, and
    # it flies with the ship physics the key was planned with.
    st = g.run(lv, g.start_state(), g.presses_to_buttons(presses[:j0], hz), hz=hz, k_max=k0).state
    if sfb.get("entry"):
        st = st[:2] + (sfb["entry"]["y"], sfb["entry"]["vy"], False, False, g.SHIP) + st[7:]
    sp = keyd.get("ship_physics") or {}
    phys = g.Physics(ship_lift=sp.get("lift", 1.0), ship_fall=sp.get("fall", 1.0))
    tap = FakeTapper()
    logs = []
    sched = autoplay.Scheduler(tap, lambda kind, **kw: logs.append((kind, kw)))
    sched.start()
    W0 = time.time() + 0.5 - (ev[0][0] - 0.6)          # wall time of game time 0
    plan = []
    for j, (td, tu) in enumerate(ev):
        plan += [(W0 + td - REG, True, j0 + j), (W0 + tu - REG, False, j0 + j)]
    sched.set_plan(plan)
    tap.log.clear()            # set_plan lifts the finger once: not one of the section's releases
    filt = shipfb.ShipFilter(1, sfb["y_ref"], k0, hz, ev, sfb["sensitivity"], sfb["landings_t"], sfb["flips_t"],
                             sfb.get("controller"))
    fb = {"name": sname, "filt": filt, "j0": j0, "t_from": k0 / hz, "t_to": (k0 + len(sfb["y_ref"])) / hz,
          "rows": [], "pending": [(j, f) for j in range(nj) for f in (0, 1)]}
    # the camera: heights from a re-simulation of the touches sent so far
    shipfb_find, shipfb_corr, shipfb_bg = shipfb.find_ship_row, shipfb.corridor_rows, shipfb.background_matches
    shipfb.background_matches = lambda c_mid, icon="green", frac=0.25: False
    meas = {"y": None}
    shipfb.corridor_rows = lambda c_mid, default=(shipfb.ROW_CEIL, shipfb.ROW_FLOOR): default
    shipfb.find_ship_row = lambda c_mid, icon="green", row_pred=None, **kw: (
        None if meas["y"] is None else shipfb.level_row(meas["y"]))

    def registered():
        """(t_down, t_up) game times of the touches sent so far (+ delay and noise)."""
        downs = [t for t, d in tap.log if d]
        ups = [t for t, d in tap.log if not d]
        out = []
        for k, a in enumerate(downs):
            b = ups[k] if k < len(ups) else 1e9
            out.append((a - W0 + REG + jit[k, 0], b - W0 + REG + jit[k, 1]))
        return out

    t_end = ev[-1][1] + 0.6
    try:
        next_frame = time.time()
        while True:
            now = time.time()
            tg_now = now - W0
            if tg_now > t_end:
                break
            if now >= next_frame and feedback:
                tf = tg_now - L_CAM                     # the newest frame shows this game time
                reg = registered()
                rec = []
                btn = g.presses_to_buttons(presses[:j0] + [r for r in reg if r[0] < tf + 1], hz)
                k_f = int(round(tf * hz))
                if k_f > k0:
                    rr = g.run(lv, st, [b for b in btn if b[1] > k0], hz=hz, k_max=k_f, phys=phys)
                    meas["y"] = rr.state[2] + rng.normal(0, 1.0) if rr.status == "timeout" else None
                    autoplay.ship_feedback_step(fb, tf, None, Args, sched, lambda *a, **k: logs.append((a, k)))
                next_frame += 1.0 / 30
            time.sleep(0.002)
    finally:
        sched.stopping = True
        shipfb.find_ship_row, shipfb.corridor_rows, shipfb.background_matches = shipfb_find, shipfb_corr, shipfb_bg
    reg = registered()
    btn = g.presses_to_buttons(presses[:j0] + reg, hz)
    r = g.run(lv, st, [b for b in btn if b[1] > k0], hz=hz, x_goal=(k0 + len(sfb["y_ref"]) - 40) / hz * g.UNITS_PER_S, phys=phys)
    missed = sum(1 for a, k in logs if isinstance(a, tuple) and a and a[0] == "ship_shift" and k.get("missed"))
    shifts = [k.get("shift_ms") for a, k in logs if isinstance(a, tuple) and a and a[0] == "ship_shift" and "shift_ms" in k]
    lates = [kw.get("late_ms") for kind, kw in logs if kind in ("key_down", "key_up")]
    return r.status, len(reg), missed, shifts, lates


if __name__ == "__main__":
    keyd = json.load(open(sys.argv[1]))
    trials = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    sname = sys.argv[3] if len(sys.argv) > 3 else "ship 1"
    for seed in range(trials):
        for fbk in (False, True):
            status, n, missed, shifts, lates = trial(keyd, sname, fbk, seed)
            print(f"seed {seed} {'feedback' if fbk else 'open loop'}: {status}; {n} touches sent, {missed} decided too "
                  f"late; shifts {len(shifts)} (|mean| {np.mean(np.abs(shifts)) if shifts else 0:.1f} ms, max "
                  f"{max([abs(x) for x in shifts], default=0):.1f}); scheduler lateness max {max(lates, default=0):.1f} ms",
                  flush=True)
