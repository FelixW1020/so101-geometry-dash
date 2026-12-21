#!/usr/bin/env python3
"""Answer key for Geometry Dash level 1, Stereo Madness.

Simulates the player (OpenGD's PlayerObject physics, GD-style collisions) against the
official level data, searches for press/release times that survive, picks each press at the
centre of its safe window, and checks the key against the arm's timing noise.

Run with the LeRobot Python, isolated because it reads downloaded level data:
    source ~/so101/config.sh && $PY -I answer_key.py solve        # search + windows + JSON
    source ~/so101/config.sh && $PY -I answer_key.py validate     # Monte-Carlo timing noise
    source ~/so101/config.sh && $PY -I answer_key.py plot         # answer_key/section1.png
    source ~/so101/config.sh && $PY -I answer_key.py check        # sanity numbers (jump height...)
See answer_key/README.md for the model, the assumptions and how to check them on a video.
"""
from __future__ import annotations

import argparse
import base64
import bisect
import gzip
import json
import math
import os
import random
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "answer_key")
LEVEL_GMD = os.path.join(OUT_DIR, "stereo_madness.gmd")
KEY_JSON = os.path.join(OUT_DIR, "stereo_madness.json")

# --------------------------------------------------------------------------------------------
# Physics constants, from OpenGD PlayerObject.h/.cpp (dt is measured in 60 fps frames)
# --------------------------------------------------------------------------------------------
X_VEL = 5.770002            # m_dXVel
PLAYER_SPEED = 0.9          # m_playerSpeed, normal (1x) speed
GRAVITY = 0.958199          # m_dGravity
JUMP_VEL = 11.180032        # m_dJumpHeight
MAX_FALL = -15.0            # cube terminal velocity
# The cube's own jump velocity and gravity. OpenGD: 11.180032 / 0.958199. They are set to the
# values fitted to the iPad video further down (CUBE_FIT); the ship keeps OpenGD's GRAVITY.
CUBE_JUMP_VEL = JUMP_VEL
CUBE_GRAVITY = GRAVITY
SHIP_UP = 8.0               # ship velocity limits (normal size)
SHIP_DOWN = -6.4
UNITS_PER_S = X_VEL * PLAYER_SPEED * 60.0   # 311.58 units/s, 30 units = 1 block
HALF = 15.0                 # player outer box 30 x 30
INNER = 4.5                 # player inner box 9 x 9 (0.3 x outer) -- dies if it touches a solid
SNAP = {0: 10.0, 1: 6.0}    # "mod" in collidedWithObject: cube 10, ship 6
CUBE, SHIP = 0, 1
MODE_NAME = {CUBE: "cube", SHIP: "ship"}

# Arm constraints (from the rig): touch >= 0.10 s, next touch >= 0.15 s after a release.
TAP_S = 0.12                # nominal touch length for a tap (0.02 s over the minimum)
MIN_TOUCH_S = 0.10
MIN_GAP_S = 0.15

# --------------------------------------------------------------------------------------------
# Object table. Types are OpenGD's object.json "object_type" (0 solid, 2 hazard, 5 ship portal,
# 6 cube portal, 7 decoration, 31 coin); ids 22/23/27/29/30 are triggers. Hitbox sizes are
# not in object.json: these are GD's values as I know them (spikes keep 20% of the sprite's
# width and 40% of its height, centred) -- see README "assumptions".
# --------------------------------------------------------------------------------------------
K_SOLID, K_HAZARD, K_PORTAL = 0, 1, 2
OBJ = {
    1: (K_SOLID, 30, 30), 2: (K_SOLID, 30, 30), 3: (K_SOLID, 30, 30), 4: (K_SOLID, 30, 30),
    6: (K_SOLID, 30, 30), 7: (K_SOLID, 30, 30), 62: (K_SOLID, 30, 30), 65: (K_SOLID, 30, 30),
    40: (K_SOLID, 30, 14),          # slab ("colorPlank")
    8: (K_HAZARD, 6, 12),           # spike
    39: (K_HAZARD, 6, 5.6),         # small spike
    103: (K_HAZARD, 4, 7.6),        # medium spike
    9: (K_HAZARD, 9, 7.2),          # ground spikes in pits
    12: (K_PORTAL, 34, 86),         # cube portal
    13: (K_PORTAL, 34, 86),         # ship portal
}
PORTAL_MODE = {12: CUBE, 13: SHIP}
NAMES = {1: "block", 2: "block", 3: "block", 4: "block", 6: "block", 7: "block", 62: "block",
         65: "block", 40: "slab", 8: "spike", 39: "small spike", 103: "medium spike",
         9: "pit spikes", 12: "cube portal", 13: "ship portal"}


def load_gmd(path):
    """Decode a .gmd level file (GD plist; k4 = urlsafe base64 of a gzip level string)."""
    raw = open(path, encoding="utf-8").read()
    pairs = re.findall(r"<k>([^<]*)</k><([a-z]+)>([^<]*)</\2>", raw)
    d = {k: v for k, _t, v in pairs}
    s = d["k4"]
    s += "=" * (-len(s) % 4)
    text = gzip.decompress(base64.urlsafe_b64decode(s)).decode("utf-8", "replace")
    objs = []
    for part in text.split(";")[1:]:
        kv = part.split(",")
        if len(kv) < 6:
            continue
        objs.append({kv[i]: kv[i + 1] for i in range(0, len(kv) - 1, 2)})
    return d.get("k2", "?"), objs


class Level:
    """Hitbox rectangles of every object that matters, bucketed by 30-unit column."""

    def __init__(self, objs, hazard_scale=1.0, inner=INNER):
        self.inner = inner
        self.rects = []      # (kind, x0, x1, y0, y1, oid, ox, oy, extra)
        for o in objs:
            oid = int(o["1"])
            if oid not in OBJ:
                continue
            kind, w, h = OBJ[oid]
            rot = float(o.get("6", 0) or 0)
            scale = float(o.get("32", 1) or 1)
            if abs(round(rot / 90.0)) % 2 == 1:
                w, h = h, w
            w *= scale
            h *= scale
            if kind == K_HAZARD:
                w *= hazard_scale
                h *= hazard_scale
            ox, oy = float(o["2"]), float(o["3"])
            extra = PORTAL_MODE.get(oid)
            self.rects.append((kind, ox - w / 2, ox + w / 2, oy - h / 2, oy + h / 2, oid, ox, oy, extra))
        self.rects.sort(key=lambda r: (r[0] != K_SOLID, r[1], r[3]))
        self.buckets = {}
        for r in self.rects:
            # the player's centre x in [30c, 30c+30) gives an outer box inside [30c-15, 30c+45]
            c0 = int(math.floor((r[1] - 45) / 30.0))
            c1 = int(math.floor((r[2] + 15) / 30.0))
            for c in range(c0, c1 + 1):
                self.buckets.setdefault(c, []).append(r)
        for c in self.buckets:   # solids first, then hazards and portals
            self.buckets[c].sort(key=lambda r: (r[0], r[1], r[3]))
        self.portals = sorted([(r[6], r[7], r[5]) for r in self.rects if r[0] == K_PORTAL])
        self.end_x = max((float(o["2"]) for o in objs), default=0.0)


def fly_bounds(portal_y):
    """Ship corridor set by a ship portal: 10 blocks tall, floor on the 30-unit grid, >= 0."""
    floor = max(0.0, 30.0 * math.floor((portal_y - 150.0) / 30.0))
    return floor, floor + 300.0


# State at the start of a physics step:
#   (k, x, y, vy, on_ground, rising, mode, floor, ceil)
def start_state():
    return (0, 0.0, HALF, 0.0, True, False, CUBE, 0.0, 1e9)


class Result:
    __slots__ = ("status", "state", "info")

    def __init__(self, status, state, info=None):
        self.status = status   # 'dead' | 'goal' | 'ground' | 'timeout'
        self.state = state
        self.info = info

    def __repr__(self):
        return f"Result({self.status}, k={self.state[0]}, x={self.state[1]:.1f}, info={self.info})"


def run(lv, st, buttons=(), hz=240, x_goal=None, k_max=None, stop_ground_after=None, rec=None):
    """Advance the simulation from state `st` (start of step st[0]).

    buttons: sorted, non-overlapping (k_down, k_up) step intervals; held for k_down <= k < k_up.
    Stops on death, x >= x_goal, k >= k_max, or (if stop_ground_after is given) at the start of
    the first step k >= stop_ground_after where the cube is on the ground and the button is up.
    rec: optional list; gets (k, x, y, vy, hold, mode) after every step.
    """
    dt = 60.0 / hz                 # step length in 60 fps frames
    dts = 0.9 * dt                 # OpenGD: dtSlow = dt * 0.9 for the y update
    dx = dt * X_VEL * PLAYER_SPEED
    g_dts = GRAVITY * dts          # ship
    cg = CUBE_GRAVITY
    cg_dts = cg * dts              # cube
    two_g = 2.0 * cg
    v_jump = CUBE_JUMP_VEL
    k, x, y, vy, og, rising, mode, floor, ceil = st
    buckets = lv.buckets
    inner = lv.inner
    nb = len(buttons)
    bi = 0
    while bi < nb and buttons[bi][1] <= k:
        bi += 1
    if x_goal is None:
        x_goal = 1e18
    if k_max is None:
        k_max = 1 << 60
    while True:
        while bi < nb and buttons[bi][1] <= k:
            bi += 1
        hold = bi < nb and buttons[bi][0] <= k
        if k >= k_max:
            return Result("timeout", (k, x, y, vy, og, rising, mode, floor, ceil))
        if stop_ground_after is not None and k >= stop_ground_after and og and not hold and mode == CUBE:
            return Result("ground", (k, x, y, vy, og, rising, mode, floor, ceil))
        # ---------------- PlayerObject::updateJump(dtSlow) ----------------
        if mode == CUBE:
            if hold and og:
                rising = True
                og = False
                vy = v_jump
            elif rising:
                vy -= cg_dts
                if vy < cg:               # playerIsFalling()
                    rising = False
                    og = False
            else:
                if vy < -two_g:
                    og = False
                vy -= cg_dts
                if vy < MAX_FALL:
                    vy = MAX_FALL
        else:
            falling = vy < GRAVITY
            if hold:
                vy += g_dts * (0.5 if falling else 0.4)
            else:
                vy -= g_dts * (0.8 if falling else 1.2) * 0.4
            if vy <= SHIP_DOWN:
                vy = SHIP_DOWN
            if vy >= SHIP_UP:
                vy = SHIP_UP
        # ---------------- PlayerObject::update: move ----------------
        y += dts * vy
        x += dx
        k += 1
        # ---------------- PlayLayer::checkCollisions ----------------
        if y < floor + HALF:
            y = floor + HALF
            vy = 0.0
            og = True
        if mode == SHIP and y > ceil - HALF:
            y = ceil - HALF
            vy = 0.0
            og = True
        dead = None
        for r in buckets.get(int(x // 30.0), ()):
            kind, x0, x1, y0, y1 = r[0], r[1], r[2], r[3], r[4]
            if x + HALF < x0 or x1 < x - HALF or y + HALF < y0 or y1 < y - HALF:
                continue
            if kind == K_SOLID:
                # PlayerObject::collidedWithObject (gravity not flipped, normal size)
                mod = 10.0 if mode == CUBE else 6.0
                top_p = y + HALF - mod
                bot_p = y - HALF + mod
                iy0, iy1 = y - inner, y + inner
                aligned = False
                if (bot_p >= y1 or top_p >= y1) and vy < 0.0:
                    aligned = True            # inner box moved onto the object's x
                    if iy0 <= y1 and iy1 >= y0:
                        dead = r
                        break
                    if y + HALF >= (y0 + y1) * 0.5:
                        y = y1 + HALF
                        vy = 0.0
                        og = True
                if mode == SHIP and (top_p <= y0 or bot_p <= y0) and vy > 0.0:
                    aligned = True
                    if iy0 <= y1 and iy1 >= y0:
                        dead = r
                        break
                    if (iy0 + inner - HALF) <= (y0 + y1) * 0.5:
                        y = y0 - HALF
                        vy = 0.0
                        og = True
                if aligned:
                    hit = iy0 <= y1 and iy1 >= y0
                else:
                    hit = (x - inner <= x1 and x + inner >= x0 and
                           iy0 <= y1 and iy1 >= y0)
                if hit:
                    dead = r
                    break
            elif kind == K_HAZARD:
                dead = r
                break
            else:
                pm = r[8]
                if pm != mode:
                    mode = pm
                    og = False
                    if pm == SHIP:
                        vy *= 0.5
                        floor, ceil = fly_bounds(r[7])
                    else:
                        floor, ceil = 0.0, 1e9
        if rec is not None:
            rec.append((k, x, y, vy, hold, mode))
        if dead is not None:
            return Result("dead", (k, x, y, vy, og, rising, mode, floor, ceil),
                          (dead[5], dead[6], dead[7]))
        if x >= x_goal:
            return Result("goal", (k, x, y, vy, og, rising, mode, floor, ceil))


def measure_jump(v0, g, hz=240, lv=None):
    """Jump once on flat ground (no level objects) and measure it like the iPad video: fit a
    parabola to the cube centre over the airborne samples; air time = time between the
    parabola's crossings of the ground height, peak = its maximum above ground (blocks)."""
    import numpy as np
    flat = Level([])
    saved = (globals()["CUBE_JUMP_VEL"], globals()["CUBE_GRAVITY"])
    globals()["CUBE_JUMP_VEL"], globals()["CUBE_GRAVITY"] = v0, g
    try:
        rec = []
        k0 = 10
        run(flat, start_state(), [(k0, k0 + int(0.12 * hz))], hz=hz, k_max=k0 + int(0.8 * hz), rec=rec)
    finally:
        globals()["CUBE_JUMP_VEL"], globals()["CUBE_GRAVITY"] = saved
    air = [(k / hz, y) for (k, x, y, vy, h, m) in rec if y > HALF + 1e-9]
    t = np.array([a for a, _ in air])
    y = np.array([b for _, b in air]) - HALF
    a2, a1, a0 = np.polyfit(t, y, 2)
    disc = math.sqrt(a1 * a1 - 4 * a2 * a0)
    r1, r2 = sorted([(-a1 - disc) / (2 * a2), (-a1 + disc) / (2 * a2)])
    peak = a0 - a1 * a1 / (4 * a2)
    return r2 - r1, peak / 30.0


def fit_cube_jump(air_s, peak_blocks, hz=240, iters=30):
    """Cube jump velocity and gravity (OpenGD units) whose simulated jump, measured like the
    video, has the given air time and peak."""
    v0, g = JUMP_VEL, GRAVITY
    for _ in range(iters):
        t, h = measure_jump(v0, g, hz)
        # continuous scaling: t ~ v0/g, h ~ v0^2/g  ->  v0 ~ h/t, g ~ h/t^2
        v0 *= (peak_blocks / h) * (t / air_s)
        g *= (peak_blocks / h) * (t / air_s) ** 2
        if abs(t - air_s) < 1e-6 and abs(h - peak_blocks) < 1e-6:
            break
    return v0, g


# Cube jump fitted to the iPad video (21 Dec, 8 jumps over the first spike, 30 fps, parabola fit
# to the cube centre): air time 417 ms (413-418), peak 2.24 blocks (2.22-2.25; the px-per-block
# scale is uncertain by ~3%). OpenGD's jump measured the same way: 436 ms, 2.22 blocks.
# Values = fit_cube_jump(0.417, 2.24) at 240 Hz (launch 21.3 blocks/s, gravity 103 blocks/s^2).
CUBE_JUMP_VEL, CUBE_GRAVITY = 11.817841, 1.060229
# Windows are centred over these (physics hz, jump velocity, gravity) variants:
# section 1: peak 2.24 / 2.17 / 2.32 blocks at 417 ms, and 413 / 421 ms at 2.24 blocks.
# section 3 (cube 2): same but 2.29 instead of 2.32 -- with a peak of 2.30 blocks or more nothing
# clears the triple spike under the hanging spikes at x 20959-21009 (cube top must stay < y 99),
# so the real jump must be below that.
VARIANT_TARGETS_1 = [(0.417, 2.24), (0.417, 2.17), (0.417, 2.32), (0.413, 2.24), (0.421, 2.24)]
VARIANT_TARGETS_2 = [(0.417, 2.24), (0.417, 2.17), (0.417, 2.29), (0.413, 2.24), (0.421, 2.24)]
VARIANTS_CUBE1 = [(240, 11.817841, 1.060229), (240, 11.448534, 1.027097), (240, 12.239907, 1.098094),
                  (240, 11.931133, 1.080865), (240, 11.706680, 1.040178)]
VARIANTS_CUBE2 = [(240, 11.817841, 1.060229), (240, 11.448534, 1.027097), (240, 12.081632, 1.083895),
                  (240, 11.931133, 1.080865), (240, 11.706680, 1.040178)]
VARIANTS_CUBE = VARIANTS_CUBE1


def presses_to_buttons(presses, hz, offset=0.0):
    """(t_down, t_up) seconds -> (k_down, k_up) steps. An input acts from the first step that
    starts at or after it (OpenGD/GD apply input at the start of a physics step)."""
    out = []
    for td, tu in presses:
        kd = int(math.ceil((td + offset) * hz - 1e-9))
        ku = int(math.ceil((tu + offset) * hz - 1e-9))
        if ku <= kd:
            ku = kd + 1
        if out and kd <= out[-1][1]:
            # overlapping/adjacent touches merge (the finger never lifted)
            out[-1] = (out[-1][0], max(out[-1][1], ku))
        else:
            out.append((kd, ku))
    return out


def simulate_key(lv, presses, hz=240, x_goal=None, rec=None):
    btn = presses_to_buttons(presses, hz)
    return run(lv, start_state(), btn, hz=hz, x_goal=x_goal, rec=rec)


def load_level(hazard_scale=1.0, inner=INNER, path=LEVEL_GMD):
    name, objs = load_gmd(path)
    return Level(objs, hazard_scale=hazard_scale, inner=inner), name, objs


# --------------------------------------------------------------------------------------------
# Cube search: every reachable "on the ground" state, with press-or-not at each step
# --------------------------------------------------------------------------------------------
def node_key(st, cd):
    k, x, y, vy, og, rising, mode, floor, ceil = st
    return (k, round(y, 6), round(vy, 6), og, rising, cd)


class CubeGraph:
    """All on-ground states reachable from `s0` with taps of `tap` steps and a cooldown of
    `gap` steps after each release. Node = state at the start of a step with the cube on the
    ground. Edges: 'free' (do nothing until the next on-ground step) and 'press' (tap now)."""

    def __init__(self, lv, s0, x_goal, hz=240, tap_s=TAP_S, gap_s=MIN_GAP_S, cd0=0, verbose=True):
        import heapq
        self.lv, self.hz, self.x_goal = lv, hz, x_goal
        self.tap = int(round(tap_s * hz))
        self.gap = int(math.ceil(gap_s * hz))
        self.nodes = {}   # key -> [state, cd, free_outcome, press_outcome]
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
            r = run(lv, st, (), hz=hz, x_goal=x_goal, stop_ground_after=k + 1)
            node[2] = self._outcome(r, max(0, cd - (r.state[0] - k)), heap)
            steps += r.state[0] - k
            if cd <= 0:
                r = run(lv, st, [(k, k + self.tap)], hz=hz, x_goal=x_goal,
                        stop_ground_after=k + self.tap)
                node[3] = self._outcome(r, max(0, k + self.tap + self.gap - r.state[0]), heap)
                steps += r.state[0] - k
            else:
                node[3] = ("blocked",)
        self._good()
        if verbose:
            print(f"  graph: {len(self.nodes)} on-ground states, {steps} simulated steps, "
                  f"{time.time() - t0:.1f} s; root good={self.good[root]}")

    def _outcome(self, r, cd, heap):
        import heapq
        if r.status == "ground":
            key = node_key(r.state, cd)
            if key not in self.nodes:
                self.nodes[key] = [r.state, cd, None, None]
                heapq.heappush(heap, (r.state[0], key))
            return ("node", key)
        if r.status == "goal":
            return ("goal", r.state)
        return ("dead", r.info, r.state[0])

    def _good(self):
        self.good = {}
        for key in sorted(self.nodes, key=lambda q: -q[0]):
            n = self.nodes[key]
            g = False
            for o in (n[2], n[3]):
                if o[0] == "goal" or (o[0] == "node" and self.good.get(o[1], False)):
                    g = True
            self.good[key] = g

    def chain(self, key):
        """Nodes visited when doing nothing from `key`, and how that run ends."""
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
        """Choose press steps maximising the product over presses of P(press lands inside its
        run of successful steps) under Gaussian timing noise of std `sigma_s`. A press chosen
        at step c is commanded at the middle of that step, (c - 0.5) / hz."""
        sys.setrecursionlimit(20000)
        memo = {}
        hz = self.hz

        def logp(c, a, b):
            lo = (c - a + 0.5) / hz        # seconds of slack before / after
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
            plan.append({"k": q[0], "run": (ka, kb), "p": math.exp(lp)})
            o = self.nodes[q][3]
            if o[0] == "goal":
                break
            key = o[1]
        return plan, math.exp(score(self.root if root is None else root)[0])


# --------------------------------------------------------------------------------------------
# Exact windows with the other presses fixed
# --------------------------------------------------------------------------------------------
def survives(lv, presses, hz, x_goal, s0=None):
    btn = presses_to_buttons(presses, hz)
    r = run(lv, s0 or start_state(), btn, hz=hz, x_goal=x_goal)
    return r.status == "goal", r


def press_window(lv, presses, i, hz, x_goal, field="down", max_s=1.5, s0=None, ride_y=None):
    """Contiguous range of times for press i's touch-down (field='down': the whole touch is
    shifted, its length kept) or lift-off (field='up') that still reach x_goal, others fixed.
    Inputs act at the first physics step starting at/after them, so the window is a union of
    whole steps: returns (earliest, latest) in seconds (earliest is exclusive by < 1 step)."""
    td, tu = presses[i]
    base = td if field == "down" else tu
    k0 = int(math.ceil(base * hz - 1e-9))

    def ok(k):
        t = k / hz
        if field == "down":
            pr = presses[:i] + [(t, t + (tu - td))] + presses[i + 1:]
        else:
            if t - td < MIN_TOUCH_S - 1e-9:
                return False
            pr = presses[:i] + [(td, t)] + presses[i + 1:]
        if field == "down" and i > 0 and t < presses[i - 1][1] + 1e-9:
            return False      # would merge with the previous touch
        if field == "down" and i + 1 < len(presses) and t + (tu - td) > presses[i + 1][0] - 1e-9:
            return False
        ok_, r = survives(lv, pr, hz, x_goal, s0.get(hz) if isinstance(s0, dict) else s0)
        return ok_ and (ride_y is None or seg_ok(r, ride_y))

    if not ok(k0):
        return None
    lo = k0
    while lo - 1 >= 0 and (k0 - lo) < max_s * hz and ok(lo - 1):
        lo -= 1
    hi = k0
    while (hi - k0) < max_s * hz and ok(hi + 1):
        hi += 1
    return ((lo - 1) / hz, hi / hz)


def intersect(a, b):
    if a is None or b is None:
        return None
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    return (lo, hi) if hi > lo else None


FRAME_COMP_S = 1.0 / 120.0   # GD reads touches once per rendered frame: at 60 fps a touch acts
                             # 0-16.7 ms late (8.3 ms on average), so the key leads by 8.3 ms


def recentre(lv, presses, x_goal, models=(240, 60), passes=4, fixed=0, verbose=True,
             frame_comp=FRAME_COMP_S, s0=None, ride_y=None):
    """Gauss-Seidel re-centering: move each touch (length kept) to the centre of the
    intersection of its windows under every physics rate in `models`, minus frame_comp.
    Presses with index < fixed are left alone. Keeps the arm's 0.15 s release-to-press gap."""
    presses = list(presses)
    for p in range(passes):
        moved = 0.0
        for i in range(fixed, len(presses)):
            ws = [press_window(lv, presses, i, hz, x_goal, s0=s0, ride_y=ride_y) for hz in models]
            w = ws[0]
            for w2 in ws[1:]:
                w = intersect(w, w2)
            if w is None:
                continue
            td, tu = presses[i]
            c = 0.5 * (w[0] + w[1]) - frame_comp
            # arm gaps with neighbours
            if i > 0:
                c = max(c, presses[i - 1][1] + MIN_GAP_S)
            if i + 1 < len(presses):
                c = min(c, presses[i + 1][0] - MIN_GAP_S - (tu - td))
            # stay inside every window
            c = min(max(c, w[0] + 1e-4), w[1] - 1e-4)
            new = (c, c + (tu - td))
            pr2 = presses[:i] + [new] + presses[i + 1:]
            if all(survives(lv, pr2, hz, x_goal, s0.get(hz) if isinstance(s0, dict) else s0)[0]
                   for hz in models):
                moved = max(moved, abs(c - td))
                presses = pr2
        if verbose:
            print(f"  recentre pass {p + 1}: largest move {moved * 1000:.1f} ms")
        if moved < 0.0015:
            break
    return presses


def jump_notes(lv, presses, hz, x_goal, s0=None):
    """Describe each cube press from the simulated run: take-off, landing, what it clears."""
    rec = []
    btn = presses_to_buttons(presses, hz)
    run(lv, s0 or start_state(), btn, hz=hz, x_goal=x_goal, rec=rec)
    by_k = {r[0]: r for r in rec}
    notes = []
    for (kd, ku) in btn:
        # take-off: first step >= kd (while held) where vy was set to the jump velocity
        take = None
        for k in range(kd + 1, ku + 400):
            r = by_k.get(k)
            if r is None:
                break
            if r[5] == CUBE and abs(r[3] - CUBE_JUMP_VEL) < 1e-9:
                take = r
                break
        if take is None:
            notes.append("no jump (pressed in the air and released before landing)")
            continue
        prev = by_k.get(take[0] - 1)
        y_take = (prev[2] if prev else HALF) - HALF
        land = None
        for k in range(take[0] + 1, take[0] + 2000):
            r = by_k.get(k)
            if r is None:
                break
            if r[5] != CUBE:
                land = ("portal", r)
                break
            if r[3] == 0.0:
                land = ("land", r)
                break
        buffered = "touch starts in the air; held through the landing so the game re-jumps on touchdown. " \
            if take[0] > kd + 1 else ""
        if land is None or land[0] == "portal":
            notes.append(buffered + "jump from x %.0f into the ship portal" % take[1])
            continue
        lr = land[1]
        x_take, x_land, y_land = take[1], lr[1], lr[2] - HALF
        spikes = sorted(set(int(rr[6]) for rr in lv.rects if rr[0] == K_HAZARD and rr[5] != 9
                            and x_take - HALF <= rr[6] <= x_land + HALF and rr[7] < max(y_land, y_take) + 45))
        pit = any(rr[0] == K_HAZARD and rr[5] == 9 and x_take <= rr[6] <= x_land for rr in lv.rects)
        parts = []
        if spikes:
            parts.append(f"over {len(spikes)} spike{'s' if len(spikes) > 1 else ''} at x {spikes[0]}"
                         + (f"-{spikes[-1]}" if len(spikes) > 1 else ""))
        if pit:
            parts.append("over a pit")
        dy = round((y_land - y_take) / 30.0, 2)
        hb = y_land / 30.0
        where = "the ground" if y_land < 1 else f"a surface {hb:g} block{'' if abs(hb - 1) < 1e-9 else 's'} up"
        step = "same height" if dy == 0 else f"{'up' if dy > 0 else 'down'} {abs(dy):g} block" + ("s" if abs(dy) != 1 else "")
        parts.append(f"lands on {where} at x {x_land:.0f} ({step})")
        notes.append(buffered + "jump from x %.0f: " % x_take + ", ".join(parts))
    return notes


# --------------------------------------------------------------------------------------------
# Monte-Carlo validation
# --------------------------------------------------------------------------------------------
def jitter_presses(presses, rng, noise, amp, sigma, frame_hz=None, phase=0.0, per_touch=True,
                   offset=0.0):
    """per_touch=True: one timing error per touch (press and release move together);
    False: press and release get independent errors (the touch length varies too).
    offset: extra error shared by every touch of the run (e.g. a wrong start reference)."""
    out = []
    for td, tu in presses:
        if noise == "uniform":
            e1, e2 = rng.uniform(-amp, amp), rng.uniform(-amp, amp)
        elif noise == "gauss":
            e1, e2 = rng.gauss(0.0, sigma), rng.gauss(0.0, sigma)
        else:
            e1 = e2 = 0.0
        if per_touch:
            e2 = e1
        e1 += offset
        e2 += offset
        a, b = td + e1, tu + e2
        if frame_hz:
            a = phase + math.ceil((a - phase) * frame_hz - 1e-9) / frame_hz
            b = phase + math.ceil((b - phase) * frame_hz - 1e-9) / frame_hz
        if b <= a:
            b = a + 1e-3
        out.append((a, b))
    return out


def monte_carlo(lv, presses, goals, hz=240, n=1000, noise="uniform", amp=0.015, sigma=0.010,
                frame_hz=None, seed=1, per_touch=True, sys_offset=0.0):
    """goals: list of (name, x). Returns success fraction to each goal and where runs died."""
    rng = random.Random(seed)
    reached = [0] * len(goals)
    deaths = {}
    x_last = goals[-1][1]
    for _ in range(n):
        phase = rng.random() / frame_hz if frame_hz else 0.0
        off = rng.uniform(-sys_offset, sys_offset) if sys_offset else 0.0
        pr = jitter_presses(presses, rng, noise, amp, sigma, frame_hz, phase, per_touch, off)
        r = simulate_key(lv, pr, hz=hz, x_goal=x_last)
        xr = 1e18 if r.status == "goal" else r.state[1]
        for j, (_nm, xg) in enumerate(goals):
            if xr >= xg:
                reached[j] += 1
        if r.status == "dead":
            key = int(round(r.state[1] / 30.0) * 30)
            deaths[key] = deaths.get(key, 0) + 1
    return {"runs": n, "noise": noise, "amp_s": amp if noise == "uniform" else None,
            "sigma_s": sigma if noise == "gauss" else None, "physics_hz": hz,
            "frame_quantisation_hz": frame_hz, "per_touch": per_touch, "shared_offset_s": sys_offset,
            "success": {nm: reached[j] / n for j, (nm, _x) in enumerate(goals)},
            "deaths_by_x": dict(sorted(deaths.items()))}


# --------------------------------------------------------------------------------------------
# Plot
# --------------------------------------------------------------------------------------------
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
C_PATH, C_PRESS, C_PORTAL, C_HAZ = "#257de0", "#f47230", "#00b894", "#dc3c3d"


def plot_section(lv, presses, windows, x0, x1, path, title, hz=240, row_len=2000.0,
                 y_lo=-40.0, y_hi=380.0, s0=None, x_goal=None, number_from=1, ship=False):
    """Side view of the simulated path through one stretch of the level. presses and windows
    are model registration times (seconds)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle, Polygon
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch

    rec = []
    btn = presses_to_buttons(presses, hz)
    run(lv, s0 or start_state(), btn, hz=hz, x_goal=x_goal or x1, rec=rec)
    xs = [r[1] for r in rec]
    ys = [r[2] for r in rec]
    holds = [r[4] for r in rec]
    nrows = int(math.ceil((x1 - x0) / row_len))
    row_len = (x1 - x0) / nrows          # rows split the stretch evenly
    fig_w = 18.0
    row_h = fig_w * (y_hi - y_lo) / row_len * 1.08 + 0.45
    fig_h = row_h * nrows + 1.3
    fig, axes = plt.subplots(nrows, 1, figsize=(fig_w, fig_h))
    if nrows == 1:
        axes = [axes]
    for ri, ax in enumerate(axes):
        a = x0 + ri * row_len
        b = min(x1, a + row_len)
        ax.set_xlim(a, a + row_len)
        ax.set_ylim(y_lo, y_hi)
        ax.set_aspect("equal")
        ax.add_patch(Rectangle((a - 50, y_lo), row_len + 100, -y_lo, facecolor="#efefef", edgecolor="none", zorder=0))
        ax.axhline(0, color=AXIS, lw=1, zorder=1)
        if ship:
            ax.axhline(300, color=AXIS, lw=1, ls=(0, (4, 3)), zorder=1)
        for r in lv.rects:
            kind, rx0, rx1, ry0, ry1, oid, ox, oy, _ = r
            if rx1 < a - 40 or rx0 > b + 40 or ry0 > y_hi:
                continue
            if kind == K_SOLID:
                ax.add_patch(Rectangle((rx0, ry0), rx1 - rx0, ry1 - ry0, facecolor="#d6d6d6",
                                       edgecolor="#9a9a9a", lw=0.5, zorder=2))
            elif kind == K_HAZARD:
                if oid in (8, 39, 103):
                    sw, sh = {8: (30, 30), 39: (30, 14), 103: (20, 19)}[oid]
                    up = not (ship and oy > 150)
                    base, tip = (oy - sh / 2, oy + sh / 2) if up else (oy + sh / 2, oy - sh / 2)
                    ax.add_patch(Polygon([(ox - sw / 2, base), (ox + sw / 2, base), (ox, tip)],
                                         closed=True, facecolor="#f6cfcf", edgecolor="none", zorder=2))
                ax.add_patch(Rectangle((rx0, ry0), rx1 - rx0, ry1 - ry0, facecolor=C_HAZ,
                                       edgecolor="none", zorder=3))
            else:
                ax.add_patch(Rectangle((rx0, ry0), rx1 - rx0, ry1 - ry0, facecolor="none",
                                       edgecolor=C_PORTAL, lw=2, zorder=3))
                ax.text(ox, min(ry1 + 8, y_hi - 25), "ship portal" if r[8] == SHIP else "cube portal",
                        color=INK2, fontsize=8, ha="center", va="bottom")
        seg = [(x, y, h) for x, y, h in zip(xs, ys, holds) if a - 20 <= x <= a + row_len + 20]
        if seg:
            sx, sy, sh = zip(*seg)
            ax.fill_between(sx, [v - HALF for v in sy], [v + HALF for v in sy], color=C_PATH,
                            alpha=0.12, lw=0, zorder=4)
            ax.plot(sx, sy, color=C_PATH, lw=2, zorder=5, solid_capstyle="round")
            if ship:   # held stretches drawn over the path
                hx = [x if h else float("nan") for x, h in zip(sx, sh)]
                hy = [y if h else float("nan") for y, h in zip(sy, sh)]
                ax.plot(hx, hy, color=C_PRESS, lw=3.5, zorder=6, solid_capstyle="round")
        for i, ((td, tu), w) in enumerate(zip(presses, windows)):
            xp = td * UNITS_PER_S
            if not (a - 5 <= xp <= a + row_len + 5):
                continue
            kk = max(0, min(len(ys) - 1, int(round(td * hz)) - (rec[0][0] if rec else 0)))
            yp = ys[kk] if rec else HALF
            ax.plot([xp], [yp], marker="o", ms=8, color=C_PRESS, mec="white", mew=1.5, zorder=7)
            if w:
                ax.add_patch(Rectangle((w[0] * UNITS_PER_S, -30), (w[1] - w[0]) * UNITS_PER_S, 12,
                                       facecolor=C_PRESS, edgecolor="none", alpha=0.85, zorder=6))
            ax.text(xp, -34, str(i + number_from), color=INK, fontsize=7, ha="center", va="top", zorder=8)
        top = int(y_hi // 90) * 90
        yt = list(range(0, top + 1, 90))
        ax.set_yticks(yt)
        ax.set_yticklabels([f"{v // 30}" for v in yt], fontsize=8, color=INK2)
        ticks = [t for t in range(int(math.ceil(a / 300.0)) * 300, int(a + row_len) + 1, 300)]
        ax.set_xticks(ticks)
        ax.set_xticklabels([f"{t / 30:.0f}\n{t / UNITS_PER_S:.1f} s" for t in ticks], fontsize=8, color=INK2)
        for sp in ax.spines.values():
            sp.set_visible(False)
        ax.tick_params(length=0)
        ax.grid(axis="x", color=GRID, lw=0.6, zorder=0)
        if ri == 0:
            ax.set_ylabel("height (blocks)", fontsize=9, color=INK2)
        if ri == nrows - 1:
            ax.set_xlabel("x position (blocks) and model time (s); the rig's clock reads "
                          f"{RIG_OFFSET_MEASURED_S:.3f} s more", fontsize=9, color=INK2)
    who = "ship" if ship else "cube"
    handles = [Line2D([0], [0], color=C_PATH, lw=2, label=f"{who} centre (shaded: its 30 x 30 box)"),
               Line2D([0], [0], color=C_PRESS, marker="o", ms=8, lw=0, mec="white", label="touch, numbered as in the key")]
    if ship:
        handles.append(Line2D([0], [0], color=C_PRESS, lw=3.5, label="button held"))
    handles += [Patch(facecolor=C_PRESS, label="safe window for that touch (others fixed)"),
                Patch(facecolor=C_HAZ, label="hazard hitbox"),
                Patch(facecolor="#f6cfcf", label="spike sprite (harmless part)"),
                Patch(facecolor="#d6d6d6", edgecolor="#9a9a9a", label="solid block")]
    fig.legend(handles=handles, loc="upper center", ncol=len(handles), frameon=False, fontsize=9,
               bbox_to_anchor=(0.5, 1 - 0.55 / fig_h))
    fig.suptitle(title, fontsize=12, color=INK, y=0.995)
    fig.tight_layout(rect=(0, 0, 1, 1 - 0.75 / fig_h))
    fig.savefig(path, dpi=110, facecolor="white")
    plt.close(fig)
    return path

# --------------------------------------------------------------------------------------------
# Ship: segment search between "resets" (the ship sliding on the floor or on a block surface
# has y fixed and vy = 0, so the state no longer remembers earlier timing errors)
# --------------------------------------------------------------------------------------------
PLAN_TOUCH_S = 0.12      # planning minimum touch (arm minimum 0.10 s, +0.02 s margin)
PLAN_GAP_S = 0.17        # planning minimum release-to-press gap (arm minimum 0.15 s, +0.02 s)


def clearance(lv, rec, x_from=-1e18, x_to=1e18):
    """Smallest vertical gap along a recorded path: outer box vs hazards, inner box vs solids
    (GD kills on solids only when the 9 x 9 inner box touches them)."""
    best = 1e9
    inner = lv.inner
    for (k, x, y, vy, hold, mode) in rec:
        if x < x_from or x > x_to:
            continue
        for r in lv.buckets.get(int(x // 30.0), ()):
            kind, x0, x1, y0, y1 = r[0], r[1], r[2], r[3], r[4]
            if kind == K_PORTAL:
                continue
            h = HALF if kind == K_HAZARD else inner
            wx = HALF if kind == K_HAZARD else inner
            if x + wx < x0 or x1 < x - wx:
                continue
            gap = max(y0 - (y + h), (y - h) - y1)
            if kind == K_SOLID and abs(gap - (HALF - inner)) < 1e-6:
                continue          # sliding on the block: contact, not a near miss
            if gap < best:
                best = gap
    return best


def pulses_to_events(t1, durs):
    """t1 = first press; durs = [hold1, gap1, hold2, gap2, ..., holdN] -> [(t_down, t_up), ...]"""
    out, t = [], t1
    for i in range(0, len(durs), 2):
        td, tu = t, t + durs[i]
        out.append((td, tu))
        if i + 1 < len(durs):
            t = tu + durs[i + 1]
    return out


class NoiseBank:
    """Fixed noise samples (common random numbers) so that candidate keys are compared on the
    same draws. Per-event independent Gaussian + 60 fps frame quantisation (pessimistic)."""

    def __init__(self, n=96, sigma=0.010, frame_hz=60, seed=7, max_events=64, per_event=True):
        rng = random.Random(seed)
        self.samples = []
        for _ in range(n):
            phase = rng.random() / frame_hz if frame_hz else 0.0
            e = [(rng.gauss(0, sigma), rng.gauss(0, sigma)) for _ in range(max_events)]
            if not per_event:
                e = [(a, a) for a, _b in e]
            self.samples.append((phase, e))
        self.frame_hz = frame_hz

    def apply(self, presses, j):
        phase, e = self.samples[j]
        out = []
        f = self.frame_hz
        for i, (td, tu) in enumerate(presses):
            a, b = td + e[i][0], tu + e[i][1]
            if f:
                a = phase + math.ceil((a - phase) * f - 1e-9) / f
                b = phase + math.ceil((b - phase) * f - 1e-9) / f
            if b <= a:
                b = a + 1e-3
            out.append((a, b))
        return out


def seg_ok(r, ride_y):
    if r.status != "goal":
        return False
    if ride_y is None:
        return True
    return abs(r.state[2] - ride_y) < 1e-6 and r.state[3] == 0.0


def seg_eval(lv, s0, events, x_goal, hz, bank, nmc=None, need_clear=True, ride_y=None):
    """Score a segment: (nominal ok, MC success fraction, nominal clearance, x reached).
    Success = alive at x_goal and, if ride_y is given, sliding on a surface at that height."""
    btn = presses_to_buttons(events, hz)
    rec = [] if need_clear else None
    r = run(lv, s0, btn, hz=hz, x_goal=x_goal, rec=rec)
    if not seg_ok(r, ride_y):
        return (False, 0.0, -1e9, r.state[1])
    cl = clearance(lv, rec) if need_clear else 0.0
    if bank is None:
        return (True, 1.0, cl, r.state[1])
    ok = 0
    n = len(bank.samples) if nmc is None else min(nmc, len(bank.samples))
    for j in range(n):
        ev = bank.apply(events, j)
        rr = run(lv, s0, presses_to_buttons(ev, hz), hz=hz, x_goal=x_goal)
        ok += seg_ok(rr, ride_y)
    return (True, ok / n, cl, r.state[1])


def seg_score(ev):
    nominal, p, cl, xr = ev
    if not nominal:
        return xr * 1e-6
    return 1.0 + p + 0.002 * min(cl, 40.0)


def valid_events(events, t_min, t_max):
    if not events:
        return True
    if events[-1][1] > t_max:
        return False
    for td, tu in events:
        if td < t_min and tu < t_min:
            return False
    for i, (td, tu) in enumerate(events):
        if tu - td < PLAN_TOUCH_S - 1e-9:
            return False
        if i and td - events[i - 1][1] < PLAN_GAP_S - 1e-9:
            return False
    return True


def local_search(lv, s0, events, x_goal, hz, bank, t_min, t_max, steps=(1 / 60, 1 / 240),
                 max_iter=60, verbose=False, ride_y=None, frozen=0, lock_first_down=False):
    """Coordinate search on individual event times (press or release), keeping the arm's
    minimum touch and gap, maximising seg_score (MC survival first, then clearance)."""
    best = list(events)
    ev = lambda c: seg_score(seg_eval(lv, s0, c, x_goal, hz, bank, ride_y=ride_y))
    best_s = ev(best)
    for step in steps:
        it = 0
        improved = True
        while improved and it < max_iter:
            improved = False
            it += 1
            for i in range(len(best)):
                for f in (0, 1):
                    if i < frozen or (lock_first_down and i == 0 and f == 0):
                        continue
                    for sgn in (-1, 1):
                        cand = [list(e) for e in best]
                        cand[i][f] += sgn * step
                        cand = [tuple(e) for e in cand]
                        if not valid_events(cand, t_min, t_max):
                            continue
                        s = ev(cand)
                        if s > best_s + 1e-9:
                            best, best_s = cand, s
                            improved = True
                    # also try moving the whole touch
                for sgn in (-1, 1):
                    if i < frozen or (lock_first_down and i == 0):
                        continue
                    cand = [tuple(e) for e in best]
                    cand[i] = (cand[i][0] + sgn * step, cand[i][1] + sgn * step)
                    if not valid_events(cand, t_min, t_max):
                        continue
                    s = ev(cand)
                    if s > best_s + 1e-9:
                        best, best_s = cand, s
                        improved = True
            if verbose:
                print(f"    step {step * 1000:.1f} ms iter {it}: score {best_s:.4f}")
    return best, best_s


def riding_state(k, hz, y=HALF, floor=0.0, ceil=300.0, mode=SHIP):
    dx = (60.0 / hz) * X_VEL * PLAYER_SPEED
    return (k, k * dx, y, 0.0, True, False, mode, floor, ceil)


def hop_grid(lv, s0, x_lo, x_hi, x_goal, hz, max_pulses=2, frame=1 / 60, keep=12, ride_y=None,
             t_step=4, holds=None, gaps=None, verbose=False):
    """Coarse grid of 1- and 2-pulse hops whose first press lies in [x_lo, x_hi]; returns the
    `keep` nominally successful ones with the most clearance."""
    h1s = holds or [i * frame for i in range(7, 61, 2)]
    h2s = holds or [i * frame for i in range(8, 45, 3)]
    gs = gaps or [i * frame for i in range(11, 52, 4)]
    t_lo, t_hi = x_lo / UNITS_PER_S, x_hi / UNITS_PER_S
    found = []
    n = 0
    t = t_lo
    while t <= t_hi:
        for h1 in h1s:
            ev = [(t, t + h1)]
            res = seg_eval(lv, s0, ev, x_goal, hz, None, ride_y=ride_y)
            n += 1
            if res[0]:
                found.append((res[2], ev))
        if max_pulses >= 2:
            for h1 in h1s[::2]:
                for g1 in gs:
                    for h2 in h2s:
                        t2 = t + h1 + g1
                        ev2 = [(t, t + h1), (t2, t2 + h2)]
                        res = seg_eval(lv, s0, ev2, x_goal, hz, None, ride_y=ride_y)
                        n += 1
                        if res[0]:
                            found.append((res[2], ev2))
        t += t_step * frame
    found.sort(key=lambda q: (-q[0], len(q[1])))
    if verbose:
        print(f"    grid: {n} candidates, {len(found)} succeed")
    return found[:keep], len(found)


def solve_hop(lv, hop, hz=240, bank=None, verbose=True, prev_events=()):
    """hop: dict(name, x_start, x_lo, x_hi, x_goal, ride_y, t_max_x, [start_state])."""
    t0 = time.time()
    s0 = hop.get("start_state") or riding_state(int(math.ceil(hop["x_start"] / UNITS_PER_S * hz)), hz,
                                                 y=hop.get("start_y", HALF))
    cands, nf = hop_grid(lv, s0, hop["x_lo"], hop["x_hi"], hop["x_goal"], hz,
                         ride_y=hop.get("ride_y"), max_pulses=hop.get("max_pulses", 2), verbose=verbose)
    if not cands:
        if verbose:
            print(f"  hop {hop['name']}: no candidate")
        return None
    bank = bank or NoiseBank(n=96)
    best, best_s = None, -1
    t_min = s0[0] / hz
    t_max = hop["t_max_x"] / UNITS_PER_S
    for cl, ev in cands[: hop.get("n_refine", 4)]:
        ev2, sc = local_search(lv, s0, ev, hop["x_goal"], hz, bank, t_min, t_max, ride_y=hop.get("ride_y"))
        if sc > best_s:
            best, best_s = ev2, sc
    res = seg_eval(lv, s0, best, hop["x_goal"], hz, NoiseBank(n=400, seed=99), ride_y=hop.get("ride_y"))
    if verbose:
        print(f"  hop {hop['name']}: {len(best)} touch(es) "
              + ", ".join(f"[{a:.3f}, {b:.3f}]" for a, b in best)
              + f"; clearance {res[2]:.1f}; fresh MC {res[1]:.3f} ({time.time() - t0:.0f} s)")
    return best


def advance_to_cube_ground(lv, st, hz):
    """From a ship state just before a cube portal, run with the button up until the cube
    stands on something; returns that state (or None if it dies)."""
    r = run(lv, st, (), hz=hz, stop_ground_after=st[0] + 1)
    return r.state if r.status == "ground" else None


def hover_beam(lv, s0, held_touch, x_release_lo, x_release_hi, x_end, y_target, x_goal, ride_y,
               hz=240, beam=40, frame=1 / 60, gaps=None, holds=None, verbose=True, w_clear=0.02,
               seg_clear=False):
    """Beam search for a long ship flight with no surface to slide on. s0: start state with the
    button held by `held_touch` (t_down fixed, t_up chosen here). Pulses are appended one at a
    time; each partial plan is scored at its last release by how close the ship is to
    y_target with little vertical speed, and by the clearance of the path so far."""
    gaps = gaps or [i * frame for i in range(11, 43)]
    holds = holds or [i * frame for i in range(8, 28)]
    t0 = time.time()

    def score(st, cl):
        y, vy = st[2], st[3]
        return -((y - y_target) / 40.0) ** 2 - (vy / 3.0) ** 2 + w_clear * min(cl, 50.0)

    # first decision: when to release the held touch
    parents = []
    t = x_release_lo / UNITS_PER_S
    while t <= x_release_hi / UNITS_PER_S:
        ev = [(held_touch[0], t)]
        rec = []
        k_rel = int(math.ceil(t * hz - 1e-9))
        r = run(lv, s0, presses_to_buttons(ev, hz), hz=hz, k_max=k_rel + int(PLAN_GAP_S * hz), rec=rec)
        if r.status == "timeout":
            st = [q for q in rec if q[0] == k_rel]
            cl = clearance(lv, rec)
            parents.append((score(r.state, cl), ev, r.state, cl))
        t += frame
    parents.sort(key=lambda q: -q[0])
    parents = parents[:beam]
    finished = []
    stage = 0
    while parents:
        stage += 1
        children = []
        for sc, ev, st, cl in parents:
            t_rel = ev[-1][1]
            for g in gaps:
                for h in holds:
                    td, tu = t_rel + g, t_rel + g + h
                    ev2 = ev + [(td, tu)]
                    k_end = int(math.ceil(tu * hz - 1e-9)) + int(PLAN_GAP_S * hz)
                    rec = []
                    r = run(lv, st, presses_to_buttons(ev2, hz), hz=hz, k_max=k_end, rec=rec)
                    if r.status != "timeout":
                        continue
                    cl_new = clearance(lv, rec)
                    cl2 = min(cl, cl_new)
                    if r.state[1] >= x_end:
                        # stop pulsing: the ship must now settle on the corridor floor
                        r2 = run(lv, r.state, presses_to_buttons(ev2, hz), hz=hz, x_goal=x_goal)
                        if seg_ok(r2, ride_y):
                            finished.append((cl2, ev2))
                        continue
                    children.append((score(r.state, cl_new if seg_clear else cl2), ev2, r.state, cl2))
        # de-duplicate near-identical states, keep the best `beam`
        children.sort(key=lambda q: -q[0])
        seen, parents = set(), []
        for c in children:
            key = (round(c[2][2] / 3.0), round(c[2][3] * 2.0), int(c[2][1] // 20))
            if key in seen:
                continue
            seen.add(key)
            parents.append(c)
            if len(parents) >= beam:
                break
        if verbose:
            best = parents[0] if parents else None
            print(f"    beam stage {stage}: {len(children)} children, {len(finished)} finished"
                  + (f", best x {best[2][1]:.0f} y {best[2][2]:.0f} vy {best[2][3]:.2f} clear {best[3]:.0f}" if best else "")
                  + f" ({time.time() - t0:.0f} s)")
        if len(finished) >= 3 * beam:
            break
    finished.sort(key=lambda q: (-q[0], len(q[1])))
    return finished


# --------------------------------------------------------------------------------------------
# Level plan. Every section ends in a "reset" (the ship sliding on a surface, or the cube on
# the ground after a portal), so sections can be solved and checked independently.
# Hop zones were read off the level geometry (see README): each hop leaves a surface, crosses
# one obstacle zone and must be sliding on the named surface at x_goal.
# --------------------------------------------------------------------------------------------
X_SHIP1 = 7995 - 17 - HALF + 1        # cube touches the first ship portal (x >= 7963)
X_FLOOR1 = 8400                       # ship 1 is sliding on the floor by here
X_CUBE2 = 12515                       # ship slides on the corridor floor into the cube portal
X_SHIP2 = 22940                       # cube 2 has gone through the gap into the second ship portal
X_FLOOR2 = 23110                      # ship 2 is sliding on the floor by here
X_END = 26550                         # past the last object (x 26384): level complete

SHIP1_HOPS = [   # floor -> floor hops over the four obstacle zones, then into the corridor
    dict(name="A", x_start=8860, x_lo=8900, x_hi=9400, x_goal=10080, ride_y=15.0, t_max_x=9950),
    dict(name="B", x_start=10085, x_lo=10090, x_hi=10240, x_goal=10640, ride_y=15.0, t_max_x=10600),
    dict(name="C", x_start=10650, x_lo=10660, x_hi=10900, x_goal=11640, ride_y=15.0, t_max_x=11600),
    dict(name="D", x_start=11650, x_lo=11660, x_hi=12000, x_goal=X_CUBE2, ride_y=105.0, t_max_x=12500),
]
SHIP2_HOPS = [   # floor -> funnel 1 floor -> funnel 2 floor -> table top -> underside of the hanging block
    dict(name="E", x_start=23110, x_lo=23115, x_hi=23300, x_goal=23480, ride_y=105.0, t_max_x=23450),
    dict(name="F", x_start=23455, x_lo=23460, x_hi=23600, x_goal=24045, ride_y=105.0, t_max_x=24030,
         start_y=105.0),
    dict(name="G", x_start=24035, x_lo=24040, x_hi=24150, x_goal=24400, ride_y=135.0, t_max_x=24390,
         start_y=105.0),
    dict(name="H", x_start=24395, x_lo=24400, x_hi=24470, x_goal=24895, ride_y=165.0, t_max_x=25295,
         start_y=135.0),
]
HOP_I = dict(x_start=24880, start_y=165.0, x_release=(24890, 25060), x_end=26030, y_target=150.0,
             x_goal=26300, ride_y=105.0)   # long flight over pits, then the end corridor


def cube2_start(lv, hz):
    return advance_to_cube_ground(lv, riding_state(int(math.ceil(X_CUBE2 / UNITS_PER_S * hz)), hz, y=105.0), hz)


def section_contexts(lv):
    """name -> (start state per physics rate, x_goal, ride_y) used for windows."""
    return {
        "cube 1": ({hz: start_state() for hz in (240, 60)}, X_FLOOR1, HALF),
        "ship 1": ({hz: riding_state(int(math.ceil(X_FLOOR1 / UNITS_PER_S * hz)), hz) for hz in (240, 60)},
                   X_CUBE2, 105.0),
        "cube 2": ({hz: cube2_start(lv, hz) for hz in (240, 60)}, X_FLOOR2, HALF),
        "ship 2": ({hz: riding_state(int(math.ceil(X_FLOOR2 / UNITS_PER_S * hz)), hz) for hz in (240, 60)},
                   X_END, None),
    }


SECTIONS = [  # name, mode, x from, x to (where the section's goal is checked)
    ("cube 1", "cube", 0.0, X_SHIP1),
    ("ship 1", "ship", X_SHIP1, X_CUBE2 + 8),
    ("cube 2", "cube", X_CUBE2 + 8, X_SHIP2),
    ("ship 2", "ship", X_SHIP2, X_END),
]


def fast_window(lv, presses, i, hz, x_goal, field, s0, ride_y, coarse=4, max_s=1.5):
    """press_window with a coarse outward scan (coarse steps) refined to single steps."""
    td, tu = presses[i]
    base = td if field == "down" else tu
    k0 = int(math.ceil(base * hz - 1e-9))

    def ok(k):
        t = k / hz
        if field == "down":
            if i > 0 and t < presses[i - 1][1] + 1e-9:
                return False
            if i + 1 < len(presses) and t + (tu - td) > presses[i + 1][0] - 1e-9:
                return False
            pr = presses[:i] + [(t, t + (tu - td))] + presses[i + 1:]
        else:
            if t - td < MIN_TOUCH_S - 1e-9:
                return False
            if i + 1 < len(presses) and t > presses[i + 1][0] - 1e-9:
                return False
            pr = presses[:i] + [(td, t)] + presses[i + 1:]
        r = run(lv, s0, presses_to_buttons(pr, hz), hz=hz, x_goal=x_goal)
        return seg_ok(r, ride_y)

    if not ok(k0):
        return None
    lim = int(max_s * hz)
    edges = []
    for sgn in (-1, 1):
        k = k0
        while abs(k - k0) < lim and ok(k + sgn * coarse):
            k += sgn * coarse
        while abs(k - k0) < lim and ok(k + sgn):
            k += sgn
        edges.append(k)
    lo, hi = edges
    return ((lo - 1) / hz, hi / hz)


def solve_all(lv, verbose=True):
    """Search every section and assemble the key. Returns dict with presses per section."""
    t0 = time.time()
    out = {}
    hz = 240
    # ---- cube 1
    if verbose:
        print("cube 1: search")
    g = CubeGraph(lv, start_state(), x_goal=X_SHIP1, hz=hz, verbose=verbose)
    plan, _ = g.plan()
    p1 = [((p["k"] - 0.5) / hz, (p["k"] - 0.5) / hz + TAP_S) for p in plan]
    ctx = section_contexts(lv)
    p1 = recentre(lv, p1, X_SHIP1, models=(240, 60), verbose=verbose)
    out["cube 1"] = p1
    # ---- ship 1
    if verbose:
        print("ship 1: hops")
    ev, tags = [], []
    for hop in SHIP1_HOPS:
        e = solve_hop(lv, hop, hz, verbose=verbose)
        if e is None:
            raise RuntimeError(f"hop {hop['name']} failed")
        ev += e
        tags += [hop["name"]] * len(e)
    out["ship 1"] = ev
    out["ship 1 tags"] = tags
    # ---- cube 2
    if verbose:
        print("cube 2: search")
    s2 = ctx["cube 2"][0]
    g = CubeGraph(lv, s2[240], x_goal=X_SHIP2, hz=hz, verbose=verbose)
    plan, _ = g.plan()
    p3 = [((p["k"] - 0.5) / hz, (p["k"] - 0.5) / hz + TAP_S) for p in plan]
    models = (240, 60) if survives(lv, p3, 60, X_SHIP2, s2[60])[0] else (240,)
    p3 = recentre(lv, p3, X_SHIP2, models=models, s0={240: s2[240], 60: s2[60]}, verbose=verbose)
    out["cube 2"] = p3
    out["cube 2 models"] = models
    # ---- ship 2
    if verbose:
        print("ship 2: hops")
    ev, tags = [], []
    for hop in SHIP2_HOPS:
        e = solve_hop(lv, hop, hz, verbose=verbose)
        if e is None:
            raise RuntimeError(f"hop {hop['name']} failed")
        ev += e
        tags += [hop["name"]] * len(e)
    held = ev[-1]
    sI = riding_state(int(math.ceil(HOP_I["x_start"] / UNITS_PER_S * hz)), hz, y=HOP_I["start_y"])
    # long flight with no surface to slide on: beam search over short touches, each new stretch
    # scored by how centred it is, then pick and polish by Monte-Carlo (noise per touch)
    bank_pp = NoiseBank(n=128, seed=5, per_event=False)
    fresh = NoiseBank(n=600, seed=99, per_event=False)
    cands = []
    f = 1 / 60
    for gaps, holds in (([i * f for i in range(11, 25)], [i * f for i in range(8, 16)]),
                        ([i * f for i in range(11, 31)], [i * f for i in range(8, 21)])):
        for w in (0.05, 0.15, 0.3):
            cands += hover_beam(lv, sI, held, HOP_I["x_release"][0], HOP_I["x_release"][1], HOP_I["x_end"],
                                HOP_I["y_target"], HOP_I["x_goal"], HOP_I["ride_y"], hz=hz, w_clear=w,
                                verbose=False, gaps=gaps, holds=holds, seg_clear=True)[:30]
    scored = []
    for _cl, c in cands:
        c = [tuple(e) for e in c]
        r = seg_eval(lv, sI, c, HOP_I["x_goal"], hz, bank_pp, ride_y=HOP_I["ride_y"])
        scored.append((r[1], r[2], c))
    scored.sort(key=lambda q: (-q[0], -q[1]))
    best = None
    for _p, _cl, c in scored[:3]:
        c2, _s = local_search(lv, sI, c, HOP_I["x_goal"], hz, bank_pp, t_min=sI[0] / hz,
                              t_max=(HOP_I["x_goal"] - 10) / UNITS_PER_S, ride_y=HOP_I["ride_y"],
                              lock_first_down=True)
        pf = seg_eval(lv, sI, c2, HOP_I["x_goal"], hz, fresh, ride_y=HOP_I["ride_y"])[1]
        if best is None or pf > best[0]:
            best = (pf, c2)
    if verbose:
        print(f"  hop I: {len(best[1])} touches, fresh MC (per touch) {best[0]:.3f}")
    ev = ev[:-1] + best[1]
    tags = tags[:-1] + ["H+I"] + ["I"] * (len(best[1]) - 1)
    out["ship 2"] = ev
    out["ship 2 tags"] = tags
    if verbose:
        print(f"solve_all: {time.time() - t0:.0f} s")
    return out


# --------------------------------------------------------------------------------------------
# Report: windows, notes, validation, JSON (robot clock)
# --------------------------------------------------------------------------------------------
# Times in the JSON are MODEL time (t = 0 with the cube's centre at x = 0). The rig adds its own
# clock offset: +0.025 s measured on 21 Dec 16:30 (an earlier estimate of +0.055 s from death
# readings was too large: deaths are seen a frame or two late).
ROBOT_OFFSET_S = 0.0
RIG_OFFSET_MEASURED_S = 0.025
SECTION_ORDER = ["cube 1", "ship 1", "cube 2", "ship 2"]
HOP_TEXT = {
    "A": "lift off the floor and cross the spike strip x 9435-9885, back to the floor",
    "B": "over the 2-block pillar and spikes x 10260-10400, back to the floor",
    "C": "over the 1-2-3 block steps and spikes x 10920-11310, back to the floor",
    "D": "after the hanging pillar (x 11715) climb into the end corridor and slide on its floor into the cube portal",
    "E": "from the floor into funnel 1 (x 23310-23610), slide on its floor (3 blocks up)",
    "F": "from funnel 1 over the pits into funnel 2 (x 23850-24150), slide on its floor",
    "G": "from funnel 2 onto the table top (x 24360-24450, 4 blocks up)",
    "H": "from the table up against the underside of the hanging block (x 24810-24900)",
    "H+I": "up against the underside of the hanging block (x 24810-24900), held; let go after leaving it",
    "I": "fly between the spike rows to the end corridor (x 24915-26010); last touch is the final climb",
}
GOALS = [("cube 1", X_SHIP1), ("ship 1", X_CUBE2 + 8), ("cube 2", X_SHIP2), ("ship 2", X_END)]
SECTION_X = {"cube 1": (0.0, X_SHIP1), "ship 1": (X_SHIP1, X_CUBE2 + 8), "cube 2": (X_CUBE2 + 8, X_SHIP2),
             "ship 2": (X_SHIP2, X_END)}

ASSUMPTIONS = [
    "Time base: model time, t = 0 with the cube's centre at x = 0, moving right at 311.58 units/s (30 units = 1 block). The rig adds its measured clock offset (+0.025 s on 21 Dec).",
    "t_down/t_up are the moments the game should register the touch and the release (for a jump from the ground, the take-off seen on camera); that is what the rig was calibrated on (+/-15 ms).",
    "Physics is OpenGD's PlayerObject (dt in 60 fps frames, y moves with dt*0.9, terminal fall -15; ship accelerations from updateJump: hold -1.0 x 0.4, or 0.5 when falling; release 0.8 x 0.4, or 1.2 x 0.4 while rising; limits +8 / -6.4), except the cube's jump velocity and gravity, fitted to the iPad video: 11.817841 and 1.060229 (OpenGD 11.180032 / 0.958199), i.e. air time 417 ms and peak 2.24 blocks measured like the video.",
    "Integration at 240 steps/s (GD 2.2 physics rate, same as 4 substeps per 60 fps frame); the 60 steps/s model is run as a check only. Cube windows are the intersection over 5 fitted jump variants (peak 2.17-2.32 blocks, air time 413-421 ms).",
    "Player box 30 x 30; inner box 9 x 9 (0.3 x). Hazards kill on overlap with the outer box; solids kill when the inner box overlaps them; a falling player snaps on top of a solid (tolerance 10 cube, 6 ship), a rising ship snaps under one (OpenGD collidedWithObject).",
    "Hazard hitboxes (object.json has types, not sizes; GD values): spike 6 x 12, small spike 6 x 5.6, medium spike 4 x 7.6, pit spikes 9 x 7.2, all centred. Slab 30 x 14; other blocks 30 x 30; portals 34 x 86.",
    "Ship corridor after a ship portal: floor 0, ceiling 300 (10 blocks), which matches the spike rows along y 0 and 300 in both ship parts.",
    "Cube taps last 0.12 s. A touch that starts in the air and is still held at landing makes the cube jump on touchdown (used on the slab staircases). Ship touches keep >= 0.12 s and >= 0.17 s between them (arm limits 0.10 s / 0.15 s).",
]

RISKY = [
    {"assumption": "Clock offset between the model (cube centre at x = 0 at t = 0) and the rig's start reference: +0.025 s measured on 21 Dec; every press shifts with it.",
     "check": "In a video with no input, the first-spike contact is model t 1.629 s (x 507.6): the first frame where the cube overlaps the spike's core gives the offset directly."},
    {"assumption": "Cube jump: fitted to 8 filmed jumps (air 417 ms, peak 2.24 blocks); the peak depends on the px-per-block scale (+/-3%), and jumps up onto blocks and slabs were not filmed.",
     "check": "Film the first slab staircase (model 11.9-14.1 s): the model has the cube land on slab 1 at x ~3843 and leave each slab within about 0.1 s of landing. Landing spots more than ~10 units off mean the arc still differs."},
    {"assumption": "Spike hitbox 6 x 12 at the spike's centre (the cube can graze the tip) and the player's 30 x 30 box.",
     "check": "Jump late on purpose at the first spike in steps of 10 ms past the window's late edge (1.638 s robot clock) and note where it starts dying. The model says the late edge is set by landing on the spike's hitbox; a death well before the edge means bigger hitboxes and narrower windows everywhere."},
    {"assumption": "Ship physics (hold/release accelerations, 8 / -6.4 limits) and the 10-block corridor; the ship plan rests on sliding along floors and block tops to wipe out timing errors.",
     "check": "In the first ship part (robot clock ~25.8-29.6 s the ship slides on the floor), film touch 30 (hop A): the model climbs from the floor to 6.4 blocks at x ~9530 and lands back on the floor at x ~9960. A peak off by more than ~0.5 block means the ship constants differ; the ship touches would need re-solving."},
    {"assumption": "Input timing: the game registers a touch on the next rendered frame and the rig's +/-15 ms take-off error is all the noise (60 fps on the iPad).",
     "check": "If the iPad renders at 120 fps the registration delay halves (no change needed, the key is in registration times). If take-off is seen to lag the touch by more than ~1 frame, the rig's calibration already absorbs it as long as it was measured on take-off, as on 21 Dec."},
]

MODEL_NOTES = {
    "implemented_from_OpenGD": [
        "PlayerObject::update / updateJump for cube and ship (constants, dt*0.9 for y, rising/falling branches, the 'still on the ground until vy < -2 g' rule, terminal velocity, ship accelerations and velocity limits, vy halved when entering the ship).",
        "PlayerObject::collidedWithObject for solids: snap-on-top tolerance (10 cube / 6 ship), the inner-box test against the object's height with its x moved onto the object, ship contacts under blocks; inclusive rectangle overlap as in cocos2d intersectsRect.",
        "pushButton/releaseButton: holding makes the cube jump again on every landing.",
    ],
    "simplified_or_assumed": [
        "Cube jump velocity and gravity fitted to the iPad video (air 417 ms, peak 2.24 blocks): 11.817841 / 1.060229 instead of OpenGD's 11.180032 / 0.958199; the ship keeps OpenGD's gravity (ship 1 flew 7/7 with it).",
        "Snapping puts the player's bottom exactly on the block top (OpenGD writes setPositionY(MaxY) in its own rectangle convention).",
        "Cube ground at y = 0; ship floor/ceiling 0/300 from the portal height; no mini mode, gravity flips, orbs or pads (Stereo Madness has none).",
        "Hazard, slab and portal hitbox sizes are GD values (object.json has no sizes); sensitivity in validation.hitbox_sensitivity_section1.",
        "OpenGD's checkSnapJumpToObject x-snapping and all effects are ignored; solids are handled before hazards in each step.",
        "The secret upper route at the end (coin 3) is not used.",
    ],
}


class cube_physics:
    """Temporarily set the cube's jump velocity and gravity (module globals read by run())."""

    def __init__(self, v0, g):
        self.v0, self.g = v0, g

    def __enter__(self):
        global CUBE_JUMP_VEL, CUBE_GRAVITY
        self.saved = (CUBE_JUMP_VEL, CUBE_GRAVITY)
        CUBE_JUMP_VEL, CUBE_GRAVITY = self.v0, self.g

    def __exit__(self, *a):
        global CUBE_JUMP_VEL, CUBE_GRAVITY
        CUBE_JUMP_VEL, CUBE_GRAVITY = self.saved


def variant_window(lv, presses, i, variant, x_goal, s0=None, ride_y=None):
    """variant = (physics hz, cube jump velocity, cube gravity)"""
    hz, v0, g = variant
    st = s0.get(hz) if isinstance(s0, dict) else (s0 if s0 is not None else start_state())
    with cube_physics(v0, g):
        return fast_window(lv, presses, i, hz, x_goal, "down", st, ride_y)


def recentre_variants(lv, presses, x_goal, variants, s0=None, ride_y=None, passes=4, verbose=True):
    """Gauss-Seidel: put every touch at the centre of the intersection of its windows under all
    jump-strength variants (others fixed), keeping touch lengths and the arm's 0.15 s gap."""
    pr = list(presses)
    for p in range(passes):
        moved = 0.0
        for i in range(len(pr)):
            T = pr[i][1] - pr[i][0]
            ws = [variant_window(lv, pr, i, v, x_goal, s0, ride_y) for v in variants]
            if any(w is None for w in ws):
                continue
            lo, hi = max(w[0] for w in ws), min(w[1] for w in ws)
            if hi <= lo:
                continue
            c = 0.5 * (lo + hi)
            if i > 0:
                c = max(c, pr[i - 1][1] + MIN_GAP_S)
            if i + 1 < len(pr):
                c = min(c, pr[i + 1][0] - MIN_GAP_S - T)
            moved = max(moved, abs(c - pr[i][0]))
            pr[i] = (c, c + T)
        if verbose:
            print(f"  jump-variant re-centre pass {p + 1}: largest move {moved * 1000:.1f} ms", flush=True)
        if moved < 0.002:
            break
    return pr


def to_registration(sec):
    """solve_all gives touch times planned for a 60 fps game (cube presses lead their window
    centre by FRAME_COMP_S; ship touches were tuned with that delay in the noise model).
    The rig is calibrated on registration (take-off) times, so shift everything by it."""
    out = dict(sec)
    for name in SECTION_ORDER:
        out[name] = [(a + FRAME_COMP_S, b + FRAME_COMP_S) for a, b in sec[name]]
    return out


def build_report(lv, sec, n_mc=1000, verbose=True, plots=True):
    """sec: model registration times per section (+ optional 'ship 1 tags' / 'ship 2 tags')."""
    t0 = time.time()
    ctx = section_contexts(lv)
    rows, sec_info = [], []
    for name in SECTION_ORDER:
        pr = [tuple(p) for p in sec[name]]
        s0, xg, ride = ctx[name]
        ok240, r240 = survives(lv, pr, 240, xg, s0[240])
        ok240 = ok240 and seg_ok(r240, ride)
        ok60, r60 = survives(lv, pr, 60, xg, s0[60])
        ok60 = ok60 and seg_ok(r60, ride)
        mode = "cube" if name.startswith("cube") else "ship"
        notes = jump_notes(lv, pr, 240, xg, s0=s0[240]) if mode == "cube" else None
        tags = sec.get(name + " tags")
        widths = []
        variants = {"cube 1": VARIANTS_CUBE1, "cube 2": VARIANTS_CUBE2}.get(name)
        for i, (td, tu) in enumerate(pr):
            w = fast_window(lv, pr, i, 240, xg, "down", s0[240], ride)
            w_nom = w
            wu = fast_window(lv, pr, i, 240, xg, "up", s0[240], ride)
            w60 = fast_window(lv, pr, i, 60, xg, "down", s0[60], ride) if ok60 else None
            if variants:
                ws = [variant_window(lv, pr, i, v, xg, s0, ride) for v in variants]
                if all(ws):
                    lo, hi = max(q[0] for q in ws), min(q[1] for q in ws)
                    w = (lo, hi) if hi > lo else w
            wd = (w[1] - w[0]) * 1000 if w else 0.0
            widths.append(wd)
            if mode == "cube":
                note = notes[i]
            else:
                tg = tags[i] if tags else "?"
                same = [q for q, t in enumerate(tags) if t == tg] if tags else [i]
                note = (f"ship hop {tg}: {HOP_TEXT.get(tg, '')} (touch {same.index(i) + 1} of {len(same)}, "
                        f"hold {tu - td:.3f} s)")
            R = ROBOT_OFFSET_S
            rows.append({
                "n": len(rows) + 1, "section": name, "mode": mode,
                "t_down": round(td + R, 4), "t_up": round(tu + R, 4),
                "window": [round(w[0] + R, 4), round(w[1] + R, 4)] if w else None,
                "window_ms": round(wd, 1),
                "x": round(td * UNITS_PER_S, 1),
                "note": note,
                "release_window": [round(wu[0] + R, 4), round(wu[1] + R, 4)] if wu else None,
                "risky": wd < 40.0,
                "window_nominal_240hz": [round(w_nom[0], 4), round(w_nom[1], 4)] if w_nom else None,
                "window_60hz": [round(w60[0], 4), round(w60[1], 4)] if w60 else None,
            })
        xa, xb = SECTION_X[name]
        sec_info.append({
            "name": name, "mode": mode, "x_from": round(xa, 1), "x_to": round(xb, 1),
            "t_from": round(xa / UNITS_PER_S + ROBOT_OFFSET_S, 3), "t_to": round(xb / UNITS_PER_S + ROBOT_OFFSET_S, 3),
            "presses": len(pr), "min_window_ms": round(min(widths), 1) if widths else None,
            "survives_240hz": ok240,
            "survives_60hz": True if ok60 else
            f"no: dies at x {r60.state[1]:.0f} (in 60 Hz single steps a fast fall can jump past the 'land on top' zone of a thin slab; GD 2.2 runs 240 Hz)",
            "ends_with": {"cube 1": "ship sliding on the floor by x 8400",
                          "ship 1": "ship sliding on the corridor floor into the cube portal (x 12515)",
                          "cube 2": "ship sliding on the floor by x 23110",
                          "ship 2": "level end (x 26550, past the last object)"}[name],
        })
        if verbose:
            print(f"  {name}: {len(pr)} touches, narrowest window {min(widths):.0f} ms, 240 Hz {ok240}, "
                  f"60 Hz {ok60} ({time.time() - t0:.0f} s)", flush=True)
    allp = [(r["t_down"], r["t_up"]) for r in rows]
    full = {}
    for hz in (240, 60):
        r = simulate_key(lv, allp, hz=hz, x_goal=X_END)
        full[f"{hz}hz"] = ("completes the level" if r.status == "goal"
                           else f"dies at x {r.state[1]:.0f} (model t {r.state[0] / hz:.2f} s)")
    conds = [
        ("uniform +/-15 ms per touch (the rig's measured take-off error)", dict(noise="uniform", amp=0.015)),
        ("gaussian sd 10 ms per touch", dict(noise="gauss", sigma=0.010)),
        ("gaussian sd 6 ms per touch (arm spec)", dict(noise="gauss", sigma=0.006)),
        ("uniform +/-15 ms per touch + clock offset wrong by up to +/-20 ms (same for every touch)",
         dict(noise="uniform", amp=0.015, sys_offset=0.020)),
        ("uniform +/-15 ms per touch + extra 60 fps quantisation (double counts the frame delay)",
         dict(noise="uniform", amp=0.015, frame_hz=60)),
        ("stress: uniform +/-15 ms on press and release independently", dict(noise="uniform", amp=0.015, per_touch=False)),
        ("stress: gaussian sd 10 ms on press and release independently", dict(noise="gauss", sigma=0.010, per_touch=False)),
    ]
    val = {"runs_each": n_mc, "physics_hz": 240, "noise_is_on": "registration times (model)", "conditions": []}
    for label, kw in conds:
        res = monte_carlo(lv, allp, GOALS, hz=240, n=n_mc, seed=11, **kw)
        res["label"] = label
        val["conditions"].append(res)
        if verbose:
            print(f"  MC {label}: " + ", ".join(f"{k} {v:.3f}" for k, v in res["success"].items())
                  + f" ({time.time() - t0:.0f} s)", flush=True)
    res = monte_carlo(lv, allp, GOALS, hz=60, n=n_mc, seed=11, noise="uniform", amp=0.015)
    res["label"] = "60 Hz physics model, uniform +/-15 ms per touch"
    val["conditions"].append(res)
    if verbose:
        print(f"  MC {res['label']}: {res['success']}", flush=True)
    sens = {}
    p1 = [tuple(p) for p in sec["cube 1"]]
    objs = load_gmd(LEVEL_GMD)[1]
    for sc in (0.5, 1.5, 2.0):
        r = monte_carlo(Level(objs, hazard_scale=sc), p1, [("cube 1", X_SHIP1)], hz=240, n=300,
                        noise="uniform", amp=0.015, seed=3)
        sens[f"hazard hitboxes x{sc}"] = r["success"]["cube 1"]
    for inner in (3.0, 7.5):
        r = monte_carlo(Level(objs, inner=inner), p1, [("cube 1", X_SHIP1)], hz=240, n=300,
                        noise="uniform", amp=0.015, seed=3)
        sens[f"inner box {2 * inner:g} x {2 * inner:g}"] = r["success"]["cube 1"]
    val["hitbox_sensitivity_section1"] = sens
    jv = []
    for name, VV, TT in (("cube 1", VARIANTS_CUBE1, VARIANT_TARGETS_1), ("cube 2", VARIANTS_CUBE2, VARIANT_TARGETS_2)):
        labels = [f"peak {h:.2f} blocks, air {t * 1000:.0f} ms" for t, h in TT]
        pr = [tuple(p) for p in sec[name]]
        s0, xg, ride = ctx[name]
        for (hz, v0, g), lab in list(zip(VV, labels)) + [((240, JUMP_VEL, GRAVITY), "OpenGD constants (peak 2.22, air 436 ms)")]:
            for amp in (0.015, 0.030):
                rng = random.Random(5)
                ok = 0
                with cube_physics(v0, g):
                    for _ in range(300):
                        q = []
                        for a_, b_ in pr:
                            e = rng.uniform(-amp, amp)
                            q.append((a_ + e, b_ + e))
                        r = run(lv, s0[hz], presses_to_buttons(q, hz), hz=hz, x_goal=xg)
                        ok += seg_ok(r, ride)
                jv.append({"section": name, "jump": lab, "uniform_per_touch_s": amp, "runs": 300, "success": ok / 300})
    val["jump_strength_variants"] = jv
    if verbose:
        print("  jump variants: " + "; ".join(f"{q['section']} {q['jump']} +/-{q['uniform_per_touch_s'] * 1000:.0f}ms "
                                             f"{q['success']:.2f}" for q in jv), flush=True)
    val["nominal_full_run"] = full
    if verbose:
        print(f"  sensitivity: {sens}; nominal: {full}", flush=True)
    narrow = min(rows, key=lambda r: r["window_ms"])
    narrow1 = min((r for r in rows if r["section"] == "cube 1"), key=lambda r: r["window_ms"])
    report = {
        "level": "Stereo Madness",
        "status": "full level: cube 1, ship 1, cube 2, ship 2",
        "speed_units_per_s": round(UNITS_PER_S, 4),
        "time_reference": ("MODEL time: t = 0 with the cube's centre at x = 0. t_down / t_up = when the game should "
                           "register the touch / release (the take-off for a jump from the ground). The rig adds its "
                           f"measured clock offset (+{RIG_OFFSET_MEASURED_S:.3f} s on 21 Dec)."),
        "time_offset_s": 0.0,
        "rig_offset_measured_s": RIG_OFFSET_MEASURED_S,
        "window_definition": ("window: earliest/latest t_down (whole touch moved, other presses fixed) that still "
                              "survives the section; for cube presses the intersection over the jump-strength variants "
                              "(peak 2.17-2.32 blocks in section 1, 2.17-2.29 in section 3; air 413-421 ms), window_nominal_240hz = the fitted jump alone."),
        "units": "30 units = 1 block; x = model position of the player's centre at t_down",
        "presses": rows,
        "narrowest_window_ms": narrow["window_ms"], "narrowest_window_press": narrow["n"],
        "narrowest_window_section1_ms": narrow1["window_ms"], "narrowest_window_section1_press": narrow1["n"],
        "risky_presses": [r["n"] for r in rows if r["risky"]],
        "sections": sec_info,
        "assumptions": ASSUMPTIONS,
        "assumptions_most_likely_wrong": RISKY,
        "model": MODEL_NOTES,
        "validation": val,
        "generated_by": "answer_key.py (see answer_key/README.md)",
    }
    if plots:
        make_plots(lv, sec, rows)
    if verbose:
        print(f"build_report: {time.time() - t0:.0f} s")
    return report


def make_plots(lv, sec, rows):
    ctx = section_contexts(lv)
    spec = [("cube 1", "section1.png", 0, 8000, -40, 380,
             "Stereo Madness, section 1 (cube, start to the ship portal): simulated path of the answer key"),
            ("ship 1", "section2_ship.png", 7900, 12600, -40, 330,
             "Section 2 (ship): slide on the floor between hops; dashed line = ceiling"),
            ("cube 2", "section3_cube.png", 12500, 23000, -40, 330, "Section 3 (cube, second part)"),
            ("ship 2", "section4_ship.png", 22900, 26600, -40, 330,
             "Section 4 (ship, to the end); dashed line = ceiling")]
    paths = []
    for name, fn, x0, x1, ylo, yhi, title in spec:
        pr = [tuple(p) for p in sec[name]]
        ws = [(tuple(r["window"]) if r["window"] else None) for r in rows if r["section"] == name]
        first = [r["n"] for r in rows if r["section"] == name][0]
        if name == "cube 1":
            s0 = start_state()
        elif name == "ship 1":
            s0 = simulate_key(lv, [tuple(p) for p in sec["cube 1"]], hz=240, x_goal=X_SHIP1).state
        elif name == "cube 2":
            s0 = ctx["cube 2"][0][240]
        else:
            s0 = run(lv, ctx["cube 2"][0][240], presses_to_buttons([tuple(p) for p in sec["cube 2"]], 240),
                     hz=240, x_goal=X_SHIP2).state
        paths.append(plot_section(lv, pr, ws, x0, x1, os.path.join(OUT_DIR, fn), title, hz=240,
                                  y_lo=ylo, y_hi=yhi, s0=s0, x_goal=x1, number_from=first,
                                  ship=name.startswith("ship")))
    return paths


def print_table(report, section=None):
    print(f"{'n':>3} {'section':7} {'t_down':>8} {'t_up':>8} {'x':>8} {'window (model s)':>22} {'w ms':>5}  note")
    for r in report["presses"]:
        if section and r["section"] != section:
            continue
        w = r["window"]
        ws = f"[{w[0]:.3f}, {w[1]:.3f}]" if w else "none"
        flag = " RISKY" if r["risky"] else ""
        print(f"{r['n']:>3} {r['section']:7} {r['t_down']:8.3f} {r['t_up']:8.3f} {r['x']:8.1f} {ws:>22} "
              f"{r['window_ms']:5.0f}{flag}  {r['note']}")


def key_from_report(report):
    sec = {n: [] for n in SECTION_ORDER}
    for r in report["presses"]:
        sec[r["section"]].append((r["t_down"], r["t_up"]))
    for n in ("ship 1", "ship 2"):
        sec[n + " tags"] = [r["note"].split(":")[0].replace("ship hop ", "")
                            for r in report["presses"] if r["section"] == n]
    return sec


def sanity(lv):
    out = {}
    for hz in (240, 60):
        r = run(lv, start_state(), (), hz=hz)
        rec = []
        k = int(0.5 * hz)
        run(lv, start_state(), [(k, k + int(TAP_S * hz))], hz=hz, k_max=int(1.4 * hz), rec=rec)
        apex = max(rec, key=lambda q: q[2])
        land = [q for q in rec if q[0] > k + 2 and q[3] == 0.0][0]
        out[f"{hz} Hz"] = {
            "no input: first spike contact at x": round(r.state[1], 1),
            "no input: contact at model t (s)": round(r.state[0] / hz, 3),
            "jump peak, bottom of cube (blocks)": round((apex[2] - HALF) / 30, 3),
            "jump time to peak (s)": round((apex[0] - k) / hz, 4),
            "jump air time (s)": round((land[0] - k) / hz, 4),
            "jump length (blocks)": round((land[0] - k) / hz * UNITS_PER_S / 30, 2),
        }
    s0 = riding_state(int(math.ceil(8400 / UNITS_PER_S * 240)), 240)
    rec = []
    k = s0[0] + 1
    run(lv, s0, [(k, k + int(0.5 * 240))], hz=240, k_max=k + int(0.5 * 240), rec=rec)
    out["ship: height after holding 0.5 s from the floor (blocks)"] = round((rec[-1][2] - HALF) / 30, 2)
    out["model time to ship portal 1 (s)"] = round(X_SHIP1 / UNITS_PER_S, 3)
    out["model time to the cube portal, x 12523 (s)"] = round(12523 / UNITS_PER_S, 3)
    out["model time to ship portal 2, x 22903 (s)"] = round(22903 / UNITS_PER_S, 3)
    out["model time to the last object x 26384 (s)"] = round(26384 / UNITS_PER_S, 3)
    out["rig clock = model + (s), measured 21 Dec"] = RIG_OFFSET_MEASURED_S
    t, h = measure_jump(CUBE_JUMP_VEL, CUBE_GRAVITY)
    t0, h0 = measure_jump(JUMP_VEL, GRAVITY)
    out["cube jump measured like the video (parabola fit), fitted constants"] = {
        "jump velocity": CUBE_JUMP_VEL, "gravity": CUBE_GRAVITY, "air time (s)": round(t, 4), "peak (blocks)": round(h, 3)}
    out["cube jump measured like the video, OpenGD constants"] = {
        "jump velocity": JUMP_VEL, "gravity": GRAVITY, "air time (s)": round(t0, 4), "peak (blocks)": round(h0, 3)}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["solve", "report", "validate", "plot", "table", "check"])
    ap.add_argument("--runs", type=int, default=1000, help="Monte-Carlo runs per condition")
    ap.add_argument("--section", default=None, help="table: only this section, e.g. 'cube 1'")
    a = ap.parse_args(argv)
    lv, _name, _objs = load_level()
    if a.cmd == "check":
        print(json.dumps(sanity(lv), indent=2))
        return
    if a.cmd == "solve":
        sec = to_registration(solve_all(lv))
        ctx = section_contexts(lv)
        print("cube 1: re-centre over the fitted jump variants")
        sec["cube 1"] = recentre_variants(lv, sec["cube 1"], X_FLOOR1, VARIANTS_CUBE1, s0=ctx["cube 1"][0], ride_y=HALF)
        print("cube 2: re-centre over the fitted jump variants")
        sec["cube 2"] = recentre_variants(lv, sec["cube 2"], X_FLOOR2, VARIANTS_CUBE2, s0=ctx["cube 2"][0], ride_y=HALF)
        rep = build_report(lv, sec, n_mc=a.runs)
        json.dump(rep, open(KEY_JSON, "w"), indent=1)
        print(f"wrote {KEY_JSON}")
        print_table(rep, "cube 1")
        return
    rep = json.load(open(KEY_JSON))
    sec = key_from_report(rep)
    if a.cmd == "report":
        rep2 = build_report(lv, sec, n_mc=a.runs)
        json.dump(rep2, open(KEY_JSON, "w"), indent=1)
        print(f"wrote {KEY_JSON}")
    elif a.cmd == "validate":
        allp = [(r["t_down"], r["t_up"]) for r in rep["presses"]]
        for per_touch in (True, False):
            for noise in ("uniform", "gauss"):
                res = monte_carlo(lv, allp, GOALS, n=a.runs, noise=noise, per_touch=per_touch)
                print(("per touch " if per_touch else "per edge  ") + noise, res["success"])
    elif a.cmd == "plot":
        print(make_plots(lv, sec, rep["presses"]))
    elif a.cmd == "table":
        print_table(rep, a.section)


if __name__ == "__main__":
    main()
