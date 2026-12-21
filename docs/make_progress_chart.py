"""Progress chart: how far each attempt got, run by run, on 21 Dec 2026.

    $PY docs/make_progress_chart.py      # writes docs/img/25_progress.png

Each dot is one attempt: where it died, as % of the level (death time / 84.7 s; the level runs at
constant speed). Death times are read from the camera: the next attempt's start minus the 0.99 s
respawn. After a new best the game waits ~0.6 s longer, so a few readings are up to 0.6 s
(0.7%) high. Readings that could only come from a missed restart are left out (one in run 2).
"""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

LEVEL_S = 84.7
RUNS = [  # (label, death times in s)
    ("Felix, space bar\n15:25\n(stylus not\nregistering well)",
     [1.73, 1.68, 1.68, 3.16, 1.68, 3.15, 4.64, 1.70, 3.15, 1.79, 1.72, 4.64, 1.71]),
    ("autoplay, 2 jumps\nfrom the level file\n16:22",
     [5.34, 4.68, 4.68, 4.68, 5.18, 4.69, 4.67, 4.69, 5.18]),
    ("answer key,\nfirst section\n(29 presses)\n16:30",
     [31.10, 30.25, 12.77, 30.77, 30.27, 30.78, 30.22, 33.44, 30.76, 30.24, 12.78, 13.17, 30.77, 36.16]),
    ("full key\n(95 presses)\n16:44",
     [50.43, 43.05, 46.51, 43.05, 54.12, 54.81, 54.71]),
    ("full key, second\ncube section\n30 ms earlier\n16:51",
     [54.69, 54.12, 54.68, 66.38, 59.00, 62.64]),
    ("v4 key (refitted\njump), as is\nand 30 ms earlier\n17:19-17:26",
     [48.82, 3.14, 43.05, 43.55, 14.87, 43.04, 36.22, 13.58, 13.63, 12.77, 54.67, 20.98]),
    ("best key + self-\ncorrection from\npress 50\n17:29",
     [54.69, 12.74, LEVEL_S]),
]
SECTIONS = [(0, 25.66, "cube"), (25.66, 40.29, "ship"), (40.29, 73.61, "cube"), (73.61, LEVEL_S, "ship")]

INK, INK2, BLUE, BAND, GRID = "#191919", "#666666", "#257de0", "#f2f2f2", "#e6e6e6"

fig, ax = plt.subplots(figsize=(11.5, 5.8), dpi=150)
fig.patch.set_facecolor("white")
for i, (a, b, name) in enumerate(SECTIONS):
    lo, hi = 100 * a / LEVEL_S, 100 * b / LEVEL_S
    if i % 2 == 0:
        ax.axhspan(lo, hi, color=BAND, zorder=0, lw=0)
    ax.text(len(RUNS) - 0.42, (lo + hi) / 2, f"{name}\n{lo:.0f}-{hi:.0f}%", va="center", ha="left",
            fontsize=8.5, color=INK2)
rng = np.random.default_rng(3)
best = (0, 0, 0)
for k, (label, deaths) in enumerate(RUNS):
    y = 100 * np.array(deaths) / LEVEL_S
    x = k + rng.uniform(-0.18, 0.18, len(y))
    ax.scatter(x, y, s=46, color=BLUE, edgecolor="white", linewidth=1.6, zorder=3)
    if y.max() > best[0]:
        best = (y.max(), x[np.argmax(y)], k)
ax.annotate("LEVEL COMPLETE (17:31)" if best[0] >= 99.9 else f"best: {best[0]:.0f}%", (best[1], best[0]),
            xytext=(best[1] - 1.9, best[0] - 4), fontsize=9.5, color=INK, fontweight="bold",
            arrowprops=dict(arrowstyle="-", color=INK2, lw=0.8))
ax.set_xticks(range(len(RUNS)))
ax.set_xticklabels([r[0] for r in RUNS], fontsize=8.3, color=INK)
ax.set_xlim(-0.6, len(RUNS) - 0.45 + 0.55)
ax.set_ylim(0, 104)
ax.set_ylabel("where the attempt died, % of the level", fontsize=9.5, color=INK)
ax.yaxis.grid(True, color=GRID, lw=0.8, zorder=1)
ax.set_axisbelow(True)
for s in ("top", "right", "left"):
    ax.spines[s].set_visible(False)
ax.spines["bottom"].set_color("#bdbdbd")
ax.tick_params(axis="y", colors=INK2, labelsize=8.5, length=0)
ax.tick_params(axis="x", length=0)
ax.set_title("Stereo Madness on an iPad, played by the SO-101: how far each attempt got (21 Dec 2026)",
             fontsize=11, color=INK, loc="left", pad=12)
fig.text(0.01, 0.01, "Each dot is one attempt; the dot at 100% finished the level. Death times from the camera; a few "
         "up to 0.7% high (the game waits longer after a new best).", fontsize=7.8, color=INK2)
fig.tight_layout(rect=(0, 0.03, 1, 1))
out = Path(__file__).resolve().parent / "img" / "25_progress.png"
fig.savefig(out, facecolor="white")
print(out)
