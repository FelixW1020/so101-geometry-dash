"""Press decisions from probabilities, and how they compare with the human's presses.

Hysteresis is the one rule used everywhere (training's validation, the replay and live play): press
when p rises above `hi`, let go when it falls below `lo`, but hold at least `min_hold` and at most
`max_hold` seconds (a stuck press would push the Pencil into the glass).

match_onsets pairs predicted press onsets with the human's key_down times one to one, closest pairs
first, within `tol` seconds: unpaired predictions are false presses, unpaired human presses missed.
"""

from __future__ import annotations

import math

import numpy as np


class Hysteresis:
    def __init__(self, hi: float = 0.6, lo: float = 0.4, min_hold: float = 0.05, max_hold: float = 2.5,
                 min_gap: float = 0.0):
        if lo > hi:
            raise ValueError("lo must not be above hi")
        self.hi, self.lo, self.min_hold, self.max_hold, self.min_gap = hi, lo, min_hold, max_hold, min_gap
        self.on = False
        self.t_on = -math.inf
        self.t_off = -math.inf

    def update(self, t: float, p: float) -> bool:
        """Feed one frame (time, probability); returns the press state after it."""
        if not self.on:
            if p > self.hi and t - self.t_off >= self.min_gap:
                self.on, self.t_on = True, t
        else:
            held_for = t - self.t_on
            if (p < self.lo and held_for >= self.min_hold) or held_for >= self.max_hold:
                self.on, self.t_off = False, t
        return self.on

    def release(self, t: float) -> None:
        if self.on:
            self.on, self.t_off = False, t


def presses(times, probs, **kw) -> np.ndarray:
    """(n, 2) array of (on, off) frame times from running Hysteresis over a time series. A press
    still on at the end is closed at the last frame."""
    h = Hysteresis(**kw)
    out, t_on = [], None
    times = np.asarray(times, float)
    for t, p in zip(times, np.asarray(probs, float)):
        was = h.on
        now = h.update(float(t), float(p))
        if now and not was:
            t_on = float(t)
        elif was and not now:
            out.append((t_on, float(t)))
    if h.on and len(times):
        out.append((t_on, float(times[-1])))
    return np.asarray(out, float).reshape(-1, 2)


def match_onsets(pred, true, tol: float = 0.15):
    """One-to-one pairs (i_pred, i_true, pred - true) within tol, closest first; plus the unmatched."""
    pred, true = np.asarray(pred, float), np.asarray(true, float)
    cand = []
    for i, p in enumerate(pred):
        lo, hi = np.searchsorted(true, p - tol), np.searchsorted(true, p + tol, side="right")
        for j in range(lo, hi):
            cand.append((abs(p - true[j]), i, j))
    cand.sort()
    used_p, used_t, pairs = set(), set(), []
    for _, i, j in cand:
        if i not in used_p and j not in used_t:
            used_p.add(i)
            used_t.add(j)
            pairs.append((i, j, pred[i] - true[j]))
    pairs.sort(key=lambda x: x[1])
    return pairs, sorted(set(range(len(pred))) - used_p), sorted(set(range(len(true))) - used_t)


def onset_summary(pred, true, seconds: float, tol: float = 0.15) -> dict:
    """Timing of predicted press onsets against the human's: errors in ms (positive = late)."""
    pred = np.sort(np.asarray(pred, float))
    true = np.sort(np.asarray(true, float))
    pairs, fp, fn = match_onsets(pred, true, tol)
    err = np.array([e for _, _, e in pairs]) * 1000
    minutes = max(seconds, 1e-9) / 60
    out = {"human": int(len(true)), "predicted": int(len(pred)), "matched": len(pairs), "missed": len(fn),
           "false": len(fp), "false_per_min": round(len(fp) / minutes, 2),
           "missed_share": round(len(fn) / max(1, len(true)), 3), "minutes": round(minutes, 2)}
    if len(err):
        out.update({"err_median_ms": round(float(np.median(err)), 1), "err_mean_ms": round(float(err.mean()), 1),
                    "abs_err_median_ms": round(float(np.median(np.abs(err))), 1),
                    "err_p10_ms": round(float(np.percentile(err, 10)), 1), "err_p90_ms": round(float(np.percentile(err, 90)), 1),
                    "within_33ms": round(float(np.mean(np.abs(err) <= 33.4)), 3),
                    "within_66ms": round(float(np.mean(np.abs(err) <= 66.7)), 3)})
    precision = len(pairs) / max(1, len(pred))
    recall = len(pairs) / max(1, len(true))
    out["f1"] = round(2 * precision * recall / max(1e-9, precision + recall), 3)
    return out


def auc(y, s) -> float:
    """Area under the ROC curve (rank form; ties get average ranks). nan if only one class."""
    y = np.asarray(y).astype(bool).ravel()
    s = np.asarray(s, float).ravel()
    n1, n0 = int(y.sum()), int((~y).sum())
    if n1 == 0 or n0 == 0:
        return float("nan")
    order = np.argsort(s, kind="mergesort")
    ss = s[order]
    ranks = np.empty(len(s), float)
    i = 0
    while i < len(ss):  # average ranks over ties
        j = i
        while j + 1 < len(ss) and ss[j + 1] == ss[i]:
            j += 1
        ranks[order[i:j + 1]] = (i + j) / 2 + 1
        i = j + 1
    return float((ranks[y].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def interp_heads(probs: np.ndarray, leads, lead: float) -> np.ndarray:
    """Probability at `lead` from per-lead heads: linear between the two nearest (clamped)."""
    leads = np.asarray(leads, float)
    probs = np.asarray(probs, float)
    if lead <= leads[0]:
        return probs[..., 0]
    if lead >= leads[-1]:
        return probs[..., -1]
    j = int(np.searchsorted(leads, lead) - 1)
    f = (lead - leads[j]) / (leads[j + 1] - leads[j])
    return (1 - f) * probs[..., j] + f * probs[..., j + 1]


WARM = 0.3  # s at the start of each evaluated stretch left out (the press state starts off there)


def evaluate(series, shift: float, hi: float, lo: float, min_hold: float = 0.05, max_hold: float = 2.5,
             tol: float = 0.15) -> dict:
    """series: list of (frame times, probabilities, the human's key_down times) for contiguous
    stretches. Predicted onsets are taken at frame time + shift; both kinds of onset count only
    inside [first frame + shift + WARM, last frame + shift] of their stretch."""
    pred, true, seconds = [], [], 0.0
    for t, p, h in series:
        if len(t) < 2:
            continue
        a, b = t[0] + shift + WARM, t[-1] + shift
        on = presses(t, p, hi=hi, lo=lo, min_hold=min_hold, max_hold=max_hold)[:, 0] + shift
        h = np.asarray(h, float)
        pred.append(on[(on >= a) & (on <= b)])
        true.append(h[(h >= a) & (h <= b)])
        seconds += max(0.0, b - a)
    pred = np.concatenate(pred) if pred else np.zeros(0)
    true = np.concatenate(true) if true else np.zeros(0)
    return onset_summary(pred, true, seconds, tol)


GRID = [(hi, round(hi - d, 2)) for hi in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9) for d in (0.1, 0.2, 0.3) if hi - d > 0.04]


def threshold_sweep(series, shift: float, tol: float = 0.15, min_hold: float = 0.05, max_hold: float = 2.5,
                    grid=None) -> tuple[dict, list]:
    """Pick hi/lo: highest F1 of matched onsets, then smallest |median error|. Returns (best, all)."""
    rows = []
    for hi, lo in grid or GRID:
        r = evaluate(series, shift, hi, lo, min_hold, max_hold, tol)
        r.update(hi=round(hi, 2), lo=round(lo, 2))
        rows.append(r)
    best = max(rows, key=lambda r: (r["f1"], -abs(r.get("err_median_ms", 1e9))))
    return best, rows
