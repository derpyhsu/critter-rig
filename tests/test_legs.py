"""v0.2 legged creatures (docs/spec-v0.2-legs.md §11).
L0: two-bone IK, the leg skeleton template and per-leg preview weights.
L1: gait, planted feet (baked IK) and the leg checks.
L2: finding the body and legs on a mesh.
L3: reach, leg_curl, free gait, leg_cross and the full legged preset set."""

import json
import math
import os
import random
import tempfile
import unittest

from critter_rig import legs as legsmod
from critter_rig import pipeline
from critter_rig.core import ik
from critter_rig.core import mathutil as M
from critter_rig.core.evaluate import evaluate
from critter_rig.core.ops import gait as gaitmod
from critter_rig.core.ops import leg_curl as curlmod
from critter_rig.geometry import analyze_legs
from critter_rig.geometry import creatures
from critter_rig.geometry import rig as rigmod
from critter_rig.geometry import skin as skinmod

LEGGED_KINDS = ("spider", "spider_long", "insect", "crab")
LEGGED_PRESETS = ["attack", "death", "hit", "idle", "run", "spawn", "turn_left", "turn_right", "walk"]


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


class StanceTest(unittest.TestCase):
    def test_straight_legs_stand_closer_in_and_bent_legs_stay(self):
        th, _, markers, rig = _built("spider")
        for chain, leg in rig.legs.items():
            span = M.dist(leg["root"], leg["stance"])
            length = M.dist(leg["root"], leg["knee"]) + M.dist(leg["knee"], leg["tip"])
            self.assertLessEqual(span, rigmod.STANCE_MAX * length + 1e-9)
            self.assertAlmostEqual(leg["stance"][2], leg["tip"][2], places=9)   # still on the ground
        pos = {k: v["pos"] for k, v in markers.items()}
        for chain in ("leg_L2", "leg_R2"):                  # a leg modelled straight
            r, t = pos[f"mk_{chain}_root"], pos[f"mk_{chain}_tip"]
            pos[f"mk_{chain}_knee"] = M.add(M.lerp(r, t, 0.4), (0.0, 0.0, 0.01))
        straight = rigmod.build(pos, th, 1, None)
        leg = straight.legs["leg_L2"]
        self.assertLess(M.dist(leg["root"], leg["stance"]), M.dist(leg["root"], leg["tip"]) - 0.05)
        self.assertTrue(any("nearly straight" in n for n in straight.notes))


class LegFrameTest(unittest.TestCase):
    """Rest and IK poses share one hinge per leg, so legs never twist."""

    def test_frames_share_the_hinge_and_are_rotations(self):
        rng = random.Random(3)
        for _ in range(200):
            root = tuple(rng.uniform(-1, 1) for _ in range(3))
            knee = M.add(root, tuple(rng.uniform(-1, 1) for _ in range(3)))
            tip = M.add(knee, tuple(rng.uniform(-1, 1) for _ in range(3)))
            up, low = ik.leg_frames(root, knee, tip, (0.0, 0.0, 1.0))
            for r in (up, low):
                c = [M.mat3_column(r, i) for i in range(3)]
                self.assertLess(abs(M.dot(M.cross(c[0], c[1]), c[2]) - 1.0), 1e-9)
            self.assertLess(M.dist(M.mat3_column(up, 0), M.mat3_column(low, 0)), 1e-9)
            self.assertLess(M.dist(M.mat3_column(up, 1), M.normalize(M.sub(knee, root))), 1e-9)

    def test_steep_thigh_does_not_twist(self):
        """A short thigh rising almost straight up to a high knee (the scanned
        spider): the leg used to flip 180 degrees about its length."""
        th, _, markers, _ = _built("spider")
        pos = {k: v["pos"] for k, v in markers.items()}
        for chain in ("leg_L1", "leg_R3"):
            root, tip = pos[f"mk_{chain}_root"], pos[f"mk_{chain}_tip"]
            pos[f"mk_{chain}_knee"] = M.add(root, (0.02 if chain[4] == "L" else -0.02, 0.0, 0.12))
        rig = rigmod.build(pos, th, 1, None)
        clip = _clip("w", [{"op": "gait", "cycles": 1}])
        ev = legsmod.plant(evaluate(clip, rig.skeleton), rig)
        for f in range(len(ev.frames)):
            for j in rig.joints:
                if j.chain.startswith("leg_") and not j.name.endswith("_00"):
                    q = M.euler_xyz_to_quat(*(math.radians(a) for a in ev.delta(f, j.name).rot))
                    twist = abs(math.degrees(2.0 * math.atan2(q[2], q[0])))
                    self.assertLess(min(twist, 360.0 - twist), 1.0, (j.name, f))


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

    def test_bone_count_follows_the_creature(self):
        """No cap by default: ten legs get the profile's three bones each, not
        a budget sized for eight."""
        _, _, _, r = _built("crab")
        self.assertEqual(len(r.legs), 10)
        self.assertTrue(all(len([j for j in r.joints if j.chain == c]) == 3 for c in r.legs))
        self.assertNotIn("legs cut to 2 bones each to fit the bone budget", r.notes)

    def test_max_bones_caps_legged_too(self):
        th = pipeline.load_thresholds(max_bones=27)
        self.assertEqual(th["bones"]["legged"]["max"], 27)

    def test_ten_legs_are_cut_to_two_bones_not_dropped(self):
        th = pipeline.load_thresholds()
        th["bones"]["legged"]["max"] = 27
        mesh, markers, bl, _, _ = pipeline.prepare(kind="crab")
        r = rigmod.build({k: v["pos"] for k, v in markers.items()}, th, 1, bl)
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



def _clip(name, tracks, frames=32, loop=True):
    return {"name": name, "fps": 30, "frames": frames, "loop": loop, "tracks": tracks}


def _run(kind, clips, profile=None, tweak=None):
    """Run the pipeline on clips (dicts) written to a temp folder."""
    d = tempfile.mkdtemp()
    for c in clips:
        with open(os.path.join(d, c["name"] + ".json"), "w", encoding="utf-8") as f:
            json.dump(c, f)
    th = pipeline.load_thresholds(profile=profile)
    if tweak:
        tweak(th)
    r = pipeline.run(os.path.join(d, kind + ".glb"), kind=kind, clip_paths=[d], th=th)
    return r, {c["name"]: c for c in r["clips"]}


class GaitTest(unittest.TestCase):
    def setUp(self):
        _, _, _, self.rig = _built("spider")

    def test_feet_close_their_loop(self):
        for pattern in gait_patterns():
            ev = evaluate(_clip("w", [{"op": "gait", "cycles": 2, "pattern": pattern}]), self.rig.skeleton)
            for chain in self.rig.legs:
                self.assertLess(M.dist(ev.feet[0][chain], ev.feet[-1][chain]), 1e-9, (pattern, chain))

    def test_tetrapod_groups_never_lift_together(self):
        ev = evaluate(_clip("w", [{"op": "gait", "cycles": 1, "duty": 0.6}]), self.rig.skeleton)
        a = set(self.rig.skeleton.leg_chains("group_A"))
        for f, feet in enumerate(ev.feet):
            up = {c for c, off in feet.items() if off[2] > 1e-9}
            self.assertFalse(up & a and up - a, f)
        self.assertEqual(a, {"leg_L1", "leg_R2", "leg_L3", "leg_R4"})

    def test_planted_foot_slides_back_under_a_forward_walk(self):
        ev = evaluate(_clip("w", [{"op": "gait", "cycles": 1, "stride": 0.3, "duty": 0.6}]), self.rig.skeleton)
        ys = [ev.feet[f]["leg_L1"][1] for f in range(0, 19)]        # L1 is on the ground for 60%
        self.assertTrue(all(b > a for a, b in zip(ys, ys[1:])))     # toward +Y: the tail
        shift = gaitmod.step_center(self.rig.skeleton, "leg_L1", (0.0, -1.0, 0.0), 0.3)
        self.assertAlmostEqual(ys[0], -(0.15 + shift), places=9)    # starts half a stride ahead

    def test_steps_stay_within_reach(self):
        for chain in self.rig.legs:
            root, far, folded = self.rig.skeleton.reach[chain]
            foot = self.rig.skeleton.feet[chain]
            shift = gaitmod.step_center(self.rig.skeleton, chain, (0.0, -1.0, 0.0), 0.3)
            for along in (0.5, -0.5):
                p = M.add(foot, (0.0, -(along * 0.3 + shift), 0.0))
                d = M.dist(p, root)
                self.assertLessEqual(d, gaitmod.REACH_SAFETY * far + 1e-9, chain)
                self.assertGreaterEqual(d, gaitmod.FOLD_SAFETY * folded - 1e-9, chain)

    def test_step_shape(self):
        self.assertEqual(gaitmod.step(0.0, 0.6), (0.5, 0.0))
        along, h = gaitmod.step(0.8, 0.6)
        self.assertAlmostEqual(along, 0.0, places=9)
        self.assertAlmostEqual(h, 1.0, places=9)


class GaitWindowTest(unittest.TestCase):
    """gait 'at': walk in part of a clip ("jump back, then run")."""

    def setUp(self):
        _, _, _, self.rig = _built("spider")

    def test_feet_rest_outside_the_window_and_ease_in(self):
        clip = _clip("w", [{"op": "gait", "cycles": 2, "at": [20, 60]}], 80, loop=False)
        ev = evaluate(clip, self.rig.skeleton)
        for chain in self.rig.legs:
            for f in list(range(0, 21)) + list(range(60, 81)):
                self.assertLess(M.norm(ev.feet[f].get(chain, (0.0, 0.0, 0.0))), 1e-9, (chain, f))
            # no jump into mid-stride: the first frames move little
            self.assertLess(M.norm(ev.feet[21][chain]), 0.02, chain)
        moving = max(M.norm(ev.feet[40][c]) for c in self.rig.legs)
        self.assertGreater(moving, 0.05)

    def test_free_root_stops_where_the_walk_took_it(self):
        clip = _clip("w", [{"op": "gait", "cycles": 2, "stride": 0.25, "duty": 0.5, "bob": 0,
                            "at": [10, 50]}], 70, loop=False)
        clip["root_policy"] = "free"
        ev = evaluate(clip, self.rig.skeleton)
        self.assertEqual(ev.delta(5, "root").loc, [0.0, 0.0, 0.0])
        self.assertAlmostEqual(ev.delta(70, "root").loc[1], -2 * 0.25 / 0.5, places=9)

    def test_flinch_then_run_passes_on_every_test_creature(self):
        clip = _clip("flee", [
            {"op": "translate", "dir": "back", "amount": 0.05, "curve": "ease_out", "at": [0, 5],
             "return": True, "return_at": [10, 18]},
            {"op": "gait", "cycles": 2, "duty": 0.5, "at": [18, 60]}], 60, loop=False)
        for kind in LEGGED_KINDS:
            r, by = _run(kind, [clip])
            self.assertTrue(r["ok"], (kind, _bad(r, by)))
            self.assertEqual(by["flee"]["travel"]["frames"], [18, 60])

    def test_loop_clips_walk_the_whole_clip(self):
        from critter_rig.core import clip as clipmod
        errs = clipmod.validate(_clip("w", [{"op": "gait", "cycles": 1, "at": [8, 32]}]))
        self.assertTrue(any("whole clip" in e for e in errs), errs)


class ReachUnitsTest(unittest.TestCase):
    def test_leg_units_scale_by_each_legs_length(self):
        _, _, _, rig = _built("spider_long")
        sk = rig.skeleton
        clip = _clip("r", [{"op": "reach", "target": "legs", "offset": [0, 0, 0.5], "units": "leg",
                            "at": [0, 5]}], 20, loop=False)
        ev = evaluate(clip, sk)
        for chain in sk.leg_chains("legs"):
            self.assertAlmostEqual(ev.limbs[5][chain][2], 0.5 * sk.reach[chain][1], places=9)


def gait_patterns():
    return gaitmod.PATTERNS


class PlantedFeetTest(unittest.TestCase):
    def test_presets_pass_every_check_on_every_test_creature(self):
        for kind in LEGGED_KINDS:
            for profile in ("mobile_low", "mobile", "hero"):
                if kind == "crab" and profile == "mobile_low":
                    continue                       # 10 legs do not fit in 18 bones, by design
                th = pipeline.load_thresholds(profile=profile)
                r = pipeline.run(os.path.join(tempfile.mkdtemp(), kind + ".glb"), kind=kind, th=th)
                self.assertTrue(r["ok"], (kind, profile, [(c["name"], k, v["value"])
                                for c in r["clips"] for k, v in c["checks"].items() if not v["ok"]]))
                self.assertEqual(sorted(c["name"] for c in r["clips"]), LEGGED_PRESETS)

    def test_legged_examples_pass_on_every_test_creature(self):
        d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "legged")
        for kind in LEGGED_KINDS:
            r = pipeline.run(os.path.join(tempfile.mkdtemp(), kind + ".glb"), kind=kind, clip_paths=[d])
            self.assertTrue(r["ok"], (kind, [(c["name"], k, v["value"]) for c in r["clips"]
                                             for k, v in c["checks"].items() if not v["ok"]]))

    def test_feet_stay_put_while_the_body_moves(self):
        _, _, _, rig = _built("spider")
        clip = _clip("bob", [{"op": "body_bob", "height": 0.1, "sway_deg": 8, "pitch_deg": 5, "cycles": 1}], 40)
        ev = legsmod.plant(evaluate(clip, rig.skeleton), rig)
        for chain, frames in ev.legs.items():
            for r in frames:
                self.assertLess(M.dist(r["tip"], rig.legs[chain]["stance"]), 1e-9, chain)
                self.assertTrue(r["reached"])

    def test_turning_and_other_patterns_pass(self):
        clips = [_clip("turn_left", [{"op": "gait", "cycles": 1, "direction": "turn_left", "turn_deg": 30}]),
                 _clip("back", [{"op": "gait", "cycles": 1, "direction": "back", "stride": 0.2}]),
                 _clip("crawl", [{"op": "gait", "cycles": 1, "pattern": "metachronal", "duty": 0.8}], 48)]
        r, by = _run("spider", clips)
        self.assertTrue(r["ok"], [(n, k, v["value"]) for n, c in by.items()
                                  for k, v in c["checks"].items() if not v["ok"]])

    def test_too_long_a_stride_is_shortened_and_reported(self):
        r, by = _run("spider", [_clip("leap", [{"op": "gait", "cycles": 1, "stride": 1.5}])])
        self.assertTrue(by["leap"]["checks"]["leg_reach"]["ok"])
        self.assertIn("stride_fitted", by["leap"]["travel"])
        self.assertLess(by["leap"]["travel"]["bl_per_s"], 1.5 / 0.65 * 30 / 32)

    def test_coarse_keys_are_caught_by_foot_slip(self):
        def coarse(th):
            th["legs"]["key_tolerance_deg"] = 2.0
            th["keys"]["reduce_tolerance_deg"] = 2.0
        _, by = _run("spider", [_clip("walk", [{"op": "gait", "cycles": 1}])], tweak=coarse)
        c = by["walk"]["checks"]
        self.assertFalse(c["foot_slip"]["ok"] and c["ground_penetration"]["ok"], c)

    def test_baking_is_deterministic(self):
        _, _, _, rig = _built("spider")
        clip = _clip("w", [{"op": "gait", "cycles": 1}])
        a = legsmod.plant(evaluate(clip, rig.skeleton), rig).digest()
        b = legsmod.plant(evaluate(clip, rig.skeleton), rig).digest()
        self.assertEqual(a, b)



def _bad(r, by):
    return [(n, k, v["value"]) for n, c in by.items() for k, v in c["checks"].items() if not v["ok"]]


def _body_xf(ev, rig, f, chain):
    """(rotation, origin) of a leg's parent bone at frame f, creature space."""
    from critter_rig import pose
    local, placed = pose._solve(ev, rig)[f]
    t, q, s = local[0]
    r_root = M.quat_to_mat3(q)
    p = rig.joints[[i for i, j in enumerate(rig.joints) if j.chain == chain][0]].parent
    _, r, head = placed[p]
    return M.mat3_mul(r_root, r), M.add(t, M.mat3_vec(r_root, head)), p


class ReachAndCurlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, _, _, cls.rig = _built("spider")

    def test_reach_puts_the_foot_at_the_offset_and_mirrors_x(self):
        rig = self.rig
        clip = _clip("r", [{"op": "reach", "target": "legs_front", "offset": [0.05, -0.1, 0.2],
                            "at": [0, 10]}], 12, loop=False)
        ev = legsmod.plant(evaluate(clip, rig.skeleton), rig)
        bl = rig.body_length
        for chain, sx in (("leg_L1", 1.0), ("leg_R1", -1.0)):
            want = M.add(rig.legs[chain]["stance"], M.scale((0.05 * sx, -0.1, 0.2), bl))
            r = ev.legs[chain][12]
            self.assertLess(M.dist(r["tip"], want) / bl, 1e-6, chain)
            self.assertFalse(r["planted"])
        for r in ev.legs["leg_L2"]:          # the other legs stay put
            self.assertLess(M.dist(r["tip"], rig.legs["leg_L2"]["stance"]), 1e-9)

    def test_raised_foot_rides_with_the_body_unless_follow_is_0(self):
        rig = self.rig
        bl = rig.body_length
        for follow in (1, 0):
            clip = _clip("r", [{"op": "reach", "target": "leg_L1", "offset": [0, -0.05, 0.2],
                                "follow": follow, "at": [0, 4]},
                               {"op": "translate", "dir": "up", "amount": 0.1, "at": [6, 10]}],
                         12, loop=False)
            ev = legsmod.plant(evaluate(clip, rig.skeleton), rig)
            lift = (ev.legs["leg_L1"][12]["tip"][2] - ev.legs["leg_L1"][4]["tip"][2]) / bl
            self.assertAlmostEqual(lift, 0.1 * follow, places=6)

    def test_single_leg_target_and_missing_leg(self):
        sk = self.rig.skeleton
        self.assertEqual(sk.leg_chains("leg_R3"), ["leg_R3"])
        self.assertEqual(sk.leg_chains("leg_L5"), [])
        self.assertEqual(sk.leg_chains("legs_fore"), ["leg_L1", "leg_L2", "leg_R1", "leg_R2"])
        self.assertEqual(sk.leg_chains("legs_hind"), ["leg_L3", "leg_L4", "leg_R3", "leg_R4"])
        clip = _clip("r", [{"op": "reach", "target": "leg_L5", "offset": [0, 0, 0.1]}], 8, loop=False)
        ev = evaluate(clip, sk)
        self.assertEqual([t for _, _, t in ev.skipped], ["leg_L5"])

    def test_tucked_feet_stay_reachable_and_off_the_ground(self):
        for kind in LEGGED_KINDS:
            _, _, _, rig = _built(kind)
            sk = rig.skeleton
            ground = min(f[2] for f in sk.feet.values())
            for chain in sorted(sk.reach):
                root, length, folded = sk.reach[chain]
                last = None
                for i in range(11):
                    c = M.add(sk.feet[chain], curlmod.tucked(sk, chain, i / 10))
                    d = M.dist(c, root)
                    self.assertGreaterEqual(d, gaitmod.FOLD_SAFETY * folded - 1e-9, (kind, chain, i))
                    self.assertLessEqual(d, length + 1e-9, (kind, chain, i))
                    self.assertGreaterEqual(c[2], ground - 1e-9, (kind, chain, i))
                    if last is not None:
                        self.assertLessEqual(d, last + 1e-9)       # only ever closer
                    last = d

    def test_spread_0_folds_feet_along_the_body(self):
        sk = self.rig.skeleton
        for chain in ("leg_L2", "leg_R3"):
            root = sk.reach[chain][0]
            flat = M.add(sk.feet[chain], curlmod.tucked(sk, chain, 1.0, spread=0.0))
            wide = M.add(sk.feet[chain], curlmod.tucked(sk, chain, 1.0))
            self.assertLess(abs(flat[0] - root[0]), 1e-9)
            self.assertGreater(abs(wide[0]), abs(flat[0]))

    def test_curled_legs_roll_over_with_the_body(self):
        rig = self.rig
        clip = _clip("d", [{"op": "leg_curl", "at": [0, 8]},
                           {"op": "translate", "dir": "up", "amount": 0.3, "at": [8, 12]},
                           {"op": "roll", "angle": 180, "at": [12, 30]}], 30, loop=False)
        ev = legsmod.plant(evaluate(clip, rig.skeleton), rig)
        for chain in ("leg_L1", "leg_R4"):
            seen = []
            for f in (8, 20, 30):
                r, o, _ = _body_xf(ev, rig, f, chain)
                seen.append(M.mat3_vec(M.mat3_transpose(r), M.sub(ev.legs[chain][f]["tip"], o)))
            for v in seen[1:]:
                self.assertLess(M.dist(v, seen[0]) / rig.body_length, 1e-6, chain)
            self.assertTrue(all(x["reached"] for x in ev.legs[chain]))
        # upside down at the end: the folded feet point up
        self.assertGreater(ev.legs["leg_L1"][30]["tip"][2], 0.0)

    def test_knees_through_the_floor_are_caught_and_knee_turn_fixes_them(self):
        """On its back with the knees still on their rest side, the knees go
        through the floor while the feet stay above it."""
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "presets", "legged", "death.json"), encoding="utf-8") as f:
            death = json.load(f)
        plain = dict(death, name="no_turn", tracks=[t for t in death["tracks"] if t["op"] != "knee_turn"])
        # airborne: settle only lifts the body out of the floor, so the knees stay in it
        loose = dict(plain, name="no_turn_air", airborne=True)
        _, by = _run("spider", [death, plain, loose])
        self.assertTrue(by["death"]["checks"]["ground_penetration"]["ok"])
        self.assertFalse(by["no_turn_air"]["checks"]["ground_penetration"]["ok"])
        # resting: settle stands it on its knees instead of letting them sink
        self.assertTrue(by["no_turn"]["checks"]["ground_penetration"]["ok"])
        self.assertGreater(by["no_turn"].get("settled_bl", 0.0), 0.0)

    def test_tangled_legs_are_caught(self):
        a = self.rig.legs["leg_L1"]["stance"]
        b = self.rig.legs["leg_L2"]["stance"]
        off = list(M.scale(M.sub(b, a), 1.0 / self.rig.body_length))
        off[2] += 0.01
        _, by = _run("spider", [_clip("tangle", [{"op": "reach", "target": "leg_L1", "offset": off,
                                                   "follow": 0, "at": [0, 8]}], 10, loop=False)])
        self.assertFalse(by["tangle"]["checks"]["leg_cross"]["ok"])


class FreeGaitTest(unittest.TestCase):
    def test_free_walk_and_turn_keep_planted_feet_still_in_the_world(self):
        clips = [_clip("walk_free", [{"op": "gait", "cycles": 2, "stride": 0.25, "duty": 0.65}], 48),
                 _clip("turn_free", [{"op": "gait", "cycles": 1, "direction": "turn_right",
                                      "turn_deg": 40}], 32)]
        for c in clips:
            c["root_policy"] = "free"
        r, by = _run("spider", clips)
        self.assertTrue(r["ok"], _bad(r, by))
        self.assertIn("free", by["walk_free"]["checks"]["root_policy"]["value"])

    def test_root_travels_stride_over_duty_per_cycle(self):
        _, _, _, rig = _built("spider")
        clip = _clip("w", [{"op": "gait", "cycles": 2, "stride": 0.25, "duty": 0.5, "bob": 0}], 40)
        clip["root_policy"] = "free"
        ev = evaluate(clip, rig.skeleton)
        self.assertAlmostEqual(ev.delta(40, "root").loc[1], -2 * 0.25 / 0.5, places=9)
        clip["root_policy"] = "in_place"
        self.assertEqual(evaluate(clip, rig.skeleton).delta(40, "root").loc, [0.0, 0.0, 0.0])

    def test_in_place_clips_report_how_fast_to_move_the_object(self):
        _, by = _run("spider", [_clip("walk", [{"op": "gait", "cycles": 2, "stride": 0.3, "duty": 0.6}], 30),
                                _clip("turn", [{"op": "gait", "cycles": 1, "direction": "turn_left",
                                                "turn_deg": 45}], 30)])
        self.assertAlmostEqual(by["walk"]["travel"]["bl_per_s"], 0.3 / 0.6 * 2, places=4)
        self.assertAlmostEqual(by["turn"]["travel"]["deg_per_s"], 45.0, places=3)


# Detection tolerances in BL (spec-v0.2-legs §11, L2). A leg's root is where
# it is hinged inside the body, which the surface does not show exactly.
TOL = {"root": 0.12, "knee": 0.04, "tip": 0.02, "body": 0.04}


class LegDetectionTest(unittest.TestCase):
    def errors(self, an, truth, scale=1.0):
        out = {}
        for k, t in truth["markers"].items():
            if k in ("mk_up", "mk_ground") or k not in an.markers:
                continue
            part = k.rsplit("_", 1)[1] if k.startswith("mk_leg_") else "body"
            e = M.dist(an.markers[k]["pos"], M.scale(t, scale)) / scale
            out[part] = max(out.get(part, 0.0), e)
        return out

    def test_every_test_creature_is_found_within_tolerance(self):
        for kind in LEGGED_KINDS:
            mesh, truth = creatures.make(kind)
            an = analyze_legs.analyze(mesh)
            self.assertIsNotNone(an, kind)
            want = {k for k in truth["markers"] if k.startswith("mk_leg_")}
            # hip / ankle are optional bend markers on curved legs
            found = {k for k in an.markers if k.startswith("mk_leg_") and not k.endswith(("_hip", "_ankle"))}
            self.assertEqual(found, want, kind)
            for part, e in self.errors(an, truth).items():
                self.assertLess(e, TOL[part], (kind, part, e))
            low = [k for k, v in an.markers.items() if v["confidence"] < 0.7]
            self.assertEqual(low, [], kind)

    def test_turned_moved_and_scaled(self):
        mesh, truth = creatures.make("spider")
        rot = M.rot_z(2.3)
        an = analyze_legs.analyze(mesh.transformed(rot, (4.0, -1.5, 0.7), 3.0))
        self.assertIsNotNone(an)
        self.assertAlmostEqual(an.body_length / 3.0, 1.0, delta=0.08)
        for part, e in self.errors(an, truth, 3.0).items():
            self.assertLess(e, TOL[part], (part, e))

    def test_stray_parts_are_dropped(self):
        """Scans ship with a colour card or scale bar beside the animal."""
        from critter_rig.geometry import cleanup
        from critter_rig.geometry.mesh import Mesh
        mesh, _ = creatures.make("spider")
        bld = creatures._Builder()
        creatures._tube(bld, [(1.6, 0.0, -0.2), (1.6, 0.3, -0.2)], [0.1, 0.1])
        n = len(mesh.positions)
        both = Mesh(mesh.positions + bld.positions,
                    mesh.triangles + [tuple(i + n for i in t) for t in bld.triangles])
        kept, note = cleanup.main_part(both)
        self.assertEqual(len(kept.triangles), len(mesh.triangles))
        self.assertIn("dropped 1", note)
        same, none = cleanup.main_part(mesh)          # nothing to drop: untouched
        self.assertIs(same, mesh)
        self.assertIsNone(none)

    def test_body_wider_than_long_keeps_its_head(self):
        """A crab is wider than long: the head-tail axis is where the legs
        mirror, not the longest direction of the body."""
        mesh, _ = creatures.make("spider")
        an = analyze_legs.analyze(mesh.transformed(((1.0, 0, 0), (0, 0.3, 0), (0, 0, 1.0))))
        self.assertIsNotNone(an)
        self.assertGreater(abs(an.frame["y"][1]), 0.99)
        self.assertEqual(sum(1 for k in an.markers if k.endswith("_root")), 8)

    def test_whip_at_the_end_is_not_a_leg(self):
        """A whip scorpion's whip grows from the end of the body on its
        midline and curls off it: not a leg. Paired parts at the front
        (feelers) and parts along the sides stay legs."""
        body = [(0.0, y / 10.0, 0.0) for y in range(-5, 6)] + [(0.2, 0.0, 0.0), (-0.2, 0.0, 0.0)]
        U = (0.0, 0.0, 1.0)

        def part(root, tip):
            return {"line": [root, tip], "length": M.dist(root, tip)}
        legs = [part((s * 0.2, y, 0.0), (s * 1.0, y, -0.2)) for s in (1, -1) for y in (-0.2, 0.0, 0.2)]
        feelers = [part((s * 0.08, -0.48, 0.0), (s * 0.5, -1.5, 0.0)) for s in (1, -1)]
        whip = part((0.02, 0.5, 0.0), (0.6, 1.6, 0.5))
        kept, n = analyze_legs._end_parts(legs + feelers + [whip], body, (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), U)
        self.assertEqual(n, 1)
        self.assertNotIn(whip, kept)
        self.assertEqual(len(kept), 8)
        # never below six legs
        kept, n = analyze_legs._end_parts(legs[:5] + [whip], body, (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), U)
        self.assertEqual(n, 0)

    def test_single_spine_creatures_are_not_legged(self):
        for kind in ("fish", "fish_nodorsal", "eel", "snake", "worm"):
            mesh, _ = creatures.make(kind)
            self.assertIsNone(analyze_legs.analyze(mesh), kind)

    def test_body_choice(self):
        mesh, _ = creatures.make("fish")
        with self.assertRaises(ValueError):
            pipeline.analyze_model(mesh, "legged")
        self.assertIsNotNone(pipeline.analyze_model(mesh, "auto"))
        spider, _ = creatures.make("spider")
        an = pipeline.analyze_model(spider, "fish")
        self.assertFalse(any(k.startswith("mk_leg_") for k in an.markers))


if __name__ == "__main__":
    unittest.main()


def _measured(kind, clip, settle):
    """Evaluate, plant, optionally settle, and measure from the full channels."""
    from critter_rig import pose
    _, mesh, markers, rig = _built(kind)
    th = pipeline.load_thresholds()
    weights = skinmod.compute(mesh, rig, 4, 0.01)
    body = legsmod.body_samples(mesh, weights, rig)
    ev = legsmod.plant(evaluate(clip, rig.skeleton), rig)
    if settle:
        legsmod.settle(ev, rig, body)
    legsmod.measure_exported(ev, rig, pose.channels(ev, rig))
    return ev, rig, th, body


class GroundContactTest(unittest.TestCase):
    """Settling on the ground, and the checks behind it (spec-v0.2-legs §7.4, §8)."""

    LIFT = [{"op": "leg_curl", "at": [0, 6]},
            {"op": "translate", "dir": "up", "amount": 0.4, "at": [6, 10]}]

    def test_body_samples_skip_the_legs(self):
        _, mesh, _, rig = _built("spider")
        weights = skinmod.compute(mesh, rig, 4, 0.01)
        body = legsmod.body_samples(mesh, weights, rig)
        self.assertTrue(0 < len(body) <= legsmod.BODY_SAMPLES)
        legs = {i for i, j in enumerate(rig.joints) if j.chain in rig.legs}
        for _, binds in body:
            top = max(binds, key=lambda b: b[1])
            self.assertNotIn(top[0], legs)

    def test_floating_with_nothing_underneath_is_caught(self):
        ev, rig, th, body = _measured("spider", _clip("float", self.LIFT, 30, loop=False), settle=False)
        self.assertFalse(legsmod.airborne(ev, rig, th, body)["ok"])

    def test_settle_puts_it_back_on_the_ground(self):
        ev, rig, th, body = _measured("spider", _clip("float", self.LIFT, 30, loop=False), settle=True)
        self.assertTrue(legsmod.airborne(ev, rig, th, body)["ok"])
        self.assertTrue(legsmod.body_ground(ev, rig, th, body)["ok"])
        self.assertTrue(legsmod.ground_penetration(ev, rig, th)["ok"])

    def test_jumps_may_leave_the_ground(self):
        clip = dict(_clip("jump", self.LIFT, 30, loop=False), airborne=True)
        ev, rig, th, body = _measured("spider", clip, settle=True)
        self.assertTrue(legsmod.airborne(ev, rig, th, body)["ok"])
        self.assertGreater(ev.legs["leg_L1"][20]["tip"][2] - rig.ground_z, 0.1 * rig.body_length)

    def test_body_through_the_floor_is_caught_and_settle_lifts_it(self):
        sink = _clip("sink", [{"op": "leg_curl", "at": [0, 6]},
                              {"op": "translate", "dir": "down", "amount": 0.4, "at": [6, 10]}], 30, loop=False)
        ev, rig, th, body = _measured("spider", sink, settle=False)
        self.assertFalse(legsmod.body_ground(ev, rig, th, body)["ok"])
        ev, rig, th, body = _measured("spider", sink, settle=True)
        self.assertTrue(legsmod.body_ground(ev, rig, th, body)["ok"])

    def test_planted_clips_are_left_alone(self):
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "presets", "legged", "walk.json"), encoding="utf-8") as f:
            walk = json.load(f)
        _, by = _run("spider", [walk])
        self.assertNotIn("settled_bl", by["walk"])

    def test_knee_folded_flat_is_caught(self):
        class Ev:
            legs = {"leg_L1": [{"root": (0.0, 0.0, 1.0), "knee": (1.0, 0.0, 1.0), "tip": (0.1, 0.0, 1.05)}]}
        th = pipeline.load_thresholds()
        r = legsmod.knee_angle(Ev(), None, th)
        self.assertFalse(r["ok"])
        Ev.legs["leg_L1"][0]["tip"] = (1.0, 0.0, 0.0)
        self.assertTrue(legsmod.knee_angle(Ev(), None, th)["ok"])


class LegBendTest(unittest.TestCase):
    """Bones follow a curved leg (spec-v0.2-legs §6.1)."""

    def test_bend_point_is_where_the_piece_bows(self):
        pts = [(0.0, float(i), 4.0 * (i / 10) * (1 - i / 10)) for i in range(11)]
        b = analyze_legs._bend(pts, 0.3, 0.85, 1.0)
        self.assertIsNotNone(b)
        self.assertAlmostEqual(b[1], 5.0, delta=1.01)
        straight = [(0.0, float(i), 0.0) for i in range(11)]
        self.assertIsNone(analyze_legs._bend(straight, 0.3, 0.85, 1.0))

    def test_bent_bones_follow_the_markers_and_ik_keeps_them_rigid(self):
        th = pipeline.load_thresholds()
        mesh, markers, bl, _, _ = pipeline.prepare(kind="spider")
        mk = {k: v["pos"] for k, v in markers.items()}
        root, knee, tip = (mk[f"mk_leg_L1_{p}"] for p in ("root", "knee", "tip"))
        ankle = M.add(M.lerp(knee, tip, 0.6), (0.0, 0.0, 0.05 * bl))
        mk["mk_leg_L1_ankle"] = ankle
        r = rigmod.build(mk, th, 1, bl)
        idx = [i for i, j in enumerate(r.joints) if j.chain == "leg_L1"]
        self.assertLess(M.dist(r.joints[idx[2]].pos, ankle), 1e-9)
        # the last bone points at the tip
        y = M.mat3_column(r.joints[idx[2]].rot, 1)
        self.assertGreater(M.dot(y, M.normalize(M.sub(tip, ankle))), 0.999999)
        # a body move with planted feet: the foot stays on its foothold
        clip = _clip("bob", [{"op": "body_bob", "height": 0.05, "cycles": 1}], 30)
        ev = legsmod.plant(evaluate(clip, r.skeleton), r)
        for row in ev.legs["leg_L1"]:
            self.assertLess(M.dist(row["tip"], row["target"]) / bl, 1e-6)


class RaisedLimbTest(unittest.TestCase):
    """Limbs held off the ground (claws) ride with the body (spec-v0.2-legs §6.3)."""

    def _rig(self):
        th = pipeline.load_thresholds()
        _, markers, bl, _, _ = pipeline.prepare(kind="spider")
        mk = {k: v["pos"] for k, v in markers.items()}
        # lift leg_L1's foot well off the ground: a claw held up
        r, k, t = (mk[f"mk_leg_L1_{p}"] for p in ("root", "knee", "tip"))
        g = mk["mk_ground"][2]
        mk["mk_leg_L1_tip"] = (t[0], t[1], g + 0.7 * bl)
        mk["mk_leg_L1_knee"] = (k[0], k[1], g + 0.9 * bl)
        mk.pop("mk_leg_L1_ankle", None)
        mk.pop("mk_leg_L1_hip", None)
        return rigmod.build(mk, th, 1, bl), bl

    def test_raised_legs_are_found(self):
        rig, _ = self._rig()
        self.assertEqual(rig.skeleton.raised, {"leg_L1"})
        self.assertTrue(any("ride with the body" in n for n in rig.notes))

    def test_a_lifted_walking_leg_still_walks(self):
        """Only the front pair is held up for good: a crab's first walking
        legs, held out level in the scan, still walk."""
        th = pipeline.load_thresholds()
        mesh, markers, bl, _, _ = pipeline.prepare(kind="spider")
        mk = {k: v["pos"] for k, v in markers.items()}
        for part in ("knee", "tip"):
            p = mk[f"mk_leg_L3_{part}"]
            mk[f"mk_leg_L3_{part}"] = (p[0], p[1], p[2] + 0.6 * bl)
        rig = rigmod.build(mk, th, 1, bl)
        self.assertNotIn("leg_L3", rig.skeleton.raised)

    def test_a_held_marker_holds_a_low_limb(self):
        """A thick limb the analysis took out of the body (a whip scorpion's
        pedipalp) rests low but is held, not walked on; settle keeps it out
        of the floor."""
        th = pipeline.load_thresholds()
        mesh, markers, bl, _, _ = pipeline.prepare(kind="spider")
        mk = {k: v["pos"] for k, v in markers.items()}
        mk["mk_leg_R1_held"] = mk["mk_leg_R1_tip"]
        rig = rigmod.build(mk, th, 1, bl)
        self.assertEqual(rig.skeleton.raised, {"leg_R1"})
        weights = skinmod.compute(mesh, rig, 4, 0.01)
        body = legsmod.body_samples(mesh, weights, rig)
        clip = _clip("bob", [{"op": "body_bob", "height": 0.05, "cycles": 1}], 32)
        ev = legsmod.plant(evaluate(clip, rig.skeleton), rig)
        legsmod.settle(ev, rig, body)
        low = min(min(r["tip"][2], r["knee"][2]) for r in ev.legs["leg_R1"])
        self.assertGreater(low, rig.ground_z - 0.002 * bl)

    def test_raised_legs_take_no_steps_and_follow_the_body(self):
        rig, bl = self._rig()
        clip = _clip("w", [{"op": "gait", "cycles": 1},
                           {"op": "translate", "dir": "up", "amount": 0.05, "at": [0, 16]}], 32, loop=False)
        ev = evaluate(clip, rig.skeleton)
        self.assertTrue(all("leg_L1" not in f for f in ev.feet))
        self.assertTrue(any("leg_R1" in f for f in ev.feet))
        ev = legsmod.plant(ev, rig)
        self.assertFalse(any(r["planted"] for r in ev.legs["leg_L1"]))
        # carried: the claw tip rises with the body
        self.assertGreater(ev.legs["leg_L1"][16]["tip"][2] - ev.legs["leg_L1"][0]["tip"][2], 0.03 * bl)


class FlatFootTest(unittest.TestCase):
    """A foot that lies flat is placed at the ankle and stays level (spec-v0.2-legs §6.4)."""

    def test_flat_foot_is_planted_and_stays_level(self):
        th = pipeline.load_thresholds()
        _, markers, bl, _, _ = pipeline.prepare(kind="spider")
        mk = {k: v["pos"] for k, v in markers.items()}
        g = mk["mk_ground"][2]
        r, k, t = (mk[f"mk_leg_L2_{p}"] for p in ("root", "knee", "tip"))
        # ankle on the ground 70% of the way out, foot lying flat to the tip
        a = M.lerp(k, t, 0.7)
        mk["mk_leg_L2_ankle"] = (a[0], a[1], g + 0.005 * bl)
        mk["mk_leg_L2_tip"] = (t[0], t[1], g)
        rig = rigmod.build(mk, th, 1, bl)
        self.assertTrue(rig.legs["leg_L2"].get("flat"))
        clip = _clip("bob", [{"op": "body_bob", "height": 0.05, "cycles": 1},
                             {"op": "rotate", "target": "root", "axis": "yaw", "angle": 10,
                              "at": [0, 14], "return": True, "return_at": [16, 30]}], 30, loop=False)
        ev = legsmod.plant(evaluate(clip, rig.skeleton), rig)
        for row in ev.legs["leg_L2"]:
            self.assertLess(M.dist(row["tip"], row["target"]) / bl, 1e-6)


class BodySegmentTest(unittest.TestCase):
    """Legged bodies with room in the budget get a bone per segment (spec-v0.2-legs §6.5)."""

    def test_insect_body_split_at_its_joints(self):
        th = pipeline.load_thresholds()
        _, markers, bl, _, _ = pipeline.prepare(kind="insect")
        mk = {k: v["pos"] for k, v in markers.items()}
        line, _ = rigmod.centerline(mk)
        want = [0.15, 0.45, 0.8]
        for k, u in enumerate([0.8, 0.45, 0.15], start=1):
            mk[f"mk_body_split_{k}"] = rigmod.point_at(line, u)
        rig = rigmod.build(mk, th, 1, bl)
        su = [b.u for b in rig.skeleton.chains["spine"]]
        self.assertEqual(len(su), 4)
        for a, b in zip(su[1:], want):
            self.assertAlmostEqual(a, b, delta=0.01)
        # every leg hangs off the body segment it sits on
        for chain, leg in rig.legs.items():
            j = next(j for j in rig.joints if j.chain == chain)
            f, _ = rigmod.project(line, leg["root"])
            parent_u = rig.joints[j.parent].u
            self.assertLessEqual(parent_u, f + 1e-9)

    def test_spiders_keep_two_body_bones(self):
        th = pipeline.load_thresholds()
        _, markers, bl, _, _ = pipeline.prepare(kind="spider")
        mk = {k: v["pos"] for k, v in markers.items()}
        line, _ = rigmod.centerline(mk)
        mk["mk_body_split_1"] = rigmod.point_at(line, 0.7)
        rig = rigmod.build(mk, th, 1, bl)
        self.assertEqual([round(b.u, 6) for b in rig.skeleton.chains["spine"]], [0.0, 0.5])


class LookTest(unittest.TestCase):
    """look turns the head about the neck; the body behind stays still."""

    def test_head_turns_body_stays(self):
        th = pipeline.load_thresholds()
        _, markers, bl, _, _ = pipeline.prepare(kind="insect")
        mk = {k: v["pos"] for k, v in markers.items()}
        line, _ = rigmod.centerline(mk)
        for k, u in enumerate([0.8, 0.45, 0.15], start=1):
            mk[f"mk_body_split_{k}"] = rigmod.point_at(line, u)
        rig = rigmod.build(mk, th, 1, bl)
        from critter_rig import pose
        clip = _clip("look", [{"op": "look", "axis": "yaw", "angle": 40, "at": [0, 10]}], 12, loop=False)
        ev = legsmod.plant(evaluate(clip, rig.skeleton), rig)
        loc, placed = pose._solve(ev, rig)[10]
        root = legsmod._root_xf(loc[0])
        spine = [i for i, j in enumerate(rig.joints) if j.chain == "spine"]
        for i in spine[1:]:
            self.assertLess(M.dist(legsmod._to_world(root, placed[i][2]), rig.joints[i].pos) / bl, 1e-6)
        head = M.mat3_mul(root[1], placed[spine[0]][1])
        y = M.mat3_column(head, 1)
        y0 = M.mat3_column(rig.joints[spine[0]].rot, 1)
        self.assertGreater(math.degrees(math.acos(max(-1, min(1, M.dot(y, y0))))), 30.0)
        self.assertTrue(all(r["reached"] for rows in ev.legs.values() for r in rows))


class ManyLegsTest(unittest.TestCase):
    """Centipedes: many short legs on a long body (spec-v0.2-legs §6.6)."""

    def test_auto_gait_is_tetrapod_for_few_pairs_and_a_wave_for_many(self):
        self.assertEqual(gaitmod.resolve_pattern("auto", 4), "alternating_tetrapod")
        self.assertEqual(gaitmod.resolve_pattern("auto", 20), "metachronal")
        # neighbours on a long body step a twelfth of a cycle apart, not half
        a = gaitmod.phase_of("leg_L7", "auto", 20)
        b = gaitmod.phase_of("leg_L8", "auto", 20)
        d = abs(a - b) % 1.0
        self.assertAlmostEqual(min(d, 1.0 - d), 1.0 / gaitmod.WAVE_PAIRS, places=6)

    def test_long_body_slithers_head_to_tail(self):
        """A many-legged walk bends the body into an S that runs from head to
        tail and straightens a curled body down the walking line."""
        from critter_rig.core.ops.base import Skeleton
        n = 12
        # a body curled to one side at rest: heading 90 deg + a growing bend
        frames = {}
        for i in range(n):
            a = math.radians(90.0 + 3.0 * i)
            y = (math.cos(a), math.sin(a), 0.0)
            z = (0.0, 0.0, 1.0)
            x = (y[1], -y[0], 0.0)
            frames[f"spine_{i:02d}"] = (((x[0], y[0], z[0]), (x[1], y[1], z[1]), (x[2], y[2], z[2])), 1.0 / n)
        sk = Skeleton({"spine": [i / n for i in range(n)]}, {"spine": 1.0}, frames=frames)

        def headings(x):
            turn = gaitmod.slither(sk, 0.03, 1.25, x)
            h, out = 0.0, []
            for i in range(n):
                h += turn[f"spine_{i:02d}"]
                out.append(90.0 + 3.0 * i + h)
            return out
        still = gaitmod.slither(sk, 0.0, 1.25, 0.0)
        h, rest_line = 0.0, []
        for i in range(n):
            h += still[f"spine_{i:02d}"]
            rest_line.append(90.0 + 3.0 * i + h)
        # straightened: the curl (33 deg end to end) is gone
        self.assertLess(max(rest_line) - min(rest_line), 1.0)
        # the S: the heading swings both ways, and its crest moves tailwards
        h0, h1 = headings(0.0), headings(0.08)
        self.assertGreater(max(h0) - 90.0, 5.0)
        self.assertLess(min(h0) - 90.0, -5.0)
        # a moment later the bends sit further down the body: h1 matches h0
        # shifted towards the tail, not towards the head
        tailwards = sum((h1[i + 1] - h0[i]) ** 2 for i in range(n - 1))
        headwards = sum((h1[i] - h0[i + 1]) ** 2 for i in range(n - 1))
        self.assertLess(tailwards, headwards)

    def test_many_legs_get_many_even_body_bones(self):
        th = pipeline.load_thresholds()
        spine, leg_bones, _, _ = rigmod.allocate_legged(40, [], th, 1)
        self.assertEqual(spine, th["bones"]["legged"]["spine_myriapod"])
        self.assertEqual(leg_bones, th["bones"]["legged"]["leg_bones"])
        spine, _, _, _ = rigmod.allocate_legged(8, [], th, 3)
        self.assertEqual(spine, 2)            # a spider keeps two

    def test_body_motion_is_fitted_to_the_legs(self):
        """A lunge too long for the legs is scaled down until every foot
        keeps its footing; one that fits is left alone."""
        th = pipeline.load_thresholds()
        mesh, markers, bl, _, _ = pipeline.prepare(kind="spider")
        rig = rigmod.build({k: v["pos"] for k, v in markers.items()}, th, 1, bl)
        weights = skinmod.compute(mesh, rig, 4, 0.01)
        body = legsmod.body_samples(mesh, weights, rig)
        far = _clip("lunge", [{"op": "translate", "dir": "back", "amount": 0.9,
                               "at": [0, 8], "return": True, "return_at": [8, 16]}], 16, loop=False)
        ev = evaluate(far, rig.skeleton)
        s, _ = legsmod.fit_body(ev, rig, body)
        self.assertLess(s, 1.0)
        self.assertTrue(all(r["reached"] for fr in ev.legs.values() for r in fr))
        near = _clip("lean", [{"op": "translate", "dir": "back", "amount": 0.02,
                               "at": [0, 8], "return": True, "return_at": [8, 16]}], 16, loop=False)
        ev = evaluate(near, rig.skeleton)
        s, _ = legsmod.fit_body(ev, rig, body)
        self.assertEqual(s, 1.0)
