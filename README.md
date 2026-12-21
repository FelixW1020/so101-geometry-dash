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
- Apple Pencil held upright in the gripper. The jaws open sideways at wrist roll +16 deg.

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
   - `$PY arm.py handoff` holds the gripper out, level and open.
   - `$PY arm.py free` switches the jaw motor off so you can move the jaw by hand.
   - Stand the Pencil upright between the jaws, writing tip down, about 1.5 cm back from the jaw
     tips, and close the jaw on it.
   - `$PY arm.py grip` takes over and squeezes ~4 deg past contact.
4. **Find the screen:** `$PY rig_check.py --save` reports the screen's size in the picture, glare
   and full-screen state, and stores its corners.
5. **Find the glass:** `$PY tap_setup.py --pitch <deg>` lowers the Pencil straight down until the
   page reports a touch, corrects sideways onto the ring, and saves hover and press poses.
6. **Tap test:** `$PY tap_test.py` does 50 taps and reports how many registered, plus the
   command-to-touch delay and its spread.

Still to build (see the plan): the progress-bar reader, the teleop recorder, training and the
policy runner.

## Files

- `arm.py`: arm commands (status, handoff, free, grip, release, tip, park) and the `Arm` class.
- `kin.py`: SO-101 kinematics from the URDF (copied from the hand-video project's `point.py`).
- `rig_check.py`: finds the iPad screen in the scene picture from the page's corners.
- `tap_setup.py`, `tap_test.py`: find the glass; time the taps.
- `page.py`: switches the test page's display and reads its touch reports.
- `tap_page/`: the test page and its server.
- `snap.py`: one picture from each camera, found by name (macOS renumbers cameras).
- `doc.py`: pictures and clips for this write-up. Shipping-box barcodes are blurred, and wrist
  views that face the room are blurred.
- `rig.json`: measured setup (handoff pose, grip, screen corners, tap poses).
- `runs/`: snapshots, recordings and logs (not in git).

## Documentation

Each step gets a still from both cameras (`$PY doc.py still ...`) and, for arm moves, a short
clip (`$PY doc.py record NAME SECONDS`, then `$PY doc.py clip ...`). Pictures live in
`docs/img`, clips in `docs/media`.
