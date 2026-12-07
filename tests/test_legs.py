"""v0.2 legged creatures, milestone L0 (docs/spec-v0.2-legs.md §11):
two-bone IK, the leg skeleton template and per-leg preview weights."""

import os
import random
import tempfile
import unittest

from critter_rig import pipeline
from critter_rig.core import ik
from critter_rig.core import mathutil as M
from critter_rig.geometry import creatures
from critter_rig.geometry import rig as rigmod
from critter_rig.geometry import skin as skinmod

LEGGED_KINDS = ("spider", "spider_long", "insect", "crab")


class TwoBoneIKTest(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(7)

    def rand_vec(self, r):
        return tuple(self.rng.uniform(-r, r) for _ in range(3))

    def test_reachable_targets_are_hit_with_lengths_kept(self):
        for _ in range(500):
            root = self.rand_vec(1.0)
            l1, l2 = self.rng.uniform(0.1, 0.6), self.rng.uniform(0.1, 0.6)
            d = self.rng.uniform(abs(l1 - l2) + 0.01, l1 + l2 - 0.01)
            direction = M.normalize(self.rand_vec(1.0))
            target = M.add(root, M.scale(direction, d))
            pole = self.rand_vec(1.0)
            s = ik.two_bone(root, l1, l2, target, pole)
            self.assertTrue(s.reached)
            self.assertLess(s.miss, 1e-3)
            self.assertAlmostEqual(M.dist(root, s.knee), l1, places=9)
            self.assertAlmostEqual(M.dist(s.knee, s.tip), l2, places=9)

    def test_knee_bends_toward_the_pole(self):
        root, target = (0.0, 0.0, 0.0), (0.0, 0.6, 0.0)
        for pole in ((0, 0, 1), (0, 0, -1), (1, 0, 0), (-1, 0.3, 0.2)):
            s = ik.two_bone(root, 0.4, 0.4, target, pole)
            side = M.sub(s.knee, (0.0, s.knee[1], 0.0))
            self.assertGreater(M.dot(side, pole), 0.0, pole)

    def test_out_of_reach_goes_straight_and_says_so(self):
        root, target = (0.0, 0.0, 0.0), (0.0, 2.0, 0.0)
        s = ik.two_bone(root, 0.4, 0.5, target, (0, 0, 1))
        self.assertFalse(s.reached)
        self.assertAlmostEqual(M.dist(root, s.tip), 0.9, places=9)
        self.assertAlmostEqual(s.miss, 1.1, places=9)
        self.assertLess(M.dist(M.normalize(s.tip), (0.0, 1.0, 0.0)), 1e-9)

    def test_too_close_folds_and_says_so(self):
        s = ik.two_bone((0, 0, 0), 0.5, 0.2, (0.0, 0.1, 0.0), (0, 0, 1))
        self.assertFalse(s.reached)
        self.assertAlmostEqual(M.dist((0, 0, 0), s.tip), 0.3, places=9)

    def test_segment_frame_axes(self):
        r = ik.segment_frame((0, 0, 0), (0.3, 0.4, 0.0), (0, 0, 1))
        x, y, z = (M.mat3_column(r, i) for i in range(3))
        self.assertLess(M.dist(y, (0.6, 0.8, 0.0)), 1e-12)
        self.assertLess(M.dist(z, (0.0, 0.0, 1.0)), 1e-12)
        self.assertLess(M.dist(M.cross(y, z), x), 1e-12)     # X = Y x Z, the hinge


def _built(kind, profile=None):
    th = pipeline.load_thresholds(profile=profile)
    mesh, markers, bl, _, _ = pipeline.prepare(kind=kind)
    r = rigmod.build({k: v["pos"] for k, v in markers.items()}, th, 1, bl)
    return th, mesh, markers, r


class LegRigTest(unittest.TestCase):
    def test_budget_per_profile(self):
        for profile, bones, per_leg in (("mobile_low", 18, 2), ("mobile", 27, 3), ("hero", 35, 4)):
            _, _, _, r = _built("spider", profile)
            self.assertEqual(len(r.joints), bones, profile)
            self.assertEqual(len([j for j in r.joints if j.chain == "leg_L1"]), per_leg, profile)
            self.assertEqual(len(r.legs), 8)

    def test_ten_legs_are_cut_to_two_bones_not_dropped(self):
        _, _, _, r = _built("crab")
        self.assertEqual(len(r.legs), 10)
        self.assertTrue(all(len([j for j in r.joints if j.chain == c]) == 2 for c in r.legs))
        self.assertIn("legs cut to 2 bones each to fit the bone budget", r.notes)

    def test_too_many_legs_for_the_budget_fails_loudly(self):
        th = pipeline.load_thresholds(profile="mobile_low")
        th["bones"]["legged"]["max"] = 12
        _, markers, bl, _, _ = pipeline.prepare(kind="spider")
        with self.assertRaises(rigmod.RigError):
            rigmod.build({k: v["pos"] for k, v in markers.items()}, th, 1, bl)

    def test_leg_chains_hang_off_the_body_with_the_knee_as_a_joint(self):
        _, _, markers, r = _built("spider")
        self.assertLess(rigmod.rest_world_check(r), 1e-9)
        for chain in r.legs:
            js = [j for j in r.joints if j.chain == chain]
            self.assertEqual(r.joints[js[0].parent].chain, "spine", chain)
            self.assertLess(M.dist(js[0].pos, markers[f"mk_{chain}_root"]["pos"]), 1e-9)
            self.assertLess(M.dist(js[1].pos, markers[f"mk_{chain}_knee"]["pos"]), 1e-9)
            self.assertEqual([round(j.u, 9) for j in js], sorted(round(j.u, 9) for j in js))
            self.assertEqual(js[0].u, 0.0)

    def test_leg_bones_hinge_about_local_x(self):
        _, _, _, r = _built("spider")
        for chain, leg in r.legs.items():
            normal = M.normalize(M.cross(M.sub(leg["knee"], leg["root"]), M.sub(leg["tip"], leg["root"])))
            for j in (j for j in r.joints if j.chain == chain):
                x, y, z = (M.mat3_column(j.rot, i) for i in range(3))
                self.assertLess(abs(abs(M.dot(x, normal)) - 1.0), 1e-9, chain)   # X = leg-plane normal
                self.assertGreater(M.dot(z, leg["side"]), -1e-9, chain)          # Z toward the knee side

    def test_markers_of_every_test_creature_are_symmetric(self):
        for kind in LEGGED_KINDS:
            _, truth = creatures.make(kind)
            m = truth["markers"]
            for k, v in m.items():
                if k.startswith("mk_leg_L"):
                    mirror = m[k.replace("mk_leg_L", "mk_leg_R")]
                    self.assertLess(M.dist(v, (-mirror[0], mirror[1], mirror[2])), 1e-9, k)
            tips = [v for k, v in m.items() if k.endswith("_tip") and k.startswith("mk_leg_")]
            self.assertTrue(all(abs(t[2] - m["mk_ground"][2]) < 1e-9 for t in tips), kind)


class LegSkinTest(unittest.TestCase):
    def test_each_leg_only_moves_its_own_vertices(self):
        for kind in LEGGED_KINDS:
            th, mesh, _, r = _built(kind)
            w = skinmod.compute(mesh, r, th["skin"]["max_influences"], th["skin"]["min_weight"])
            leg_of = {i: j.chain for i, j in enumerate(r.joints) if j.chain in r.legs}
            per_leg = {c: 0 for c in r.legs}
            for js, ws in zip(w.joints, w.weights):
                legs = {leg_of[j] for j, x in zip(js, ws) if x > 0 and j in leg_of}
                self.assertLessEqual(len(legs), 1, kind)
                for c in legs:
                    per_leg[c] += 1
            self.assertTrue(all(n > 50 for n in per_leg.values()), (kind, per_leg))
            self.assertTrue(all(abs(sum(ws) - 1.0) < 1e-6 for ws in w.weights))

    def test_foot_vertices_follow_the_last_leg_bone(self):
        th, mesh, markers, r = _built("spider")
        w = skinmod.compute(mesh, r, 4, 0.01)
        for chain in r.legs:
            tip = markers[f"mk_{chain}_tip"]["pos"]
            last = max(i for i, j in enumerate(r.joints) if j.chain == chain)
            v = min(range(len(mesh.positions)), key=lambda i: M.dist(mesh.positions[i], tip))
            got = dict(zip(w.joints[v], w.weights[v])).get(last, 0.0)
            self.assertGreater(got, 0.9, chain)

    def test_spider_preview_passes_its_rig_checks(self):
        report = pipeline.run(os.path.join(tempfile.mkdtemp(), "spider.glb"), kind="spider")
        for name, c in report["rig_checks"].items():
            self.assertTrue(c["ok"], (name, c))
        self.assertEqual(report["rig_checks"]["unweighted_verts"]["value"], "0 vertices")


if __name__ == "__main__":
    unittest.main()
