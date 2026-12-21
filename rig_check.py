"""Find the iPad screen in the scene camera's picture and check it is fit to play from.

    $PY rig_check.py            # switch the test page to its ArUco tags, look, report (and how far the
                                # screen has moved since the corners were saved)
    $PY rig_check.py --save     # same, then store the screen's corners in rig.json
    $PY rig_check.py --colours  # the older method: the page's four coloured corner squares
    $PY rig_check.py --image runs/snaps/x.jpg   # work on a saved picture instead

ArUco (default, from 21 Dec 14:15): the page draws five 4x4 ArUco tags (ids 0-4: corners clockwise
from top-left, then the centre) on white and reports where it drew them. Every tag corner found
gives a point pair, and a homography fitted to all of them gives the page's corners in the picture
to a fraction of a pixel. Each tag has its own id, so nothing depends on colour or exposure, and
two tags are enough when the arm hides the others.

The iPad must show the test page (http://<Mac>:8765/, full screen). The page's four coloured
corners (red top-left, green top-right, blue bottom-right, yellow bottom-left, in the iPad's own
landscape frame) give the screen's corners in the picture, which way up it is, and its size.

Checks: all four corners seen (nothing in front of the screen), the screen at least ~180 px wide
in the 640x480 picture, the screen's black area free of reflections (glare), and whether the page
is really full screen. The scene camera runs at 1280x720 here. Its 640x480 mode is the full 4:3
sensor (slightly taller, narrower view); measured 21 Dec by feature matching: 640 = 0.6008 * 720p
+ (-63.6, 22.4). The hand-video project's camera.json is in 640x480 terms.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import snap  # noqa: E402

RIG = HERE / "rig.json"
PAGE = "http://127.0.0.1:8765"
CAMERA_JSON = HERE.parent / "hand_video" / "camera.json"
EVENTS = HERE / "runs" / "tap_events.jsonl"

# Hue ranges (OpenCV 0-180) of the page's corner colours as this camera sees them.
COLOURS = {"tl": ("red", [(0, 8), (170, 180)]), "tr": ("green", [(40, 85)]),
           "br": ("blue", [(95, 130)]), "bl": ("yellow", [(22, 40)])}
# The table is orange wood (hue ~17, saturation ~195, brightness up to ~170), so markers must be
# brighter than any table pixel, and the four must form a screen-shaped quadrilateral.


def set_page(mode: str, **kw) -> None:
    data = json.dumps({"mode": mode, **kw}).encode()
    urllib.request.urlopen(urllib.request.Request(f"{PAGE}/state", data=data, method="POST"), timeout=2).read()


def page_info() -> dict | None:
    """The page's latest report of its own size and full-screen state."""
    if not EVENTS.exists():
        return None
    info = None
    for line in EVENTS.read_text().splitlines()[-500:]:
        e = json.loads(line)
        if e.get("type") == "info":
            info = e
    return info


def aruco_layout(since: float | None = None) -> dict | None:
    """The page's latest report of where it drew its ArUco tags (CSS px), received after `since`."""
    if not EVENTS.exists():
        return None
    for line in reversed(EVENTS.read_text().splitlines()[-2000:]):
        e = json.loads(line)
        if e.get("type") == "aruco" and (since is None or e["recv"] / 1000 >= since):
            return e
    return None


def find_aruco(img: np.ndarray, layout: dict) -> tuple[np.ndarray | None, dict]:
    """Page corners (TL, TR, BR, BL, in the picture) from a homography fitted to every tag corner found."""
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    det = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50), params)
    corners, ids, _ = det.detectMarkers(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    S = layout["size"]
    where = {m["id"]: (m["x"], m["y"]) for m in layout["markers"]}
    src, dst, found = [], [], []
    for c, i in zip(corners, [] if ids is None else ids.flatten()):
        if int(i) not in where:
            continue
        x, y = where[int(i)]
        src += [(x, y), (x + S, y), (x + S, y + S), (x, y + S)]  # tag corners in the tag's own order
        dst += [tuple(v) for v in c.reshape(4, 2)]
        found.append(int(i))
    info = {"ids": sorted(found), "tags_drawn": len(where)}
    if len(found) < 2:
        return None, info
    src_a, dst_a = np.float32(src), np.float32(dst)
    H, _ = cv2.findHomography(src_a, dst_a, cv2.RANSAC, 3.0)
    proj = cv2.perspectiveTransform(src_a.reshape(-1, 1, 2), H).reshape(-1, 2)
    info["reproj_px"] = round(float(np.mean(np.linalg.norm(proj - dst_a, axis=1))), 3)
    info["homography_page_to_hd"] = np.round(H, 8).tolist()
    W, Hh = layout["w"], layout["h"]
    page = cv2.perspectiveTransform(np.float32([[0, 0], [W, 0], [W, Hh], [0, Hh]]).reshape(-1, 1, 2), H).reshape(-1, 2)
    return page.astype(float), info


HD_TO_640 = np.array([[0.6008, 0.0009, -63.569], [-0.0009, 0.6008, 22.384]])  # measured 21 Dec


def hd_to_640(pts: np.ndarray) -> np.ndarray:
    p = np.asarray(pts, float)
    return p @ HD_TO_640[:, :2].T + HD_TO_640[:, 2]


def find_markers(img: np.ndarray) -> dict[str, dict]:
    """Up to six blobs per colour, then the one choice of four that forms a convex quadrilateral
    in the order TL, TR, BR, BL with similar-sized markers (largest total area wins)."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    vivid = (s > 60) & (v > 110)
    cands: dict[str, list] = {}
    for key, (name, ranges) in COLOURS.items():
        m = np.zeros(h.shape, bool)
        for lo, hi in ranges:
            m |= (h >= lo) & (h <= hi)
        m = (m & vivid).astype(np.uint8)
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        n, lab, stats, cent = cv2.connectedComponentsWithStats(m)
        order = 1 + np.argsort(-stats[1:, cv2.CC_STAT_AREA])[:6]
        cands[key] = [{"name": name, "area": int(stats[i, cv2.CC_STAT_AREA]), "centre": cent[i].tolist(),
                       "pixels": np.stack(np.nonzero(lab == i)[::-1], 1)}
                      for i in order if stats[i, cv2.CC_STAT_AREA] >= 20]
    best, best_score = {}, -1.0
    keys = ("tl", "tr", "br", "bl")
    if any(not cands[k] for k in keys):
        return {k: cands[k][0] for k in keys if cands[k]}
    import itertools
    for combo in itertools.product(*(cands[k] for k in keys)):
        c = np.array([b["centre"] for b in combo])
        edges = np.roll(c, -1, 0) - c
        cross = edges[:, 0] * np.roll(edges, -1, 0)[:, 1] - edges[:, 1] * np.roll(edges, -1, 0)[:, 0]
        if not (np.all(cross > 0) or np.all(cross < 0)):
            continue
        areas = np.array([b["area"] for b in combo], float)
        if areas.max() / areas.min() > 5:
            continue
        lens = np.linalg.norm(edges, axis=1)  # top, right, bottom, left (in screen terms)
        if max(lens[0], lens[2]) / min(lens[0], lens[2]) > 1.4 or max(lens[1], lens[3]) / min(lens[1], lens[3]) > 1.4:
            continue  # a screen seen from ~38 deg: opposite edges stay within ~1.2x of each other
        quad = 0.5 * abs(np.sum(c[:, 0] * np.roll(c[:, 1], -1) - np.roll(c[:, 0], -1) * c[:, 1]))
        if not 0.003 < areas.mean() / max(quad, 1) < 0.2:
            continue
        if areas.sum() > best_score:
            best, best_score = dict(zip(keys, combo)), areas.sum()
    return best


def screen_corners(found: dict) -> np.ndarray:
    """Outer corner of each marker = the screen's corner: the marker pixel furthest from the
    middle of the four markers."""
    mid = np.mean([f["centre"] for f in found.values()], axis=0)
    out = []
    for key in ("tl", "tr", "br", "bl"):
        px = found[key]["pixels"]
        out.append(px[np.argmax(((px - mid) ** 2).sum(1))].astype(float))
    return np.array(out)


def glare(img: np.ndarray, corners: np.ndarray) -> dict:
    """Brightness of the page's black area (inside the screen, away from markers and frame)."""
    H = cv2.getPerspectiveTransform(np.float32([[0, 0], [1, 0], [1, 1], [0, 1]]), np.float32(corners))
    gx, gy = np.meshgrid(np.linspace(0.22, 0.78, 60), np.linspace(0.25, 0.75, 40))
    pts = cv2.perspectiveTransform(np.float32(np.stack([gx, gy], -1).reshape(-1, 1, 2)), H).reshape(-1, 2)
    grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    xs = np.clip(pts[:, 0].round().astype(int), 0, grey.shape[1] - 1)
    ys = np.clip(pts[:, 1].round().astype(int), 0, grey.shape[0] - 1)
    vals = grey[ys, xs].astype(float)
    return {"median": float(np.median(vals)), "p99": float(np.percentile(vals, 99)),
            "bright_share": float((vals > 110).mean())}


def to_table(px640: np.ndarray) -> np.ndarray | None:
    """Pixels (640x480 picture) -> cm on the table (forward of the pan axis, to the arm's left),
    using the hand-video calibration; the iPad's glass sits ~0.7 cm above the table, ignored here."""
    if not CAMERA_JSON.exists():
        return None
    Hm = np.linalg.inv(np.array(json.loads(CAMERA_JSON.read_text())["scene"]["table_cm_to_px"]))
    p = np.c_[px640, np.ones(len(px640))] @ Hm.T
    return p[:, :2] / p[:, 2:3]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--save", action="store_true")
    ap.add_argument("--image", help="use this saved 1280x720 picture instead of the camera")
    ap.add_argument("--no-page", action="store_true", help="don't switch the page (it already shows the markers)")
    ap.add_argument("--colours", action="store_true", help="use the coloured corner squares instead of ArUco tags")
    args = ap.parse_args()

    method = "colours" if args.colours else "aruco"
    t_switch = time.time()
    if args.image:
        img = cv2.imread(args.image)
    else:
        if not args.no_page:
            set_page("markers" if method == "colours" else "aruco")
            time.sleep(1.2)
        img = snap.grab(snap.camera_indices()["scene"], hd=True)
    if img is None:
        sys.exit("no picture from the scene camera")
    stamp = time.strftime("%H%M%S")
    out = img.copy()
    tags = None
    if method == "aruco":
        layout = aruco_layout(None if (args.image or args.no_page) else t_switch - 0.2)
        if layout is None:
            sys.exit("The page did not report its ArUco tags. Reload the page on the iPad (it needs the new "
                     "version), tap 'Tap for full screen', then run this again.")
        c, tags = find_aruco(img, layout)
        if c is None:
            p = HERE / "runs" / "snaps" / f"{stamp}_rig_check.jpg"
            cv2.imwrite(str(p), out)
            sys.exit(f"Found ArUco tags {tags['ids']} of {tags['tags_drawn']}: need at least two. Is the page "
                     f"showing them and the screen in view? Picture: {p}")
    else:
        found = find_markers(img)
        for f in found.values():
            cv2.circle(out, tuple(int(v) for v in f["centre"]), 6, (255, 255, 255), 2)
        missing = [f"{k} ({COLOURS[k][0]})" for k in COLOURS if k not in found]
        if missing:
            p = HERE / "runs" / "snaps" / f"{stamp}_rig_check.jpg"
            cv2.imwrite(str(p), out)
            sys.exit(f"Corner markers not found: {', '.join(missing)}. Is the test page open and full screen, "
                     f"and the whole screen in view? Picture: {p}")
        c = screen_corners(found)

    top, bottom = np.linalg.norm(c[1] - c[0]), np.linalg.norm(c[2] - c[3])
    left, right = np.linalg.norm(c[3] - c[0]), np.linalg.norm(c[2] - c[1])
    c640 = hd_to_640(c)
    width640 = (np.linalg.norm(c640[1] - c640[0]) + np.linalg.norm(c640[2] - c640[3])) / 2
    g = glare(img, c) if method == "colours" else None  # the tags are drawn on white: no glare reading
    cv2.polylines(out, [c.astype(np.int32)], True, (0, 255, 255), 2)
    for name, p in zip(("TL", "TR", "BR", "BL"), c):
        cv2.putText(out, name, (int(p[0]) + 4, int(p[1]) - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
    pic = HERE / "runs" / "snaps" / f"{stamp}_rig_check.jpg"
    cv2.imwrite(str(pic), out)

    info = page_info()
    table = to_table(c640)
    print(f"Screen corners (1280x720): " + "  ".join(f"{n} ({p[0]:.0f},{p[1]:.0f})" for n, p in zip(("TL", "TR", "BR", "BL"), c)))
    print(f"Size in the picture: top edge {top:.0f} px, bottom {bottom:.0f}, left {left:.0f}, right {right:.0f} "
          f"(1280x720); {width640:.0f} px wide in 640x480 terms")
    if table is not None:
        print("On the table (cm forward, cm to the arm's left): " +
              "  ".join(f"{n} ({p[0]:.1f},{p[1]:+.1f})" for n, p in zip(("TL", "TR", "BR", "BL"), table)))
    if g:
        print(f"Black area brightness: median {g['median']:.0f}, 99th percentile {g['p99']:.0f}, "
              f"share above 110: {100 * g['bright_share']:.1f}%")
    if tags:
        print(f"ArUco: tags {tags['ids']} of {tags['tags_drawn']} found; fit error {tags['reproj_px']:.2f} px")
    old = (json.loads(RIG.read_text()) if RIG.exists() else {}).get("screen", {})
    if table is not None and old.get("corners_table_cm"):
        d = np.linalg.norm(table - np.array(old["corners_table_cm"]), axis=1)
        print(f"Moved since saved ({old.get('saved', '?')}, {old.get('method', 'colours')}): corners "
              + "  ".join(f"{n} {v:.2f}" for n, v in zip(("TL", "TR", "BR", "BL"), d)) + f" cm (mean {d.mean():.2f})")
    if info:
        print(f"Page reports {info['w']}x{info['h']} of a {info['sw']}x{info['sh']} screen, full screen: {info['full']}")

    problems = []
    if width640 < 180:
        problems.append(f"screen only {width640:.0f} px wide in 640x480 terms (want 180+): move the iPad nearer the camera or tilt it up")
    if g and (g["bright_share"] > 0.02 or g["p99"] > 120):
        problems.append("reflections on the glass: tilt the iPad slightly or move the lamp")
    if info and not info.get("full"):
        problems.append("the page is not full screen: tap its 'full screen' button (or reload the page)")
    print("GOOD" if not problems else "TO FIX:\n  - " + "\n  - ".join(problems))
    print(f"Picture: {pic}")

    if args.save and method == "aruco" and ((info and not info.get("full")) or layout.get("h", 0) < 800):
        sys.exit("Not saved: the page is not full screen, so the tags fit the page's box, not the screen. "
                 "Tap 'Tap for full screen' on the iPad and run this again.")
    if args.save:
        rig = json.loads(RIG.read_text()) if RIG.exists() else {}
        rig["screen"] = {
            "saved": time.strftime("%Y-%m-%d %H:%M:%S"),
            "corners_hd": c.round(1).tolist(), "corners_640": c640.round(1).tolist(),
            "corners_table_cm": None if table is None else table.round(2).tolist(),
            "page": info, "glare": g if g else old.get("glare"), "method": method, "aruco": tags,
        }
        RIG.write_text(json.dumps(rig, indent=2) + "\n")
        print(f"Saved to {RIG}")


if __name__ == "__main__":
    main()
