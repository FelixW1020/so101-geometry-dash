"""Train the press classifier (model B) on a dataset from dataset.py.

    source ~/so101/config.sh
    $PY train.py runs/datasets/first                         # -> runs/models/<time>/
    $PY train.py runs/datasets/first --epochs 25
    $PY train.py runs/datasets/all --val-sessions 20261222_101500   # one whole session held out
    $PY train.py runs/datasets/all --wrist                   # add the wrist view (dataset built with --wrist)

The network (net.py) sees the last K=3 straightened screen pictures (motion: the player's jumps, the
scrolling) and has one output per lead (default 0, 0.04, ..., 0.2 s): the probability that the human
holds the key that long after the frame. Loss: binary cross-entropy per output with class weights
(presses are a minority: weight = frames without / frames with, at most 20). Training pictures are
shifted by up to the stored margin (a corner set a few pixels off), and their brightness, contrast and
noise varied.

Validation: every 5th attempt (when progress.py's attempts.json exists for every session) or else
every 5th 20 s block, across sessions in time order, with training frames within 1 s of them dropped;
or whole sessions with --val-sessions. The best epoch by mean validation AUC is kept.
For every lead it reports:
  - frame AUC;
  - press onsets: hysteresis thresholds hi/lo tuned on validation (best F1), then the onset error in
    ms (the model's predicted onset, frame time + lead, minus the human's key_down; positive = late),
    false presses per minute and missed presses (pairs further apart than 0.15 s count as both);
  - the decision time (straighten + network) on the Mac's CPU and GPU, and the suggested lead for live
    play: that time plus the model's median onset error at that lead (see policy.py for why it is not
    camera delay + arm delay).

Output, runs/models/<time>/: model.pt (weights, settings, picture preparation), report.json,
train_log.csv, val_preds.npz (validation frame times, labels, probabilities), val_plot.png.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import torch
from torch import nn

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from dataset import Data, held, load_rig, segments, split  # noqa: E402
from net import PressNet, pick_device, save  # noqa: E402
from timing import auc, threshold_sweep  # noqa: E402

LEADS = "0,0.04,0.08,0.12,0.16,0.2"


def to_dev(x: np.ndarray | None, dev: torch.device) -> torch.Tensor | None:
    if x is None:
        return None
    return torch.from_numpy(np.ascontiguousarray(x)).to(dev, non_blocking=True).float().div_(255)


def augment(x: torch.Tensor, gen: torch.Generator | None = None) -> torch.Tensor:
    """Per sample (the same for its K pictures): brightness x0.75-1.25, offset +/-0.08, noise 0.02."""
    b = x.shape[0]
    shape = (b,) + (1,) * (x.dim() - 1)
    gain = 1 + (torch.rand(shape, device=x.device) - 0.5) * 0.5
    bias = (torch.rand(shape, device=x.device) - 0.5) * 0.16
    x = x * gain + bias + torch.randn_like(x) * 0.02
    return x.clamp_(0, 1)


def predict(model: PressNet, data: Data, idx: np.ndarray, k: int, stride: int, dev: torch.device,
            wrist: bool, bs: int = 512) -> np.ndarray:
    model.eval()
    out = []
    with torch.inference_mode():
        for b in range(0, len(idx), bs):
            x, w = data.batch(idx[b:b + bs], k, stride, crop="center")
            out.append(torch.sigmoid(model(to_dev(x, dev), to_dev(w, dev) if wrist else None)).float().cpu().numpy())
    return np.concatenate(out) if out else np.zeros((0, len(model.cfg["leads"])), np.float32)


def onset_series(data: Data, idx: np.ndarray, probs: np.ndarray, j: int) -> list:
    """(times, probs of head j, the human's key_down times) per contiguous stretch of idx."""
    pos = {int(i): n for n, i in enumerate(idx)}
    out = []
    for seg in segments(data, idx):
        rows = [pos[int(i)] for i in seg]
        si = int(data.session[seg[0]])
        out.append((data.t[seg], probs[rows, j], data.iv[si][:, 0] if len(data.iv[si]) else np.zeros(0)))
    return out


def evaluate_heads(data: Data, idx: np.ndarray, probs: np.ndarray, leads: list[float], tol: float = 0.15) -> list[dict]:
    y = data.labels(leads, idx)
    heads = []
    for j, lead in enumerate(leads):
        series = onset_series(data, idx, probs, j)
        best, _ = threshold_sweep(series, shift=lead, tol=tol)
        heads.append({"lead": lead, "auc": round(auc(y[:, j], probs[:, j]), 4), "pos_share": round(float(y[:, j].mean()), 4),
                      "hi": best["hi"], "lo": best["lo"],
                      "onsets": {k: v for k, v in best.items() if k not in ("hi", "lo")}})
    return heads


def plot_val(path: Path, data: Data, idx: np.ndarray, probs: np.ndarray, leads: list[float], heads: list[dict],
             seconds: float = 30.0) -> None:
    import matplotlib  # noqa: PLC0415
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: PLC0415
    segs = sorted(segments(data, idx), key=len, reverse=True)[:3]
    if not segs:
        return
    pos = {int(i): n for n, i in enumerate(idx)}
    show = [j for j in range(len(leads)) if leads[j] in (min(leads, key=lambda v: abs(v - 0.04)), min(leads, key=lambda v: abs(v - 0.12)))]
    fig, axes = plt.subplots(len(segs), 1, figsize=(12, 2.3 * len(segs)), squeeze=False)
    for ax, seg in zip(axes[:, 0], segs):
        t = data.t[seg]
        m = t <= t[0] + seconds
        seg, t = seg[m], t[m]
        si = int(data.session[seg[0]])
        t0 = data.sessions[si]["ready"]
        rows = [pos[int(i)] for i in seg]
        ax.fill_between(t - t0, 0, held(t, data.iv[si]) * 1.0, step="post", color="#cfd8e3", label="human key (lead 0)")
        for j, colour in zip(show, ("#1f5fa8", "#d1495b")):
            ax.plot(t - t0, probs[rows, j], color=colour, lw=1, label=f"p lead {leads[j]:.2f}")
        ax.set_ylim(-0.02, 1.05)
        ax.set_ylabel(data.sessions[si]["name"][-6:])
    axes[0, 0].legend(loc="upper right", fontsize=7, ncol=3)
    axes[-1, 0].set_xlabel("seconds after ready")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def suggest_lead(heads: list[dict], d: float) -> float:
    """Lead at which a press decided at frame time + d lands on the human's key_down: the policy acts
    at t_frame + d, the model's onset estimate is t_frame + lead + (its median error), so
    lead = d + error, using the error of the output nearest to d."""
    near = min(heads, key=lambda h: abs(h["lead"] - d))
    err = near["onsets"].get("err_median_ms", 0.0) / 1000
    lo, hi = min(h["lead"] for h in heads), max(h["lead"] for h in heads)
    return round(float(np.clip(d + err, lo, hi)), 3)


def latency(model_dir: Path) -> dict:
    """Decision time (straighten + network) per device, on a made-up frame with rig.json's corners."""
    from policy import Policy, benchmark  # noqa: PLC0415
    out = {}
    devs = ["cpu"] + (["mps"] if torch.backends.mps.is_available() else [])
    rig = load_rig()
    corners = (rig.get("screen") or {}).get("corners_hd") or [[773, 580], [443, 595], [460, 446], [742, 435]]
    for d in devs:
        pol = Policy.from_dir(model_dir, device=d, corners=corners, spot_uv=(rig.get("tap") or {}).get("spot_uv"))
        out[d] = round(1000 * benchmark(pol), 2)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dataset")
    ap.add_argument("--out", default=None, help="model folder (default runs/models/<time>)")
    ap.add_argument("--leads", default=LEADS, help="s ahead, one output each")
    ap.add_argument("--k", type=int, default=3, help="pictures stacked")
    ap.add_argument("--stride", type=int, default=1, help="frames between stacked pictures")
    ap.add_argument("--epochs", type=int, default=15)
    ap.add_argument("--batch", type=int, default=128)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--max-pos-weight", type=float, default=20.0)
    ap.add_argument("--val-every", type=int, default=5)
    ap.add_argument("--val-offset", type=int, default=2)
    ap.add_argument("--val-sessions", default="", help="comma-separated session names held out whole")
    ap.add_argument("--split", default="auto", choices=["auto", "blocks", "attempts"],
                    help="validation units: 20 s blocks or whole attempts (auto: attempts when progress.py found them)")
    ap.add_argument("--guard", type=float, default=1.0, help="s of training frames dropped round validation")
    ap.add_argument("--wrist", action="store_true", help="use the wrist view too (dataset built with --wrist)")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--no-latency", action="store_true", help="skip the decision-time measurement")
    args = ap.parse_args()

    torch.manual_seed(args.seed)
    rng = np.random.default_rng(args.seed)
    dev = pick_device(args.device)
    data = Data(args.dataset)
    leads = sorted(float(v) for v in args.leads.split(","))
    if max(leads) > data.meta["max_lead"] + 1e-9:
        sys.exit(f"lead {max(leads)} beyond the dataset's max_lead {data.meta['max_lead']}")
    if args.wrist and data.wrist is None:
        sys.exit("--wrist: this dataset has no wrist view (build it with dataset.py --wrist)")
    tr, va = split(data, args.val_every, args.val_offset, args.guard, [v for v in args.val_sessions.split(",") if v],
                   by=args.split)
    if len(tr) == 0 or len(va) == 0:
        sys.exit(f"empty split: {len(tr)} training and {len(va)} validation frames")
    Y = data.labels(leads)
    pos = Y[tr].mean(0)
    pos_weight = np.clip((1 - pos) / np.maximum(pos, 1e-4), 1.0, args.max_pos_weight)
    cfg = {"k": args.k, "stride": args.stride, "color": data.cfg.color, "leads": leads, "wrist": bool(args.wrist),
           "scene_hw": [data.cfg.h, data.cfg.w], "wrist_hw": [data.cfg.wrist_h, data.cfg.wrist_w],
           "widths": [32, 48, 64, 96], "hidden": 128, "dropout": 0.3}
    model = PressNet(cfg).to(dev)
    n_par = sum(p.numel() for p in model.parameters())
    out = Path(args.out) if args.out else HERE / "runs" / "models" / time.strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    va_min = sum(data.t[s][-1] - data.t[s][0] for s in segments(data, va)) / 60
    print(f"{data.n} frames: {len(tr)} training, {len(va)} validation ({va_min:.1f} min, by {data.split_by}); presses at lead 0 in "
          f"{100 * pos[0]:.1f}% of training frames; {n_par / 1e6:.2f} M parameters on {dev}; -> {out}")

    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    steps = max(1, math.ceil(len(tr) / args.batch))
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=args.lr, total_steps=args.epochs * steps, pct_start=0.2)
    lossf = nn.BCEWithLogitsLoss(pos_weight=torch.tensor(pos_weight, dtype=torch.float32, device=dev))
    lossf_val = nn.BCEWithLogitsLoss(pos_weight=torch.tensor(pos_weight, dtype=torch.float32))
    best_score, best_state, best_epoch = -1.0, None, -1
    log_rows = []
    t_train = time.time()
    for ep in range(args.epochs):
        model.train()
        t_ep = time.time()
        perm = rng.permutation(tr)
        tot, nb = 0.0, 0
        for b in range(steps):
            idx = np.sort(perm[b * args.batch:(b + 1) * args.batch])
            if len(idx) < 2:
                continue
            x, w = data.batch(idx, args.k, args.stride, crop="random", rng=rng)
            xt = augment(to_dev(x, dev))
            wt = augment(to_dev(w, dev)) if args.wrist else None
            loss = lossf(model(xt, wt), torch.from_numpy(Y[idx]).to(dev))
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
            sched.step()
            tot += float(loss.detach())
            nb += 1
        P = predict(model, data, va, args.k, args.stride, dev, args.wrist)
        yv = Y[va]
        logit = np.log(np.clip(P, 1e-6, 1 - 1e-6) / np.clip(1 - P, 1e-6, 1))
        vloss = float(lossf_val(torch.from_numpy(logit), torch.from_numpy(yv)))
        aucs = [auc(yv[:, j], P[:, j]) for j in range(len(leads))]
        score = float(np.nanmean(aucs)) if not all(np.isnan(aucs)) else -vloss
        if score > best_score:
            best_score, best_epoch = score, ep
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        row = {"epoch": ep + 1, "train_loss": round(tot / max(1, nb), 4), "val_loss": round(vloss, 4),
               "val_auc_mean": round(score, 4), "seconds": round(time.time() - t_ep, 1)}
        log_rows.append(row)
        print(f"  epoch {ep + 1:2d}: train loss {row['train_loss']:.4f}, validation loss {vloss:.4f}, "
              f"AUC {' '.join(f'{a:.3f}' for a in aucs)}  ({row['seconds']:.0f} s)", flush=True)
    model.load_state_dict(best_state)
    train_s = time.time() - t_train

    P = predict(model, data, va, args.k, args.stride, dev, args.wrist)
    heads = evaluate_heads(data, va, P, leads)
    np.savez_compressed(out / "val_preds.npz", idx=va, t=data.t[va], session=data.session[va], y=Y[va], p=P,
                        leads=np.array(leads))
    with open(out / "train_log.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(log_rows[0]))
        w.writeheader()
        w.writerows(log_rows)
    frame_period = float(np.median(np.diff(data.t)[np.diff(data.session) == 0])) if data.n > 1 else 1 / 30
    report = {"dataset": str(Path(args.dataset).resolve()), "sessions": [s["name"] for s in data.sessions],
              "args": vars(args), "cfg": cfg, "n_train": int(len(tr)), "n_val": int(len(va)), "val_minutes": round(va_min, 2),
              "split_by": data.split_by,
              "pos_share_train": [round(float(v), 4) for v in pos], "pos_weight": [round(float(v), 2) for v in pos_weight],
              "epochs": log_rows, "best_epoch": best_epoch + 1, "train_seconds": round(train_s, 1), "heads": heads,
              "frame_period_ms": round(1000 * frame_period, 2), "prep": data.meta["prep"]}
    save(out / "model.pt", model, {"prep": data.meta["prep"], "leads": leads, "dataset": report["dataset"]})
    d = 0.010
    if not args.no_latency:
        lat = latency(out)
        dev_live = min(lat, key=lat.get)
        report["latency_ms"] = lat
        report["device_live"] = dev_live
        d = lat[dev_live] / 1000 + 0.002  # + up to ~1 ms noticing the frame and waking the Tapper
    report["suggested_lead"] = suggest_lead(heads, d)
    report["lead_note"] = ("Lead for live play = the policy's own decision time (frame read -> decision) + the model's median "
                           "onset error at that lead on validation. Not camera delay + arm delay: frames.csv times are read "
                           "times, so the camera's delay is already inside the training pairs, and the human's presses went "
                           "through the same ~56 ms arm motion. Live, recording scene.mp4 adds the camera thread's encode "
                           "time to the decision time (policy.py prints the measured value). The replay's sweep checks it.")
    (out / "report.json").write_text(json.dumps(report, indent=1))
    try:
        plot_val(out / "val_plot.png", data, va, P, leads, heads)
    except Exception as e:  # noqa: BLE001
        print(f"(no plot: {e})")

    print(f"best epoch {best_epoch + 1} of {args.epochs}, {train_s:.0f} s of training")
    print("   lead   AUC   hi   lo  matched missed false/min  onset err median (10-90%)  within 33 ms")
    for h in heads:
        o = h["onsets"]
        print(f"  {h['lead']:5.3f} {h['auc']:.3f} {h['hi']:.2f} {h['lo']:.2f}  {o['matched']:3d}/{o['human']:<3d} {o['missed']:5d} "
              f"{o['false_per_min']:9.2f}   {o.get('err_median_ms', float('nan')):+5.0f} ms ({o.get('err_p10_ms', float('nan')):+.0f} to "
              f"{o.get('err_p90_ms', float('nan')):+.0f})   {100 * o.get('within_33ms', 0):5.0f}%")
    if "latency_ms" in report:
        print(f"decision time: {', '.join(f'{k} {v:.1f} ms' for k, v in report['latency_ms'].items())}; live device "
              f"{report['device_live']}; suggested lead {report['suggested_lead']:.3f} s")
    print(f"saved {out}")


if __name__ == "__main__":
    main()
