# Plan: teach the SO-101 to play Geometry Dash (iPad + stylus)

Goal: the follower, holding a stylus, plays Stereo Madness (level 1) on your iPad from its own two cameras, learned from your teleop play, scored by % of the level reached.

## What I found
- Both arms healthy on their usual ports; scene camera (Astra, facing the arm) and wrist camera are where the hand-video project left them.
- Input monitoring is on for cmux; screen recording is off. Nothing needs the Mac's screen now, since the game is on the iPad.

## Setup (cameras stay put)
1. Table cleared in front of the arm (trays, blocks, mat). Backdrop boxes stay.
2. iPad flat in front of the arm, landscape, with the top of the game toward the arm so the scene camera sees the game upright. A low wedge under the arm-side edge if the camera view is too flat.
3. iPad: Auto-Lock never, fixed brightness (auto-brightness and True Tone off), Do Not Disturb on; in Geometry Dash, turn on the progress bar and percentage.
4. Stylus handoff: I open the gripper, you place the stylus, I close it just past contact. The gripper is locked closed in every later step, so you don't hold the leader's gripper while playing.
5. Tap spot: near the game's top-left corner (arm side), clear of the pause button and progress bar, where the stylus hides nothing from the scene camera.
6. `tap_setup.py`: finds the screen height at the tap spot by touching it slowly (contact = motor stops short of its goal), then sets hover and press poses.
7. `tap_test.py` with a test page on the iPad that flashes on every touch and reports it to the Mac: tap reliability and command-to-touch delay over 50 taps.

## Instruments
8. `rig_check.py` finds the iPad screen in the scene picture (corners, size, glare) and saves it.
9. Progress reader: reads the game's progress bar from the scene camera, so deaths, attempts and % reached are measured without anyone typing.

## Data
10. My own teleop recorder: leader to follower with the gripper locked and every joint held in a small box around the tap spot (the arm can't reach anything else). It records continuously and splits into attempts at each death, so you just play.
11. Strict checks per attempt: no hand or leader in the picture, start pose, taps that actually touched. The second before each death is dropped.
12. About 40 attempts in normal mode, then practice mode for the parts you rarely reach.
13. Your own best and median % through the arm is the human baseline.

## Models
14. A: ACT on scene + wrist pictures to joint targets, re-planned every frame.
15. B: a touch/no-touch classifier on the same pictures driving the fixed tap motion; trains on the Mac in minutes.
16. Both also get a zoomed, straightened crop of the iPad from the scene picture (same camera); one ablation without it.
17. ACT trains on a Brev A100 (about 1-2 h, ~$3). I'll ask before starting it.

## Evaluation and records
18. 10 attempts per model; mean and best %; against your teleop and a tap-on-a-fixed-beat baseline. Video of the best run.
19. ~/so101/projects/geometry_dash with README and NOTEBOOK.md, private GitHub repo like hand_video.

## Risks
- A rubber-tip stylus may not register without a hand on it (an Apple Pencil does). If it doesn't register, the fix is a wire from the stylus to ground.
- Timing: jump windows are ~50-100 ms; the camera-to-touch delay must be steady more than small.
- The iPad is small and seen at a slant in the scene picture; glare on the glass.
- The ship parts need held touches of varying length.
