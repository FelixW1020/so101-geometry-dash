# SO-101 plays Geometry Dash

A low-cost SO-101 robot arm plays Geometry Dash on a real iPad. A camera is its eyes and a stylus is
its finger. Nothing is read out of the game or the iPad, and nobody touches anything while it plays.

| Jumper: the finish | Jumper: into the second ship flight |
|---|---|
| [![the arm finishes Jumper and the game shows Level Complete](docs/img/gif/j1.gif)](docs/media/phone/j1_jumper_level_complete.mp4) | [![the arm steers the ship in Jumper](docs/img/gif/j2.gif)](docs/media/phone/j2_jumper_second_completion_71s.mp4) |
| **The first completion**, 23 Dec 2026, 00:42. ▶ [Clip](docs/media/phone/j1_jumper_level_complete.mp4) (6 s) | **The second completion**, 00:50. ▶ [From just before the first ship flight to the end of the level](docs/media/phone/j2_jumper_second_completion_71s.mp4) (71 s) |

*Filmed on a phone and turned so that the game reads the right way up, which puts the arm at the
bottom.*

Both levels, as the robot's own camera saw them:

| Level 1: Stereo Madness | Level 7: Jumper |
|---|---|
| [![the arm completes Stereo Madness](docs/img/gif/level_complete_end.gif)](docs/media/26_level_complete.mp4) | [![the arm completes Jumper](docs/img/gif/jumper_complete_end.gif)](docs/media/jumper_level_complete.mp4) |
| **Completed 21 Dec 2026, 17:31.** ▶ [The whole run](docs/media/26_level_complete.mp4) (92 s) | **Completed 23 Dec 2026, 00:42**, and again at 00:50. ▶ [The whole run](docs/media/jumper_level_complete.mp4) (94 s) |
| 95 taps and holds, computed in advance and timed from the camera. | The same idea, plus the camera steering the ship while it flies. |

*These two previews show the last seconds of the completing run, ending on the game's own "Level
Complete" screen. The videos download when clicked: GitHub doesn't play videos stored in a
repository.*

**Contents:** [How it works](#how-it-works-in-one-map) ·
[The thinking](#the-thinking-behind-it) · [Stereo Madness](#level-1-stereo-madness-21-dec-2026) ·
[Jumper](#level-7-jumper-2223-dec-2026) · [Hardware and safety](#hardware-and-safety) ·
[Running it](#running-it) · [Files](#files) · [Notebook](NOTEBOOK.md)

## How it works, in one map

```mermaid
flowchart TD
    goal(["GOAL<br/>A robot arm beats real Geometry Dash levels<br/>on an iPad, by tapping the screen like a person"])
    goal --> q{"The game is all timing.<br/>How can a robot get it right?"}

    q --> know["1 · KNOW THE LEVEL<br/>Read the game's official level file<br/>and simulate its physics"]
    q --> see["2 · WATCH THE SCREEN<br/>A camera looks at the iPad,<br/>like a player's eyes"]
    q --> touch["3 · TAP LIKE A PERSON<br/>The arm presses the glass<br/>with a stylus"]

    know --> key["ANSWER KEY<br/>every tap and hold worked out in advance<br/>(95 for Stereo Madness, 115 for Jumper)"]
    see --> clock["KEEP THE CLOCK<br/>start from the scrolling 'ATTEMPT' text,<br/>corrected live from what is on screen"]
    see --> steer["STEER THE SHIP (Jumper)<br/>track the ship 30 times a second,<br/>nudge each press by a few ms"]

    key --> play["PLAY<br/>Tap at each planned moment"]
    clock --> play
    steer --> play
    touch --> play

    play --> check{"Did it make it?"}
    check -- "it died" --> review["WATCH THE REPLAY<br/>What went wrong, and where?<br/>Measure it, don't guess"]
    review --> fix["FIX THE CAUSE<br/>a press's timing, the clock,<br/>the model, or a bug"]
    fix --> play
    check -- "it made it" --> done(["LEVEL COMPLETE<br/>Stereo Madness 21 Dec · Jumper 23 Dec"])
```

## The thinking behind it

1. **Play like a person, not like a cheat.** The robot only gets what a person gets: it sees the
   screen through a camera and touches the glass with a stylus.
2. **Compute what can be computed.** A level never changes. So instead of weeks of trial and error,
   read the level's official data and simulate the physics. That gives every tap in advance, an
   "answer key", and the robot's job becomes *timing*.
3. **Let the camera be the clock.** Each attempt starts when "ATTEMPT N" begins to scroll away; the
   camera times that to about 2 thousandths of a second and keeps correcting the clock while it
   plays.
4. **Close the loop where timing alone isn't enough.** Jumper's ship flights drift off course from
   tiny timing errors, so there the camera watches the ship and the arm steers it.
5. **Measure everything; fix what the data shows.** Every attempt is filmed and logged. When it
   dies, the footage shows what went wrong, and the fix follows from that rather than from guessing.
6. **Write it all down.** Every step is in the [notebook](NOTEBOOK.md), including what didn't work.

## Level 1: Stereo Madness (21 Dec 2026)

**Results**

- **Completed fully autonomously** at 17:31 on 21 Dec 2026: attempt 3 of that run, after one press
  had been moved 30 ms by the robot's own self-correction.
- Repeat runs that evening came within two seconds of the end (the game's own "So close" badge) and
  reached 96%, 89% and 80%.
- The level needs 95 taps and holds. A few must land within about ±30 ms, and the final ship
  flight needs its hold lengths right to about ±10 ms.

![every attempt that day](docs/img/25_progress.png)

**How it was done**

1. **The answer key** ([answer_key/](answer_key/)). No list of press times exists for this level,
   so it is computed. The official level file (every spike, block and portal, from
   [gmdkit](https://github.com/UHDanke/gmdkit)) and the player physics of
   [OpenGD](https://github.com/Open-GD/OpenGD), an open-source re-implementation, go into a
   simulator. It searches for presses that survive and puts each at the centre of its safe window:
   taps for the cube, timed holds for the ship.
2. **Timing from the camera.** After every death the game restarts and shows "ATTEMPT N", which
   scrolls left with the level at a constant speed. The camera finds the word, measures the text's
   width (any number of digits) and fits its motion. That gives the attempt's start to ~2 ms. Each
   press is sent at start + key time − offset, where the offset is the arm's delay plus the
   screen-to-camera delay.
3. **Live timing correction** (`--live-timing`). The iPad's delay drifts by 10–30 ms over a session,
   so the camera times every jump's take-off from the cube's height and shifts the remaining
   presses to keep take-offs where they were in the runs that worked.
4. **Hold lengths.** In the ship sections what counts is how long each hold lasts, and the iPad
   registers the end of a press with a different delay than its start. Releases are therefore
   timed separately: the test page measures the difference before a session
   (`replay_on_page.py`), and the release delay is set from it.
5. **Learning from deaths.** Footage of each death shows early, late or missed jumps; the presses
   that failed for a specific reason were re-centred. An optional self-correction (`--tune`) tries
   ±30 ms shifts on the press where the furthest attempt died.

**Watch it.** Each preview loops a few seconds; click it for the full clip (it downloads).

| | | | |
|---|---|---|---|
| [![reel](docs/img/gif/highlight_reel.gif)](docs/media/phone/highlight_reel.mp4)<br/>**Highlight reel** (37 s) | [![close-up](docs/img/gif/p1.gif)](docs/media/phone/p1_closeup_stylus_tapping.mp4)<br/>**Close-up:** the arm tapping (21 s) | [![start and ship](docs/img/gif/p2.gif)](docs/media/phone/p2_level_start_through_first_ship.mp4)<br/>**The start, into the first ship section** (42 s) | [![full attempt](docs/img/gif/p3.gif)](docs/media/phone/p3_full_attempt_to_54s.mp4)<br/>**One attempt, 0 to 54 s** (53 s) |
| [![80 percent](docs/img/gif/p4.gif)](docs/media/phone/p4_80pct_attempt_second_half.mp4)<br/>**An 80% run**, its second half (34 s) | [![first section](docs/img/gif/p5.gif)](docs/media/phone/p5_first_section_front.mp4)<br/>**First section** (20 s) | [![first ship](docs/img/gif/p6.gif)](docs/media/phone/p6_first_ship_front.mp4)<br/>**Around the first ship section** (25 s) | [![short](docs/img/gif/p7.gif)](docs/media/phone/p7_first_section_short.mp4)<br/>**Short clip** (8 s) |

From the robot's own cameras: [**level complete**](docs/media/26_level_complete.mp4) ·
[78% run](docs/media/24_best_run_78pct.mp4) · [first section cleared](docs/media/22_first_section_clear.mp4) ·
[first autonomous jumps](docs/media/20_autoplay_first_jumps.mp4) · [the tap](docs/media/15_tap_test_B.mp4)

## Level 7: Jumper (22–23 Dec 2026)

**Results**

- **Completed fully autonomously** at 00:42 on 23 Dec 2026, on the 14th run of the evening, and
  again at 00:50.
- The best attempt went from 6 s at the start of the evening to the end of the level (85 s):

![Jumper progress](docs/media/jumper_22dec_progress.png)

**What changed from Stereo Madness**

Jumper adds gravity portals that turn the player upside down, jump pads and orbs, and two long ship
flights through narrow gaps. Stereo Madness could be played from a fixed list of press times;
Jumper's ship flights could not. In simulation, a flight played blind survives about 15% of the
time.

- **The arm watches the ship and steers it.** The camera finds the ship 30 times a second, and a
  small Kalman filter estimates how far it is from its planned path and how fast that gap is
  changing. Just before each press and release is sent, it is moved by a few to a few tens of
  milliseconds to bring the ship back.
- **Holding instead of tapping** in the cube sections (Felix's idea): while the button is held, the
  cube jumps again the moment it lands.
- **A live clock.** The timing corrects itself during play from where known block edges appear on
  screen.
- **Through the reverse.** Where gravity flips, the background turns the same green as the ship, so
  there the camera finds it by contrast instead of colour. Every portal is crossed in the lower part
  of its opening, and the last touch before a portal can stretch into one long hold that carries
  the ship in (Felix's other idea: "you need to hold for it to go inside the portal").

**Watch it:** filmed on a phone, ▶ [the finish of the first completion](docs/media/phone/j1_jumper_level_complete.mp4)
(6 s) and ▶ [71 s of the second](docs/media/phone/j2_jumper_second_completion_71s.mp4), to the end of
the level; from the robot's camera, ▶ [the completing run](docs/media/jumper_level_complete.mp4)
(94 s). The whole story, failures included, is in the [notebook](NOTEBOOK.md) ("22 Dec 2026:
Jumper").

## Hardware and safety

- **Arm:** SO-101 follower (12 V); ports in `~/so101/config.sh`. The leader arm is not needed.
- **Scene camera:** Orbbec Astra Pro, ~58 cm up and ~78 cm in front of the arm, looking down ~38
  deg; read at 1280x720, 30 fps through OpenCV. It sees everything ~0.24 s late.
- **Wrist camera:** USB2.0_CAM1 on the gripper.
- **iPad** (11-inch, 1180x820 points) flat in front of the arm, landscape, the game's top edge
  toward the camera. For play: Auto-Lock Never, Airplane Mode (the free game shows adverts
  otherwise), Do Not Disturb (no banners over the tap spot).
- **Stylus:** a passive stylus clamped in the gripper, pointing straight down.
- **Safety:** every move is announced before it runs, moves slowly, and stops if a joint falls
  behind its goal; straight-line moves are solved in full before anything moves. Touch-downs have a
  hard floor below the last measured touch and a load stop. Motors cut out at 70 C and would drop
  the arm, so runs stop at 62 C (`arm.py status` prints temperatures). `arm.py freedrive` (8 s
  countdown, hold the arm: it drops) and `arm.py hold` (back on where it is). Feetech servos switch
  their torque on when sent a goal, so gripper commands write the gripper's goal only.

## Running it

Everything from this folder after `source ~/so101/config.sh` (which sets `$PY`).

**Setup**

1. **Test page** (for calibration): `node tap_page/server.js 8765 runs/tap_events.jsonl`; on the
   iPad open `http://<Mac's address>:8765/` (`ipconfig getifaddr en0`) in Safari and tap "Tap for
   full screen".
2. **Screen calibration:** `$PY rig_check.py --save`. The page shows five ArUco tags; corners to
   ~0.5 px; it reports how far the iPad moved since the last save.
3. **Stylus:** `$PY arm.py release`, put it in, `$PY arm.py grip`, `$PY arm.py squeeze 15`.
4. **Touch height and aim:** `$PY tap_setup.py --pitch 85 --probe`, then `$PY tap_setup.py --pitch 85
   [--u U --v V]` (aims at the ring, saves hover and press poses).
5. **Tap check:** `$PY tap_test.py --n 20 --hold 0.15 --hover 1.8 --press 0.6 --press-ms 80
   --release-ms 80 --settle 0`.

**Stereo Madness**

1. **Hold lengths:** `$PY replay_on_page.py --key answer_key/fixed_v7.json --from-s 73 --to-s 84
   --repeats 3` replays the final ship section's holds on the page. Take the median "length error"
   E (in seconds) and play with `--release-delay` = 0.016 − E.
2. **Play:** switch the iPad to Geometry Dash (Airplane Mode, Do Not Disturb), start Stereo
   Madness, then `$PY autoplay.py --key answer_key/fixed_v7.json --live-timing --offset 0.27
   --release-delay <from step 1> --attempts 30 --record`. The run stops by itself when the level is
   complete. `answer_key/completed_level.json` is the key that completed it at 17:31.

**Jumper**

- `$PY autoplay.py --key answer_key/jumper.json --offset 0.255 --geo-clock --geo-prior 0.05
  --release-delay 0.025 --press 0.6 --attempts 20 --record --level-s 85.3 --icon green
  --ship-feedback`. `--geo-clock` corrects the clock from block edges on screen; `--ship-feedback`
  turns on the camera steering; `--icon` is the player's colour.

**Clips and playing by hand**

- `$PY highlight.py runs/autoplay/<stamp> --attempt N --name NAME --caption "..."` makes a clip
  with the straightened game, the scene camera, the attempt clock and a marker on every press.
- `$PY play.py --hover 1.8 --press 0.6 --min-hold 0.1`: play through the arm with the space bar; it
  records both cameras and every key for learning.

## Files

**Playing**

- `autoplay.py`: plays from an answer key. It finds each attempt's start, keeps the clock (from the
  cube's jumps, or from block edges with `--geo-clock`), steers the ship (`--ship-feedback`), and can
  self-correct from deaths.
- `play.py`: the space-bar player and recorder (the arm's press motion lives here: `Tapper`).
- `shipfb.py`: finds the ship in the camera picture (by colour, or by contrast on a background of
  its own colour) and the filter that decides each press and release shift.

**Answer keys and simulators**

- `answer_key.py`, `answer_key/`: Stereo Madness's simulator and search, and its keys
  (`completed_level.json` completed the level; `fixed_v7.json` is the latest).
- `gdsim.py`: the simulator extended for Jumper (gravity portals, jump pads and orbs, the game's
  hitboxes).
- `gdship.py`: ship sections: many noisy copies at once, the route search, and the steering tested
  in simulation.
- `jumper_key.py`, `answer_key/jumper.json`: Jumper's planning and its key (`jumper_v5_1.json` is
  the key that completed it; `answer_key/jumper/` has plots and a README).

**Camera, arm and tools**

- `screen.py` (straighten the screen out of the camera picture), `progress.py` (read the progress
  bar, split a session into attempts).
- `arm.py` (arm commands and the `Arm` class), `kin.py` (kinematics), `cams.py` (camera recording),
  `rig_check.py` (screen calibration), `tap_setup.py` / `tap_test.py` (touch height, aim, tap tests),
  `page.py` + `tap_page/` (the test page), `replay_on_page.py` (when the iPad registers each touch).
- `highlight.py`, `snap.py`, `doc.py`: clips and pictures (shipping-label barcodes blurred).
- `dataset.py`, `net.py`, `timing.py`, `train.py`, `policy.py`: learning when to press from recorded
  play, an alternative to the answer key; tested on synthetic sessions, not trained on real play.
- `rig.json`: the measured setup. `docs/`: pictures, clips, charts. `runs/`: recordings (not in
  git). `tests/`: offline tests.
