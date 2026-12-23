#!/usr/bin/env python3
"""Camera feedback for the ship sections: find the ship in the scene camera's straightened
picture, estimate how far it is from the key's planned path, and shift each upcoming press and
release by a few ms to bring it back.

`ShipFilter` is the filter and controller. It runs on n copies at once: the simulation
(gdship.closed_loop_mc) uses hundreds of noisy copies, autoplay.py uses one (the real ship).
`find_ship_row` / `corridor_rows` / `level_y` are the camera side.

The filter's state, per copy:
  d   how far the ship is above the planned path (level units)
  v   how fast that is changing (units/s)
  b   hold-length bias: every release registers b seconds later than commanded
  dl  camera-delay error: a frame shows the game dl seconds earlier than its time stamp says
      (seen as an apparent deviation of -v_ref * dl, so it separates from b)
Each press/release, decided shortly before it is due, moves by at most max_shift (to steer)
plus the learned -b (releases only, at most bias_max).
"""
from __future__ import annotations

import math

import numpy as np

# ---------------------------------------------------------------------------------------------
# Camera side (straightened picture, 296 x 204, as autoplay.py's MID)
# ---------------------------------------------------------------------------------------------
SHIP_COLS = (100, 118)         # the ship's front half (it stays at a fixed screen x; 22 Dec: its trail runs back
                               # through columns ~85-100, and would drag the measurement to past heights)
ROW_CEIL, ROW_FLOOR = 20.0, 188.0  # rows of y = 300 and y = 0 in ship mode, read off Dec 21 frames
                               # (blocks at y 270-300 start at row ~20, floor blocks end at ~188)


def icon_mask(bgr, icon="green"):
    import cv2
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    if icon == "green":
        return (hsv[..., 0] >= 57) & (hsv[..., 0] <= 85) & (hsv[..., 1] > 40) & (hsv[..., 2] > 80)
    if icon == "white":
        return (hsv[..., 1] < 60) & (hsv[..., 2] > 200)
    raise ValueError(icon)


def background_matches(c_mid, icon="green", frac=0.25):
    """True when the icon's colour covers much of the corridor away from the player. Jumper turns
    the background pure green at some portals (in ship 1, right at the first gravity flip): a
    green icon is then invisible, and pieces of the background would pass for it."""
    reg = c_mid[int(ROW_CEIL) + 10:int(ROW_FLOOR) - 10, 150:290]
    return float(icon_mask(reg, icon).mean()) > frac


def find_ship_row_contrast(c_mid, row_pred=None, cols=(98, 118), thr=38.0, min_area=8, max_area=320,
                           max_jump=25.0, blocked=(), margin=12.0):
    """Centre row of the player found by how much it differs from the background, for when the
    background has the icon's colour (22 Dec: on Jumper's pure-green background the green ship's
    pixels are brighter, V +30-45, and less saturated, S -40-70, than the background's; its
    trail likewise). Per column, the background is the median over the corridor's rows (the
    ship covers about 12 of 168). Block interiors (very dark) and block outlines (white) are not
    the ship and are left out. With a predicted row, the blob nearest to it; else the largest."""
    import cv2
    r0, r1 = int(ROW_CEIL) + 9, int(ROW_FLOOR) - 9        # clear of the floor and ceiling spike rows
    hsv_all = cv2.cvtColor(c_mid[r0:r1], cv2.COLOR_BGR2HSV).astype(np.float32)

    def deviation(c0, c1):
        S, V = hsv_all[:, c0:c1, 1], hsv_all[:, c0:c1, 2]
        return (np.abs(V - np.median(V, axis=0)[None, :]) + 0.7 * np.abs(S - np.median(S, axis=0)[None, :])), S, V
    dev, S, V = deviation(cols[0], cols[1])
    ref, _, _ = deviation(cols[1] + 12, cols[1] + 62)        # the same rows further right: no ship there
    dev = dev - np.median(ref, axis=1)[:, None]              # removes horizontal lines of the background
    m = (dev > thr) & (V > 110) & ~((S < 45) & (V > 215))
    m = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    n, lab, stats, cent = cv2.connectedComponentsWithStats(m, 8)
    cands = [(stats[i, cv2.CC_STAT_AREA], float(cent[i][1]) + r0) for i in range(1, n)
             if min_area <= stats[i, cv2.CC_STAT_AREA] <= max_area and stats[i, cv2.CC_STAT_HEIGHT] >= 3
             and stats[i, cv2.CC_STAT_WIDTH] < (cols[1] - cols[0])]
    # the ship is never inside a block or spike: a blob there is the block or spike itself
    cands = [(a, r) for a, r in cands
             if not any(y0 - margin <= level_y(r) <= y1 + margin for y0, y1 in blocked)]
    if not cands:
        return None
    if row_pred is None:
        return max(cands)[1]
    near = [(abs(r - row_pred), -a, r) for a, r in cands if abs(r - row_pred) <= max_jump]
    return min(near)[2] if near else None


def find_ship_row(c_mid, icon="green", row_pred=None, min_area=10, max_area=500, max_jump=25.0):
    """Centre row of the player in its columns, or None. With a predicted row, the blob nearest
    to it (within max_jump rows); else the largest blob. None while the background has the
    icon's colour."""
    import cv2
    if background_matches(c_mid, icon):
        return None
    crop = c_mid[:, SHIP_COLS[0]:SHIP_COLS[1]]
    m = icon_mask(crop, icon).astype(np.uint8)
    n, lab, stats, cent = cv2.connectedComponentsWithStats(m, 8)
    cands = [(stats[i, cv2.CC_STAT_AREA], float(cent[i][1])) for i in range(1, n)
             if min_area <= stats[i, cv2.CC_STAT_AREA] <= max_area]
    if not cands:
        return None
    if row_pred is None:
        return max(cands)[1]
    near = [(abs(r - row_pred), -a, r) for a, r in cands if abs(r - row_pred) <= max_jump]
    return min(near)[2] if near else None


def corridor_rows(c_mid, default=(ROW_CEIL, ROW_FLOOR)):
    """Rows of the ceiling's lower edge and the floor's upper edge: in ship mode both are dark
    bands (the ground is black in Jumper's ship sections). Median over columns, so spikes and
    blocks along the edges do not move them. Falls back to `default` if the bands are unclear."""
    import cv2
    g_ = cv2.cvtColor(c_mid, cv2.COLOR_BGR2GRAY).astype(float)
    prof = np.median(g_, axis=1)
    h = len(prof)
    mid = float(np.median(prof[int(0.25 * h):int(0.75 * h)]))
    dark = float(min(prof[:8].mean(), prof[-8:].mean()))
    if mid - dark < 25:
        return default
    thr = dark + 0.5 * (mid - dark)
    top = next((r for r in range(0, int(0.3 * h)) if prof[r] > thr), None)
    bot = next((r for r in range(h - 1, int(0.7 * h), -1) if prof[r] > thr), None)
    if top is None or bot is None:
        return default
    return float(top), float(bot + 1)


def level_y(row, rows=(ROW_CEIL, ROW_FLOOR)):
    """Ship-mode screen row -> level y (the corridor is y 0-300)."""
    rc, rf = rows
    return (rf - row) * 300.0 / (rf - rc)


def level_row(y, rows=(ROW_CEIL, ROW_FLOOR)):
    rc, rf = rows
    return rf - y * (rf - rc) / 300.0


# ---------------------------------------------------------------------------------------------
# Filter and controller
# ---------------------------------------------------------------------------------------------
DEFAULTS = dict(lookahead_s=0.5, max_shift_s=0.015, reset_band=25.0, min_hold_s=0.10, min_gap_s=0.15,
                meas_sd_units=2.0, process_sd_units_per_s=40.0, event_sd_s=0.012, learn_bias=True,
                # 22 Dec: on the iPad the learned offset sat at the old 30 ms limit while the ship climbed
                bias_prior_s=0.02, bias_max_s=0.045, learn_lat=True, lat_prior_s=0.02, reset_bias_at_flip=True,
                # 22 Dec on the iPad: the ship came out of the portal 30-40 units off the plan, and the
                # filter took that for a hold-length bias. Now it starts unsure of where the ship is
                # and learns only that for warmup_s; bias and delay are learned after that.
                init_sd_units=40.0, init_sd_units_per_s=150.0, warmup_s=0.0)


class ShipFilter:
    """Filter + controller for one ship section, on n copies (n = 1 for the real ship).

    yref: planned height at every physics step from step k0 (hz per second); events: the
    section's nominal touches [(t_down, t_up)] in game time; sens[j] = (press, release):
    velocity change (units/s) per second of shift; landings_t / flips_t: game times where the
    plan lands on a block (copies near the path are back on it) and where gravity flips."""

    def __init__(self, n, yref, k0, hz, events, sens, landings_t=(), flips_t=(), params=None, frozen_rows=None):
        self.frozen = None if frozen_rows is None else np.asarray(frozen_rows, dtype=bool)
        p = dict(DEFAULTS)
        p.update(params or {})
        self.p = p
        self.n, self.hz, self.k0 = n, hz, k0
        self.yref = np.asarray(yref, dtype=float)
        self.vref = np.gradient(self.yref) * hz
        self.events = np.array(events, dtype=float).reshape(-1, 2)
        self.M = len(self.events)
        self.sens = np.array(sens, dtype=float).reshape(-1, 2)
        self.landings = list(landings_t)
        self.flips = list(flips_t)
        self.cmd = np.tile(self.events[None, :, :], (n, 1, 1))      # commanded times per copy
        self.shifts = np.zeros((n, self.M, 2))
        self.decided = np.zeros((self.M, 2), dtype=bool)
        self.d = np.zeros(n)
        self.v = np.zeros(n)
        self.b = np.zeros(n)
        self.dl = np.zeros(n)
        warm = p["warmup_s"] > 0
        self.P = np.diag([p["init_sd_units"] ** 2 if warm else 25.0,
                          p["init_sd_units_per_s"] ** 2 if warm else 400.0,
                          1e-12 if (warm or not p["learn_bias"]) else p["bias_prior_s"] ** 2,
                          1e-12 if (warm or not p["learn_lat"]) else p["lat_prior_s"] ** 2])
        self.t_kf = k0 / hz
        self.t_warm_end = k0 / hz + p["warmup_s"] if warm else None
        self.applied = []          # (t, j, f) of decided events, in order

    # -- helpers --------------------------------------------------------------------------
    def i_of(self, t):
        return int(round(t * self.hz)) - self.k0

    def y_ref_at(self, t):
        i = self.i_of(t)
        if 0 <= i < len(self.yref) and not math.isnan(self.yref[i]):
            return float(self.yref[i])
        return None

    def _predict(self, t_to, st=None):
        """Advance (d, v, b, dl, P) from t_kf to t_to through decided events, flips and planned
        landings. On self, or on a copy `st` (dict) for look-ahead."""
        s = st if st is not None else {"d": self.d, "v": self.v, "b": self.b, "dl": self.dl, "P": self.P,
                                       "t": self.t_kf}
        p = self.p
        q_v = p["process_sd_units_per_s"]
        t_kf = s["t"]
        marks = [(tt, 0, jj, ff) for (tt, jj, ff) in self.applied if t_kf < tt <= t_to]
        marks += [(tt, 1, 0, 0) for tt in self.flips if t_kf < tt <= t_to]
        marks += [(tt, 2, 0, 0) for tt in self.landings if t_kf < tt <= t_to]
        marks.sort(key=lambda q: (q[0], q[1]))
        d, v, b, dl, P = s["d"], s["v"], s["b"], s["dl"], s["P"]
        for tt, kind, jj, ff in marks + [(t_to, 3, 0, 0)]:
            dtt = tt - t_kf
            if dtt > 0:
                d = d + v * dtt
                F = np.eye(4)
                F[0, 1] = dtt
                P = F @ P @ F.T + np.diag([0.0, q_v * q_v * dtt, 0.0, 0.0])
                t_kf = tt
            if kind == 0:
                kk = self.sens[jj, ff]
                v = v + kk * self.shifts[:, jj, ff]
                if ff == 1:
                    v = v + kk * b
                    F = np.eye(4)
                    F[1, 2] = kk
                    P = F @ P @ F.T
                P = P + np.diag([0.0, (kk * p["event_sd_s"]) ** 2, 0.0, 0.0])
            elif kind == 1:
                v = v * 0.5
                T = np.diag([1.0, 0.5, 1.0, 1.0])
                P = T @ P @ T.T
                if p["learn_bias"] and p["reset_bias_at_flip"]:
                    # 22 Dec on the iPad: holds acted ~20-30 ms long the right way up and ~12 ms short
                    # upside down, so the offset learned before a flip is wrong after it: learn again
                    b = np.zeros_like(b)
                    P = P.copy()
                    P[2, :] = 0.0
                    P[:, 2] = 0.0
                    P[2, 2] = p["bias_prior_s"] ** 2
            elif kind == 2:
                near = np.abs(d) < p["reset_band"]
                d = np.where(near, 0.0, d)
                v = np.where(near, 0.0, v)
                P = np.diag([4.0, 100.0, P[2, 2], P[3, 3]])
        s.update(d=d, v=v, b=b, dl=dl, P=P, t=t_kf)
        if st is None:
            self.d, self.v, self.b, self.dl, self.P, self.t_kf = d, v, b, dl, P, t_kf
        return s

    # -- measurements -----------------------------------------------------------------------
    def update(self, tf, y_meas, meas_sd=None):
        """A camera frame stamped tf (game time) saw the ship at level height y_meas (array n,
        NaN = not found), with measurement sd meas_sd (default: the parameter). Returns the
        innovation (array)."""
        i = self.i_of(tf)
        if not (0 <= i < len(self.yref)) or math.isnan(self.yref[i]):
            return None
        self._predict(tf)
        if self.t_warm_end is not None and tf >= self.t_warm_end:
            # warm-up over: from now on also learn the hold-length bias and the camera-delay error
            p = self.p
            self.P = self.P.copy()
            if p["learn_bias"]:
                self.P[2, 2] = p["bias_prior_s"] ** 2
            if p["learn_lat"]:
                self.P[3, 3] = p["lat_prior_s"] ** 2
            self.t_warm_end = None
        y_meas = np.asarray(y_meas, dtype=float).reshape(self.n)
        z = y_meas - self.yref[i]
        vr = float(self.vref[i])
        H = np.array([1.0, 0.0, 0.0, -vr])
        S = float(H @ self.P @ H) + (self.p["meas_sd_units"] if meas_sd is None else meas_sd) ** 2
        K = (self.P @ H) / S
        innov = z - (self.d - vr * self.dl)
        ok = ~np.isnan(innov)
        innov0 = np.where(ok, innov, 0.0)
        self.d = self.d + K[0] * innov0
        self.v = self.v + K[1] * innov0
        self.b = self.b + K[2] * innov0
        self.dl = self.dl + K[3] * innov0
        # 22 Dec: keep the bias within what the releases can compensate. On the iPad it reached
        # 62 ms against a 30 ms limit, and the uncompensated part drove the prediction 135 units
        # off while the camera could not see the ship.
        self.b = np.clip(self.b, -self.p["bias_max_s"], self.p["bias_max_s"])
        self.dl = np.clip(self.dl, -3.0 * self.p["lat_prior_s"], 3.0 * self.p["lat_prior_s"])
        if ok.any():
            self.P = self.P - np.outer(K, H @ self.P)
        return innov

    # -- control ------------------------------------------------------------------------------
    def assume(self, j, f, delta=0.0):
        """Record an event that went out without a decision (it was sent with shift `delta`)."""
        self.shifts[:, j, f] = delta
        self.cmd[:, j, f] = self.events[j, f] + delta
        self.decided[j, f] = True
        self.applied.append((float(self.events[j, f]), j, f))

    def decide(self, j, f, apply=True):
        """Shift (s, array n) for touch j's press (f=0) or release (f=1), to command now. With
        apply=False (a dry run) the shift is returned but the filter records the event as sent
        unshifted, which is what happens."""
        p = self.p
        n = self.n
        t_e = float(self.events[j, f])
        st = {"d": self.d.copy(), "v": self.v.copy(), "b": self.b.copy(), "dl": self.dl.copy(),
              "P": self.P.copy(), "t": self.t_kf}
        st = self._predict(t_e, st)
        de, ve = st["d"], st["v"]
        kk = self.sens[j, f]
        H = p["lookahead_s"]
        dmax = p["max_shift_s"]
        # 22 Dec (Felix: "you need to hold for it to go inside the portal"): the last touch before a
        # portal may move further (its own limits), so a ship that is too high or low still gets in
        lim = (p.get("event_limits") or {}).get(f"{j},{f}")
        lo_lim, hi_lim = (-dmax, dmax) if lim is None else (float(lim[0]), float(lim[1]))
        if abs(kk) > 1e-6:
            delta = -(de + ve * H) / (kk * H)
        else:
            delta = np.zeros(n)
        if f == 0:
            lo = np.full(n, lo_lim)
            hi = np.full(n, hi_lim)
            if j > 0:
                gap = float(lim[2]) if lim is not None and len(lim) > 2 else p["min_gap_s"]
                lo = np.maximum(lo, self.cmd[:, j - 1, 1] + gap - self.events[j, 0])
            hi = np.minimum(hi, self.events[j, 1] - p["min_hold_s"] - self.events[j, 0])
            delta = np.clip(delta, lo, np.maximum(lo, hi))
        else:
            comp = np.clip(-self.b, -p["bias_max_s"], p["bias_max_s"]) if p["learn_bias"] else 0.0
            total = np.clip(delta, lo_lim, hi_lim) + comp
            if lim is not None:
                total = np.minimum(total, hi_lim)      # never held on past the portal
            lo = self.cmd[:, j, 0] + p["min_hold_s"] - self.events[j, 1]
            nxt = (p.get("event_limits") or {}).get(f"{j + 1},0")
            gap_next = float(nxt[2]) if nxt is not None and len(nxt) > 2 else p["min_gap_s"]
            late_next = float(nxt[1]) if nxt is not None else dmax      # how much later the next press may go
            hi = ((self.events[j + 1, 0] - gap_next - self.events[j, 1] + late_next) if j + 1 < self.M
                  else np.full(n, 1.0))
            delta = np.clip(total, lo, np.maximum(lo, hi))
        delta = np.where(np.isfinite(delta), delta, 0.0)
        if self.frozen is not None:
            delta = np.where(self.frozen, 0.0, delta)
        sent = delta if apply else np.zeros(n)
        self.shifts[:, j, f] = sent
        self.cmd[:, j, f] = self.events[j, f] + sent
        self.decided[j, f] = True
        self.applied.append((t_e, j, f))
        return delta

    def state(self):
        return {"d": self.d.tolist(), "v": self.v.tolist(), "b_ms": (1000 * self.b).tolist(),
                "dl_ms": (1000 * self.dl).tolist()}
