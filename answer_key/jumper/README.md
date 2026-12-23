# Jumper answer key

Press and release times for Geometry Dash level 7, *Jumper*, found by simulating the player
against the official level data. Same method as [Stereo Madness](../README.md), with three
additions:

- the game's gravity flips, orbs and pads in the simulator;
- a route search for the two ship sections;
- a camera feedback loop that steers the ship while it flies (`shipfb.py`, run by `autoplay.py
  --ship-feedback`).

**The arm completed Jumper with `../jumper.json` on 23 Dec 2026 at 00:42** (key v5.1, 115 presses:
the ship routes cross every portal in the lower part of its opening, and the steering may hold the
ship into a portal). The numbers and plots below describe the first key of 22 Dec 20:30 (152
presses); [NOTEBOOK.md](../../NOTEBOOK.md) has every version since and why it changed. Earlier keys:
`../jumper_v3.json` (run 10's), `../jumper_v4.json`; `../jumper_v5_1.json` is the completing key.

## Files

| File | What it is |
|---|---|
| `../../gdsim.py` | The simulator: answer_key.py's physics plus gravity portals, yellow pads, yellow orbs and OpenGD's hitbox table |
| `../../gdship.py` | Ship sections: many noisy copies at once (numpy), the route search, the simulated camera feedback |
| `../../jumper_key.py` | Sections, cube search, re-centring over physics variants, the whole solve, validation, plots, export |
| `../jumper.json` | The key: 152 presses (`t_down`, `t_up`, `section`), the sections, the data the ship feedback needs (reference path, sensitivities, planned landings, gravity flips), the solve details and the validation |
| `../jumper.gmd` | Official level data (input; not in git: download it from [gmdkit](https://github.com/UHDanke/gmdkit) `data/gmd/official/Jumper.gmd`) |
| `overview.png` | The level's hitboxes, section by section |
| `cube1.png` ... `cube3.png`, `ship1.png`, `ship2.png` | Each section: path, every touch (numbered), hitboxes |

## Running it

```
cd ~/so101/projects/geometry_dash
source ~/so101/config.sh
$PY -I gdsim.py selftest          # gdsim reproduces answer_key.py on the Stereo Madness key
$PY -I gdship.py selftest         # the numpy ship simulator reproduces gdsim
$PY -I jumper_key.py sections     # the five sections
$PY -I jumper_key.py solve        # everything (~12 min) -> answer_key/jumper.json
$PY -I jumper_key.py validate     # noise, physics variants, ship feedback table (~5 min)
$PY -I jumper_key.py plot         # the section pictures
```

## The level

85 s at normal speed, five sections:

| section | x | time (s) | what is in it |
|---|---|---|---|
| cube 1 | 0-6741 | 0-21.6 | pillars one block wide with pillars hanging above; a pad; two orbs into a flip portal; upside down along the ceiling; one more orb |
| ship 1 | 6741-10103 | 21.6-32.4 | spikes along floor and ceiling; four funnels, gravity flips in three of them; hanging and standing spikes between them |
| cube 2 | 10103-16815 | 32.4-54.0 | platforms; a double corridor with two upside-down stretches |
| ship 2 | 16815-20167 | 54.0-64.7 | single blocks at many heights, each with a spike on its left |
| cube 3 | 20167-26557 | 64.7-85.2 | an orb, a pad, two orbs into a flip portal, upside down under a long ceiling, back down |

## Physics added (from OpenGD's code)

- **Orb (id 36, 36x36):** a jump in the air at the cube's jump speed, only for a press that
  starts in the air. A jump from the ground or a landing uses the press up. The finger may come
  down before the orb is reached, as long as it is still down when the cube overlaps the orb.
- **Pad (id 35, 25x4):** vy = 16 x (the fitted jump's speed-up, 1.057) on contact, once.
- **Gravity portals (ids 10/11, 25x75):** vy halves on a flip. Upside down, everything is
  mirrored, the cube lands under blocks, and it dies if it touches the floor.
- **Hitboxes** from OpenGD's table (`LongData.cpp`). The pit spike is 9 x 10.8 there (answer_key.py
  used 9 x 7.2; both are checked).
- The cube's jump is the one fitted to the iPad video for Stereo Madness; the ship is OpenGD's.

## Cube sections

Every reachable state where the cube stands on something, plus every state in the air within one
tap of an unused orb; press or wait at each. Then every press goes to the middle of the overlap of
its safe windows (others fixed) under all of these:

- the jump: peak 2.24 / 2.17 / 2.29 blocks at 417 ms, and 413 / 421 ms at 2.24 blocks;
- the orb at ±4%;
- the pad at OpenGD's literal 16, the nominal 16.9, and 4% above;
- the old pit-spike hitbox.

Each cube section survives 98.5-100% of 400 noisy copies under every one of those.

## Ship sections and the camera feedback

Open loop (fixed touch times), the ship sections fail: every rhythm that keeps the ship level
spreads noisy copies to about ±50 units within 2 s, and ship 1 has 2-3 s stretches with nothing
to land on. The plan is to steer it from the scene camera:

- **The route:** a target line that keeps the most clearance any path can keep (with the slope
  limited to what the ship can fly), and a beam search over touches that follows it. Ship 1 keeps
  31.5 units from every spike and block, ship 2 25 units.
- **The feedback, simulated:**
  - The camera sees the ship's height 30 times a second, 0.24 s late.
  - A Kalman filter estimates four things: the ship's distance from the route, the rate of that
    error, a hold-length bias, and any error in the camera's delay.
  - Every press and release is decided 0.06 s before it is due. It moves by at most ±15 ms,
    plus the learned bias (at most ±30 ms).
  - After a planned landing on a block, the filter resets.

Simulated with 300 fresh noisy copies (per-event jitter sd 6 ms, clock offset ±10 ms, hold bias
±8 ms, 60 fps input). Survival of each ship section:

| condition | ship 1 | ship 2 |
|---|---|---|
| as planned | 95% (no feedback: 12%) | 96% (18%) |
| camera noise sd 1 or 4 units | 95% | 96-97% |
| camera delay misjudged by ±20 ms | 91-95% | 94% |
| ship physics 3% faster / slower | 93-95% | 95-96% |
| hold lengths 15 ms long | 89% | 91% |
| hold lengths 15 ms short | 58% | 84% |
| touch jitter sd 10 ms | 74% | 75% |

## Not yet checked on the iPad

- The orb and pad strengths, and the upside-down cube on the floor. These are the first things
  to film.
- The camera feedback itself: it is simulated, not built into `autoplay.py`.
- Finding the player on camera. Jumper's background turns green in parts of cube 1, ship 1 and
  ship 2, and the camera finds the player by its green colour. Plan: white icon colours for this
  level.
