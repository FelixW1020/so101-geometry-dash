# Notebook: teaching the SO-101 to play Geometry Dash

The working record of this project: every approach tried, including the ones that failed, why
they failed and what replaced them. `README.md` says how to run things as they stand now; this
file says how they got there.

**Rule for keeping it:** add an entry when something is tried, not only when it works. Each entry
says what was tried, what happened, what was done instead, and how the result was checked, with a
picture or clip from the cameras where one helps. Beliefs not yet checked go in "Not yet verified".

## Where things stand (updated 21 Dec 2026, 12:20 CT)

- **Goal:** the follower arm, holding an Apple Pencil, plays Geometry Dash's first level (Stereo
  Madness) on an iPad, using only its two cameras (the hand-video project's scene camera facing
  the arm and the wrist camera), learned from teleoperated play. Score: % of the level reached.
- **Working:** screen found from the test page (`rig_check.py`); the Pencil held along the jaws,
  writing tip ~10 cm past the fingertips, gripper pointing 65 deg down; first touch found and the
  tap spot hit to 0.1 cm (`tap_setup.py`); taps register every time; ~80 ms from command to
  touch when the stylus hovers 0.8 cm above the glass.
- **Problems open:** (1) the Pencil creeps back into the jaws under pressing (~4 mm over ~110 taps),
  so it needs a solid stop behind it; (2) a one-step lift-off makes the arm ring and re-touch
  (2-4 touches per tap); a ramped lift-off cures that.
- **Next:** fix the mount, then re-run tap setup and the tap test (target: single clean touches,
  steady delay, no drift); then the progress-bar reader and the teleop recorder.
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

### Third grip: upright between sideways jaws (11:51) - held
- With the wrist back at +16 deg the jaws close sideways on an upright Pencil: contact at raw 1319,
  held 45 units past it. The gripper ran at 16% load and crept up to 45 C over half an hour, so the
  squeeze was cut to 30 units (10% load).

  ![upright pencil](docs/img/09_pencil_crosswise.jpg)

### Finding the screen on the real iPad (11:53)
- **First run:** the yellow corner was not found. The bright screen is overexposed in the scene
  camera, so the corner colours wash out (saturation 31-37 for blue and green, 86 for yellow,
  against my threshold of 100).
- **Looser colour limits** found all four, but one run took a green blob on a tray for a corner (a
  lopsided outline: top edge 509 px against a bottom edge of 286), and that run's corners were saved.
- **Fix:** a screen seen from ~38 deg keeps opposite edges within ~1.2x of each other, so outlines
  beyond 1.4x are rejected. Three runs then agreed within 2 px; saved. The screen is ~184 px wide
  in 640x480 terms, spans 11-27 cm in front of the arm's turning axis, little glare (99th percentile
  35 of 255 on the black page). The page's corner colours are now darker (applies after a reload).

  ![screen found](docs/img/12_screen_found.jpg)

### Finding the glass: the probe saga
- **Probe 1** (gripper level): lowered straight down until the arm could go no lower at that pitch
  (tip point 7.7 cm). The Pencil touched right at the bottom, but the loop had already stopped and
  the report arrived ~0.1 s later. Read from the log afterwards: the tip landed 1.5 cm behind the
  tip point and ~7 cm below it. **Fix:** wait 0.6 s for late reports.
- **Reach:** with the Pencil hanging straight, no spot in the strip nearest the arm is reachable;
  with the gripper tilted 45 deg, all are.
- **Probe 2 (the tilt):** I tilted the gripper with an ordinary joint move. Part-way, the gripper
  dipped and pushed the Pencil into the glass (the screen flashes white in the clip). My script
  threw the touch report away as "before the descent", and the Pencil slid and turned in the jaws
  ([clip](docs/media/08_tilt_slip.mp4)). Felix saw it: "it's slanted", then "it slipped".
- **Two false "pressing on something" stops** came next: the baseline was taken before the arm had
  settled, and then the arm trails a moving goal by 0.3-0.5 cm at 1.2 cm/s, so "measured lags
  commanded" means nothing during motion. **Fix:** a push is now "the measured height stops
  falling while the goal keeps falling" (twice in a row). With that, the probe went all the way
  to the safety floor with no touch, confirming the Pencil had slipped.

### New mount: the Pencil along the jaws (12:09)
- Felix laid the Pencil along the jaws, writing tip out ~10 cm past the fingertips, taped where
  the jaws hold it; the jaws closed on it with the light squeeze.
- **Every approach is now a straight line** (`Arm.line_to`): position and tilt change together in
  small steps, and the whole path is solved before anything moves, so a stylus cannot be swung
  into the glass again.
- Probe at 65 deg worked first time: the tip lands 2.7 cm ahead of the tip point and ~9.5 cm below.
- Tap setup then missed the ring by 2.9 and 1.0 cm and aborted on a stale report (the Pencil
  chatters as it lifts off). **Fixes:** flush reports before each approach; turn the offset with
  the arm's heading. Next run: 1.6, 0.6, 0.1 cm. Saved.

  ![pencil along the jaws](docs/img/11_pencil_along_jaws.jpg)

### Tap tests
![tap tests](docs/img/10_tap_tests.png)
- **Test 1** (hover 0.8 cm, press 0.25 cm past first touch, one-step lift-off, 50 taps): every tap
  registered, ~80 ms from command to touch on the page's clock (~113 ms until the Mac hears it),
  but 48 of 50 taps made 2-5 touches ([clip](docs/media/13_tap_test1.mp4)).
- **My first scoring was wrong:** it reported touches 370 ms *before* the commands. Leftover
  bounce reports from one tap were being matched to the next. Taps are now scored afterwards from
  the full event log (`tap_test.analyze`, `analyze_taps.py`).
- **Where the extra touches come from:** after the lift-off, re-touching every 70-100 ms. The arm
  rings after the sudden lift-off step, and 8 mm of clearance is not enough.
- **Test 2** (hover 1.5 cm, lift-off ramped over 80 ms): 26 clean single touches, 4 misses,
  ~195 ms (the press now needs longer than the 120 ms hold), spread only 4 ms.
- **Test 3** (hover 0.8 cm, ramped, hold 150 ms): the delay drifted from 73 to 200+ ms in 30 taps.
- **Diagnosis:** a slow touch-down found the first touch at 8.33 cm, against 8.73 cm before the
  tests, and 1 cm from where it was: the Pencil had crept ~4 mm back into the jaws and turned a
  little. Test 1 did not drift because its lift-off came almost at once after each touch; in test 3
  the Pencil pushed on the glass ~75 ms per tap. The game's flying sections need long holds, so
  the mount needs a solid stop behind the Pencil, not more squeeze.

### Other events
- **12:04, the Dell dock dropped every device** for a few seconds; all came back with new USB IDs.
  The arm kept holding its pose (its motors run on their own 12 V supply). Cause unknown.
- **My bug, an unannounced move:** `Arm.start()` treated "shoulder below -70 deg" as the folded rest
  pose and unfolded the arm. The tapping pose has the shoulder at -77 deg, so a command I had
  announced as a slow touch-down first raised the arm into a different pose. No touch was reported
  during it. **Fix:** folded now means shoulder below -90, elbow above 80 and wrist below -70 deg (the
  real rest pose is -101, +92, -98).

## Not yet verified
- What the Pencil does after a few idle minutes (it may sleep and miss or delay the first touch).
- OpenCV's frame rate for the scene camera at 1280x720.
- Whether a solid stop behind the Pencil removes the creep (then: steady delay, no drift).
- How the 80 ms command-to-touch delay combines with the cameras' own delay in the closed loop.
