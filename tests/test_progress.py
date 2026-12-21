"""Offline tests of progress.py on synthetic scene pictures and traces (tests/synth.py).

    source ~/so101/config.sh && $PY -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import synth  # noqa: E402
import progress  # noqa: E402
import screen as scr  # noqa: E402

SAVED = synth.saved_corners()
CFG = progress.load_config(Path("/nonexistent"))  # the built-in defaults, whatever progress.json says


class ReadTest(unittest.TestCase):
    def test_fractions(self):
        """0, 25, 50 and 90% read to within 3% through the camera (blur, noise, JPEG, arm in view)."""
        for k, f in enumerate((0.0, 0.25, 0.5, 0.9)):
            with self.subTest(f=f):
                cam = synth.camera_frame(synth.game_screen(f, seed=k), SAVED, seed=k)
                r = progress.read_frame(cam, SAVED, CFG)
                self.assertAlmostEqual(r.fraction, f, delta=0.03, msg=str(r))
                self.assertGreater(r.confidence, 0.5, str(r))

    def test_sweep(self):
        errs = []
        for k, f in enumerate(np.linspace(0, 1, 21)):
            cam = synth.camera_frame(synth.game_screen(f, seed=k), SAVED, seed=k)
            r = progress.read_frame(cam, SAVED, CFG)
            errs.append(abs(r.fraction - f))
            self.assertGreater(r.confidence, 0.5, f"{f}: {r}")
        self.assertLess(max(errs), 0.03, np.round(errs, 3))

    def test_moved_screen_needs_the_found_corners(self):
        """After the iPad moves 6-8 px, the saved corners misplace the bar; the corners
        find_bright_screen gives read it right again."""
        true = synth.shifted(SAVED, 6, -8)
        for k, f in enumerate((0.25, 0.5, 0.9)):
            with self.subTest(f=f):
                cam = synth.camera_frame(synth.game_screen(f, seed=10 + k), true, seed=10 + k)
                found = scr.find_bright_screen(cam, SAVED)
                self.assertTrue(found.ok)
                r = progress.read_frame(cam, found.corners_hd, CFG)
                self.assertAlmostEqual(r.fraction, f, delta=0.03, msg=str(r))
                self.assertGreater(r.confidence, 0.5)
                stale = progress.read_frame(cam, SAVED, CFG)  # never confidently wrong
                self.assertTrue(stale.confidence < 0.5 or abs(stale.fraction - f) <= 0.03, str(stale))

    def test_stale_corners_never_confidently_wrong(self):
        """However the screen moved (up to 8 px), reading it through the old corners gives either the
        right fraction or a confidence below 0.5, never a confident wrong number (a fake death)."""
        rng = np.random.default_rng(5)
        bad = []
        for k in range(16):
            dx, dy = rng.uniform(-8, 8, 2)
            f = float(rng.choice([0.0, 0.05, 0.3, 0.7, 0.95]))
            cam = synth.camera_frame(synth.game_screen(f, seed=30 + k), synth.shifted(SAVED, dx, dy), seed=30 + k)
            r = progress.read_frame(cam, SAVED, CFG)
            if r.confidence >= 0.5 and abs(r.fraction - f) > 0.03:
                bad.append((round(dx, 1), round(dy, 1), f, round(r.fraction, 3), round(r.confidence, 2)))
        self.assertEqual(bad, [])

    def test_no_bar_low_confidence(self):
        """A screen without the bar (a menu, a dark screen) is not read as a confident 0%."""
        img = synth.game_screen(0.5)
        img[:60] = (235, 125, 40)  # sky over where the bar was
        cam = synth.camera_frame(img, SAVED, seed=11)
        r = progress.read_frame(cam, SAVED, CFG)
        self.assertLess(r.confidence, 0.5, str(r))
        dark = synth.camera_frame(np.full((820, 1180, 3), 10, np.uint8), SAVED, seed=12)
        self.assertLess(progress.read_frame(dark, SAVED, CFG).confidence, 0.5)

    def test_colours_somewhat_off(self):
        """Fill and groove colours 30-40 units away from the configured ones still read right."""
        cfg = progress.load_config(Path("/nonexistent"))
        cfg["fill_bgr"] = [80, 200, 40]
        cfg["empty_bgr"] = [40, 60, 50]
        for k, f in enumerate((0.1, 0.6)):
            cam = synth.camera_frame(synth.game_screen(f, seed=20 + k), SAVED, seed=20 + k)
            r = progress.read_frame(cam, SAVED, cfg)
            self.assertAlmostEqual(r.fraction, f, delta=0.03, msg=str(r))

    def test_suggest_bar(self):
        """The tuning helper finds the bar's box and its two colours on a partly filled frame."""
        cam = synth.camera_frame(synth.game_screen(0.4, seed=13), SAVED, seed=13)
        sug = progress.suggest_bar(scr.rectify(cam, SAVED))
        self.assertIsNotNone(sug)
        for k in ("u0", "u1"):
            self.assertAlmostEqual(sug["bar"][k], CFG["bar"][k], delta=0.012, msg=str(sug))
        for k in ("v0", "v1"):
            self.assertAlmostEqual(sug["bar"][k], CFG["bar"][k], delta=0.012, msg=str(sug))
        self.assertAlmostEqual(sug["split_fraction"], 0.4, delta=0.04)
        self.assertGreater(sug["left_bgr"][1], sug["left_bgr"][0] + 60)   # green on the left
        cfg = progress.load_config(Path("/nonexistent"))
        cfg["bar"].update(sug["bar"])
        cfg["fill_bgr"], cfg["empty_bgr"] = sug["left_bgr"], sug["right_bgr"]
        r = progress.read_frame(cam, SAVED, cfg)
        self.assertAlmostEqual(r.fraction, 0.4, delta=0.03)


class AttemptsTest(unittest.TestCase):
    def test_three_deaths(self):
        """3 deaths (one at 2%, the first spike) and an attempt cut off by the end of the recording,
        with reading noise, 3% wild readings, two occlusions and a pause."""
        t, f, q, truth = synth.trace()
        att = progress.attempts(t, f, q)
        self.assertEqual(len(att), 4, [(a["start"], a["end"], a["max"]) for a in att])
        for a, (s, e, m) in zip(att, truth):
            self.assertAlmostEqual(a["max"], m, delta=0.01)
            self.assertAlmostEqual(a["start"], s, delta=0.3)
            self.assertAlmostEqual(a["end"], e, delta=0.3)
        self.assertEqual([a["ended"] for a in att], ["death"] * 3 + ["end of recording"])
        # the game froze at the death for ~1 s before the restart
        for a in att[:3]:
            self.assertAlmostEqual(a["end"] - a["death_t"], 1.0, delta=0.4)

    def test_without_confidences(self):
        t, f, q, truth = synth.trace(seed=1)
        f = np.where(q >= 0.5, f, np.nan)  # occluded frames given as no reading
        att = progress.attempts(t, f)
        self.assertEqual(len(att), 4)

    def test_one_long_attempt(self):
        t = np.arange(0, 60, 1 / 30)
        f = np.clip(t / 85, 0, 1) + np.random.default_rng(2).normal(0, 0.003, len(t))
        att = progress.attempts(t, f)
        self.assertEqual(len(att), 1)
        self.assertAlmostEqual(att[0]["max"], 59 / 85, delta=0.01)

    def test_complete(self):
        t = np.arange(0, 90, 1 / 30)
        f = np.clip(t / 85, 0, 1)
        att = progress.attempts(t, f)
        self.assertEqual(len(att), 1)
        self.assertEqual(att[0]["ended"], "complete")

    def test_single_bad_reading_is_not_a_death(self):
        t = np.arange(0, 20, 1 / 30)
        f = t / 85
        f[300] = 0.0
        f[301] = 0.0
        self.assertEqual(len(progress.attempts(t, f)), 1)

    def test_practice_mode(self):
        """In practice mode a death goes back to the last checkpoint, not to 0%."""
        t = np.arange(0, 30, 1 / 30)
        f = np.where(t < 10, 0.1 + t / 85, np.where(t < 11, 0.1 + 10 / 85, 0.15 + (t - 11) / 85))
        self.assertEqual(len(progress.attempts(t, f)), 1)
        att = progress.attempts(t, f, practice=True)
        self.assertEqual(len(att), 2)
        self.assertAlmostEqual(att[0]["max"], 0.1 + 10 / 85, delta=0.005)


if __name__ == "__main__":
    unittest.main()
