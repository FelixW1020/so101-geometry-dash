"""Offline tests of screen.py on synthetic scene pictures (tests/synth.py).

    source ~/so101/config.sh && $PY -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import synth  # noqa: E402
import screen as scr  # noqa: E402

SAVED = synth.saved_corners()


def red_centroids(img: np.ndarray) -> np.ndarray:
    b, g, r = (img[..., k].astype(int) for k in range(3))
    m = ((r > 140) & (g < 100) & (b < 100)).astype(np.uint8)
    n, _, stats, cent = cv2.connectedComponentsWithStats(m)
    return cent[1:][stats[1:, cv2.CC_STAT_AREA] >= 15]


class RectifyTest(unittest.TestCase):
    def test_orientation_of_saved_corners(self):
        """The camera sees the game upside down: the page's top-left is near the picture's bottom-right."""
        c = SAVED.mean(0)
        self.assertGreater(SAVED[0, 0], c[0])
        self.assertGreater(SAVED[0, 1], c[1])
        self.assertLess(SAVED[2, 0], c[0])
        self.assertLess(SAVED[2, 1], c[1])

    def test_page_mapping_round_trip(self):
        uv = np.random.default_rng(1).uniform(0, 1, (50, 2))
        back = scr.hd_to_page(SAVED, scr.page_to_hd(SAVED, uv))
        np.testing.assert_allclose(back, uv, atol=1e-6)
        np.testing.assert_allclose(scr.page_to_hd(SAVED, scr.PAGE_UV), SAVED, atol=1e-4)

    def test_round_trip_markers(self):
        """Discs drawn at known page points, put into the camera view and straightened again, land
        where they were drawn (within a pixel of the 590x410 output, ~0.5 px of the camera's)."""
        cam = synth.camera_frame(synth.game_screen(0.4, markers=True), SAVED, occluder=False, pencil=False)
        rect = scr.rectify(cam, SAVED)
        self.assertEqual(rect.shape, (410, 590, 3))
        found = red_centroids(rect)
        want = np.array([(u * 590 - 0.5, v * 410 - 0.5) for u, v in synth.marker_points()])
        self.assertEqual(len(found), len(want))
        err = np.array([np.min(np.linalg.norm(found - w, axis=1)) for w in want])
        synth.save_debug("rectify_markers", rect)
        self.assertLess(err.max(), 1.0, f"marker errors {np.round(err, 2)}")

    def test_upright(self):
        """Straightened, the progress bar is at the top and the ground strip at the bottom."""
        cam = synth.camera_frame(synth.game_screen(0.6), SAVED, occluder=False, pencil=False)
        rect = scr.rectify(cam, SAVED).astype(float)
        ground = rect[int(0.86 * 410):int(0.95 * 410), 50:540].mean()
        sky = rect[int(0.3 * 410):int(0.4 * 410), 50:540].mean()
        self.assertLess(ground, sky)
        bar_row = rect[int(0.022 * 410):int(0.028 * 410), int(0.3 * 590):int(0.5 * 590)]
        self.assertGreater(bar_row[..., 1].mean(), bar_row[..., 0].mean() + 50)  # green fill at the top left of the bar


class FindTest(unittest.TestCase):
    def check(self, true, cam, tol=1.0, min_conf=0.6, **kw):
        r = scr.find_bright_screen(cam, SAVED, **kw)
        if not r.ok or np.linalg.norm(r.corners_hd - true, axis=1).max() > tol:
            synth.save_debug("find_fail", scr.draw_find(cam, r))
        self.assertTrue(r.ok, r.reason)
        err = np.linalg.norm(r.corners_hd - true, axis=1)
        self.assertLess(err.max(), tol, f"corner errors {np.round(err, 2)}; {r.summary()} {r.edges}")
        self.assertGreaterEqual(r.confidence, min_conf, r.summary())
        np.testing.assert_allclose(r.shift_px, true - SAVED, atol=tol)
        return r

    def test_known_shifts(self):
        """A 5-10 px move of the screen is recovered to within a pixel at every corner, with the arm,
        gripper and Pencil over the page's bottom-right edge."""
        for k, (dx, dy) in enumerate([(5, 0), (0, -6), (7, 5), (-8, -6), (10, 3), (-6, 9), (0, 0)]):
            with self.subTest(dx=dx, dy=dy):
                true = synth.shifted(SAVED, dx, dy)
                cam = synth.camera_frame(synth.game_screen(0.1 * k, seed=k), true, seed=k)
                self.check(true, cam)

    def test_turn_and_scale(self):
        true = synth.shifted(SAVED, 4, -3, turn_deg=1.2, scale=1.02)
        cam = synth.camera_frame(synth.game_screen(0.5, seed=3), true, seed=3)
        self.check(true, cam)

    def test_heavy_noise(self):
        true = synth.shifted(SAVED, -5, 7)
        cam = synth.camera_frame(synth.game_screen(0.7, seed=4), true, seed=4, blur=1.6, noise=8, jpeg=40)
        self.check(true, cam, tol=1.2)

    def test_hidden_edge(self):
        """Most of the arm-side edge hidden: that edge is predicted from the other three."""
        true = synth.shifted(SAVED, 6, -4)
        img = synth.game_screen(0.3, seed=5)
        cam = synth.camera_frame(img, true, seed=5)
        poly = scr.page_to_hd(true, [[0.05, 0.9], [0.95, 0.9], [0.95, 1.3], [0.05, 1.3]])
        cv2.fillConvexPoly(cam, np.int32(np.round(poly)), (28, 28, 30))
        r = self.check(true, cam, tol=1.5, min_conf=0.5)
        self.assertIn("predicted", r.edges["bottom"]["status"])

    def test_page_not_full_screen(self):
        """The white test page out of full screen: Safari's dark bars along the page's top. The lit area's
        top edge is the content's, not the screen's; the screen's comes from the other three."""
        true = synth.shifted(SAVED, -4, 5)
        page = np.full((820, 1180, 3), 250, np.uint8)
        page[:132] = 25
        for x in range(40, 1140, 90):  # bookmark-bar-like specks
            cv2.rectangle(page, (x, 100), (x + 50, 112), (200, 200, 200), -1)
        cam = synth.camera_frame(page, true, seed=6)
        r = self.check(true, cam, tol=1.5, min_conf=0.5, skip={})
        self.assertIn("content", r.edges["top"]["status"])

    def test_dim_side_with_paper_beyond_border(self):
        """A fading flash leaves one side of the screen too dim to see its edge, while the white paper's
        edge beyond the black border makes a straight lit-to-dark line (dark table past it). That line
        must not be taken for the screen's edge."""
        true = synth.shifted(SAVED, 3, -2)
        page = np.full((820, 1180, 3), 245, np.uint8)
        ramp = np.clip((np.arange(1180) - 0.55 * 1180) / (0.25 * 1180), 0, 1)   # page's right side fades
        page = (page * (1 - 0.9 * ramp)[None, :, None]).astype(np.uint8)
        cam = synth.camera_frame(page, true, seed=14, table_bgr=(40, 55, 75))
        r = scr.find_bright_screen(cam, SAVED, skip={})
        self.assertTrue(r.ok, r.reason)
        err = np.linalg.norm(r.corners_hd - true, axis=1)
        self.assertTrue(r.confidence < 0.6 or err.max() < 2.0, f"{np.round(err, 1)} {r.summary()} {r.edges}")
        self.assertNotEqual(r.edges["right"]["status"], "fit")

    def test_lone_content_edge_not_believed(self):
        """Safari's dark bars at the page's top AND the arm hiding the page's bottom edge: the top edge
        of the lit area cannot be checked against the bottom, so it is not believed; the answer is then
        either right or not confident (never a confident 20 px error)."""
        true = synth.shifted(SAVED, 2, 3)
        page = np.full((820, 1180, 3), 250, np.uint8)
        page[:132] = 25
        cam = synth.camera_frame(page, true, seed=15)
        poly = scr.page_to_hd(true, [[0.02, 0.85], [0.98, 0.85], [0.98, 1.3], [0.02, 1.3]])
        cv2.fillConvexPoly(cam, np.int32(np.round(poly)), (28, 28, 30))
        r = scr.find_bright_screen(cam, SAVED, skip={})
        if r.ok:
            err = np.linalg.norm(r.corners_hd - true, axis=1)
            self.assertTrue(r.confidence < 0.6 or err.max() < 2.0, f"{np.round(err, 1)} {r.summary()} {r.edges}")

    def test_dark_screen(self):
        page = np.full((820, 1180, 3), 12, np.uint8)
        cam = synth.camera_frame(page, SAVED, seed=7)
        r = scr.find_bright_screen(cam, SAVED)
        self.assertFalse(r.ok)
        self.assertIn("not bright", r.reason)

    def test_shift_in_cm_has_right_sign(self):
        """Down in the picture is towards the camera, i.e. forward of the arm (if the table calibration
        is there)."""
        true = synth.shifted(SAVED, 0, 8)
        cam = synth.camera_frame(synth.game_screen(0.2, seed=8), true, seed=8)
        r = scr.find_bright_screen(cam, SAVED)
        self.assertTrue(r.ok)
        if r.shift_cm is None:
            self.skipTest("no table calibration (../hand_video/camera.json)")
        self.assertGreater(r.mean_shift_cm[0], 0.3)
        self.assertLess(abs(r.mean_shift_cm[1]), 0.3)

    def test_tracker_follows_a_move(self):
        true = synth.shifted(SAVED, 7, -5)
        cam = synth.camera_frame(synth.game_screen(0.4, seed=9), true, seed=9)
        tr = scr.Tracker(SAVED, every=1)
        for i in range(3):
            c = tr.update(cam, i)
        self.assertLess(np.linalg.norm(c - true, axis=1).max(), 1.0)


if __name__ == "__main__":
    unittest.main()
