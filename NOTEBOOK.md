# Notebook: teaching the SO-101 to play Geometry Dash

The working record of this project: every approach tried, including the ones that failed, why
they failed and what replaced them. `README.md` says how to run things as they stand now; this
file says how they got there.

**Rule for keeping it:** add an entry when something is tried, not only when it works. Each entry
says what was tried, what happened, what was done instead, and how the result was checked, with a
picture or clip from the cameras where one helps. Beliefs not yet checked go in "Not yet verified".

## Where things stand (updated 21 Dec 2026, 21:30 CT)

- **LEVEL COMPLETE (17:31).** The SO-101 played all of Stereo Madness by itself: 95 presses
  computed from the official level file, timed from its scene camera's view of the attempt's
  start, one press (55) moved 30 ms by its own self-correction after an earlier death.
  [Video](docs/media/26_level_complete.mp4) · [the game's completion screen, from the wrist
  camera](docs/img/28_level_complete_screen.jpg) · [the key](answer_key/completed_level.json)

  ![progress](docs/img/25_progress.png)

- **Repeat runs (17:56-21:25), filmed on a phone:** the best came within two seconds of the end
  (the game's "So close" badge), then 96%, 89% and 80%. No second completion that evening.
  [Highlight reel](docs/media/phone/highlight_reel.mp4) and [clips](docs/media/phone/).
- **What the evening fixed** (details in "Evening: the repeat runs" below): a scheduler bug that
  dropped 1 in ~300 presses and releases; start detection with a one-digit attempt counter; live
  timing correction from the camera (the iPad's delay drifts 10-30 ms in a session); the hold
  lengths of the final ship flight; three presses re-centred from footage of their deaths.
- **Next, if continued:** a completion rate over many attempts with the evening's fixes
  (`answer_key/fixed_v7.json`, `--live-timing`); the hold-length check at the start of every
  session; the learning pipeline (model B) trained on recorded play, as the first plan intended.
- **Changes to the plan:** space bar instead of leader-arm teleop; model A (ACT) dropped; Felix
  asked for play from an answer key, so the arm plays from a key computed from the level file and
  a simulation of the game (none exists online); the learning code is built but not yet trained.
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

### The Pencil taped solid (13:18-13:28)
- To give the Pencil a stop, I first asked for a ring of tape *behind* the jaws. **That was
  backwards:** a press pushes the Pencil back toward the wrist, so a ring stops it only on the tip
  side, butted against the front of the jaws. Felix put it on the tip side.
- Two closes met nothing (the Pencil was not between the jaws yet; a 12 s pause was too short),
  the third (20 s pause) met it at raw 1347.
- Felix then wrapped tape round the jaws and the Pencil together and asked for a slightly firmer
  grip: `arm.py squeeze 40` (new command: hold 40 raw units past the contact point, up from 30).
  The gripper motor went from 41 to 48-49 C and stayed there.

  ![pencil taped](docs/img/14_pencil_taped.jpg)

- New slow touch-down: the tip lands 3.5-3.8 cm ahead of the tip point, which is 8.3-8.4 cm up
  at the touch (before: 2.7 cm and 10.2 cm). The Pencil sticks out ~2 cm further and points a
  few degrees shallower. Tap setup hit the ring on its first try (0.1 cm).

### Tap tuning with the solid mount (13:30-13:41)
| Test | What changed | Single touches | Command to touch |
|---|---|---|---|
| 4 | old timing: hover 0.8 cm, press 2.5 mm past first touch in one step, 80 ms lift | 1 / 50 | 40 ms (misleading, below) |
| 5 | + lift 6 mm past hover, then come down to it over 100 ms | 11 / 30 | 56 +/- 2 ms |
| 6 | + press eased over 60 ms | 26 / 30 | 64 +/- 2 ms |
| 7 | press eased over 100 ms instead | 25 / 30 | 76 +/- 6 ms |
| 8 | press over 60 ms to 4 mm past first touch (**setting B**) | 30 / 30 | 57 +/- 3 ms |
| 9 | B, presses held 1.5 s | 10 / 10 | 57 +/- 3 ms |
| 10 | B, 50 taps ([clip](docs/media/15_tap_test_B.mp4)) | **50 / 50** | **56 +/- 3 ms** |

- **Test 4: the hover was on the glass.** The Pencil left the glass at the end of each lift-off,
  came back down 60-100 ms later and stayed there until the next tap. The encoders showed why:
  told to hover with the tip point at 9.2 cm, the arm sat at 8.2 cm, the elbow 3.3 deg below its
  goal. Gear friction stops a joint short of its goal on whichever side it comes from: coming *up*
  to hover after a press it stops low, coming *down* (as tap setup does) it stops high. So the
  first tap of each run was clean, and the 40 ms "delays" were presses that began on the glass.
  **Fix (`--settle`):** lift 6 mm past hover, then come down to it.
- Even coming down, the arm sits 4-6 mm below its hover goal: measured, the tip point waits only
  ~2.5-3 mm above the first-touch height (`h_meas`, now logged before every press). The 0.8 cm
  hover is a command, not a clearance.
- **Test 5: the solid mount bounces.** The Pencil hit the glass at full motor speed, left it
  ~25 ms later and landed again during the press. The old mount slipped a little in the jaws,
  which cushioned it. **Fix (`--press-ms 60`):** ease the press over 60 ms.
- **Tests 6-8:** 4 of 30 taps still lost contact for 7-16 ms, ~40 ms after landing (the arm
  ringing from the hit). Easing more (100 ms) did not help and spread the delay; pressing deeper
  (4 mm past first touch) kept the Pencil down through it.
- **No creep:** slow touch-downs before tests 9-10 and after found the first touch with the tip
  point at 8.32 and 8.42 cm: one 1 mm step apart, and upward, the opposite of creep. Over test 10
  the median delay was 56 ms for the first ten taps and 58 ms for the last ten.
- Setting B: `tap_test.py --hover 0.8 --press 0.4 --press-ms 60 --release-ms 80 --settle 0.6
  --settle-ms 100`. Results of tests 4-10: [docs/data/](docs/data/).
- **Clips retaken 14:23-14:26** on the cleaned screen with the recharged, re-mounted Pencil (Felix
  asked: the screen was dirty in the first pictures), short runs at 30 fps on both cameras:
  [old timing](docs/media/16_retake_old_timing.mp4) (3 of 8 one touch: after the first tap the arm
  settles back to about the first-touch height, so each press starts at the glass and bounces),
  [settle only](docs/media/17_retake_settle.mp4) (6 of 8: the full-speed press bounces),
  [eased press](docs/media/18_retake_eased_press.mp4) (8 of 8),
  [setting B](docs/media/15_tap_test_B.mp4) (12 of 12, 39 ms +/- 3 ms). With the re-mount the
  delays are shorter (the hover now sits nearer the glass); the spread is what matters. One run
  stopped without its error being seen (I had filtered the output); re-run fine.

### Retakes after the screen was cleaned: no touches (13:50-13:53)
- Felix cleaned the iPad's screen and asked for the pictures to be retaken, redoing the trials if
  needed. Four short runs (tests 4, 5, 6 and B again, 36 taps, recorded at 30 fps on both cameras)
  registered **no touches at all**.
- The page was alive (it turned white on command from the Mac), and the screen finder put the iPad
  within 1 cm of where it was. The page log has 21 Pencil touches in full screen (11:35-12:13), 591
  out of full screen (12:13-13:45), and **none since 13:45**, while finger touches still register.
  So the Pencil stopped registering at about the time the screen was cleaned. **Cause (found
  14:25): its battery was flat.** It had been tapping for about two hours.

### The touch-down that bent the Pencil (13:55)
- To tell "Pencil not registering" from "Pencil landing off the screen", I ran a slow touch-down.
  It stopped on a touch report, with two backups: the measured height no longer following the
  command, and the jaws kept 2 cm off the glass. With nothing registering, the Pencil and its tape
  gave way as the arm pushed, so the measured height kept falling, and the first backup tripped
  only with the tip point **4.5 cm below** the first-touch height. The jaw limit protects the jaws,
  not a Pencil 9 cm out. **The Pencil bent** (Felix saw it), and the arm was left still aimed below
  the glass, pressing, its tilt pushed from 65 to 76 deg, until I lifted it 6 cm when Felix said
  "please go back".
- **Fixes (`tap_setup.py`, `tap_test.py`):**
  - a hard floor: a touch-down never aims the tip point more than 6 mm below the last measured
    first touch; after a re-mount (`--new-mount`) at most `--max-drop` (3 cm) below its start;
  - a load stop: the lifting joints' loads are read 10 times a second, and a change of 6% from the
    free-air start, twice running, stops the descent (the threshold still has to be checked against
    real touches; every descent's trace is saved in runs/ for that);
  - after any stop without a touch, the arm lifts to at least 1.5 cm above the last first touch;
  - finer descent steps: 0.25 mm 50 times a second (was 1 mm 12 times a second);
  - the tap test stops after 3 taps in a row with no touch (the retakes tapped 36 times into nothing).
- **Smoother moves:** Felix asked why the motion wasn't smooth. Straight-line moves were 2 mm steps
  25 times a second at constant speed: each servo jumps to its new goal and stops, and gear
  stick-slip adds to it. They now ease in and out, in small steps 50 times a second.

### Back with a charged Pencil: re-mount, and what the loads say (14:21)
- The Pencil (USB-C, charged from the Mac: the Mac does not see it as a device, so its battery
  level only shows on the iPad's Batteries widget) went back in the same way.
- Touch-down as a re-mount (`--new-mount --max-drop 4.4`): touch with the tip point at 8.8 cm
  (old mount 8.4), at the page's bottom edge; aimed at the ring: 0.2 cm off, first touch 8.54 cm.
  (I announced the floor as 7.8 cm; the code put it at 7.31 cm because the descent started at
  11.7 cm, not 12.2. It touched well above both. I quote the floor the code prints from now on.)
- **Loads in free air** during the descent: within +/-2.6% of the start (the elbow flicks between
  0 and +/-2.4% as its gears stick and slip). The 6% stop has about twice the noise as margin.
- **Loads in contact** (stepping from hover to 4 mm past first touch, 0.4 s per step): no change
  beyond the free-air noise (at most -2.4%), while the encoders put the tip point 5.5 mm *below*
  the first-touch height. The Pencil and its tape flex: a press is a soft spring. Gentle on the
  glass, but **the load stop cannot sense a light contact; it only catches gross pushes** like
  13:55's. The hard floor (6 mm below the last first touch, about the depth every tap presses) is
  what protects the Pencil when touches stop registering.

### Calibration against shift: ArUco tags (14:15)
- Felix asked for a calibration that copes with the iPad shifting. What can shift: the iPad (moves
  the tap spot sideways and the screen area the camera reads; ~1 cm only matters near the edges),
  the Pencil in its mount (moves the first-touch height: a few mm decide between a missed tap and
  pressing hard), the cameras (everything the camera measures).
- What was built and planned:
  1. a corner stop for the iPad: two cardboard strips taped to the table (Felix's to make);
  2. **ArUco tags on the test page** (new `aruco` mode: five 4x4 tags on white, ids 0-4, corners
     then centre; the page reports where it drew them). `rig_check.py` fits a homography to every
     tag corner it finds and reports how far the screen has moved since its corners were saved.
     Synthetic test (the page warped into the camera's view at the measured corners, blurred, noisy,
     JPEG): corners recovered within 0.6 px, also with the bottom-right tag hidden as the arm would;
  3. during play, the scene camera tracks the lit game screen inside its black border (being built);
  4. the first-touch height from a touch-down on the test page at the start of each session.
- **On the real screen (14:33):** all 5 tags found, fit error 0.4 px (two runs agreed within 0.04
  px). The iPad had moved ~1 cm since the morning's colour-square calibration (corners 0.1-1.4
  cm). Saved as the screen's corners.

  ![aruco calibration](docs/img/19_aruco_calibration.jpg)

- **The space-bar player's self-test (14:29):** 60 made-up presses like real play (single taps,
  bursts of quick taps, 1-2 s holds): every press one touch. Key down to touch: 23 ms median
  (18-30) from hover; 52 ms median (7-124) inside a quick burst, because a new press waits until
  the last lift has cleared the glass (so each release registers) and then starts from above hover.

### First game session: the presses did nothing (14:43-14:55)
- Felix played Stereo Madness through the arm with the space bar (`play.py`, 11.7 min, both
  cameras at 30 fps, 24 presses). **None of the presses acted:** the wrist camera shows the level
  menu unchanged after the first presses and, in the level, the cube running into the first spike
  (death burst at 104 s). That matched a 5-tap check on the test page just before (0 of 3): the
  Pencil had stopped registering again although its battery read healthy. Cause not found.
- The recording is still useful: the **wrist camera at 1280x720 shows the game large and sharp**
  (menu, cube, spikes, death burst), much better than the scene camera's small upside-down view.

### The dock's USB died (14:36-14:47)
- Calibrating again, both cameras and both arms vanished from the Mac. The Dell WD19TB dock stayed
  connected over Thunderbolt (and kept charging the Mac) but its USB controller disappeared, with
  nothing behind it. A power-cycle brought the cameras and the leader back; the follower's board
  came back only when its cable was re-seated. The follower held its pose throughout (its motors
  run on their own 12 V supply). The iPad was also plugged into the dock to charge, which moved it
  0.5-0.8 cm (ArUco re-check); corners re-saved.

### A new stylus (14:58-15:20)
- Felix swapped the Pencil for a black capacitive stylus (it reports as a finger "touch", and it
  registers held by the arm, no hand needed). Freedrive for the swap (`arm.py freedrive`), then the
  jaws clamped on it (contact raw 1328, 40 units past).
- **Discovery: these Feetech servos switch their torque on when sent a goal.** My clamp routine wrote
  every joint's goal (as "stay where you are") and so locked the arm the moment it closed the jaws,
  ending the freedrive without warning. Nothing moved; the gripper routine now writes the gripper's
  goal only.
- Getting from the folded pose to the screen: straight-line moves were refused (the solver cannot
  start from a pose that close to the shoulder's end stop), so a joint move planned and simulated
  first (stylus tip at least 5 cm above the glass all the way), then lines.
- **At 65 deg the stylus brushed the screen** (Felix: "ur burshing the screen instead of tapping").
  The rubber tip, meeting the glass at 25 deg from vertical, drags sideways as the arm pushes, and
  the iPad counts a touch only after about a centimetre of pressing: the "first touch" measured
  there was a pressed-in height, so hover sat on the glass. Setting B gave 2 of 6; an 8 mm press
  9 of 10 (91 ms, wide spread); a 0.3 s hold 8 of 10.
- **Straight down instead:** 85 deg is reachable over the ring (90 is not). There the stylus
  registers almost at first contact: first touch with the tip point at 9.5 cm (1 mm from the ring).
- Two of my mistakes on the way: the aim's load stop fired falsely (the arm was still settling,
  9 mm below its goal, right after an approach, so the "free-air" loads were transients; the
  baseline is now taken once the arm is moving), and I then ran test taps on the Pencil's stale tap
  poses (they pressed on air; tap_test.py and play.py now refuse tap poses older than the last
  stylus measurement).

### The mesh stylus: hover out of the screen's reach (15:20-15:35)
- Straight down at 85 deg the mesh stylus registered cleanly after each touch-down (10/10), then
  faded within minutes (24/40, 6/10, 19/40, then 0/10 on a white page and 0/10 on a black one). A
  passive stylus has no electronics: the screen senses the body holding it. Hovering ~5 mm above the
  glass, it seems to be absorbed into the touch sensor's baseline, so a press no longer stands out.
- **Fix: hover higher** (1.8 cm commanded, ~8.5 mm measured; no settle, which cannot be reached at
  85 deg): 40/40 single touches, 52 +/- 4 ms, first half 20/20 and second half 20/20; 10/10 also with
  0.1 s holds, so the long minimum hold is not needed. Felix's idea of simply holding longer had
  helped too (10/10 with 0.3-0.5 s holds) but did not stop the fading on its own.
- Grounding the stylus with a wire would be the cleaner fix; not needed so far.

### The answer key (15:30-)
- Felix asked to find the level's "answer key" on the web and apply it. No list of press times for
  Stereo Madness was found (searches; the TAS hub has no main levels). What was found: the official
  level file on GitHub ([gmdkit](https://github.com/UHDanke/gmdkit), 2291 objects: every spike,
  block and portal) and OpenGD's physics ([OpenGD](https://github.com/Open-GD/OpenGD): speed 5.77 x
  0.9 x 60 = 311.58 units/s; jump 11.18, gravity 0.958 per frame, times 0.9). The level is 26384
  units long, 84.7 s at that speed, which matches the song. Sections: cube to 25.7 s, ship to
  40.3 s, cube to 73.6 s, ship to the end.
- An agent simulates the cube through the level file to find every press and its safe window.

### Autoplay: timing from the camera (15:35-15:45)
- **Camera delay:** a touch's white flash on the test page shows up in the scene camera 243 ms later
  (226-257 ms; 20 taps). Too slow to react to obstacles, but steady.
- **The start of each attempt:** after a death the game restarts and shows "ATTEMPT N", which then
  scrolls left with the level at a steady 0.602 screen widths per second. Its position over ~8
  frames gives the moment the attempt started, as the camera saw it, to a few ms. Checked on
  Felix's 15:25 recording: 13 attempts died 1.68-1.73, 3.15 and 4.64 s after that start; the level
  file puts the first spikes at 1.68, 3.13-3.23 and 4.67 s. So the camera clock is the game's clock.
- **The offset** from that start to the press command (the arm's delay plus the screen-to-camera
  delay) was measured in the game: commanded presses at 1.0 s; the cube left the ground 26-37 ms
  late (4 of 6 attempts; 2 misread). Offset 0.296 s.
- **First test** (`autoplay.py`, hand-made key for the first two obstacles, jumps centred on them):
  first spike cleared 4/4, the half spike + spike 3/4; deaths then at the double spike (no third
  jump yet). Some restarts were missed (the three-digit attempt counter widens the text; fixed).
  [clip](docs/media/20_autoplay_first_jumps.mp4)

  ![autoplay frames](docs/img/21_autoplay_frames.jpg)

### Autoplay through the first section (16:00-16:40)
- **Start detection, second try.** The first detector (any bright blob in the text band) caught
  only ~30 of 73 bright events, and false triggers (death flashes, glowing blocks, an advert, a menu
  title) blocked it for a second at a time. Now a template of the word "ATTEMPT" (cut from a 15:25
  frame) is matched in every straightened frame: ~0.91 when shown, at most ~0.56 otherwise. Its
  scroll gives the start: only frames where it has begun moving (it waits a frame or two first),
  each giving its own estimate at the known speed (179 px/s at 296 px), median, outliers dropped.
  Start times now agree to ~2 ms. Every ~3rd camera frame catches the screen mid-refresh and scores
  low; those are skipped.
- **Interruptions found on the way:** the iPad went to sleep (Auto-Lock set to Never), the free game
  showed an advert (Airplane Mode stops them; not needed during play), a notification banner sat
  near the tap spot (Do Not Disturb on).
- **Calibration again:** cube take-off within -6..+20 ms of intended (5 attempts); offset 0.275 s.
  The first two hand-made jumps then cleared 9 of 9.
- **The answer key** (agent; `answer_key.py`, [first-section key](answer_key/section1_v1.json)): the
  cube simulated through the level file with OpenGD's physics, 29 presses, each at the centre of its
  safe window (narrowest 125 ms), 1000/1000 survivals with timing noise in simulation. The agent
  shifted its times +55 ms to match my death readings; but those come a frame or two late (deaths are
  seen when the explosion grows), and the model's unshifted times for the first two jumps matched
  the ones that had cleared 9/9 (1.462 vs 1.473 s, 2.969 vs 2.961 s). Used: model + 25 ms.
- **Result (16:30-16:40, 15 attempts, self-correction on):** 10 of 14 complete attempts cleared the
  whole first section and crashed in the ship part 30.2-33.4 s in (no key there yet); the 4 others
  died at 12.8-13.2 s, around the presses held through a landing (two of those while the corrector
  was trying shifted versions of them; the corrector also wrongly set the full clears aside as
  missed restarts, now allowed for). Checked on video: the cube clears every obstacle and enters the
  ship portal at 25.4 s with 29 presses made.

  ![first section](docs/img/23_first_section_frames.jpg)

- `highlight.py` makes clips like [this one](docs/media/22_first_section_clear.mp4): the game
  straightened from the scene camera, both cameras, the attempt clock and a marker on every press.
- A bug found in the clip: a dead attempt's remaining presses kept firing until the next start was
  seen, and one could land in the first fraction of a second of the next attempt. The schedule is now
  cleared the moment the word "ATTEMPT" appears.

### The whole level (16:42-17:00)
- **The full key** (agent, `answer_key/stereo_madness_v2.json`, model time): 95 presses. Cube 1:
  29 taps (as before). Ship 1: 6 holds of 0.38-0.73 s, narrowest window 296 ms. Cube 2: 49 taps,
  narrowest 79 ms. Ship 2: 11 holds, narrowest 75 ms. Plots of the computed paths with every
  hitbox: [cube 1](answer_key/section1.png), [ship 1](answer_key/section2_ship.png),
  [cube 2](answer_key/section3_cube.png), [ship 2](answer_key/section4_ship.png).
- **Holds came out short:** a touch registers ~52 ms after its command but a release only ~10 ms
  after its, so with the same offset on both every hold would be ~42 ms short (the ship climbs
  less). `autoplay.py` now adds 40 ms to every release (`--release-delay`).
- **Run 16:44** (v2 + 25 ms, 7 complete attempts): every attempt flew the first ship section.
  Deaths, as % of the level (time / 84.7 s):

  | death at | % | after press | attempts |
  |---|---|---|---|
  | 43.0 s | 50.8 | 38 | 2 |
  | 46.5 s | 54.9 | 45 | 1 |
  | 50.4 s | 59.5 | 48 | 1 |
  | 54.1 s | 63.9 | 54 | 3 |

  The frames at 54.1 s: the cube never leaves the ground and runs into three ground spikes under a
  hanging triple spike, press 54, the narrowest window in the level (79 ms: earlier hits the
  hanging spikes, later the ground ones). Most deaths came 0.07-0.2 s after a take-off: the cube
  meets the obstacle on the way up, a sign of jumping late. Two readings of 54.7-54.8 s were the
  same death: **after a new best the game shows "NEW BEST!" and waits ~0.6 s longer** before the
  restart, so death readings from the next start are then 0.6 s late.
- **Run 16:51, a drift test** (all presses after 40.3 s 30 ms earlier, 6 attempts): 54.7, 54.1,
  54.7 (the wall), then **66.4 s (78%)**, 59.0 (70%), 62.6 (74%). The 43-50 s deaths did not recur.
  Best run: [clip](docs/media/24_best_run_78pct.mp4).
- **The real jump, measured** (8 first jumps over the spike at 1.68 s, flat ground, parabola fitted
  to the cube's centre in the straightened screen, 1 block = the cube's 31 px): **air time 417 ms**
  (413-418, one outlier), peak 2.24 blocks, launch ~21.4 blocks/s, gravity ~103 blocks/s^2. OpenGD
  as modelled: 432 ms, 2.17 blocks, 20.1, 93. So the real jump is a little higher and ~15 ms
  shorter: landings come early, which hurts the presses held through a landing (12.3-13.5 s) and
  the tight cube-2 jumps. (A first measurement off the cube's top edge said 2.39 blocks: a turning
  square reaches higher than its centre suggests; the centre fit is the one to use.) The agent had
  proposed the opposite (a 6-8% weaker jump, its v3) from the failures alone; the measurement says
  v3 is the wrong direction. v4, re-solved for the measured jump, is being computed.
- Still to check: in run 16:44 one attempt's frames at "54 s" show early-level scenery, so its
  start time was mis-read (the video has no dropped frames: 12,166 frames, 12,166 timestamps).

### v4: the physics refitted to the video, and what the iPad said (17:05-17:30)
- **v4** (agent): the cube jump refitted to the measured one (velocity 11.818, gravity 1.060 in
  OpenGD's units, vs 11.180 and 0.958: 417 ms in the air, 2.24 blocks), both cube sections
  re-centred for peaks 2.17-2.29 blocks (at 2.30 or more no jump clears the triple spike under the
  hanging spikes, so the real peak is below that); every window at least 62 ms, 100% in simulation
  at +/-30 ms. Its finding: with the refitted jump the old v2 key also survives 100%, so the jump
  shape does not explain the iPad deaths; it suspected drift between the rig's clock and the game.
- **The drift, measured** on the 16:44 recording (190 ground jumps, first frame showing the cube
  rising minus the intended take-off): +34 ms in the first cube section, +41 ms in the second; a
  trend of +0.43 ms per second of level (+19 ms by 45 s). Noisy (the detector gets confused when the
  cube rests on platforms), but the size matches what moving the second cube section 30 ms earlier
  fixed.
- **v4 on the iPad was worse.** v4 as computed (6 attempts): 57.6, 3.7, 50.8, 51.4, 17.6, 50.8% -
  the 43.0 s wall back (3 of 6) and two deaths in the first section. v4 with the second cube section
  30 ms earlier (6 attempts): 42.8 (a ship death), 16.0, 16.1, 15.1, 64.5, 24.8% - four deaths in the
  first section, around the slabs at 12.8-13.6 s. v2's first section had been cleared in all 13
  full-level attempts. The refit was made from flat-ground jumps; the slab section evidently behaves
  differently in the real game (landing rules, slab hitboxes), so the model's re-centring there
  moved presses the wrong way. **Kept: v2's presses, with the second cube section 30 ms earlier.**
- Next: self-correction on the real game, but only for presses 50 onward (`--tune-from 50`), so
  random early deaths do not make it fiddle with the first section while the wall at 54.1 s
  (press 54) is the real bottleneck.

### LEVEL COMPLETE (17:29-17:45)
- **The run:** the best key so far (v2, second cube section 30 ms earlier,
  `answer_key/full_v1_cube2_minus30.json`) with self-correction limited to presses 50 onward
  (`--tune-from 50`), 13 attempts planned:
  1. died at 54.7 s, the wall (press 54/55). The corrector blamed press 55 (the death came 0.04 s
     after its take-off time) and moved it **30 ms later**.
  2. died at 12.7 s in the first section: before press 50, so left alone.
  3. **completed the level** (started 17:31:00). The game then showed its completion screen and never
     restarted, so the run sat waiting for an attempt that never came; I stopped it with Ctrl-C
     (not a kill) so it could finish writing the video, and found the completion screen with the
     wrist camera: *Level Complete - Attempts 809, Jumps 1439*, a star and 21 orbs, then "Stereo
     Madness! Unlocked new icon!".
- **The key that did it:** [answer_key/completed_level.json](answer_key/completed_level.json)
  (95 presses: v2 + 25 ms, presses after 40.3 s 30 ms earlier, press 55 +30 ms). It mixes the two
  fixes that came from the real game - the drift step and one learned press - over a key computed
  in simulation from the level file.
- **Checked on video**, frame by frame across the attempt (straightened scene camera): the first
  spike at 1.6 s, the slabs at 13 s, the first ship flight 26-40 s, the second cube section, the
  cube in the air between the hanging triple spike and the ground spikes at 54.3 s, the second ship
  flight from 73.6 s, LEVEL COMPLETE at about 89 s:

  ![complete](docs/img/27_level_complete_frames.jpg)

- **Clip:** [docs/media/26_level_complete.mp4](docs/media/26_level_complete.mp4) - the
  straightened game with the attempt clock and press markers (95 of 95 presses made), the scene
  camera and the wrist camera, 91 s. The completion screen as the wrist camera saw it:

  ![completion screen](docs/img/28_level_complete_screen.jpg)

- What made it possible, in order: a tap that registers every time (taping the stylus solid, an
  eased press, keeping a passive stylus out of the touch sensor's range between taps); a camera
  clock that finds each attempt's start to ~2 ms from the scrolling "ATTEMPT" text; a key computed
  from the level file and OpenGD's physics, with each press at the centre of its safe window; and
  corrections measured on the real game (the offset, the release delay, the drift step, one press).
  The simulation-only refinements (v3, v4) did worse on the iPad than the first key.

### Evening: the repeat runs (17:56-21:25)
Felix wanted the completion again on his phone. It came close several times but did not repeat
that evening; what the runs found and fixed is below. Around 18:50 Felix asked me to stop tuning
by trial and fix the causes instead. From then on every change came from a measurement: footage of
the deaths, the level model, or a test on the iPad.

**Videos (phone):** [highlight reel](docs/media/phone/highlight_reel.mp4) (37 s), plus
[close-up](docs/media/phone/p1_closeup_stylus_tapping.mp4),
[the start into the first ship section](docs/media/phone/p2_level_start_through_first_ship.mp4),
[one attempt, 0-54 s](docs/media/phone/p3_full_attempt_to_54s.mp4),
[an 80% run, second half](docs/media/phone/p4_80pct_attempt_second_half.mp4) and three shorter
clips in [docs/media/phone/](docs/media/phone/). The clips are trimmed and silent.

- **Screen recording slows the game (17:56-18:20).** With the iPad recording its own screen, the
  game stuttered slightly, and presses fixed to real time landed early or late. Filming moved to a
  phone. The in-game timing calibration then drifted +5, +18, +33 ms over 20 minutes. The best
  attempt (18:08) died about a second from the end, with the game's "So close" badge. A restart of
  the iPad (18:28) brought its timing back.
- **The final ship flight (18:35-19:20).** After 17:31, every attempt that reached 80 s died there.
  The ship's height in every flight, tracked from the camera and laid over the level model's
  flight:

  ![ship flights](docs/img/30_ship_flights_vs_model.png)

  - The model matches the real flights closely up to 80 s.
  - After 80 s the ship flies 3.5 s with six short holds and nothing to land on. The real flights
    split there: the completion went low, the failures high, into the hanging spikes.
  - In the model this flight survives only if the holds come out within about ±5-10 ms of the key.
  - **Measured on the test page** with `replay_on_page.py`, which plays the key's presses on the page
    (4 replays, 131 touches): the iPad registered the end of a long hold about 22 ms sooner, relative
    to its start, than the arm's commands. So with the 40 ms release delay set earlier, every hold
    came out about 18 ms long. The model with those measured holds dies at 82.3 s, like the real
    attempts.
  - **Fix:** presses 90-95 release 18 ms earlier. Model, 300 runs with the measured scatter: 0% → 86%
    complete. Shortening presses 85-89 as well made the ship clip a step at 75 s (19:22), so only
    90-95 changed.
- **Start detection with a one-digit counter (19:22).** The restart relaunched the game, so its
  attempt counter started again at 1. With one digit the number was sometimes not found next to
  the word, and the detector fell back to where a 3-digit counter starts: the start came out 120-130
  ms late, and two attempts died at press 2. Once, a new word's first frame scored just under the
  threshold and blocked the detector, so a restart was missed.
  - **Fix:** the start comes from the text's measured width (this attempt's, else the last one's),
    and a new word counts if no frame in the last 10 reached 0.7.
  - **Checked** on the 19:21 recording: both late starts corrected, the missed restart found, the
    other starts unchanged within 2 ms.
- **The scheduler dropped presses (found 19:55).** The thread that sends each press and release
  decided which events were due and which to keep with two separate clock readings. An event that
  came due between them was in neither list.
  - Across the day: 32 of ~10,000 events (22 releases, 10 presses), in 29 of 173 attempts. A
    dropped release left the touch held, so the cube re-jumped on every landing. A dropped press was
    a missed jump. Many deaths put down to timing scatter were this.
  - **Fix:** one clock reading per pass. Stress test of 3,000 events: old code 26 dropped, new 0.
- **Live timing correction (19:35).** The take-off timing drifted from run to run: the good runs
  took off 3-7 ms before the key; after the restart, 23-33 ms before; 19:22, 2.5 ms before; 19:30,
  10 ms after.
  - `--live-timing`: the camera times every ground jump's take-off from a parabola fitted to the
    cube's height. The remaining presses shift to keep the median where the good runs had it.
  - Run offline on the 19:30 recording, it would have moved the offset from 0.256 to 0.265-0.284
    within the first attempt.
  - Live, it held the timing all evening, with offsets between 0.23 and 0.29.
- **Self-correction:** deaths well before the furthest point reached are noise. A lone death at
  press 61 had dropped the work on presses 91-92. Now only deaths within 1.5 s of the furthest
  point are acted on.
- **Presses re-centred from footage of their deaths:**
  - **Press 29:** 20 ms earlier. Its survivors took off about 40 ms earlier than its death did.
  - **Press 38:** 35 ms earlier. At the key time the cube reaches the base of the right pillar and
    only hops; the completion took off about 20 ms early.
  - **Press 54, the triple spike:** 32 ms earlier. Late jumps hit the first spike; jumps about 48 ms
    earlier landed on the third. The new time is between the two.
- **Tried and dropped:**
  - Longer holds for the 18 "held through the landing" presses. Each releases only 22-24 ms after
    the landing it has to cover. The model saw no difference. In the game, 3 of 10 attempts died at
    44-46 s with them, against 0 of 32 without, so they were reverted. Every press in the key turned
    out to have the same 22-24 ms margin, a minimum-hold rule of the solver.
  - A level-scroll tracker from the camera. The shift-matching locked onto the background, which
    moves at ~3% of the level's speed. A comparison of the level's drift between attempts that I
    had reported from it was wrong; I told Felix and withdrew it.
- **My mistakes:**
  - The test page's server timed touches with a clock fixed at start-up, which had drifted 220 ms
    from the Mac's clock by 18:39. That skewed the tap timings I reported in the afternoon. It now
    uses the Mac's clock.
  - Several restarts of runs to try changes, before Felix asked for causes rather than trials.
- **Results:** in the 20:52 run all 7 attempts cleared the first half and died in the second cube
  section. The best of the evening after the fixes was 89% (20:40); the 80% run (21:23) is the
  phone clip. After moving
  the iPad (20:45) it was recalibrated: the ArUco screen check, a new aim, and the hold lengths
  re-measured on the page. The keys: `answer_key/fixed_v7.json` (all the corrections) and
  `answer_key/completed_level.json` (the one that completed).

### Work split (14:10)
- Felix asked for agents. Two build the software that doesn't need the arm: game perception
  (rectifying the screen, tracking shift, reading the progress bar, splitting attempts) and
  learning (dataset from play sessions, a small when-to-press model, a live runner with replay).
  The arm and cameras stay with one driver (me), with every move announced.
- **Both reported back (14:50 and 15:05):**
  - perception: `screen.py` (rectify the screen out of the scene picture; find the lit screen
    without markers and track it through a recording) and `progress.py` (read the progress bar,
    split a session into attempts). 27 offline tests pass; on real white-flash footage the screen
    finder agrees with the ArUco calibration within ~1.5 px. The bar's position and colours are
    defaults from the game's layout until tuned on real frames (`progress.py --tune`).
  - learning: `dataset.py`, `net.py`, `timing.py`, `train.py`, `policy.py` (replay, dry run, live).
    The synthetic end-to-end test passes (33/33 presses on a held-out replay, median -5 ms). It
    corrected my brief: the lead time should be ~0.01 s, not 0.12 s, because frame times are
    read times, so the camera's delay is already inside the training pairs.

### Other events
- **12:04, the Dell dock dropped every device** for a few seconds; all came back with new USB IDs.
  The arm kept holding its pose (its motors run on their own 12 V supply). Cause unknown.
- **My bug, an unannounced move:** `Arm.start()` treated "shoulder below -70 deg" as the folded rest
  pose and unfolded the arm. The tapping pose has the shoulder at -77 deg, so a command I had
  announced as a slow touch-down first raised the arm into a different pose. No touch was reported
  during it. **Fix:** folded now means shoulder below -90, elbow above 80 and wrist below -70 deg (the
  real rest pose is -101, +92, -98).
- **13:39, a bad temperature read cancelled a run before it started:** one read put a motor at
  62 C or more, between reads of 48-49 C. `Arm.check_heat` now reads twice more and stops only if
  the reading holds.
- **The test page has been out of full screen since ~12:13** (Safari's bar showing; the page is
  1180x688). Tap setup and every tap test since ran that way. It does not matter for taps (the arm
  taps the same spot on the glass), and the game runs full screen.

## Not yet verified
- What the Pencil does after a few idle minutes (it may sleep and miss or delay the first touch).
- OpenCV's frame rate for the scene camera at 1280x720.
- Whether the 40-unit squeeze is still needed now that tape holds the Pencil (it keeps the
  gripper motor at ~49 C).
- Whether the settle and the eased press work as well at other spots on the screen (tested only
  at the ring, bottom right of the page).
- How much push the load stop (6%) needs before it trips (it does not see light contact).
- Whether the bend damaged the Pencil.
- How long a charge lasts in this use (the first one ran out after ~2 h of tapping).
- How the 80 ms command-to-touch delay combines with the cameras' own delay in the closed loop.
