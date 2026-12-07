import math
import unittest

from critter_rig.core import mathutil as M
from critter_rig.geometry import analyze, creatures
from critter_rig.geometry import rig as rigmod
from critter_rig.geometry import skin as skinmod
from critter_rig.pipeline import load_thresholds

FIN_KEYS = ("mk_fin_L_root", "mk_fin_L_tip", "mk_fin_R_root", "mk_fin_R_tip",
            "mk_fin_D_root", "mk_fin_D_tip", "mk_tail_fin_tip")
# Known gap: the fish's small ventral fin is below the detection threshold.
NOT_EXPECTED = {"mk_fin_V_root", "mk_fin_V_tip"}

_cache = {}


def analysed(kind, yaw=0.0, offset=(0.0, 0.0, 0.0), scale=1.0):
    key = (kind, yaw, offset, scale)
    if key not in _cache:
        mesh, truth = creatures.make(kind)
        an = analyze.analyze(mesh.transformed(M.rot_z(yaw), offset, scale))
        _cache[key] = (an, truth)
    return _cache[key]


def rel_error(an, truth, name, scale=1.0):
    """Marker error relative to the head, in BL (independent of origin)."""
    t = M.sub(truth["markers"][name], truth["markers"]["mk_head"])
    g = M.scale(M.sub(an.markers[name]["pos"], an.markers["mk_head"]["pos"]), 1.0 / scale)
    return M.dist(t, g)


class AnalyzeTest(unittest.TestCase):
    def check(self, kind, spine_tol=0.08, fin_tol=0.08, **xf):
        an, truth = analysed(kind, **xf)
        scale = xf.get("scale", 1.0)
        expected = set(truth["markers"]) - {"mk_up"} - NOT_EXPECTED
        found = set(an.markers) - {"mk_up"}
        self.assertEqual(found, expected, kind)
        for name in expected - {"mk_head"}:
            tol = fin_tol if name in FIN_KEYS else spine_tol
            self.assertLess(rel_error(an, truth, name, scale), tol, f"{kind} {name}")
        self.assertAlmostEqual(an.body_length / scale, 1.0, delta=0.05)
        return an

    def test_fish(self):
        an = self.check("fish")
        self.assertGreaterEqual(an.markers["mk_head"]["confidence"], 0.7)
        self.assertGreaterEqual(an.markers["mk_up"]["confidence"], 0.7)

    def test_fish_moved_turned_and_scaled(self):
        self.check("fish", yaw=2.3, offset=(4.0, -1.5, 0.7), scale=3.0)

    def test_fish_without_dorsal_fin_finds_none(self):
        an = self.check("fish_nodorsal")
        self.assertNotIn("mk_fin_D_root", an.markers)

    def test_eel_curved(self):
        self.check("eel", yaw=-0.8)

    def test_snake(self):
        an = self.check("snake")
        self.assertGreaterEqual(an.markers["mk_head"]["confidence"], 0.7)

    def test_worm_is_flagged_uncertain(self):
        # Same at both ends and round: head and up must come out red, by design.
        an = self.check("worm")
        self.assertLess(an.markers["mk_head"]["confidence"], 0.7)
        self.assertLess(an.markers["mk_up"]["confidence"], 0.7)

    def test_up_marker_is_above(self):
        for kind in ("fish", "eel", "snake"):
            an, _ = analysed(kind)
            mid = an.markers["mk_spine_2"]["pos"]
            self.assertGreater(an.markers["mk_up"]["pos"][2] - mid[2], 0.05, kind)

    def test_head_toward_minus_y(self):
        for kind in ("fish", "eel", "snake"):
            an, _ = analysed(kind, yaw=1.0)
            self.assertLess(an.markers["mk_head"]["pos"][1], an.markers["mk_tail"]["pos"][1], kind)

    def test_vertex_density_does_not_matter(self):
        a, _ = analysed("fish")
        mesh, _ = creatures.fish(dense_head=False)
        b = analyze.analyze(mesh)
        for name in ("mk_tail", "mk_spine_2", "mk_fin_L_tip"):
            self.assertLess(M.dist(a.markers[name]["pos"], b.markers[name]["pos"]), 0.03, name)


class RigTest(unittest.TestCase):
    def setUp(self):
        _, self.truth = creatures.make("fish")

    def test_frames_follow_template(self):
        rig = rigmod.build(self.truth["markers"])
        self.assertLess(rigmod.rest_world_check(rig), 1e-9)
        for j in rig.joints[1:]:
            x, y, z = (M.mat3_column(j.rot, i) for i in range(3))
            self.assertAlmostEqual(M.dot(x, y), 0.0, places=9)
            self.assertAlmostEqual(M.dot(y, z), 0.0, places=9)
            self.assertAlmostEqual(M.norm(M.cross(x, y)), 1.0, places=9)
            if j.chain == "spine":
                self.assertGreater(z[2], 0.9, j.name)       # local Z is up
                self.assertGreater(y[1], 0.9, j.name)       # local Y runs head -> tail

    def test_parents_before_children(self):
        rig = rigmod.build(self.truth["markers"])
        for i, j in enumerate(rig.joints):
            if j.parent is not None:
                self.assertLess(j.parent, i)

    def test_budget_rules(self):
        th = load_thresholds()
        th["bones"].update(max=12, spine_max=10, spine_min=5)
        rig = rigmod.build(self.truth["markers"], th, fin_bones=3)
        names = [j.name for j in rig.joints]
        self.assertLessEqual(len(names), 12)
        self.assertNotIn("fin_D_00", names)      # merged into the spine first
        self.assertIn("fin_L_00", names)
        self.assertNotIn("fin_L_01", names)      # cut to 1 bone each
        self.assertTrue(rig.notes)

    def test_budget_too_small_fails(self):
        th = load_thresholds()
        th["bones"].update(max=4, spine_max=10, spine_min=5)
        with self.assertRaises(rigmod.RigError):
            rigmod.build(self.truth["markers"], th)

    def test_profiles(self):
        low = rigmod.build(self.truth["markers"], load_thresholds(profile="mobile_low"))
        hero = rigmod.build(self.truth["markers"], load_thresholds(profile="hero"))
        self.assertLessEqual(len(low.joints), 10)
        self.assertGreater(len(hero.skeleton.chains["spine"]), len(low.skeleton.chains["spine"]))


class SkinTest(unittest.TestCase):
    def test_weights(self):
        mesh, truth = creatures.make("fish")
        rig = rigmod.build(truth["markers"])
        for k in (4, 2):
            w = skinmod.compute(mesh, rig, max_influences=k)
            for js, ws in zip(w.joints, w.weights):
                self.assertAlmostEqual(sum(ws), 1.0, places=6)
                self.assertLessEqual(sum(1 for x in ws if x > 0), k)
                self.assertTrue(all(0 <= j < len(rig.joints) for j in js))

    def test_fin_vertices_follow_fins(self):
        mesh, truth = creatures.make("fish")
        rig = rigmod.build(truth["markers"])
        w = skinmod.compute(mesh, rig)
        tip = truth["markers"]["mk_fin_L_tip"]
        k = min(range(len(mesh.positions)), key=lambda i: M.dist(mesh.positions[i], tip))
        fin = rig.index("fin_L_00")
        self.assertIn(fin, w.joints[k])
        self.assertGreater(w.weights[k][w.joints[k].index(fin)], 0.9)


if __name__ == "__main__":
    unittest.main()


class BulgeTest(unittest.TestCase):
    """A bulge swells part of the body without enlarging the bones behind it."""

    def setUp(self):
        from critter_rig.core.evaluate import evaluate
        from critter_rig import pose
        self.pose = pose
        mesh, truth = creatures.make("eel")          # curved at rest: the hard case
        self.rig = rigmod.build(truth["markers"])
        self.ev = lambda clip: evaluate(clip, self.rig.skeleton)

    def test_no_leak_even_while_bending(self):
        clip = {"name": "b", "frames": 30, "tracks": [
            {"op": "bulge", "amount": 1.8, "center": 0.2, "to": 0.8, "width": 0.2,
             "at": [0, 30], "return": True},
            {"op": "wave", "amp": 20, "freq_hz": 2, "at": [0, 30]}]}
        worst, where = self.pose.scale_leak(self.ev(clip), self.rig)
        self.assertLess(worst, 1e-9, where)

    def test_tail_and_fins_keep_their_place(self):
        still = self.ev({"name": "s", "frames": 10, "tracks": [
            {"op": "rotate", "axis": "yaw", "angle": 0.0001, "at": [0, 10]}]})
        swell = self.ev({"name": "w", "frames": 10, "tracks": [
            {"op": "bulge", "amount": 1.8, "center": 0.35, "width": 0.2, "at": [0, 10]}]})
        a = self.pose._solve(still, self.rig)[10][1]
        b = self.pose._solve(swell, self.rig)[10][1]
        names = [j.name for j in self.rig.joints]
        swollen = {n for n in names if any(abs(c - 1) > 1e-9 for c in swell.delta(10, n).scale)}
        self.assertTrue(swollen)
        for i, n in enumerate(names[1:], start=1):
            if n in swollen:
                continue
            self.assertAlmostEqual(b[i][0], 1.0, places=12, msg=n)       # own size
            self.assertLess(M.dist(a[i][2], b[i][2]), 1e-9, n)            # same place

    def test_only_scaled_joints_get_scale_channels(self):
        clip = {"name": "p", "frames": 20, "tracks": [
            {"op": "bulge", "amount": 1.6, "center": 0.4, "width": 0.2, "at": [0, 20],
             "return": True}]}
        chans = self.pose.channels(self.ev(clip), self.rig)
        scaled = {self.rig.joints[j].name for j, prop, _, _ in chans if prop == "scale"}
        self.assertIn("root", scaled)
        self.assertNotIn(self.rig.skeleton.chains["spine"][-1].name, scaled)


class WeightSmoothnessTest(unittest.TestCase):
    """Neighbouring vertices must not flip between bones (fin-root creases)."""

    def test_fin_roots_blend_gradually(self):
        th = load_thresholds()
        for kind in ("fish", "eel", "snake", "worm"):
            mesh, truth = creatures.make(kind)
            rig = rigmod.build(truth["markers"])
            w = skinmod.compute(mesh, rig)
            g, _ = skinmod.gradient(mesh, w, rig.body_length)
            self.assertLessEqual(g, th["skin"]["max_weight_gradient"], kind)

    def test_check_catches_unsmoothed_fin_roots(self):
        limit = load_thresholds()["skin"]["max_weight_gradient"]
        for kind in ("fish", "eel"):
            mesh, truth = creatures.make(kind)
            rig = rigmod.build(truth["markers"])
            hard = skinmod.compute(mesh, rig, smooth_radius_bl=0)
            g, _ = skinmod.gradient(mesh, hard, rig.body_length)
            self.assertGreater(g, limit, kind)

    def test_seam_duplicates_get_the_same_weights(self):
        from critter_rig.geometry.mesh import Mesh
        mesh, truth = creatures.make("fish")
        # Split every vertex of the first 200 triangles into its own copy, as a
        # UV seam would.
        pos = list(mesh.positions)
        tris = []
        for n, t in enumerate(mesh.triangles):
            if n < 200:
                base = len(pos)
                pos.extend(mesh.positions[i] for i in t)
                tris.append((base, base + 1, base + 2))
            else:
                tris.append(t)
        split = Mesh(pos, tris)
        rig = rigmod.build(truth["markers"])
        w = skinmod.compute(split, rig)
        ids, _ = skinmod.weld(split.positions, rig.body_length)
        seen = {}
        for v, i in enumerate(ids):
            mine = {j: round(x, 9) for j, x in zip(w.joints[v], w.weights[v]) if x > 0}
            self.assertEqual(seen.setdefault(i, mine), mine)
