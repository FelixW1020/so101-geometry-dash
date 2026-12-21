"""Run the press classifier: on a recorded session (replay, no hardware) or live (cameras, then the arm).

    source ~/so101/config.sh
    $PY policy.py --model runs/models/M --replay runs/play/S              # real speed; scored against the human
    $PY policy.py --model runs/models/M --replay runs/play/S --speed 0    # as fast as it goes
    $PY policy.py --model runs/models/M --replay runs/play/S --dry-run    # also print every press and lift
    $PY policy.py --model runs/models/M --live --no-arm --seconds 60      # cameras only: decisions logged, arm untouched
    $PY policy.py --model runs/models/M --live                            # the arm plays (asks first; Esc ends)

Every scene frame: the screen straightened exactly as dataset.py does, the last K pictures stacked, the
model's probability that the human would be holding the key `lead` s later, then hysteresis (press when
p > hi, let go when p < lo, held at least --min-hold and at most --max-hold s).

The lead: frames.csv times are when each frame was read, so the camera's own delay is already inside
the training pairs, and the human's key presses went through the same ~56 ms of arm motion that the
policy's will. What the policy adds is its own reaction time, from the frame being read to the decision
(straightening + the network: 1-3 ms; live, also the camera thread's video encoding when recording).
So the lead that lines its presses up with the human's is that reaction time plus the model's own
median timing error at that lead (measured on validation): about 0-0.02 s, stored by train.py as
suggested_lead (the default here). Not camera delay + arm delay: on fake sessions lead 0.12 pressed
~115 ms early. The model has outputs for leads 0-0.2 s; --lead picks any (between two outputs it
interpolates), and every replay prints the whole sweep and the lead where the median error crosses zero.

Replay: reads scene.mp4 with frames.csv's times between `ready` and `end`, runs the policy (at the
recorded pace, or faster), then compares its presses with the human's key_down times: onsets at
"action time" (frame time + its own measured decision delay, as in live play), the error in ms
(positive = later than the human), false presses per minute and missed presses, for every lead.
Output, runs/policy/replay_<session>_<time>/: decisions.csv, report.json, plot.png.

Live: the same start as play.py (above the tap spot, down to hover, play.Tapper following the
decisions with setting B's motion), cameras through cams.Cam. Writes runs/policy/<time>/ like a
play.py session (scene.mp4 unless --no-record, frames.csv, events.jsonl with policy_down/policy_up
instead of key_down/key_up, meta.json) plus decisions.csv. Safety: releases if no new camera frame for
0.25 s, never holds longer than --max-hold, stops on Esc or Ctrl-C and lifts 3 cm like play.py.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from collections import deque
from pathlib import Path

import cv2
import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from dataset import PrepConfig, ScenePrep, WristReader, held, load_rig, make_tracker, read_session, wrist_prep  # noqa: E402
from net import load, pick_device  # noqa: E402
from timing import Hysteresis, auc, evaluate, interp_heads  # noqa: E402


class Policy:
    """Frame in, press decision out. Same picture preparation as the dataset."""

    def __init__(self, model, ck: dict, report: dict | None, device, corners, spot_uv=None, lead=None,
                 hi=None, lo=None, min_hold: float = 0.05, max_hold: float = 2.5):
        self.model, self.device = model, torch.device(device)
        self.cfg = ck["cfg"]
        self.k, self.stride = int(self.cfg["k"]), int(self.cfg.get("stride", 1))
        self.prep_cfg = PrepConfig(**ck["prep"])
        self.prep = ScenePrep(self.prep_cfg, corners, spot_uv)
        self.leads = list(self.cfg["leads"])
        self.report = report or {}
        self.lead = float(lead if lead is not None else self.report.get("suggested_lead", 0.03))
        th = self.thresholds(self.lead)
        self.hi = float(hi if hi is not None else th[0])
        self.lo = float(lo if lo is not None else th[1])
        self.cli_thresholds = hi is not None or lo is not None  # then the replay sweep uses them for every lead
        self.model_dir = ""
        self.min_hold, self.max_hold = min_hold, max_hold
        self.hyst = Hysteresis(self.hi, self.lo, min_hold, max_hold)
        n = (self.k - 1) * self.stride + 1
        self.buf: deque = deque(maxlen=n)
        self.wbuf: deque = deque(maxlen=n)
        self.uses_wrist = bool(self.cfg.get("wrist"))

    @classmethod
    def from_dir(cls, model_dir, device: str = "auto", corners=None, spot_uv=None, **kw) -> "Policy":
        model_dir = Path(model_dir)
        path = model_dir if model_dir.suffix == ".pt" else model_dir / "model.pt"
        rep_path = path.parent / "report.json"
        report = json.loads(rep_path.read_text()) if rep_path.exists() else {}
        dev = pick_device(report.get("device_live", "auto") if device == "auto" else device)
        model, ck = load(path, dev)
        rig = load_rig()
        kw_model_dir = str(path.parent)
        if corners is None:
            corners = rig["screen"]["corners_hd"]
        if spot_uv is None:
            spot_uv = (rig.get("tap") or {}).get("spot_uv")
        pol = cls(model, ck, report, dev, corners, spot_uv, **kw)
        pol.model_dir = kw_model_dir
        return pol

    def thresholds(self, lead: float) -> tuple[float, float]:
        heads = self.report.get("heads") or []
        if not heads:
            return 0.6, 0.4
        h = min(heads, key=lambda r: abs(r["lead"] - lead))
        return h.get("hi", 0.6), h.get("lo", 0.4)

    def reset(self) -> None:
        self.buf.clear()
        self.wbuf.clear()
        self.hyst = Hysteresis(self.hi, self.lo, self.min_hold, self.max_hold)

    def _stack(self, buf) -> np.ndarray:
        n = len(buf)
        return np.stack([buf[max(0, n - 1 - j * self.stride)] for j in range(self.k - 1, -1, -1)])

    def infer(self, frame_hd: np.ndarray, wrist_hd=None, wrist_img=None) -> np.ndarray:
        """Probabilities for every lead from one new frame (pushed onto the stack)."""
        c, p = self.prep_cfg, self.prep_cfg.pad
        self.buf.append(self.prep(frame_hd))
        x = self._stack(self.buf)[:, p:p + c.h, p:p + c.w]
        if c.color:
            x = x.transpose(0, 3, 1, 2).reshape(-1, c.h, c.w)
        xt = torch.from_numpy(np.ascontiguousarray(x)[None]).to(self.device).float().div_(255)
        wt = None
        if self.uses_wrist:
            if wrist_img is None:
                wrist_img = wrist_prep(wrist_hd, c) if wrist_hd is not None else np.zeros((c.wrist_h, c.wrist_w), np.uint8)
            self.wbuf.append(wrist_img)
            wt = torch.from_numpy(self._stack(self.wbuf)[None]).to(self.device).float().div_(255)
        with torch.inference_mode():
            return torch.sigmoid(self.model(xt, wt))[0].float().cpu().numpy()

    def step(self, frame_hd: np.ndarray, t_frame: float, wrist_hd=None, wrist_img=None) -> dict:
        t0 = time.perf_counter()
        probs = self.infer(frame_hd, wrist_hd, wrist_img)
        p = float(interp_heads(probs, self.leads, self.lead))
        was = self.hyst.on
        on = self.hyst.update(t_frame, p)
        return {"t_frame": t_frame, "probs": probs, "p": p, "on": on, "changed": on != was,
                "d": time.perf_counter() - t0}


def warmup(pol: Policy, n: int = 10) -> None:
    """A few decisions on a made-up frame, so the first real one is not slow (the first call on MPS
    takes ~0.3 s), then a clean start."""
    frame = np.zeros((720, 1280, 3), np.uint8)
    for i in range(n):
        pol.step(frame, float(i) / 30)
    pol.reset()


def benchmark(pol: Policy, n: int = 60) -> float:
    """Median seconds per decision (straighten + network) on a made-up 1280x720 frame."""
    frame = np.random.default_rng(0).integers(0, 255, (720, 1280, 3), dtype=np.uint8)
    ds = []
    for i in range(n + 10):
        r = pol.step(frame, float(i) / 30)
        if i >= 10:
            ds.append(r["d"])
    pol.reset()
    return float(np.median(ds))


# ---------------------------------------------------------------- replay

def replay(args) -> dict:
    s = read_session(args.replay, corners=json.loads(args.corners) if args.corners else None)
    pol = Policy.from_dir(args.model, device=args.device, corners=s["corners"], spot_uv=s["spot_uv"], lead=args.lead,
                          hi=args.hi, lo=args.lo, min_hold=args.min_hold, max_hold=args.max_hold)
    warmup(pol)
    folder = Path(s["path"])
    ts = s["times"]["scene"]
    cap = cv2.VideoCapture(str(folder / "scene.mp4"))
    wr = None
    if pol.uses_wrist:
        wr = WristReader(folder / "wrist.mp4", s["times"]["wrist"], pol.prep_cfg)
    print(f"replay {s['name']}: {len(ts)} frames, ready->end {s['end'] - s['ready']:.0f} s, {len(s['intervals'])} human presses; "
          f"lead {pol.lead:.3f} s, hi {pol.hi:.2f} lo {pol.lo:.2f}, device {pol.device}, corners from {s['corners_src']}"
          + ("" if args.speed <= 0 else f", speed x{args.speed:g}"))
    for w in s["warnings"]:
        print(f"  warning: {w}")
    tracker = make_tracker(s["corners"]) if args.track_screen else None
    rows = []
    wall0 = t_first = None
    t_print = time.time()
    n_seen = 0
    for i, t in enumerate(ts):
        if t > s["end"]:
            break
        if t < s["ready"]:
            if not cap.grab():
                break
            continue
        ok, frame = cap.read()
        if not ok:
            print(f"  video ended at frame {i} of {len(ts)}")
            break
        if args.speed > 0:
            if wall0 is None:
                wall0, t_first = time.perf_counter(), t
            wait = wall0 + (t - t_first) / args.speed - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
        wimg = wr.at(t)[0] if wr is not None else None
        if tracker is not None:  # (live, this runs in its own thread; here it is left out of the decision time)
            pol.prep.set_corners(tracker.update(frame, n_seen))
        n_seen += 1
        r = pol.step(frame, float(t), wrist_img=wimg)
        rows.append(r)
        if args.dry_run and r["changed"]:
            print(f"  {t - s['ready']:8.3f} s  {'PRESS' if r['on'] else 'lift '}  p={r['p']:.2f}  ({1000 * r['d']:.1f} ms)")
        elif not args.dry_run and time.time() - t_print > 10:
            t_print = time.time()
            print(f"  {t - s['ready']:6.0f} s of {s['end'] - s['ready']:.0f}", flush=True)
    if not rows:
        raise SystemExit("no frames between ready and end")
    if tracker is not None:
        print(f"  screen tracking: {tracker.finds} finds, corners moved {np.round(tracker.shift_px.mean(0), 1).tolist()} px on average")
    out = Path(args.out) if args.out else HERE / "runs" / "policy" / f"replay_{s['name']}_{time.strftime('%Y%m%d_%H%M%S')}"
    res = score_replay(pol, s, rows, out)
    return res


def score_replay(pol: Policy, s: dict, rows: list[dict], out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    T = np.array([r["t_frame"] for r in rows])
    P = np.stack([r["probs"] for r in rows])
    p_used = np.array([r["p"] for r in rows])
    D = np.array([r["d"] for r in rows])
    d_med = float(np.median(D))
    human = s["intervals"][:, 0] if len(s["intervals"]) else np.zeros(0)
    kw = {"min_hold": pol.min_hold, "max_hold": pol.max_hold}
    series = lambda p: [(T, p, human)]  # noqa: E731
    run = evaluate(series(p_used), d_med, pol.hi, pol.lo, **kw)
    run_model = evaluate(series(p_used), pol.lead, pol.hi, pol.lo, **kw)
    sweep = []
    for j, lead in enumerate(pol.leads):
        hi, lo = (pol.hi, pol.lo) if pol.cli_thresholds else pol.thresholds(lead)
        y = held(T + lead, s["intervals"])
        sweep.append({"lead": lead, "hi": hi, "lo": lo, "auc": round(auc(y, P[:, j]), 4),
                      "action": evaluate(series(P[:, j]), d_med, hi, lo, **kw),
                      "model": evaluate(series(P[:, j]), lead, hi, lo, **kw)})
    gaps = np.diff(T)
    res_lead = lined_up_lead(sweep)
    res = {"session": s["path"], "model": pol.model_dir, "lead": pol.lead, "lead_lined_up": res_lead, "hi": pol.hi, "lo": pol.lo,
           "frames": int(len(T)), "fps": round(1 / float(np.median(gaps)), 2) if len(gaps) else None,
           "decision_ms": {"median": round(1000 * d_med, 2), "p90": round(1000 * float(np.percentile(D, 90)), 2),
                           "max": round(1000 * float(D.max()), 2)},
           "run": run, "run_model_time": run_model, "sweep": sweep, "corners_src": s["corners_src"]}
    with open(out / "decisions.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["t_frame", "t_rel", "d_ms", "p", "on"] + [f"p_{lead:.2f}" for lead in pol.leads])
        for r in rows:
            w.writerow([f"{r['t_frame']:.4f}", f"{r['t_frame'] - s['ready']:.4f}", f"{1000 * r['d']:.2f}", f"{r['p']:.4f}",
                        int(r["on"])] + [f"{v:.4f}" for v in r["probs"]])
    (out / "report.json").write_text(json.dumps(res, indent=1))
    try:
        plot_replay(out / "plot.png", T - s["ready"], p_used, held(T + pol.lead, s["intervals"]),
                    np.array([r["on"] for r in rows]), human - s["ready"], pol)
    except Exception as e:  # noqa: BLE001  (a plot is a nicety)
        print(f"  (no plot: {e})")
    print_replay(res)
    print(f"saved {out}")
    return res


def lined_up_lead(sweep: list[dict]) -> float | None:
    """The lead at which the median onset error at action time crosses zero: linear between the two
    outputs on either side, or extrapolated from the nearest two (then it may lie outside the outputs'
    range). Only outputs that matched at least half the human's presses count."""
    pts = [(r["lead"], r["action"]["err_median_ms"]) for r in sweep
           if "err_median_ms" in r["action"] and r["action"]["matched"] >= 0.5 * max(1, r["action"]["human"])]
    if len(pts) < 2:
        return None
    for (l0, e0), (l1, e1) in zip(pts, pts[1:]):
        if e0 == 0:
            return round(l0, 3)
        if (e0 > 0) != (e1 > 0):
            return round(l0 + (l1 - l0) * e0 / (e0 - e1), 3)
    (l0, e0), (l1, e1) = (pts[0], pts[1]) if pts[0][1] < 0 else (pts[-2], pts[-1])
    if e0 == e1:
        return None
    return round(l0 + (l1 - l0) * e0 / (e0 - e1), 3)


def print_replay(res: dict) -> None:
    r = res["run"]
    print(f"decision delay: median {res['decision_ms']['median']:.1f} ms, p90 {res['decision_ms']['p90']:.1f}, "
          f"max {res['decision_ms']['max']:.1f} ({res['fps']} fps)")
    print(f"this run (lead {res['lead']:.3f} s, hi {res['hi']:.2f}, lo {res['lo']:.2f}): {r['matched']} of {r['human']} human "
          f"presses matched, {r['missed']} missed, {r['false']} false ({r['false_per_min']}/min); onset error at action "
          f"time: median {r.get('err_median_ms', float('nan')):+.0f} ms, 10-90% {r.get('err_p10_ms', float('nan')):+.0f} to "
          f"{r.get('err_p90_ms', float('nan')):+.0f}, within 33 ms {100 * r.get('within_33ms', 0):.0f}%")
    print("lead sweep (action time = frame time + measured delay; model time = frame time + lead):")
    print("   lead   hi   lo    AUC  matched missed false/min  err@action  err@model")
    for row in res["sweep"]:
        a, m = row["action"], row["model"]
        print(f"  {row['lead']:5.3f} {row['hi']:.2f} {row['lo']:.2f} {row['auc']:6.3f}  {a['matched']:3d}/{a['human']:<3d} {a['missed']:5d}"
              f" {a['false_per_min']:9.2f}  {a.get('err_median_ms', float('nan')):+8.0f} ms {m.get('err_median_ms', float('nan')):+8.0f} ms")
    lu = res.get("lead_lined_up")
    if lu is not None:
        leads = [r["lead"] for r in res["sweep"]]
        where = "" if leads[0] <= lu <= leads[-1] else f" (outside the outputs' {leads[0]:g}-{leads[-1]:g} s: use the nearest)"
        print(f"the median press lands on the human's at lead ~{lu:+.3f} s with this replay's decision delay{where}")


def plot_replay(path: Path, t, p, y, on, human, pol: Policy, chunk: float = 30.0) -> None:
    import matplotlib  # noqa: PLC0415
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: PLC0415
    n = int(min(4, math.ceil((t[-1] - t[0]) / chunk)))
    fig, axes = plt.subplots(n, 1, figsize=(12, 2.2 * n), squeeze=False)
    for k in range(n):
        ax = axes[k, 0]
        a, b = t[0] + k * chunk, t[0] + (k + 1) * chunk
        m = (t >= a) & (t < b)
        ax.fill_between(t[m], 0, y[m] * 1.0, step="post", color="#cfd8e3", label=f"human key at t+{pol.lead:.2f}s")
        ax.plot(t[m], p[m], color="#1f5fa8", lw=1, label="p")
        ax.step(t[m], on[m] * 0.5, where="post", color="#d1495b", lw=1, label="policy pressing")
        hm = (human >= a) & (human < b)
        ax.plot(human[hm], np.full(hm.sum(), 1.04), "v", color="#333333", ms=4, label="human key_down")
        ax.axhline(pol.hi, color="#888888", lw=0.5, ls="--")
        ax.axhline(pol.lo, color="#888888", lw=0.5, ls=":")
        ax.set_xlim(a, min(b, t[-1]))
        ax.set_ylim(-0.02, 1.1)
        ax.set_ylabel("p")
        if k == 0:
            ax.legend(loc="upper right", fontsize=7, ncol=5)
    axes[-1, 0].set_xlabel("seconds after ready")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


# ---------------------------------------------------------------- live

def live(args) -> None:
    from cams import Cam  # noqa: PLC0415
    from play import Log  # noqa: PLC0415  (import only: play.py opens nothing at import)
    from snap import camera_indices  # noqa: PLC0415

    rig = load_rig()
    tap = rig.get("tap") or {}
    pol = Policy.from_dir(args.model, device=args.device, lead=args.lead, hi=args.hi, lo=args.lo,
                          corners=json.loads(args.corners) if args.corners else None,
                          min_hold=args.min_hold, max_hold=args.max_hold)
    warmup(pol)
    use_arm = not args.no_arm
    if use_arm:
        if not tap or not rig.get("stylus_held"):
            sys.exit("Needs tap poses (tap_setup.py) and the stylus held (arm.py grip).")
        from tap_test import poses  # noqa: PLC0415
        hover, press, above = poses(tap, args.hover, args.press, args.settle)
        s_above = -args.settle / (args.hover + args.press)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out = Path(args.out) if args.out else HERE / "runs" / "policy" / stamp
    out.mkdir(parents=True, exist_ok=True)
    log = Log(out / "events.jsonl")
    meta = {"started": stamp, "mode": "live" if use_arm else "shadow (no arm)", "args": vars(args), "model": str(args.model),
            "lead": pol.lead, "hi": pol.hi, "lo": pol.lo, "tap": tap,
            "screen": {**(rig.get("screen") or {}), "corners_hd": pol.prep.corners_hd.tolist()},
            "s_above": s_above if use_arm else None}
    (out / "meta.json").write_text(json.dumps(meta, indent=1))
    print(f"policy: lead {pol.lead:.3f} s, hi {pol.hi:.2f}, lo {pol.lo:.2f}, device {pol.device}; output {out}")

    idx = camera_indices()
    if "scene" not in idx or (pol.uses_wrist and "wrist" not in idx):
        sys.exit(f"cameras not found: {idx}")
    rec = not args.no_record
    cams = [Cam("scene", idx["scene"], out / "scene.mp4" if rec else None)]
    if pol.uses_wrist or args.record_wrist:
        cams.append(Cam("wrist", idx["wrist"], out / "wrist.mp4" if rec else None))
    for c in cams:
        c.start()
    t_wait = time.time() + 5
    while cams[0].latest is None and time.time() < t_wait:
        time.sleep(0.01)
    if cams[0].latest is None:
        for c in cams:
            c.stopping = True
        sys.exit("no picture from the scene camera")

    import threading  # noqa: PLC0415
    done = threading.Event()
    arm = tapper = listener = None
    dec = open(out / "decisions.csv", "w", newline="")
    dw = csv.writer(dec)
    dw.writerow(["t_frame", "t_decided", "d_ms", "p", "on"] + [f"p_{lead:.2f}" for lead in pol.leads])
    ds, n_frames, presses = [], 0, 0
    try:
        if use_arm:
            if not args.yes:
                ans = input("The arm will go above the tap spot, down to hover, and then press by itself. Type go: ")
                if ans.strip().lower() != "go":
                    raise SystemExit("not started")
            from arm import Arm  # noqa: PLC0415
            from play import Tapper  # noqa: PLC0415
            from tap_test import measured_height  # noqa: PLC0415
            arm = Arm()
            arm.start()
            arm.check_heat()
            log("approach")
            arm.move_raw(above, "above the tap spot", speed=150)
            arm.move_raw(hover, "to hover", speed=150)
            time.sleep(0.5)
            log("ready", h_meas=round(measured_height(arm), 3))
            tapper = Tapper(arm, hover, press, above, log, s_above, args.press_ms, args.release_ms,
                            args.settle_ms, args.min_hold)
            tapper.start()
        else:
            log("ready")

        if args.no_keyboard:
            print("Running. Ctrl-C ends.", flush=True)
        else:
            try:
                from pynput import keyboard  # noqa: PLC0415

                def on_press(key):
                    if key == keyboard.Key.esc:
                        done.set()
                listener = keyboard.Listener(on_press=on_press)
                listener.start()
                print("Running. Esc (or Ctrl-C) ends.", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"(no Esc key: {e}; Ctrl-C ends)", flush=True)

        scene = cams[0]
        wrist = cams[1] if len(cams) > 1 else None
        if args.track_screen:
            tracker = make_tracker(pol.prep.corners_hd)
            if tracker is not None:
                def follow():  # once a second, off the decision path (a find takes ~25 ms)
                    while not done.is_set():
                        f = scene.latest
                        if f is not None:
                            c = tracker.update(f, 0)
                            if not np.allclose(c, pol.prep.corners_hd):
                                pol.prep.set_corners(c)
                                log("screen_moved", corners=np.round(np.asarray(c, float), 1).tolist())
                        done.wait(1.0)
                threading.Thread(target=follow, daemon=True).start()
        last, t_new = None, time.time()
        t_stop = time.time() + args.seconds if args.seconds else math.inf
        t_status = time.time()
        while not done.is_set() and time.time() < t_stop:
            if tapper is not None and tapper.error:
                raise tapper.error
            f = scene.latest
            if f is None or f is last:
                if time.time() - t_new > 0.25 and pol.hyst.on:  # camera stalled: let go
                    pol.hyst.release(time.time())
                    if tapper is not None:
                        tapper.set_key(False)
                    log("policy_up", reason="camera stalled")
                if time.time() - t_new > 2.0:
                    log("error", text="no camera frame for 2 s")
                    print("No new camera frame for 2 s: stopping.", flush=True)
                    break
                time.sleep(0.001)
                continue
            last, t_new = f, time.time()
            t_frame = scene.times[-1]
            r = pol.step(f, t_frame, wrist_hd=wrist.latest if wrist is not None else None)
            t_dec = time.time()
            if r["changed"]:
                if tapper is not None:
                    tapper.set_key(r["on"])
                presses += int(r["on"])
                log("policy_down" if r["on"] else "policy_up", t_frame=round(t_frame, 4), p=round(r["p"], 3))
            d_total = t_dec - t_frame  # includes the camera thread's own work after the read
            ds.append(d_total)
            n_frames += 1
            dw.writerow([f"{t_frame:.4f}", f"{t_dec:.4f}", f"{1000 * d_total:.2f}", f"{r['p']:.4f}", int(r["on"])]
                        + [f"{v:.4f}" for v in r["probs"]])
            if time.time() - t_status > 2:
                t_status = time.time()
                rec_d = np.array(ds[-60:]) * 1000
                print(f"  {n_frames} frames, decision {np.median(rec_d):.0f} ms after the read (p90 {np.percentile(rec_d, 90):.0f}), "
                      f"p {r['p']:.2f}, presses {presses}", flush=True)
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    finally:
        done.set()
        if listener is not None:
            listener.stop()
        if tapper is not None:
            tapper.stopping = True
            tapper.set_key(False)
            tapper.join(timeout=3)
        log("end")
        if arm is not None:
            try:
                from arm import level_roll  # noqa: PLC0415
                fwd, left, h, pitch = arm.tip_now()
                arm.line_to(fwd, left, h + 3.0, pitch, tap.get("roll", level_roll()), label="up 3 cm, out of the way")
            except Exception as e:  # noqa: BLE001
                print(f"(could not lift at the end: {e})")
            arm.bus.disconnect(disable_torque=False)
        for c in cams:
            c.stopping = True
        for c in cams:
            c.join(timeout=5)
        with open(out / "frames.csv", "w") as fh:
            fh.write("camera,frame,t\n")
            for c in cams:
                for i, t in enumerate(c.times):
                    fh.write(f"{c.name},{i},{t:.4f}\n")
        dec.close()
    if ds:
        d = np.array(ds) * 1000
        print(f"{n_frames} decisions, {presses} presses; decision {np.median(d):.1f} ms after the frame was read "
              f"(p90 {np.percentile(d, 90):.1f}, max {d.max():.0f}); saved {out}")


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True, help="runs/models/<time> (or its model.pt)")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--replay", help="a recorded session folder: files only, no cameras, no arm")
    mode.add_argument("--live", action="store_true", help="cameras, and the arm unless --no-arm")
    ap.add_argument("--dry-run", action="store_true", help="with --replay: print every press and lift as it happens")
    ap.add_argument("--speed", type=float, default=1.0, help="replay pace (1 = as recorded, 0 = as fast as possible)")
    ap.add_argument("--out", default=None, help="output folder (default runs/policy/...)")
    ap.add_argument("--lead", type=float, default=None, help="s ahead of the human (default: the model's suggested_lead)")
    ap.add_argument("--hi", type=float, default=None, help="press above this p (default: tuned in training)")
    ap.add_argument("--lo", type=float, default=None, help="let go below this p (default: tuned in training)")
    ap.add_argument("--min-hold", type=float, default=0.05)
    ap.add_argument("--max-hold", type=float, default=2.5, help="never hold longer (s)")
    ap.add_argument("--device", default="auto", help="auto (the faster one measured in training), cpu or mps")
    ap.add_argument("--corners", default=None,
                    help="JSON list of the screen's 4 corners (TL, TR, BR, BL, 1280x720 px) instead of the session's / rig.json's")
    ap.add_argument("--no-arm", action="store_true", help="with --live: cameras and decisions only")
    ap.add_argument("--yes", action="store_true", help="with --live: do not ask before the arm moves")
    ap.add_argument("--seconds", type=float, default=0, help="with --live: stop after this long (0 = Esc)")
    ap.add_argument("--no-record", action="store_true", help="with --live: do not write scene.mp4")
    ap.add_argument("--record-wrist", action="store_true", help="with --live: also record the wrist camera")
    ap.add_argument("--no-keyboard", action="store_true", help="with --live: no Esc key listener (Ctrl-C ends)")
    ap.add_argument("--track-screen", action="store_true",
                    help="follow the screen's corners with screen.Tracker (replay: every 30 frames; live: once a second)")
    for name, default in (("hover", 0.8), ("press", 0.4), ("settle", 0.6), ("press-ms", 60), ("release-ms", 80), ("settle-ms", 100)):
        ap.add_argument(f"--{name}", type=float, default=default, help="tap setting (as play.py)")
    return ap


def main() -> None:
    args = parser().parse_args()
    if args.dry_run and args.live:
        sys.exit("--dry-run never uses the cameras or the arm: use it with --replay")
    if args.replay:
        replay(args)
    else:
        live(args)


if __name__ == "__main__":
    main()
