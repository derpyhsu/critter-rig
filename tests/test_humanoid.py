"""Humanoids in a T-pose (spec-humanoid): found from two feet on the ground,
arms out and a head on top; arms held up as limbs that ride with the body
and hang at the sides at rest; legs that walk with flat feet."""

import os
import tempfile
import unittest

from critter_rig import pipeline
from critter_rig.core import mathutil as M
from critter_rig.geometry import analyze_humanoid, creatures

TOL = 0.12        # (height units) analysed joint vs the generator's


class HumanoidAnalysisTest(unittest.TestCase):
    def test_person_found_with_limbs_where_they_are(self):
        mesh, truth = creatures.make("person")
        an = analyze_humanoid.analyze(mesh)
        self.assertIsNotNone(an)
        mk = {k: v["pos"] for k, v in an.markers.items()}
        t = truth["markers"]
        self.assertIn("mk_humanoid", mk)
        for c in ("leg_L1", "leg_R1", "leg_L2", "leg_R2"):
            for part in ("root", "tip"):
                self.assertLess(M.dist(mk[f"mk_{c}_{part}"], t[f"mk_{c}_{part}"]), TOL, (c, part))
        # arms held, the left hand at +X, toes forward (-Y)
        self.assertIn("mk_leg_L1_held", mk)
        self.assertGreater(mk["mk_leg_L1_tip"][0], 0.5)
        self.assertLess(mk["mk_leg_L2_tip"][1], mk["mk_leg_L2_ankle"][1])

    def test_turned_round_person_is_turned_back(self):
        mesh, truth = creatures.make("person")
        turned = mesh.transformed(((-1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, 1.0)), (0.0, 0.0, 0.0))
        an = analyze_humanoid.analyze(turned)
        self.assertIsNotNone(an)
        mk = {k: v["pos"] for k, v in an.markers.items()}
        self.assertLess(mk["mk_leg_L2_tip"][1], mk["mk_leg_L2_ankle"][1])
        self.assertGreater(mk["mk_leg_L1_tip"][0], 0.5)

    def test_animals_and_others_are_not_humanoids(self):
        for kind in ("dog", "lizard", "spider", "fish", "slime", "octopus", "mushroom"):
            mesh, _ = creatures.make(kind)
            self.assertIsNone(analyze_humanoid.analyze(mesh), kind)


class HumanoidPipelineTest(unittest.TestCase):
    def test_presets_pass_their_checks(self):
        with tempfile.TemporaryDirectory() as d:
            r = pipeline.run(os.path.join(d, "p.glb"), kind="person")
        names = {c["name"] for c in r["clips"]}
        self.assertTrue({"idle", "walk", "run", "wave"} <= names)
        for c in r["clips"]:
            bad = [k for k, v in c["checks"].items() if not v["ok"]]
            self.assertEqual(bad, [], c["name"])
        self.assertIn("leg_L1_00", r["bones"])
        self.assertTrue(any("arms hang" in n for n in r["notes"]))


class FingerTest(unittest.TestCase):
    def test_spread_fingers_are_found_thumb_first(self):
        mesh, _ = creatures.make("person_hands")
        an = analyze_humanoid.analyze(mesh)
        mk = {k: v["pos"] for k, v in an.markers.items()}
        self.assertTrue(any("fingers: 5 on the left hand, 5 on the right" in n for n in an.notes))
        for side, sx in (("L", 1.0), ("R", -1.0)):
            hand = mk[f"mk_leg_{side}1_tip"]
            for k in range(1, 6):
                tip = mk[f"mk_finger_{side}{k}_tip"]
                # every fingertip sits past the wrist, out at the hand
                self.assertGreater(sx * tip[0], sx * hand[0] - 0.15, (side, k))
            # the thumb comes first and points to the front (-Y)
            self.assertLess(mk[f"mk_finger_{side}1_tip"][1], mk[f"mk_finger_{side}5_tip"][1])

    def test_mitten_hands_get_no_fingers(self):
        mesh, _ = creatures.make("person")
        an = analyze_humanoid.analyze(mesh)
        self.assertFalse(any(k.startswith("mk_finger_") for k in an.markers))

    def test_fingers_are_rigged_and_grip_passes(self):
        with tempfile.TemporaryDirectory() as d:
            r = pipeline.run(os.path.join(d, "p.glb"), kind="person_hands")
        fingers = [b for b in r["bones"] if b.startswith("finger_")]
        self.assertEqual(len(fingers), 20)
        punch = next(c for c in r["clips"] if c["name"] == "punch")
        self.assertEqual([k for k, v in punch["checks"].items() if not v["ok"]], [])
