#!/usr/bin/env python3
"""General Geometry Dash simulator for the answer keys (Jumper, and any level that uses only
cube and ship mode, gravity portals, yellow pads and yellow orbs).

It extends answer_key.py's model (OpenGD physics with the cube jump fitted to the iPad) with:
  * gravity portals (ids 10 normal, 11 upside down): the player is mirrored, vy is halved on a
    flip, an upside-down cube lands on the underside of blocks and dies if it touches the floor;
  * yellow jump pads (id 35): vy = 16 x force on contact, once per pad;
  * yellow orbs (id 36): a jump in the air, only for a press that started in the air (OpenGD's
    _queuedHold: a ground jump or a landing uses the press up; the press may start before the
    orb is reached as long as the finger is still down when the player overlaps it);
  * hitboxes from OpenGD's table (Source/LongData.cpp), not from memory.
With answer_key.py's hitbox table and a level that has none of the new objects, run() here
gives the same trajectory as answer_key.run() (checked by `gdsim.py selftest`).

Physics references (OpenGD, saved 21-22 Dec 2026): PlayerObject.cpp updateJump / ringJump /
propellPlayer / flipGravity / hitGround / collidedWithObject, PlayLayer.cpp checkCollisions.
"""
from __future__ import annotations

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import answer_key as ak  # noqa: E402  (level loader, fitted cube constants, Stereo Madness model)

X_VEL = ak.X_VEL
PLAYER_SPEED = ak.PLAYER_SPEED
G_OGD = ak.GRAVITY                 # 0.958199, OpenGD gravity (ship uses it)
JUMP_OGD = ak.JUMP_VEL             # 11.180032
HALF = ak.HALF
INNER = ak.INNER
UNITS_PER_S = ak.UNITS_PER_S
CUBE, SHIP = ak.CUBE, ak.SHIP

K_SOLID, K_HAZARD, K_MODE, K_GRAV, K_PAD, K_ORB = 0, 1, 2, 3, 4, 5
KIND_NAME = {K_SOLID: "solid", K_HAZARD: "hazard", K_MODE: "mode portal", K_GRAV: "gravity portal",
             K_PAD: "pad", K_ORB: "orb"}

# OpenGD LongData.cpp _pHitboxes: id -> {h, w, x, y}; all of these are centred (x = -w/2,
# y = -h/2). Stored here as (kind, w, h).
OBJ_OGD = {
    1: (K_SOLID, 30, 30), 2: (K_SOLID, 30, 30), 3: (K_SOLID, 30, 30), 4: (K_SOLID, 30, 30),
    6: (K_SOLID, 30, 30), 7: (K_SOLID, 30, 30),
    40: (K_SOLID, 30, 14),           # slab
    62: (K_SOLID, 30, 16), 65: (K_SOLID, 30, 16),
    8: (K_HAZARD, 6, 12),            # spike
    39: (K_HAZARD, 6, 5.6),          # small spike
    103: (K_HAZARD, 4, 7.6),         # medium spike
    9: (K_HAZARD, 9, 10.8),          # pit spikes (answer_key.py used 9 x 7.2)
    10: (K_GRAV, 25, 75),            # blue gravity portal: normal gravity
    11: (K_GRAV, 25, 75),            # yellow gravity portal: upside down
    12: (K_MODE, 34, 86),            # cube portal
    13: (K_MODE, 34, 86),            # ship portal
    35: (K_PAD, 25, 4),              # yellow jump pad
    36: (K_ORB, 36, 36),             # yellow orb
}
# answer_key.py's table (Stereo Madness), for the regression test
OBJ_AK = {oid: ({ak.K_SOLID: K_SOLID, ak.K_HAZARD: K_HAZARD, ak.K_PORTAL: K_MODE}[k], w, h)
          for oid, (k, w, h) in ak.OBJ.items()}

NAMES = dict(ak.NAMES)
NAMES.update({10: "normal-gravity portal", 11: "upside-down portal", 35: "yellow pad",
              36: "yellow orb"})


class Physics:
    """Constants that are uncertain on the iPad; one instance = one physics variant."""

    def __init__(self, cube_v=ak.CUBE_JUMP_VEL, cube_g=ak.CUBE_GRAVITY, orb_scale=1.0,
                 pad_v=None, ship_s=1.0, name="nominal", support_hs=None, ship_lift=1.0, ship_fall=1.0,
                 ship_thr=1.0, ship_lift_flip=None):
        # support_hs: the cube lands on / stands on a block only while its centre is within
        # support_hs of the block (None = the whole 30-unit box, OpenGD). 22 Dec, iPad footage:
        # the cube seemed to leave a small block early; not settled (the clock was also off), so
        # the keys are made to survive both rules.
        self.support_hs = support_hs
        # ship: multipliers on the acceleration while holding (lift) and while released (fall),
        # fitted to the iPad's recorded flights (22 Dec); 1.0 = OpenGD
        self.ship_lift = ship_lift
        self.ship_fall = ship_fall
        self.ship_thr = ship_thr          # playerIsFalling threshold for the ship, x OpenGD's gravity
        # 23 Dec: the lift while upside down, if it differs (on the iPad: full lift the right way up,
        # weaker upside down)
        self.ship_lift_flip = ship_lift if ship_lift_flip is None else ship_lift_flip
        self.cube_v = cube_v          # cube jump velocity (fitted to the iPad video)
        self.cube_g = cube_g          # cube gravity (fitted)
        self.orb_scale = orb_scale    # yellow orb: vy = cube_v * orb_scale (OpenGD: = jump)
        # yellow pad: OpenGD vy = 16. The cube's fitted jump is OpenGD's jump with its vertical
        # motion running ~5.7% faster (same peak, shorter air time); scaling the pad the same
        # way keeps its peak height (4.45 blocks) -- the nominal choice.
        self.pad_v = 16.0 * cube_v / JUMP_OGD if pad_v is None else pad_v
        # ship: vertical time scale (1.0 = OpenGD's ship, which flew Stereo Madness's ship 1 7/7)
        self.ship_s = ship_s
        self.name = name

    def __repr__(self):
        return (f"Physics({self.name}: cube {self.cube_v:.3f}/{self.cube_g:.4f}, orb x{self.orb_scale:.3f}, support {self.support_hs}, "
                f"pad {self.pad_v:.2f}, ship x{self.ship_s:.3f})")


NOMINAL = Physics()


class Level:
    """Hitbox rectangles of every object that matters, bucketed by 30-unit column.
    rect = (kind, x0, x1, y0, y1, oid, ox, oy, extra, idx); extra = mode for mode portals,
    True/False (upside down) for gravity portals; idx = index for one-shot objects (pads, orbs)."""

    def __init__(self, objs, table=None, hazard_scale=1.0, inner=INNER, orb_scale=1.0, pad_scale=1.0):
        table = OBJ_OGD if table is None else table
        self.inner = inner
        self.rects = []
        n_special = 0
        for o in objs:
            oid = int(o["1"])
            if oid not in table:
                continue
            kind, w, h = table[oid]
            rot = float(o.get("6", 0) or 0)
            scale = float(o.get("32", 1) or 1)
            if abs(round(rot / 90.0)) % 2 == 1:
                w, h = h, w
            w *= scale
            h *= scale
            if kind == K_HAZARD:
                w *= hazard_scale
                h *= hazard_scale
            elif kind == K_ORB:
                w *= orb_scale
                h *= orb_scale
            elif kind == K_PAD:
                w *= pad_scale
            ox, oy = float(o["2"]), float(o["3"])
            extra = None
            idx = -1
            if kind == K_MODE:
                extra = {12: CUBE, 13: SHIP}[oid]
            elif kind == K_GRAV:
                extra = (oid == 11)
            elif kind in (K_PAD, K_ORB):
                idx = n_special
                n_special += 1
            self.rects.append((kind, ox - w / 2, ox + w / 2, oy - h / 2, oy + h / 2, oid, ox, oy, extra, idx))
        self.rects.sort(key=lambda r: (r[1], r[3]))
        self.buckets = {}
        for r in self.rects:
            c0 = int(math.floor((r[1] - 45) / 30.0))
            c1 = int(math.floor((r[2] + 15) / 30.0))
            for c in range(c0, c1 + 1):
                self.buckets.setdefault(c, []).append(r)
        # OpenGD handles every non-hazard object in its loop and the hazards after it
        for c in self.buckets:
            self.buckets[c].sort(key=lambda r: (r[0] == K_HAZARD, r[1], r[3]))
        self.specials = [r for r in self.rects if r[0] in (K_PAD, K_ORB)]
        self.specials.sort(key=lambda r: r[9])
        self.orbs = [r for r in self.rects if r[0] == K_ORB]
        self.pads = [r for r in self.rects if r[0] == K_PAD]
        self.portals = sorted([(r[6], r[7], r[5]) for r in self.rects if r[0] in (K_MODE, K_GRAV)])
        self.end_x = max((float(o["2"]) for o in objs), default=0.0)


def load_level(path, **kw):
    name, objs = ak.load_gmd(path)
    return Level(objs, **kw), name, objs


# State at the start of a physics step:
#   (k, x, y, vy, og, rising, mode, floor, ceil, flip, queued, tring, act)
# flip: gravity upside down; queued: OpenGD _queuedHold (an unused press); tring: the player
# overlapped an orb in the previous step; act: indices of pads/orbs already used (one-shot).
def start_state(mode=CUBE):
    return (0, 0.0, HALF, 0.0, True, False, mode, 0.0, 1e9, False, False, False, ())


class Result:
    __slots__ = ("status", "state", "info")

    def __init__(self, status, state, info=None):
        self.status = status    # 'dead' | 'goal' | 'ground' | 'timeout' | 'decide'
        self.state = state
        self.info = info

    def __repr__(self):
        return f"Result({self.status}, k={self.state[0]}, x={self.state[1]:.1f}, y={self.state[2]:.1f}, info={self.info})"


def run(lv, st, buttons=(), hz=240, x_goal=None, k_max=None, stop_ground_after=None, rec=None,
        phys=NOMINAL, stop_orb_after=None, orb_lead=0):
    """Advance from state `st` (start of step st[0]).

    buttons: sorted, non-overlapping (k_down, k_up) step intervals; held for k_down <= k < k_up.
    Stops on death, x >= x_goal, k >= k_max, or (with stop_ground_after) at the start of the
    first step k >= stop_ground_after where the cube is on the ground with the button up, or
    (with stop_orb_after) at the first step k >= stop_orb_after where the cube is in the air,
    the button is up, and an unused orb is within `orb_lead` steps of x travel ('decide').
    rec: optional list; gets (k, x, y, vy, hold, mode, flip) after every step.
    """
    dt = 60.0 / hz
    dts = 0.9 * dt
    dx = dt * X_VEL * PLAYER_SPEED
    # ship: OpenGD constants with an optional vertical time scale s (accelerations x s^2,
    # velocity limits x s)
    s_ship = phys.ship_s
    g_ship = G_OGD * s_ship * s_ship
    g_dts_ship = g_ship * dts
    ship_up, ship_down = 8.0 * s_ship, -6.4 * s_ship
    G_fall_ship = G_OGD * s_ship * getattr(phys, "ship_thr", 1.0)   # playerIsFalling threshold (velocity units)
    lift_k, fall_k = phys.ship_lift, phys.ship_fall
    lift_kf = getattr(phys, "ship_lift_flip", lift_k)
    cg = phys.cube_g
    cg_dts = cg * dts
    two_g = 2.0 * cg
    v_jump = phys.cube_v
    v_orb = phys.cube_v * phys.orb_scale
    v_pad = phys.pad_v
    support_hs = phys.support_hs
    k, x, y, vy, og, rising, mode, floor, ceil, flip, queued, tring, act = st
    buckets = lv.buckets
    inner = lv.inner
    orbs = lv.orbs
    nb = len(buttons)
    bi = 0
    while bi < nb and buttons[bi][1] <= k:
        bi += 1
    prev_hold = False
    for kd, ku in buttons:
        if kd <= k - 1 < ku:
            prev_hold = True
            break
    if x_goal is None:
        x_goal = lv.end_x + 300.0          # a finished level never ends on its own
    if k_max is None:
        k_max = k + 200 * hz               # safety cap: 200 s
    lead_dx = orb_lead * dx
    while True:
        while bi < nb and buttons[bi][1] <= k:
            bi += 1
        hold = bi < nb and buttons[bi][0] <= k
        if hold and not prev_hold:
            queued = True                 # pushButton
        elif not hold and prev_hold:
            queued = False                # releaseButton
        prev_hold = hold
        if k >= k_max:
            return Result("timeout", (k, x, y, vy, og, rising, mode, floor, ceil, flip, queued, tring, act))
        if (stop_ground_after is not None and k >= stop_ground_after and og and not hold
                and mode == CUBE):
            return Result("ground", (k, x, y, vy, og, rising, mode, floor, ceil, flip, queued, tring, act))
        if (stop_orb_after is not None and k >= stop_orb_after and not og and not hold
                and mode == CUBE):
            for r in orbs:
                if r[9] in act:
                    continue
                if r[1] - HALF - lead_dx <= x <= r[2] + HALF:
                    return Result("decide", (k, x, y, vy, og, rising, mode, floor, ceil, flip, queued, tring, act))
        sgn = -1.0 if flip else 1.0
        was_standing = og and not rising
        # ---------------- PlayerObject::updateJump(dtSlow) ----------------
        if mode == CUBE:
            if hold and og:
                rising = True
                og = False
                vy = sgn * v_jump
                if not tring:
                    queued = False
            elif rising:
                vy -= sgn * cg_dts
                if (vy > cg) if flip else (vy < cg):        # playerIsFalling()
                    rising = False
                    og = False
            else:
                if flip:
                    if vy > two_g:
                        og = False
                    vy += cg_dts
                    if vy > 15.0:
                        vy = 15.0
                else:
                    if vy < -two_g:
                        og = False
                    vy -= cg_dts
                    if vy < -15.0:
                        vy = -15.0
        else:
            falling = (vy > G_fall_ship) if flip else (vy < G_fall_ship)
            if hold:
                acc = -1.0 * (lift_kf if flip else lift_k)
                boost = 0.5 if falling else 0.4
            else:
                acc = (0.8 if falling else 1.2) * fall_k
                boost = 0.4
            vy -= g_dts_ship * sgn * acc * boost
            if flip:
                if vy <= -ship_up:
                    vy = -ship_up
                if vy >= -ship_down:
                    vy = -ship_down
            else:
                if vy <= ship_down:
                    vy = ship_down
                if vy >= ship_up:
                    vy = ship_up
        # ---------------- PlayerObject::update: move ----------------
        y += dts * vy
        x += dx
        k += 1
        tring = False
        # ---------------- PlayLayer::checkCollisions ----------------
        dead = None
        if mode == CUBE:
            if y < floor + HALF:
                if flip:
                    dead = ("floor", x, 0.0)
                else:
                    y = floor + HALF
                    vy = 0.0
                    og = True
                    queued = False
        else:
            if y < floor + HALF:
                y = floor + HALF
                if not flip:
                    og = True
                    queued = False
                vy = 0.0
            if y > ceil - HALF:
                y = ceil - HALF
                if flip:
                    og = True
                    queued = False
                vy = 0.0
        if dead is None:
            for r in buckets.get(int(x // 30.0), ()):
                kind, x0, x1, y0, y1 = r[0], r[1], r[2], r[3], r[4]
                if x + HALF < x0 or x1 < x - HALF or y + HALF < y0 or y1 < y - HALF:
                    continue
                if kind == K_SOLID:
                    mod = 10.0 if mode == CUBE else 6.0
                    top_p = y + HALF - mod
                    bot_p = y - HALF + mod
                    iy0, iy1 = y - inner, y + inner
                    aligned = False
                    lands_top = (mode == SHIP) or not flip
                    lands_bottom = (mode == SHIP) or flip
                    if support_hs is not None and mode == CUBE and not (
                            x + support_hs >= x0 and x - support_hs <= x1):
                        lands_top = lands_bottom = False      # not enough of the cube over the block
                    if lands_top and (bot_p >= y1 or top_p >= y1) and vy < 0.0:
                        aligned = True
                        if iy0 <= y1 and iy1 >= y0:
                            dead = r
                            break
                        if y + HALF >= (y0 + y1) * 0.5:
                            y = y1 + HALF
                            vy = 0.0
                            og = True             # hitGround
                            queued = False
                    if lands_bottom and (top_p <= y0 or bot_p <= y0) and vy > 0.0:
                        aligned = True
                        if iy0 <= y1 and iy1 >= y0:
                            dead = r
                            break
                        if y - HALF <= (y0 + y1) * 0.5:
                            y = y0 - HALF
                            vy = 0.0
                            og = True             # hitGround
                            queued = False
                    if aligned:
                        hit = iy0 <= y1 and iy1 >= y0
                    else:
                        hit = (x - inner <= x1 and x + inner >= x0 and iy0 <= y1 and iy1 >= y0)
                    if hit:
                        dead = r
                        break
                elif kind == K_HAZARD:
                    dead = r
                    break
                elif kind == K_MODE:
                    pm = r[8]
                    if pm != mode:
                        mode = pm
                        og = False
                        if pm == SHIP:
                            vy *= 0.5
                            floor, ceil = ak.fly_bounds(r[7])
                        else:
                            floor, ceil = 0.0, 1e9
                elif kind == K_GRAV:
                    if r[8] != flip:
                        flip = r[8]
                        vy *= 0.5
                elif kind == K_PAD:
                    if r[9] not in act:
                        act = act + (r[9],)
                        rising = True
                        og = False
                        vy = (-1.0 if flip else 1.0) * v_pad
                elif kind == K_ORB:
                    if r[9] not in act:
                        tring = True
                        if queued and hold and mode == CUBE:
                            act = act + (r[9],)
                            rising = True
                            og = False
                            queued = False
                            vy = (-1.0 if flip else 1.0) * v_orb
                            tring = False
        if mode == SHIP:
            queued = False
        if rec is not None:
            rec.append((k, x, y, vy, hold, mode, flip))
        if dead is not None:
            st2 = (k, x, y, vy, og, rising, mode, floor, ceil, flip, queued, tring, act)
            if dead[0] == "floor":
                return Result("dead", st2, (0, x, 0.0))
            return Result("dead", st2, (dead[5], dead[6], dead[7]))
        if x >= x_goal:
            return Result("goal", (k, x, y, vy, og, rising, mode, floor, ceil, flip, queued, tring, act))


def presses_to_buttons(presses, hz, offset=0.0):
    return ak.presses_to_buttons(presses, hz, offset)


def simulate_key(lv, presses, hz=240, x_goal=None, rec=None, phys=NOMINAL, s0=None):
    btn = presses_to_buttons(presses, hz)
    return run(lv, s0 or start_state(), btn, hz=hz, x_goal=x_goal, rec=rec, phys=phys)


def selftest():
    """Stereo Madness, answer_key.py's own table and physics: the saved key must give the same
    trajectory step for step in both simulators."""
    import json
    lv_ak, _, objs = ak.load_level()
    lv_g = Level(objs, table=OBJ_AK)
    key = json.load(open(ak.KEY_JSON))
    presses = [(p["t_down"], p["t_up"]) for p in key["presses"]]
    for hz in (240, 60):
        rec_a, rec_g = [], []
        ra = ak.simulate_key(lv_ak, presses, hz=hz, x_goal=ak.X_END, rec=rec_a)
        rg = simulate_key(lv_g, presses, hz=hz, x_goal=ak.X_END, rec=rec_g)
        n = min(len(rec_a), len(rec_g))
        worst = 0.0
        for a, g in zip(rec_a[:n], rec_g[:n]):
            worst = max(worst, abs(a[1] - g[1]), abs(a[2] - g[2]), abs(a[3] - g[3]))
            if a[4] != g[4] or a[5] != g[5]:
                worst = 1e9
        print(f"  {hz} Hz: answer_key {ra.status} at x {ra.state[1]:.1f}, gdsim {rg.status} at x "
              f"{rg.state[1]:.1f}; {len(rec_a)} vs {len(rec_g)} steps, largest difference {worst:.2e}")
        assert ra.status == rg.status and len(rec_a) == len(rec_g) and worst < 1e-9, "mismatch"
    print("selftest passed: gdsim reproduces answer_key.run on the Stereo Madness key")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        selftest()
