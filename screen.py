"""The iPad's screen in the scene camera's 1280x720 picture: straighten it, and find where it is now.

    $PY screen.py --image runs/snaps/x.jpg                  # one picture: the lit screen, its shift, straightened
    $PY screen.py --video runs/rec/x_scene.mp4 --every 10   # every 10th frame of a recording (bright ones)

`rectify(frame_hd, corners_hd, size=(590, 410))` warps the screen upright, the page's top-left at the
output's top-left. The camera faces the arm across the iPad, so it sees the game upside down: the
page's top-left is near the picture's bottom-right. `corners_hd` is rig.json["screen"]["corners_hd"]:
TL, TR, BR, BL in the page's own frame, in 1280x720 pixels (written by rig_check.py).

`find_bright_screen(frame_hd, corners_hd_saved)` finds the screen without markers whenever it shows
something bright (the game, or the test page flashing white): the lit screen inside the iPad's black
border. How:
  1. Brightness = the brightest of the three colour channels (a saturated blue game sky is bright here,
     dark in grey). "Lit" = above 35% of the way from the black border's level to the inside's median
     (a white page is dimmer on one side, down to half its median).
  2. Along each edge, every ~2 px, a profile across the saved edge from 48 px inside to 48 px outside.
     Every lit-to-dark step on it (lit 4+ px before, dark 3+ px after) is a candidate, placed to a
     fraction of a pixel where the profile crosses halfway between its own lit and dark levels.
  3. A straight line per edge, fitted with RANSAC over the candidates: points on the arm, the gripper,
     the Pencil and black game blocks fall out as outliers. A line scores its support times a Gaussian
     (sigma 16 px) of its distance from the saved edge, so of two parallel straight edges (the
     screen's, and the white paper's ~30 px beyond the black border) the expected one wins.
  4. The screen's size cannot change: across a pair of opposite edges, a lit area much smaller than
     the saved screen (10 px or 8%) means the inner edge is the content's (the test page out of full
     screen: Safari's dark bars at the page's top), much larger means the outer one is something lit
     beyond the black border (the paper, seen where a fading flash left the screen's edge too dim).
     An edge whose opposite edge is not seen may not move that much on its own ("unconfirmed").
     Such edges, and edges with too few points (hidden, or one half missing), are predicted from the
     others with a similarity (shift, turn, scale). Corners = where adjacent lines cross.
  5. Confidence from the brightness contrast, how much of each edge was found, and the line fit.

The top edge's middle (page u 0.22-0.84) is left out by default: Geometry Dash draws its progress bar
and percentage there, a few px from the edge. Pass skip={} for a page with nothing at its top.

Output pictures go to runs/screen/ (not in git).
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
if str(HERE) not in sys.path:  # for rig_check (the 640x480 and table mappings)
    sys.path.insert(0, str(HERE))
RIG = HERE / "rig.json"
OUT = HERE / "runs" / "screen"
SIZE = (590, 410)                  # rectified screen: half the iPad's 1180x820 points
EDGES = ("top", "right", "bottom", "left")      # page edges: TL-TR, TR-BR, BR-BL, BL-TL
ENDS = {"top": (0, 1), "right": (1, 2), "bottom": (2, 3), "left": (3, 0)}
GAME_SKIP = {"top": [(0.22, 0.84)]}  # fractions along an edge (from its first corner) left out
PAGE_UV = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)


# ---------------------------------------------------------------- geometry


def load_corners(rig_path: Path = RIG) -> np.ndarray:
    """rig.json's saved screen corners (TL, TR, BR, BL in the page's frame), 1280x720 pixels."""
    return np.array(json.loads(Path(rig_path).read_text())["screen"]["corners_hd"], float)


def _out_corners(size: tuple[int, int]) -> np.ndarray:
    """The output's outer corners. Pixel centres sit on integers, so the outer edge of pixel 0 is at -0.5."""
    W, H = size
    return np.array([[-0.5, -0.5], [W - 0.5, -0.5], [W - 0.5, H - 0.5], [-0.5, H - 0.5]], float)


def rectify_matrix(corners_hd, size: tuple[int, int] = SIZE) -> np.ndarray:
    """Homography from the camera picture to the upright screen picture of `size`."""
    return cv2.getPerspectiveTransform(np.float32(corners_hd), np.float32(_out_corners(size)))


def rectify(frame_hd: np.ndarray, corners_hd, size: tuple[int, int] = (590, 410)) -> np.ndarray:
    """Upright BGR picture of the game screen: a perspective warp of the quad `corners_hd` (TL, TR,
    BR, BL in the page's frame) to `size` (W, H), the page's top-left at the output's top-left."""
    M = rectify_matrix(corners_hd, size)
    return cv2.warpPerspective(frame_hd, M, tuple(int(v) for v in size), flags=cv2.INTER_LINEAR,
                               borderMode=cv2.BORDER_CONSTANT)


def page_to_hd(corners_hd, uv) -> np.ndarray:
    """Page points (u right, v down, 0-1 across the screen) -> 1280x720 pixels."""
    H = cv2.getPerspectiveTransform(np.float32(PAGE_UV), np.float32(corners_hd))
    return cv2.perspectiveTransform(np.float64(uv).reshape(-1, 1, 2), H).reshape(-1, 2)


def hd_to_page(corners_hd, pts) -> np.ndarray:
    """1280x720 pixels -> page points (u, v), 0-1 across the screen."""
    H = cv2.getPerspectiveTransform(np.float32(corners_hd), np.float32(PAGE_UV))
    return cv2.perspectiveTransform(np.float64(pts).reshape(-1, 1, 2), H).reshape(-1, 2)


def from_640(img640: np.ndarray) -> np.ndarray:
    """A 640x480 scene picture (the camera's other mode, its full 4:3 view) resampled into 1280x720
    coordinates with rig_check's measured mapping (less detail, same geometry)."""
    import rig_check  # noqa: PLC0415
    return cv2.warpAffine(img640, np.float64(rig_check.HD_TO_640), (1280, 720),
                          flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_CONSTANT)


def table_cm(corners_hd) -> np.ndarray | None:
    """1280x720 pixels -> cm on the table (forward of the arm's turning axis, to the arm's left), via
    rig_check (the hand-video calibration). None if that is unavailable."""
    try:
        import rig_check  # noqa: PLC0415
        t = rig_check.to_table(rig_check.hd_to_640(np.asarray(corners_hd, float)))
    except Exception:  # noqa: BLE001  rig_check being edited, or no camera.json
        return None
    return None if t is None else np.asarray(t, float)


def _line_through(p: np.ndarray, q: np.ndarray, inward: np.ndarray) -> np.ndarray:
    """Line (a, b, d), a*x + b*y = d, unit normal (a, b) pointing to the `inward` side."""
    d = q - p
    n = np.array([-d[1], d[0]]) / max(np.hypot(*d), 1e-9)
    if n @ (inward - p) < 0:
        n = -n
    return np.array([n[0], n[1], n @ p])


def _cross(l1: np.ndarray, l2: np.ndarray) -> np.ndarray:
    A = np.array([l1[:2], l2[:2]])
    return np.linalg.solve(A, np.array([l1[2], l2[2]]))


def _quad_from_lines(lines: dict[str, np.ndarray]) -> np.ndarray:
    return np.array([_cross(lines["left"], lines["top"]), _cross(lines["top"], lines["right"]),
                     _cross(lines["right"], lines["bottom"]), _cross(lines["bottom"], lines["left"])])


def _area(q: np.ndarray) -> float:
    return 0.5 * abs(float(np.sum(q[:, 0] * np.roll(q[:, 1], -1) - np.roll(q[:, 0], -1) * q[:, 1])))


def _convex(q: np.ndarray) -> bool:
    e = np.roll(q, -1, 0) - q
    cr = e[:, 0] * np.roll(e, -1, 0)[:, 1] - e[:, 1] * np.roll(e, -1, 0)[:, 0]
    return bool(np.all(cr > 0) or np.all(cr < 0))


# ---------------------------------------------------------------- fitting


def brightness(frame: np.ndarray) -> np.ndarray:
    """The brightest colour channel, lightly smoothed (float32)."""
    v = frame.max(axis=2) if frame.ndim == 3 else frame
    return cv2.GaussianBlur(v.astype(np.float32), (0, 0), 0.8)


def _fit_line(pts: np.ndarray, inward: np.ndarray, tol: float, seed: int = 0, ref: np.ndarray | None = None,
              ref_mid: np.ndarray | None = None, sigma: float = 16.0, max_angle: float = 6.0):
    """RANSAC line through 2-D points. Returns (line (a, b, d) or None, inlier mask, rms of inliers).
    With `ref` (the saved edge's line) and `ref_mid` (its middle), a candidate line scores its number
    of inliers times exp(-(distance from ref_mid / sigma)^2 / 2), and lines more than `max_angle`
    degrees off the saved edge are not considered: of two straight edges (the screen's, and the white
    paper's beyond the iPad's black border, ~30 px further out), the one where the screen was wins
    unless the other is far better supported."""
    n = len(pts)
    if n < 6:
        return None, np.zeros(n, bool), np.nan
    rng = np.random.default_rng(seed)
    ij = rng.integers(0, n, size=(min(400, n * n), 2))
    ij = ij[ij[:, 0] != ij[:, 1]]
    d = pts[ij[:, 1]] - pts[ij[:, 0]]
    L = np.hypot(d[:, 0], d[:, 1])
    ok = L > 4
    if not ok.any():
        return None, np.zeros(n, bool), np.nan
    ij, d, L = ij[ok], d[ok], L[ok]
    nrm = np.stack([-d[:, 1], d[:, 0]], 1) / L[:, None]
    score_w = np.ones(len(nrm))
    if ref is not None:
        cos = np.abs(nrm @ ref[:2])
        score_w = np.where(cos >= np.cos(np.radians(max_angle)), 1.0, 0.0)
        if ref_mid is not None:
            dist = np.abs(np.einsum("kj,kj->k", nrm, ref_mid[None, :] - pts[ij[:, 0]]))
            score_w = score_w * np.exp(-0.5 * (dist / sigma) ** 2)
    res = np.abs(np.einsum("kj,knj->kn", nrm, pts[None, :, :] - pts[ij[:, 0]][:, None, :]))
    inl = res < tol
    score = inl.sum(1) * score_w
    if score.max() <= 0:
        return None, np.zeros(n, bool), np.nan
    best = inl[np.argmax(score)]
    line = None
    for _ in range(3):  # total least squares on the inliers, then re-select
        P = pts[best]
        if len(P) < 2:
            return None, best, np.nan
        c = P.mean(0)
        _, _, vt = np.linalg.svd(P - c, full_matrices=False)
        nv = vt[1]
        line = np.array([nv[0], nv[1], nv @ c])
        if line[:2] @ inward - line[2] < 0:
            line = -line
        best = np.abs(pts @ line[:2] - line[2]) < tol
    r = pts[best] @ line[:2] - line[2]
    return line, best, float(np.sqrt(np.mean(r ** 2))) if len(r) else np.nan


def _similarity_inverse(groups: list[tuple[np.ndarray, np.ndarray]], c: np.ndarray, fixed_scale: bool = False):
    """Fit the similarity S (shift, turn, scale about c) that maps the current picture back onto the
    saved one, from edge points: each point q on an edge must land on that saved edge line (a, b, d).
    S(q) = c + [[1+a, -b], [b, 1+a]] (q - c) + t is linear in (tx, ty, a, b), so this is plain least
    squares (`fixed_scale`: a = 0, shift and turn only). Returns the 3x3 matrix of S, or None when the
    points do not pin it down."""
    rows, rhs = [], []
    for pts, line in groups:
        n, dd = line[:2], line[2]
        q = pts - c
        rows.append(np.stack([np.full(len(q), n[0]), np.full(len(q), n[1]), q @ n,
                              -q[:, 1] * n[0] + q[:, 0] * n[1]], 1))
        rhs.append(dd - pts @ n)
    if not rows:
        return None
    A, b = np.concatenate(rows), np.concatenate(rhs)
    cols = [0, 1, 3] if fixed_scale else [0, 1, 2, 3]
    A = A[:, cols]
    if len(A) < len(cols):
        return None
    sv = np.linalg.svd(A * np.array([1, 1, 1 / 100, 1 / 100])[cols], compute_uv=False)
    if sv[-1] < 1e-3 * sv[0]:
        return None
    sol = np.zeros(4)
    sol[cols] = np.linalg.lstsq(A, b, rcond=None)[0]
    tx, ty, a, bb = sol
    R = np.array([[1 + a, -bb], [bb, 1 + a]])
    M = np.eye(3)
    M[:2, :2] = R
    M[:2, 2] = c - R @ c + np.array([tx, ty])
    return M


def _apply(M: np.ndarray, pts: np.ndarray) -> np.ndarray:
    p = np.c_[pts, np.ones(len(pts))] @ M.T
    return p[:, :2] / p[:, 2:3]


@dataclass
class ScreenFind:
    """What find_bright_screen found. Corners are TL, TR, BR, BL in the page's frame (1280x720 px);
    shifts are found minus saved, per corner. Table cm are (forward of the arm's axis, to its left)."""
    ok: bool
    reason: str
    confidence: float
    corners_hd: np.ndarray | None = None
    saved_hd: np.ndarray | None = None
    shift_px: np.ndarray | None = None
    shift_cm: np.ndarray | None = None
    edges: dict = field(default_factory=dict)
    levels: dict = field(default_factory=dict)
    conf_parts: dict = field(default_factory=dict)
    flags: list = field(default_factory=list)
    debug: dict = field(default_factory=dict, repr=False)

    @property
    def mean_shift_px(self) -> np.ndarray | None:
        return None if self.shift_px is None else self.shift_px.mean(0)

    @property
    def max_shift_px(self) -> float | None:
        return None if self.shift_px is None else float(np.linalg.norm(self.shift_px, axis=1).max())

    @property
    def mean_shift_cm(self) -> np.ndarray | None:
        return None if self.shift_cm is None else self.shift_cm.mean(0)

    @property
    def max_shift_cm(self) -> float | None:
        return None if self.shift_cm is None else float(np.linalg.norm(self.shift_cm, axis=1).max())

    def summary(self) -> str:
        if not self.ok:
            return f"screen not found: {self.reason}"
        m, s = self.mean_shift_px, self.max_shift_px
        txt = f"shift {m[0]:+.1f},{m[1]:+.1f} px (largest corner {s:.1f} px)"
        if self.shift_cm is not None:
            mc = self.mean_shift_cm
            txt += f" = {mc[0]:+.2f} cm forward, {mc[1]:+.2f} cm left (largest {self.max_shift_cm:.2f} cm)"
        txt += f"; confidence {self.confidence:.2f}"
        used = [e for e in EDGES if self.edges.get(e, {}).get("status") == "fit"]
        if len(used) < 4:
            txt += f"; fitted edges: {', '.join(used)}"
        return txt

    def to_json(self) -> dict:
        def arr(a):
            return None if a is None else np.round(np.asarray(a, float), 2).tolist()
        return {"ok": self.ok, "reason": self.reason, "confidence": round(self.confidence, 3),
                "corners_hd": arr(self.corners_hd), "saved_hd": arr(self.saved_hd),
                "shift_px": arr(self.shift_px), "shift_cm": arr(self.shift_cm),
                "mean_shift_px": arr(self.mean_shift_px), "max_shift_px": self.max_shift_px,
                "mean_shift_cm": arr(self.mean_shift_cm), "max_shift_cm": self.max_shift_cm,
                "edges": self.edges, "levels": self.levels, "conf_parts": self.conf_parts, "flags": self.flags}


def find_bright_screen(frame_hd: np.ndarray, corners_hd_saved, search_px: float = 40.0,
                       skip: dict | None = None, min_contrast: float = 60.0, step_px: float = 2.0,
                       tol_px: float = 1.2) -> ScreenFind:
    """The lit screen's corners in `frame_hd` (1280x720 BGR) near `corners_hd_saved`, without markers.

    Works when the screen shows bright content (the game, or the test page flashing white): returns
    ok=False with a reason otherwise (a black page). `search_px`: how far each edge may have moved.
    `skip`: parts of edges to leave out, {edge: [(from, to), ...]} as fractions along the edge from its
    first corner (default: the middle of the top edge, where the game's progress bar is)."""
    C0 = np.asarray(corners_hd_saved, float).reshape(4, 2)
    skip = GAME_SKIP if skip is None else skip
    cen = C0.mean(0)
    # brightness only around the screen (sampling below uses picture coordinates minus the crop's corner)
    pad = search_px + 30
    ox, oy = (int(max(0, np.floor(v))) for v in C0.min(0) - pad)
    ex, ey = int(min(frame_hd.shape[1], np.ceil(C0[:, 0].max() + pad))), int(min(frame_hd.shape[0], np.ceil(C0[:, 1].max() + pad)))
    V = brightness(frame_hd[oy:ey, ox:ex])
    o_xy = np.array([ox, oy], float)

    # Brightness inside the saved screen and of its black border.
    gu, gv = np.meshgrid(np.linspace(0.2, 0.8, 13), np.linspace(0.2, 0.8, 9))
    inner = page_to_hd(C0, np.stack([gu.ravel(), gv.ravel()], 1)) - o_xy
    v_in = float(np.median(cv2.remap(V, np.float32(inner[:, :1]), np.float32(inner[:, 1:]), cv2.INTER_LINEAR)))
    ring = []
    for e in EDGES:
        a, b = C0[ENDS[e][0]], C0[ENDS[e][1]]
        n = _line_through(a, b, cen)[:2]
        t = np.linspace(0.1, 0.9, 25)
        for off in (4, 7, 10, 13):
            ring.append(a + np.outer(t, b - a) - off * n)
    ring = np.concatenate(ring) - o_xy
    v_out = float(np.percentile(cv2.remap(V, np.float32(ring[:, :1]), np.float32(ring[:, 1:]),
                                          cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE), 20))
    thr = v_out + 0.35 * (v_in - v_out)  # below halfway: a white page is dimmer on one side (to ~0.5 of its median)
    levels = {"inside": round(v_in, 1), "border": round(v_out, 1), "threshold": round(thr, 1)}
    if v_in - v_out < min_contrast:
        return ScreenFind(False, f"screen not bright (inside {v_in:.0f}, border {v_out:.0f})", 0.0,
                          saved_hd=C0, levels=levels)

    # Edge points along each saved edge.
    reach = search_px + 8.0
    s = np.arange(reach, -reach - 0.5, -1.0)  # offsets along the inward normal, inside first
    pts_by_edge, lines0, tried, profile_of, t_of = {}, {}, {}, {}, {}
    debug_pts = {}
    for e in EDGES:
        ia, ib = ENDS[e]
        a, b = C0[ia], C0[ib]
        line0 = _line_through(a, b, cen)
        lines0[e] = line0
        n = line0[:2]
        length = float(np.hypot(*(b - a)))
        margin = max(10.0 / length, 0.05)
        t = np.arange(margin, 1 - margin + 1e-9, step_px / length)
        for lo, hi in skip.get(e, []):
            t = t[(t < lo) | (t > hi)]
        tried[e] = len(t)
        t_of[e] = t
        # sample along the edge in page terms (exact under perspective), across it along the image normal
        uv = PAGE_UV[ia] + np.outer(t, PAGE_UV[ib] - PAGE_UV[ia])
        base = page_to_hd(C0, uv)
        xs = (base[:, None, 0] - ox + s[None, :] * n[0]).astype(np.float32)
        ys = (base[:, None, 1] - oy + s[None, :] * n[1]).astype(np.float32)
        prof = cv2.remap(V, xs, ys, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        found, which = [], []
        for k in range(len(t)):
            for off in _edge_candidates(prof[k], s, thr, min_contrast * 0.6):
                found.append(base[k] + off * n)
                which.append(k)
        pts_by_edge[e] = np.array(found).reshape(-1, 2)
        profile_of[e] = np.array(which, int)

    # A line per edge.
    edges, lines = {}, {}
    for i, e in enumerate(EDGES):
        P = pts_by_edge[e]
        mid0 = 0.5 * (C0[ENDS[e][0]] + C0[ENDS[e][1]])
        line, inl, rms = _fit_line(P, cen, tol_px, seed=i, ref=lines0[e], ref_mid=mid0, sigma=0.4 * search_px)
        support = float(len(np.unique(profile_of[e][inl]))) / max(tried[e], 1)
        cover = 0.0
        if line is not None and inl.sum() >= 2:
            d = np.array([-line[1], line[0]])
            proj = P[inl] @ d
            a, b = C0[ENDS[e][0]], C0[ENDS[e][1]]
            span = abs((b - a) @ d) * (1 - 2 * max(10.0 / np.hypot(*(b - a)), 0.05))
            cover = float(min(1.0, (proj.max() - proj.min()) / max(span, 1e-9)))
        n_prof = int(round(support * tried[e]))
        # each half of the edge on its own: half an edge plus a few stray points elsewhere fits a tilted line
        half_sup = []
        for lo_t, hi_t in ((0.0, 0.5), (0.5, 1.01)):
            in_half = (t_of[e] >= lo_t) & (t_of[e] < hi_t)
            hit = np.isin(np.nonzero(in_half)[0], profile_of[e][inl])
            half_sup.append(float(hit.mean()) if len(hit) else 0.0)
        good = line is not None and n_prof >= max(8, 0.2 * tried[e]) and cover >= 0.25 and min(half_sup) >= 0.3
        # a fitted line must stay roughly parallel to the saved edge and within the search range
        if good:
            ang = np.degrees(np.arccos(min(1.0, abs(line[:2] @ lines0[e][:2]))))
            good = ang < 6 and abs(line[:2] @ mid0 - line[2]) < search_px + 2
        edges[e] = {"status": "fit" if good else "missing", "tried": tried[e], "points": int(len(P)),
                    "inliers": int(inl.sum()), "support": round(support, 3), "cover": round(cover, 3),
                    "half_support": [round(v, 2) for v in half_sup],
                    "rms_px": None if not np.isfinite(rms) else round(rms, 3)}
        debug_pts[e] = (P, inl)
        if good:
            lines[e] = line

    # How far each fitted edge sits from its saved line (median of its inliers, + = inside).
    for e in EDGES:
        P, inl = debug_pts[e]
        if inl.sum():
            edges[e]["offset_px"] = round(float(np.median(P[inl] @ lines0[e][:2] - lines0[e][2])), 2)

    # The screen's size in the picture does not change (a few % at most, if the iPad or camera moves a
    # lot). If, across a pair of opposite edges, the lit area is much smaller than the saved screen,
    # the edge that moved in is the content's edge, not the screen's (Safari's dark bars at the page's
    # top when the page is not full screen; a dark strip of game). If it is much larger, the edge that
    # moved out is something lit beyond the black border (the white paper under the iPad, ~30 px out
    # at the sides), found where the screen's own edge is too dim to see (a flash fading). The limit,
    # 10 px or 8%, also tolerates saved corners a little inside the screen: those the coloured corner
    # markers gave (before the ArUco tags) sat ~5 px inside it at the top and bottom edges.
    used = [e for e in EDGES if e in lines]
    flags: list[str] = []
    for e1, e2 in (("top", "bottom"), ("left", "right")):
        if e1 in used and e2 in used:
            o1, o2 = edges[e1]["offset_px"], edges[e2]["offset_px"]
            m2 = 0.5 * (C0[ENDS[e2][0]] + C0[ENDS[e2][1]])
            extent = abs(lines0[e1][:2] @ m2 - lines0[e1][2])
            lim = max(10.0, 0.08 * extent)
            # a real move shifts both edges of a pair the same way (o1 = -o2); if both moved in (or
            # both out) by much, neither can be told to be the screen's edge: both are set aside
            if o1 + o2 > lim:
                worst = [e1, e2] if min(o1, o2) > lim / 2 else [e1 if o1 > o2 else e2]
                for w in worst:
                    edges[w]["status"] = "content edge"
                    flags.append(f"the lit area's {w} edge is {edges[w]['offset_px']:.0f} px inside the saved one: "
                                 f"the content's edge, not the screen's (page not full screen? something dark there?)")
            elif o1 + o2 < -lim:
                worst = [e1, e2] if max(o1, o2) < -lim / 2 else [e1 if o1 < o2 else e2]
                for w in worst:
                    edges[w]["status"] = "beyond the border"
                    flags.append(f"the {w} edge found is {-edges[w]['offset_px']:.0f} px outside the saved one: something "
                                 f"lit beyond the iPad's black border, not the screen's edge (that part of the screen dark?)")
            else:
                continue
            for w in worst:
                used.remove(w)
                lines.pop(w)
        elif (e1 in used) != (e2 in used):
            # only one edge of the pair seen: nothing to check its size against, so a big move of it
            # alone is not believed (a content edge whose opposite edge is hidden by the arm)
            lone = e1 if e1 in used else e2
            m_l = 0.5 * (C0[ENDS[lone][0]] + C0[ENDS[lone][1]])
            other = e2 if lone == e1 else e1
            extent = abs(lines0[other][:2] @ m_l - lines0[other][2])
            if abs(edges[lone]["offset_px"]) > max(10.0, 0.08 * extent):
                edges[lone]["status"] = "unconfirmed"
                flags.append(f"the {lone} edge is {edges[lone]['offset_px']:+.0f} px from the saved one and the {other} edge "
                             f"is not seen to confirm it: not used")
                used.remove(lone)
                lines.pop(lone)
    if len(used) < 2:
        return ScreenFind(False, f"too few screen edges found ({', '.join(used) or 'none'})", 0.0,
                          saved_hd=C0, edges=edges, levels=levels, flags=flags,
                          debug={"points": debug_pts})

    # Edges not fitted are predicted from the fitted ones: a similarity (shift, turn, scale) when three
    # edges including a whole opposite pair are there, otherwise shift and turn only.
    def groups(names):
        return [(pts_by_edge[e][debug_pts[e][1]], lines0[e]) for e in names]

    pair = ("top" in used and "bottom" in used) or ("left" in used and "right" in used)
    Minv = _similarity_inverse(groups(used), cen, fixed_scale=not (pair and len(used) >= 3))
    if Minv is None:
        return ScreenFind(False, f"edges found ({', '.join(used)}) do not fix the screen's position", 0.0,
                          saved_hd=C0, edges=edges, levels=levels, flags=flags, debug={"points": debug_pts})
    Mf = np.linalg.inv(Minv)
    predicted = _apply(Mf, C0)
    for e in EDGES:
        if e not in lines:
            lines[e] = _line_through(predicted[ENDS[e][0]], predicted[ENDS[e][1]], predicted.mean(0))
            if edges[e]["status"] == "missing":
                edges[e]["status"] = "predicted"
            else:
                edges[e]["status"] += ", predicted"
    try:
        quad = _quad_from_lines(lines)
    except np.linalg.LinAlgError:
        return ScreenFind(False, "edge lines do not cross", 0.0, saved_hd=C0, edges=edges, levels=levels,
                          flags=flags, debug={"points": debug_pts})

    shift = quad - C0
    area_ratio = _area(quad) / max(_area(C0), 1e-9)
    if not _convex(quad) or not 0.75 < area_ratio < 1.33 or np.linalg.norm(shift, axis=1).max() > 1.5 * search_px + 10:
        return ScreenFind(False, f"implausible screen (area x{area_ratio:.2f}, largest corner shift "
                          f"{np.linalg.norm(shift, axis=1).max():.0f} px)", 0.0, corners_hd=quad, saved_hd=C0,
                          edges=edges, levels=levels, flags=flags, debug={"points": debug_pts})

    # Confidence.
    n_used = len(used)
    sup = sum(min(1.0, edges[e]["support"] / 0.6) for e in used)
    c_edges = (sup + (0.5 * (4 - n_used) if n_used >= 3 else 0.0)) / 4 * (1.0 if n_used >= 3 else 0.8)
    rms_all = np.sqrt(np.mean(np.concatenate([
        (pts_by_edge[e][debug_pts[e][1]] @ lines[e][:2] - lines[e][2]) ** 2 for e in used])))
    c_fit = 1.0 / (1.0 + (rms_all / 1.5) ** 2)
    c_contrast = float(np.clip((v_in - v_out - 40) / 80, 0, 1))
    conf = float(c_contrast * c_edges * c_fit)
    if n_used < 4:
        flags.append("predicted from the other edges: " + ", ".join(e for e in EDGES if e not in used) +
                     " (as exact as the saved corners' shape)")
    for e1, e2 in (("top", "bottom"), ("left", "right")):
        if e1 in used and e2 in used:
            o1, o2 = edges[e1]["offset_px"], edges[e2]["offset_px"]
            if o1 + o2 < -3.0 and o1 < -1.5 and o2 < -1.5:
                flags.append(f"the lit screen reaches {-o1:.1f} px past the saved {e1} edge and {-o2:.1f} px past the "
                             f"saved {e2} edge (saved corners inside the screen's edge?)")

    cm_saved, cm_now = table_cm(C0), table_cm(quad)
    shift_cm = None if cm_saved is None or cm_now is None else cm_now - cm_saved
    return ScreenFind(True, "ok", conf, corners_hd=quad, saved_hd=C0, shift_px=shift, shift_cm=shift_cm,
                      edges=edges, levels=levels, flags=flags,
                      conf_parts={"contrast": round(c_contrast, 3), "edges": round(c_edges, 3),
                                  "fit": round(c_fit, 3), "rms_px": round(float(rms_all), 3)},
                      debug={"points": debug_pts, "similarity_quad": predicted})


def _edge_candidates(p: np.ndarray, s: np.ndarray, thr: float, min_step: float,
                     lit_run: int = 4, dark_run: int = 3) -> list[float]:
    """Every place a profile (inside first) steps from lit to dark, lit for `lit_run`+ samples before
    and dark for `dark_run`+ after: offsets along the inward normal (+ = inside the saved edge), each
    placed where the profile crosses halfway between its local lit and dark levels. The screen's edge
    is one of them; the others (black game blocks, the gripper) are left to the line fit."""
    lit = p >= thr
    n = len(p)
    out = []
    starts = np.nonzero(lit[:-1] & ~lit[1:])[0] + 1   # first dark sample after a lit one
    for i in starts:
        if i < lit_run or not lit[i - lit_run:i].all():
            continue
        if i + dark_run > n or lit[i:i + dark_run].any():
            continue
        # levels a few samples away from the step, so a blurred slope does not pull them in
        lit_level = float(np.median(p[max(0, i - 8):max(1, i - 2)]))
        dark_level = float(np.median(p[min(n - 1, i + 1):min(n, i + 6)]))
        if lit_level - dark_level < min_step:
            continue
        L = 0.5 * (lit_level + dark_level)
        off = float(s[i])
        for j in range(max(0, i - 6), min(n - 1, i + 2)):
            if p[j] >= L > p[j + 1]:
                off = float(s[j] + (p[j] - L) / (p[j] - p[j + 1]) * (s[j + 1] - s[j]))
                break
        out.append(off)
    return out


# ---------------------------------------------------------------- tracking (for long recordings)


class Tracker:
    """Keeps the screen's corners current through a recording: every `every` frames it looks for the
    lit screen near the current corners. A find counts when its confidence is >= `min_conf` and no
    edge was set aside (content edge, beyond the border, unconfirmed: the game runs full screen, so
    that means dark game content at an edge, an unreliable frame). A find more than `jump_px` from the current corners must be
    confirmed by the next one (within 2 px) before it counts. The corners are the median of the last
    three finds that counted, so one bad find cannot move them."""

    def __init__(self, corners_hd, every: int = 30, min_conf: float = 0.6, search_px: float = 40.0,
                 skip: dict | None = None, jump_px: float = 6.0):
        self.saved = np.asarray(corners_hd, float).reshape(4, 2)
        self.corners = self.saved.copy()
        self.every, self.min_conf, self.search_px, self.skip = every, min_conf, search_px, skip
        self.jump_px = jump_px
        self.recent: list[np.ndarray] = []
        self.pending: np.ndarray | None = None
        self.pending_tries = 0
        self.last: ScreenFind | None = None
        self.finds = 0

    def update(self, frame_hd: np.ndarray, index: int) -> np.ndarray:
        """Call with every frame (index = frame number); returns the corners to use for it. A move
        waiting for confirmation is re-checked on the very next frame."""
        if self.every and (index % self.every == 0 or self.pending is not None):
            r = find_bright_screen(frame_hd, self.corners, search_px=self.search_px, skip=self.skip)
            self.last = r
            content = any(any(w in v.get("status", "") for w in ("content", "beyond", "unconfirmed"))
                          for v in r.edges.values())
            if r.ok and r.confidence >= self.min_conf and not content:
                q = r.corners_hd
                if np.linalg.norm(q - self.corners, axis=1).max() > self.jump_px:
                    if self.pending is not None and np.linalg.norm(q - self.pending, axis=1).max() < 2.0:
                        self.recent = [self.pending, q]
                        self.pending = None
                    else:
                        self.pending = q
                        self.pending_tries = 0
                        return self.corners
                else:
                    self.pending = None
                    self.recent = (self.recent + [q])[-3:]
                self.finds += 1
                self.corners = np.median(np.stack(self.recent), axis=0)
            elif self.pending is not None:
                self.pending_tries += 1
                if self.pending_tries >= 3:  # no confirmation from three frames: forget it
                    self.pending = None
        return self.corners

    @property
    def shift_px(self) -> np.ndarray:
        return self.corners - self.saved


# ---------------------------------------------------------------- pictures


def _grid(img: np.ndarray, step: float = 0.1, colour=(0, 200, 255)) -> np.ndarray:
    out = img.copy()
    H, W = out.shape[:2]
    for f in np.arange(step, 1 - 1e-9, step):
        cv2.line(out, (int(f * W), 0), (int(f * W), H - 1), colour, 1)
        cv2.line(out, (0, int(f * H)), (W - 1, int(f * H)), colour, 1)
    return out


def _label(img: np.ndarray, lines: list[str], scale: float = 0.5, colour=(255, 255, 255)) -> np.ndarray:
    out = img.copy()
    for k, txt in enumerate(lines):
        y = 18 + int(22 * scale / 0.5) * k
        cv2.putText(out, txt, (6, y), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(out, txt, (6, y), cv2.FONT_HERSHEY_SIMPLEX, scale, colour, 1, cv2.LINE_AA)
    return out


def crop_box(corners_hd, pad: int = 60, shape=(720, 1280)) -> tuple[int, int, int, int]:
    c = np.asarray(corners_hd, float)
    x0, y0 = np.floor(c.min(0) - pad).astype(int)
    x1, y1 = np.ceil(c.max(0) + pad).astype(int)
    return max(0, x0), max(0, y0), min(shape[1], x1), min(shape[0], y1)


def draw_find(frame: np.ndarray, res: ScreenFind, zoom: int = 2, title: str = "", compact: bool = False) -> np.ndarray:
    """The picture around the screen (zoomed): saved corners yellow, found green (amber if confidence
    < 0.5), edge points (green = used, red = left out by the line fit, blue = an edge not taken as
    the screen's), plus the screen straightened both ways (compact: only with the found corners,
    under the picture)."""
    saved = res.saved_hd
    x0, y0, x1, y1 = crop_box(saved if res.corners_hd is None else np.r_[saved, res.corners_hd], shape=frame.shape)
    crop = cv2.resize(frame[y0:y1, x0:x1], None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)

    def z(p):
        return np.round((np.asarray(p, float) - [x0, y0]) * zoom + (zoom - 1) / 2).astype(np.int32)

    cv2.polylines(crop, [z(saved)], True, (0, 230, 255), 1, cv2.LINE_AA)
    for e, (P, inl) in res.debug.get("points", {}).items():
        st = res.edges.get(e, {}).get("status", "")
        content = any(w in st for w in ("content", "beyond", "unconfirmed"))
        for p, ok in zip(P, inl):
            col = (255, 120, 0) if content else ((0, 255, 0) if ok else (0, 0, 255))
            cv2.circle(crop, tuple(int(v) for v in z(p)), 1, col, -1)
    if res.corners_hd is not None:
        col = (0, 255, 0) if res.confidence >= 0.5 else (0, 160, 255)
        cv2.polylines(crop, [z(res.corners_hd)], True, col, 1, cv2.LINE_AA)
        for name, p in zip(("TL", "TR", "BR", "BL"), res.corners_hd):
            q = z(p)
            cv2.putText(crop, name, (int(q[0]) + 4, int(q[1]) - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 1, cv2.LINE_AA)
    text = [title] if title else []
    text += [res.summary()[:95]]
    text += [f"edges: " + "  ".join(f"{e} {res.edges[e]['status']} {res.edges[e]['support']:.0%}" for e in EDGES
                                     if e in res.edges)][:1] if res.edges else []
    crop = _label(crop, text, 0.5)
    if compact:
        q = res.corners_hd if res.corners_hd is not None else saved
        rect = _label(_grid(rectify(frame, q)), ["straightened with the " + ("found" if res.corners_hd is not None else "saved")
                                                 + " corners (grid every 0.1)"])
        rect = cv2.resize(rect, (crop.shape[1], int(round(rect.shape[0] * crop.shape[1] / rect.shape[1]))))
        return np.vstack([crop, rect])
    tiles = [_label(_grid(rectify(frame, saved)), ["saved corners"])]
    if res.corners_hd is not None:
        tiles.append(_label(_grid(rectify(frame, res.corners_hd)), ["found corners"]))
    right = np.vstack(tiles)
    h = max(crop.shape[0], right.shape[0])
    pad = lambda im: cv2.copyMakeBorder(im, 0, h - im.shape[0], 0, 0, cv2.BORDER_CONSTANT, value=(40, 40, 40))  # noqa: E731
    return np.hstack([pad(crop), pad(right)])


def sheet(tiles: list[np.ndarray], cols: int = 4, width: int = 420) -> np.ndarray:
    small = [cv2.resize(t, (width, int(round(t.shape[0] * width / t.shape[1]))), interpolation=cv2.INTER_AREA)
             for t in tiles]
    h = max(t.shape[0] for t in small)
    small = [cv2.copyMakeBorder(t, 0, h - t.shape[0], 0, 0, cv2.BORDER_CONSTANT, value=(40, 40, 40)) for t in small]
    while len(small) % cols:
        small.append(np.full_like(small[0], 40))
    return np.vstack([np.hstack(small[i:i + cols]) for i in range(0, len(small), cols)])


# ---------------------------------------------------------------- command line


def _read_image(path: str) -> np.ndarray:
    img = cv2.imread(path)
    if img is None:
        sys.exit(f"cannot read {path}")
    if img.shape[:2] == (480, 640):
        print("640x480 picture: resampled into 1280x720 coordinates with rig_check's mapping")
        img = from_640(img)
    elif img.shape[:2] != (720, 1280):
        sys.exit(f"{path} is {img.shape[1]}x{img.shape[0]}; want a 1280x720 (or 640x480) scene picture")
    return img


def parse_corners(value: str) -> np.ndarray:
    """'rig' (rig.json's saved corners), a rig.json-like file, or 8 numbers 'x,y,x,y,...' (TL TR BR BL)."""
    if value == "rig":
        return load_corners()
    p = Path(value)
    if p.exists():  # a rig.json-like file
        return load_corners(p)
    v = [float(x) for x in value.replace(";", ",").split(",")]
    return np.array(v, float).reshape(4, 2)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--image", help="a 1280x720 scene picture (640x480 is resampled)")
    src.add_argument("--video", help="a 1280x720 scene recording")
    ap.add_argument("--every", type=int, default=10, help="with --video: every Nth frame")
    ap.add_argument("--start", type=int, default=0, help="with --video: first frame")
    ap.add_argument("--max-tiles", type=int, default=16, help="with --video: pictures in the sheet")
    ap.add_argument("--corners", default="rig", help="saved corners: 'rig' (rig.json), a json file, or 8 numbers")
    ap.add_argument("--search", type=float, default=40.0, help="px each edge may have moved")
    ap.add_argument("--no-skip", action="store_true", help="use the whole top edge (no game progress bar)")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    saved = parse_corners(args.corners)
    skip = {} if args.no_skip else None
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    if args.image:
        img = _read_image(args.image)
        t0 = time.perf_counter()
        r = find_bright_screen(img, saved, search_px=args.search, skip=skip)
        ms = 1000 * (time.perf_counter() - t0)
        pic = out / f"{Path(args.image).stem}_screen.jpg"
        cv2.imwrite(str(pic), draw_find(img, r, title=Path(args.image).name))
        print(r.summary())
        for e in EDGES:
            if e in r.edges:
                print(f"  {e:6s} {r.edges[e]}")
        for f in r.flags:
            print(f"  note: {f}")
        if r.ok:
            print("  found: " + "  ".join(f"{n} ({p[0]:.1f},{p[1]:.1f})" for n, p in zip(("TL", "TR", "BR", "BL"), r.corners_hd)))
        print(f"  ({ms:.0f} ms) picture: {pic}")
        return

    cap = cv2.VideoCapture(args.video)
    if not cap.isOpened():
        sys.exit(f"cannot open {args.video}")
    n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    stem = Path(args.video).stem
    rows, tiles_all = [], []
    i = 0
    while True:
        if i < args.start or (i - args.start) % args.every:
            if not cap.grab():
                break
            i += 1
            continue
        ok, fr = cap.read()
        if not ok:
            break
        if fr.shape[:2] != (720, 1280):
            sys.exit(f"{args.video} is {fr.shape[1]}x{fr.shape[0]}; want 1280x720")
        r = find_bright_screen(fr, saved, search_px=args.search, skip=skip)
        row = {"frame": i, "t": round(i / fps, 3), "ok": r.ok, "confidence": round(r.confidence, 3),
               "inside": r.levels.get("inside"), "reason": r.reason}
        if r.ok:
            row.update({"dx": round(float(r.mean_shift_px[0]), 2), "dy": round(float(r.mean_shift_px[1]), 2),
                        "max_px": round(r.max_shift_px, 2),
                        "dx_cm": None if r.shift_cm is None else round(float(r.mean_shift_cm[0]), 3),
                        "dy_cm": None if r.shift_cm is None else round(float(r.mean_shift_cm[1]), 3),
                        "corners": json.dumps(np.round(r.corners_hd, 2).tolist()),
                        "edges": " ".join(f"{e}:{r.edges[e]['status']}" for e in EDGES)})
            tiles_all.append((i, r, fr))
            if len(tiles_all) > 2 * args.max_tiles:  # keep memory modest (full frames): thin out the kept ones
                tiles_all = tiles_all[::2]
        rows.append(row)
        i += 1
    cap.release()

    csv_path = out / f"{stem}_screen.csv"
    keys = ["frame", "t", "ok", "confidence", "inside", "dx", "dy", "max_px", "dx_cm", "dy_cm", "edges", "corners", "reason"]
    with open(csv_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k) for k in keys})
    good = [row for row in rows if row["ok"] and row["confidence"] >= 0.5]
    print(f"{args.video}: {n_frames} frames, looked at {len(rows)}; screen found in {sum(r['ok'] for r in rows)} "
          f"(confidence >= 0.5 in {len(good)})")
    if good:
        dx = np.array([g["dx"] for g in good])
        dy = np.array([g["dy"] for g in good])
        mx = np.array([g["max_px"] for g in good])
        print(f"  shift from the saved corners: median {np.median(dx):+.1f},{np.median(dy):+.1f} px "
              f"(spread {np.percentile(dx, 10):+.1f}..{np.percentile(dx, 90):+.1f}, {np.percentile(dy, 10):+.1f}.."
              f"{np.percentile(dy, 90):+.1f}); largest corner shift median {np.median(mx):.1f} px")
        if good[0].get("dx_cm") is not None:
            print(f"  on the table: median {np.median([g['dx_cm'] for g in good]):+.2f} cm forward, "
                  f"{np.median([g['dy_cm'] for g in good]):+.2f} cm left")
    if tiles_all:
        pick = [tiles_all[k] for k in np.unique(np.linspace(0, len(tiles_all) - 1, min(args.max_tiles, len(tiles_all))).round().astype(int))]
        pic = out / f"{stem}_sheet.jpg"
        cv2.imwrite(str(pic), sheet([draw_find(fr, r, zoom=2, title=f"frame {k}", compact=True) for k, r, fr in pick],
                                   cols=4, width=640))
        rect = [_label(_grid(rectify(fr, r.corners_hd)), [f"frame {k}  conf {r.confidence:.2f}"]) for k, r, fr in pick]
        pic2 = out / f"{stem}_rectified.jpg"
        cv2.imwrite(str(pic2), sheet(rect, cols=4, width=295))
        print(f"  pictures: {pic}  {pic2}")
    print(f"  per frame: {csv_path}")


if __name__ == "__main__":
    main()
