"""play.py sessions -> compact training arrays for the press classifier (model B in docs/PLAN.md).

    source ~/so101/config.sh
    $PY dataset.py runs/play                          # every session under runs/play -> runs/datasets/<time>/
    $PY dataset.py runs/play/20261222_101500 --name first --preview 24
    $PY dataset.py runs/play --wrist                  # also the wrist camera (whole view, downscaled)

Per scene frame between the session's `ready` and `end` events: the game screen cut out of the
1280x720 picture with the screen corners, straightened (screen.rectify if screen.py exists, else
the same perspective warp done here), turned grey and shrunk to 160x112 plus an 8-pixel margin
on every side (training shifts the crop inside the margin, so a corner set a few pixels off at
play time looks like something already seen). A box round the tap spot is blacked out: the
Pencil's tip shows there, and a model that sees the Pencil down learns "keep pressing because I
am pressing", which in live play feeds on itself.

Why grey, why 160x112: the screen is only ~330x150 px in the scene picture, so 160x112 keeps
almost all of its detail; the scene camera washes colours out on the bright screen, and what
matters (dark obstacles, the bright player, the ground line) are differences in brightness.
Grey is a third the size of colour: an hour of play is ~2.4 GB. `--color` keeps colour.

Labels are not stored. meta.json keeps each session's key presses as (down, up) times, so
labels for any lead are computed when training (Data.labels). The memmap and the index keep the
frame time, the session, a 20 s block number and the attempt, for train/validation splits by
blocks of time or by whole attempts, never by single frames.

Attempts and deaths come from progress.py (run `$PY progress.py runs/play/<stamp>` first: it writes
attempts.json into the session folder). With them, frames from 1 s before each death until the
level restarts are left out (--drop-before-death): the presses that led to a death are the ones not
to learn. Without attempts.json every frame is kept and attempts are 0.

Output, runs/datasets/<name>/: scene.u8 (uint8 memmap, N x 128 x 176), wrist.u8 (optional,
N x 72 x 128), index.npz (t, session, frame, block, attempt, wrist_frame, screen_shift), meta.json,
preview.jpg.

Screen corners for each session: <session>/screen.json or meta.json's "screen" if play.py saved
them there; otherwise rig.json as it is now (a warning says so: if the iPad moved between the
session and the latest rig_check, pass --corners).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RIG = HERE / "rig.json"
GAME_SIZE = (590, 410)  # screen.py's default straightened size: half the iPad's 1180x820 points


# ---------------------------------------------------------------- straightening the screen

def fallback_rectify(frame_hd: np.ndarray, corners_hd, size=GAME_SIZE) -> np.ndarray:
    """Upright game screen. corners_hd: the screen's TL, TR, BR, BL (in game orientation) in the
    1280x720 scene picture. Same signature as screen.rectify, used when screen.py is missing."""
    w, h = size
    src = np.asarray(corners_hd, np.float32).reshape(4, 2)
    dst = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    m = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(frame_hd, m, (int(w), int(h)), flags=cv2.INTER_LINEAR,
                               borderMode=cv2.BORDER_CONSTANT)


def get_rectifier(which: str = "auto"):
    """(function, name): screen.rectify when screen.py exists (and which is auto or screen),
    else this file's fallback."""
    if which in ("auto", "screen.rectify", "screen"):
        try:
            import screen  # noqa: PLC0415  (another agent's module; optional)
            return screen.rectify, "screen.rectify"
        except Exception as e:  # noqa: BLE001  missing or half-written
            if which != "auto":
                raise SystemExit(f"screen.rectify asked for but not importable: {e}")
    return fallback_rectify, "fallback"


def expand_quad(corners_hd, mx: float, my: float) -> np.ndarray:
    """The screen quad grown by mx of its width and my of its height on every side, following
    the perspective (so the margin is the same width all round once straightened)."""
    c = np.asarray(corners_hd, np.float32).reshape(4, 2)
    unit = np.float32([[0, 0], [1, 0], [1, 1], [0, 1]])
    m = cv2.getPerspectiveTransform(unit, c)
    pts = np.float32([[-mx, -my], [1 + mx, -my], [1 + mx, 1 + my], [-mx, 1 + my]]).reshape(-1, 1, 2)
    return cv2.perspectiveTransform(pts, m).reshape(4, 2)


@dataclass
class PrepConfig:
    w: int = 160              # model input, game screen only
    h: int = 112
    pad: int = 8              # stored margin on each side, for shift augmentation
    color: bool = False
    mask_u: float = 0.07      # half-size of the box hidden round the tap spot (fraction of the screen)
    mask_v: float = 0.12
    rectifier: str = "auto"   # auto, screen.rectify, fallback (stored: the one actually used)
    wrist: bool = False
    wrist_w: int = 128
    wrist_h: int = 72
    wrist_crop: list | None = None  # x0, y0, x1, y1 in the 1280x720 wrist picture; None = all

    @property
    def full(self) -> tuple[int, int]:
        """(width, height) as stored."""
        return self.w + 2 * self.pad, self.h + 2 * self.pad

    @property
    def channels(self) -> int:
        return 3 if self.color else 1


class ScenePrep:
    """1280x720 scene frame -> stored image (grey uint8, H+2pad x W+2pad). Used for the dataset
    and, identically, by the live policy."""

    def __init__(self, cfg: PrepConfig, corners_hd, spot_uv=None):
        self.cfg = cfg
        self.rect_fn, self.rect_name = get_rectifier(cfg.rectifier)
        self.set_corners(corners_hd)
        fw, fh = cfg.full
        self.work = (2 * fw, 2 * fh)  # straighten at twice the size, then average down (no aliasing)
        self.mask = None
        if spot_uv is not None and cfg.mask_u > 0 and cfg.mask_v > 0:
            u, v = float(spot_uv[0]), float(spot_uv[1])
            x0, x1 = cfg.pad + (u - cfg.mask_u) * cfg.w, cfg.pad + (u + cfg.mask_u) * cfg.w
            y0, y1 = cfg.pad + (v - cfg.mask_v) * cfg.h, cfg.pad + (v + cfg.mask_v) * cfg.h
            # The Pencil comes in over the edge nearest the arm (the game's bottom edge): hide it out
            # to the border of the margin too.
            if v + cfg.mask_v > 0.95:
                y1 = fh
            if v - cfg.mask_v < 0.05:
                y0 = 0
            self.mask = (max(0, int(round(x0))), max(0, int(round(y0))),
                         min(fw, int(round(x1))), min(fh, int(round(y1))))

    def set_corners(self, corners_hd) -> None:
        """New screen corners (e.g. from screen.Tracker); safe to call from another thread."""
        self.corners_hd = np.asarray(corners_hd, np.float32).reshape(4, 2)
        self.corners = expand_quad(self.corners_hd, self.cfg.pad / self.cfg.w, self.cfg.pad / self.cfg.h)

    def __call__(self, frame_hd: np.ndarray) -> np.ndarray:
        img = self.rect_fn(frame_hd, self.corners, size=self.work)
        if not self.cfg.color:
            img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        img = cv2.resize(img, self.cfg.full, interpolation=cv2.INTER_AREA)
        if self.mask:
            x0, y0, x1, y1 = self.mask
            img[y0:y1, x0:x1] = 0
        return img


def wrist_prep(frame_hd: np.ndarray, cfg: PrepConfig) -> np.ndarray:
    f = frame_hd
    if cfg.wrist_crop:
        x0, y0, x1, y1 = (int(v) for v in cfg.wrist_crop)
        f = f[y0:y1, x0:x1]
    f = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
    return cv2.resize(f, (cfg.wrist_w, cfg.wrist_h), interpolation=cv2.INTER_AREA)


# ---------------------------------------------------------------- sessions and labels

def load_rig() -> dict:
    return json.loads(RIG.read_text()) if RIG.exists() else {}


def key_intervals(events: list[dict], t_end: float) -> np.ndarray:
    """(n, 2) array of (key_down, key_up) times. A press still held at the end runs to t_end."""
    out, down = [], None
    for e in events:
        if e.get("kind") == "key_down" and down is None:
            down = e["t"]
        elif e.get("kind") == "key_up" and down is not None:
            out.append((down, e["t"]))
            down = None
    if down is not None:
        out.append((down, max(down, t_end)))
    return np.asarray(out, np.float64).reshape(-1, 2)


def held(t, iv: np.ndarray) -> np.ndarray:
    """Key held at each time in t (intervals are [down, up))."""
    t = np.asarray(t, np.float64)
    if len(iv) == 0:
        return np.zeros(t.shape, bool)
    k = np.searchsorted(iv[:, 0], t, side="right") - 1
    return (k >= 0) & (t < iv[np.clip(k, 0, None), 1])


def read_frame_times(path: Path) -> dict[str, np.ndarray]:
    per: dict[str, list[tuple[int, float]]] = {}
    with open(path) as fh:
        for r in csv.DictReader(fh):
            per.setdefault(r["camera"], []).append((int(r["frame"]), float(r["t"])))
    return {k: np.array([t for _, t in sorted(v)], np.float64) for k, v in per.items()}


def read_events(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in open(path) if line.strip()]
    rows.sort(key=lambda e: e["t"])
    return rows


def session_corners(folder: Path, meta: dict, rig: dict) -> tuple[list, str]:
    p = folder / "screen.json"
    if p.exists():
        d = json.loads(p.read_text())
        return d.get("corners_hd", d), "session screen.json"
    for key in ("screen", "rig_screen"):
        if isinstance(meta.get(key), dict) and meta[key].get("corners_hd"):
            return meta[key]["corners_hd"], f"meta.json {key}"
    if isinstance(meta.get("rig"), dict) and meta["rig"].get("screen", {}).get("corners_hd"):
        return meta["rig"]["screen"]["corners_hd"], "meta.json rig.screen"
    scr = rig.get("screen", {})
    if scr.get("corners_hd"):
        return scr["corners_hd"], f"rig.json now (saved {scr.get('saved', '?')})"
    raise SystemExit(f"{folder}: no screen corners (no screen.json, none in meta.json or rig.json)")


def read_session(folder, corners=None) -> dict:
    """Everything about one play.py session folder except the pictures."""
    folder = Path(folder)
    for name in ("scene.mp4", "frames.csv", "events.jsonl"):
        if not (folder / name).exists():
            raise FileNotFoundError(f"{folder}: no {name}")
    times = read_frame_times(folder / "frames.csv")
    events = read_events(folder / "events.jsonl")
    meta = json.loads((folder / "meta.json").read_text()) if (folder / "meta.json").exists() else {}
    rig = load_rig()
    ts = times.get("scene", np.zeros(0))
    readies = [e["t"] for e in events if e["kind"] == "ready"]
    ends = [e["t"] for e in events if e["kind"] == "end"]
    warn = []
    ready = readies[0] if readies else (ts[0] if len(ts) else 0.0)
    end = ends[-1] if ends else (ts[-1] if len(ts) else 0.0)
    if not readies:
        warn.append("no ready event: using the first frame")
    if not ends:
        warn.append("no end event: using the last frame")
    if corners is not None:
        c, src = corners, "--corners"
    else:
        c, src = session_corners(folder, meta, rig)
        if src.startswith("rig.json"):
            warn.append(f"screen corners from {src}, not saved with the session")
    spot = (meta.get("tap") or {}).get("spot_uv") or (rig.get("tap") or {}).get("spot_uv")
    iv = key_intervals(events, end)
    return {"name": folder.name, "path": str(folder), "times": times, "events": events, "meta": meta,
            "ready": float(ready), "end": float(end), "intervals": iv, "corners": [list(map(float, p)) for p in c],
            "corners_src": src, "spot_uv": spot, "warnings": warn}


def session_attempts(folder) -> list[dict] | None:
    """progress.py's attempts for a session (attempts.json in its folder), or None."""
    p = Path(folder) / "attempts.json"
    if not p.exists():
        return None
    att = json.loads(p.read_text()).get("attempts") or []
    return att or None


def attempt_ids(t: np.ndarray, att: list[dict] | None) -> np.ndarray:
    """Attempt number (1, 2, ...) per time; 0 outside every attempt or without attempts."""
    out = np.zeros(len(t), np.int32)
    for a in att or []:
        out[(t >= a["start"]) & (t <= a["end"])] = int(a["n"])
    return out


def death_windows(att: list[dict] | None, before: float) -> list[tuple[float, float]]:
    """(from, to) times to leave out: `before` s before each death until the next attempt starts."""
    out = []
    for a, nxt in zip(att or [], (att or [])[1:] + [None]):
        if a.get("ended") == "death" and before > 0:
            out.append((a["death_t"] - before, nxt["start"] if nxt else a["end"] + 2.0))
    return out


def find_sessions(paths) -> list[Path]:
    out = []
    for p in map(Path, paths):
        if (p / "frames.csv").exists():
            out.append(p)
        elif p.is_dir():
            out += sorted(q for q in p.iterdir() if (q / "frames.csv").exists() and (q / "scene.mp4").exists())
    seen, uniq = set(), []
    for p in out:
        if p.resolve() not in seen:
            seen.add(p.resolve())
            uniq.append(p)
    return uniq


def session_stats(s: dict) -> dict:
    ts = s["times"].get("scene", np.zeros(0))
    ts = ts[(ts >= s["ready"]) & (ts <= s["end"])]
    dt = np.diff(ts) if len(ts) > 1 else np.array([np.nan])
    iv = s["intervals"]
    iv = iv[(iv[:, 0] >= s["ready"]) & (iv[:, 0] <= s["end"])]
    dur = max(1e-9, s["end"] - s["ready"])
    hold = iv[:, 1] - iv[:, 0] if len(iv) else np.array([np.nan])
    med = float(np.median(dt))
    return {"seconds": round(dur, 1), "frames": int(len(ts)), "fps": round(1 / med, 1) if med > 0 else None,
            "frame_gap_p99_ms": round(1000 * float(np.percentile(dt, 99)), 1),
            "dropped": int(np.sum(dt > 1.5 * med)), "presses": int(len(iv)),
            "presses_per_min": round(60 * len(iv) / dur, 1), "held_share": round(float(hold.sum() / dur), 3) if len(iv) else 0.0,
            "hold_median_ms": round(1000 * float(np.median(hold)), 0) if len(iv) else None}


# ---------------------------------------------------------------- building

class WristReader:
    """Wrist frames in step with scene frame times: the latest wrist frame read at or before t."""

    def __init__(self, path: Path, times: np.ndarray, cfg: PrepConfig):
        self.cap = cv2.VideoCapture(str(path))
        self.times, self.cfg = times, cfg
        self.i = -1
        self.img = np.zeros((cfg.wrist_h, cfg.wrist_w), np.uint8)

    def at(self, t: float) -> tuple[np.ndarray, int]:
        while self.i + 1 < len(self.times) and self.times[self.i + 1] <= t:
            ok, f = self.cap.read()
            if not ok:
                break
            self.i += 1
            self.img = wrist_prep(f, self.cfg)
        return self.img, self.i


def make_tracker(corners_hd, every: int = 30):
    """screen.Tracker (follows the lit screen through a recording), or None if screen.py is missing."""
    try:
        import screen  # noqa: PLC0415
        return screen.Tracker(corners_hd, every=every)
    except Exception as e:  # noqa: BLE001
        print(f"  (no screen tracking: {e})")
        return None


def build(folders, out: Path, cfg: PrepConfig, corners=None, max_lead: float = 0.25, block_s: float = 20.0,
          quiet: bool = False, track: bool = False, drop_before_death: float = 1.0) -> Path:
    sessions = [read_session(f, corners) for f in folders]
    if not sessions:
        raise SystemExit("no sessions")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rect_name = None
    fs = open(out / "scene.u8", "wb")
    fw = open(out / "wrist.u8", "wb") if cfg.wrist else None
    T, S, F, B, A, WF, SH = [], [], [], [], [], [], []
    info = []
    t_start = time.time()
    for s in sessions:
        ts = s["times"].get("scene")
        if ts is None or len(ts) == 0:
            print(f"  {s['name']}: no scene frames, skipped")
            continue
        si = len(info)  # session number as stored (skipped sessions take none)
        keep = (ts >= s["ready"]) & (ts <= s["end"] - max_lead)
        att = session_attempts(s["path"])
        n_death = 0
        for a, b in death_windows(att, drop_before_death):
            m = (ts >= a) & (ts < b) & keep
            n_death += int(m.sum())
            keep &= ~m
        aid = attempt_ids(ts, att)
        prep = ScenePrep(cfg, s["corners"], s["spot_uv"])
        rect_name = prep.rect_name
        tracker = make_tracker(s["corners"]) if track else None
        # 20 s blocks; a last block shorter than half of one joins the one before
        n_blocks = max(1, int(round((s["end"] - s["ready"]) / block_s)))
        cap = cv2.VideoCapture(str(Path(s["path"]) / "scene.mp4"))
        wr = None
        if cfg.wrist:
            wt = s["times"].get("wrist")
            if wt is None or not (Path(s["path"]) / "wrist.mp4").exists():
                raise SystemExit(f"{s['name']}: --wrist but no wrist video")
            wr = WristReader(Path(s["path"]) / "wrist.mp4", wt, cfg)
        n_kept, i, short = 0, 0, False
        while i < len(ts) and ts[i] <= s["end"]:
            if keep[i]:
                ok, frame = cap.read()
                if not ok:
                    short = True
                    break
                if tracker is not None:
                    c = tracker.update(frame, n_kept)
                    if not np.array_equal(c, prep.corners_hd):
                        prep.set_corners(c)
                    SH.append(np.asarray(c, float).reshape(4, 2).mean(0) - np.asarray(s["corners"], float).mean(0))
                fs.write(np.ascontiguousarray(prep(frame)).tobytes())
                if wr is not None:
                    img, wi = wr.at(ts[i])
                    fw.write(np.ascontiguousarray(img).tobytes())
                    WF.append(wi)
                T.append(ts[i]); S.append(si); F.append(i); A.append(int(aid[i]))
                B.append(min(int((ts[i] - s["ready"]) // block_s), n_blocks - 1))
                n_kept += 1
            elif not cap.grab():
                short = True
                break
            i += 1
        n_video = i
        if short:
            print(f"  {s['name']}: video ended after {n_video} of {len(ts)} frames in frames.csv")
        st = session_stats(s)
        if att:
            st["attempts"] = len(att)
            st["deaths"] = sum(a.get("ended") == "death" for a in att)
            st["best_pct"] = max(a.get("max_pct", 0) for a in att)
            st["death_frames_dropped"] = n_death
        if tracker is not None and n_kept:
            sh = np.array(SH[-n_kept:])
            st["screen_shift_px_max"] = round(float(np.abs(sh).max()), 1)
            st["screen_finds"] = tracker.finds
        info.append({"name": s["name"], "path": s["path"], "ready": s["ready"], "end": s["end"],
                     "intervals": s["intervals"].tolist(), "corners": s["corners"], "corners_src": s["corners_src"],
                     "spot_uv": s["spot_uv"], "n_frames": n_kept, "video_frames_read": n_video, "stats": st,
                     "attempts": att, "warnings": s["warnings"]})
        if not quiet:
            print(f"  {s['name']}: {n_kept} frames, {st['seconds']} s, {st['fps']} fps, {st['dropped']} dropped, "
                  f"{st['presses']} presses ({st['presses_per_min']}/min, held {100 * st['held_share']:.0f}% of the time)"
                  + (f", screen moved up to {st['screen_shift_px_max']} px" if "screen_shift_px_max" in st else "")
                  + (f"\n    {st['attempts']} attempts ({st['deaths']} deaths, best {st['best_pct']}%); "
                     f"{st['death_frames_dropped']} frames before deaths left out" if att else "\n    no attempts.json (run progress.py on it): no attempts, nothing left out")
                  + "".join(f"\n    warning: {w}" for w in s["warnings"]))
    fs.close()
    if fw:
        fw.close()
    cfg_d = asdict(cfg)
    cfg_d["rectifier"] = rect_name or cfg.rectifier
    np.savez(out / "index.npz", t=np.array(T, np.float64), session=np.array(S, np.int32), frame=np.array(F, np.int32),
             block=np.array(B, np.int32), attempt=np.array(A, np.int32),
             wrist_frame=np.array(WF if WF else [-1] * len(T), np.int32),
             screen_shift=np.array(SH if SH else np.zeros((len(T), 2)), np.float32))
    meta = {"built": time.strftime("%Y-%m-%d %H:%M:%S"), "prep": cfg_d, "max_lead": max_lead, "block_s": block_s,
            "n": len(T), "track_screen": bool(track), "drop_before_death": drop_before_death, "sessions": info}
    (out / "meta.json").write_text(json.dumps(meta, indent=1))
    if not quiet:
        mb = (out / "scene.u8").stat().st_size / 1e6
        print(f"{len(T)} frames from {len(info)} sessions in {time.time() - t_start:.0f} s, {mb:.0f} MB, "
              f"straightened with {cfg_d['rectifier']} -> {out}")
    return out


# ---------------------------------------------------------------- reading a built dataset

class Data:
    """A built dataset, memory-mapped."""

    def __init__(self, root):
        self.root = Path(root)
        self.meta = json.loads((self.root / "meta.json").read_text())
        self.cfg = PrepConfig(**self.meta["prep"])
        idx = np.load(self.root / "index.npz")
        self.t, self.session, self.frame, self.block = idx["t"], idx["session"], idx["frame"], idx["block"]
        self.attempt = idx["attempt"] if "attempt" in idx.files else np.zeros(len(self.t), np.int32)
        self.n = len(self.t)
        fw, fh = self.cfg.full
        shape = (self.n, fh, fw) + ((3,) if self.cfg.color else ())
        self.scene = np.memmap(self.root / "scene.u8", np.uint8, "r", shape=shape) if self.n else np.zeros(shape, np.uint8)
        self.wrist = None
        if self.cfg.wrist:
            self.wrist = np.memmap(self.root / "wrist.u8", np.uint8, "r", shape=(self.n, self.cfg.wrist_h, self.cfg.wrist_w))
        # stacks never reach back past a session's start or a gap (frames left out before a death)
        cut = (np.diff(self.session) != 0) | (np.diff(self.t) > 0.5) if self.n else np.zeros(0, bool)
        starts = np.r_[0, np.flatnonzero(cut) + 1] if self.n else np.zeros(0, int)
        self.first = np.repeat(starts, np.diff(np.r_[starts, self.n])) if self.n else np.zeros(0, int)
        self.sessions = self.meta["sessions"]
        self.iv = [np.asarray(s["intervals"], np.float64).reshape(-1, 2) for s in self.sessions]

    def labels(self, leads, idx=None) -> np.ndarray:
        """(n, len(leads)) float32: the human's key held at t + lead."""
        idx = np.arange(self.n) if idx is None else np.asarray(idx)
        y = np.zeros((len(idx), len(leads)), np.float32)
        for si in np.unique(self.session[idx]):
            m = self.session[idx] == si
            for j, lead in enumerate(leads):
                y[m, j] = held(self.t[idx[m]] + lead, self.iv[si])
        return y

    def stack_idx(self, idx, k: int, stride: int = 1) -> np.ndarray:
        """(n, k) frame indices, oldest first; before a session's first frame, its first frame."""
        idx = np.asarray(idx)
        offs = np.arange(k - 1, -1, -1) * stride
        return np.maximum(idx[:, None] - offs[None, :], self.first[idx][:, None])

    def batch(self, idx, k: int, stride: int = 1, crop="center", rng=None):
        """uint8 (n, k*C, h, w) scene stacks [and (n, k, wh, ww) wrist stacks]. crop: center or random."""
        si = self.stack_idx(idx, k, stride)
        x = self.scene[si.ravel()]  # (n*k, H, W[, 3])
        cfg = self.cfg
        n = len(idx)
        if cfg.color:
            x = x.reshape(n, k, x.shape[1], x.shape[2], 3).transpose(0, 1, 4, 2, 3).reshape(n, k * 3, x.shape[1], x.shape[2])
        else:
            x = x.reshape(n, k, x.shape[1], x.shape[2])
        p = cfg.pad
        if crop == "random" and p > 0:
            rng = rng or np.random.default_rng()
            oy = rng.integers(0, 2 * p + 1, n)
            ox = rng.integers(0, 2 * p + 1, n)
            out = np.empty((n, x.shape[1], cfg.h, cfg.w), np.uint8)
            for i in range(n):
                out[i] = x[i, :, oy[i]:oy[i] + cfg.h, ox[i]:ox[i] + cfg.w]
            x = out
        else:
            x = np.ascontiguousarray(x[:, :, p:p + cfg.h, p:p + cfg.w])
        w = None
        if self.wrist is not None:
            w = self.wrist[si.ravel()].reshape(n, k, cfg.wrist_h, cfg.wrist_w)
        return x, w


def split(data: Data, val_every: int = 5, val_offset: int = 2, guard: float = 1.0, val_sessions=None,
          by: str = "auto"):
    """Train and validation frame indices by contiguous stretches, never single frames.
    by="blocks": every val_every-th 20 s block (counted across sessions in time order) is validation;
    by="attempts": every val_every-th attempt (from progress.py); "auto": attempts when every session
    has them and there are at least 2*val_every, else blocks. Training frames within `guard` s of
    validation are dropped (labels look ahead, stacks look back). val_sessions: whole sessions
    (names) as validation instead."""
    names = [s["name"] for s in data.sessions]
    is_val = np.zeros(data.n, bool)
    if by == "auto":
        n_att = len({(int(s), int(a)) for s, a in zip(data.session, data.attempt) if a > 0})
        have = all(s.get("attempts") for s in data.sessions)
        by = "attempts" if have and n_att >= 2 * val_every else "blocks"
    data.split_by = "sessions" if val_sessions else by
    if val_sessions:
        want = set(val_sessions)
        for si, nm in enumerate(names):
            if nm in want:
                is_val |= data.session == si
    else:
        unit = data.attempt if by == "attempts" else data.block
        keys = sorted({(int(s), int(b)) for s, b in zip(data.session, unit) if by == "blocks" or b > 0})
        val_keys = {kb for j, kb in enumerate(keys) if j % val_every == val_offset % val_every}
        if not val_keys and keys:
            val_keys = {keys[len(keys) // 2]}
        key_arr = data.session.astype(np.int64) * 1_000_000 + unit
        is_val = np.isin(key_arr, [s * 1_000_000 + b for s, b in val_keys])
    train = ~is_val
    for si in np.unique(data.session):
        m = data.session == si
        tv = data.t[m & is_val]
        if len(tv) == 0:
            continue
        # drop training frames near any validation frame of the same session
        tt = data.t[m]
        j = np.searchsorted(tv, tt)
        d1 = np.abs(tt - tv[np.clip(j - 1, 0, len(tv) - 1)])
        d2 = np.abs(tv[np.clip(j, 0, len(tv) - 1)] - tt)
        near = np.minimum(d1, d2) < guard
        train[np.flatnonzero(m)[near & ~is_val[m]]] = False
    return np.flatnonzero(train), np.flatnonzero(is_val)


def segments(data: Data, idx, max_gap: float = 0.5) -> list[np.ndarray]:
    """Split sorted frame indices into runs of the same session without gaps longer than max_gap."""
    idx = np.sort(np.asarray(idx))
    if len(idx) == 0:
        return []
    cut = (np.diff(data.session[idx]) != 0) | (np.diff(data.t[idx]) > max_gap) | (np.diff(idx) != 1)
    return np.split(idx, np.flatnonzero(cut) + 1)


# ---------------------------------------------------------------- preview

def preview(data: Data, n: int = 24, lead: float = 0.0, path: Path | None = None) -> Path:
    """A grid of n frames spread over the dataset (the model's centre crop, with the margin shown
    darker), red frame = key held at t + lead."""
    path = Path(path or data.root / "preview.jpg")
    if data.n == 0:
        raise SystemExit("empty dataset")
    pick = np.linspace(0, data.n - 1, n).astype(int)
    y = data.labels([lead], pick)[:, 0]
    cfg = data.cfg
    tiles = []
    for i, yi in zip(pick, y):
        img = np.array(data.scene[i])
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        p = cfg.pad
        dark = (img * 0.45).astype(np.uint8)
        dark[p:p + cfg.h, p:p + cfg.w] = img[p:p + cfg.h, p:p + cfg.w]
        img = cv2.resize(dark, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST)
        col = (0, 0, 255) if yi else (90, 90, 90)
        cv2.rectangle(img, (0, 0), (img.shape[1] - 1, img.shape[0] - 1), col, 3)
        s = data.sessions[data.session[i]]
        cv2.putText(img, f"{s['name'][-6:]} {data.t[i] - s['ready']:6.1f}s", (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.4,
                    (0, 255, 255), 1, cv2.LINE_AA)
        tiles.append(img)
    cols = 6
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    rows = [cv2.hconcat(tiles[r:r + cols]) for r in range(0, len(tiles), cols)]
    cv2.imwrite(str(path), cv2.vconcat(rows))
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", help="session folders, or folders holding sessions (e.g. runs/play)")
    ap.add_argument("--name", default=None, help="dataset folder name under runs/datasets (default: the time)")
    ap.add_argument("--out", default=None, help="full output folder (overrides --name)")
    ap.add_argument("--exclude", default="", help="comma-separated session names to leave out")
    ap.add_argument("--size", default="160x112", help="model input WxH (the game screen only)")
    ap.add_argument("--pad", type=int, default=8, help="margin kept round the screen for shift augmentation")
    ap.add_argument("--color", action="store_true", help="keep colour (3x the size)")
    ap.add_argument("--no-mask", action="store_true", help="do not hide the box round the tap spot")
    ap.add_argument("--rectifier", default="auto", choices=["auto", "screen", "fallback"])
    ap.add_argument("--corners", default=None, help="JSON list of 4 [x, y] screen corners (TL, TR, BR, BL) for every session")
    ap.add_argument("--wrist", action="store_true", help="also store the wrist view")
    ap.add_argument("--wrist-crop", default=None, help="x0,y0,x1,y1 of the wrist picture to keep (default all)")
    ap.add_argument("--block", type=float, default=20.0, help="seconds per block for splits")
    ap.add_argument("--drop-before-death", type=float, default=1.0,
                    help="s before each death left out (needs attempts.json from progress.py; 0 = keep all)")
    ap.add_argument("--track-screen", action="store_true",
                    help="follow the screen's corners through each session with screen.Tracker (every 30 frames)")
    ap.add_argument("--preview", type=int, default=24, help="frames in preview.jpg (0 = none)")
    args = ap.parse_args()

    w, h = (int(v) for v in args.size.lower().split("x"))
    cfg = PrepConfig(w=w, h=h, pad=args.pad, color=args.color, rectifier=args.rectifier, wrist=args.wrist,
                     wrist_crop=[int(v) for v in args.wrist_crop.split(",")] if args.wrist_crop else None)
    if args.no_mask:
        cfg.mask_u = cfg.mask_v = 0.0
    folders = [f for f in find_sessions(args.paths) if f.name not in set(filter(None, args.exclude.split(",")))]
    if not folders:
        sys.exit(f"no sessions (folders with frames.csv and scene.mp4) in {args.paths}")
    out = Path(args.out) if args.out else HERE / "runs" / "datasets" / (args.name or time.strftime("%Y%m%d_%H%M%S"))
    print(f"{len(folders)} sessions -> {out}")
    corners = json.loads(args.corners) if args.corners else None
    build(folders, out, cfg, corners=corners, block_s=args.block, track=args.track_screen,
          drop_before_death=args.drop_before_death)
    if args.preview:
        print(f"preview: {preview(Data(out), args.preview)}")


if __name__ == "__main__":
    main()
