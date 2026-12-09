"""rear_up (stand on the hind legs), clips timed in beats, and the body fitted
to the legs frame by frame (spec-quadruped §5.6, spec-v0.2-legs §7.5)."""

import json
import os
import tempfile
import unittest

from critter_rig import legs, pipeline
from critter_rig.core import clip as clipmod
from critter_rig.core import mathutil as M

KINDS = ("dog",)


def _run(kind, clip):
    """(report clip, Evaluation) for one clip on a built-in creature."""
    cap = {}
    orig = legs.measure_exported

    def spy(ev, rig, ch):
        orig(ev, rig, ch)
        cap["ev"], cap["rig"] = ev, rig
    legs.measure_exported = spy
    try:
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.json")
            with open(p, "w") as f:
                json.dump(clip, f)
            r = pipeline.run(os.path.join(d, "c.glb"), kind=kind, clip_paths=[p])
    finally:
        legs.measure_exported = orig
    return r["clips"][0], cap["ev"], cap["rig"]


class RearUpTest(unittest.TestCase):
    CLIP = {"name": "beg", "frames": 30, "tracks": [
        {"op": "rear_up", "angle": 65, "at": [2, 14], "return": True, "return_at": [20, 29]}]}

    def test_stands_on_planted_hind_feet(self):
        for kind in KINDS:
            c, ev, rig = _run(kind, self.CLIP)
            bl = rig.body_length
            self.assertNotIn("body_fitted", c, kind)
            hind = [ch for ch in ev.legs if ch.endswith("2")]
            fore = [ch for ch in ev.legs if ch.endswith("1")]
            for ch in hind:
                tips = [r["tip"] for r in ev.legs[ch]]
                self.assertTrue(all(r["reached"] for r in ev.legs[ch]), (kind, ch))
                slip = max(M.dist(tips[0], t) for t in tips) / bl
                self.assertLess(slip, 0.01, (kind, ch))
            # up: the front feet are well off the ground at the top
            for ch in fore:
                self.assertGreater(ev.legs[ch][16]["tip"][2] / bl, 0.2, (kind, ch))

    def test_loops_and_validates(self):
        clip = {"name": "r", "frames": 24, "loop": True, "tracks": [{"op": "rear_up", "return": True}]}
        self.assertEqual(clipmod.validate(clip), [])


class BeatsTest(unittest.TestCase):
    def test_beats_turn_into_frames(self):
        clip = {"name": "b", "bpm": 120, "fps": 30, "frames": 8, "tracks": [
            {"op": "translate", "dir": "down", "amount": 0.02, "at": [0.5, 1], "return": True,
             "return_at": [1, 2.5]},
            {"op": "wave", "amp": 5, "cycles": 4, "at": [0, 8], "envelope": {"in": 1, "out": 0.5}}]}
        self.assertEqual(clipmod.validate(clip), [])
        f = clipmod.in_frames(clip)
        self.assertNotIn("bpm", f)
        self.assertEqual(f["frames"], 120)                 # 8 beats at 15 frames a beat
        self.assertEqual(f["tracks"][0]["at"], [8, 15])    # 7.5 rounds up
        self.assertEqual(f["tracks"][0]["return_at"], [15, 38])
        self.assertEqual(f["tracks"][1]["envelope"], {"in": 15, "out": 8})
        self.assertEqual(clipmod.validate(f), [])

    def test_frames_stay_whole_without_bpm(self):
        clip = {"name": "b", "frames": 20, "tracks": [
            {"op": "translate", "dir": "up", "amount": 0.02, "at": [0, 1.5], "return": True}]}
        self.assertTrue(clipmod.validate(clip))


class FitPerFrameTest(unittest.TestCase):
    def test_only_the_frames_that_need_it_shrink(self):
        # a lunge too far for the legs in the middle, a small nod before it:
        # the nod keeps its full size
        clip = {"name": "f", "frames": 60, "tracks": [
            {"op": "look", "axis": "pitch", "angle": 20, "at": [0, 16], "return": True},
            {"op": "translate", "dir": "forward", "amount": 0.6, "at": [30, 40], "return": True,
             "return_at": [44, 54]}]}
        c, ev, rig = _run("dog", clip)
        self.assertIn("body_fitted", c)
        self.assertLess(ev.body_fit, 1.0)
        self.assertLess(ev.body_fit_frames, 60)
        self.assertTrue(all(r["reached"] for frames in ev.legs.values() for r in frames))
