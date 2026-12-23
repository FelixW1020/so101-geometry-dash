#!/usr/bin/env python3
"""Ship sections, many noisy copies at once (numpy), and a beam search that plans the ship's
touches for survival under the arm's timing noise.

In ship mode the player's x is the same in every copy at every step (it never stops), so the
objects that can touch it at step k are the same for all copies: one list per step, and every
copy's height, speed and gravity are arrays. `ShipSim.advance` reproduces gdsim.run exactly for
the ship (checked by `gdship.py selftest`).
"""
from __future__ import annotations

import math
import os
import random
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gdsim as g  # noqa: E402

HALF = g.HALF


class ShipSim:
    """Steps k0+1 .. k1 of a ship section. Step index i moves the player from step k0+i to
    k0+i+1 (the scalar sim's loop body with k = k0+i)."""

    def __init__(self, lv, k0, x0, k1, hz=240, phys=g.NOMINAL, floor=0.0, ceil=300.0):
        self.lv, self.hz, self.phys = lv, hz, phys
        self.k0, self.k1 = k0, k1
        self.floor, self.ceil = floor, ceil
        dt = 60.0 / hz
        self.dts = 0.9 * dt
        dx = dt * g.X_VEL * g.PLAYER_SPEED
        s = phys.ship_s
        self.g_dts = g.G_OGD * s * s * self.dts
        self.up, self.down = 8.0 * s, -6.4 * s
        self.Gf = g.G_OGD * s * getattr(phys, "ship_thr", 1.0)
        self.lift_k, self.fall_k = phys.ship_lift, phys.ship_fall
        self.lift_kf = getattr(phys, "ship_lift_flip", phys.ship_lift)
        self.inner = lv.inner
        self.xs = []
        self.rects = []
        x = x0
        for k in range(k0, k1):
            x += dx
            self.xs.append(x)
            lst = []
            for r in lv.buckets.get(int(x // 30.0), ()):
                kind, rx0, rx1, y0, y1 = r[0], r[1], r[2], r[3], r[4]
                if x + HALF < rx0 or rx1 < x - HALF:
                    continue
                ixo = (x - self.inner <= rx1 and x + self.inner >= rx0)
                lst.append((kind, y0, y1, ixo, r[8], r[5], r[6]))
            self.rects.append(lst)
        self.n = len(self.xs)

    def step_of_x(self, x):
        """First step index whose end position is >= x."""
        import bisect
        return bisect.bisect_left(self.xs, x)

    def advance(self, y, vy, flip, alive, done, i0, i1, kd=None, ku=None, hold_fn=None, rec=None):
        """Advance arrays in place from step index i0 to i1 (exclusive). Hold during step index i:
        hold_fn(i) -> bool array, or one pulse per row: kd <= i < ku (indices). Rows that touch a
        cube portal are marked done and frozen. Returns death step index per row (-1 alive)."""
        g_dts, dts, inner = self.g_dts, self.dts, self.inner
        up, down, Gf = self.up, self.down, self.Gf
        floor15, ceil15 = self.floor + HALF, self.ceil - HALF
        for i in range(i0, min(i1, self.n)):
            act = alive & ~done
            if not act.any():
                break
            act0 = act
            if hold_fn is not None:
                hold = hold_fn(i)
            elif kd is not None:
                hold = (kd <= i) & (i < ku)
            else:
                hold = np.zeros_like(alive)
            falling = np.where(flip, vy > Gf, vy < Gf)
            acc = np.where(hold, -1.0 * np.where(flip, self.lift_kf, self.lift_k), np.where(falling, 0.8, 1.2) * self.fall_k)
            boost = np.where(hold & falling, 0.5, 0.4)
            sgn = np.where(flip, -1.0, 1.0)
            nvy = vy - g_dts * sgn * acc * boost
            nvy = np.where(flip, np.clip(nvy, -up, -down), np.clip(nvy, down, up))
            ny = y + dts * nvy
            lo = ny < floor15
            ny = np.where(lo, floor15, ny)
            nvy = np.where(lo, 0.0, nvy)
            hi = ny > ceil15
            ny = np.where(hi, ceil15, ny)
            nvy = np.where(hi, 0.0, nvy)
            for (kind, y0, y1, ixo, extra, oid, ox) in self.rects[i]:
                ov = act & (ny + HALF >= y0) & (y1 >= ny - HALF)
                if not ov.any():
                    continue
                if kind == g.K_SOLID:
                    top_p = ny + HALF - 6.0
                    bot_p = ny - HALF + 6.0
                    iy0, iy1 = ny - inner, ny + inner
                    iov = (iy0 <= y1) & (iy1 >= y0)
                    c1 = ov & ((bot_p >= y1) | (top_p >= y1)) & (nvy < 0.0)
                    dead1 = c1 & iov
                    snap1 = c1 & ~iov & (ny + HALF >= (y0 + y1) * 0.5)
                    ny = np.where(snap1, y1 + HALF, ny)
                    nvy = np.where(snap1, 0.0, nvy)
                    c2 = ov & ~dead1 & ((top_p <= y0) | (bot_p <= y0)) & (nvy > 0.0)
                    dead2 = c2 & iov
                    snap2 = c2 & ~iov & (iy0 + inner - HALF <= (y0 + y1) * 0.5)
                    ny = np.where(snap2, y0 - HALF, ny)
                    nvy = np.where(snap2, 0.0, nvy)
                    aligned = c1 | c2
                    hit = np.where(aligned, iov, iov & ixo)
                    dead = ov & (dead1 | dead2 | hit)
                    alive = alive & ~dead
                    act = act & ~dead
                elif kind == g.K_HAZARD:
                    alive = alive & ~ov
                    act = act & ~ov
                elif kind == g.K_GRAV:
                    ch = ov & (flip != extra)
                    nvy = np.where(ch, nvy * 0.5, nvy)
                    flip = np.where(ov, extra, flip)
                elif kind == g.K_MODE:
                    if extra == g.CUBE:
                        done = done | ov
                        act = act & ~ov
            # rows that were active this step take the new values; finished rows stay frozen
            y = np.where(act0, ny, y)
            vy = np.where(act0, nvy, vy)
            if rec is not None:
                rec.append((i, y.copy(), vy.copy(), alive.copy(), done.copy()))
        return y, vy, flip, alive, done


class Bank:
    """Common random numbers for the timing noise of every copy (row). Row 0 is noise-free.
    Per row: a clock offset (uniform +-offset_s, same for every event), a hold-length bias
    (uniform +-bias_s, added to every release), per-event Gaussian jitter on presses and
    releases (sigma_s), and the game's frame grid (inputs act at the next frame boundary of a
    `frame_hz` grid with a random phase)."""

    def __init__(self, n=96, sigma_s=0.006, offset_s=0.010, bias_s=0.008, frame_hz=60, seed=11,
                 max_events=200):
        rng = np.random.default_rng(seed)
        self.n = n
        self.off = rng.uniform(-offset_s, offset_s, n)
        self.bias = rng.uniform(-bias_s, bias_s, n)
        self.jd = rng.normal(0, sigma_s, (n, max_events))
        self.ju = rng.normal(0, sigma_s, (n, max_events))
        self.phase = rng.uniform(0, 1.0 / frame_hz, n) if frame_hz else np.zeros(n)
        self.frame_hz = frame_hz
        self.off[0] = self.bias[0] = 0.0
        self.jd[0] = self.ju[0] = 0.0
        self.phase[0] = 0.0
        self.sigma_s, self.offset_s, self.bias_s = sigma_s, offset_s, bias_s

    def times(self, t_down, t_up, e):
        """Registered times (arrays over rows) of event e with nominal (t_down, t_up)."""
        t_down = np.asarray(t_down, dtype=float)
        t_up = np.asarray(t_up, dtype=float)
        a = t_down + self.off + self.jd[:, e]
        b = t_up + self.off + self.bias + self.ju[:, e]
        d0 = float(t_down.reshape(-1)[0])
        u0 = float(t_up.reshape(-1)[0])
        if self.frame_hz:
            # the game reads input once per frame: an input acts at the next frame boundary. The
            # rig's offset is calibrated on what the game does, so the mean delay (half a frame)
            # is already in it: only the spread around it is noise here.
            f = self.frame_hz
            a = self.phase + np.ceil((a - self.phase) * f - 1e-9) / f - 0.5 / f
            b = self.phase + np.ceil((b - self.phase) * f - 1e-9) / f - 0.5 / f
            a[0] = d0
            b[0] = u0
        b = np.maximum(b, a + 1e-3)
        return a, b

    def describe(self):
        return (f"{self.n} copies: per-event jitter sd {self.sigma_s * 1000:.0f} ms (press and release "
                f"independently), clock offset +-{self.offset_s * 1000:.0f} ms, hold-length bias "
                f"+-{self.bias_s * 1000:.0f} ms, {self.frame_hz} fps input grid")


def to_step(t, hz):
    """Time -> first physics step starting at or after it (gdsim.presses_to_buttons)."""
    return np.ceil(np.asarray(t) * hz - 1e-9).astype(np.int64)


def selftest(n_cases=6):
    """The vectorized ship sim must match gdsim.run step for step on random touch sequences."""
    import jumper_key as jk
    lv, name, objs = jk.load()
    secs = [s for s in jk.sections(lv) if s[1] == g.SHIP]
    rng = random.Random(3)
    hz = 240
    worst = 0.0
    for case in range(n_cases):
        sec = secs[case % len(secs)]
        x_start = sec[2] + 40.0
        k0 = int(math.ceil(x_start / (g.UNITS_PER_S / hz)))
        dx = (60.0 / hz) * g.X_VEL * g.PLAYER_SPEED
        x0 = k0 * dx
        y0 = rng.uniform(120, 180)
        flip0 = bool(case % 2) and sec[0] == "ship 1"
        st = (k0, x0, y0, rng.uniform(-2, 2), False, False, g.SHIP, 0.0, 300.0, flip0, False, False, ())
        # random pulses
        t = k0 / hz + 0.05
        ev = []
        while t < sec[3] / g.UNITS_PER_S:
            h = rng.uniform(0.05, 0.4)
            ev.append((t, t + h))
            t += h + rng.uniform(0.1, 0.5)
        btn = g.presses_to_buttons(ev, hz)
        rec = []
        r = g.run(lv, st, btn, hz=hz, x_goal=sec[3] + 40, rec=rec)
        sim = ShipSim(lv, k0, x0, k0 + len(rec) + 5, hz=hz)
        kd = np.array([b[0] - k0 for b in btn])
        ku = np.array([b[1] - k0 for b in btn])

        def hold_fn(i, kd=kd, ku=ku):
            return np.array([bool(np.any((kd <= i) & (i < ku)))])
        y = np.array([y0]); vy = np.array([st[3]]); fl = np.array([flip0])
        al = np.array([True]); dn = np.array([False])
        vrec = []
        sim.advance(y, vy, fl, al, dn, 0, len(rec), hold_fn=hold_fn, rec=vrec)
        n = 0
        for (k, x, ys, vys, hold, mode, flip), (i, yv, vyv, alv, dnv) in zip(rec, vrec):
            if mode != g.SHIP:
                break
            if not alv[0]:
                break
            worst = max(worst, abs(ys - yv[0]), abs(vys - vyv[0]))
            n += 1
        end_scalar = r.status
        end_vec = "dead" if not vrec[-1][3][0] else ("done" if vrec[-1][4][0] else "alive")
        print(f"  case {case}: {sec[0]}, {len(ev)} touches, scalar {end_scalar} at x {r.state[1]:.0f}; "
              f"vector {end_vec} after {len(vrec)} steps; compared {n} steps, worst diff {worst:.2e}")
        assert worst < 1e-9
        assert (end_scalar == "dead") == (end_vec == "dead"), "different outcome"
    print("selftest passed")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        selftest()


# --------------------------------------------------------------------------------------------
# Snapshot-capable batch advance: rows from one parent, one new pulse per row, each row's
# state captured at its own end step.
# --------------------------------------------------------------------------------------------
def advance_capture(sim, y, vy, flip, alive, done, i0, kd, ku, i_end):
    """Advance rows from step index i0; row r holds during kd[r] <= i < ku[r]; returns the state
    of each row at the end of step index i_end[r] - 1 (i.e. at step index i_end[r])."""
    cy, cvy, cfl, cal, cdn = y.copy(), vy.copy(), flip.copy(), alive.copy(), done.copy()
    i_max = int(i_end.max())
    rec_rows = np.zeros(len(y), dtype=bool)

    class Hold:
        pass

    def hold_fn(i):
        return (kd <= i) & (i < ku)

    # step one at a time to capture rows at their end
    yy, vv, ff, aa, dd = y, vy, flip, alive, done
    for i in range(i0, min(i_max, sim.n)):
        cap = (i_end == i) & ~rec_rows
        if cap.any():
            cy = np.where(cap, yy, cy); cvy = np.where(cap, vv, cvy); cfl = np.where(cap, ff, cfl)
            cal = np.where(cap, aa, cal); cdn = np.where(cap, dd, cdn)
            rec_rows |= cap
        if not (aa & ~dd & ~rec_rows).any():
            break
        yy, vv, ff, aa, dd = sim.advance(yy, vv, ff, aa, dd, i, i + 1, hold_fn=hold_fn)
    cap = ~rec_rows
    cy = np.where(cap, yy, cy); cvy = np.where(cap, vv, cvy); cfl = np.where(cap, ff, cfl)
    cal = np.where(cap, aa, cal); cdn = np.where(cap, dd, cdn)
    return cy, cvy, cfl, cal, cdn


def clearance_rec(lv, rec, x_from=-1e18, x_to=1e18):
    """Smallest gap along a gdsim rec: outer box vs hazards, inner box vs solids (sliding
    contact on a block is not a near miss)."""
    best = 1e9
    inner = lv.inner
    for q in rec:
        x, y = q[1], q[2]
        if x < x_from or x > x_to:
            continue
        for r in lv.buckets.get(int(x // 30.0), ()):
            kind, x0, x1, y0, y1 = r[0], r[1], r[2], r[3], r[4]
            if kind not in (g.K_SOLID, g.K_HAZARD):
                continue
            h = HALF if kind == g.K_HAZARD else inner
            if x + h < x0 or x1 < x - h:
                continue
            gap = max(y0 - (y + h), (y - h) - y1)
            if kind == g.K_SOLID and abs(gap - (HALF - inner)) < 1e-6:
                continue
            best = min(best, gap)
    return best


class Plan:
    __slots__ = ("events", "i_c", "y", "vy", "flip", "alive", "done", "score", "nominal", "clear",
                 "x", "hist")

    def __init__(self, events, i_c, arrays, score, nominal, clear, x, hist=()):
        self.events = events
        self.i_c = i_c
        self.y, self.vy, self.flip, self.alive, self.done = arrays
        self.score = score
        self.nominal = nominal       # scalar state of row 0 at i_c
        self.clear = clear
        self.x = x
        self.hist = hist


def plan_ship(lv, sim, entry, bank, e0, hz=240, beam=12, per_parent=16, screen_rows=24, t_first=None,
              gaps=None, holds=None, y_mid=150.0, verbose=True, x_end=None, time_limit=1800,
              w_spread=1.0, w_mid=0.02, t_last=None):
    """Beam search over touches for one ship section, scored on noisy copies.
    sim: ShipSim from the section's first ship step; entry: (y, vy, flip, alive, done) arrays at
    step index 0 (row 0 = noise-free); bank: noise; e0: index of the first ship event in the bank.
    Every candidate next touch (gap after the last release x hold length) is first run on
    `screen_rows` copies; the best `per_parent` per parent are run on all copies. Score = share
    of copies alive minus their spread in height and speed (a landing on a block brings the
    copies back together, so plans that land are preferred). Returns finished plans, best first:
    (survival, events, clearance)."""
    t0 = time.time()
    k0 = sim.k0
    gaps = gaps or ([0.17 + i / 30.0 for i in range(0, 22)] + [0.9 + i / 15.0 for i in range(0, 10)])
    holds = holds or [0.12 + i / 60.0 for i in range(0, 29)]
    x_end = x_end or sim.xs[-1]
    n = bank.n
    y, vy, flip, alive, done = entry
    alive0 = max(1, int(alive.sum()))
    nominal_x0 = sim.xs[0] - (sim.xs[1] - sim.xs[0])
    root = Plan([], 0, (y, vy, flip, alive, done), 1.0, None, 1e9, nominal_x0)
    parents = [root]
    finished = []
    stage = 0
    t_first = t_first if t_first is not None else (k0 / hz)
    rows_s = np.arange(min(screen_rows, n))

    def coast(p):
        i_end = np.full(n, sim.n, dtype=np.int64)
        kd = np.full(n, 10 ** 9, dtype=np.int64)
        a = advance_capture(sim, p.y, p.vy, p.flip, p.alive, p.done, p.i_c, kd, kd, i_end)
        ok = a[3] & a[4]
        return ok.sum() / alive0, bool(ok[0])

    def score_rows(al, yy, vv, frac):
        ya, va = yy[al], vv[al]
        spread = (np.std(ya) / 15.0 + np.std(va) / 1.5) if len(ya) > 1 else 0.0
        return frac - w_spread * 0.05 * spread - w_mid * abs(float(yy[0]) - y_mid) / 60.0

    def batch(p, cand, rows, e):
        m, nr = len(cand), len(rows)
        Y = np.tile(p.y[rows], m); VY = np.tile(p.vy[rows], m); FL = np.tile(p.flip[rows], m)
        AL = np.tile(p.alive[rows], m); DN = np.tile(p.done[rows], m)
        KD = np.empty(m * nr, dtype=np.int64); KU = np.empty(m * nr, dtype=np.int64)
        IE = np.empty(m * nr, dtype=np.int64)
        for j, (td, tu) in enumerate(cand):
            a, b = bank.times(td, tu, e)
            kd = to_step(a[rows], hz) - k0
            ku = to_step(b[rows], hz) - k0
            KD[j * nr:(j + 1) * nr] = kd
            KU[j * nr:(j + 1) * nr] = ku
            IE[j * nr:(j + 1) * nr] = int(to_step(b, hz).max() - k0) + 1
        return advance_capture(sim, Y, VY, FL, AL, DN, p.i_c, KD, KU, IE), IE

    while parents and time.time() - t0 < time_limit:
        stage += 1
        children = []
        for p in parents:
            surv, nom_ok = coast(p)
            if nom_ok and surv > 0:
                finished.append((surv, p.events, p.clear))
            t_rel = p.events[-1][1] if p.events else t_first - 0.17
            e = e0 + len(p.events)
            cand = []
            for gp in gaps:
                td = t_rel + gp
                if td * hz < k0 + p.i_c or (t_last is not None and td > t_last):
                    continue
                for h in holds:
                    cand.append((td, td + h))
            if not cand:
                continue
            # screening on a few copies
            res, IE = batch(p, cand, rows_s, e)
            nr = len(rows_s)
            sc = []
            for j in range(len(cand)):
                sl = slice(j * nr, (j + 1) * nr)
                al = res[3][sl]
                if not al[0]:
                    continue
                frac = al.sum() / max(1, p.alive[rows_s].sum())
                sc.append((score_rows(al, res[0][sl], res[1][sl], frac), j))
            sc.sort(key=lambda q: -q[0])
            top = [cand[j] for _, j in sc[:per_parent]]
            if not top:
                continue
            res, IE = batch(p, top, np.arange(n), e)
            for j, (td, tu) in enumerate(top):
                sl = slice(j * n, (j + 1) * n)
                al = res[3][sl]
                if not al[0]:
                    continue
                frac = al.sum() / alive0
                score = score_rows(al, res[0][sl], res[1][sl], frac)
                i_c = int(IE[j * n])
                children.append(Plan(p.events + [(td, tu)], i_c,
                                     (res[0][sl].copy(), res[1][sl].copy(), res[2][sl].copy(), al.copy(),
                                      res[4][sl].copy()),
                                     score, (float(res[0][sl][0]), float(res[1][sl][0])), 0.0,
                                     sim.xs[min(i_c, sim.n) - 1]))
        children.sort(key=lambda c: -c.score)
        seen, parents = set(), []
        for c in children:
            key = (round(c.nominal[0] / 3.0), round(c.nominal[1] * 3.0), c.i_c // 4)
            if key in seen:
                continue
            seen.add(key)
            parents.append(c)
            if len(parents) >= beam:
                break
        if verbose:
            b = parents[0] if parents else None
            fb = max(finished, key=lambda q: q[0]) if finished else None
            print(f"    stage {stage}: {len(children)} children"
                  + (f"; best x {b.x:.0f} y {b.nominal[0]:.0f} vy {b.nominal[1]:+.2f} alive {int(b.alive.sum())}/{alive0}"
                     f" spread y {np.std(b.y[b.alive]):.1f} score {b.score:.3f}" if b else "")
                  + (f"; finished {len(finished)}, best {fb[0]:.3f} ({len(fb[1])} touches)" if fb else "")
                  + f"  [{time.time() - t0:.0f} s]", flush=True)
        if parents and min(c.x for c in parents) >= x_end:
            for p in parents:
                surv, nom_ok = coast(p)
                if nom_ok:
                    finished.append((surv, p.events, p.clear))
            break
    finished.sort(key=lambda q: (-q[0], len(q[1])))
    return finished


# --------------------------------------------------------------------------------------------
# Camera feedback for the ship, simulated
# --------------------------------------------------------------------------------------------
def reference_path(sim, entry0, events, hz=240):
    """Noise-free path of the plan (one row): y and vy at the start of every step index."""
    k0 = sim.k0
    btn = [(int(math.ceil(a * hz - 1e-9)) - k0, int(math.ceil(b * hz - 1e-9)) - k0) for a, b in events]
    kd = np.array([b[0] for b in btn]); ku = np.array([b[1] for b in btn])

    def hold_fn(i):
        return np.array([bool(np.any((kd <= i) & (i < ku)))])
    y = np.array([entry0[0]]); vy = np.array([entry0[1]]); fl = np.array([entry0[2]])
    al = np.array([True]); dn = np.array([False])
    rec = []
    sim.advance(y, vy, fl, al, dn, 0, sim.n, hold_fn=hold_fn, rec=rec)
    Y = np.full(sim.n + 1, np.nan); V = np.full(sim.n + 1, np.nan); F = np.zeros(sim.n + 1, bool)
    Y[0], V[0], F[0] = entry0[0], entry0[1], entry0[2]
    flips = []
    for (i, yy, vv, aa, dd) in rec:
        Y[i + 1], V[i + 1] = yy[0], vv[0]
    return Y, V


def contact_ends(sim, Y, V):
    """Step indices where the reference path stops sliding on a block (vy == 0 away from the
    corridor's floor and ceiling): every copy close to the path has landed too, so its
    deviation is back to zero."""
    out = []
    inside = False
    for i in range(1, len(Y)):
        c = (V[i] == 0.0 and not np.isnan(Y[i]) and sim.floor + HALF + 1e-6 < Y[i] < sim.ceil - HALF - 1e-6)
        if inside and not c:
            out.append(i)
        inside = c
    return out


def flip_steps(sim, Y=None, flip0=False):
    """Step indices at which gravity actually changes: one per portal that changes it.

    22 Dec: this used to list every step the player spends inside a portal (~43 at 240 Hz), and
    the steering halved its rate estimate at each, wiping it out exactly when the ship reverses.
    With the planned path Y (level y at the start of every step index), a portal counts only once
    the ship overlaps it vertically, as in the game."""
    out = []
    fl = bool(flip0)
    for i, lst in enumerate(sim.rects):
        for (kind, y0, y1, ixo, extra, oid, ox) in lst:
            if kind != g.K_GRAV:
                continue
            if Y is not None:
                yy = Y[i + 1] if i + 1 < len(Y) else float("nan")
                if yy != yy or not (yy + HALF >= y0 and y1 >= yy - HALF):
                    continue
            if bool(extra) != fl:
                fl = bool(extra)
                out.append(i)
            break
    return out


def closed_loop_mc_v1(sim, entry, events, bank, e0, hz=240, feedback=True, L=0.24, lead=0.06, fps=30.0,
                   sigma_m=2.0, H=0.30, dmax=0.04, sig_e=0.012, seed=1, min_hold=0.10, min_gap=0.15,
                   q_v=40.0, verbose=False, contact_reset=True, reset_band=25.0, sim_true=None, lat_err=0.0,
                   bias_extra=0.0, learn_bias=True, bias_prior=0.015, bias_max=0.03, learn_lat=True,
                   lat_prior=0.02):
    """Fly `events` (nominal [(t_down, t_up)], model time) on every noisy copy, with or without
    camera feedback. Each copy's camera sees its true height every 1/fps s with sd sigma_m,
    L seconds late. A Kalman filter tracks (deviation from the plan's path, its rate); every
    press/release, decided `lead` s before it is due, is shifted by up to dmax to bring the
    predicted deviation H s after it back to zero. Returns (alive&done mask, shifts)."""
    rng = np.random.default_rng(seed)
    n = bank.n
    k0 = sim.k0
    M = len(events)
    y0, vy0, fl0, al0, dn0 = entry
    Yr, Vr = reference_path(sim, (float(y0[0]), float(vy0[0]), bool(fl0[0])), events, hz)
    nsteps = sim.n
    # sensitivity of the path to each event: velocity change (units/s) per second of shift
    sens = []
    dlt = 4.0 / hz
    for j in range(M):
        for f in (0, 1):
            ev2 = [list(e) for e in events]
            ev2[j][f] += dlt
            Y2, _ = reference_path(sim, (float(y0[0]), float(vy0[0]), bool(fl0[0])), [tuple(e) for e in ev2], hz)
            t_e = events[j][f]
            i1 = int(round((t_e + 0.10) * hz)) - k0
            i2 = int(round((t_e + 0.20) * hz)) - k0
            i1 = min(max(i1, 0), nsteps); i2 = min(max(i2, 0), nsteps)
            if np.isnan(Y2[i2]) or np.isnan(Yr[i2]) or i2 == i1:
                sens.append(0.0)
                continue
            d1 = Y2[i1] - Yr[i1]; d2 = Y2[i2] - Yr[i2]
            sens.append(((d2 - d1) / ((i2 - i1) / hz)) / dlt)
    sens = np.array(sens)       # index 2j press, 2j+1 release
    # a press should lower the path when shifted later and a release raise it (upside down: the
    # opposite); a wrong sign means the shift changes a landing, not the speed: no correction
    for j in range(M):
        up = 1.0
        for f in (0, 1):
            expect = -1.0 if f == 0 else 1.0
            if sens[2 * j + f] * expect < 0 and abs(sens[2 * j + f]) > 1e-6:
                # flipped gravity reverses the expected sign; accept either consistent pair
                pass
        if np.sign(sens[2 * j]) == np.sign(sens[2 * j + 1]):
            sens[2 * j] = sens[2 * j + 1] = 0.0
    resets = [(k0 + i) / hz for i in contact_ends(sim, Yr, Vr)] if contact_reset else []
    # per-row registered steps, filled as decisions are made
    KD = np.full((n, M), 10 ** 9, dtype=np.int64)
    KU = np.full((n, M), 10 ** 9, dtype=np.int64)
    cmd = np.array([[a, b] for a, b in events], dtype=float)
    CMD = np.tile(cmd[None, :, :], (n, 1, 1))        # commanded times per row
    shifts = np.zeros((n, M, 2))
    flips = set(flip_steps(sim))
    # camera frames
    phase = rng.uniform(0, 1.0 / fps)
    t_start = k0 / hz
    frames = []
    t = t_start + phase
    while t < (k0 + nsteps) / hz:
        frames.append(t)
        t += 1.0 / fps
    frames = np.array(frames)
    meas_noise = rng.normal(0, sigma_m, (n, len(frames)))
    # Kalman filter on (d, v, b), shared covariance; b = hold-length bias (s), every release
    # registers b later than commanded (learned from how the path drifts after releases)
    d = np.zeros(n); v = np.zeros(n); bb = np.zeros(n); dl = np.zeros(n)
    # 4th state: dl = how much older each frame is than its time stamp says (s): it shows as an
    # apparent deviation of -v_ref * dl, so it can be told apart from a hold-length bias
    P = np.diag([25.0, 400.0, (bias_prior if learn_bias else 1e-12) ** 2, (lat_prior if learn_lat else 1e-12) ** 2])
    Vref = np.gradient(Yr) * hz
    t_kf = t_start
    applied = []          # (time, j, f): corrections whose effect the filter must add when passing them
    y_hist = np.full((n, nsteps + 1), np.nan)
    y = y0.copy(); vy = vy0.copy(); fl = fl0.copy(); al = al0.copy(); dn = dn0.copy()
    y_hist[:, 0] = y
    i_cur = 0
    fr_next = 0
    decisions = sorted([(events[j][f] - lead, j, f) for j in range(M) for f in (0, 1)])

    def hold_fn(i):
        return np.any((KD <= i) & (i < KU), axis=1)

    simT = sim_true or sim

    def sim_to(i_target):
        nonlocal y, vy, fl, al, dn, i_cur
        while i_cur < min(i_target, nsteps):
            y, vy, fl, al, dn = simT.advance(y, vy, fl, al, dn, i_cur, i_cur + 1, hold_fn=hold_fn)
            i_cur += 1
            y_hist[:, i_cur] = y

    def kf_predict(t_to):
        nonlocal d, v, bb, dl, P, t_kf
        # events and flips between t_kf and t_to, in order
        marks = [(tt, ("ev", jj, ff)) for (tt, jj, ff) in applied if t_kf < tt <= t_to]
        for fi in flips:
            tt = (k0 + fi) / hz
            if t_kf < tt <= t_to:
                marks.append((tt, ("flip",)))
        for tt in resets:
            if t_kf < tt <= t_to:
                marks.append((tt, ("reset",)))
        marks.sort(key=lambda q: q[0])
        for tt, mk in marks + [(t_to, ("end",))]:
            dtt = tt - t_kf
            if dtt > 0:
                d = d + v * dtt
                Fm = np.eye(4); Fm[0, 1] = dtt
                P = Fm @ P @ Fm.T + np.diag([0.0, q_v * q_v * dtt, 0.0, 0.0])
                t_kf = tt
            if mk[0] == "ev":
                jj, ff = mk[1], mk[2]
                kk = sens[2 * jj + ff]
                v = v + kk * shifts[:, jj, ff]
                if ff == 1:
                    v = v + kk * bb
                    Fm = np.eye(4); Fm[1, 2] = kk
                    P = Fm @ P @ Fm.T
                P = P + np.diag([0.0, (kk * sig_e) ** 2, 0.0, 0.0])
            elif mk[0] == "flip":
                v = v * 0.5
                T = np.diag([1.0, 0.5, 1.0, 1.0])
                P = T @ P @ T.T
            elif mk[0] == "reset":
                near = np.abs(d) < reset_band
                d = np.where(near, 0.0, d)
                v = np.where(near, 0.0, v)
                Pb, Pl = P[2, 2], P[3, 3]
                P = np.diag([4.0, 100.0, Pb, Pl])

    for (t_dec, j, f) in decisions:
        i_dec = int(math.floor(t_dec * hz)) - k0
        sim_to(max(i_dec, 0))
        if feedback:
            # frames visible by now
            while fr_next < len(frames) and frames[fr_next] + L <= t_dec:
                tf = frames[fr_next]
                i_f = int(round(tf * hz)) - k0
                i_true = int(round((tf - lat_err) * hz)) - k0
                if 0 <= i_f <= nsteps and 0 <= i_true <= nsteps and not np.isnan(Yr[i_f]):
                    kf_predict(tf)
                    z = y_hist[:, i_true] + meas_noise[:, fr_next] - Yr[i_f]
                    Hm = np.array([1.0, 0.0, 0.0, -float(Vref[i_f])])
                    S = float(Hm @ P @ Hm) + sigma_m ** 2
                    K = (P @ Hm) / S
                    innov = z - (d - float(Vref[i_f]) * dl)
                    d = d + K[0] * innov
                    v = v + K[1] * innov
                    bb = bb + K[2] * innov
                    dl = dl + K[3] * innov
                    P = P - np.outer(K, Hm @ P)
                fr_next += 1
            # predict the deviation at the event time, then choose the shift
            t_e = events[j][f]
            saved = (d.copy(), v.copy(), bb.copy(), dl.copy(), P.copy(), t_kf)
            kf_predict(t_e)
            de, ve = d, v
            d, v, bb, dl, P, t_kf = saved
            kk = sens[2 * j + f]
            if abs(kk) > 1e-6:
                delta = -(de + ve * H) / (kk * H)
            else:
                delta = np.zeros(n)
            if f == 0:
                lo = np.full(n, -dmax)
                hi = np.full(n, dmax)
                if j > 0:
                    lo = np.maximum(lo, CMD[:, j - 1, 1] + min_gap - cmd[j, 0])
                hi = np.minimum(hi, cmd[j, 1] - min_hold - cmd[j, 0])
                delta = np.clip(delta, lo, np.maximum(lo, hi))
            else:
                # steer within +-dmax, plus (if learned) the hold-length bias on its own budget
                comp = np.clip(-bb, -bias_max, bias_max) if learn_bias else 0.0
                total = np.clip(delta, -dmax, dmax) + comp
                lo = CMD[:, j, 0] + min_hold - cmd[j, 1]
                hi = (cmd[j + 1, 0] - min_gap - cmd[j, 1] + dmax) if j + 1 < M else np.full(n, 1.0)
                delta = np.clip(total, lo, np.maximum(lo, hi))
            delta[0] = 0.0
        else:
            delta = np.zeros(n)
        shifts[:, j, f] = delta
        CMD[:, j, f] = cmd[j, f] + delta
        applied.append((events[j][f], j, f))
        # register this event for every row
        a, b = bank.times(CMD[:, j, 0], CMD[:, j, 1] + bias_extra, e0 + j)
        b[0] = CMD[0, j, 1]
        if f == 0:
            KD[:, j] = to_step(a, hz) - k0
        else:
            KU[:, j] = to_step(b, hz) - k0
    sim_to(nsteps)
    ok = al & dn
    if verbose:
        print(f"    {'feedback' if feedback else 'open loop'}: {ok.sum()}/{int(al0.sum())} reach the end; "
              f"mean |shift| {np.abs(shifts[1:]).mean() * 1000:.1f} ms, max {np.abs(shifts).max() * 1000:.0f} ms")
    return ok, shifts


# --------------------------------------------------------------------------------------------
# Reference routes for a camera-steered ship: the most clearance everywhere
# --------------------------------------------------------------------------------------------
class ClearMap:
    """Per step index: the vertical extents of every hazard and solid the ship's outer box could
    meet there (solids count with the outer box too: a route for feedback should not touch)."""

    def __init__(self, sim, cap=60.0):
        R = max([sum(1 for r in lst if r[0] in (g.K_SOLID, g.K_HAZARD)) for lst in sim.rects] + [1])
        self.Y0 = np.full((sim.n, R), 1e6)
        self.Y1 = np.full((sim.n, R), -1e6)
        for i, lst in enumerate(sim.rects):
            c = 0
            for r in lst:
                if r[0] in (g.K_SOLID, g.K_HAZARD):
                    self.Y0[i, c], self.Y1[i, c] = r[1], r[2]
                    c += 1
        self.cap = cap
        self.floor, self.ceil = sim.floor, sim.ceil

    def clearance(self, i, y):
        """Clearance of rows y at step index i (capped)."""
        y = y[:, None]
        gap = np.maximum(self.Y0[i][None, :] - (y + HALF), (y - HALF) - self.Y1[i][None, :])
        c = gap.min(axis=1)
        return np.minimum(c, self.cap)


def route_batch(sim, cm, y, vy, fl, al, dn, i0, kd, ku, i_end, ystar=None):
    """Advance rows (one pulse each) and track each row's minimum and mean clearance up to its
    own end index. Returns (state arrays at i_end, min clearance, mean clearance)."""
    n = len(y)
    mn = np.full(n, cm.cap)
    sm = np.zeros(n)
    dev = np.zeros(n)
    cnt = np.zeros(n)
    cap_rows = np.zeros(n, bool)
    cy, cvy, cfl, cal, cdn = y.copy(), vy.copy(), fl.copy(), al.copy(), dn.copy()
    i_max = int(i_end.max())

    def hold_fn(i):
        return (kd <= i) & (i < ku)
    for i in range(i0, min(i_max, sim.n)):
        cap = (i_end == i) & ~cap_rows
        if cap.any():
            cy = np.where(cap, y, cy); cvy = np.where(cap, vy, cvy); cfl = np.where(cap, fl, cfl)
            cal = np.where(cap, al, cal); cdn = np.where(cap, dn, cdn)
            cap_rows |= cap
        live = al & ~dn & ~cap_rows
        if not live.any():
            break
        y, vy, fl, al, dn = sim.advance(y, vy, fl, al, dn, i, i + 1, hold_fn=hold_fn)
        c = cm.clearance(i, y)
        upd = live & al & ~dn
        mn = np.where(upd, np.minimum(mn, c), mn)
        sm = np.where(upd, sm + c, sm)
        cnt = np.where(upd, cnt + 1, cnt)
        if ystar is not None:
            dev = np.where(upd, dev + (y - ystar[min(i + 1, sim.n - 1)]) ** 2, dev)
    cap = ~cap_rows
    cy = np.where(cap, y, cy); cvy = np.where(cap, vy, cvy); cfl = np.where(cap, fl, cfl)
    cal = np.where(cap, al, cal); cdn = np.where(cap, dn, cdn)
    if ystar is not None:
        return (cy, cvy, cfl, cal, cdn), mn, sm / np.maximum(cnt, 1), np.sqrt(dev / np.maximum(cnt, 1))
    return (cy, cvy, cfl, cal, cdn), mn, sm / np.maximum(cnt, 1)


def plan_route(sim, entry0, k_first, hz=240, beam=40, gaps=None, holds=None, x_end=None, verbose=True,
               time_limit=1200, w_mean=0.15, w_vy=0.5, t_last=None):
    """Beam search for the reference route of one ship section (noise-free): maximise the
    smallest clearance along the path, then the mean clearance. entry0 = (y, vy, flip) at step
    index 0; the first press is at or after absolute step k_first. Returns finished routes,
    best first: (min clearance, mean clearance, events)."""
    t0 = time.time()
    k0 = sim.k0
    cm = ClearMap(sim)
    gaps = gaps or ([0.17 + i / 60.0 for i in range(0, 44)] + [0.9 + i / 15.0 for i in range(0, 12)])
    holds = holds or [0.12 + i / 60.0 for i in range(0, 29)]
    x_end = x_end or sim.xs[-1]
    one = lambda v, dt=float: np.array([v], dtype=dt)
    root = dict(events=[], i_c=0, st=(one(entry0[0]), one(entry0[1]), one(entry0[2], bool), one(True, bool),
                                      one(False, bool)), mn=cm.cap, mean=cm.cap, x=sim.xs[0])
    parents = [root]
    finished = []
    stage = 0

    def coast(p):
        n1 = 1
        st = p["st"]
        r, mn, me = route_batch(sim, cm, *st, p["i_c"], np.array([10 ** 9]), np.array([10 ** 9]),
                                np.array([sim.n]))
        ok = bool(r[3][0] and r[4][0])
        return ok, min(p["mn"], float(mn[0])), float(me[0])

    while parents and time.time() - t0 < time_limit:
        stage += 1
        children = []
        for p in parents:
            ok, mn, me = coast(p)
            if ok:
                finished.append((mn, 0.5 * (p["mean"] + me), p["events"]))
            t_rel = p["events"][-1][1] if p["events"] else (k_first / hz) - 0.17
            cand = []
            for gp in gaps:
                td = t_rel + gp
                if td * hz < k0 + p["i_c"] or (t_last is not None and td > t_last):
                    continue
                for h in holds:
                    cand.append((td, td + h))
            if not cand:
                continue
            m = len(cand)
            st = tuple(np.repeat(a, m) for a in p["st"])
            kd = np.array([int(math.ceil(a * hz - 1e-9)) - k0 for a, b in cand])
            ku = np.array([int(math.ceil(b * hz - 1e-9)) - k0 for a, b in cand])
            ie = ku + int(0.06 * hz)
            r, mn, me = route_batch(sim, cm, *st, p["i_c"], kd, ku, ie)
            for j in range(m):
                if not r[3][j] or r[4][j]:
                    continue
                cmin = min(p["mn"], float(mn[j]))
                cmean = 0.5 * (p["mean"] + float(me[j])) if p["events"] else float(me[j])
                yv = float(r[1][j])
                score = cmin + w_mean * cmean - w_vy * abs(yv)
                ic = int(ie[j])
                children.append(dict(events=p["events"] + [cand[j]], i_c=ic,
                                     st=tuple(np.array([a[j]]) for a in r), mn=cmin, mean=cmean,
                                     x=sim.xs[min(ic, sim.n) - 1], score=score, y=float(r[0][j]), vy=yv))
        children.sort(key=lambda c: -c["score"])
        seen, parents = set(), []
        for c in children:
            key = (round(c["y"] / 4.0), round(c["vy"] * 2.0), c["i_c"] // 8)
            if key in seen:
                continue
            seen.add(key)
            parents.append(c)
            if len(parents) >= beam:
                break
        if verbose:
            b = parents[0] if parents else None
            fb = max(finished, key=lambda q: (q[0], q[1])) if finished else None
            print(f"    stage {stage}: {len(children)} children"
                  + (f"; best x {b['x']:.0f} y {b['y']:.0f} vy {b['vy']:+.2f} min clearance {b['mn']:.1f}"
                     if b else "")
                  + (f"; finished {len(finished)}, best min clearance {fb[0]:.1f}" if fb else "")
                  + f"  [{time.time() - t0:.0f} s]", flush=True)
        if parents and min(c["x"] for c in parents) >= x_end:
            for p in parents:
                ok, mn, me = coast(p)
                if ok:
                    finished.append((mn, 0.5 * (p["mean"] + me), p["events"]))
            break
    finished.sort(key=lambda q: (-q[0], -q[1], len(q[2])))
    return finished



def target_path(sim, cm, y_lo=20.0, y_hi=280.0, dy=2.0, every=4, slope=0.8, margin=3.0):
    """A geometric path through the section that keeps the most clearance: first the largest
    clearance B that some path keeps everywhere (with |dy/dx| <= slope), then, among paths that
    keep B - margin, the one with the largest total clearance. Returns y*(step index) (interpolated)."""
    ys = np.arange(y_lo, y_hi + 1e-9, dy)
    idx = list(range(0, sim.n, every))
    C = np.array([cm.clearance(i, ys) for i in idx])          # (len(idx), len(ys))
    dx = sim.xs[every] - sim.xs[0] if sim.n > every else 1.0
    w = max(1, int(round(slope * dx / dy)))
    from numpy.lib.stride_tricks import sliding_window_view

    def win_max(a):
        pad = np.pad(a, (w, w), constant_values=-1e9)
        return sliding_window_view(pad, 2 * w + 1).max(axis=1)

    def feasible(tau):
        ok = C[0] >= tau
        for r in range(1, len(idx)):
            ok = (win_max(ok.astype(float)) > 0) & (C[r] >= tau)
            if not ok.any():
                return False
        return True
    lo, hi = 0.0, float(C.max())
    for _ in range(30):
        mid = 0.5 * (lo + hi)
        if feasible(mid):
            lo = mid
        else:
            hi = mid
    B = lo
    tau = max(0.0, B - margin)
    # max-sum DP under the threshold, with back-pointers
    V = np.where(C[0] >= tau, C[0], -1e9)
    back = []
    for r in range(1, len(idx)):
        pad = np.pad(V, (w, w), constant_values=-1e18)
        win = sliding_window_view(pad, 2 * w + 1)
        arg = win.argmax(axis=1) - w
        best = win.max(axis=1)
        V = np.where(C[r] >= tau, best + C[r], -1e18)
        back.append(arg)
    j = int(V.argmax())
    path = [j]
    for r in range(len(idx) - 2, -1, -1):
        j = j + int(back[r][j])
        path.append(j)
    path = path[::-1]
    ystar = np.interp(np.arange(sim.n), np.array(idx), ys[np.array(path)])
    return ystar, B


def plan_route2(sim, entry0, k_first, hz=240, beam=40, gaps=None, holds=None, x_end=None, verbose=True,
                time_limit=1200, c_cap=25.0, w_mean=0.1, w_dev=0.6, w_end=0.3, w_vy=3.0, slope=0.8):
    """Like plan_route, but every partial route is also scored by how closely it follows the
    target path y* (target_path), so the search looks ahead. Returns finished routes, best
    first: (min clearance, rms deviation from y*, events)."""
    t0 = time.time()
    k0 = sim.k0
    cm = ClearMap(sim)
    ystar, B = target_path(sim, cm, slope=slope)
    vstar = np.gradient(ystar) * hz / 54.0            # target vy (game units) from dy*/dstep
    if verbose:
        print(f"    target path: keeps >= {B:.1f} units everywhere (slope <= {slope})", flush=True)
    gaps = gaps or ([0.17 + i / 60.0 for i in range(0, 44)] + [0.9 + i / 15.0 for i in range(0, 12)])
    holds = holds or [0.12 + i / 60.0 for i in range(0, 29)]
    x_end = x_end or sim.xs[-1]
    one = lambda v, dt=float: np.array([v], dtype=dt)
    root = dict(events=[], i_c=0, st=(one(entry0[0]), one(entry0[1]), one(entry0[2], bool), one(True, bool),
                                      one(False, bool)), mn=cm.cap, sdev=0.0, cnt=0, csum=0.0, x=sim.xs[0])
    parents = [root]
    finished = []
    stage = 0

    def coast(p):
        r, mn, me, dv = route_batch(sim, cm, *p["st"], p["i_c"], np.array([10 ** 9]), np.array([10 ** 9]),
                                    np.array([sim.n]), ystar=ystar)
        ok = bool(r[3][0] and r[4][0])
        return ok, min(p["mn"], float(mn[0]))

    while parents and time.time() - t0 < time_limit:
        stage += 1
        children = []
        for p in parents:
            ok, mn = coast(p)
            if ok:
                rms = math.sqrt(p["sdev"] / max(1, p["cnt"]))
                finished.append((mn, rms, p["events"]))
            t_rel = p["events"][-1][1] if p["events"] else (k_first / hz) - 0.17
            cand = []
            for gp in gaps:
                td = t_rel + gp
                if td * hz < k0 + p["i_c"]:
                    continue
                for h in holds:
                    cand.append((td, td + h))
            if not cand:
                continue
            m = len(cand)
            st = tuple(np.repeat(a, m) for a in p["st"])
            kd = np.array([int(math.ceil(a * hz - 1e-9)) - k0 for a, b in cand])
            ku = np.array([int(math.ceil(b * hz - 1e-9)) - k0 for a, b in cand])
            ie = ku + int(0.06 * hz)
            r, mn, me, dv = route_batch(sim, cm, *st, p["i_c"], kd, ku, ie, ystar=ystar)
            for j in range(m):
                if not r[3][j] or r[4][j]:
                    continue
                ic = int(ie[j])
                nseg = max(1, ic - p["i_c"])
                cmin = min(p["mn"], float(mn[j]))
                sdev = p["sdev"] + float(dv[j]) ** 2 * nseg
                cnt = p["cnt"] + nseg
                csum = p["csum"] + float(me[j]) * nseg
                ie_ = min(ic, sim.n - 1)
                yv, vv = float(r[0][j]), float(r[1][j])
                score = (min(cmin, c_cap) + w_mean * csum / cnt - w_dev * math.sqrt(sdev / cnt)
                         - w_end * abs(yv - ystar[ie_]) - w_vy * abs(vv - vstar[ie_]))
                children.append(dict(events=p["events"] + [cand[j]], i_c=ic, st=tuple(np.array([a[j]]) for a in r),
                                     mn=cmin, sdev=sdev, cnt=cnt, csum=csum, x=sim.xs[min(ic, sim.n) - 1],
                                     score=score, y=yv, vy=vv))
        children.sort(key=lambda c: -c["score"])
        seen, parents = set(), []
        for c in children:
            key = (round(c["y"] / 3.0), round(c["vy"] * 3.0), c["i_c"] // 6)
            if key in seen:
                continue
            seen.add(key)
            parents.append(c)
            if len(parents) >= beam:
                break
        if verbose:
            b = parents[0] if parents else None
            fb = max(finished, key=lambda q: (min(q[0], c_cap), -q[1])) if finished else None
            print(f"    stage {stage}: {len(children)} children"
                  + (f"; best x {b['x']:.0f} y {b['y']:.0f} (target {ystar[min(b['i_c'], sim.n - 1)]:.0f}) "
                     f"vy {b['vy']:+.2f} min clearance {b['mn']:.1f} rms dev {math.sqrt(b['sdev'] / max(1, b['cnt'])):.1f}"
                     if b else "")
                  + (f"; finished {len(finished)}, best min clearance {fb[0]:.1f}" if fb else "")
                  + f"  [{time.time() - t0:.0f} s]", flush=True)
        if parents and min(c["x"] for c in parents) >= x_end:
            for p in parents:
                ok, mn = coast(p)
                if ok:
                    finished.append((mn, math.sqrt(p["sdev"] / max(1, p["cnt"])), p["events"]))
            break
    finished.sort(key=lambda q: (-min(q[0], c_cap), q[1], len(q[2])))
    return finished



def closed_loop_mc2(sim, entry, events, bank, e0, hz=240, feedback=True, L=0.24, lead=0.06, fps=30.0,
                    sigma_m=2.0, H=0.30, dmax=0.04, sig_e=0.012, seed=1, min_hold=0.10, min_gap=0.15,
                    q_v=40.0, verbose=False, contact_reset=True, reset_band=25.0, sim_true=None, lat_err=0.0,
                    bias_extra=0.0, learn_bias=True, bias_prior=0.015, bias_max=0.03, learn_lat=True,
                    lat_prior=0.02, warmup=0.0, entry_y_sd=0.0, entry_vy_sd=0.0, blind=(), event_limits=None):
    """closed_loop_mc with the filter and controller of shipfb.ShipFilter (the code autoplay.py
    runs live), so the simulation tests exactly that code. entry_*_sd: extra scatter of each
    copy's entry height and speed (the iPad's entries were 30-40 units off the plan). blind:
    [(t0, t1)] game times when the camera cannot see the ship (a green icon on a green background)."""
    import shipfb
    rng = np.random.default_rng(seed)
    n = bank.n
    k0 = sim.k0
    M = len(events)
    y0, vy0, fl0, al0, dn0 = entry
    Yr, Vr = reference_path(sim, (float(y0[0]), float(vy0[0]), bool(fl0[0])), events, hz)
    if entry_y_sd or entry_vy_sd:
        r2 = np.random.default_rng(seed + 1000)
        y0 = y0 + np.concatenate([[0.0], r2.normal(0, entry_y_sd, n - 1)])
        vy0 = vy0 + np.concatenate([[0.0], r2.normal(0, entry_vy_sd, n - 1)])
    nsteps = sim.n
    sens = []
    dlt = 4.0 / hz
    for j in range(M):
        row = []
        for f in (0, 1):
            ev2 = [list(e) for e in events]
            ev2[j][f] += dlt
            Y2, _ = reference_path(sim, (float(y0[0]), float(vy0[0]), bool(fl0[0])), [tuple(e) for e in ev2], hz)
            t_e = events[j][f]
            i1 = min(max(int(round((t_e + 0.10) * hz)) - k0, 0), nsteps)
            i2 = min(max(int(round((t_e + 0.20) * hz)) - k0, 0), nsteps)
            if np.isnan(Y2[i2]) or np.isnan(Yr[i2]) or i2 == i1:
                row.append(0.0)
                continue
            row.append(((Y2[i2] - Yr[i2]) - (Y2[i1] - Yr[i1])) / ((i2 - i1) / hz) / dlt)
        spans_flip = any(events[j][0] < (k0 + i) / hz < events[j][1] for i in flip_steps(sim, Yr, bool(fl0[0])))
        if np.sign(row[0]) == np.sign(row[1]) and not spans_flip:
            row = [0.0, 0.0]
        sens.append(row)
    landings = [(k0 + i) / hz for i in contact_ends(sim, Yr, Vr)] if contact_reset else []
    flips = [(k0 + i) / hz for i in flip_steps(sim, Yr, bool(fl0[0]))]
    params = dict(lookahead_s=H, max_shift_s=dmax, reset_band=reset_band, min_hold_s=min_hold, min_gap_s=min_gap,
                  meas_sd_units=sigma_m, process_sd_units_per_s=q_v, event_sd_s=sig_e, learn_bias=learn_bias,
                  bias_prior_s=bias_prior, bias_max_s=bias_max, learn_lat=learn_lat, lat_prior_s=lat_prior,
                  warmup_s=warmup, event_limits=event_limits)
    frozen = np.zeros(n, bool)
    frozen[0] = True
    filt = shipfb.ShipFilter(n, Yr, k0, hz, events, sens, landings, flips, params, frozen_rows=frozen)
    KD = np.full((n, M), 10 ** 9, dtype=np.int64)
    KU = np.full((n, M), 10 ** 9, dtype=np.int64)
    phase = rng.uniform(0, 1.0 / fps)
    t_start = k0 / hz
    frames = []
    t = t_start + phase
    while t < (k0 + nsteps) / hz:
        frames.append(t)
        t += 1.0 / fps
    frames = np.array(frames)
    meas_noise = rng.normal(0, sigma_m, (n, len(frames)))
    y_hist = np.full((n, nsteps + 1), np.nan)
    y = y0.copy(); vy = vy0.copy(); fl = fl0.copy(); al = al0.copy(); dn = dn0.copy()
    y_hist[:, 0] = y
    i_cur = 0
    fr_next = 0
    decisions = sorted([(events[j][f] - lead, j, f) for j in range(M) for f in (0, 1)])
    simT = sim_true or sim

    def hold_fn(i):
        return np.any((KD <= i) & (i < KU), axis=1)

    for (t_dec, j, f) in decisions:
        i_dec = int(math.floor(t_dec * hz)) - k0
        while i_cur < min(max(i_dec, 0), nsteps):
            y, vy, fl, al, dn = simT.advance(y, vy, fl, al, dn, i_cur, i_cur + 1, hold_fn=hold_fn)
            i_cur += 1
            y_hist[:, i_cur] = y
        if feedback:
            while fr_next < len(frames) and frames[fr_next] + L <= t_dec:
                tf = frames[fr_next]
                i_f = int(round(tf * hz)) - k0
                i_true = int(round((tf - lat_err) * hz)) - k0
                if 0 <= i_f <= nsteps and 0 <= i_true <= nsteps and not np.isnan(Yr[i_f]):
                    if any(b0 <= tf - lat_err <= b1 for b0, b1 in blind):
                        filt.update(tf, np.full(n, np.nan))
                    else:
                        filt.update(tf, y_hist[:, i_true] + meas_noise[:, fr_next])
                fr_next += 1
            delta = filt.decide(j, f)
        else:
            delta = np.zeros(n)
            filt.shifts[:, j, f] = 0.0
            filt.cmd[:, j, f] = events[j][f]
        a, b = bank.times(filt.cmd[:, j, 0], filt.cmd[:, j, 1] + bias_extra, e0 + j)
        b[0] = filt.cmd[0, j, 1]
        if f == 0:
            KD[:, j] = to_step(a, hz) - k0
        else:
            KU[:, j] = to_step(b, hz) - k0
    while i_cur < nsteps:
        y, vy, fl, al, dn = simT.advance(y, vy, fl, al, dn, i_cur, i_cur + 1, hold_fn=hold_fn)
        i_cur += 1
    return al & dn, filt.shifts


# The simulation runs the same filter/controller code as the rig (shipfb.ShipFilter); the first
# version (closed_loop_mc_v1) gave identical results on 22 Dec (same survivors, same shifts).
closed_loop_mc = closed_loop_mc2
