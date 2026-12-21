# SO-101 plays Geometry Dash

A low-cost SO-101 arm holds a stylus and plays Geometry Dash's first level (Stereo Madness) on an
iPad. **On 21 Dec 2026 at 17:31 it completed the level by itself**: 95 presses computed from the
official level file and a simulation of the game's physics, timed from what its camera sees, with
one press adjusted by its own self-correction after an earlier death.

[![level complete](docs/img/27_level_complete_frames.jpg)](docs/media/26_level_complete.mp4)

- **Videos:** [**level complete**](docs/media/26_level_complete.mp4) ·
  [78% run](docs/media/24_best_run_78pct.mp4) ·
  [first section cleared](docs/media/22_first_section_clear.mp4) ·
  [first autonomous jumps](docs/media/20_autoplay_first_jumps.mp4) ·
  [the tap, tuned](docs/media/15_tap_test_B.mp4)
- **How it got here, including everything that failed:** [NOTEBOOK.md](NOTEBOOK.md)
- **The first plan** (learning from teleoperated play; later changed): [docs/PLAN.md](docs/PLAN.md)

![progress](docs/img/25_progress.png)

## How it works

1. **The tap.** The arm holds a passive mesh-tip stylus straight down (85 deg) over a spot near the
   screen's bottom-right corner. A press eases the stylus 6 mm past first touch over 80 ms; it
   waits ~8.5 mm above the glass, out of the touch sensor's range (closer, a passive stylus fades
   within minutes). 40 of 40 test taps registered as single touches, 52 +/- 4 ms after the command.
2. **The answer key** ([answer_key/](answer_key/)). No list of press times exists for this level, so
   it is computed: the official level file (every spike, block and portal, from
   [gmdkit](https://github.com/UHDanke/gmdkit)) and the player physics of
   [OpenGD](https://github.com/Open-GD/OpenGD) (an open-source re-implementation) go into a
   simulator, which searches for presses that survive and puts each at the centre of its safe
   window. 95 presses cover the level: taps for the cube, timed holds for the ship.
3. **Timing from the camera.** After every death the game restarts and shows "ATTEMPT N", which then
   scrolls left with the level at a constant speed. The scene camera finds the word by template
   matching in the straightened screen and fits its motion: the attempt's start to ~2 ms. Each
   press is commanded at start + key time - 0.275 s (the arm's delay plus the screen-to-camera
   delay, measured in the game by watching when the cube leaves the ground), each release 40 ms
   later than that (the stylus leaves the glass faster than it lands).
4. **Self-correction** (`--tune`): the death time (next start - 0.99 s respawn) says which press
   failed; it is tried 30, 60, 90 ms earlier and later in turn until the cube gets further.

## Hardware

- SO-101 follower (12 V). Ports are in `~/so101/config.sh`. The leader arm is not needed.
- **Scene camera:** Orbbec Astra Pro, ~58 cm up and ~78 cm in front of the arm, looking down ~38
  deg; read at 1280x720, 30 fps through OpenCV. It sees everything ~0.24 s late.
- **Wrist camera:** USB2.0_CAM1 on the gripper (its 1280x720 mode is the full view).
- **iPad** (11-inch, 1180x820 points) flat in front of the arm, landscape, the game's top edge
  toward the camera. **For play:** Auto-Lock Never, Airplane Mode (the free game shows adverts
  otherwise), Do Not Disturb (no banners over the tap spot).
- **Stylus:** passive mesh tip, clamped in the jaws (40 raw units past contact) and taped. (An
  Apple Pencil also works, with timing as steady as 3 ms, but it ran flat after ~2 h and then
  stopped registering; see the notebook.)

## Safety

- Every move is announced before it runs, moves slowly, and stops if a joint falls behind its goal.
  Straight-line moves are solved in full before anything moves.
- **Touch-downs have a hard floor** 6 mm below the last measured first touch (a re-mount:
  `--new-mount --max-drop`), a load stop for gross pushes, and lift clear after any stop. (Added
  after a touch-down with a dead Pencil went 4.5 cm past the glass and bent it.)
- Tap tests stop after 3 taps in a row with no touch. Tap poses older than the last stylus
  measurement are refused.
- Motors cut out at 70 C and would drop the arm; runs stop at 62 C. `arm.py status` prints them.
- `arm.py freedrive` (8 s countdown, hold the arm: it drops) and `arm.py hold` (back on where it
  is). Feetech servos switch their torque on when sent a goal, so gripper commands write the
  gripper's goal only.

## Running it

Everything from this folder after `source ~/so101/config.sh` (which sets `$PY`).

1. **Test page** (for calibration and tap tests): `node tap_page/server.js 8765
   runs/tap_events.jsonl`; on the iPad open `http://<Mac's address>:8765/` (`ipconfig getifaddr
   en0`) in Safari, tap "Tap for full screen".
2. **Screen calibration:** `$PY rig_check.py --save` (the page shows five ArUco tags; corners to
   ~0.5 px; reports how far the iPad moved since the last save).
3. **Stylus:** `$PY arm.py release`, put it in, `$PY arm.py grip`, `$PY arm.py squeeze 40`, tape.
4. **Touch height and aim:** `$PY tap_setup.py --pitch 85 --probe --new-mount --max-drop 3`
   (start ~2 cm above the expected touch), then `$PY tap_setup.py --pitch 85` (aims at the ring,
   saves hover and press poses).
5. **Tap check:** `$PY tap_test.py --n 20 --hold 0.15 --hover 1.8 --press 0.6 --press-ms 80
   --release-ms 80 --settle 0`.
6. **Switch the iPad to Geometry Dash** (Airplane Mode, Do Not Disturb), start Stereo Madness, hands
   off.
7. **Calibrate the timing in the game:** `$PY autoplay.py --calibrate 1.0 --attempts 6` (prints the
   offset to use).
8. **Play:** `$PY autoplay.py --key answer_key/completed_level.json --offset 0.275 --attempts 8
   --record [--tune --tune-from 50]` (the key that completed the level). When the level is
   completed the game stops restarting: end the run with Ctrl-C so the video is written.
9. **Clip:** `$PY highlight.py runs/autoplay/<stamp> --attempt N --wrist runs/rec/<wrist>.mp4
   --name NAME --caption "..."`.

Playing by hand through the arm: `$PY play.py --hover 1.8 --press 0.6 --min-hold 0.1` (hold space
to press; records both cameras and every key for learning).

## Files

- `autoplay.py`: plays from an answer key; finds each attempt's start; calibration; self-correction.
- `answer_key.py`, `answer_key/`: the level file, the simulator and search, the keys
  (`stereo_madness_v2.json` full level in model time; `full_v1*.json` in the robot's time base),
  section plots ([ship 1](answer_key/section2_ship.png)), README.
- `play.py`: the space-bar player and recorder (the arm's press motion lives here: `Tapper`).
- `highlight.py`: clips with the straightened game, both cameras, attempt clock and press markers.
- `screen.py` (straighten the screen out of the camera picture; find and track the lit screen),
  `progress.py` (read the progress bar, split a session into attempts): perception, built by an
  agent, tested offline.
- `dataset.py`, `net.py`, `timing.py`, `train.py`, `policy.py`: learning when to press from
  recorded play (the plan's model B), built by an agent, tested on synthetic sessions; not yet
  trained on real play.
- `arm.py` (arm commands and the `Arm` class), `kin.py` (kinematics), `cams.py` (camera recording),
  `rig_check.py` (screen calibration), `tap_setup.py` / `tap_test.py` (touch height, aim, tap tests),
  `page.py` + `tap_page/` (the test page), `snap.py`, `doc.py` (pictures and clips; barcodes on the
  shipping boxes blurred).
- `rig.json`: the measured setup. `docs/data/`: tap test results. `runs/`: recordings (not in git).
- `tests/`: offline tests for the perception and learning code.

## Documentation

Every step is in the notebook with pictures and clips: `$PY doc.py still/clip/record`, and
`highlight.py` for game clips. `docs/make_progress_chart.py` draws the progress chart.
