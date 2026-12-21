"""Synthetic scene-camera pictures for the tests (no camera, no files needed).

game_screen() draws a Geometry Dash-like screen at the iPad's 1180x820 points: a blue sky, a darker
ground strip with black blocks and spikes, the player's cube, the progress bar (groove, fill at a given
fraction, percentage) where progress.DEFAULT expects it, and a pause button. camera_frame() puts a
screen picture into a 1280x720 scene at given corners the way the scene camera sees it: orange table,
the white paper sheet, the iPad's black body round the screen with its glossy rim, a dark arm-like
occluder and a white Pencil over the page's bottom-right (the arm's side), then blur, noise and JPEG.
Rendering is done at 2x and scaled down, so thin things (the bar) are drawn as a camera would.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import progress  # noqa: E402
import screen as scr  # noqa: E402

SCREEN = (1180, 820)
FALLBACK = [[773.0, 580.0], [443.0, 595.0], [460.0, 446.0], [742.0, 435.0]]  # rig.json, 21 Dec 11:55


def saved_corners() -> np.ndarray:
    try:
        return scr.load_corners()
    except Exception:  # noqa: BLE001
        return np.array(FALLBACK, float)


def game_screen(fraction: float, seed: int = 0, cfg: dict | None = None, markers: bool = False) -> np.ndarray:
    W, H = SCREEN
    cfg = cfg or progress.DEFAULT
    rng = np.random.default_rng(seed)
    v = np.linspace(0, 1, H)[:, None, None]
    img = (np.array([235, 125, 40], float) * (1 - 0.2 * v) + np.zeros((1, W, 3))).astype(np.uint8)
    for _ in range(10):  # background decoration
        x, y, s = int(rng.integers(0, W)), int(rng.integers(int(0.15 * H), int(0.7 * H))), int(rng.integers(40, 110))
        cv2.rectangle(img, (x, y), (x + s, y + s), (215, 105, 35), -1)
    gy = int(0.8 * H)
    img[gy:] = (175, 75, 25)
    cv2.line(img, (0, gy), (W, gy), (250, 250, 250), 3)
    for x in rng.integers(150, W - 120, 3):
        cv2.rectangle(img, (int(x), gy - 62), (int(x) + 62, gy), (12, 12, 12), -1)
        cv2.rectangle(img, (int(x), gy - 62), (int(x) + 62, gy), (245, 245, 245), 2)
    for x in rng.integers(150, W - 120, 3):
        tri = np.array([[x, gy], [x + 31, gy - 58], [x + 62, gy]], np.int32)
        cv2.fillConvexPoly(img, tri, (12, 12, 12))
        cv2.polylines(img, [tri], True, (245, 245, 245), 2)
    cv2.rectangle(img, (int(0.3 * W), gy - 62), (int(0.3 * W) + 62, gy), (40, 230, 250), -1)
    cv2.rectangle(img, (int(0.3 * W), gy - 62), (int(0.3 * W) + 62, gy), (0, 0, 0), 3)

    # progress bar: groove round the configured fill box, then the fill
    b = cfg["bar"]
    fu0, fu1, fv0, fv1 = b["u0"] * W, b["u1"] * W, b["v0"] * H, b["v1"] * H
    gh = 2 * (fv1 - fv0)                                    # groove twice the fill's height
    cy = 0.5 * (fv0 + fv1)
    inset = 0.012 * (fu1 - fu0) / 0.976                     # the fill ends ~1.2% of the groove's width in
    g0, g1 = (int(round(fu0 - inset)), int(round(cy - gh / 2))), (int(round(fu1 + inset)), int(round(cy + gh / 2)))
    inner = img.copy()
    cv2.rectangle(inner, g0, g1, (10, 10, 10), -1)
    img = cv2.addWeighted(inner, 0.65, img, 0.35, 0)        # dark, a little of the sky showing through
    cv2.rectangle(img, g0, g1, (225, 225, 225), 3, cv2.LINE_AA)
    if fraction > 0:
        x_end = fu0 + fraction * (fu1 - fu0)
        cv2.rectangle(img, (int(round(fu0)), int(round(fv0))), (int(round(x_end)) - 1, int(round(fv1)) - 1),
                      tuple(int(c) for c in cfg["fill_bgr"]), -1)
    txt = f"{int(round(100 * fraction))}%"
    org = (g1[0] + 18, int(cy + 14))
    cv2.putText(img, txt, org, cv2.FONT_HERSHEY_DUPLEX, 1.1, (0, 0, 0), 7, cv2.LINE_AA)
    cv2.putText(img, txt, org, cv2.FONT_HERSHEY_DUPLEX, 1.1, (255, 255, 255), 2, cv2.LINE_AA)
    # pause button, top right
    ov = img.copy()
    cv2.rectangle(ov, (W - 70, 12), (W - 20, 62), (90, 90, 90), -1)
    cv2.rectangle(ov, (W - 58, 22), (W - 50, 52), (240, 240, 240), -1)
    cv2.rectangle(ov, (W - 40, 22), (W - 32, 52), (240, 240, 240), -1)
    img = cv2.addWeighted(ov, 0.6, img, 0.4, 0)
    if markers:  # red discs at known page points, for checking the straightening
        for u, vv in marker_points():
            cv2.circle(img, (int(round(u * W - 0.5)), int(round(vv * H - 0.5))), 16, (0, 0, 255), -1, cv2.LINE_AA)
    return img


def marker_points() -> list[tuple[float, float]]:
    return [(u, v) for u in (0.15, 0.4, 0.65, 0.88) for v in (0.25, 0.5, 0.72)]


def camera_frame(screen_img: np.ndarray, corners_hd, seed: int = 0, occluder: bool = True, pencil: bool = True,
                 blur: float = 1.0, noise: float = 3.0, jpeg: int = 75, rim: bool = True,
                 table_bgr=(55, 125, 195)) -> np.ndarray:
    """The scene camera's 1280x720 picture with `screen_img` (any size, page's top-left at its top-left)
    lit inside the quad `corners_hd` (TL, TR, BR, BL in the page's frame)."""
    S = 2                                                    # supersampling
    Wc, Hc = 1280 * S, 720 * S
    rng = np.random.default_rng(seed)
    C = np.asarray(corners_hd, float)
    Cs = (C + 0.5) * S - 0.5                                # same continuous point in the 2x picture
    Hpage = cv2.getPerspectiveTransform(np.float32(scr.PAGE_UV), np.float32(Cs))

    def page(uv):
        return cv2.perspectiveTransform(np.float64(uv).reshape(-1, 1, 2), Hpage).reshape(-1, 2)

    # table: orange wood with grain
    yy = np.arange(Hc)[:, None]
    grain = 12 * np.sin(yy / 9.0 + rng.uniform(0, 6)) + 6 * np.sin(yy / 3.1)
    frame = np.zeros((Hc, Wc, 3), np.float32)
    frame[:] = table_bgr
    frame += grain[..., None] * np.array([0.3, 0.6, 1.0])
    # white paper and the iPad's black body (bezel and case) round the screen
    paper = page([[-0.12, -0.28], [1.12, -0.28], [1.12, 1.12], [-0.12, 1.12]])
    cv2.fillConvexPoly(frame, np.int32(np.round(paper)), (225, 228, 230), cv2.LINE_AA)
    body = page([[-0.045, -0.2], [1.045, -0.2], [1.045, 1.07], [-0.045, 1.07]])
    cv2.fillConvexPoly(frame, np.int32(np.round(body)), (22, 22, 24), cv2.LINE_AA)
    if rim:  # the glossy line along the iPad's near side, ~8% of the screen's height outside its top edge
        a, b = page([[0.06, -0.085], [0.88, -0.085]])
        cv2.line(frame, tuple(int(v) for v in a), tuple(int(v) for v in b), (215, 215, 215), 2 * S, cv2.LINE_AA)
    # the screen
    sh, sw = screen_img.shape[:2]
    src = np.float32([[-0.5, -0.5], [sw - 0.5, -0.5], [sw - 0.5, sh - 0.5], [-0.5, sh - 0.5]])
    M = cv2.getPerspectiveTransform(src, np.float32(Cs))
    k = max(sw / (np.ptp(Cs[:, 0]) + 1), 1.0)               # pre-blur against aliasing
    base = cv2.GaussianBlur(screen_img, (0, 0), 0.5 * k) if k > 1.5 else screen_img
    lit = cv2.warpPerspective(base, M, (Wc, Hc), flags=cv2.INTER_LINEAR).astype(np.float32)
    mask = cv2.warpPerspective(np.full((sh, sw), 255, np.uint8), M, (Wc, Hc), flags=cv2.INTER_LINEAR).astype(np.float32)[..., None] / 255
    frame = frame * (1 - mask) + lit * mask
    if occluder:  # the gripper and arm, dark, over the page's bottom-right corner and above it
        grip = page([[0.66, 0.93], [0.86, 0.9], [0.9, 1.45], [0.62, 1.5]])
        cv2.fillConvexPoly(frame, np.int32(np.round(grip)), (30, 28, 30), cv2.LINE_AA)
        arm = page([[0.6, 1.4], [0.95, 1.35], [1.0, 2.2], [0.55, 2.3]])
        cv2.fillConvexPoly(frame, np.int32(np.round(arm)), (25, 25, 28), cv2.LINE_AA)
    if pencil:  # white, from the gripper to the glass near the tap spot
        a, b = page([[0.8, 0.88], [0.74, 1.05]])
        cv2.line(frame, tuple(int(v) for v in a), tuple(int(v) for v in b), (235, 235, 235), 5 * S, cv2.LINE_AA)
    frame = cv2.resize(np.clip(frame, 0, 255).astype(np.uint8), (1280, 720), interpolation=cv2.INTER_AREA)
    if blur > 0:
        frame = cv2.GaussianBlur(frame, (0, 0), blur)
    if noise > 0:
        frame = np.clip(frame + rng.normal(0, noise, frame.shape), 0, 255).astype(np.uint8)
    if jpeg:
        ok, enc = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, int(jpeg)])
        frame = cv2.imdecode(enc, cv2.IMREAD_COLOR)
    return frame


def shifted(corners, dx: float, dy: float, turn_deg: float = 0.0, scale: float = 1.0) -> np.ndarray:
    """The quad moved by (dx, dy) px, turned and scaled about its centre (in the picture)."""
    C = np.asarray(corners, float)
    c = C.mean(0)
    a = np.radians(turn_deg)
    R = scale * np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    return (C - c) @ R.T + c + [dx, dy]


def trace(seed: int = 0, fps: float = 30.0):
    """A progress trace like a session: 3 deaths, then an attempt cut off by the end of the recording.
    Returns times, fractions, confidences and the true attempts (start, end, max)."""
    rng = np.random.default_rng(seed)
    rate = 1.0 / 85.0                      # Stereo Madness: ~85 s for 100%
    plan = [0.12, 0.35, 0.02, 0.5]         # maxima; the third dies at the first spike
    t, f, truth = [], [], []
    now = 2.0                              # 2 s in the menu first (no bar)
    for k in np.arange(0, 2.0, 1 / fps):
        t.append(k)
        f.append(np.nan)
    for n, m in enumerate(plan):
        start = now
        dur = m / rate
        for k in np.arange(0, dur, 1 / fps):
            t.append(now + k)
            f.append(min(m, k * rate))
        now += dur
        last = n == len(plan) - 1
        if not last:                       # death: frozen ~1 s, then the level restarts at 0
            for k in np.arange(0, 1.0, 1 / fps):
                t.append(now + k)
                f.append(m)
            now += 1.0
        truth.append((start, now - 1 / fps, m))
    t, f = np.array(t), np.array(f)
    q = np.where(np.isfinite(f), 0.9, 0.0)
    f = f + rng.normal(0, 0.003, len(f))                     # reading noise
    bad = rng.random(len(f)) < 0.03                          # single wild readings
    f[bad] = rng.uniform(0, 1, bad.sum())
    for g0 in (8.0, 24.0):                                   # short occlusions: low confidence
        sel = (t >= g0) & (t < g0 + 0.6)
        q[sel] = 0.1
        f[sel] = rng.uniform(0, 1, sel.sum())
    pause = (t > 30.0) & (t < 33.0)                          # a pause mid-attempt: progress holds, not a death
    if pause.any():
        f[pause] = f[np.nonzero(pause)[0][0]]
    return t, f, q, truth


def save_debug(name: str, img: np.ndarray) -> None:
    """Pictures from failing tests go to the scratch folder given by $SYNTH_DEBUG, if set."""
    import os
    d = os.environ.get("SYNTH_DEBUG")
    if d:
        Path(d).mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(Path(d) / f"{name}.png"), img)


def corners_json(c) -> str:
    return json.dumps(np.round(np.asarray(c, float), 2).tolist())
