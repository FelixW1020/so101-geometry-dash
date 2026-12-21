# Stereo Madness answer key

Press and release times for Geometry Dash level 1, *Stereo Madness*. They were found by
simulating the player against the official level data, so the SO-101 can replay them on the
iPad with a stylus (an Apple Pencil at first, then a passive mesh-tip stylus).

## Files

| File | What it is |
|---|---|
| `../answer_key.py` | Simulator, search, safe windows, Monte-Carlo validation, plots, command line |
| `stereo_madness.json` | The current key: every press, its safe window, notes, sections, assumptions, validation, iPad findings. Same content as `stereo_madness_v4.json` |
| `stereo_madness_v2.json` | First full-level key (OpenGD physics). This is what the rig ran on 21 Dec |
| `stereo_madness_v3.json` | Section 1 re-centred for a weaker jump. **Superseded:** the video showed the jump is not weaker |
| `stereo_madness_v4.json` | Cube jump fitted to the iPad video; both cube sections centred for it. Ship sections as in v2 |
| `stereo_madness.gmd` | Official level data (input; not in git: download it from [gmdkit](https://github.com/UHDanke/gmdkit) `data/gmd/official/Stereo Madness.gmd`) |
| `section1_v1.json`, `full_v1.json`, `full_v1_cube2_minus30.json` | The rig's own copies and test variants (written by the rig side, not by `answer_key.py`) |
| `section1.png` | Side view of section 1: simulated path, every touch, its safe window, hitboxes |
| `section2_ship.png`, `section3_cube.png`, `section4_ship.png` | The same for the other three sections |

## Running it

```
cd ~/so101/projects/geometry_dash
source ~/so101/config.sh
$PY -I answer_key.py check      # sanity numbers: first-spike contact, jump air time and peak (fitted and OpenGD)
$PY -I answer_key.py table --section "cube 1"   # print the key
$PY -I answer_key.py validate   # Monte-Carlo of the saved key (about 1 min)
$PY -I answer_key.py report     # recompute windows, notes, validation and plots for the saved key (about 5 min)
$PY -I answer_key.py plot
$PY -I answer_key.py solve      # search everything again from scratch and overwrite the JSON (about 25 min)
```

`-I` matters: the script reads downloaded level data. `solve` repeats the method. Its result
can differ from the delivered file by a few ms per press, because the delivered key was built
in stages as the iPad results came in (cube 2 in v4 is the v2 key re-centred, not a fresh
search). `report` on the saved key reproduces the file exactly.

## Time base and format

* **All times are model time.** t = 0 is the moment the cube's centre is at x = 0, and it moves
  right at 311.58 units/s (30 units = 1 block). The rig adds its own clock offset: +0.025 s,
  measured on 21 Dec at the start of the level (see "Open problem" for drift).
* `t_down` / `t_up` are the moments the game should register the touch and the release. For a
  jump from the ground, `t_down` is the take-off seen on camera. That is what the rig was
  calibrated on (±15 ms).
* `window` is the earliest and latest `t_down` (whole touch moved, every other press fixed) that
  still gets through the section. For cube presses it is the intersection over the fitted jump
  variants, and `window_nominal_240hz` is the fitted jump alone. `release_window` is the same for
  `t_up` alone.
* `x` is the cube's position at `t_down`. `note` says what the press does, e.g. "jump from x 463:
  over 1 spike at x 525, lands on the ground". "touch starts in the air; held through the
  landing" means the touch begins before the cube lands, and the game jumps again on touchdown.
* Each press is at the centre of its window. Any window under 40 ms is flagged `risky`.

## How it works

### 1. Level

The `.gmd` file is a plist. Key `k4` holds a base64 (URL-safe) gzip of the level string:
objects separated by `;`, each `1,id,2,x,3,y,...` with `4` flip X, `5` flip Y, `6` rotation.
Ground top is y = 0 and object y is the centre. Object types come from OpenGD's `object.json`
(0 solid, 2 hazard, 5/6 portals, 7 decoration). Relevant ones in this level:

* blocks 1-4, 6, 7, 62, 65 (30 x 30)
* slab 40 (30 x 14)
* spike 8, small spike 39, medium spike 103, pit spikes 9
* ship portal 13 (x 7995, 22935 and an unreachable one at 24045), cube portal 12 (x 12555)

Decoration (id 5 and others) is ignored.

### 2. Physics

From OpenGD (`PlayerObject.cpp/.h`):

* **Motion.** `update`/`updateJump` for cube and ship. dt is in 60 fps frames; y moves with
  dt·0.9 and x with dt·5.770002·0.9 (311.58 units/s). Cube terminal fall −15.
* **Coyote rule.** The cube still counts as "on the ground" until vy < −2g.
* **Ship.** Hold gives −1.0·0.4, or 0.5 while falling. Release gives 0.8·0.4, or 1.2·0.4 while
  rising. Limits are +8 / −6.4, and vy is halved when the cube enters the ship.
* **Solids** (`collidedWithObject`). A falling player within the snap tolerance (10 cube, 6 ship)
  lands on top. A rising ship snaps under a block. Otherwise the player dies when its 9 x 9 inner
  box overlaps the block; in the snap branch the inner box is moved onto the block's x, as
  OpenGD does. Rectangle overlap is inclusive (cocos2d `intersectsRect`).
* **Holding** makes the cube jump again on every landing.

Fitted to the iPad:

* **Cube jump velocity and gravity.** 8 filmed jumps on flat ground gave air time 417 ms (413-418)
  and peak 2.24 blocks (2.22-2.25; the px-per-block scale is uncertain by about 3%).
  `fit_cube_jump` measures a simulated jump the same way (parabola fit to the centre) and solves
  for jump velocity **11.817841** and gravity **1.060229**. That is launch 21.3 blocks/s and
  gravity 103 blocks/s², matching the video's own estimate of 21.4 and 103.
* **Comparison.** OpenGD's constants (11.180032 / 0.958199), measured the same way, give 436 ms
  and 2.22 blocks.
* **Ship.** It keeps OpenGD's gravity: ship 1 flew 7/7 with it.

Assumed:

* **Integration rate.** Physics steps 240 times a second (GD 2.2's rate, which equals 4 substeps
  per 60 fps frame). A 60-steps/s model is run only as a check. Input acts from the first
  physics step at or after the registered touch.
* **Landing position.** Snapping puts the player's bottom exactly on the block top. OpenGD's
  literal `setPositionY(MaxY)` uses its own rectangle convention.
* **Hazard hitboxes.** These are not in `object.json`, so I used GD's: spike 6 x 12, small spike
  6 x 5.6, medium spike 4 x 7.6, pit spikes 9 x 7.2, all centred. Slab 30 x 14, portals 34 x 86.
  Hazards kill on overlap with the player's 30 x 30 box.
* **Ship corridor.** Floor 0 and ceiling 300 (10 blocks) after a ship portal. This matches the
  spike rows along y 0 and 300 in both ship parts.
* **Ignored:** OpenGD's x-snapping between blocks, all effects, and the coin route above the
  ceiling at the end.

### 3. Cube sections: exhaustive search, then centring

Whenever the cube is on the ground, its state depends only on the step number and the surface
it stands on. The search therefore enumerates every reachable on-ground state (about 5,000 in
section 1, 6,400 in section 3). From each one it tries "do nothing until the next on-ground
step" and "tap now" (0.12 s touch, then a 0.15 s cooldown for the arm).

A backward pass marks which states can still reach the section's end. The planner then picks
the press sequence that maximises the product of each press's chance of landing inside its run
of working steps (Gaussian noise, small cost per press).

Finally every press is moved to the centre of the intersection of its exact windows (other
presses fixed) over five jump variants, until nothing moves:

* the fitted jump
* peak 2.17 and 2.32 blocks at 417 ms (2.29 in section 3, see below)
* air time 413 and 421 ms at 2.24 blocks

**Why section 3 stops at 2.29.** The level itself caps the jump: with a peak of 2.30 blocks or
more, nothing clears the triple spike under the hanging spikes at x 20959-21009 (the cube's top
must stay below y 99). Real players get through, so the real peak is below 2.30 blocks.

### 4. Ship sections: hops between resets

A ship that slides along the floor, a block top or a block's underside has a fixed height and
zero vertical speed, so it has forgotten every earlier timing error. The ship parts are planned
as hops from one such "reset" to the next. Each hop starts from a sliding state, has one or two
touches, and must end sliding on the named surface.

* Ship 1 has four hops: over the spike strip at x 9435-9885, the pillar at 10260, and the 1-2-3
  steps at 10920-11310, then up into the end corridor.
* Ship 2 has five: into funnel 1, into funnel 2, onto the table top at 24360, up against the
  underside of the hanging block at 24810, then one long flight between the spike rows to the
  end corridor.

Each hop is seeded from a grid of 1- and 2-touch candidates and then polished by a local
search. That search maximises Monte-Carlo survival under independent jitter on every press and
release (σ 10 ms) plus 60 fps input quantisation. Touches are at least 0.12 s long with gaps of
at least 0.17 s, a margin over the arm's 0.10 / 0.15 s limits.

The last flight (x 24915-26010) has no surface to slide on. It uses a beam search over short
touches that keeps the ship near the band centre (y 150), scoring each new stretch by its own
clearance, then a Monte-Carlo polish.

### 5. Validation

Every Monte-Carlo run replays the whole key from t = 0 with random timing errors. Conditions:

* uniform ±15 ms per touch (the rig's measured error)
* Gaussian σ 10 ms and σ 6 ms per touch
* a shared clock-offset error of up to ±20 ms
* extra 60 fps quantisation (this double-counts the frame delay)
* a stress test with independent errors on press and release
* the 60 Hz physics model

Survival is counted to the end of each section. The checks also cover hazard hitboxes ×0.5 to
×2, the inner box from 6 to 15 units, and every jump variant at ±15 and ±30 ms.

## Results (v4)

Whole level in the fitted model at 240 Hz: **completes the level**; 60 Hz model: dies at x 20980 (model t 67.33 s).

| Section | x range | Model time (s) | Touches | Narrowest window | Monte-Carlo ±15 ms per touch (1000 runs) |
|---|---|---|---|---|---|
| cube 1 (cube) | 0-7964 | 0.00-25.56 | 29 | 133 ms (press 6) | 100.0% |
| ship 1 (ship) | 7964-12523 | 25.56-40.19 | 6 | 296 ms (press 30) | 100.0% |
| cube 2 (cube) | 12523-22940 | 40.19-73.62 | 49 | 62 ms (press 54) | 100.0% |
| ship 2 (ship) | 22940-26550 | 73.62-85.21 | 11 | 75 ms (press 89) | 100.0% |

No window is under 40 ms (risky presses: none). Survival to the end of each section, 1000 full-level runs per condition:

| Condition | cube 1 | ship 1 | cube 2 | ship 2 (= level complete) |
|---|---|---|---|---|
| uniform +/-15 ms per touch (the rig's measured take-off error) | 100.0% | 100.0% | 100.0% | 100.0% |
| gaussian sd 10 ms per touch | 100.0% | 100.0% | 99.8% | 99.3% |
| gaussian sd 6 ms per touch (arm spec) | 100.0% | 100.0% | 100.0% | 100.0% |
| uniform +/-15 ms per touch + clock offset wrong by up to +/-20 ms (same for every touch) | 100.0% | 100.0% | 99.3% | 99.3% |
| uniform +/-15 ms per touch + extra 60 fps quantisation (double counts the frame delay) | 100.0% | 100.0% | 100.0% | 99.8% |
| stress: uniform +/-15 ms on press and release independently | 100.0% | 100.0% | 100.0% | 63.6% |
| stress: gaussian sd 10 ms on press and release independently | 100.0% | 100.0% | 99.8% | 57.4% |
| 60 Hz physics model, uniform +/-15 ms per touch | 100.0% | 100.0% | 0.0% | 0.0% |

Cube sections under each jump variant (300 runs each, uniform error per touch):

| Section | Jump | ±15 ms | ±30 ms |
|---|---|---|---|
| cube 1 | peak 2.24 blocks, air 417 ms | 100.0% | 100.0% |
| cube 1 | peak 2.17 blocks, air 417 ms | 100.0% | 100.0% |
| cube 1 | peak 2.32 blocks, air 417 ms | 100.0% | 100.0% |
| cube 1 | peak 2.24 blocks, air 413 ms | 100.0% | 100.0% |
| cube 1 | peak 2.24 blocks, air 421 ms | 100.0% | 100.0% |
| cube 1 | OpenGD constants (peak 2.22, air 436 ms) | 100.0% | 100.0% |
| cube 2 | peak 2.24 blocks, air 417 ms | 100.0% | 100.0% |
| cube 2 | peak 2.17 blocks, air 417 ms | 100.0% | 100.0% |
| cube 2 | peak 2.29 blocks, air 417 ms | 100.0% | 100.0% |
| cube 2 | peak 2.24 blocks, air 413 ms | 100.0% | 100.0% |
| cube 2 | peak 2.24 blocks, air 421 ms | 100.0% | 100.0% |
| cube 2 | OpenGD constants (peak 2.22, air 436 ms) | 100.0% | 94.3% |

Section 1 with other hitbox sizes (300 runs, ±15 ms): hazard hitboxes x0.5 100%, hazard hitboxes x1.5 100%, hazard hitboxes x2.0 100%, inner box 6 x 6 100%, inner box 15 x 15 100%.

### Section 1 key (model time; the rig adds +0.025 s)

| # | t_down | t_up | x | window | width | what it does |
|---|---|---|---|---|---|---|
| 1 | 1.477 | 1.597 | 460 | 1.363-1.592 | 229 ms | jump from x 462: over 1 spike at x 525, lands on the ground at x 592 (same height) |
| 2 | 2.979 | 3.099 | 928 | 2.900-3.058 | 158 ms | jump from x 930: over 2 spikes at x 975-1005, lands on the ground at x 1059 (same height) |
| 3 | 4.479 | 4.599 | 1396 | 4.383-4.575 | 192 ms | jump from x 1397: over 2 spikes at x 1455-1485, lands on a surface 1 block up at x 1510 (up 1 block) |
| 4 | 4.852 | 4.972 | 1512 | 4.729-4.975 | 246 ms | jump from x 1514: over a pit, lands on a surface 2 blocks up at x 1627 (up 1 block) |
| 5 | 5.242 | 5.362 | 1633 | 5.104-5.379 | 275 ms | jump from x 1634: over a pit, lands on a surface 3 blocks up at x 1747 (up 1 block) |
| 6 | 7.496 | 7.616 | 2336 | 7.429-7.562 | 133 ms | jump from x 2337: over 2 spikes at x 2385-2415, lands on the ground at x 2467 (same height) |
| 7 | 8.015 | 8.135 | 2497 | 7.800-8.229 | 429 ms | jump from x 2499: lands on a surface 1 block up at x 2612 (up 1 block) |
| 8 | 8.998 | 9.118 | 2804 | 8.863-9.133 | 271 ms | jump from x 2806: over a pit, lands on a surface 1 block up at x 2935 (same height) |
| 9 | 9.660 | 9.780 | 3010 | 9.546-9.775 | 229 ms | jump from x 3012: over 1 spike at x 3075, lands on a surface 1 block up at x 3142 (same height) |
| 10 | 10.371 | 10.491 | 3231 | 10.258-10.483 | 225 ms | jump from x 3233: over a pit, lands on a surface 2 blocks up at x 3346 (up 1 block) |
| 11 | 11.202 | 11.322 | 3490 | 11.088-11.317 | 229 ms | jump from x 3492: over 1 spike at x 3555, lands on a surface 2 blocks up at x 3622 (same height) |
| 12 | 11.998 | 12.118 | 3738 | 11.896-12.100 | 204 ms | jump from x 3740: over a pit, lands on a surface 3 blocks up at x 3853 (up 1 block) |
| 13 | 12.367 | 12.487 | 3853 | 12.250-12.483 | 233 ms | jump from x 3855: over a pit, lands on a surface 4 blocks up at x 3967 (up 1 block) |
| 14 | 12.746 | 12.866 | 3971 | 12.621-12.871 | 250 ms | jump from x 3973: over a pit, lands on a surface 5 blocks up at x 4086 (up 1 block) |
| 15 | 13.125 | 13.245 | 4090 | 12.996-13.254 | 258 ms | jump from x 4091: over a pit, lands on a surface 6 blocks up at x 4204 (up 1 block) |
| 16 | 13.508 | 13.628 | 4209 | 13.375-13.642 | 267 ms | jump from x 4210: over a pit, lands on a surface 7 blocks up at x 4323 (up 1 block) |
| 17 | 13.902 | 14.022 | 4332 | 13.758-14.046 | 288 ms | jump from x 4334: over a pit, lands on a surface 6 blocks up at x 4476 (down 1 block) |
| 18 | 14.675 | 14.795 | 4572 | 14.567-14.783 | 217 ms | jump from x 4574: over 2 spikes at x 4635-4665, lands on a surface 8 blocks up at x 4659 (up 2 blocks) |
| 19 | 15.398 | 15.518 | 4798 | 15.242-15.554 | 312 ms | jump from x 4800: over 1 spike at x 4875, lands on a surface 8 blocks up at x 4885 (up 2 blocks) |
| 20 | 17.144 | 17.264 | 5342 | 17.008-17.279 | 271 ms | jump from x 5344: lands on a surface 6 blocks up at x 5457 (up 1 block) |
| 21 | 17.533 | 17.653 | 5463 | 17.396-17.671 | 275 ms | jump from x 5464: over 2 spikes at x 5535-5565, lands on a surface 4 blocks up at x 5619 (down 2 blocks) |
| 22 | 18.629 | 18.749 | 5804 | 18.492-18.767 | 275 ms | jump from x 5806: over a pit, lands on a surface 4 blocks up at x 5936 (same height) |
| 23 | 19.073 | 19.193 | 5943 | 18.933-19.212 | 279 ms | jump from x 5945: over 1 spike at x 6015, over a pit, lands on a surface 3 blocks up at x 6087 (down 1 block) |
| 24 | 19.867 | 19.987 | 6190 | 19.750-19.983 | 233 ms | jump from x 6191: over 1 spike at x 6255, over a pit, lands on a surface 2 blocks up at x 6334 (down 1 block) |
| 25 | 20.663 | 20.782 | 6438 | 20.558-20.767 | 208 ms | jump from x 6439: over a pit, lands on a surface 3 blocks up at x 6552 (up 1 block) |
| 26 | 21.031 | 21.151 | 6553 | 20.913-21.150 | 238 ms | jump from x 6555: over a pit, lands on a surface 4 blocks up at x 6668 (up 1 block) |
| 27 | 21.410 | 21.530 | 6671 | 21.283-21.538 | 254 ms | jump from x 6673: over a pit, lands on a surface 5 blocks up at x 6786 (up 1 block) |
| 28 | 21.792 | 21.912 | 6790 | 21.663-21.921 | 258 ms | jump from x 6791: over a pit, lands on a surface 6 blocks up at x 6904 (up 1 block) |
| 29 | 22.183 | 22.303 | 6912 | 22.042-22.325 | 283 ms | jump from x 6913: over a pit, lands on a surface 7 blocks up at x 7026 (up 1 block) |

The other sections are in the JSON and in `answer_key.py table`. The plots show every touch.

## What the iPad runs showed (21 Dec)

* **Clock.** The model's spike-contact times and the speed matched; the rig's start reference
  is model + 0.025 s.
* **v2, section 1.** 10 of 14 attempts got through. The 4 failures were at the first slab
  staircase (presses 13-15).
* **Ship 1.** Flown 7/7.
* **v2, cube 2 deaths** (rig clock):
  * 43.0 s (twice, after press 38)
  * 46.5 s (press 45)
  * 50.4 s (press 48)
  * 54.1 s (four times, press 54, the hanging triple spike; the cube did not leave the ground)
* **The jump.** Measured on video, it is about 3% higher and 4% shorter in time than OpenGD's.
  v3's "weaker jump" guess was wrong and is superseded by v4.
* **What the fitted model says about those deaths.** With the fitted jump, the v2 key survives
  100% at ±15 ms in both cube sections. So the arc does not explain the deaths.
* **The timing clue.** Moving every cube-2 press 30 ms earlier removed the 43-50 s deaths. The
  presses were therefore about 30 ms late in game time there, although on time at the start.

## Open problem: the rig and game clocks may drift apart

A 0.07% rate difference (30 ms by 45 s) between the rig's clock and the game's would explain
the cube-2 results. So would a start reference that varies from attempt to attempt.

**Check:** on video, read the rig clock when the cube enters the cube portal (model 40.19 s,
x 12523) and the second ship portal (model 73.50 s, x 22903).

**If the offset there is not +0.025 s,** use t_rig = offset_start + t_model × (1 + drift), with
the drift from those two points. A cheaper alternative is to re-sync on each portal: the portal
flash is easy to detect on camera.

## Assumptions most likely to be wrong, and how one 30 fps video checks each

1. **Clock offset and drift** (see above).
   *Check:* with no input, the cube first overlaps the first spike's red core at model 1.629 s
   (x 507.6). The portal entries give two more points.
2. **Cube jump onto blocks and slabs.** Only flat-ground jumps were filmed.
   *Check:* on the first slab staircase (model 11.9-14.1 s), the model lands the cube on slab 1
   at x ≈ 3845. Each later slab is then landed about 0.40 s after the previous one (slabs are
   120 units = 0.385 s apart).
3. **Spike hitbox 6 x 12 at the centre** (the cube may graze the tip).
   *Check:* jump 10, 20, 30 ms past a window's late edge at the first spike. Dying well before
   the edge means larger hitboxes and narrower windows everywhere.
4. **Ship physics** (OpenGD gravity for the ship) and the 10-block corridor.
   *Check:* film hop A (press 30). The model climbs from the floor to about 6.4 blocks at
   x 9530 and is back on the floor by x 9960. A peak more than half a block off means the ship
   touches must be re-solved.
5. **Input registration.** The game registers a touch on the next rendered frame, and every
   arm touch registers.
   *Check:* press 54 "did not leave the ground" four times. Check on video whether the pencil
   touched at all (a missed touch looks exactly like that).

## Known limits

* **The 60 Hz model is a check only.** In single 1/60 s steps, a fast fall moves the cube
  13.5 units per step and can skip the "land on top" zone of a thin slab (x 20189). GD 2.2
  steps 240 times a second, where the landing works.
* **The last ship flight (x 24915-26010) is open-loop for 3.5 s.** It survives 99.5-100% with
  timing noise per touch. If press and release jitter independently, touch lengths vary,
  vertical-speed errors pile up, and survival drops to about 60%. Steady touch lengths matter
  here.
* **Hitbox sizes are GD values from memory,** not the game's own tables. Section 1 survives
  100% with hazard hitboxes from ×0.5 to ×2.
