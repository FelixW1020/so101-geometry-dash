# SO-101 plays Geometry Dash

A low-cost SO-101 arm holds an Apple Pencil and plays Geometry Dash's first level (Stereo
Madness) on an iPad. It sees the game only through its two cameras, and it learns from
teleoperated play. The score is the % of the level reached. Jump windows in this game are about
50 to 100 ms, so the real question is whether a cheap arm with a camera-to-touch delay of a few
hundred milliseconds can be taught to time them.

- How it got here, including what failed: [NOTEBOOK.md](NOTEBOOK.md)
- The plan: [docs/PLAN.md](docs/PLAN.md)

![iPad in front of the arm](docs/img/02_ipad.jpg)

## Hardware

- SO-101 follower (12 V) and leader (5 V). Ports and IDs are in `~/so101/config.sh`.
- **Scene camera:** Orbbec Astra Pro, about 58 cm up and 78 cm in front of the arm, looking down
  ~38 deg (the hand-video project's placement, unchanged).
- **Wrist camera:** USB2.0_CAM1 on the gripper.
- An 11-inch iPad (1180x820 points) lying flat in front of the arm, in landscape. The game's top
  edge faces the camera. Auto-Lock is off, brightness fixed and Rotation Lock on.
- Apple Pencil held along the jaws, writing tip ~9 cm past the fingertips, with tape wrapped round
  the jaws and the Pencil together so a press cannot push it back. The jaws open sideways at wrist
  roll +16 deg; the gripper points 65 deg down for tapping.

## Safety

- Every arm command moves slowly (about 25 deg/s). A move stops if a joint falls behind its goal.
- The arm keeps holding after each command; `arm.py park` folds it and releases the motors.
  Take the Pencil out first.
- The motors cut out at 70 C and would drop the arm. `arm.py status` prints temperatures, and
  long runs stop at 62 C. Keep the wrist near its resting roll: twisting it ~90 deg strains the
  cables and heats the roll motor (see the notebook).

## Steps (as built so far)

Run everything from this folder after `source ~/so101/config.sh` (that sets `$PY`).

1. **Test page server** (keep it running):
   `node tap_page/server.js 8765 runs/tap_events.jsonl`
2. **On the iPad**, open `http://<this Mac's address>:8765/` in Safari and tap "Tap for full
   screen". `ipconfig getifaddr en0` prints the Mac's address. The page shows four coloured
   corners, flashes white while touched, and reports every touch to the Mac.
3. **Hand over the Pencil:**
   - `$PY arm.py handoff` holds the gripper out, level and open (or `$PY arm.py release` opens
     the jaws wherever the arm is).
   - Lay the Pencil along the jaws, writing tip out, and hold it there.
   - `$PY arm.py grip` closes slowly until the jaws meet it and holds 30 raw units (~2.6 deg)
     past contact; `$PY arm.py squeeze 40` holds a little tighter.
   - Wrap tape round the jaws and the Pencil together. Tape on the Pencil alone, or a tighter
     squeeze, does not stop it creeping back under repeated presses (see the notebook).
4. **Find the screen:** `$PY rig_check.py --save` reports the screen's size in the picture, glare
   and full-screen state, and stores its corners.
5. **Find the glass:** `$PY tap_setup.py --pitch 65 --probe --lift 2` lifts 2 cm, then lowers the
   Pencil straight down until the page reports a touch (where the tip lands relative to the
   gripper). `$PY tap_setup.py --pitch 65` then aims at the ring, corrects sideways onto it, and
   saves hover and press poses.
6. **Tap test:** `$PY tap_test.py --n 50 --hover 0.8 --press 0.4 --press-ms 60 --release-ms 80
   --settle 0.6 --settle-ms 100` (setting B) taps 50 times and reports how many registered, how
   many were one single touch, the command-to-touch delay and its spread, and where the arm
   really waited before each press. Setting B gave 50 of 50 single touches at 56 ms +/- 3 ms.
   The press is eased onto the glass (a full-speed hit bounces), and every lift goes past hover
   and comes back down to it (gear friction leaves the arm low when it comes up to a pose).

Still to build (see the plan): the progress-bar reader, the teleop recorder, training and the
policy runner.

## Files

- `arm.py`: arm commands (status, handoff, free, grip, squeeze, release, tip, park) and the `Arm` class.
- `kin.py`: SO-101 kinematics from the URDF (copied from the hand-video project's `point.py`).
- `rig_check.py`: finds the iPad screen in the scene picture from the page's corners.
- `tap_setup.py`, `tap_test.py`: find the glass; time the taps.
- `page.py`: switches the test page's display and reads its touch reports.
- `tap_page/`: the test page and its server.
- `snap.py`: one picture from each camera, found by name (macOS renumbers cameras).
- `doc.py`: pictures and clips for this write-up. Shipping-box barcodes are blurred, wrist views
  that face the room are blurred, and `--wrist-blur X0,Y0,X1,Y1` pixelates a box of the wrist view
  (Safari's tab titles, a box's barcode).
- `rig.json`: measured setup (handoff pose, grip, screen corners, tap poses).
- `docs/data/`: results of the tap tests in the notebook.
- `runs/`: snapshots, recordings and logs (not in git).

## Documentation

Each step gets a still from both cameras (`$PY doc.py still ...`) and, for arm moves, a short
clip (`$PY doc.py record NAME SECONDS`, then `$PY doc.py clip ...`). Pictures live in
`docs/img`, clips in `docs/media`.
