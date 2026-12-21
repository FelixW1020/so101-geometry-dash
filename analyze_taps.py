"""Re-score a tap test from the page's full event log (every report, matched to taps by time).

    python3 analyze_taps.py runs/tap_test_<time>.json

For each tap command: delay to the first touch (page time on the Mac clock, and Mac receive time),
how many separate touches (bounces) it caused, and how long the first touch lasted.
"""
import json
import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main(path: str) -> None:
    test = json.loads(Path(path).read_text())
    rows = test["rows"]
    events = [json.loads(l) for l in (HERE / "runs" / "tap_events.jsonl").read_text().splitlines() if l.strip()]
    for e in events:
        e["recv"] /= 1000.0
        e["t"] = (e["t_mac"] / 1000.0) if e.get("t_mac") else e["recv"]
    t0, t1 = rows[0]["t_cmd"] - 1, rows[-1]["t_rel"] + 2
    evs = sorted((e for e in events if t0 <= e["recv"] <= t1 and e.get("type") in ("down", "up", "cancel")), key=lambda e: e["t"])
    out = []
    for i, r in enumerate(rows):
        end = rows[i + 1]["t_cmd"] if i + 1 < len(rows) else t1
        mine = [e for e in evs if r["t_cmd"] - 0.05 <= e["t"] < end - 0.05]
        downs = [e for e in mine if e["type"] == "down"]
        ups = [e for e in mine if e["type"] in ("up", "cancel")]
        first = downs[0] if downs else None
        out.append({"delay": None if not first else 1000 * (first["t"] - r["t_cmd"]),
                    "delay_recv": None if not first else 1000 * (first["recv"] - r["t_cmd"]),
                    "touches": len(downs),
                    "first_len": None if not first or not ups else 1000 * (ups[0]["t"] - first["t"]),
                    "release": None if not ups else 1000 * (ups[-1]["t"] - r["t_rel"])})
    ok = [o for o in out if o["delay"] is not None]
    d = sorted(o["delay"] for o in ok)
    dr = sorted(o["delay_recv"] for o in ok)
    q = lambda xs, p: xs[int(p * (len(xs) - 1))]
    print(f"{len(ok)} of {len(out)} commands produced a touch")
    print(f"command -> touch (page clock): median {st.median(d):.0f} ms, 10-90% {q(d, .1):.0f}-{q(d, .9):.0f}, std {st.pstdev(d):.0f}")
    print(f"command -> touch received:     median {st.median(dr):.0f} ms, 10-90% {q(dr, .1):.0f}-{q(dr, .9):.0f}")
    n = [o["touches"] for o in out]
    print(f"touches per tap: " + ", ".join(f"{k}: {n.count(k)}" for k in sorted(set(n))))
    fl = [o["first_len"] for o in ok if o["first_len"] is not None]
    if fl:
        print(f"first touch lasted: median {st.median(fl):.0f} ms, min {min(fl):.0f}")


if __name__ == "__main__":
    main(sys.argv[1])
