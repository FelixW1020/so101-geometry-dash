#!/usr/bin/env python3
"""Answer key for Geometry Dash level 7, Jumper.

Same method as answer_key.py (Stereo Madness): simulate the player against the official level
data, search every press sequence that survives, put each press at the centre of its safe
window, then check the key against the arm's timing noise. The physics is gdsim.py (answer_key
physics + gravity portals, yellow pads, yellow orbs, OpenGD hitboxes).

Run with the LeRobot Python, isolated because it reads downloaded level data:
    source ~/so101/config.sh
    $PY -I jumper_key.py sections          # the five sections from the portals
    $PY -I jumper_key.py solve             # everything, ~12 min -> answer_key/jumper.json
    $PY -I jumper_key.py validate          # noise and physics checks, ship feedback table (~3 min)
    $PY -I jumper_key.py plot              # answer_key/jumper/<section>.png
    $PY -I jumper_key.py cube "cube 1"     # one cube section's search alone
See answer_key/jumper/README.md.
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import answer_key as ak  # noqa: E402
import gdsim as g        # noqa: E402

OUT_DIR = os.path.join(HERE, "answer_key", "jumper")
LEVEL_GMD = os.path.join(HERE, "answer_key", "jumper.gmd")
KEY_JSON = os.path.join(HERE, "answer_key", "jumper.json")

TAP_S = ak.TAP_S            # 0.12 s planned touch
MIN_TOUCH_S = ak.MIN_TOUCH_S
MIN_GAP_S = ak.MIN_GAP_S    # 0.15 s from release to the next press (arm)


def load():
    return g.load_level(LEVEL_GMD)


def sections(lv):
    """Sections from the mode portals: (name, mode, x_from, x_to, portal x/y at the end)."""
    out = []
    mode, x_from = g.CUBE, 0.0
    counts = {g.CUBE: 0, g.SHIP: 0}
    for r in sorted([r for r in lv.rects if r[0] == g.K_MODE], key=lambda r: r[6]):
        if r[8] == mode:
            continue
        counts[mode] += 1
        out.append((f"{g.MODE_NAME[mode] if hasattr(g, 'MODE_NAME') else ak.MODE_NAME[mode]} {counts[mode]}",
                    mode, x_from, r[6], (r[6], r[7], r[8])))
        mode, x_from = r[8], r[6]
    counts[mode] += 1
    out.append((f"{ak.MODE_NAME[mode]} {counts[mode]}", mode, x_from, lv.end_x + 30.0, None))
    return out


# --------------------------------------------------------------------------------------------
# Cube sections: every reachable decision state, press-or-not at each step
# --------------------------------------------------------------------------------------------
def node_key(st, cd):
    k, x, y, vy, og, rising, mode, floor, ceil, flip, queued, tring, act = st
    return (k, round(y, 6), round(vy, 6), og, rising, mode, flip, queued, tring, act, cd)


class CubeGraph:
    """All decision states reachable from `s0` with taps of `tap` steps and a cooldown of `gap`
    steps after each release. A decision state is the start of a step with the button up and
    either the cube on the ground, or the cube in the air within `tap` steps of an unused orb.
    Edges: 'wait' (do nothing until the next decision state) and 'press' (tap now).
    The section is passed when x >= x_goal in mode `goal_mode` (a missed portal is a failure)."""

    def __init__(self, lv, s0, x_goal, goal_mode=None, hz=240, tap_s=TAP_S, gap_s=MIN_GAP_S, cd0=0,
                 phys=g.NOMINAL, verbose=True, max_nodes=400000):
        self.lv, self.hz, self.x_goal, self.goal_mode, self.phys = lv, hz, x_goal, goal_mode, phys
        self.tap = int(round(tap_s * hz))
        self.gap = int(math.ceil(gap_s * hz))
        self.nodes = {}   # key -> [state, cd, wait_outcome, press_outcome]
        t0 = time.time()
        root = node_key(s0, cd0)
        self.root = root
        self.nodes[root] = [s0, cd0, None, None]
        heap = [(s0[0], root)]
        steps = 0
        while heap:
            k, key = heapq.heappop(heap)
            node = self.nodes[key]
            if node[2] is not None:
                continue
            st, cd = node[0], node[1]
            r = g.run(lv, st, (), hz=hz, x_goal=x_goal, stop_ground_after=k + 1, stop_orb_after=k + 1,
                      orb_lead=self.tap, phys=phys)
            node[2] = self._outcome(r, max(0, cd - (r.state[0] - k)), heap)
            steps += r.state[0] - k
            if cd <= 0:
                r = g.run(lv, st, [(k, k + self.tap)], hz=hz, x_goal=x_goal, stop_ground_after=k + self.tap,
                          stop_orb_after=k + self.tap, orb_lead=self.tap, phys=phys)
                node[3] = self._outcome(r, max(0, k + self.tap + self.gap - r.state[0]), heap)
                steps += r.state[0] - k
            else:
                node[3] = ("blocked",)
            if len(self.nodes) > max_nodes:
                raise RuntimeError(f"graph too large ({len(self.nodes)} nodes) at k={k}")
        self._good()
        self.steps = steps
        if verbose:
            print(f"  graph: {len(self.nodes)} decision states, {steps} simulated steps, "
                  f"{time.time() - t0:.1f} s; root good={self.good[root]}", flush=True)

    def _outcome(self, r, cd, heap):
        if r.status in ("ground", "decide"):
            key = node_key(r.state, cd)
            if key not in self.nodes:
                self.nodes[key] = [r.state, cd, None, None]
                heapq.heappush(heap, (r.state[0], key))
            return ("node", key)
        if r.status == "goal":
            if self.goal_mode is not None and r.state[6] != self.goal_mode:
                return ("dead", ("missed portal",), r.state[0])
            return ("goal", r.state)
        return ("dead", r.info, r.state[0])

    def _good(self):
        self.good = {}
        for key in sorted(self.nodes, key=lambda q: -q[0]):
            n = self.nodes[key]
            gd = False
            for o in (n[2], n[3]):
                if o[0] == "goal" or (o[0] == "node" and self.good.get(o[1], False)):
                    gd = True
            self.good[key] = gd

    def chain(self, key):
        out = []
        while True:
            out.append(key)
            o = self.nodes[key][2]
            if o[0] != "node":
                return out, o
            key = o[1]

    def press_good(self, key):
        o = self.nodes[key][3]
        return o[0] == "goal" or (o[0] == "node" and self.good[o[1]])

    def plan(self, root=None, sigma_s=0.020, press_cost=0.002):
        """Press steps maximising the product over presses of P(press lands inside its run of
        successful steps) under Gaussian timing noise (answer_key.CubeGraph.plan)."""
        sys.setrecursionlimit(50000)
        memo = {}
        hz = self.hz

        def logp(c, a, b):
            lo = (c - a + 0.5) / hz
            hi = (b - c + 0.5) / hz
            p = 0.5 * (math.erf(hi / (sigma_s * math.sqrt(2))) + math.erf(lo / (sigma_s * math.sqrt(2))))
            return math.log(max(p, 1e-300))

        def score(key):
            if key in memo:
                return memo[key]
            ch, end = self.chain(key)
            if end[0] == "goal":
                memo[key] = (0.0, None)
                return memo[key]
            best = (-1e300, None)
            runs, cur = [], []
            for q in ch:
                if self.nodes[q][3][0] != "blocked" and self.press_good(q):
                    if cur and q[0] != cur[-1][0] + 1:
                        runs.append(cur)
                        cur = []
                    cur.append(q)
                else:
                    if cur:
                        runs.append(cur)
                    cur = []
            if cur:
                runs.append(cur)
            for run_ in runs:
                a, b = run_[0][0], run_[-1][0]
                for q in run_:
                    lp = logp(q[0], a, b) - press_cost
                    if lp <= best[0]:
                        continue
                    o = self.nodes[q][3]
                    s = 0.0 if o[0] == "goal" else score(o[1])[0]
                    v = lp + s
                    if v > best[0]:
                        best = (v, (q, a, b, lp))
            memo[key] = best
            return best

        key = self.root if root is None else root
        plan = []
        while True:
            v, choice = score(key)
            if choice is None:
                break
            q, ka, kb, lp = choice
            plan.append({"k": q[0], "run": (ka, kb), "p": math.exp(lp), "air": not self.nodes[q][0][4]})
            o = self.nodes[q][3]
            if o[0] == "goal":
                break
            key = o[1]
        return plan, math.exp(score(self.root if root is None else root)[0])

    def deaths(self, top=12):
        """Where the dead ends are (for reading a section that has no solution)."""
        import collections
        c = collections.Counter()
        for key, n in self.nodes.items():
            outs = [n[2]] + ([v[0] for v in n[3].values()] if isinstance(n[3], dict) else [n[3]])
            for o in outs:
                if o and o[0] == "dead":
                    info = o[1]
                    c[(info[0], round(info[1]) if len(info) > 1 else None)] += 1
        return c.most_common(top)

    def furthest(self):
        best = max(self.nodes.values(), key=lambda n: n[0][1])
        return best[0][1], best[0][0]


def plan_to_presses(plan, hz, tap_s=TAP_S):
    """Chosen step c -> touch (t_down, t_up) at the middle of step c (answer_key convention)."""
    out = []
    for p in plan:
        td = (p["k"] - 0.5) / hz
        out.append((td, td + tap_s))
    return out


def state_at(lv, presses, x, hz=240, phys=g.NOMINAL, s0=None):
    """Simulate the key from the start and return the state when the player reaches x."""
    btn = g.presses_to_buttons(presses, hz)
    r = g.run(lv, s0 or g.start_state(), btn, hz=hz, x_goal=x, phys=phys)
    return r




# --------------------------------------------------------------------------------------------
# Whole level: sections in order, each starting from the previous section's nominal end
# --------------------------------------------------------------------------------------------
def entry_arrays(lv, presses, bank, k0, hz=240, mode=g.SHIP):
    """Each noisy copy's state at step k0 after playing `presses` with its noise (event index =
    position in `presses`); copies that died or are not in `mode` are marked dead."""
    import numpy as np
    ys, vys, fls, als = [], [], [], []
    for j in range(bank.n):
        ev = []
        for e, (td, tu) in enumerate(presses):
            a, b = bank.times(td, tu, e)
            ev.append((float(a[j]), float(b[j])))
        rr = g.run(lv, g.start_state(), g.presses_to_buttons(ev, hz), hz=hz, k_max=k0)
        s_ = rr.state
        ys.append(s_[2]); vys.append(s_[3]); fls.append(s_[9])
        als.append(rr.status == "timeout" and s_[6] == mode)
    return (np.array(ys), np.array(vys), np.array(fls), np.array(als), np.zeros(bank.n, dtype=bool))


def solve_ship_section(lv, sec, prev_presses, bank, hz=240, beam=12, per_parent=16, time_limit=1200, verbose=True,
                       **kw):
    import gdship as gs
    rec = []
    x_portal = sec[2]
    r = g.run(lv, g.start_state(), g.presses_to_buttons(prev_presses, hz), hz=hz, x_goal=x_portal + 80, rec=rec)
    k_ship = next(q[0] for q in rec if q[5] == g.SHIP and q[1] >= x_portal - 40)
    k0 = k_ship + 2
    r0 = g.run(lv, g.start_state(), g.presses_to_buttons(prev_presses, hz), hz=hz, k_max=k0)
    x0 = r0.state[1]
    entry = entry_arrays(lv, prev_presses, bank, k0, hz)
    end_portal = sec[4]
    k_end = int(math.ceil((end_portal[0] + 80) / (g.UNITS_PER_S / hz)))
    sim = gs.ShipSim(lv, k0, x0, k_end, hz=hz)
    if verbose:
        print(f"  {sec[0]}: entry at step {k0} x {x0:.0f}, nominal y {entry[0][0]:.1f} vy {entry[1][0]:+.2f}, "
              f"copies alive {int(entry[3].sum())}/{bank.n}", flush=True)
    t_first = prev_presses[-1][1] + 0.17 if prev_presses else k0 / hz
    fin = gs.plan_ship(lv, sim, entry, bank, e0=len(prev_presses), hz=hz, beam=beam, per_parent=per_parent,
                       t_first=t_first, x_end=end_portal[0] - 17 - 15, time_limit=time_limit, verbose=verbose, **kw)
    return fin


def cube_section_from(lv, sec, prev_presses, hz=240, verbose=True):
    """Plan a cube section from the nominal state where the previous section hands over."""
    btn = g.presses_to_buttons(prev_presses, hz)
    rec = []
    r = g.run(lv, g.start_state(), btn, hz=hz, x_goal=sec[2] + 200, rec=rec)
    k_cube = next(q[0] for q in rec if q[5] == g.CUBE and q[1] >= sec[2] - 40)
    k_start = max(k_cube, (btn[-1][1] if btn else 0))
    st = g.run(lv, g.start_state(), btn, hz=hz, k_max=k_start).state
    last_up = btn[-1][1] if btn else -10 ** 9
    cd0 = max(0, last_up + int(math.ceil(MIN_GAP_S * hz)) - k_start)
    nxt = sec[4]
    x_goal = sec[3] + 20.0 if nxt else sec[3]
    goal_mode = nxt[2] if nxt else g.CUBE
    if verbose:
        print(f"  {sec[0]}: starts at step {k_start} x {st[1]:.0f} y {st[2]:.1f} vy {st[3]:+.2f} "
              f"flip {st[9]} (cooldown {cd0} steps)", flush=True)
    graph = CubeGraph(lv, st, x_goal, goal_mode=goal_mode, hz=hz, cd0=cd0, verbose=verbose)
    if not graph.good[graph.root]:
        fx, fk = graph.furthest()
        raise RuntimeError(f"{sec[0]}: no solution in the model; furthest x {fx:.0f}; dead ends {graph.deaths()}")
    plan, p = graph.plan()
    presses = plan_to_presses(plan, hz)
    return presses, plan, p


# --------------------------------------------------------------------------------------------
# Physics variants and safe windows (cube sections)
# --------------------------------------------------------------------------------------------
def cube_variants(support=False):
    """The cube's jump as fitted to the iPad (answer_key VARIANTS_CUBE2: peak 2.24 / 2.17 / 2.29
    blocks at 417 ms; 413 / 421 ms at 2.24), the orb at +-4%, and the pad: OpenGD's literal 16
    (with the fitted gravity: lower) and +4% over the nominal."""
    vs = []
    names = ["nominal", "peak 2.17 blocks", "peak 2.29 blocks", "air 413 ms", "air 421 ms"]
    for (hz, v0, gr), nm in zip(ak.VARIANTS_CUBE2, names):
        vs.append(g.Physics(cube_v=v0, cube_g=gr, name=nm))
    vs.append(g.Physics(orb_scale=0.96, name="orb -4%"))
    vs.append(g.Physics(orb_scale=1.04, name="orb +4%"))
    vs.append(g.Physics(pad_v=16.0, name="pad 16.0 (OpenGD literal)"))
    vs.append(g.Physics(pad_v=16.0 * ak.CUBE_JUMP_VEL / g.JUMP_OGD * 1.04, name="pad +4%"))
    if support:
        # 22 Dec: how much of the cube must be over a block to land or stand on it was in doubt.
        # Cube 1 is impossible if the centre must be over the block; cube 2 is impossible with
        # anything narrower than the whole box (13.5 units fails), so the game uses the whole box
        # and these variants are off by default. The early roll-off seen at press 20 was the clock.
        for hs in (7.5, 11.0):
            vs.append(g.Physics(support_hs=hs, name=f"stands while centre within {hs:g}"))
    return vs


def section_ok(lv, presses, s0, x_goal, goal_mode, hz=240, phys=g.NOMINAL, k_from=None):
    btn = g.presses_to_buttons(presses, hz)
    r = g.run(lv, s0, btn, hz=hz, x_goal=x_goal, phys=phys)
    ok = r.status == "goal" and (goal_mode is None or r.state[6] == goal_mode)
    return ok, r


def press_window_cube(lv, presses, i, s0, x_goal, goal_mode, hz=240, phys=g.NOMINAL, max_s=0.30, lo_bound=None,
                      hi_bound=None):
    """Earliest and latest shift (s) of touch i as a whole (others fixed) that still passes the
    section, scanning outward from 0 in physics steps. None if the key fails at shift 0."""
    td, tu = presses[i]
    step = 1.0 / hz
    # cache the state just before the earliest shift we may test
    t_cache = td - max_s - 2 * step
    k_cache = int(math.floor(t_cache * hz))
    before = [p for j, p in enumerate(presses) if j != i]
    btn_b = g.presses_to_buttons(before, hz)
    rc = g.run(lv, s0, btn_b, hz=hz, k_max=max(k_cache, s0[0]), phys=phys)
    if rc.status != "timeout":
        st_c = s0
    else:
        st_c = rc.state

    def ok(d):
        pr = list(presses)
        pr[i] = (td + d, tu + d)
        btn = g.presses_to_buttons(pr, hz)
        r = g.run(lv, st_c, btn, hz=hz, x_goal=x_goal, phys=phys)
        return r.status == "goal" and (goal_mode is None or r.state[6] == goal_mode)

    if not ok(0.0):
        return None
    lo = 0.0
    while lo - step >= -max_s and (lo_bound is None or td + lo - step >= lo_bound) and ok(lo - step):
        lo -= step
    hi = 0.0
    while hi + step <= max_s and (hi_bound is None or td + hi + step <= hi_bound) and ok(hi + step):
        hi += step
    return (td + lo, td + hi)


def recentre_cube(lv, presses, idx, s0, x_goal, goal_mode, variants, levels=(), hz=240, passes=4, verbose=True,
                  max_s=0.30):
    """Gauss-Seidel over presses idx: each touch to the centre of the intersection of its
    windows under every physics variant (and extra hitbox levels, nominal physics), others
    fixed, keeping the arm's 0.15 s gap. Returns (presses, windows per press, notes)."""
    pr = list(presses)
    wins = {}
    for ps in range(passes):
        moved = 0.0
        empty = []
        for i in idx:
            T = pr[i][1] - pr[i][0]
            lo_b = pr[i - 1][1] + MIN_GAP_S if i > 0 else None
            hi_b = pr[i + 1][0] - MIN_GAP_S - T if i + 1 < len(pr) else None
            ws = []
            for ph in variants:
                ws.append(press_window_cube(lv, pr, i, s0, x_goal, goal_mode, hz=hz, phys=ph, max_s=max_s,
                                            lo_bound=lo_b, hi_bound=hi_b))
            for lvx in levels:
                ws.append(press_window_cube(lvx, pr, i, s0, x_goal, goal_mode, hz=hz, max_s=max_s,
                                            lo_bound=lo_b, hi_bound=hi_b))
            if any(w is None for w in ws):
                empty.append((i, [v.name for v, w in zip(list(variants) + ["level"] * len(levels), ws) if w is None]
                              if False else [j for j, w in enumerate(ws) if w is None]))
                continue
            lo, hi = max(w[0] for w in ws), min(w[1] for w in ws)
            wins[i] = (lo, hi, ws)
            if hi < lo:
                empty.append((i, "no common window"))
                continue
            c = 0.5 * (lo + hi)
            if lo_b is not None:
                c = max(c, lo_b)
            if hi_b is not None:
                c = min(c, hi_b)
            moved = max(moved, abs(c - pr[i][0]))
            pr[i] = (c, c + T)
        if verbose:
            print(f"    pass {ps + 1}: largest move {moved * 1000:.1f} ms; presses without a common window: {empty}",
                  flush=True)
        if moved < 0.002:
            break
    return pr, wins


# --------------------------------------------------------------------------------------------
# Export: the key for autoplay, with what the camera feedback needs for the ship sections
# --------------------------------------------------------------------------------------------
def portal_event_limits(ev, portal_t, before_s=0.6, wide_s=0.10, after_s=0.03, early_s=0.25, merge_gap_s=0.05):
    """Shift limits for the last touch before each portal (gravity flips and the section's end): its
    press may move +-wide_s, its release from -wide_s to just past the portal (after_s), so the
    steering can hold the ship into the portal. {"j,f": [lo, hi]}."""
    out = {}
    for T in portal_t:
        js = [j for j, (a, b) in enumerate(ev) if T - before_s <= b <= T + after_s or a <= T <= b]
        if not js:
            continue
        j = max(js)
        a, b = ev[j]
        # the press may come up to early_s early, as close as merge_gap_s after the previous release: the
        # two touches then merge into one long hold into the portal (Felix, 23 Dec: "you have to hold at
        # the end"); the previous touch's release may also move by wide_s
        out[f"{j},0"] = [-early_s, min(wide_s, max(0.0, b - 0.10 - a)), merge_gap_s]
        out[f"{j},1"] = [-wide_s, max(0.025, min(wide_s, T + after_s - b))]
        if j > 0 and f"{j - 1},1" not in out:
            out[f"{j - 1},1"] = [-wide_s, wide_s]
    return out


def ship_feedback_data(lv, key, sname, order, hz=240, H=0.5, dmax=0.015, entry=None, warmup=0.0, phys=None,
                       start=None):
    """Reference path (game time -> level y, every 1/240 s), each touch's sensitivity, planned
    landings and gravity flips for one ship section, as gdship.closed_loop_mc uses them.
    start: a state to simulate from instead of the level's start (22 Dec: ship 1's measured entry,
    so that ship 2's start follows the route planned from it, with the fitted ship physics)."""
    import numpy as np
    import gdship as gs
    secs = {s_[0]: s_ for s_ in sections(lv)}
    sec = secs[sname]
    prev = []
    for nm in order:
        if nm == sname:
            break
        prev += [tuple(p) for p in key[nm]]
    ev = [tuple(p) for p in key[sname]]
    ph = phys or g.NOMINAL
    if start is not None and start[0] < int(round(sec[2] / (g.UNITS_PER_S / hz))):
        st_from = start
        btn_from = [b for b in g.presses_to_buttons(prev, hz) if b[1] > start[0]]
    else:
        st_from, btn_from = g.start_state(), g.presses_to_buttons(prev, hz)
    rec = []
    g.run(lv, st_from, btn_from, hz=hz, x_goal=sec[2] + 80, rec=rec, phys=ph)
    k_ship = next(q[0] for q in rec if q[5] == g.SHIP and q[1] >= sec[2] - 40)
    k0 = k_ship + 2
    st = g.run(lv, st_from, btn_from, hz=hz, k_max=k0, phys=ph).state
    k_end = int(math.ceil((sec[4][0] + 80) / (g.UNITS_PER_S / hz)))
    sim = gs.ShipSim(lv, k0, st[1], k_end, hz=hz, phys=phys or g.NOMINAL)
    entry0 = (st[2], st[3], st[9]) if entry is None else (entry[0], entry[1], st[9])
    Yr, Vr = gs.reference_path(sim, entry0, ev, hz)
    dlt = 4.0 / hz
    sens = []
    for j in range(len(ev)):
        row = []
        for f in (0, 1):
            ev2 = [list(e) for e in ev]
            ev2[j][f] += dlt
            Y2, _ = gs.reference_path(sim, entry0, [tuple(e) for e in ev2], hz)
            t_e = ev[j][f]
            i1 = int(round((t_e + 0.10) * hz)) - k0
            i2 = int(round((t_e + 0.20) * hz)) - k0
            i1 = min(max(i1, 0), sim.n); i2 = min(max(i2, 0), sim.n)
            if np.isnan(Y2[i2]) or np.isnan(Yr[i2]) or i2 == i1:
                row.append(0.0)
                continue
            row.append(float(((Y2[i2] - Yr[i2]) - (Y2[i1] - Yr[i1])) / ((i2 - i1) / hz) / dlt))
        spans_flip = any(ev[j][0] < (k0 + i) / hz < ev[j][1] for i in gs.flip_steps(sim, Yr, st[9]))
        if np.sign(row[0]) == np.sign(row[1]) and not spans_flip:
            row = [0.0, 0.0]     # (a touch across a flip legitimately has both of one sign: 23 Dec)
        sens.append(row)
    last = int(np.where(~np.isnan(Yr))[0].max())
    return {
        "section": sname, "k0": k0, "hz": hz, "t0": k0 / hz,
        "y_ref": [round(float(v), 3) for v in Yr[:last + 1]],
        "first_event": len(prev), "n_events": len(ev),
        "sensitivity": [[round(a, 1), round(b, 1)] for a, b in sens],
        "landings_t": [round((k0 + i) / hz, 4) for i in gs.contact_ends(sim, Yr, Vr)],
        # blocks and spikes at the player's x, 60 times a second: [[y0, y1], ...] per entry. The
        # ship is never inside one, so a camera sighting there is something else (22 Dec).
        "blocked_hz": 60,
        "blocked": [[[round(r[1], 1), round(r[2], 1)] for r in sim.rects[i] if r[0] in (g.K_SOLID, g.K_HAZARD)]
                    for i in range(0, sim.n, hz // 60)],
        "flips_t": [round((k0 + i) / hz, 4) for i in gs.flip_steps(sim, Yr, st[9])],
        "controller": {"lookahead_s": H, "max_shift_s": dmax, "reset_band": 25.0, "min_hold_s": 0.10,
                       "min_gap_s": 0.15, "meas_sd_units": 2.0, "process_sd_units_per_s": 40.0,
                       "event_sd_s": 0.012, "warmup_s": warmup,
                       "event_limits": portal_event_limits(ev, [(k0 + i) / hz for i in gs.flip_steps(sim, Yr, st[9])]
                                                           + [(k0 + int(np.where(~np.isnan(Yr))[0].max())) / hz])},
        "entry": None if entry is None else {"y": entry[0], "vy": entry[1], "source": entry[2] if len(entry) > 2 else "fitted to recorded flights"},
    }


def export_key(key, path=KEY_JSON, extra=None, ship_entries=None, ship_ctrl=None, ship_phys=None):
    lv, name, objs = load()
    order = ["cube 1", "ship 1", "cube 2", "ship 2", "cube 3"]
    # with a measured entry for ship 1, everything after it is simulated from that entry
    start = None
    if ship_entries and "ship 1" in ship_entries:
        sec1 = {s_[0]: s_ for s_ in sections(lv)}["ship 1"]
        prev1 = [tuple(p) for p in key["cube 1"]]
        rec = []
        g.run(lv, g.start_state(), g.presses_to_buttons(prev1, 240), hz=240, x_goal=sec1[2] + 80, rec=rec)
        k01 = next(q[0] for q in rec if q[5] == g.SHIP and q[1] >= sec1[2] - 40) + 2
        s1 = g.run(lv, g.start_state(), g.presses_to_buttons(prev1, 240), hz=240, k_max=k01).state
        e1 = ship_entries["ship 1"]
        start = (k01, s1[1], e1[0], e1[1], False, False, g.SHIP, s1[7], s1[8], s1[9], False, False, ())
    presses = []
    for nm in order:
        for td, tu in key[nm]:
            presses.append({"t_down": round(td, 4), "t_up": round(tu, 4), "section": nm})
    out = {
        "level": "Jumper", "made": time.strftime("%Y-%m-%d %H:%M"), "time_base": "model time; t = 0 when the "
        "cube's centre is at x = 0; the rig adds its calibrated offset",
        "presses": presses,
        "sections": [{"name": s_[0], "mode": ak.MODE_NAME[s_[1]], "x_from": s_[2], "x_to": s_[3],
                      "t_from": round(s_[2] / g.UNITS_PER_S, 3), "t_to": round(s_[3] / g.UNITS_PER_S, 3)}
                     for s_ in sections(lv)],
        "ship_feedback": [ship_feedback_data(lv, key, nm, order, entry=(ship_entries or {}).get(nm), phys=ship_phys,
                                             start=start if nm == "ship 2" else None,
                                             **(ship_ctrl or {})) for nm in ("ship 1", "ship 2")],
        "ship_physics": {"lift": (ship_phys or g.NOMINAL).ship_lift, "fall": (ship_phys or g.NOMINAL).ship_fall,
                         "note": "22 Dec: lift fitted to the ship flights tracked on the iPad"},
    }
    out["clock_edges"] = clock_edges(lv)
    if extra:
        out.update(extra)
    json.dump(out, open(path, "w"))
    return out


def clock_edges(lv, min_bottom=100.0):
    """Level x of the vertical edges of high blocks (bottom >= min_bottom): what autoplay's
    geometry clock looks for in the top band of the picture."""
    xs = set()
    for r in lv.rects:
        if r[0] == g.K_SOLID and r[3] >= min_bottom:
            xs.add(round(r[1], 1))
            xs.add(round(r[2], 1))
    return sorted(xs)

# --------------------------------------------------------------------------------------------
# Pictures
# --------------------------------------------------------------------------------------------
def plot_path(lv, presses, x0, x1, path, title, hz=240, phys=g.NOMINAL, s0=None, windows=None,
              row_len=1700.0, x_goal=None):
    """Side view: hitboxes, the simulated centre path (blue normal gravity, orange upside down),
    where each touch starts (black dot, numbered) and its safe window (green bar)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    rec = []
    btn = g.presses_to_buttons(presses, hz)
    r = g.run(lv, s0 or g.start_state(), btn, hz=hz, x_goal=x_goal or x1, rec=rec, phys=phys)
    nrows = max(1, int(math.ceil((x1 - x0) / row_len)))
    fig, axes = plt.subplots(nrows, 1, figsize=(24, 3.9 * nrows))
    axes = [axes] if nrows == 1 else list(axes)
    colours = {g.K_SOLID: ("#a9b4b4", "#5a6666"), g.K_HAZARD: ("#e03030", "#e03030")}
    for i, ax in enumerate(axes):
        a, b = x0 + i * row_len, min(x1, x0 + (i + 1) * row_len)
        for rr in lv.rects:
            if rr[2] < a - 40 or rr[1] > b + 40:
                continue
            kind = rr[0]
            if kind in colours:
                fc, ec = colours[kind]
                ax.add_patch(Rectangle((rr[1], rr[3]), rr[2] - rr[1], rr[4] - rr[3], fc=fc, ec=ec, lw=0.4))
            elif kind == g.K_ORB:
                ax.add_patch(Rectangle((rr[1], rr[3]), rr[2] - rr[1], rr[4] - rr[3], fc="none", ec="#d4a000", lw=1.8))
                ax.text(rr[6], rr[4] + 4, "orb", ha="center", fontsize=7)
            elif kind == g.K_PAD:
                ax.add_patch(Rectangle((rr[1], rr[3]), rr[2] - rr[1], rr[4] - rr[3], fc="#ffd000", ec="k", lw=0.5))
                ax.text(rr[6], rr[4] + 4, "pad", ha="center", fontsize=7)
            elif kind == g.K_GRAV:
                c = "#ff8c00" if rr[8] else "#1f5fff"
                ax.add_patch(Rectangle((rr[1], rr[3]), rr[2] - rr[1], rr[4] - rr[3], fc="none", ec=c, lw=1.8))
                ax.text(rr[6], rr[4] + 4, "flip" if rr[8] else "normal", ha="center", fontsize=7, color=c)
            elif kind == g.K_MODE:
                c = "#00a050" if rr[8] == g.CUBE else "#c000c0"
                ax.add_patch(Rectangle((rr[1], rr[3]), rr[2] - rr[1], rr[4] - rr[3], fc="none", ec=c, lw=1.8))
                ax.text(rr[6], rr[4] + 4, ak.MODE_NAME[rr[8]], ha="center", fontsize=7, color=c)
        seg = [q for q in rec if a - 20 <= q[1] <= b + 20]
        for flip, col in ((False, "#1f5fff"), (True, "#ff8c00")):
            xs = [q[1] if q[6] == flip else float("nan") for q in seg]
            ys = [q[2] for q in seg]
            ax.plot(xs, ys, color=col, lw=1.2)
        held = [q for q in seg if q[4]]
        ax.scatter([q[1] for q in held], [q[2] for q in held], s=2, color="k", zorder=3)
        for j, (td, tu) in enumerate(presses):
            kd = int(math.ceil(td * hz - 1e-9))
            pts = [q for q in rec if q[0] == kd]
            if not pts or not (a <= pts[0][1] <= b):
                continue
            ax.scatter([pts[0][1]], [pts[0][2]], s=22, color="k", zorder=4)
            ax.text(pts[0][1], pts[0][2] - 26, str(j + 1), ha="center", fontsize=8, weight="bold")
            if windows and windows[j]:
                lo, hi = windows[j]
                xl, xh = lo * g.UNITS_PER_S, hi * g.UNITS_PER_S
                ax.plot([xl, xh], [pts[0][2] - 36, pts[0][2] - 36], color="#10a010", lw=3)
        ax.axhline(0, color="k", lw=0.8)
        ax.set_xlim(a, b)
        ax.set_ylim(-45, 420)
        ax.set_aspect("equal")
        ax.set_xticks([t for t in range(int(a // 100 * 100), int(b) + 1, 100)])
        ax.tick_params(labelsize=7)
        ax.grid(alpha=0.2)
    axes[0].set_title(title + f"   [{r.status} at x {r.state[1]:.0f}]", fontsize=11)
    plt.tight_layout()
    plt.savefig(path, dpi=72)
    plt.close(fig)
    return r


def cmd_sections(args):
    lv, name, objs = load()
    for s in sections(lv):
        print(f"{s[0]:8s} x {s[2]:8.0f} -> {s[3]:8.0f}  ({(s[3] - s[2]) / g.UNITS_PER_S:5.2f} s)  end portal {s[4]}")


def cmd_cube(args):
    lv, name, objs = load()
    secs = {s[0]: s for s in sections(lv)}
    sec = secs[args.section]
    assert sec[1] == g.CUBE
    nxt = sec[4]
    x_goal = sec[3] + 20.0 if nxt else sec[3]
    goal_mode = nxt[2] if nxt else g.CUBE
    if args.x_to:
        x_goal, goal_mode = args.x_to, None
    s0 = g.start_state()
    if args.section != "cube 1":
        raise SystemExit("later cube sections start from the previous section's key: use `solve`")
    graph = CubeGraph(lv, s0, x_goal, goal_mode=goal_mode, hz=240)
    if not graph.good[graph.root]:
        fx, fk = graph.furthest()
        print(f"  no solution; furthest decision state x {fx:.0f} (t {fk / 240:.2f} s)")
        print("  dead ends:", graph.deaths())
        return
    plan, p = graph.plan()
    presses = plan_to_presses(plan, 240)
    print(f"  {len(plan)} presses, planner score {p:.4f}")
    for i, (pl, pr) in enumerate(zip(plan, presses)):
        a, b = pl["run"]
        print(f"  {i + 1:3d} t {pr[0]:7.3f}  run {(b - a + 1) / 240 * 1000:5.0f} ms  {'air' if pl['air'] else 'ground'}")
    r = g.simulate_key(lv, presses, x_goal=x_goal)
    print("  check:", r)
    if args.plot:
        os.makedirs(OUT_DIR, exist_ok=True)
        out = os.path.join(OUT_DIR, args.plot)
        plot_path(lv, presses, 0.0, x_goal, out, f"Jumper {args.section}: nominal plan, {len(presses)} presses")
        print("  plot:", out)
    if args.save:
        json.dump({"section": args.section, "presses": presses, "plan": plan}, open(args.save, "w"), indent=1)


# --------------------------------------------------------------------------------------------
# The whole solve, validation and feedback checks (what produced answer_key/jumper.json)
# --------------------------------------------------------------------------------------------
ORDER = ["cube 1", "ship 1", "cube 2", "ship 2", "cube 3"]


def _flat(key, names):
    out = []
    for nm in names:
        out += [tuple(p) for p in key[nm]]
    return out


def solve_all(verbose=True, n_mc=200, n_routes=10):
    """Sections in order, each from the previous one's nominal end:
    cube: search + re-centring over the physics variants; ship: target path, route search,
    then the route that the camera feedback flies best (simulated)."""
    import numpy as np
    import gdship as gs
    lv, name, objs = load()
    secs = {s_[0]: s_ for s_ in sections(lv)}
    lv_pit72 = g.Level(objs, table={**g.OBJ_OGD, 9: (g.K_HAZARD, 9, 7.2)})
    key, info = {}, {}
    hz = 240
    t0 = time.time()
    for i, nm in enumerate(ORDER):
        prev = _flat(key, ORDER[:i])
        sec = secs[nm]
        if sec[1] == g.CUBE:
            if nm == "cube 1":
                s0 = g.start_state()
                nxt = sec[4]
                graph = CubeGraph(lv, s0, sec[3] + 20.0, goal_mode=nxt[2], hz=hz, verbose=verbose)
                plan, p = graph.plan()
                pr = plan_to_presses(plan, hz)
            else:
                pr, plan, p = cube_section_from(lv, sec, prev, verbose=verbose)
            allp = prev + pr
            idx = list(range(len(prev), len(allp)))
            nxt = sec[4]
            x_goal = sec[3] + 20.0 if nxt else sec[3]
            goal_mode = nxt[2] if nxt else g.CUBE
            pr2, wins = recentre_cube(lv, allp, idx, g.start_state(), x_goal, goal_mode, cube_variants(),
                                      levels=(lv_pit72,), verbose=verbose)
            key[nm] = [pr2[j] for j in idx]
            info[nm] = {"windows": {str(j - len(prev) + 1): [round(w[0], 4), round(w[1], 4)] for j, w in wins.items()}}
            if verbose:
                ws = sorted(((w[1] - w[0]) * 1000, j - len(prev) + 1) for j, w in wins.items())
                print(f"{nm}: {len(pr)} presses; narrowest common windows (press, ms) "
                      f"{[(j, round(w)) for w, j in ws[:4]]}  [{time.time() - t0:.0f} s]", flush=True)
        else:
            rec = []
            g.run(lv, g.start_state(), g.presses_to_buttons(prev, hz), hz=hz, x_goal=sec[2] + 80, rec=rec)
            k_ship = next(q[0] for q in rec if q[5] == g.SHIP and q[1] >= sec[2] - 40)
            k0 = k_ship + 2
            st = g.run(lv, g.start_state(), g.presses_to_buttons(prev, hz), hz=hz, k_max=k0).state
            k_end = int(math.ceil((sec[4][0] + 80) / (g.UNITS_PER_S / hz)))
            sim = gs.ShipSim(lv, k0, st[1], k_end, hz=hz)
            k_first = int(math.ceil((prev[-1][1] + 0.17) * hz))
            fin = gs.plan_route2(sim, (st[2], st[3], st[9]), k_first, hz=hz, x_end=sec[4][0] - 32, verbose=False,
                                 beam=60)
            # Pick the route the (simulated) feedback flies best, on two independent sets of noisy
            # copies: with one set and 4 candidates, the 22 Dec repo solve picked a route that
            # scored 89% on its set and 70% on fresh noise.
            evals = []
            for seed in (33, 34):
                bank = gs.Bank(n=n_mc, seed=seed)
                entry = entry_arrays(lv, prev, bank, k0, hz)
                y, vy, fl, a, d = entry
                entry = (np.where(a, y, y[0]), np.where(a, vy, vy[0]), np.where(a, fl, fl[0]),
                         np.ones(bank.n, bool), np.zeros(bank.n, bool))
                evals.append((bank, entry))
            best = None
            for f in fin[:n_routes]:
                sc = []
                for bank, entry in evals:
                    ok1, _ = gs.closed_loop_mc(sim, entry, f[2], bank, e0=len(prev), hz=hz, feedback=True, H=0.5,
                                               dmax=0.015)
                    sc.append(float(ok1.mean()))
                if verbose:
                    print(f"    {nm} route keeping {f[0]:.1f} units: feedback {sc[0] * 100:.1f}% / {sc[1] * 100:.1f}%",
                          flush=True)
                if best is None or min(sc) > best[0]:
                    best = (min(sc), f)
            key[nm] = [tuple(e) for e in best[1][2]]
            info[nm] = {"min_clearance": round(best[1][0], 1), "rms_dev_from_target": round(best[1][1], 1),
                        "feedback_survival_sim_worse_of_two_sets": best[0]}
            if verbose:
                print(f"{nm}: {len(key[nm])} touches; route keeps {best[1][0]:.1f} units; simulated with camera "
                      f"feedback {best[0] * 100:.1f}%  [{time.time() - t0:.0f} s]", flush=True)
    key["all"] = _flat(key, ORDER)
    return key, info


def feedback_table(key, n=300, sections_=("ship 1", "ship 2")):
    """Ship sections flown with and without the camera feedback, on fresh noise, under wrong
    assumptions about the camera, the touches and the physics."""
    import numpy as np
    import gdship as gs
    lv, name, objs = load()
    secs = {s_[0]: s_ for s_ in sections(lv)}
    hz = 240
    conds = [
        ("as planned (camera sd 2 units, delay known)", {}, {}),
        ("camera sd 1 unit (Dec 21 measurement)", {"sigma_m": 1.0}, {}),
        ("camera sd 4 units", {"sigma_m": 4.0}, {}),
        ("camera delay misjudged: frames 20 ms older", {"lat_err": 0.02}, {}),
        ("camera delay misjudged: frames 20 ms newer", {"lat_err": -0.02}, {}),
        ("touch jitter sd 10 ms (not 6)", {}, {"sigma_s": 0.010}),
        ("hold lengths 15 ms long", {"bias_extra": 0.015}, {}),
        ("hold lengths 15 ms short", {"bias_extra": -0.015}, {}),
        ("ship physics 3% faster than the model", {"_ship_s": 1.03}, {}),
        ("ship physics 3% slower than the model", {"_ship_s": 0.97}, {}),
    ]
    out = {}
    for sname in sections_:
        sec = secs[sname]
        i = ORDER.index(sname)
        prev = _flat(key, ORDER[:i])
        ev = [tuple(p) for p in key[sname]]
        rec = []
        g.run(lv, g.start_state(), g.presses_to_buttons(prev, hz), hz=hz, x_goal=sec[2] + 80, rec=rec)
        k_ship = next(q[0] for q in rec if q[5] == g.SHIP and q[1] >= sec[2] - 40)
        k0 = k_ship + 2
        st = g.run(lv, g.start_state(), g.presses_to_buttons(prev, hz), hz=hz, k_max=k0).state
        k_end = int(math.ceil((sec[4][0] + 80) / (g.UNITS_PER_S / hz)))
        sim = gs.ShipSim(lv, k0, st[1], k_end, hz=hz)
        rows = []
        for label, kw, bkw in conds:
            bank = gs.Bank(n=n, seed=101, **bkw)
            entry = entry_arrays(lv, prev, bank, k0, hz)
            y, vy, fl, a, d = entry
            entry = (np.where(a, y, y[0]), np.where(a, vy, vy[0]), np.where(a, fl, fl[0]), np.ones(n, bool),
                     np.zeros(n, bool))
            kw = dict(kw)
            sim_true = None
            if "_ship_s" in kw:
                sim_true = gs.ShipSim(lv, k0, st[1], k_end, hz=hz, phys=g.Physics(ship_s=kw.pop("_ship_s")))
            ok0, _ = gs.closed_loop_mc(sim, entry, ev, bank, e0=len(prev), hz=hz, feedback=False, sim_true=sim_true,
                                       **{k: v for k, v in kw.items() if k == "bias_extra"})
            ok1, _ = gs.closed_loop_mc(sim, entry, ev, bank, e0=len(prev), hz=hz, feedback=True, H=0.5, dmax=0.015,
                                       sim_true=sim_true, **kw)
            rows.append({"condition": label, "feedback": round(float(ok1.mean()), 4),
                         "no_feedback": round(float(ok0.mean()), 4)})
            print(f"   {sname} {label:46s}: feedback {ok1.mean() * 100:5.1f}%   (no feedback {ok0.mean() * 100:5.1f}%)",
                  flush=True)
        out[sname] = rows
    return out


def cube_table(key, n=400):
    """Each cube section from its nominal entry, noise on its own presses, every physics variant."""
    import gdship as gs
    lv, name, objs = load()
    secs = {s_[0]: s_ for s_ in sections(lv)}
    hz = 240
    out = {}
    for sname in ("cube 1", "cube 2", "cube 3"):
        i = ORDER.index(sname)
        prev = _flat(key, ORDER[:i])
        mine = [tuple(p) for p in key[sname]]
        sec = secs[sname]
        nxt = sec[4]
        x_goal = sec[3] + 20.0 if nxt else sec[3]
        goal_mode = nxt[2] if nxt else g.CUBE
        rows = []
        for ph in cube_variants():
            bank = gs.Bank(n=n, seed=5)
            ok = 0
            for j in range(bank.n):
                ev = list(prev)
                for e, (td, tu) in enumerate(mine):
                    a, b = bank.times(td, tu, len(prev) + e)
                    ev.append((float(a[j]), float(b[j])))
                r = g.run(lv, g.start_state(), g.presses_to_buttons(ev, hz), hz=hz, x_goal=x_goal, phys=ph)
                ok += r.status == "goal" and r.state[6] == goal_mode
            rows.append({"physics": ph.name, "survival": round(ok / n, 4)})
            print(f"   {sname} {ph.name:28s}: {ok / n * 100:5.1f}%", flush=True)
        out[sname] = rows
    return out


def cmd_solve(args):
    key, info = solve_all()
    lv, name, objs = load()
    for ph in cube_variants():
        r = g.simulate_key(lv, key["all"], x_goal=lv.end_x + 30, phys=ph)
        print(f"  whole level, {ph.name:28s}: {r.status} at x {r.state[1]:.0f}", flush=True)
    export_key(key, extra={"solve": info})
    print("wrote", KEY_JSON)


def _load_key(path=KEY_JSON):
    d = json.load(open(path))
    key = {nm: [] for nm in ORDER}
    for p in d["presses"]:
        key[p["section"]].append((p["t_down"], p["t_up"]))
    key["all"] = _flat(key, ORDER)
    return key, d


def cmd_validate(args):
    key, d = _load_key()
    print("cube sections (noise on their own presses, every physics variant):")
    cube = cube_table(key, n=args.n)
    print("ship sections with and without the camera feedback (simulated):")
    ship = feedback_table(key, n=args.n)
    d["validation"] = {"noise": "per-event jitter sd 6 ms (press and release independently), clock offset "
                       "+-10 ms, hold-length bias +-8 ms, 60 fps input grid", "cube": cube, "ship": ship}
    json.dump(d, open(KEY_JSON, "w"))
    print("validation saved in", KEY_JSON)


def cmd_plot(args):
    key, d = _load_key()
    lv, name, objs = load()
    os.makedirs(OUT_DIR, exist_ok=True)
    off = 0
    for s_ in sections(lv):
        nm = s_[0]
        k = len(key[nm])
        path = os.path.join(OUT_DIR, nm.replace(" ", "") + ".png")
        plot_path(lv, key["all"], max(0.0, s_[2] - 60), s_[3] + 60, path,
                  f"Jumper {nm}: presses {off + 1}-{off + k}", x_goal=s_[3] + 60)
        off += k
        print("  plot", path)


# --------------------------------------------------------------------------------------------
# Cube search with held presses (Felix's suggestion, 22 Dec): besides a tap, a press may be held
# through N landings. While the button is down the game jumps again the moment the cube lands
# (or, upside down, touches a block's underside), so only the first jump of a held press depends
# on the arm's timing. The finger lifts in the middle of the last jump's flight, where the
# release time hardly matters.
# --------------------------------------------------------------------------------------------
class CubeGraphH(CubeGraph):
    HOLDS = (1, 2, 3)

    def __init__(self, lv, s0, x_goal, goal_mode=None, hz=240, tap_s=TAP_S, gap_s=MIN_GAP_S, cd0=0,
                 phys=g.NOMINAL, verbose=True, max_nodes=600000, holds=HOLDS):
        self.lv, self.hz, self.x_goal, self.goal_mode, self.phys = lv, hz, x_goal, goal_mode, phys
        self.tap = int(round(tap_s * hz))
        self.gap = int(math.ceil(gap_s * hz))
        self.holds = holds
        self.nodes = {}   # key -> [state, cd, wait_outcome, {option: (outcome, release step)}]
        t0 = time.time()
        root = node_key(s0, cd0)
        self.root = root
        self.nodes[root] = [s0, cd0, None, None]
        heap = [(s0[0], root)]
        steps = 0
        while heap:
            k, key = heapq.heappop(heap)
            node = self.nodes[key]
            if node[2] is not None:
                continue
            st, cd = node[0], node[1]
            r = g.run(lv, st, (), hz=hz, x_goal=x_goal, stop_ground_after=k + 1, stop_orb_after=k + 1,
                      orb_lead=self.tap, phys=phys)
            node[2] = self._outcome(r, max(0, cd - (r.state[0] - k)), heap)
            steps += r.state[0] - k
            opts = {}
            if cd <= 0:
                r = g.run(lv, st, [(k, k + self.tap)], hz=hz, x_goal=x_goal, stop_ground_after=k + self.tap,
                          stop_orb_after=k + self.tap, orb_lead=self.tap, phys=phys)
                opts["tap"] = (self._outcome(r, max(0, k + self.tap + self.gap - r.state[0]), heap), k + self.tap)
                steps += r.state[0] - k
                if st[4] and self.holds:          # on the ground: held presses
                    for nh, rel in self._hold_releases(st, k):
                        if rel is None:
                            opts[f"hold{nh}"] = (("dead", ("held",), k), None)
                            continue
                        r = g.run(lv, st, [(k, rel)], hz=hz, x_goal=x_goal, stop_ground_after=rel,
                                  stop_orb_after=rel, orb_lead=self.tap, phys=phys)
                        opts[f"hold{nh}"] = (self._outcome(r, max(0, rel + self.gap - r.state[0]), heap), rel)
                        steps += r.state[0] - k
            node[3] = opts
            if len(self.nodes) > max_nodes:
                raise RuntimeError(f"graph too large ({len(self.nodes)} nodes) at k={k}")
        self._good()
        self.steps = steps
        if verbose:
            print(f"  graph (taps and holds): {len(self.nodes)} decision states, {steps} simulated steps, "
                  f"{time.time() - t0:.1f} s; root good={self.good[root]}", flush=True)

    def _hold_releases(self, st, k):
        """For N in holds: the release step, mid-flight in the (N+1)-th jump of a press held from k
        (None if the cube dies or the section ends first)."""
        hz, lv, phys = self.hz, self.lv, self.phys
        rec = []
        k_max = k + int(0.6 * hz) * (max(self.holds) + 1)
        r = g.run(lv, st, [(k, k_max + 1)], hz=hz, x_goal=self.x_goal, k_max=k_max, rec=rec, phys=phys)
        v_j = phys.cube_v
        jumps = []
        prev_vy = st[3]
        for q in rec:
            # a jump sets vy to exactly +-cube_v in that step (pads and orbs give other values)
            if abs(abs(q[3]) - v_j) < 1e-9 and abs(prev_vy) < 1e-9:
                jumps.append(q[0] - 1)
            prev_vy = q[3]
        out = []
        for nh in self.holds:
            if len(jumps) < nh + 1:
                out.append((nh, None))
                continue
            j = jumps[nh]
            # where that jump lands, if the finger is already up
            st_j = g.run(lv, st, [(k, j + 1)], hz=hz, x_goal=self.x_goal, k_max=j + 1, phys=phys)
            if st_j.status != "timeout":
                out.append((nh, None))
                continue
            land = g.run(lv, st_j.state, (), hz=hz, x_goal=self.x_goal, stop_ground_after=j + 2, phys=phys)
            if land.status != "ground":
                out.append((nh, None))
                continue
            out.append((nh, (j + land.state[0]) // 2))
        return out

    def _good(self):
        self.good = {}
        for key in sorted(self.nodes, key=lambda q: -q[0]):
            n = self.nodes[key]
            gd = n[2][0] == "goal" or (n[2][0] == "node" and self.good.get(n[2][1], False))
            for o, rel in (n[3] or {}).values():
                if o[0] == "goal" or (o[0] == "node" and self.good.get(o[1], False)):
                    gd = True
            self.good[key] = gd

    def opt_good(self, key, opt):
        o = (self.nodes[key][3] or {}).get(opt)
        if o is None:
            return False
        o = o[0]
        return o[0] == "goal" or (o[0] == "node" and self.good[o[1]])

    def plan(self, root=None, sigma_s=0.020, press_cost=0.002):
        """As CubeGraph.plan, over every press option: each option's run of consecutive steps
        where it succeeds gives its timing robustness."""
        sys.setrecursionlimit(50000)
        memo = {}
        hz = self.hz

        def logp(c, a, b):
            lo = (c - a + 0.5) / hz
            hi = (b - c + 0.5) / hz
            p = 0.5 * (math.erf(hi / (sigma_s * math.sqrt(2))) + math.erf(lo / (sigma_s * math.sqrt(2))))
            return math.log(max(p, 1e-300))

        def score(key):
            if key in memo:
                return memo[key]
            ch, end = self.chain(key)
            if end[0] == "goal":
                memo[key] = (0.0, None)
                return memo[key]
            best = (-1e300, None)
            opts = set()
            for q in ch:
                opts.update((self.nodes[q][3] or {}).keys())
            for opt in sorted(opts):
                runs, cur = [], []
                for q in ch:
                    if self.opt_good(q, opt):
                        if cur and q[0] != cur[-1][0] + 1:
                            runs.append(cur)
                            cur = []
                        cur.append(q)
                    else:
                        if cur:
                            runs.append(cur)
                        cur = []
                if cur:
                    runs.append(cur)
                for run_ in runs:
                    a, b = run_[0][0], run_[-1][0]
                    for q in run_:
                        lp = logp(q[0], a, b) - press_cost
                        if lp <= best[0]:
                            continue
                        o = self.nodes[q][3][opt][0]
                        s_ = 0.0 if o[0] == "goal" else score(o[1])[0]
                        v = lp + s_
                        if v > best[0]:
                            best = (v, (q, a, b, lp, opt))
            memo[key] = best
            return best

        key = self.root if root is None else root
        plan = []
        while True:
            v, choice = score(key)
            if choice is None:
                break
            q, ka, kb, lp, opt = choice
            o, rel = self.nodes[q][3][opt]
            plan.append({"k": q[0], "run": (ka, kb), "p": math.exp(lp), "air": not self.nodes[q][0][4],
                         "opt": opt, "release_k": rel})
            if o[0] == "goal":
                break
            key = o[1]
        return plan, math.exp(score(self.root if root is None else root)[0])


def plan_to_presses_h(plan, hz):
    """Taps keep TAP_S; held presses release at their planned mid-flight step."""
    out = []
    for p_ in plan:
        td = (p_["k"] - 0.5) / hz
        if p_["opt"] == "tap":
            out.append((td, td + TAP_S))
        else:
            out.append((td, (p_["release_k"] - 0.5) / hz))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sections")
    c = sub.add_parser("cube")
    c.add_argument("section")
    c.add_argument("--x-to", type=float, default=None)
    c.add_argument("--plot", default=None)
    c.add_argument("--save", default=None)
    sub.add_parser("solve")
    v = sub.add_parser("validate")
    v.add_argument("--n", type=int, default=300)
    sub.add_parser("plot")
    args = ap.parse_args(argv)
    {"sections": cmd_sections, "cube": cmd_cube, "solve": cmd_solve, "validate": cmd_validate,
     "plot": cmd_plot}[args.cmd](args)


if __name__ == "__main__":
    main()
