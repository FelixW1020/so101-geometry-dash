"""Test the press-learning pipeline (dataset.py, train.py, policy.py) on fake sessions: no camera, no arm.

    source ~/so101/config.sh
    $PY tests/test_learning.py              # unit checks, then end to end (~1.5 minutes)
    $PY tests/test_learning.py --quick      # unit checks only (~15 s)
    $PY tests/test_learning.py --wrist      # also the wrist-view path (a short smoke run)

End to end: 3 fake sessions of 45 s written like play.py (tests/fake_sessions.py: a game-like screen
seen upside down and slanted at rig.json's corners, a "human" pressing when an obstacle reaches a
fixed x with +/-20 ms of jitter, frames 70 ms late on the camera) -> dataset.py -> train.py ->
policy.py --replay on a fourth, held-out session, as fast as it goes. Passes when, at the suggested
lead: missed presses <= 10%, median onset error within 40 ms, false presses <= 2 per minute; and the
sweep shows lead 0.12 pressing well early (> 60 ms); with the screen corners 6 px off the presses are
still found, and 16 px off with --track-screen (screen.Tracker). Also checks that the live path (Policy.step on
decoded frames) gives the network the same input as training (Data.batch): probabilities agree; and
runs policy.py's live loop for 5 s twice with fake cameras (the held-out video at 30 fps) and a fake
arm (cameras-only, then with play.Tapper driving the fake arm), with FOLLOWER_PORT removed and camera
numbers refused so nothing real can open.

Work folder: --work (default runs/test_learning_<time>, git-ignored), removed unless --keep.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import dataset as ds  # noqa: E402
import fake_sessions as fake  # noqa: E402
import timing  # noqa: E402

FAILS: list[str] = []


def check(ok: bool, what: str) -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {what}", flush=True)
    if not ok:
        FAILS.append(what)


def run(cmd: list[str]) -> str:
    t0 = time.time()
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    out = "\n".join(line for line in (p.stdout + p.stderr).splitlines() if "objc[" not in line)
    print(f"  $ {' '.join(Path(c).name if '/' in c else c for c in cmd[1:])}   ({time.time() - t0:.0f} s)")
    for line in out.splitlines():
        print(f"    | {line}")
    if p.returncode:
        raise SystemExit(f"command failed ({p.returncode})")
    return out


# ---------------------------------------------------------------- unit checks

def unit(work: Path) -> None:
    print("unit checks")
    ev = [{"t": 1.0, "kind": "ready"}, {"t": 2.0, "kind": "key_down"}, {"t": 2.1, "kind": "press"},
          {"t": 2.2, "kind": "key_up"}, {"t": 3.0, "kind": "key_down"}, {"t": 4.0, "kind": "end"}]
    iv = ds.key_intervals(ev, 4.0)
    check(iv.tolist() == [[2.0, 2.2], [3.0, 4.0]], "key intervals (a press still held at the end runs to the end)")
    h = ds.held([1.99, 2.0, 2.1, 2.2, 2.9, 3.5, 4.0], iv)
    check(h.tolist() == [False, True, True, False, False, True, False], "held at times, intervals [down, up)")

    # A short fake session: labels at a lead, the stacks, the split's guard band.
    sess = fake.make_session(work / "unit", seconds=30, seed=11)
    root = ds.build([sess], work / "unit_ds", ds.PrepConfig(), quiet=True, block_s=6.0)
    d = ds.Data(root)
    s = ds.read_session(sess)
    check(d.n > 0 and np.all(d.t >= s["ready"]) and np.all(d.t <= s["end"] - 0.25 + 1e-9),
          f"frames only between ready and end - max lead ({d.n} kept of {len(s['times']['scene'])})")
    y = d.labels([0.0, 0.12])
    check(np.array_equal(y[:, 1].astype(bool), ds.held(d.t + 0.12, s["intervals"])), "labels at lead 0.12 = key held at t + 0.12")
    check(y[:, 1].sum() > 0 and abs(y[:, 0].mean() - y[:, 1].mean()) < 0.03, "labels shift with the lead, same share held")
    st = d.stack_idx(np.array([0, 1, 5]), 3)
    check(st.tolist() == [[0, 0, 0], [0, 0, 1], [3, 4, 5]], "stacks oldest first, clamped at the session's first frame")
    x, _ = d.batch(np.array([5, 6]), 3, crop="random", rng=np.random.default_rng(0))
    xc, _ = d.batch(np.array([5, 6]), 3, crop="center")
    check(x.shape == xc.shape == (2, 3, 112, 160), f"batch shapes {x.shape} {xc.shape}")
    tr, va = ds.split(d, val_every=5, val_offset=2, guard=1.0)
    gap = np.min(np.abs(d.t[tr][:, None] - d.t[va][None, :]))
    check(len(tr) > 0 and len(va) > 0 and not set(tr) & set(va), f"split: {len(tr)} training, {len(va)} validation frames")
    check(gap >= 1.0 - 1e-6, f"no training frame within 1 s of validation (closest {gap:.2f} s)")
    check(len(ds.segments(d, va)) >= 1 and all(np.all(np.diff(d.t[g]) < 0.5) for g in ds.segments(d, va)),
          "validation is contiguous blocks")

    # Attempts from progress.py (attempts.json): frames before deaths left out, attempt ids, splits by attempt.
    sess2 = fake.make_session(work / "unit_att", seconds=30, seed=12)
    r0 = ds.read_session(sess2)["ready"]
    att = [{"n": 1, "start": r0 + 0.3, "end": r0 + 8.0, "death_t": r0 + 7.2, "ended": "death", "max_pct": 9.0},
           {"n": 2, "start": r0 + 9.0, "end": r0 + 17.0, "death_t": r0 + 16.5, "ended": "death", "max_pct": 11.0},
           {"n": 3, "start": r0 + 18.0, "end": r0 + 28.0, "death_t": r0 + 27.0, "ended": "end of recording", "max_pct": 15.0}]
    (sess2 / "attempts.json").write_text(json.dumps({"attempts": att}))
    d2 = ds.Data(ds.build([sess2], work / "unit_att_ds", ds.PrepConfig(), quiet=True))
    rel = d2.t - r0
    gone = ((rel >= 6.2) & (rel < 9.0)) | ((rel >= 15.5) & (rel < 18.0))
    check(not gone.any() and d2.sessions[0]["stats"]["death_frames_dropped"] > 140,
          f"frames from 1 s before each death to the restart left out ({d2.sessions[0]['stats']['death_frames_dropped']})")
    ok_ids = np.all(d2.attempt[(rel > 0.3) & (rel < 6.0)] == 1) and np.all(d2.attempt[(rel > 9.0) & (rel < 15)] == 2) \
        and np.all(d2.attempt[(rel > 18.1) & (rel < 27.9)] == 3) and np.all(d2.attempt[(rel < 0.25) | (rel > 28.05)] == 0)
    check(bool(ok_ids), "attempt ids per frame")
    i_after = int(np.flatnonzero(rel >= 9.0)[0])
    check(d2.first[i_after] == i_after, "a stack never reaches back across a left-out stretch")
    tr2, va2 = ds.split(d2, val_every=3, val_offset=1, guard=1.0, by="attempts")
    check(set(np.unique(d2.attempt[va2])) == {2} and not (set(np.unique(d2.attempt[tr2])) & {2}),
          "split by whole attempts (attempt 2 held out)")

    # Straightening: the fallback and screen.rectify (if present) agree.
    frame = np.random.default_rng(1).integers(0, 255, (720, 1280, 3), dtype=np.uint8)
    frame = np.ascontiguousarray(np.repeat(np.repeat(frame[::8, ::8], 8, 0), 8, 1))  # smooth-ish
    c = s["corners"]
    fn, name = ds.get_rectifier("auto")
    if name == "screen.rectify":
        a = ds.fallback_rectify(frame, c, (590, 410)).astype(float)
        b = fn(frame, c, size=(590, 410)).astype(float)
        check(np.mean(np.abs(a - b)) < 12, f"fallback straightening agrees with screen.rectify (mean diff {np.mean(np.abs(a - b)):.1f})")
    else:
        print("    (screen.py not importable: fallback straightening used)")
    prep = ds.ScenePrep(ds.PrepConfig(), c, [0.8, 0.9])
    img = prep(frame)
    x0, y0, x1, y1 = prep.mask
    check(img.shape == (128, 176) and img[y0:y1, x0:x1].max() == 0 and y1 == 128,
          f"prepared picture 176x128 with the tap spot box hidden out to the border {prep.mask}")

    # Timing helpers.
    hy = timing.Hysteresis(hi=0.6, lo=0.4, min_hold=0.1, max_hold=0.5)
    states = [hy.update(t, p) for t, p in [(0, .7), (0.05, 0.1), (0.1, 0.1), (0.2, 0.9), (0.4, 0.9), (0.75, 0.9), (0.8, 0.3)]]
    check(states == [True, True, False, True, True, False, False], f"hysteresis: min hold, max hold {states}")
    pairs, fp, fn_ = timing.match_onsets([1.0, 2.05, 5.0], [1.02, 2.0, 3.0], tol=0.15)
    check(len(pairs) == 2 and fp == [2] and fn_ == [2] and abs(pairs[0][2] + 0.02) < 1e-9, "onset matching")
    rng = np.random.default_rng(0)
    yy = rng.random(2000) < 0.2
    check(timing.auc(yy, yy.astype(float)) == 1.0 and timing.auc(yy, -yy.astype(float)) == 0.0
          and abs(timing.auc(yy, rng.random(2000)) - 0.5) < 0.05 and timing.auc(yy, np.zeros(2000)) == 0.5, "AUC")
    pr = np.array([[0.0, 1.0, 0.5]])
    check(abs(float(timing.interp_heads(pr, [0, 0.1, 0.2], 0.05)[0]) - 0.5) < 1e-9
          and float(timing.interp_heads(pr, [0, 0.1, 0.2], 0.5)[0]) == 0.5, "interpolation between lead outputs")


# ---------------------------------------------------------------- end to end

def end_to_end(work: Path, py: str, epochs: int) -> None:
    print("end to end")
    t0 = time.time()
    train_dir, test_dir = work / "sessions_train", work / "sessions_test"
    for k, seed in enumerate((1, 2, 3)):
        fake.make_session(train_dir, seconds=45, seed=seed, rig_corners_only=(k == 2))
    test = fake.make_session(test_dir, seconds=40, seed=7)
    print(f"  4 fake sessions in {time.time() - t0:.0f} s")
    run([py, "dataset.py", str(train_dir), "--out", str(work / "ds"), "--preview", "12"])
    run([py, "train.py", str(work / "ds"), "--out", str(work / "model"), "--epochs", str(epochs)])
    rep = json.loads((work / "model" / "report.json").read_text())
    head12 = min(rep["heads"], key=lambda h: abs(h["lead"] - 0.12))
    check(head12["auc"] > 0.95, f"validation AUC at lead 0.12: {head12['auc']}")
    run([py, "policy.py", "--model", str(work / "model"), "--replay", str(test), "--speed", "0", "--out", str(work / "replay")])
    res = json.loads((work / "replay" / "report.json").read_text())
    r = res["run"]
    check(r["missed_share"] <= 0.10, f"replay finds the presses: {r['matched']} of {r['human']} ({r['missed']} missed)")
    check(abs(r.get("err_median_ms", 1e9)) <= 40, f"median onset error at the suggested lead {res['lead']:.3f} s: "
          f"{r.get('err_median_ms')} ms (10-90%: {r.get('err_p10_ms')} to {r.get('err_p90_ms')})")
    check(r["false_per_min"] <= 2.0, f"false presses: {r['false_per_min']} per minute")
    s12 = min(res["sweep"], key=lambda w: abs(w["lead"] - 0.12))
    e12 = s12["action"].get("err_median_ms", -1e9)
    check(e12 < -60, f"at lead 0.12 the presses come early: median {e12} ms (so the lead must not be camera + arm delay)")
    check(s12["model"].get("abs_err_median_ms", 1e9) <= 40,
          f"...while the lead-0.12 output's own timing is right: median |error| {s12['model'].get('abs_err_median_ms')} ms at frame time + 0.12")

    # Screen shift: corners a few px off are absorbed by the margin the training crops moved in;
    # further off, screen.Tracker (--track-screen) finds the screen again.
    c0 = np.array(ds.read_session(test)["corners"])
    for dxy, track, need in (((6, 6), False, True), ((16, 0), False, False), ((16, 0), True, True)):
        o = work / f"replay_shift_{dxy[0]}_{dxy[1]}_{int(track)}"
        run([py, "policy.py", "--model", str(work / "model"), "--replay", str(test), "--speed", "0", "--out", str(o),
             "--corners", json.dumps((c0 + np.array(dxy)).tolist())] + (["--track-screen"] if track else []))
        rr = json.loads((o / "report.json").read_text())["run"]
        what = (f"corners off by {dxy} px{', tracked' if track else ''}: {rr['matched']} of {rr['human']} presses, "
                f"median error {rr.get('err_median_ms')} ms, {rr['false_per_min']} false/min")
        good = rr["missed_share"] <= 0.10 and abs(rr.get("err_median_ms", 1e9)) <= 40 and rr["false_per_min"] <= 2
        if need:
            check(good, what)
        else:
            print(f"    (for comparison, untracked) {what}")

    # The live path feeds the network what training did: Policy.step on decoded frames vs Data.batch.
    import torch  # noqa: PLC0415
    from net import load  # noqa: PLC0415
    root = ds.build([test], work / "ds_test", ds.PrepConfig(**{k: v for k, v in json.loads(
        (work / "ds" / "meta.json").read_text())["prep"].items() if k != "rectifier"}), quiet=True)
    d = ds.Data(root)
    model, ck = load(work / "model" / "model.pt", "cpu")
    idx = np.arange(d.n)
    x, _ = d.batch(idx, ck["cfg"]["k"], crop="center")
    with torch.inference_mode():
        p_ds = torch.sigmoid(model(torch.from_numpy(x).float() / 255)).numpy()
    rows = list(csv.DictReader(open(work / "replay" / "decisions.csv")))
    t_rep = np.array([float(row["t_frame"]) for row in rows])
    cols = [c for c in rows[0] if c.startswith("p_")]
    p_rep = np.array([[float(row[c]) for c in cols] for row in rows])
    j = np.searchsorted(t_rep, d.t - 1e-5)
    same = np.abs(t_rep[np.clip(j, 0, len(t_rep) - 1)] - d.t) < 1e-3
    diff = np.abs(p_rep[j[same]] - p_ds[same]).max() if same.any() else 1.0
    check(same.mean() > 0.99 and diff < 0.02, f"live path = training input: {same.sum()} frames compared, largest probability difference {diff:.4f}")


def live_mock(work: Path, video: Path) -> None:
    """policy.py's live loop with fake cameras (a recorded fake session played at 30 fps) and a fake
    arm: the start, play.Tapper following the decisions, the end. Nothing real can open: FOLLOWER_PORT
    is removed (a real Arm() stops before connecting) and cv2.VideoCapture refuses camera numbers."""
    print("live loop with fake cameras and a fake arm")
    import os  # noqa: PLC0415
    import threading  # noqa: PLC0415

    import cv2  # noqa: PLC0415
    os.environ.pop("FOLLOWER_PORT", None)
    real_vc = cv2.VideoCapture

    def guarded_vc(src, *a, **k):
        if not isinstance(src, (str, Path)):
            raise RuntimeError("the test tried to open a camera")
        return real_vc(str(src), *a, **k)
    cv2.VideoCapture = guarded_vc
    import arm  # noqa: PLC0415
    import cams  # noqa: PLC0415
    import policy  # noqa: PLC0415
    import snap  # noqa: PLC0415
    import tap_test  # noqa: PLC0415

    class FakeCam(threading.Thread):
        def __init__(self, name, index, path, w=1280, h=720):
            super().__init__(daemon=True)
            self.name, self.path, self.times, self.latest, self.stopping = name, path, [], None, False

        def run(self):
            cap = cv2.VideoCapture(str(video))
            wr = cv2.VideoWriter(str(self.path), cv2.VideoWriter_fourcc(*"avc1"), 30, (1280, 720)) if self.path else None
            t_next = time.time()
            while not self.stopping:
                ok, f = cap.read()
                if not ok:
                    cap = cv2.VideoCapture(str(video))
                    continue
                t_next += 1 / 30
                time.sleep(max(0.0, t_next - time.time()))
                t = time.time()
                if wr is not None:
                    wr.write(f)
                self.times.append(t)
                self.latest = f
            if wr is not None:
                wr.release()

    class FakeBus:
        def __init__(self):
            self.writes, self.disconnected = 0, False

        def sync_write(self, name, goal, normalize=False, num_retry=0):
            self.writes += 1

        def disconnect(self, disable_torque=True):
            self.disconnected = True

    class FakeArm:
        last = None

        def __init__(self):
            self.goal, self.bus, self.calls = {}, FakeBus(), []
            FakeArm.last = self

        def start(self):
            self.calls.append("start")

        def check_heat(self, limit=62):
            self.calls.append("heat")

        def move_raw(self, target, label="", speed=280, min_time=0.8):
            self.calls.append(("move", label))
            self.goal.update(target)

        def tip_now(self):
            return 9.5, -5.6, 9.2, 65.0

        def line_to(self, fwd, left, height, pitch, roll=None, label="", **kw):
            self.calls.append(("line", label, round(height, 2)))

    cams.Cam = FakeCam
    snap.camera_indices = lambda: {"scene": 0, "wrist": 1}
    arm.Arm = FakeArm
    tap_test.measured_height = lambda a: 8.9
    rig = ds.load_rig()
    rig["stylus_held"] = True
    rig.setdefault("tap", {"spot_uv": [0.8, 0.9], "pitch": 65.0, "roll": 16.0, "fwd": 9.49, "left": -5.62, "h_touch": 8.38})
    policy.load_rig = lambda: rig
    assert arm.Arm is FakeArm and cams.Cam is FakeCam and "FOLLOWER_PORT" not in os.environ
    try:
        for use_arm in (False, True):
            out = work / ("live_arm" if use_arm else "live_shadow")
            argv = ["--model", str(work / "model"), "--live", "--seconds", "5", "--yes", "--no-keyboard", "--out", str(out)]
            args = policy.parser().parse_args(argv + ([] if use_arm else ["--no-arm"]))
            FakeArm.last = None
            t0 = time.time()
            policy.live(args)
            ev = [json.loads(line) for line in open(out / "events.jsonl")]
            kinds = [e["kind"] for e in ev]
            n_dec = sum(1 for _ in open(out / "decisions.csv")) - 1
            name = "with the fake arm" if use_arm else "cameras only"
            check(kinds[0] in ("ready", "approach") and kinds[-1] == "end" and kinds.count("policy_down") >= 2
                  and n_dec >= 100 and (out / "frames.csv").exists() and (out / "scene.mp4").exists(),
                  f"live {name}: {n_dec} decisions in {time.time() - t0:.0f} s, {kinds.count('policy_down')} presses, "
                  f"events {sorted(set(kinds))}")
            if use_arm:
                fa = FakeArm.last
                moves = [c for c in fa.calls if isinstance(c, tuple)]
                check(moves[:2] == [("move", "above the tap spot"), ("move", "to hover")] and moves[-1][0] == "line"
                      and fa.bus.disconnected and fa.bus.writes > 0 and abs(kinds.count("press") - kinds.count("policy_down")) <= 1,
                      f"fake arm: {moves[0][1]} -> {moves[1][1]} -> ... -> {moves[-1][1]}; {fa.bus.writes} goal writes; "
                      f"Tapper presses {kinds.count('press')} = policy presses {kinds.count('policy_down')}; released at the end")
    finally:
        cv2.VideoCapture = real_vc


def wrist_smoke(work: Path, py: str) -> None:
    print("wrist view (smoke run)")
    sess = fake.make_session(work / "wrist_sessions", seconds=30, seed=21, wrist=True)
    run([py, "dataset.py", str(work / "wrist_sessions"), "--out", str(work / "ds_wrist"), "--wrist", "--block", "6", "--preview", "0"])
    run([py, "train.py", str(work / "ds_wrist"), "--out", str(work / "model_wrist"), "--epochs", "2", "--wrist", "--no-latency"])
    run([py, "policy.py", "--model", str(work / "model_wrist"), "--replay", str(sess), "--speed", "0", "--out", str(work / "replay_wrist")])
    res = json.loads((work / "replay_wrist" / "report.json").read_text())
    check(res["frames"] > 800, f"wrist model replayed {res['frames']} frames")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true", help="unit checks only")
    ap.add_argument("--wrist", action="store_true", help="also the wrist-view smoke run")
    ap.add_argument("--no-live-mock", action="store_true", help="skip the live loop with fake cameras and a fake arm")
    ap.add_argument("--epochs", type=int, default=15)
    ap.add_argument("--work", default=None)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    work = Path(args.work) if args.work else ROOT / "runs" / f"test_learning_{time.strftime('%Y%m%d_%H%M%S')}"
    if work.exists() and any(work.iterdir()):
        sys.exit(f"{work} is not empty")
    work.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    try:
        unit(work)
        if not args.quick:
            end_to_end(work, sys.executable, args.epochs)
            if not args.no_live_mock:
                live_mock(work, next((work / "sessions_test").glob("*/scene.mp4")))
        if args.wrist:
            wrist_smoke(work, sys.executable)
    finally:
        if args.keep:
            print(f"kept {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
    print(f"{'PASSED' if not FAILS else f'FAILED ({len(FAILS)})'} in {time.time() - t0:.0f} s")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
