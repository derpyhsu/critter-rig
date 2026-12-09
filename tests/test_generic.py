"""Generic shapes (spec-generic): anything that is neither a long body nor
a body on legs still gets a trunk, limbs, weights and moves."""

import os
import tempfile
import unittest

from critter_rig import pipeline
from critter_rig.core import mathutil as M
from critter_rig.core.evaluate import evaluate
from critter_rig.geometry import analyze_generic, creatures
from critter_rig.geometry import rig as rigmod

LIMBS = {"slime": 0, "mushroom": 0, "plant": 2, "octopus": 8}
TIP_TOL = 0.08     # BL: a limb's tip found within this of the true tip


def _run(kind, body="generic", clips=None):
    d = tempfile.mkdtemp()
    return pipeline.run(os.path.join(d, kind + ".glb"), kind=kind, body=body, clip_paths=clips)


class GenericAnalysisTest(unittest.TestCase):
    def test_trunk_and_limbs(self):
        for kind, n in LIMBS.items():
            mesh, truth = creatures.make(kind)
            an = analyze_generic.analyze(mesh)
            mk = {k: v["pos"] for k, v in an.markers.items()}
            self.assertEqual(len(rigmod.limbs_in(mk)), n, kind)
            # The trunk stands on the ground and reaches the top.
            self.assertLess(abs(mk["mk_head"][2]), 0.05, kind)
            self.assertGreater(mk["mk_tail"][2], 0.85 * truth["height"], kind)
            # Every true limb tip has a found tip near it (the frame may turn
            # the shape about up, so compare distance from the axis and height).
            found = [mk[f"mk_{c}_tip"] for c in rigmod.limbs_in(mk)]
            for k in range(1, n + 1):
                t = truth["markers"][f"mk_limb_{k:02d}_tip"]
                rt = (t[0] ** 2 + t[1] ** 2) ** 0.5
                best = min(abs(((f[0] ** 2 + f[1] ** 2) ** 0.5) - rt) + abs(f[2] - t[2]) for f in found)
                self.assertLess(best, TIP_TOL, (kind, k))

    def test_auto_picks_the_right_analysis(self):
        for kind, want in (("slime", "generic"), ("mushroom", "generic"), ("plant", "generic"),
                           ("fish", "fish"), ("eel", "fish"), ("spider", "legged"),
                           ("octopus", "legged")):
            _, mk, _, _, _ = pipeline.prepare(kind=kind)
            got = "generic" if "mk_generic" in mk else \
                "legged" if rigmod.legs_in({k: v["pos"] for k, v in mk.items()}) else "fish"
            self.assertEqual(got, want, kind)


class GenericRigTest(unittest.TestCase):
    def test_rig_rest_and_weights(self):
        th = pipeline.load_thresholds()
        for kind, n in LIMBS.items():
            mesh, mk, bl, _, _ = pipeline.prepare(kind=kind, body="generic")
            rig = rigmod.build({k: v["pos"] for k, v in mk.items()}, th, 1, bl)
            self.assertLess(rigmod.rest_world_check(rig), 1e-9, kind)
            self.assertEqual(len(rig.limbs), n, kind)
            gb = th["bones"]["generic"]
            self.assertEqual(len(rig.joints), 1 + gb["spine"] + n * gb["limb_bones"], kind)
            for c, v in rig.limbs.items():
                # a limb's first bone hangs off a trunk bone
                first = rig.joints[rig.index(f"{c}_00")]
                self.assertEqual(rig.joints[first.parent].chain, "spine", (kind, c))

    def test_every_preset_passes(self):
        for kind in LIMBS:
            r = _run(kind)
            bad = {c["name"]: {k: v["value"] for k, v in c["checks"].items() if not v["ok"]}
                   for c in r["clips"] if not all(v["ok"] for v in c["checks"].values())}
            self.assertTrue(r["ok"], (kind, bad, r["rig_checks"]))
            self.assertEqual(sorted(c["name"] for c in r["clips"]),
                             ["death", "happy", "hit", "hop", "idle", "spawn", "turn_left", "turn_right"])


class LimbOpsTest(unittest.TestCase):
    def setUp(self):
        th = pipeline.load_thresholds()
        mesh, mk, bl, _, _ = pipeline.prepare(kind="octopus", body="generic")
        self.rig = rigmod.build({k: v["pos"] for k, v in mk.items()}, th, 1, bl)

    def test_curl_bends_each_limb_by_the_whole_angle(self):
        clip = {"name": "c", "fps": 30, "frames": 10, "loop": False,
                "tracks": [{"op": "curl", "target": "limbs", "axis": "pitch", "angle": 30, "at": [0, 5]}]}
        ev = evaluate(clip, self.rig.skeleton)
        for chain, bones in self.rig.skeleton.chains.items():
            if chain.startswith("limb_"):
                self.assertAlmostEqual(sum(ev.delta(10, b.name).rot[0] for b in bones), 30.0, places=6)

    def test_stagger_offsets_each_limb(self):
        clip = {"name": "w", "fps": 30, "frames": 40, "loop": True,
                "tracks": [{"op": "wave", "target": "limbs", "axis": "pitch", "amp": 10, "cycles": 1,
                            "stagger": 45}]}
        ev = evaluate(clip, self.rig.skeleton)
        firsts = [bones[0].name for c, bones in sorted(self.rig.skeleton.chains.items()) if c.startswith("limb_")]
        vals = [round(ev.delta(0, n).rot[0], 6) for n in firsts[:3]]
        # sin(0), sin(-45), sin(-90): each limb a step behind the one before
        self.assertEqual(vals, [0.0, round(-10 * 0.5 ** 0.5, 6), -10.0])


if __name__ == "__main__":
    unittest.main()
