"""Geometry Dash's progress (% of the level) read from the scene camera, and attempts split at deaths.

    $PY progress.py runs/play/20261221_150000          # a play session: per-frame %, attempts, summary
    $PY progress.py --video runs/rec/x_scene.mp4        # any scene recording (times from its frame rate)
    $PY progress.py --tune frame.jpg                    # set up the bar's box and colours from one picture
    $PY progress.py --tune runs/play/<stamp> --at 12.5  # ... from a session's scene.mp4 at 12.5 s
    $PY progress.py --tune runs/play/<stamp> --at 12.5 --pct 9 --at 51 --pct 47 --write
                    # ... with the % the game showed at those times: fixes both ends of the bar exactly,
                    # and saves box and colours to progress.json

With Show Progress Bar on, the game draws a thin bar centred at the top of the screen; its fill grows
from left to right (and Show Percentage prints the % to its right). The reader straightens the screen
(screen.rectify; in a recording the corners are kept current by screen.Tracker, so a nudged iPad does
not throw it off), finds the bar's rows (searching a little up and down) and its left end (the groove
against the level's background, so a sideways error costs nothing), and per column of the bar's middle
rows measures how far the colour lies from the empty groove's towards the fill's (0 = empty, 1 = fill).
The fill's end is the step that best splits that profile into a fill part and an empty part, placed to
a fraction of a column. Confidence is the product of: the two parts' levels far apart; a step explains
the profile; the fill part looks like the fill colour and the empty part like the groove's, each on its
own; the bar differs from the background below it and beside it (so a black screen, a menu, or the
iPad's black border seen through stale corners is not read as an empty bar); the left end was found.
A frame with confidence below 0.5 should be treated as unread. The percentage digits are not read: at
~8 px tall in the camera they are not reliable, and the fill gives the % to within ~1%.

Where the bar is and its colours: DEFAULT below, overridden by progress.json if present (written by
--tune --write). Box values are fractions of the straightened screen (u from the page's left edge, v
from its top). The defaults come from the game's layout (bar 210x16 of the game's 320-high units, fill
half as tall, centred 8 units below the top: ~45% of the iPad's width), not yet from footage: check them
with --tune on the first real frame (a frame with the bar partly filled, for the colours).

attempts(times, fractions, confidences) splits a session at deaths: the level restarts ~1 s after a
death and the progress drops back to ~0 (in practice mode, to the last checkpoint: practice=True).

Output of a session run (next to its scene.mp4): progress.csv (frame, time, fraction, confidence,
screen shift), attempts.json, progress.png (the trace with attempts marked), attempt_max.jpg (the bar
at each attempt's best frame, to check the reading). A session starts from the screen corners saved in
its meta.json (play.py copies them there), else rig.json's.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import screen as scr  # noqa: E402

CONFIG = HERE / "progress.json"
TUNE_OUT = HERE / "runs" / "progress_tune"

# Geometry Dash 2.2 layout, in game units (the screen is 320 units high, 1180/820*320 = 460.5 wide on
# this iPad): the bar's groove is 210 x 16 centred 8 below the top; the fill is (210 - 5) wide at 100%
# and half the groove's height. As fractions of the screen: groove u 0.272-0.728, v 0-0.05; fill
# u 0.277-0.722 (starting ~2.5 units in), v 0.0125-0.0375.
DEFAULT = {
    "bar": {"u0": 0.277, "u1": 0.722, "v0": 0.0125, "v1": 0.0375},  # the fill's full extent (0% at u0, 100% at u1)
    "search_v": 0.045,        # also look this far (fraction of the screen's height) above/below for the bar's rows
    "fill_bgr": [40, 220, 70],   # the fill's colour as the camera sees it (B, G, R); the game draws it green
    "empty_bgr": [70, 40, 25],   # the empty groove's (dark, the level's colour showing through)
    "min_contrast": 50.0,        # colours closer than this cannot be told apart
    "size": [590, 410],          # straightened screen the box refers to (any size works: box is in fractions)
}


def load_config(path: Path | str | None = None) -> dict:
    cfg = json.loads(json.dumps(DEFAULT))
    p = Path(path) if path else CONFIG
    if p.exists():
        user = json.loads(p.read_text())
        for k, v in user.items():
            if k == "bar":
                cfg["bar"].update(v)
            elif not k.startswith("_"):
                cfg[k] = v
    return cfg


# ---------------------------------------------------------------- reading one frame


@dataclass
class Reading:
    fraction: float          # 0-1, nan if no bar
    confidence: float        # 0-1
    dy: int = 0              # rows moved from the configured box to where the bar matched best
    split_x: float = float("nan")   # fill's end, in pixels of the straightened screen
    levels: tuple = (float("nan"), float("nan"))   # fill and empty levels found (1 and 0 ideally)
    parts: dict = field(default_factory=dict)
    profile: np.ndarray | None = field(default=None, repr=False)   # per-column level (0 empty .. 1 fill)
    colours: np.ndarray | None = field(default=None, repr=False)   # per-column mean BGR
    x_range: tuple = (0.0, 0.0)   # the box's ends in pixels (edge coordinates: pixel i spans i..i+1)


def _step_fit(t: np.ndarray, mid: float) -> int:
    """k columns of fill then empty: the k minimising the squared error of a two-level step with
    levels symmetric about `mid` (k = 0: all empty, k = N: all fill)."""
    c = np.concatenate([[0.0], np.cumsum(mid - t)])
    return int(np.argmin(c))


def read_progress(screen: np.ndarray, cfg: dict | None = None) -> Reading:
    """Progress from a straightened screen (screen.rectify output, page's top-left at top-left)."""
    cfg = cfg or load_config()
    H, W = screen.shape[:2]
    b = cfg["bar"]
    f_ref = np.float32(cfg["fill_bgr"])
    e_ref = np.float32(cfg["empty_bgr"])
    axis = f_ref - e_ref
    a2 = float(axis @ axis)
    if np.sqrt(a2) < cfg["min_contrast"]:
        return Reading(float("nan"), 0.0, parts={"error": "fill and empty colours too alike"})
    X0, X1 = b["u0"] * W, b["u1"] * W                      # edge coordinates: pixel i spans [i, i+1]
    cols = np.arange(int(np.ceil(X0 - 0.5)), int(np.floor(X1 - 0.5)) + 1)
    cols = cols[(cols >= 0) & (cols < W)]
    if len(cols) < 8:
        return Reading(float("nan"), 0.0, parts={"error": "bar box too small"})
    y0, y1 = b["v0"] * H, b["v1"] * H
    hgt = max(y1 - y0, 1.0)
    core0, core1 = y0 + 0.25 * hgt, y1 - 0.25 * hgt         # the fill's middle half: no outline, no blur
    span = int(round(cfg.get("search_v", 0.0) * H))
    sc = screen.astype(np.float32)
    lx0, lx1 = int(max(0, (b["u0"] - 0.06) * W)), int(max(1, (b["u0"] - 0.02) * W))   # level's background, left of the groove

    def presence(colours, r0, r1, dy):
        """Is there a bar at all? Its middle must differ from the level's background just below the
        groove (the groove is twice the fill's height, so it ends half a fill-height below the box)
        and just left of it, at the same height. A black screen, a menu, or the iPad's black border
        (when the corners are stale and the box slid off the screen) would otherwise pass for an
        empty bar."""
        s0 = int(np.floor(y1 + 0.9 * hgt + dy))
        s1 = max(s0 + 1, int(np.ceil(y1 + 1.9 * hgt + dy)))
        below = np.median(sc[s0:s1, cols], axis=0) if s1 <= H else None
        c_below = 0.0 if below is None else float(np.median(np.linalg.norm(colours - below, axis=1)))
        left = np.median(sc[r0:r1, lx0:lx1].reshape(-1, 3), axis=0) if lx1 > lx0 else None
        n_side = max(3, len(colours) // 8)                    # the bar's first columns, against the background beside them
        c_left = 0.0 if left is None else float(np.median(np.linalg.norm(colours[:n_side] - left, axis=1)))
        return c_below, c_left

    best = None
    for dy in range(-span, span + 1):
        r0 = int(np.floor(core0 + dy))
        r1 = max(r0 + 1, int(np.ceil(core1 + dy)))
        if r0 < 0 or r1 > H:
            continue
        colours = sc[r0:r1, cols].mean(axis=0)
        d = np.minimum(np.linalg.norm(colours - f_ref, axis=1), np.linalg.norm(colours - e_ref, axis=1))
        c_below, c_left = presence(colours, r0, r1, dy)
        cost = float(np.mean(d)) - 0.5 * min(min(c_below, c_left), 120.0) + 0.5 * abs(dy)
        if best is None or cost < best[0]:
            best = (cost, dy, colours, d, c_below, c_left)
    if best is None:
        return Reading(float("nan"), 0.0, parts={"error": "bar box outside the picture"})
    _, dy, colours, dist, c_below, c_left = best
    contrast = min(c_below, c_left)
    c_present = float(np.clip((contrast - 30) / 50, 0, 1))

    # Sideways: find the groove's left end (the level's background on its left) and move the box by
    # how far it is from where it was when the box was set. Stale corners, or a screen found a little
    # off, then cost nothing; without this a 5 px sideways error in the camera is ~3.5% of progress.
    r0 = int(np.floor(core0 + dy))
    r1 = max(r0 + 1, int(np.ceil(core1 + dy)))
    ref = b.get("groove_left", b["u0"] - GROOVE_LEFT_INSET)
    u_end = groove_left_end(sc, r0, r1, ref, colours)
    shift_u = 0.0
    if u_end is not None and abs(u_end - ref) <= MAX_SIDEWAYS:
        shift_u = u_end - ref
        X0, X1 = X0 + shift_u * W, X1 + shift_u * W
        cols = np.arange(int(np.ceil(X0 - 0.5)), int(np.floor(X1 - 0.5)) + 1)
        cols = cols[(cols >= 0) & (cols < W)]
        colours = sc[r0:r1, cols].mean(axis=0)
        dist = np.minimum(np.linalg.norm(colours - f_ref, axis=1), np.linalg.norm(colours - e_ref, axis=1))
    c_side = 1.0 if u_end is not None and abs(u_end - ref) <= MAX_SIDEWAYS else 0.7
    t = np.clip(((colours - e_ref) @ axis) / a2, -0.5, 1.5)
    N = len(t)

    k = _step_fit(t, 0.5)
    mid = 0.5
    M = 3  # columns either side of the step left out of the levels (the fill's end is blurred over them)

    def levels(k):
        h = float(np.median(t[:k - M])) if k - M >= 5 else float("nan")
        l_ = float(np.median(t[k + M:])) if N - k - M >= 5 else float("nan")
        return h, l_

    hi, lo = levels(k)
    if np.isfinite(hi) and np.isfinite(lo) and hi - lo > 0.3:
        # both parts well seen: split halfway between their own levels (the colours may be a little off)
        mid = 0.5 * (hi + lo)
        k = _step_fit(t, mid)
        hi, lo = levels(k)
    # the fill's end to a fraction of a column: where the profile crosses `mid`
    if k <= 0:
        split = X0
    elif k >= N:
        split = X1
    else:
        split = cols[k] + 0.0  # boundary between column k-1 and k (edge coordinates)
        for j in range(max(0, k - 3), min(N - 1, k + 2)):
            if t[j] >= mid > t[j + 1]:
                split = cols[j] + 0.5 + (t[j] - mid) / (t[j] - t[j + 1])
                break
    fraction = float(np.clip((split - X0) / (X1 - X0), 0.0, 1.0))

    # confidence: the two parts' levels must be far apart (or, with one part, clearly fill or empty),
    # and a step must explain the profile (columns next to the step left out)
    near = np.abs(np.arange(N) - k) < M
    if np.isfinite(hi) and np.isfinite(lo):
        c_sep = float(np.clip((hi - lo - 0.25) / 0.35, 0, 1))
        model = np.where(np.arange(N) < k, hi, lo)
    else:  # one part only, or a short one: the long part must be clearly fill or clearly empty
        long_fill = k >= N - k
        part = t[:max(k - M, 1)] if long_fill else t[min(k + M, N - 1):]
        level = float(np.median(part))
        target = 1.0 if long_fill else 0.0
        c_sep = float(np.clip(1 - (abs(level - target) - 0.25) / 0.3, 0, 1))
        hi, lo = (level, lo) if long_fill else (hi, level)
        model = np.where(np.arange(N) < k, 1.0 if not long_fill else level, level if not long_fill else 0.0)
    resid = float(np.sqrt(np.mean((t[~near] - model[~near]) ** 2))) if (~near).any() else 1.0
    c_fit = float(np.clip(1 - (resid - 0.12) / 0.25, 0, 1))
    # colours: the fill part must look like the fill and the empty part like the groove, each on its
    # own (a white page's edge seen through stale corners makes a bright/dark step too, but neither
    # part has the right colour)
    na = np.sqrt(a2)
    parts_d = []
    if k - M >= 3:
        parts_d.append(float(np.median(np.linalg.norm(colours[:k - M] - f_ref, axis=1))) / na)
    if N - k - M >= 3:
        parts_d.append(float(np.median(np.linalg.norm(colours[k + M:] - e_ref, axis=1))) / na)
    q = max(parts_d) if parts_d else float(np.median(dist)) / na
    c_match = float(np.clip(1 - (q - 0.35) / 0.4, 0, 1))
    conf = c_sep * c_fit * c_match * c_present * c_side
    return Reading(fraction, conf, dy=dy, split_x=float(split), levels=(hi, lo),
                   parts={"separation": round(c_sep, 3), "fit": round(c_fit, 3), "match": round(c_match, 3),
                          "present": round(c_present, 3), "sideways": round(c_side, 3), "resid": round(resid, 3),
                          "colour_dist": round(q, 3), "bar_vs_below": round(c_below, 1), "bar_vs_left": round(c_left, 1),
                          "shift_u": round(shift_u, 4), "groove_left": None if u_end is None else round(u_end, 4)},
                   profile=t, colours=colours, x_range=(X0, X1))


GROOVE_LEFT_INSET = 0.0075   # default: the groove's left end (as groove_left_end measures it) sits this far left of u0
MAX_SIDEWAYS = 0.03          # largest sideways correction trusted (fraction of the screen's width, ~10 camera px)


def groove_left_end(sc: np.ndarray, r0: int, r1: int, ref: float, bar: np.ndarray) -> float | None:
    """Where the bar begins, scanning the rows r0:r1 rightwards from the level's background left of
    it: the first place the colour is half-way from the background to the bar (median over all its
    columns `bar`, fill and empty alike, both far from the background, so the place does not move as
    the fill grows). In screen-width fractions; None when the background there is not plain or the
    bar does not stand out from it."""
    H, W = sc.shape[:2]
    xa, xb = int(np.floor((ref - 0.05) * W)), int(np.ceil((ref + 0.035) * W))
    if xa < 0 or xb > W or r1 <= r0:
        return None
    seg = sc[r0:r1, xa:xb].mean(axis=0)
    nb = int(0.025 * W)                                       # background: the first 2.5% of the screen's width
    bg = np.median(seg[:nb], axis=0)
    if np.median(np.linalg.norm(seg[:nb] - bg, axis=1)) > 25:  # not plain (something else beside the bar)
        return None
    d = np.linalg.norm(seg - bg, axis=1)
    level = float(np.median(np.linalg.norm(bar - bg, axis=1)))
    if level < 40:
        return None
    half = 0.5 * level
    above = np.nonzero(d[nb:] > half)[0]
    if not len(above):
        return None
    j = nb + int(above[0])
    x = j + 0.5 if j == 0 else (j - 1) + 0.5 + (half - d[j - 1]) / max(d[j] - d[j - 1], 1e-6)
    return float((xa + x) / W)


def read_frame(frame_hd: np.ndarray, corners_hd, cfg: dict | None = None) -> Reading:
    """Progress from a 1280x720 scene picture, given the screen's corners."""
    cfg = cfg or load_config()
    return read_progress(scr.rectify(frame_hd, corners_hd, tuple(cfg["size"])), cfg)


# ---------------------------------------------------------------- attempts


def _rolling_median(t: np.ndarray, f: np.ndarray, window_s: float) -> np.ndarray:
    if window_s <= 0 or len(f) < 3:
        return f.copy()
    lo = np.searchsorted(t, t - window_s / 2, side="left")
    hi = np.searchsorted(t, t + window_s / 2, side="right")
    return np.array([np.median(f[a:b]) for a, b in zip(lo, hi)])


def attempts(times, fractions, confidences=None, *, min_conf: float = 0.5, smooth_s: float = 0.3,
             min_drop: float = 0.01, reset_max: float = 0.03, hold_s: float = 0.4,
             practice: bool = False, practice_drop: float = 0.03, min_company: int = 3) -> list[dict]:
    """Split a progress trace into attempts. A death is the progress falling back (to <= `reset_max`
    in normal mode, the level restarting at 0%; by >= `practice_drop` anywhere with practice=True)
    by at least `min_drop` below the attempt's best, and staying down for `hold_s` (median over that
    time). Frames with confidence < `min_conf` or no reading are left out (occlusions), and so are
    confident readings with fewer than `min_company` confident readings (themselves included) within
    0.5 s either side (a stray frame off the game); a centred median over `smooth_s` removes single
    bad readings.

    Each attempt: start and end (times of its first and last frames), max (best fraction, smoothed),
    death_t (when it first reached that best: the game froze there), ended ("death", "complete" when
    it reached 100%, "end of recording"), started_mid (the first attempt began above `reset_max`)."""
    t = np.asarray(times, float)
    f = np.asarray(fractions, float)
    ok = np.isfinite(t) & np.isfinite(f)
    if confidences is not None:
        ok &= np.asarray(confidences, float) >= min_conf
    t, f = t[ok], np.clip(f[ok], 0.0, 1.0)
    if not len(t):
        return []
    order = np.argsort(t, kind="stable")
    t, f = t[order], f[order]
    if min_company > 1:
        company = np.searchsorted(t, t + 0.5, side="right") - np.searchsorted(t, t - 0.5, side="left")
        t, f = t[company >= min_company], f[company >= min_company]
        if not len(t):
            return []
    fs = _rolling_median(t, f, smooth_s)

    bounds, i0, peak = [], 0, fs[0]
    for i in range(1, len(t)):
        drop = peak - fs[i]
        dead = drop >= (max(min_drop, practice_drop) if practice else min_drop) and (practice or fs[i] <= reset_max)
        if dead:
            j = int(np.searchsorted(t, t[i] + hold_s, side="right"))
            if np.median(fs[i:max(j, i + 1)]) <= peak - min_drop:
                bounds.append((i0, i - 1))
                i0, peak = i, fs[i]
                continue
        peak = max(peak, fs[i])
    bounds.append((i0, len(t) - 1))

    out = []
    for n, (a, b) in enumerate(bounds):
        seg = fs[a:b + 1]
        m = float(seg.max())
        k = a + int(np.argmax(seg >= m - 0.002))
        last = n == len(bounds) - 1
        out.append({"n": n + 1, "start": round(float(t[a]), 3), "end": round(float(t[b]), 3),
                    "max": round(m, 4), "max_pct": round(100 * m, 1), "death_t": round(float(t[k]), 3),
                    "frames": int(b - a + 1),
                    "ended": "complete" if m >= 0.995 else ("end of recording" if last else "death"),
                    "restart_to": None if last else round(float(fs[b + 1]), 4),
                    "started_mid": bool(n == 0 and fs[a] > reset_max)})
    return out


def summarise(att: list[dict], t0: float = 0.0) -> str:
    """One line: attempts, deaths, best / median / mean %. Times shown from `t0`."""
    if not att:
        return "no attempts (no confident progress readings)"
    mx = [a["max_pct"] for a in att]
    best = max(att, key=lambda a: a["max"])
    deaths = sum(a["ended"] == "death" for a in att)
    return (f"{len(att)} attempts ({deaths} deaths): best {max(mx):.1f}% (attempt {best['n']}, "
            f"{best['start'] - t0:.1f}-{best['end'] - t0:.1f} s), median {np.median(mx):.1f}%, mean {np.mean(mx):.1f}%")


# ---------------------------------------------------------------- tuning


def suggest_bar(screen: np.ndarray) -> dict | None:
    """Look for the bar near the top middle of a straightened screen: the rows and columns that differ
    from the level's background (each column's median over the top band). Returns the groove's box,
    the fill box inside it (GD: fill half the groove's height, ends ~1.2% of its width in), and the
    colours left and right of the strongest colour step along it (fill and empty if partly filled)."""
    H, W = screen.shape[:2]
    band = screen[: int(0.14 * H)].astype(np.float32)
    bg = np.median(band, axis=0)                                   # per column
    D = np.linalg.norm(band - bg[None], axis=2)
    fg = D > 40
    mid = slice(int(0.35 * W), int(0.65 * W))
    rows = fg[:, mid].mean(axis=1)
    on = rows > 0.6
    if not on.any():
        return None
    # the longest run of bar rows
    runs, start = [], None
    for y, v in enumerate(list(on) + [False]):
        if v and start is None:
            start = y
        elif not v and start is not None:
            runs.append((start, y))
            start = None
    ya, yb = max(runs, key=lambda r: r[1] - r[0])
    cols = fg[ya:yb].mean(axis=0) > 0.5
    c = W // 2
    if not cols[c]:
        near = np.nonzero(cols)[0]
        if not len(near):
            return None
        c = int(near[np.argmin(abs(near - c))])
    xa = c
    while xa > 0 and cols[xa - 1]:
        xa -= 1
    xb = c
    while xb < W - 1 and cols[xb + 1]:
        xb += 1
    xb += 1
    gw, gh = xb - xa, yb - ya
    fill = {"u0": round((xa + 0.012 * gw) / W, 4), "u1": round((xb - 0.012 * gw) / W, 4),
            "v0": round((ya + 0.25 * gh) / H, 4), "v1": round((yb - 0.25 * gh) / H, 4)}
    r0, r1 = int(ya + 0.35 * gh), max(int(ya + 0.35 * gh) + 1, int(np.ceil(yb - 0.35 * gh)))
    prof = screen[r0:r1, int(fill["u0"] * W):int(fill["u1"] * W)].astype(np.float32).mean(axis=0)
    out = {"groove": {"u0": round(xa / W, 4), "u1": round(xb / W, 4), "v0": round(ya / H, 4), "v1": round(yb / H, 4)},
           "bar": fill}
    if len(prof) >= 10:
        # strongest two-part split of the colours along the bar
        n = len(prof)
        cs = np.cumsum(np.vstack([np.zeros(3), prof]), axis=0)
        cs2 = np.cumsum(np.concatenate([[0.0], (prof ** 2).sum(1)]))
        best, kbest = None, None
        for k in range(3, n - 2):
            sse = (cs2[k] - (cs[k] ** 2).sum() / k) + (cs2[n] - cs2[k] - ((cs[n] - cs[k]) ** 2).sum() / (n - k))
            if best is None or sse < best:
                best, kbest = sse, k
        left, right = np.median(prof[:kbest], axis=0), np.median(prof[kbest:], axis=0)
        total = (cs2[n] - (cs[n] ** 2).sum() / n)
        out["split_fraction"] = round(kbest / n, 4)
        out["split_strength"] = round(float(1 - best / max(total, 1e-6)), 3)  # share of the colour variance explained
        out["left_bgr"] = [int(round(v)) for v in left]
        out["right_bgr"] = [int(round(v)) for v in right]
        # where read_progress's sideways check sees the bar begin in this frame: its reference from now on
        gl = groove_left_end(screen.astype(np.float32), r0, r1, fill["u0"] - GROOVE_LEFT_INSET, prof)
        if gl is not None:
            fill["groove_left"] = round(gl, 4)
    return out


def _tune_frame(source: str, at: float | None, frame_no: int | None) -> tuple[np.ndarray, str]:
    p = Path(source)
    if p.is_dir():
        p = p / "scene.mp4"
    if p.suffix.lower() in (".mp4", ".mov", ".avi", ".mkv"):
        cap = cv2.VideoCapture(str(p))
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        i = frame_no if frame_no is not None else int(round((at or 0.0) * fps))
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, fr = cap.read()
        cap.release()
        if not ok:
            sys.exit(f"no frame {i} in {p}")
        return fr, f"{p.parent.name}_{p.stem}_f{i}"
    img = cv2.imread(str(p))
    if img is None:
        sys.exit(f"cannot read {p}")
    return img, p.stem


def _ruler(img: np.ndarray, zoom: float, v_max: float, H_full: int) -> np.ndarray:
    """Ticks every 0.01 of the screen's width (labels every 0.05) and every 0.01 of its height."""
    out = img.copy()
    h, w = out.shape[:2]
    for k in range(0, 101):
        x = int(round(k / 100 * (w - 1)))
        big = k % 5 == 0
        cv2.line(out, (x, 0), (x, 8 if big else 4), (255, 255, 255), 1)
        if big and k % 10 == 0:
            cv2.putText(out, f"{k / 100:.1f}", (x + 2, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (255, 255, 255), 1, cv2.LINE_AA)
    for k in range(0, int(v_max * 100) + 1):
        y = int(round(k / 100 * H_full * zoom))
        if y < h:
            cv2.line(out, (0, y), (6, y), (255, 255, 255), 1)
            cv2.putText(out, f"{k / 100:.2f}", (8, y + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.3, (255, 255, 255), 1, cv2.LINE_AA)
    return out


def _box(img, b, W, H, colour, zoom=1.0, thick=1):
    p0 = (int(round(b["u0"] * W * zoom)), int(round(b["v0"] * H * zoom)))
    p1 = (int(round(b["u1"] * W * zoom)) - 1, int(round(b["v1"] * H * zoom)) - 1)
    cv2.rectangle(img, p0, p1, colour, thick)


def profile_plot(r: Reading, width: int = 900, height: int = 260, title: str = "") -> np.ndarray:
    """The per-column level along the bar (0 = empty colour, 1 = fill colour), the fitted step and
    the colour strip underneath."""
    img = np.full((height, width, 3), 30, np.uint8)
    if r.profile is None:
        return scr._label(img, [title, "no profile"])
    t = r.profile
    n = len(t)
    top, bot = 30, height - 60

    def Y(v):
        return int(round(bot - (np.clip(v, -0.5, 1.5) + 0.5) / 2.0 * (bot - top)))

    for v, col in ((0, (90, 90, 90)), (1, (90, 90, 90)), (0.5, (60, 60, 60))):
        cv2.line(img, (0, Y(v)), (width - 1, Y(v)), col, 1)
    xs = np.linspace(0, width - 1, n)
    pts = np.stack([xs, [Y(v) for v in t]], 1).astype(np.int32)
    cv2.polylines(img, [pts], False, (0, 255, 255), 1, cv2.LINE_AA)
    X0, X1 = r.x_range
    if np.isfinite(r.fraction):
        xs_split = int(round(r.fraction * (width - 1)))
        cv2.line(img, (xs_split, top), (xs_split, bot), (0, 0, 255), 1)
    if r.colours is not None:
        strip = np.clip(r.colours, 0, 255).astype(np.uint8)[None].repeat(30, 0)
        img[height - 45:height - 15] = cv2.resize(strip, (width, 30), interpolation=cv2.INTER_NEAREST)
    lv = ", ".join("nan" if not np.isfinite(v) else f"{v:.2f}" for v in r.levels)
    return scr._label(img, [title, f"fraction {r.fraction:.3f}  confidence {r.confidence:.2f}  levels {lv}  "
                                   f"rows moved {r.dy}  {r.parts}"[:140]], 0.45)


def _straighten(frame: np.ndarray, corners: str, cfg: dict, say: bool = True) -> np.ndarray:
    """A 1280x720 scene picture straightened (with the lit screen's corners when found), or a picture
    that is already a straightened screen, as is."""
    if frame.shape[:2] != (720, 1280):
        if say:
            print(f"Using the picture as the straightened screen ({frame.shape[1]}x{frame.shape[0]})")
        return frame
    C = scr.load_corners() if corners == "rig" else scr.parse_corners(corners)
    found = scr.find_bright_screen(frame, C)
    if say:
        print(f"Screen: {found.summary()}" + ("; using the found corners" if found.ok and found.confidence >= 0.6 else ""))
    if found.ok and found.confidence >= 0.6:
        C = found.corners_hd
    return scr.rectify(frame, C, tuple(cfg["size"]))


def tune(source: str, ats: list | None, frames: list | None, corners: str, write: bool, cfg_path: str | None,
         pcts: list | None = None) -> None:
    """Pictures and numbers to set the bar's box and colours (see the module's help), from the first
    frame given. `pcts`: the percentage the game shows in each frame given (--at/--frame repeated, in
    the same order). One pair fixes where 100% ends (u1) from where the fill ends; two or more fix
    both ends of the bar (u0 and u1) by a straight-line fit of fill end against %, which does not
    depend on the groove's blurred outline."""
    picks = [("at", a) for a in (ats or [])] + [("frame", f) for f in (frames or [])] or [("at", None)]
    cfg = load_config(cfg_path)
    frame, stem = _tune_frame(source, picks[0][1] if picks[0][0] == "at" else None,
                              picks[0][1] if picks[0][0] == "frame" else None)
    screen = _straighten(frame, corners, cfg)
    H, W = screen.shape[:2]
    r = read_progress(screen, cfg)
    sug = suggest_bar(screen)
    TUNE_OUT.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%H%M%S")

    full = scr._grid(screen, 0.05, (0, 160, 255))
    _box(full, cfg["bar"], W, H, (0, 255, 255))
    if sug:
        _box(full, sug["groove"], W, H, (255, 0, 255))
        _box(full, sug["bar"], W, H, (255, 255, 0))
    full = scr._label(full, ["grid every 0.05; yellow: configured fill box; magenta/cyan: suggested groove/fill"], 0.4)
    p1 = TUNE_OUT / f"{stamp}_{stem}_screen.png"
    cv2.imwrite(str(p1), full)

    zoom = 3
    vmax = 0.12
    band = cv2.resize(screen[: int(np.ceil(vmax * H))], None, fx=zoom, fy=zoom, interpolation=cv2.INTER_NEAREST)
    _box(band, cfg["bar"], W, H, (0, 255, 255), zoom)
    if sug:
        _box(band, sug["groove"], W, H, (255, 0, 255), zoom)
        _box(band, sug["bar"], W, H, (255, 255, 0), zoom)
    band = _ruler(band, zoom, vmax, H)
    p2 = TUNE_OUT / f"{stamp}_{stem}_band.png"
    cv2.imwrite(str(p2), band)

    plots = [profile_plot(r, title="configured box")]
    cfg2, r2 = None, None
    if sug:
        cfg2 = json.loads(json.dumps(cfg))
        cfg2["bar"] = dict(sug["bar"])
        if sug.get("split_strength", 0) > 0.6 and 0.05 < sug.get("split_fraction", 0) < 0.95:
            cfg2["fill_bgr"], cfg2["empty_bgr"] = sug["left_bgr"], sug["right_bgr"]
        r2 = read_progress(screen, cfg2)
        plots.append(profile_plot(r2, title="suggested box and colours"))
    p3 = TUNE_OUT / f"{stamp}_{stem}_profile.png"
    cv2.imwrite(str(p3), np.vstack(plots))

    print(f"Configured box {cfg['bar']}: fraction {r.fraction:.3f}, confidence {r.confidence:.2f} {r.parts}")
    if sug:
        print(f"Suggested: groove {sug['groove']}, fill box {sug['bar']}: fraction {r2.fraction:.3f}, "
              f"confidence {r2.confidence:.2f}")
        if "left_bgr" in sug:
            print(f"  strongest colour step along it at {sug['split_fraction']:.3f} (explains {sug['split_strength']:.0%} "
                  f"of the colour variation): left {sug['left_bgr']}, right {sug['right_bgr']}")
            print("  (left = fill, right = empty if the bar is partly filled in this frame; for a frame at 0% or 100%"
                  " the step means nothing, so the configured colours are kept)")
    else:
        print("No bar-like band found near the top of the screen.")

    chosen = cfg2 if cfg2 is not None else json.loads(json.dumps(cfg))
    if pcts:
        if len(pcts) != len(picks):
            sys.exit(f"--pct given {len(pcts)} times for {len(picks)} frames: give one per --at/--frame, in order")
        pairs = []
        for (kind, v), pct in zip(picks, pcts):
            fr, _ = _tune_frame(source, v if kind == "at" else None, v if kind == "frame" else None)
            rr = read_progress(_straighten(fr, corners, chosen, say=False), chosen)
            if not (2 <= pct <= 98) or not np.isfinite(rr.split_x) or rr.confidence < 0.3 or not 0.01 < rr.fraction < 0.99:
                print(f"  {kind} {v}: game showing {pct:g}%, but no confident partial reading (fraction {rr.fraction:.3f}, "
                      f"confidence {rr.confidence:.2f}): left out")
                continue
            u_end = rr.split_x / W - (rr.parts.get("shift_u", 0.0) or 0.0)   # in the box's own (unshifted) terms
            pairs.append((pct / 100, u_end))
            print(f"  {kind} {v}: game showing {pct:g}%, fill ends at u {u_end:.4f} (read {rr.fraction:.3f})")
        if len(pairs) == 1:
            p_, u_end = pairs[0]
            u0 = chosen["bar"]["u0"]
            chosen["bar"]["u1"] = round(float(u0 + (u_end - u0) / p_), 4)
            print(f"One known %: 100% ends at u1 = {chosen['bar']['u1']:.4f} (u0 {u0:.4f} kept; two frames fix both ends)")
        elif len(pairs) >= 2:
            P = np.array(pairs)
            A = np.stack([1 - P[:, 0], P[:, 0]], 1)
            (u0, u1), *_ = np.linalg.lstsq(A, P[:, 1], rcond=None)
            resid = P[:, 1] - A @ np.array([u0, u1])
            chosen["bar"]["u0"], chosen["bar"]["u1"] = round(float(u0), 4), round(float(u1), 4)
            print(f"{len(pairs)} known %: the bar runs from u0 = {u0:.4f} to u1 = {u1:.4f} "
                  f"(fit residuals {np.round(resid * 1000, 2).tolist()} thousandths of the width)")
    if cfg2 is not None or pcts:
        rf = read_progress(screen, chosen)
        print(f"With the box to write {chosen['bar']}: fraction {rf.fraction:.3f}, confidence {rf.confidence:.2f}")
    print(f"Pictures: {p1}\n          {p2}\n          {p3}")
    if write:
        if cfg2 is None and not pcts:
            sys.exit("nothing to write")
        path = Path(cfg_path or CONFIG)
        user = json.loads(path.read_text()) if path.exists() else {}
        user["bar"] = chosen["bar"]
        for k in ("fill_bgr", "empty_bgr"):
            user[k] = chosen[k]
        user["_tuned_from"] = (f"{source} {[v for _, v in picks]}" + (f", game showing {pcts}%" if pcts else "")
                               + f", {time.strftime('%Y-%m-%d %H:%M')}")
        path.write_text(json.dumps(user, indent=1) + "\n")
        print(f"Wrote {path}: {json.dumps({k: user[k] for k in ('bar', 'fill_bgr', 'empty_bgr')})}")


# ---------------------------------------------------------------- a whole recording


def _frame_times(session: Path, n_hint: int, fps: float) -> np.ndarray:
    fc = session / "frames.csv"
    if fc.exists():
        times = {}
        with open(fc) as fh:
            for row in csv.DictReader(fh):
                if row["camera"] == "scene":
                    times[int(row["frame"])] = float(row["t"])
        if times:
            out = np.full(max(max(times) + 1, n_hint), np.nan)
            for k, v in times.items():
                out[k] = v
            return out
    return np.arange(max(n_hint, 1)) / fps


def session_corners(session: Path | None) -> np.ndarray | None:
    """The screen's corners saved in a session's meta.json (play.py copies rig.json's screen block
    there when the session begins: the iPad moves between calibrations)."""
    m = session / "meta.json" if session else None
    if not m or not m.exists():
        return None
    try:
        return np.array(json.loads(m.read_text())["screen"]["corners_hd"], float).reshape(4, 2)
    except (KeyError, TypeError, ValueError):
        return None


def run_video(video: Path, out_dir: Path, every: int, track_every: int, corners: str, cfg_path: str | None,
              practice: bool, times_from: Path | None = None) -> list[dict]:
    cfg = load_config(cfg_path)
    C = session_corners(times_from) if corners == "rig" else None
    if C is not None:
        print("Starting from the screen corners saved with the session (meta.json)")
    else:
        C = scr.load_corners() if corners == "rig" else scr.parse_corners(corners)
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        sys.exit(f"cannot open {video}")
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    times = _frame_times(times_from, n, fps) if times_from else np.arange(max(n, 1)) / fps
    tracker = scr.Tracker(C, every=track_every if track_every > 0 else 0)
    rows = []
    i = 0
    t_start = time.perf_counter()
    while True:
        if i % every:
            if not cap.grab():
                break
            i += 1
            continue
        ok, fr = cap.read()
        if not ok:
            break
        corners_now = tracker.update(fr, i)
        r = read_progress(scr.rectify(fr, corners_now, tuple(cfg["size"])), cfg)
        sh = tracker.shift_px.mean(0)
        rows.append({"frame": i, "t": float(times[i]) if i < len(times) else i / fps, "corners": corners_now.copy(),
                     "fraction": r.fraction, "confidence": r.confidence, "dy": r.dy,
                     "screen_dx": float(sh[0]), "screen_dy": float(sh[1]),
                     "screen_conf": None if tracker.last is None or (track_every and i % track_every) else round(tracker.last.confidence, 3)})
        i += 1
    cap.release()
    secs = time.perf_counter() - t_start
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "progress.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["frame", "t", "fraction", "confidence", "bar_rows_moved", "screen_dx_px", "screen_dy_px", "screen_conf"])
        for r in rows:
            w.writerow([r["frame"], f"{r['t']:.4f}", "" if not np.isfinite(r["fraction"]) else f"{r['fraction']:.4f}",
                        f"{r['confidence']:.3f}", r["dy"], f"{r['screen_dx']:.2f}", f"{r['screen_dy']:.2f}",
                        "" if r["screen_conf"] is None else r["screen_conf"]])
    T = np.array([r["t"] for r in rows])
    F = np.array([r["fraction"] for r in rows])
    Q = np.array([r["confidence"] for r in rows])
    att = attempts(T, F, Q, practice=practice)
    t0 = float(T[0]) if len(T) else 0.0   # the first frame's time: printed times count from it
    for a in att:
        a.update({"start_s": round(a["start"] - t0, 3), "end_s": round(a["end"] - t0, 3),
                  "death_s": round(a["death_t"] - t0, 3)})
    (out_dir / "attempts.json").write_text(json.dumps({"video": str(video), "attempts": att,
                                                      "summary": summarise(att, t0),
                                                      "first_frame_t": t0,
                                                      "times": "start/end/death_t: the Mac's clock (as frames.csv and "
                                                               "events.jsonl); *_s: seconds from the first frame",
                                                      "frames_read": len(rows),
                                                      "confident_share": round(float((Q >= 0.5).mean()) if len(Q) else 0, 3),
                                                      "screen_finds": tracker.finds,
                                                      "screen_shift_px": np.round(tracker.shift_px, 2).tolist(),
                                                      "config": cfg}, indent=1))
    plot = trace_plot(T, F, Q, att)
    cv2.imwrite(str(out_dir / "progress.png"), plot)
    # the bar at each attempt's best frame, to check the readings by eye
    if att and rows:
        cap = cv2.VideoCapture(str(video))
        frames = np.array([r["frame"] for r in rows])
        tiles = []
        for a in att[:24]:
            k = int(np.argmin(abs(T - a["death_t"])))
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(frames[k]))
            ok, fr = cap.read()
            if not ok:
                continue
            scrn = scr.rectify(fr, rows[k]["corners"], tuple(cfg["size"]))
            Wd, Hd = cfg["size"]
            top = scrn[: int(0.12 * Hd)].copy()
            _box(top, cfg["bar"], Wd, Hd, (0, 255, 255))
            top = cv2.resize(top, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST)
            tiles.append(scr._label(top, [f"attempt {a['n']}: max {a['max_pct']:.1f}% at {a['death_s']:.1f} s"], 0.45))
        cap.release()
        if tiles:
            cv2.imwrite(str(out_dir / "attempt_max.jpg"), scr.sheet(tiles, cols=2, width=590))
    print(f"{video}: read {len(rows)} frames in {secs:.0f} s; confident (>= 0.5) in {100 * (Q >= 0.5).mean():.0f}%; "
          f"screen found {tracker.finds} times, now shifted {tracker.shift_px.mean(0).round(1).tolist()} px from the saved corners")
    print(summarise(att, t0) + " (times from the first frame)")
    for a in att:
        print(f"  {a['n']:3d}  {a['start_s']:7.1f}-{a['end_s']:7.1f} s  max {a['max_pct']:5.1f}%  (reached at {a['death_s']:.1f} s)"
              f"  {a['ended']}" + ("  (began mid-level)" if a["started_mid"] else ""))
    print(f"Saved {out_dir / 'progress.csv'}, attempts.json, progress.png, attempt_max.jpg")
    return att


def trace_plot(T: np.ndarray, F: np.ndarray, Q: np.ndarray, att: list[dict], width: int = 1400, height: int = 360) -> np.ndarray:
    img = np.full((height, width, 3), 28, np.uint8)
    if not len(T):
        return img
    t0, t1 = float(np.nanmin(T)), float(np.nanmax(T)) + 1e-6
    left, right, top, bot = 50, width - 10, 20, height - 30

    def X(t):
        return int(round(left + (t - t0) / (t1 - t0) * (right - left)))

    def Y(f):
        return int(round(bot - f * (bot - top)))

    for a in att:
        cv2.rectangle(img, (X(a["start"]), top), (X(a["end"]), bot), (50, 60, 50) if a["n"] % 2 else (60, 50, 50), -1)
        cv2.putText(img, f"{a['max_pct']:.0f}", (X(a["start"]) + 2, top + 14), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (220, 220, 220), 1)
    for p in (0, 0.25, 0.5, 0.75, 1.0):
        cv2.line(img, (left, Y(p)), (right, Y(p)), (70, 70, 70), 1)
        cv2.putText(img, f"{int(p * 100)}%", (4, Y(p) + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (200, 200, 200), 1)
    for t, f, q in zip(T, F, Q):
        if np.isfinite(f):
            col = (0, 220, 255) if q >= 0.5 else (0, 0, 160)
            cv2.circle(img, (X(t), Y(f)), 1, col, -1)
    step = 10 if t1 - t0 > 40 else 5
    for s in np.arange(0, t1 - t0, step):
        cv2.line(img, (X(t0 + s), bot), (X(t0 + s), bot + 4), (200, 200, 200), 1)
        cv2.putText(img, f"{s:.0f} s", (X(t0 + s) - 8, height - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (200, 200, 200), 1)
    return img


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session", nargs="?", help="a play session folder (runs/play/<stamp>) with scene.mp4 and frames.csv")
    ap.add_argument("--video", help="a scene recording instead of a session folder")
    ap.add_argument("--tune", help="a picture, video or session folder to set the bar's box and colours from")
    ap.add_argument("--at", type=float, action="append", help="with --tune on a video: seconds in (repeat with --pct)")
    ap.add_argument("--frame", type=int, action="append", help="with --tune on a video: frame number (repeat with --pct)")
    ap.add_argument("--write", action="store_true", help="with --tune: save the suggestion to progress.json")
    ap.add_argument("--pct", type=float, action="append",
                    help="with --tune: the percentage the game shows in each frame given, in order (2+ fix both ends)")
    ap.add_argument("--config", help="config file (default progress.json, else the built-in defaults)")
    ap.add_argument("--corners", default="rig", help="screen corners: 'rig' (rig.json), a json file, or 8 numbers")
    ap.add_argument("--every", type=int, default=1, help="read every Nth frame")
    ap.add_argument("--track-every", type=int, default=15, help="re-find the screen every N frames (0: never)")
    ap.add_argument("--practice", action="store_true", help="practice mode: deaths go back to a checkpoint, not 0%%")
    ap.add_argument("--out", help="output folder (default: the session folder, or runs/progress/<video name>)")
    args = ap.parse_args()

    if args.tune:
        tune(args.tune, args.at, args.frame, args.corners, args.write, args.config, args.pct)
        return
    if args.session:
        s = Path(args.session)
        video = s / "scene.mp4"
        if not video.exists():
            sys.exit(f"no scene.mp4 in {s}")
        run_video(video, Path(args.out) if args.out else s, args.every, args.track_every, args.corners,
                  args.config, args.practice, times_from=s)
    elif args.video:
        v = Path(args.video)
        run_video(v, Path(args.out) if args.out else HERE / "runs" / "progress" / v.stem, args.every,
                  args.track_every, args.corners, args.config, args.practice)
    else:
        ap.error("give a session folder, --video or --tune")


if __name__ == "__main__":
    main()
