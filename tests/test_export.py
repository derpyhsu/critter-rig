import json
import os
import subprocess
import sys
import tempfile
import unittest

from critter_rig import pipeline
from critter_rig.core import mathutil as M
from critter_rig.io import glb_read

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ExportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = os.path.join(cls.tmp.name, "fish.glb")
        clips = [os.path.join(ROOT, "presets", "clips"), os.path.join(ROOT, "examples", "clips")]
        cls.report = pipeline.run(cls.path, kind="fish", clip_paths=clips)
        cls.g = glb_read.Glb.open(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_all_checks_pass(self):
        self.assertTrue(self.report["ok"], json.dumps(self.report["clips"], indent=1)[:2000])
        names = {c["name"] for c in self.report["clips"]}
        self.assertTrue({"dash", "death", "hit", "idle", "spawn", "swim", "turn_left",
                         "turn_right", "puffer_inflate", "swallow_bulge"} <= names)

    def test_skin_structure(self):
        j = self.g.json
        skin = j["skins"][0]
        n = len(skin["joints"])
        prim = j["meshes"][0]["primitives"][0]
        joints = self.g.accessor(prim["attributes"]["JOINTS_0"])
        weights = self.g.accessor(prim["attributes"]["WEIGHTS_0"])
        self.assertEqual(len(joints), j["accessors"][prim["attributes"]["POSITION"]]["count"])
        for js, ws in zip(joints, weights):
            self.assertTrue(all(0 <= x < n for x in js))
            self.assertAlmostEqual(sum(ws), 1.0, places=5)
        mesh_nodes = [nd for nd in j["nodes"] if "mesh" in nd]
        for nd in mesh_nodes:
            for k in ("translation", "rotation", "scale", "matrix"):
                self.assertNotIn(k, nd)

    def test_inverse_bind_matches_rest(self):
        j = self.g.json
        skin = j["skins"][0]
        ibms = self.g.accessor(skin["inverseBindMatrices"])
        # World rest transforms from the node hierarchy (without the axis wrapper).
        nodes = j["nodes"]
        parent = {c: i for i, nd in enumerate(nodes) for c in nd.get("children", [])}
        world = {}

        def w(i):
            if i in world:
                return world[i]
            nd = nodes[i]
            x, y, z, ww = nd.get("rotation", [0, 0, 0, 1])
            r = M.quat_to_mat3((ww, x, y, z))
            t = tuple(nd.get("translation", [0, 0, 0]))
            p = parent.get(i)
            if p is None or nodes[p]["name"] == "critter_rig_space":
                world[i] = (r, t)
            else:
                pr, pt = w(p)
                world[i] = (M.mat3_mul(pr, r), M.add(pt, M.mat3_vec(pr, t)))
            return world[i]

        for k, ji in enumerate(skin["joints"]):
            r, t = w(ji)
            m = M.mat4_from_rt(r, t)
            ib = ibms[k]
            inv = [[ib[c * 4 + rr] for c in range(4)] for rr in range(4)]
            prod = [[sum(m[a][b] * inv[b][c] for b in range(4)) for c in range(4)] for a in range(4)]
            for a in range(4):
                for c in range(4):
                    self.assertAlmostEqual(prod[a][c], 1.0 if a == c else 0.0, places=4)

    def test_head_points_to_gltf_plus_z(self):
        j = self.g.json
        space = next(nd for nd in j["nodes"] if nd.get("name") == "critter_rig_space")
        x, y, z, w = space["rotation"]
        r = M.quat_to_mat3((w, x, y, z))
        mk = self.report["creature"]["markers"]
        head = M.mat3_vec(r, tuple(mk["mk_head"]["pos"]))
        tail = M.mat3_vec(r, tuple(mk["mk_tail"]["pos"]))
        up = M.mat3_vec(r, tuple(mk["mk_up"]["pos"]))
        self.assertGreater(head[2], tail[2])
        self.assertGreater(up[1], 0.0)

    def test_animation_samplers(self):
        for a in self.g.json["animations"]:
            for s in a["samplers"]:
                t = self.g.accessor(s["input"])
                self.assertTrue(all(b > c for b, c in zip(t[1:], t)), a["name"])
                self.assertEqual(s["interpolation"], "LINEAR")

    def test_every_clip_has_the_same_translation_and_scale_channels(self):
        # Otherwise switching clips keeps the last clip's bulge or offset.
        sets = []
        for a in self.g.json["animations"]:
            sets.append({(c["target"]["node"], c["target"]["path"]) for c in a["channels"]
                         if c["target"]["path"] in ("translation", "scale")})
        self.assertTrue(all(s == sets[0] for s in sets))

    def test_extras_for_viewer(self):
        ex = self.g.json["scenes"][0]["extras"]["critter_rig"]
        self.assertTrue(ex["preview_skinning"])
        self.assertIn("mk_head", ex["markers"])
        self.assertTrue(all("export_roundtrip" in c["checks"] for c in ex["clips"]))


DIGEST_SCRIPT = r"""
import glob, json, sys
from critter_rig.core.evaluate import evaluate
from critter_rig.core.ops.base import template
out = []
for p in sorted(glob.glob('presets/clips/*.json')):
    with open(p, encoding='utf-8') as f:
        out.append(evaluate(json.load(f), template()).digest())
print(','.join(out))
"""


class DeterminismTest(unittest.TestCase):
    def run_once(self, hashseed):
        env = dict(os.environ, PYTHONHASHSEED=str(hashseed), PYTHONPATH=ROOT)
        r = subprocess.run([sys.executable, "-c", DIGEST_SCRIPT], cwd=ROOT, env=env,
                           capture_output=True, text=True, check=True)
        return r.stdout.strip()

    def test_separate_processes_agree(self):
        a = self.run_once(1)
        b = self.run_once(12345)
        self.assertTrue(a)
        self.assertEqual(a, b)


class ProfileTest(unittest.TestCase):
    def test_mobile_low(self):
        with tempfile.TemporaryDirectory() as d:
            th = pipeline.load_thresholds(profile="mobile_low")
            rep = pipeline.run(os.path.join(d, "f.glb"), kind="fish", th=th, use_truth=True)
            self.assertTrue(rep["ok"])
            self.assertLessEqual(len(rep["bones"]), 10)
            self.assertIn("max 2", rep["rig_checks"]["max_influences"]["value"])


if __name__ == "__main__":
    unittest.main()
