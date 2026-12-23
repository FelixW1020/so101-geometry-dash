# SO-101 plays Geometry Dash

A low-cost SO-101 robot arm plays Geometry Dash on a real iPad. It has a camera for eyes and a
stylus for a finger. There are no hacks into the game or the iPad, and no human input while it
plays. **On 21 Dec 2026 at 17:31 it completed the first level, Stereo Madness, by itself; on
23 Dec at 00:42 it completed level 7, [Jumper](#level-7-jumper-23-dec-2026).**

[![the arm completes the level](docs/img/gif/level_complete_end.gif)](docs/media/26_level_complete.mp4)

*The last 10 seconds of the run that completed the level, ending on the game's own "Level Complete"
screen. Left: the iPad's screen as the robot's camera sees it; right: its scene and wrist cameras.*

**▶ [Level complete, the whole run](docs/media/26_level_complete.mp4)** (92 s) ·
**▶ [Highlight reel](docs/media/phone/highlight_reel.mp4)**, filmed on a phone (37 s). The videos
download when clicked: GitHub doesn't play videos stored in a repository.

## Level 7: Jumper (23 Dec 2026)

[![the arm completes Jumper](docs/img/gif/jumper_complete_end.gif)](docs/media/jumper_level_complete.mp4)

*The end of the arm's first complete run of Jumper, 23 Dec 2026 at 00:42, ending on the game's
"Level Complete" screen.* **▶ [The whole run](docs/media/jumper_level_complete.mp4)** (94 s)

Jumper adds gravity portals that turn the player upside down, jump pads and orbs, and two long
ship flights through narrow gaps. Stereo Madness could be played from a fixed list of press
times. Jumper's ship flights could not: in simulation, a flight played blind survives about 15% of
the time. What is new:

- **The arm watches the ship and steers it.** The scene camera finds the ship 30 times a second,
  and a small Kalman filter estimates how far it is from its planned path and how fast that gap is
  changing. Just before each press and release is sent, it is moved by a few to a few tens of
  milliseconds to bring the ship back.
- **Holding instead of tapping** in the cube sections (Felix's idea): while the button is held,
  the cube jumps again the moment it lands.
- **A live clock.** The timing corrects itself during play from where known block edges appear on
  screen.
- **Through the reverse.** Where gravity flips, the background turns the same green as the ship,
  so there the camera finds it by contrast instead of colour. Every portal is crossed in the lower
  part of its opening, and the last touch before a portal can stretch into one long hold that
  carries the ship in (Felix's other idea: "you need to hold for it to go inside the portal").

Every attempt from the first evening, by run, until the level was complete:

![Jumper progress](docs/media/jumper_22dec_progress.png)

The whole story, failures included: [NOTEBOOK.md](NOTEBOOK.md), "22 Dec 2026: Jumper".

## How it works, in one map

```mermaid
flowchart TD
    goal(["GOAL<br/>A robot arm beats a real Geometry Dash level<br/>on an iPad, by tapping the screen like a person"])
    goal --> q{"The game is all timing.<br/>How can a robot get it right?"}

    q --> know["1 · KNOW THE LEVEL<br/>Read the game's official level file<br/>and simulate its physics"]
    q --> see["2 · WATCH THE SCREEN<br/>A camera looks at the iPad,<br/>like a player's eyes"]
    q --> touch["3 · TAP LIKE A PERSON<br/>The arm presses the glass<br/>with a stylus"]

    know --> key["ANSWER KEY<br/>95 taps and holds, worked out in advance,<br/>each with a safe window (some only ±30 ms)"]
    see --> clock["START THE CLOCK<br/>The moment 'ATTEMPT' starts to scroll,<br/>timed to a few thousandths of a second"]

    key --> play["PLAY<br/>Tap at each planned moment"]
    clock --> play
    touch --> play

    play --> check{"Did the cube<br/>make it?"}
    check -- "it died" --> review["WATCH THE REPLAY<br/>Was the jump early, late, or missing?<br/>Measure it, don't guess"]
    review --> fix["FIX THE CAUSE<br/>one tap's timing, the clock,<br/>or a bug in the code"]
    fix --> play
    check -- "it made it" --> done(["LEVEL COMPLETE<br/>21 Dec 2026, 17:31"])
```

## The thinking behind it

1. **Play like a person, not like a cheat.** The robot only gets what a person gets: it sees the
   screen through a camera and touches the glass with a stylus. Nothing is read out of the game.
2. **Compute what can be computed.** The level never changes. So instead of learning by trial and
   error for weeks, read the level's official data and simulate the physics. That gives every tap
   in advance: an "answer key". The robot's whole job becomes *timing*.
3. **Let the camera be the clock.** Each attempt starts when "ATTEMPT N" begins to scroll away. The
   camera times that to about 2 thousandths of a second. While it plays, it also times every jump
   it makes and corrects its own clock as it goes.
4. **Measure everything; fix what the data shows.** Every attempt is filmed and logged. When the
   cube dies, the footage shows whether a jump came early, late or not at all, and the fix follows
   from that rather than from guessing.
5. **Write it all down.** Every step is in the [notebook](NOTEBOOK.md), including what didn't work.

## Watch it

Each preview loops a few seconds; click it for the full clip (it downloads).

| | | | |
|---|---|---|---|
| [![reel](docs/img/gif/highlight_reel.gif)](docs/media/phone/highlight_reel.mp4)<br/>**Highlight reel** (37 s) | [![close-up](docs/img/gif/p1.gif)](docs/media/phone/p1_closeup_stylus_tapping.mp4)<br/>**Close-up:** the arm tapping (21 s) | [![start and ship](docs/img/gif/p2.gif)](docs/media/phone/p2_level_start_through_first_ship.mp4)<br/>**The start, into the first ship section** (42 s) | [![full attempt](docs/img/gif/p3.gif)](docs/media/phone/p3_full_attempt_to_54s.mp4)<br/>**One attempt, 0 to 54 s** (53 s) |
| [![80 percent](docs/img/gif/p4.gif)](docs/media/phone/p4_80pct_attempt_second_half.mp4)<br/>**An 80% run**, its second half (34 s) | [![first section](docs/img/gif/p5.gif)](docs/media/phone/p5_first_section_front.mp4)<br/>**First section** (20 s) | [![first ship](docs/img/gif/p6.gif)](docs/media/phone/p6_first_ship_front.mp4)<br/>**Around the first ship section** (25 s) | [![short](docs/img/gif/p7.gif)](docs/media/phone/p7_first_section_short.mp4)<br/>**Short clip** (8 s) |

From the robot's own cameras: [**level complete**](docs/media/26_level_complete.mp4) ·
[78% run](docs/media/24_best_run_78pct.mp4) · [first section cleared](docs/media/22_first_section_clear.mp4) ·
[first autonomous jumps](docs/media/20_autoplay_first_jumps.mp4) · [the tap](docs/media/15_tap_test_B.mp4)

## Results

- **Completed Stereo Madness, fully autonomously**, at 17:31 on 21 Dec 2026: attempt 3 of that run,
  after one press had been moved 30 ms by the robot's own self-correction.
- Repeat runs that evening came within two seconds of the end (the game's own "So close" badge) and
  reached 96%, 89% and 80%.
- The level needs 95 taps and holds. A few must land within about ±30 ms, and the final ship
  flight needs its hold lengths right to about ±10 ms.

![every attempt that day](docs/img/25_progress.png)

## How it works, in detail

1. **The answer key** ([answer_key/](answer_key/)). No list of press times exists for this level, so
   it is computed. The official level file (every spike, block and portal, from
   [gmdkit](https://github.com/UHDanke/gmdkit)) and the player physics of
   [OpenGD](https://github.com/Open-GD/OpenGD), an open-source re-implementation, go into a
   simulator. It searches for presses that survive and puts each at the centre of its safe window.
   95 presses cover the level: taps for the cube, timed holds for the ship.
2. **Timing from the camera.** After every death the game restarts and shows "ATTEMPT N", which then
   scrolls left with the level at a constant speed. The scene camera finds the word in the
   straightened screen, measures the text's width (any number of digits) and fits its motion. That
   gives the attempt's start to ~2 ms. Each press is sent at start + key time − offset, where the
   offset is the arm's delay plus the screen-to-camera delay.
3. **Live timing correction** (`--live-timing`). The iPad's delay drifts by 10–30 ms over a session.
   So the camera times every jump's take-off, sub-frame, from a parabola fitted to the cube's
   height. The robot then shifts the remaining presses to keep the take-off where it was in the
   runs that worked.
4. **Hold lengths.** In the ship sections what counts is how long each hold lasts. The iPad doesn't
   register the end of a press with the same delay as its start; the two can differ by tens of
   milliseconds. So releases are timed separately: the test page measures the difference before a
   session (`replay_on_page.py`), and the release delay is set from it.
5. **Learning from deaths.** The camera footage of each death shows early, late or missed jumps,
   and the presses that failed for a specific reason were re-centred (presses 29, 38, 54 and the
   final ship flight). An optional self-correction (`--tune`) tries ±30 ms shifts on the press
   where the furthest attempt died.

## Hardware

- SO-101 follower arm (12 V). Ports are in `~/so101/config.sh`. The leader arm is not needed.
- **Scene camera:** Orbbec Astra Pro, ~58 cm up and ~78 cm in front of the arm, looking down ~38
  deg; read at 1280x720, 30 fps through OpenCV. It sees everything ~0.24 s late.
- **Wrist camera:** USB2.0_CAM1 on the gripper.
- **iPad** (11-inch, 1180x820 points) flat in front of the arm, landscape, the game's top edge
  toward the camera. **For play:** Auto-Lock Never, Airplane Mode (the free game shows adverts
  otherwise), Do Not Disturb (no banners over the tap spot).
- **Stylus:** a passive stylus clamped in the gripper, pointing straight down.

## Safety

- Every move is announced before it runs, moves slowly, and stops if a joint falls behind its goal.
  Straight-line moves are solved in full before anything moves.
- Touch-downs have a hard floor below the last measured touch, a load stop, and lift clear after
  any stop.
- Motors cut out at 70 C and would drop the arm; runs stop at 62 C. `arm.py status` prints them.
- `arm.py freedrive` (8 s countdown, hold the arm: it drops) and `arm.py hold` (back on where it
  is). Feetech servos switch their torque on when sent a goal, so gripper commands write the
  gripper's goal only.

## Running it

Everything from this folder after `source ~/so101/config.sh` (which sets `$PY`).

1. **Test page** (for calibration): `node tap_page/server.js 8765 runs/tap_events.jsonl`; on the
   iPad open `http://<Mac's address>:8765/` (`ipconfig getifaddr en0`) in Safari, tap "Tap for full
   screen".
2. **Screen calibration:** `$PY rig_check.py --save`. The page shows five ArUco tags; corners to
   ~0.5 px; it reports how far the iPad moved since the last save.
3. **Stylus:** `$PY arm.py release`, put it in, `$PY arm.py grip`, `$PY arm.py squeeze 15`.
4. **Touch height and aim:** `$PY tap_setup.py --pitch 85 --probe`, then `$PY tap_setup.py --pitch 85
   [--u U --v V]` (aims at the ring, saves hover and press poses).
5. **Tap check:** `$PY tap_test.py --n 20 --hold 0.15 --hover 1.8 --press 0.6 --press-ms 80
   --release-ms 80 --settle 0`.
6. **Hold lengths:** `$PY replay_on_page.py --key answer_key/fixed_v7.json --from-s 73 --to-s 84
   --repeats 3` replays the final ship section's holds on the page. Take the median "length error"
   E (in seconds) and play with `--release-delay` = 0.016 − E (the release delay used in the replay
   doesn't change E).
7. **Switch the iPad to Geometry Dash** (Airplane Mode, Do Not Disturb) and start Stereo Madness.
8. **Play:** `$PY autoplay.py --key answer_key/fixed_v7.json --live-timing --offset 0.27
   --release-delay <from step 6> --attempts 30 --record`. The live correction settles the offset
   within the first attempt. The run stops by itself when the level is complete.
   `answer_key/completed_level.json` is the key that completed the level at 17:31.
9. **Clip:** `$PY highlight.py runs/autoplay/<stamp> --attempt N --wrist runs/rec/<wrist>.mp4
   --name NAME --caption "..."`.

Playing by hand through the arm: `$PY play.py --hover 1.8 --press 0.6 --min-hold 0.1` (hold space
to press; records both cameras and every key for learning).

## Files

- `autoplay.py`: plays from an answer key. It finds each attempt's start, corrects its timing live
  from the cube's jumps, and optionally self-corrects from deaths.
- `answer_key.py`, `answer_key/`: the simulator and search, and the keys.
  - `stereo_madness_v2.json`: the full level in model time.
  - `completed_level.json`: the key that completed the level.
  - `fixed_v7.json`: the latest, with the evening's corrections.
  - Section plots ([final ship section](answer_key/section4_ship.png)) and a README.
- `replay_on_page.py`: plays a key's presses on the test page and reports, press by press, when the
  iPad registered each touch and release.
- `play.py`: the space-bar player and recorder (the arm's press motion lives here: `Tapper`).
- `highlight.py`: clips with the straightened game, both cameras, attempt clock and press markers.
- `screen.py` (straighten the screen out of the camera picture), `progress.py` (read the progress
  bar, split a session into attempts): perception, tested offline.
- `dataset.py`, `net.py`, `timing.py`, `train.py`, `policy.py`: learning when to press from recorded
  play (an alternative to the answer key), tested on synthetic sessions, not trained on real play.
- `arm.py` (arm commands and the `Arm` class), `kin.py` (kinematics), `cams.py` (camera recording),
  `rig_check.py` (screen calibration), `tap_setup.py` / `tap_test.py` (touch height, aim, tap tests),
  `page.py` + `tap_page/` (the test page), `snap.py`, `doc.py` (pictures and clips).
- `rig.json`: the measured setup. `docs/`: pictures, clips, charts. `runs/`: recordings (not in git).
- `tests/`: offline tests for the perception and learning code.
