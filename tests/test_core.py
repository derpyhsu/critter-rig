import glob
import json
import math
import os
import random
import unittest

from critter_rig.core import clip as clipmod
from critter_rig.core import curves, keys
from critter_rig.core import mathutil as M
from critter_rig.core.evaluate import evaluate
from critter_rig.core.ops import REGISTRY
from critter_rig.core.ops.base import template

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRESETS = sorted(glob.glob(os.path.join(ROOT, "presets", "clips", "*.json")) +
                 glob.glob(os.path.join(ROOT, "presets", "legged", "*.json")))


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def seam(ev):
    worst = 0.0
    for name in ev.bone_names():
        a, b = ev.delta(0, name), ev.delta(len(ev.frames) - 1, name)
        worst = max(worst, max(abs(x - y) for x, y in zip(a.rot + a.loc + a.scale,
                                                           b.rot + b.loc + b.scale)))
    return worst


class MathTest(unittest.TestCase):
    def test_euler_quat_matches_blender_xyz_matrix(self):
        rng = random.Random(1)
        for _ in range(50):
            rx, ry, rz = (rng.uniform(-3, 3) for _ in range(3))
            m1 = M.euler_xyz_to_mat3(rx, ry, rz)
            m2 = M.quat_to_mat3(M.euler_xyz_to_quat(rx, ry, rz))
            for r in range(3):
                for c in range(3):
                    self.assertAlmostEqual(m1[r][c], m2[r][c], places=9)

    def test_xyz_order_is_x_first(self):
        # Rotating +Y by 90 about X then 90 about Z: X first gives +Z.
        v = M.mat3_vec(M.euler_xyz_to_mat3(math.pi / 2, 0, math.pi / 2), (0, 1, 0))
        self.assertAlmostEqual(v[2], 1.0, places=9)

    def test_mat3_quat_roundtrip(self):
        rng = random.Random(2)
        for _ in range(50):
            q = M.quat_normalize(tuple(rng.uniform(-1, 1) for _ in range(4)))
            q2 = M.mat3_to_quat(M.quat_to_mat3(q))
            self.assertLess(M.quat_angle_between(q, q2), 1e-6)

    def test_rigid_inverse(self):
        r = M.euler_xyz_to_mat3(0.3, -0.7, 1.1)
        t = (0.2, -0.5, 0.9)
        m = M.mat4_from_rt(r, t)
        inv = M.mat4_rigid_inverse(r, t)
        prod = [[sum(m[i][k] * inv[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
        for i in range(4):
            for j in range(4):
                self.assertAlmostEqual(prod[i][j], 1.0 if i == j else 0.0, places=9)


class CurveTest(unittest.TestCase):
    def test_endpoints(self):
        for name in curves.CURVES:
            self.assertAlmostEqual(curves.apply(name, 0.0), 0.0, places=9, msg=name)
            self.assertAlmostEqual(curves.apply(name, 1.0), 1.0, places=9, msg=name)


class ValidatorTest(unittest.TestCase):
    def test_presets_are_valid(self):
        self.assertEqual(len(PRESETS), 17)   # 8 for fish-like creatures, 9 legged
        for p in PRESETS:
            self.assertEqual(clipmod.validate(load(p)), [], p)

    def bad(self, clip, fragment):
        errs = clipmod.validate(clip)
        self.assertTrue(any(fragment in e for e in errs), f"{fragment!r} not in {errs}")

    def test_rules(self):
        base = {"name": "x", "frames": 30, "loop": True}
        self.bad(dict(base, tracks=[{"op": "wave", "amp": 5, "freq_hz": 2}]), "freq_hz: not allowed")
        self.bad(dict(base, tracks=[{"op": "wave", "amp": 5, "cycles": 1, "decay": "linear"}]), "decay")
        self.bad(dict(base, tracks=[{"op": "wave", "amp": 5, "cycles": 1, "envelope": {"in": 3}}]),
                 "envelope")
        self.bad(dict(base, tracks=[{"op": "wave", "amp": 5, "cycles": 1, "at": [0, 20]}]),
                 "whole clip")
        self.bad(dict(base, tracks=[{"op": "translate", "dir": "up", "amount": 0.1}]), "return")
        self.bad(dict(base, tracks=[{"op": "shake", "amp": 5, "freq_hz": 5}]), "shake needs")
        self.bad(dict(base, tracks=[{"op": "wave", "amp": 5}]), "exactly one of cycles or freq_hz")
        self.bad(dict(base, tracks=[{"op": "spin", "amp": 5}]), "unknown op")
        self.bad(dict(base, tracks=[{"op": "wave", "amp": 5, "cycles": 1, "speed": 2}]),
                 "not a parameter")
        self.bad({"name": "x", "frames": 20, "tracks": [
            {"op": "rotate", "axis": "yaw", "angle": 10, "at": [0, 10], "return_at": [12, 20]}]},
            "needs return: true")
        self.bad({"name": "x", "frames": 20, "tracks": [
            {"op": "rotate", "axis": "yaw", "angle": 10, "at": [0, 25]}]}, "after the clip")
        self.bad({"name": "bad name", "frames": 20, "tracks": [
            {"op": "roll", "angle": 10}]}, "name")

    def test_schema_file_is_current(self):
        with open(os.path.join(ROOT, "schema", "motion.schema.json"), encoding="utf-8") as f:
            self.assertEqual(f.read(), clipmod.json_schema_text(),
                             "run: python -m critter_rig schema")

    def test_schema_covers_every_op(self):
        names = {s["title"] for s in clipmod.json_schema()["properties"]["tracks"]["items"]["oneOf"]}
        self.assertEqual(names, set(REGISTRY))


class RetimeTest(unittest.TestCase):
    def test_slower_clip_stays_valid_and_keeps_shape(self):
        for p in PRESETS + sorted(glob.glob(os.path.join(ROOT, "examples", "*", "*.json"))):
            c = load(p)
            for f in (0.5, 1.5, 2.0):
                r = clipmod.retime(c, f)
                self.assertEqual(clipmod.validate(r), [], f"{p} x{f}")
                if c.get("loop"):
                    self.assertLess(seam(evaluate(r, template())), 1e-6, f"{p} x{f}")

    def test_numbers(self):
        c = {"name": "x", "frames": 30, "tracks": [
            {"op": "wave", "amp": 9, "freq_hz": 3, "at": [3, 30], "envelope": {"in": 3, "out": 5}}]}
        r = clipmod.retime(c, 1.5)
        t = r["tracks"][0]
        self.assertEqual(r["frames"], 45)
        self.assertEqual(t["at"], [5, 45])            # 4.5 rounds up
        self.assertEqual(t["envelope"], {"in": 5, "out": 8})
        self.assertAlmostEqual(t["freq_hz"], 2.0)
        self.assertEqual(t["amp"], 9)
        self.assertEqual(c["frames"], 30)             # input untouched

    def test_dumps_roundtrip(self):
        for p in PRESETS:
            c = load(p)
            self.assertEqual(json.loads(clipmod.dumps(c)), c)


class OpsTest(unittest.TestCase):
    def test_loop_presets_close_their_seam(self):
        for p in PRESETS:
            c = load(p)
            if c.get("loop"):
                ev = evaluate(c, template())
                self.assertLess(seam(ev), 1e-6, p)

    def test_every_op_loops_when_set_up_for_loops(self):
        tracks = {
            "wave": {"op": "wave", "amp": 10, "cycles": 2},
            "fin_flutter": {"op": "fin_flutter", "amp": 10, "cycles": 3},
            "shake": {"op": "shake", "amp": 10, "cycles": 2, "axes": ["yaw", "pitch"]},
            "translate": {"op": "translate", "dir": "up", "amount": 0.1, "return": True},
            "rotate": {"op": "rotate", "axis": "yaw", "angle": 20, "return": True},
            "scale": {"op": "scale", "factor": 1.2, "return": True},
            "curl": {"op": "curl", "angle": 40, "return": True},
            "roll": {"op": "roll", "angle": 30, "return": True},
            "bulge": {"op": "bulge", "amount": 1.5, "return": True},
            # Legs: template() has none, so gait only checks that the clip is
            # valid; tests/test_legs.py checks the feet close their loop.
            "gait": {"op": "gait", "cycles": 2},
            "body_bob": {"op": "body_bob", "height": 0.03, "sway_deg": 3, "pitch_deg": 2, "cycles": 2},
            "reach": {"op": "reach", "offset": [0.05, -0.1, 0.15], "return": True},
            "leg_curl": {"op": "leg_curl", "amount": 0.8, "return": True},
            "knee_turn": {"op": "knee_turn", "return": True},
            "look": {"op": "look", "angle": 30, "return": True},
            "rear_up": {"op": "rear_up", "angle": 60, "return": True},
            "bow": {"op": "bow", "return": True},
            "sit": {"op": "sit", "return": True},
            "lie_down": {"op": "lie_down", "return": True},
            "grip": {"op": "grip", "return": True},
        }
        self.assertEqual(set(tracks), set(REGISTRY), "add a loop case for every new op")
        for name, t in tracks.items():
            clip = {"name": name, "frames": 24, "loop": True, "tracks": [t]}
            self.assertEqual(clipmod.validate(clip), [], name)
            self.assertLess(seam(evaluate(clip, template())), 1e-6, name)

    def test_wave_formula(self):
        clip = {"name": "w", "frames": 20, "tracks": [
            {"op": "wave", "amp": 10, "cycles": 1, "wavelength": 0.85, "at": [0, 20]}]}
        sk = template(spine=10)
        ev = evaluate(clip, sk)
        b = sk.chains["spine"][3]
        lam_u = 0.85 / sk.lengths["spine"]
        expect = 10 * math.sin(2 * math.pi * 5 / 20 - 2 * math.pi * b.u / lam_u)
        self.assertAlmostEqual(ev.delta(5, b.name).rot[2], expect, places=9)

    def test_curl_total_angle_independent_of_bone_count(self):
        clip = {"name": "c", "frames": 10, "tracks": [{"op": "curl", "angle": 60, "at": [0, 10]}]}
        for n in (5, 8, 13):
            ev = evaluate(clip, template(spine=n))
            total = sum(ev.delta(10, b.name).rot[2] for b in ev.skeleton.chains["spine"])
            self.assertAlmostEqual(total, 60.0, places=9)

    def test_same_u_same_angle_across_bone_counts(self):
        clip = load(os.path.join(ROOT, "presets", "clips", "swim.json"))
        a = evaluate(clip, template(spine=6))
        b = evaluate(clip, template(spine=12))
        # u = 0, 1/3 and 2/3 exist in both chains (6 bones: k/6, 12 bones: 2k/12).
        for k in (0, 2, 4):
            for f in (0, 7, 19):
                self.assertAlmostEqual(a.delta(f, f"spine_{k:02d}").rot[2],
                                       b.delta(f, f"spine_{2 * k:02d}").rot[2], places=9)

    def test_missing_chain_is_skipped_not_an_error(self):
        clip = load(os.path.join(ROOT, "presets", "clips", "swim.json"))
        ev = evaluate(clip, template(fins=()))
        self.assertEqual([op for _, op, _ in ev.skipped], ["fin_flutter"])

    def test_shake_is_seeded(self):
        clip = load(os.path.join(ROOT, "presets", "clips", "hit.json"))
        a = evaluate(clip, template()).digest()
        b = evaluate(clip, template()).digest()
        c = evaluate(dict(clip, seed=99), template()).digest()
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_return_ends_at_rest(self):
        clip = {"name": "r", "frames": 30, "tracks": [
            {"op": "translate", "dir": "back", "amount": 0.2, "at": [0, 5], "return": True,
             "return_at": [10, 25]}]}
        ev = evaluate(clip, template())
        self.assertAlmostEqual(ev.delta(7, "root").loc[1], 0.2, places=9)
        self.assertAlmostEqual(ev.delta(30, "root").loc[1], 0.0, places=9)


class KeysTest(unittest.TestCase):
    def test_reduction_respects_tolerance(self):
        times = [i / 30 for i in range(61)]
        vals = [M.euler_xyz_to_quat(0, 0, math.radians(20 * math.sin(2 * math.pi * t))) for t in times]
        tt, vv = keys.reduce(times, vals, "rotation", 0.25)
        self.assertLess(len(tt), len(times))
        for t, v in zip(times, vals):
            got = keys.sample(tt, vv, "rotation", t)
            self.assertLessEqual(math.degrees(M.quat_angle_between(got, v)), 0.25 + 1e-9)

    def test_constant_channel_keeps_two_keys(self):
        times = [i / 30 for i in range(31)]
        tt, _ = keys.reduce(times, [(0.0, 0.0, 0.0)] * 31, "translation", 1e-6)
        self.assertEqual(len(tt), 2)


if __name__ == "__main__":
    unittest.main()
