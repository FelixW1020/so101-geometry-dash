# Notebook: teaching the SO-101 to play Geometry Dash

The working record of this project: every approach tried, including the ones that failed, why
they failed and what replaced them. `README.md` says how to run things as they stand now; this
file says how they got there.

**Rule for keeping it:** add an entry when something is tried, not only when it works. Each entry
says what was tried, what happened, what was done instead, and how the result was checked, with a
picture or clip from the cameras where one helps. Beliefs not yet checked go in "Not yet verified".

## Where things stand (updated 21 Dec 2026, 11:50 CT)

- **Goal:** the follower arm, holding an Apple Pencil, plays Geometry Dash's first level (Stereo
  Madness) on an iPad, using only its two cameras (the hand-video project's scene camera facing
  the arm and the wrist camera), learned from teleoperated play. Score: % of the level reached.
- **Built:** test page + server for the iPad (`tap_page/`), arm control (`arm.py`, `kin.py`),
  screen finder (`rig_check.py`), tap setup and tap test (`tap_setup.py`, `tap_test.py`),
  pictures and clips for this write-up (`doc.py`).
- **Working:** both arms healthy; the iPad page reports every touch to the Mac with a clock
  synced to ~15 ms round trip; full screen at 1180x820 points.
- **Now:** getting the Pencil held firmly. Two grips failed (below). The wrist is back at its
  resting roll, where the jaws open sideways; next the Pencil stands upright between them.
- **Next:** find the screen from the test page's corners, lower the Pencil until the page reports
  a touch, then 50 timed taps.
- The full plan: [docs/PLAN.md](docs/PLAN.md).

## 21 Dec 2026

### Starting point
- **Checked:** both arms answer on their usual ports (follower 12.3 V, leader 5.5 V, 100/100
  clean reads each, read-only check `so101_core.health`). Three cameras: the Orbbec Astra (scene
  camera, facing the arm), USB2.0_CAM1 (wrist camera) and the Mac's own.
- The table as the hand-video project left it:

  ![start](docs/img/01_start.jpg)

### The game: first planned on the Mac, moved to the iPad
- **First plan:** Geometry Dash on the MacBook (not installed), the arm clicking a mouse button.
  That needed the laptop beside the arm, facing the scene camera.
- **Changed by Felix:** the game runs on his iPad and the arm holds a stylus. This is simpler: the
  iPad lies flat in front of the arm, both cameras can see it, and the arm taps the glass.
- Felix placed the iPad on the mat with the game's top edge toward the camera, so the game looks
  upside down to the scene camera. **Kept that way:** the tap spot can be in the game's ground strip
  at the arm's side of the screen, which hides nothing from the scene camera (anything above the
  glass is seen against the part of the glass behind it, which here is off the screen).

  ![iPad placed](docs/img/02_ipad.jpg)

### Reading the screen: no screen recording needed
- **Tried:** capturing the Mac's screen with ffmpeg to read the game's progress bar.
- **Failed:** it hung. cmux (the terminal app running this session) has no Screen Recording
  permission, and granting it means restarting cmux.
- **Instead:** the game is now on the iPad anyway; the progress bar will be read from the scene
  camera's picture, which keeps everything on the two cameras.
- Checked without prompting: Input Monitoring and Accessibility are allowed for cmux, Screen
  Recording is not (`CGPreflightScreenCaptureAccess`, `IOHIDCheckAccess`).

### Test page for the iPad
- A page served from the Mac (`tap_page/`) that shows four coloured corners (so the scene camera
  can find the screen), flashes white while touched, and reports every touch to the Mac with its
  time converted to the Mac's clock (the page syncs its clock every second; ~15 ms round trip).
- **Choice:** the server is written for node, not Python, because this Mac's firewall already
  allows Homebrew's node to accept connections; a Python server would have raised a firewall
  dialog.

### The scene camera's two picture modes
- **Believed** (hand-video notes): the 640x480 picture is the middle of the 1280x720 one.
- **Measured** by matching features between the two: the 640x480 mode is the camera's full 4:3
  view, slightly taller than 1280x720, which is a 16:9 crop with 1.66x the detail.
  `640x480 = 0.6008 x (1280x720) + (-63.6, 22.4)`. `rig_check.py` uses this to reuse the
  hand-video table calibration (which is in 640x480 terms).
- ffmpeg records 1280x720 from this camera at only 10 frames a second (raw format over USB 2);
  OpenCV's rate in that mode is still to be measured before recording data.

### Screen finder (`rig_check.py`)
- **First version** took the biggest blob of each corner colour. On a synthetic test (coloured
  corners drawn into a real picture) the yellow corner was found on the orange wooden table.
- **Fix:** markers must be brighter than any table pixel (the table reaches brightness ~170), and
  of the up-to-six blobs per colour, the four that form a convex screen-shaped quadrilateral with
  similar marker sizes are chosen. Synthetic test: corners within ~2 px.
- Not yet run on the real iPad.

### Handoff pose
- **First choice** (tip 20 cm out, 17 cm up, fingers level) has no arm pose inside the joint
  limits. A scan of reachable heights and pitches gave tip 24 cm out, 16 cm up, pitch 5 deg; its
  path from the folded rest pose stays at least 14.6 cm above the table.

  ![handoff](docs/img/03_handoff.jpg)

### Gripping the Pencil: two failed attempts
- **Attempt 1:** I asked for the Pencil "across the fingertips so it hangs straight down". Felix
  laid it sideways across the jaws. The jaws closed to 3% open without meeting it
  ([clip](docs/media/04_grip_attempt1.mp4)).
- **Attempt 2:** I released the gripper motor so Felix could place it by hand; the Pencil again lay
  sideways at the jaw tips and the jaws again closed past it ([clip](docs/media/05_grip_attempt2.mp4)).
- **Cause, found in the scene camera picture:** at the wrist roll I had chosen (-74 deg) the jaws
  open **up and down** (the moving jaw is the lower one), not sideways as my arm model said. So
  Felix's sideways Pencil was the right orientation for that roll; it failed because it sat at the
  very tips, where closing jaws push a round pencil out forward. It ended up resting on the lower
  jaw. Left: jaws open (moving jaw hanging down); right: closed, Pencil in front of the tips.

  ![jaws](docs/img/06_jaws_open_closed.jpg)

- **My model's mistake:** `level_roll()` worked out the roll from the URDF's jaw frame and came out
  a quarter turn wrong. Replaced by a measured constant: the jaws open sideways at about +16 deg,
  which is also where the wrist rests (rest pose +17.6 deg).
- **Also unclear wording of mine:** "across ... hangs straight down" can be read two ways. The
  instruction now says "upright between the jaws, writing tip down, 1.5 cm back from the tips".

### Wrist roll motor heating
- **Found** when Felix asked to check motor heat (about 10 minutes after the handoff): wrist roll
  at **55 C**, 32% load, ~0.2 A; every other motor 30-37 C with almost no load.
- **Cause:** the handoff turned the wrist 92 deg from its resting angle, twisting the cables through
  the wrist; the motor was still 6.7 deg short of its goal and pushing all the time.
- **Immediate fix:** aimed the roll at where it actually was: load fell to 5% within 2 s,
  temperature stopped rising (56 C). The motors cut out at 70 C (`Max_Temperature_Limit`).
- **Lasting fix:** stay near the resting roll (+16 deg, see above); `arm.py status` now prints
  temperatures, and `Arm.check_heat()` stops long runs at 62 C.
- **Done at 11:48:** wrist turned back to +16 deg with the tip held in place
  ([clip](docs/media/07_roll_back.mp4)). It now sits 0.6 deg from its goal with -4% load, and was
  cooling (50 C). The jaws open sideways, the moving jaw on the arm's right (front view below,
  the wrist camera on top of the gripper):

  ![jaws sideways](docs/img/08_jaws_sideways.jpg)

### Small slips of mine
- A shell line with an empty variable before `2>/dev/null` made zsh run `cat` (its NULLCMD) and
  wait for input; found and stopped it.
- I decoded the motors' load reading as sign-and-magnitude myself, but this LeRobot version already
  returns it signed, so a -4.0% load printed as -98.4%. Checked by working back from the number;
  read `Present_Load` as given from now on (the earlier 31.6% was positive, so it stands).
- The first 640x480 documentation still had its barcode blurs in the wrong places (the boxes were
  measured on 1280x720 pictures, and a box partly off the picture wrapped round through a negative
  index and blurred a whole band). `doc.py` now maps the boxes into 4:3 pictures and clamps them;
  every picture is looked at before it is committed.

## Not yet verified
- That the Apple Pencil registers when held by the gripper with no hand on it (expected: yes, it is
  an active stylus).
- What the Pencil does after a few idle minutes (it may sleep and miss or delay the first touch).
- That `rig_check.py` finds the real page's corners (colours as this camera sees them).
- OpenCV's frame rate for the scene camera at 1280x720.
- The tap delay and its spread, which decide whether the timing can work at all.
