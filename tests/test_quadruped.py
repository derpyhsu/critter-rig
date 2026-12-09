"""Four-legged animals (spec-quadruped): found from four feet on the ground,
rigged as a legged creature with a nose-to-tail body line, walked with
four-legged gaits, the body kept still while the head moves."""

import os
import tempfile
import unittest

from critter_rig import pipeline, pose, quadruped
from critter_rig.core import mathutil as M
from critter_rig.core.evaluate import evaluate
from critter_rig.core.ops import gait as gaitmod
from critter_rig.geometry import analyze_quad, creatures
from critter_rig.geometry import rig as rigmod
from critter_rig.legs import _root_xf, _to_world

KINDS = ("dog", "lizard")
TIP_TOL = 0.05      # BL, feet after lining up the two sets of feet


def _rig(kind):
    th = pipeline.load_thresholds()
    mesh, mk, bl, _, _ = pipeline.prepare(kind=kind)
    return rigmod.build({k: v["pos"] for k, v in mk.items()}, th, 1, bl), th


class QuadAnalysisTest(unittest.TestCase):
    def test_feet_head_and_tail(self):
        for kind in KINDS:
            mesh, truth = creatures.make(kind)
            an = analyze_quad.analyze(mesh)
            self.assertIsNotNone(an, kind)
            mk = {k: v["pos"] for k, v in an.markers.items()}
            self.assertEqual(rigmod.legs_in(mk), ["leg_L1", "leg_L2", "leg_R1", "leg_R2"], kind)
            t = truth["markers"]
            # the creature frame may shift the origin: compare feet about their middle
            legs = ("leg_L1", "leg_L2", "leg_R1", "leg_R2")
            mid_f = [sum(mk[f"mk_{c}_tip"][i] for c in legs) / 4 for i in range(3)]
            mid_t = [sum(t[f"mk_{c}_tip"][i] for c in legs) / 4 for i in range(3)]
            for c in legs:
                f = M.sub(mk[f"mk_{c}_tip"], mid_f)
                g = M.sub(t[f"mk_{c}_tip"], mid_t)
                self.assertLess(M.dist(f, g), TIP_TOL, (kind, c))
            # head in front (-Y), tail behind, both off the ground
            self.assertLess(mk["mk_head"][1], mk["mk_leg_L1_tip"][1], kind)
            self.assertGreater(mk["mk_tail"][1], mk["mk_leg_L2_tip"][1], kind)
            for c in legs:
                self.assertGreater(mk[f"mk_{c}_root"][2], mk[f"mk_{c}_tip"][2] + 0.05, (kind, c))

    def test_other_shapes_are_not_four_legged(self):
        for kind in ("spider", "insect", "crab", "fish", "eel", "slime", "mushroom", "plant", "octopus"):
            mesh, _ = creatures.make(kind)
            self.assertIsNone(analyze_quad.analyze(mesh), kind)

    def test_auto_finds_them(self):
        for kind in KINDS:
            _, mk, _, _, _ = pipeline.prepare(kind=kind)
            self.assertIn("mk_quadruped", mk, kind)


class QuadRigTest(unittest.TestCase):
    def test_body_line_and_legs(self):
        for kind in KINDS:
            rig, th = _rig(kind)
            self.assertTrue(rig.quadruped)
            spine = [j for j in rig.joints if j.chain == "spine"]
            self.assertEqual(len(spine), th["bones"]["legged"]["spine_quadruped"], kind)
            self.assertLess(rigmod.rest_world_check(rig), 1e-9, kind)
            # the front legs hang off a body bone behind the head
            a = quadruped.anchor_index(rig)
            self.assertGreater(rig.joints[a].u, 0.0, kind)
            self.assertFalse(any(v.get("raised") for v in rig.legs.values()), kind)


class AnchorTest(unittest.TestCase):
    def test_neck_bend_keeps_the_shoulders_still(self):
        rig, _ = _rig("dog")
        clip = {"name": "nod", "fps": 30, "frames": 12, "loop": False,
                "tracks": [{"op": "curl", "axis": "pitch", "angle": 40, "span": [0, 0.3], "falloff": 0.1,
                            "at": [0, 10]}]}
        ev = evaluate(clip, rig.skeleton)
        quadruped.anchor_body(ev, rig)
        a = quadruped.anchor_index(rig)
        solved = pose._solve(ev, rig)
        start = None
        for local, placed in solved:
            p = _to_world(_root_xf(local[0]), placed[a][2])
            start = start or p
            self.assertLess(M.dist(p, start), 1e-6)
        # ...and the head did move
        h0 = _to_world(_root_xf(solved[0][0][0]), solved[0][1][1][2])
        h1 = _to_world(_root_xf(solved[-1][0][0]), solved[-1][1][1][2])
        self.assertGreater(M.dist(h0, h1), 0.02)


class FourBeatTest(unittest.TestCase):
    def test_walk4_footfall_order(self):
        # a foot comes down where its cycle wraps: left hind, left fore, right hind, right fore
        down = {}
        for c in ("leg_L1", "leg_L2", "leg_R1", "leg_R2"):
            ph = gaitmod.phase_of(c, "walk4", 2)
            down[c] = (1.0 - ph) % 1.0
        self.assertEqual(sorted(down, key=down.get), ["leg_L2", "leg_L1", "leg_R2", "leg_R1"])

    def test_walk4_on_six_legs_is_the_tetrapod_gait(self):
        for c in ("leg_L1", "leg_R2", "leg_L3"):
            self.assertEqual(gaitmod.phase_of(c, "walk4", 3), gaitmod.phase_of(c, "alternating_tetrapod", 3))


class QuadPresetTest(unittest.TestCase):
    def test_every_preset_passes(self):
        for kind in KINDS:
            r = pipeline.run(os.path.join(tempfile.mkdtemp(), kind + ".glb"), kind=kind)
            bad = {c["name"]: {k: v["value"] for k, v in c["checks"].items() if not v["ok"]}
                   for c in r["clips"] if not all(v["ok"] for v in c["checks"].values())}
            self.assertTrue(r["ok"], (kind, bad, r["rig_checks"]))
            self.assertEqual(len(r["clips"]), 10, kind)


if __name__ == "__main__":
    unittest.main()
