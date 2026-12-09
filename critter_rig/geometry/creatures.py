"""Procedural test creatures with known (true) marker positions.

All built in creature space (spec §6.1): head toward -Y, up +Z, left +X,
body length 1.0 (BL) from the snout to the farthest tail point, centered on
the origin along Y. These are the only test assets in the repo: no company
models, no generated-service output.
"""

import math

from ..core import mathutil as M
from ..core.curves import smoothstep
from .mesh import Mesh


class _Builder:
    def __init__(self):
        self.positions = []
        self.triangles = []

    def v(self, p):
        self.positions.append(tuple(p))
        return len(self.positions) - 1

    def quad(self, a, b, c, d):
        self.triangles.append((a, b, c))
        self.triangles.append((a, c, d))

    def plate(self, fn, nu, nv):
        """Grid of quads over fn(u, v), u, v in 0..1. Single sided."""
        idx = [[self.v(fn(i / nu, j / nv)) for j in range(nv + 1)] for i in range(nu + 1)]
        for i in range(nu):
            for j in range(nv):
                self.quad(idx[i][j], idx[i + 1][j], idx[i + 1][j + 1], idx[i][j + 1])


class _Body:
    """A tube along Y: center(s), half-width a(s), half-height b(s), s in 0..1."""

    def __init__(self, y0, length, a, b, x_off=None, z_off=None):
        self.y0, self.length = y0, length
        self.a, self.b = a, b
        self.x_off = x_off or (lambda s: 0.0)
        self.z_off = z_off or (lambda s: 0.0)

    def center(self, s):
        return (self.x_off(s), self.y0 + s * self.length, self.z_off(s))

    def build(self, bld, n_slices, ring, spacing=None):
        spacing = spacing or (lambda t: t)
        head = self.center(0.0)
        head_tip = bld.v((head[0], head[1] - 0.004, head[2]))
        rings = []
        for i in range(1, n_slices + 1):
            s = spacing(i / n_slices)
            c = self.center(s)
            a, b = self.a(s), self.b(s)
            rings.append([bld.v((c[0] + a * math.cos(2 * math.pi * k / ring), c[1],
                                 c[2] + b * math.sin(2 * math.pi * k / ring)))
                          for k in range(ring)])
        tail = self.center(1.0)
        tail_tip = bld.v((tail[0], tail[1] + 0.002, tail[2]))
        first = rings[0]
        for k in range(ring):
            bld.triangles.append((head_tip, first[(k + 1) % ring], first[k]))
        for r0, r1 in zip(rings, rings[1:]):
            for k in range(ring):
                k1 = (k + 1) % ring
                bld.quad(r0[k], r0[k1], r1[k1], r1[k])
        last = rings[-1]
        for k in range(ring):
            bld.triangles.append((tail_tip, last[k], last[(k + 1) % ring]))

    def arc_points(self, n=400):
        pts = [self.center(i / n) for i in range(n + 1)]
        acc = [0.0]
        for p, q in zip(pts, pts[1:]):
            acc.append(acc[-1] + M.dist(p, q))
        return pts, acc

    def at_arc_fraction(self, f):
        pts, acc = self.arc_points()
        target = f * acc[-1]
        for i in range(1, len(acc)):
            if acc[i] >= target:
                t = (target - acc[i - 1]) / (acc[i] - acc[i - 1])
                return M.lerp(pts[i - 1], pts[i], t)
        return pts[-1]


def _spine_truth(body):
    return {f"mk_spine_{i}": body.at_arc_fraction(f) for i, f in ((1, 0.25), (2, 0.5), (3, 0.75))}


def fish(dorsal=True, ventral=True, pectoral=True, caudal=True, dense_head=True, name="fish"):
    tail_len = 0.18 if caudal else 0.0
    body_len = 1.0 - tail_len
    hmax, wmax = 0.12, 0.055

    def g(s):
        return 0.1 + 0.9 * math.sin(math.pi * min(s, 0.999) ** 0.6) ** 0.8

    body = _Body(-0.5, body_len, lambda s: wmax * g(s), lambda s: hmax * g(s))
    bld = _Builder()
    spacing = (lambda t: t ** 1.4) if dense_head else None
    body.build(bld, 44, 22, spacing)
    truth = {
        "mk_head": (0.0, -0.5, 0.0),
        "mk_tail": body.center(1.0),
        "mk_up": M.add(body.center(0.5), (0.0, 0.0, hmax + 0.08)),
    }
    truth.update(_spine_truth(body))

    if caudal:
        y_end = body.center(1.0)[1]

        def tail_fn(d, j):
            j = 2 * j - 1
            return (0.0, y_end + tail_len * d * (0.55 + 0.45 * abs(j)), j * (0.015 + 0.11 * d))
        bld.plate(tail_fn, 8, 10)
        truth["mk_tail_fin_tip"] = (0.0, y_end + tail_len, 0.0)

    if dorsal:
        s0, s1 = 0.33, 0.6

        def droot(r):
            s = s0 + (s1 - s0) * r
            c = body.center(s)
            return (c[0], c[1], c[2] + body.b(s) * 0.92)

        def dorsal_fn(r, t):
            h = 0.11 * (1 - r) ** 0.6 + 0.01
            p = droot(r)
            return (p[0], p[1] + 0.05 * t * h / 0.11, p[2] + t * h)
        bld.plate(dorsal_fn, 10, 6)
        truth["mk_fin_D_root"] = droot(0.5)
        truth["mk_fin_D_tip"] = dorsal_fn(0.0, 1.0)

    if ventral:
        s0, s1 = 0.52, 0.62

        def vroot(r):
            s = s0 + (s1 - s0) * r
            c = body.center(s)
            return (c[0], c[1], c[2] - body.b(s) * 0.92)

        def ventral_fn(r, t):
            h = 0.05 * (1 - r) ** 0.6 + 0.008
            p = vroot(r)
            return (p[0], p[1] + 0.04 * t, p[2] - t * h)
        bld.plate(ventral_fn, 6, 4)
        truth["mk_fin_V_root"] = vroot(0.5)
        truth["mk_fin_V_tip"] = ventral_fn(0.0, 1.0)

    if pectoral:
        for side, tag in ((1.0, "L"), (-1.0, "R")):
            s0, s1 = 0.27, 0.33

            def proot(r, side=side, s0=s0, s1=s1):
                s = s0 + (s1 - s0) * r
                c = body.center(s)
                return (c[0] + side * body.a(s) * 0.9, c[1], c[2] - body.b(s) * 0.25)

            mid = proot(0.5)
            direction = (side * 0.13, 0.07, -0.03)

            def pect_fn(r, t, proot=proot, mid=mid, direction=direction):
                p = proot(r)
                off = M.scale(M.sub(p, mid), 1 - 0.85 * t)
                return M.add(M.add(mid, off), M.scale(direction, t))
            bld.plate(pect_fn, 4, 6)
            truth[f"mk_fin_{tag}_root"] = mid
            truth[f"mk_fin_{tag}_tip"] = M.add(mid, direction)

    mesh = Mesh(bld.positions, bld.triangles, base_color=(0.95, 0.55, 0.2, 1.0), name=name)
    return mesh, _truth(truth, name)


def eel(name="eel"):
    def g(s):
        return (0.25 + 0.75 * math.sin(math.pi * min(s, 0.999) ** 0.35) ** 0.6) * (1 - 0.85 * s ** 4)

    body = _Body(-0.5, 1.0, lambda s: 0.03 * g(s), lambda s: 0.042 * g(s),
                 x_off=lambda s: 0.04 * math.sin(2 * math.pi * s))
    bld = _Builder()
    body.build(bld, 80, 16)
    truth = {
        "mk_head": body.center(0.0),
        "mk_tail": body.center(1.0),
        "mk_up": M.add(body.center(0.5), (0.0, 0.0, 0.1)),
    }
    truth.update(_spine_truth(body))
    for side, tag in ((1.0, "L"), (-1.0, "R")):
        s0, s1 = 0.1, 0.13

        def proot(r, side=side, s0=s0, s1=s1):
            s = s0 + (s1 - s0) * r
            c = body.center(s)
            return (c[0] + side * body.a(s) * 0.9, c[1], c[2] - body.b(s) * 0.2)

        mid = proot(0.5)
        direction = (side * 0.05, 0.03, -0.01)

        def pect_fn(r, t, proot=proot, mid=mid, direction=direction):
            off = M.scale(M.sub(proot(r), mid), 1 - 0.8 * t)
            return M.add(M.add(mid, off), M.scale(direction, t))
        bld.plate(pect_fn, 3, 4)
        truth[f"mk_fin_{tag}_root"] = mid
        truth[f"mk_fin_{tag}_tip"] = M.add(mid, direction)
    mesh = Mesh(bld.positions, bld.triangles, base_color=(0.35, 0.45, 0.3, 1.0), name=name)
    return mesh, _truth(truth, name)


def snake(name="snake"):
    def g(s):
        head = 0.25 * math.exp(-((s - 0.04) / 0.035) ** 2)
        neck = 0.85 + head
        return min(1.0, (s / 0.02) ** 0.5 if s < 0.02 else 1.0) * neck * (1 - 0.92 * smoothstep(0.55, 1.0, s))

    body = _Body(-0.5, 1.0, lambda s: 0.03 * g(s), lambda s: 0.027 * g(s),
                 x_off=lambda s: 0.05 * math.sin(1.5 * math.pi * s))
    bld = _Builder()
    body.build(bld, 90, 14)
    truth = {
        "mk_head": body.center(0.0),
        "mk_tail": body.center(1.0),
        "mk_up": M.add(body.center(0.5), (0.0, 0.0, 0.08)),
    }
    truth.update(_spine_truth(body))
    mesh = Mesh(bld.positions, bld.triangles, base_color=(0.4, 0.6, 0.25, 1.0), name=name)
    return mesh, _truth(truth, name)


def worm(name="worm"):
    def g(s):
        ends = min(1.0, (max(s, 1e-4) / 0.06) ** 0.5, (max(1 - s, 1e-4) / 0.06) ** 0.5)
        return (0.85 + 0.15 * abs(math.sin(math.pi * 14 * s))) * ends

    body = _Body(-0.5, 1.0, lambda s: 0.045 * g(s), lambda s: 0.045 * g(s),
                 x_off=lambda s: 0.03 * math.sin(math.pi * s))
    bld = _Builder()
    body.build(bld, 100, 14)
    truth = {
        "mk_head": body.center(0.0),
        "mk_tail": body.center(1.0),
        "mk_up": M.add(body.center(0.5), (0.0, 0.0, 0.1)),
    }
    truth.update(_spine_truth(body))
    mesh = Mesh(bld.positions, bld.triangles, base_color=(0.85, 0.5, 0.55, 1.0), name=name)
    return mesh, _truth(truth, name)


def _tube(bld, pts, radii, ring=8):
    """A closed tube through pts with per-point radius; frames by parallel
    transport so the rings do not twist at bends."""
    n = len(pts)
    tangents = []
    for i in range(n):
        a, b = pts[max(0, i - 1)], pts[min(n - 1, i + 1)]
        tangents.append(M.normalize(M.sub(b, a)))
    ref = (0.0, 0.0, 1.0) if abs(tangents[0][2]) < 0.9 else (1.0, 0.0, 0.0)
    u = M.normalize(M.sub(ref, M.scale(tangents[0], M.dot(ref, tangents[0]))))
    rings = []
    for i in range(n):
        t = tangents[i]
        u = M.normalize(M.sub(u, M.scale(t, M.dot(u, t))))
        v = M.cross(t, u)
        rings.append([bld.v(M.add(pts[i], M.add(M.scale(u, radii[i] * math.cos(2 * math.pi * k / ring)),
                                                 M.scale(v, radii[i] * math.sin(2 * math.pi * k / ring)))))
                      for k in range(ring)])
    start = bld.v(M.sub(pts[0], M.scale(tangents[0], radii[0] * 0.5)))
    end = bld.v(M.add(pts[-1], M.scale(tangents[-1], radii[-1] * 0.5)))
    for k in range(ring):
        k1 = (k + 1) % ring
        bld.triangles.append((start, rings[0][k1], rings[0][k]))
        bld.triangles.append((end, rings[-1][k], rings[-1][k1]))
    for r0, r1 in zip(rings, rings[1:]):
        for k in range(ring):
            k1 = (k + 1) % ring
            bld.quad(r0[k], r0[k1], r1[k1], r1[k])


def _leg_path(root, knee, tip, n=18):
    """Points along a leg that arches through the knee: two quadratic Bezier
    halves joined at the knee, so the knee is the highest point."""
    out = []
    a_ctrl = M.lerp(root, (knee[0], knee[1], root[2] + (knee[2] - root[2]) * 1.15), 0.6)
    b_ctrl = M.lerp(tip, (knee[0], knee[1], knee[2]), 0.75)

    def bez(p0, c, p1, t):
        return M.add(M.add(M.scale(p0, (1 - t) ** 2), M.scale(c, 2 * (1 - t) * t)), M.scale(p1, t * t))
    half = n // 2
    for i in range(half):
        out.append(bez(root, a_ctrl, knee, i / half))
    for i in range(half + 1):
        out.append(bez(knee, b_ctrl, tip, i / half))
    return out


# Leg placement per pair, front to back: where the root sits along the
# cephalothorax (fraction), the leg's heading from straight out to the side
# (degrees, negative = toward the head) and its reach (BL).
_LEG_LAYOUT = {
    3: [(0.25, -40.0, 0.55), (0.5, 0.0, 0.5), (0.75, 40.0, 0.6)],
    4: [(0.2, -55.0, 0.8), (0.4, -20.0, 0.7), (0.6, 15.0, 0.68), (0.8, 45.0, 0.78)],
    5: [(0.15, -60.0, 0.6), (0.33, -30.0, 0.62), (0.5, 0.0, 0.62), (0.67, 30.0, 0.62), (0.85, 55.0, 0.6)],
}
GROUND_Z = -0.24


def spider(pairs=4, leg_scale=1.0, name="spider"):
    """Cephalothorax + abdomen + `pairs` pairs of arched legs standing on a
    flat ground at z = GROUND_Z. Body length (head to abdomen tip) is 1 BL."""
    ceph = _Body(-0.5, 0.42, lambda s: 0.13 * math.sin(math.pi * min(max(s, 0.02), 0.98)) ** 0.5,
                 lambda s: 0.085 * math.sin(math.pi * min(max(s, 0.02), 0.98)) ** 0.5)
    abd = _Body(-0.1, 0.6, lambda s: 0.19 * math.sin(math.pi * min(max(s, 0.02), 0.98)) ** 0.6,
                lambda s: 0.16 * math.sin(math.pi * min(max(s, 0.02), 0.98)) ** 0.6,
                z_off=lambda s: 0.04 * math.sin(math.pi * s))
    bld = _Builder()
    ceph.build(bld, 18, 18)
    abd.build(bld, 22, 18)
    truth = {
        "mk_head": (0.0, -0.5, 0.0),
        "mk_tail": abd.center(1.0),
        "mk_spine_1": (0.0, -0.25, 0.0),
        "mk_spine_2": (0.0, 0.0, 0.02),
        "mk_spine_3": abd.center(0.58),
        "mk_up": (0.0, 0.0, 0.3),
        "mk_ground": (0.0, 0.0, GROUND_Z),
    }
    for k, (f, heading, reach) in enumerate(_LEG_LAYOUT[pairs]):
        reach *= leg_scale
        s = 0.15 + 0.7 * f
        c = ceph.center(s)
        for side, tag in ((1.0, "L"), (-1.0, "R")):
            ang = math.radians(heading)
            out = (side * math.cos(ang), math.sin(ang), 0.0)   # +X is the creature's left
            root = (c[0] + side * ceph.a(s) * 0.85, c[1], c[2] - ceph.b(s) * 0.2)
            knee = M.add(root, M.add(M.scale(out, reach * 0.38), (0.0, 0.0, 0.2 * leg_scale ** 0.5)))
            tip = M.add(root, M.scale(out, reach))
            tip = (tip[0], tip[1], GROUND_Z)
            path = _leg_path(root, knee, tip)
            radii = [0.022 - 0.015 * i / (len(path) - 1) for i in range(len(path))]
            _tube(bld, path, radii)
            leg = f"leg_{tag}{k + 1}"
            truth[f"mk_{leg}_root"] = root
            truth[f"mk_{leg}_knee"] = knee
            truth[f"mk_{leg}_tip"] = tip
    mesh = Mesh(bld.positions, bld.triangles, base_color=(0.3, 0.25, 0.2, 1.0), name=name)
    return mesh, _truth(truth, name)


LEGGED = {"spider", "spider_long", "insect", "crab"}


def _truth(markers, name):
    return {
        "name": name,
        "body_length": 1.0,
        "markers": {k: [round(c, 6) for c in v] for k, v in sorted(markers.items())},
    }


# --- shapes that are neither a long body nor a body on legs (generic) -------------

def _ellipsoid(bld, c, r, nu=16, nv=10, squash_bottom=1.0):
    """A closed ellipsoid at c with radii r = (rx, ry, rz); the lower half's
    height is scaled by squash_bottom (a slime sitting on the ground)."""
    top = bld.v((c[0], c[1], c[2] + r[2]))
    bottom = bld.v((c[0], c[1], c[2] - r[2] * squash_bottom))
    rings = []
    for j in range(1, nv):
        th = math.pi * j / nv
        z = math.cos(th)
        k = squash_bottom if z < 0 else 1.0
        rings.append([bld.v((c[0] + r[0] * math.sin(th) * math.cos(2 * math.pi * i / nu),
                             c[1] + r[1] * math.sin(th) * math.sin(2 * math.pi * i / nu),
                             c[2] + r[2] * z * k)) for i in range(nu)])
    for i in range(nu):
        i1 = (i + 1) % nu
        bld.triangles.append((top, rings[0][i], rings[0][i1]))
        bld.triangles.append((bottom, rings[-1][i1], rings[-1][i]))
    for r0, r1 in zip(rings, rings[1:]):
        for i in range(nu):
            i1 = (i + 1) % nu
            bld.quad(r0[i], r1[i], r1[i1], r0[i1])


def _generic_truth(name, base, top, limbs, height):
    """True trunk ends (base on the ground, top) and limb tips; generic shapes
    are 1 BL tall or long, whichever is larger."""
    t = {"mk_head": base, "mk_tail": top}
    for k, tip in enumerate(limbs, 1):
        t[f"mk_limb_{k:02d}_tip"] = tip
    out = _truth(t, name)
    out["body"] = "generic"
    out["height"] = height
    return out


def slime(name="slime"):
    """A blob sitting on the ground: no long axis, no limbs."""
    bld = _Builder()
    _ellipsoid(bld, (0.0, 0.0, 0.32), (0.5, 0.45, 0.4), nu=24, nv=14, squash_bottom=0.8)
    return Mesh(bld.positions, bld.triangles, name=name), \
        _generic_truth(name, (0.0, 0.0, 0.0), (0.0, 0.0, 0.72), [], 0.72)


def mushroom(name="mushroom"):
    """A stem standing up with a wide cap on top."""
    bld = _Builder()
    stem = [(0.0, 0.0, 0.02 + 0.5 * k / 10) for k in range(11)]
    _tube(bld, stem, [0.12 - 0.02 * k / 10 for k in range(11)], ring=12)
    _ellipsoid(bld, (0.0, 0.0, 0.6), (0.5, 0.5, 0.22), nu=24, nv=12, squash_bottom=0.35)
    return Mesh(bld.positions, bld.triangles, name=name), \
        _generic_truth(name, (0.0, 0.0, 0.0), (0.0, 0.0, 0.82), [], 0.82)


def plant(name="plant"):
    """A curved stem with a round head and two leaves near the ground (a
    potted-plant character)."""
    bld = _Builder()
    stem = [(0.04 * math.sin(math.pi * k / 12), 0.0, 0.02 + 0.6 * k / 12) for k in range(13)]
    _tube(bld, stem, [0.05] * 13, ring=10)
    _ellipsoid(bld, (0.0, 0.0, 0.78), (0.2, 0.2, 0.2), nu=18, nv=10)
    tips = []
    for side in (1.0, -1.0):
        leaf = [(side * (0.04 + 0.32 * k / 8), 0.0, 0.12 + 0.12 * math.sin(math.pi * k / 8) - 0.04 * k / 8)
                for k in range(9)]
        _tube(bld, leaf, [0.05 * (1.0 - 0.7 * k / 8) for k in range(9)], ring=8)
        tips.append(leaf[-1])
    return Mesh(bld.positions, bld.triangles, name=name), \
        _generic_truth(name, (0.0, 0.0, 0.0), (0.0, 0.0, 0.98), tips, 0.98)


def octopus(arms=8, name="octopus"):
    """A round head on arms that spread out over the ground."""
    bld = _Builder()
    _ellipsoid(bld, (0.0, 0.0, 0.42), (0.22, 0.22, 0.26), nu=20, nv=12)
    tips = []
    for k in range(arms):
        a = 2 * math.pi * (k + 0.5) / arms
        d = (math.cos(a), math.sin(a))
        arm = []
        for i in range(13):
            t = i / 12
            r = 0.08 + 0.4 * t
            z = 0.26 * (1.0 - t) ** 2 + 0.03
            arm.append((d[0] * r, d[1] * r, z))
        _tube(bld, arm, [0.06 * (1.0 - 0.75 * i / 12) for i in range(13)], ring=8)
        tips.append(arm[-1])
    return Mesh(bld.positions, bld.triangles, name=name), \
        _generic_truth(name, (0.0, 0.0, 0.0), (0.0, 0.0, 0.68), tips, 0.68)


# --- four-legged animals (spec-quadruped) ------------------------------------------

def _limb(bld, pts, r0, r1, ring=10):
    n = len(pts)
    _tube(bld, pts, [r0 + (r1 - r0) * k / (n - 1) for k in range(n)], ring=ring)


def _polyline(points, per=6):
    out = []
    for a, b in zip(points, points[1:]):
        for k in range(per):
            out.append(M.lerp(a, b, k / per))
    out.append(points[-1])
    return out


def dog(name="dog"):
    """Body along Y (head at -Y), four legs standing under it (front: elbow
    back, wrist; hind: knee forward, hock back), neck up to a head, a tail.
    1 BL from nose to tail tip."""
    bld = _Builder()
    # body: shoulders at y=-0.2, hips at y=0.15, height ~0.42
    body = [(0.0, -0.26 + 0.5 * k / 12, 0.42 + 0.02 * math.sin(math.pi * k / 12)) for k in range(13)]
    _tube(bld, body, [0.11 + 0.02 * math.sin(math.pi * k / 12) for k in range(13)], ring=14)
    neck = _polyline([(0.0, -0.25, 0.46), (0.0, -0.33, 0.58), (0.0, -0.38, 0.64)], 4)
    _limb(bld, neck, 0.08, 0.065)
    _ellipsoid(bld, (0.0, -0.42, 0.66), (0.07, 0.1, 0.07), nu=14, nv=8)
    nose = (0.0, -0.5, 0.64)
    tail = _polyline([(0.0, 0.25, 0.46), (0.0, 0.36, 0.52), (0.0, 0.48, 0.56)], 4)
    _limb(bld, tail, 0.035, 0.015)
    legs, m = {}, {}
    for side, x in (("L", 0.07), ("R", -0.07)):
        # front: shoulder, elbow (back), wrist, paw (fore)
        fr = [(x, -0.2, 0.4), (x, -0.17, 0.25), (x, -0.19, 0.08), (x, -0.22, 0.0)]
        hd = [(x, 0.15, 0.4), (x, 0.09, 0.25), (x, 0.16, 0.1), (x, 0.15, 0.0)]
        for k, pts in ((1, fr), (2, hd)):
            _limb(bld, _polyline(pts, 5), 0.045, 0.028)
            c = f"leg_{side}{k}"
            m[f"mk_{c}_root"], m[f"mk_{c}_knee"], m[f"mk_{c}_ankle"], m[f"mk_{c}_tip"] = pts
    m.update({"mk_head": nose, "mk_tail": tail[-1], "mk_neck": (0.0, -0.25, 0.46),
              "mk_hips": (0.0, 0.15, 0.42), "mk_shoulders": (0.0, -0.2, 0.42), "mk_ground": (0.0, 0.0, 0.0)})
    out = _truth(m, name)
    out["body"] = "quadruped"
    return Mesh(bld.positions, bld.triangles, name=name), out


def lizard(name="lizard"):
    """Low body along Y, legs sprawled out to the sides (elbows and knees out),
    a long tail; 1 BL from snout to tail tip."""
    bld = _Builder()
    body = [(0.0, -0.3 + 0.4 * k / 12, 0.1) for k in range(13)]
    _tube(bld, body, [0.06 + 0.015 * math.sin(math.pi * k / 12) for k in range(13)], ring=12)
    _ellipsoid(bld, (0.0, -0.36, 0.1), (0.05, 0.08, 0.04), nu=14, nv=8)
    tail = _polyline([(0.0, 0.1, 0.1), (0.0, 0.3, 0.07), (0.0, 0.52, 0.04)], 6)
    _limb(bld, tail, 0.045, 0.01)
    m = {}
    for side, sx in (("L", 1.0), ("R", -1.0)):
        fr = [(sx * 0.05, -0.2, 0.1), (sx * 0.14, -0.2, 0.13), (sx * 0.17, -0.22, 0.02), (sx * 0.19, -0.26, 0.0)]
        hd = [(sx * 0.05, 0.06, 0.1), (sx * 0.15, 0.06, 0.13), (sx * 0.19, 0.08, 0.02), (sx * 0.22, 0.12, 0.0)]
        for k, pts in ((1, fr), (2, hd)):
            _limb(bld, _polyline(pts, 5), 0.025, 0.015)
            c = f"leg_{side}{k}"
            m[f"mk_{c}_root"], m[f"mk_{c}_knee"], m[f"mk_{c}_ankle"], m[f"mk_{c}_tip"] = pts
    m.update({"mk_head": (0.0, -0.44, 0.1), "mk_tail": tail[-1], "mk_ground": (0.0, 0.0, 0.0)})
    out = _truth(m, name)
    out["body"] = "quadruped"
    return Mesh(bld.positions, bld.triangles, name=name), out


def person(name="person", fingers=False):
    """A person in a T-pose: 1.7 tall, facing -Y, arms straight out along X,
    feet on the ground with the toes forward, a round head. With fingers,
    each hand gets a palm, four spread fingers and a thumb toward the front."""
    bld = _Builder()
    torso = [(0.0, 0.0, 0.92 + 0.5 * k / 10) for k in range(11)]
    _tube(bld, torso, [0.13 + 0.03 * math.sin(math.pi * k / 10) for k in range(11)], ring=14)
    _limb(bld, _polyline([(0.0, 0.0, 1.42), (0.0, 0.0, 1.5)], 3), 0.05, 0.05)
    _ellipsoid(bld, (0.0, -0.01, 1.6), (0.09, 0.1, 0.11), nu=14, nv=10)
    m = {}
    for side, sx in (("L", 1.0), ("R", -1.0)):
        arm = [(sx * 0.17, 0.0, 1.38), (sx * 0.45, 0.01, 1.38), (sx * 0.7, 0.0, 1.38), (sx * 0.86, 0.0, 1.38)]
        _limb(bld, _polyline(arm, 6), 0.045, 0.03)
        if fingers:
            _ellipsoid(bld, (sx * 0.9, 0.0, 1.38), (0.05, 0.05, 0.016), nu=12, nv=6)
            for k, fy in enumerate((-0.06, -0.02, 0.02, 0.06)):
                f = [(sx * 0.92, fy * 0.6, 1.38), (sx * 0.97, fy, 1.38), (sx * 1.02, fy * 1.1, 1.38)]
                _limb(bld, _polyline(f, 4), 0.011, 0.008)
                m[f"mk_finger_{side}{k + 1}_tip"] = f[-1]
            th = [(sx * 0.89, -0.04, 1.38), (sx * 0.935, -0.085, 1.38), (sx * 0.975, -0.12, 1.38)]
            _limb(bld, _polyline(th, 4), 0.012, 0.009)
            m[f"mk_finger_{side}0_tip"] = th[-1]
        leg = [(sx * 0.09, 0.0, 0.92), (sx * 0.1, -0.01, 0.48), (sx * 0.1, 0.02, 0.08), (sx * 0.1, -0.16, 0.0)]
        _limb(bld, _polyline(leg[:3], 6), 0.065, 0.04)
        _limb(bld, _polyline([leg[2], (sx * 0.1, 0.02, 0.03), leg[3]], 3), 0.045, 0.03)
        for k, pts in ((1, arm), (2, leg)):
            c = f"leg_{side}{k}"
            m[f"mk_{c}_root"], m[f"mk_{c}_knee"], m[f"mk_{c}_ankle"], m[f"mk_{c}_tip"] = pts
    m.update({"mk_head": (0.0, -0.01, 1.71), "mk_tail": (0.0, 0.0, 0.92), "mk_ground": (0.0, 0.0, 0.0)})
    out = _truth(m, name)
    out["body"] = "humanoid"
    return Mesh(bld.positions, bld.triangles, name=name), out


KINDS = {
    "fish": fish,
    "fish_nodorsal": lambda: fish(dorsal=False, ventral=False, name="fish_nodorsal"),
    "eel": eel,
    "snake": snake,
    "worm": worm,
    "spider": spider,
    "spider_long": lambda: spider(leg_scale=1.5, name="spider_long"),
    "insect": lambda: spider(pairs=3, name="insect"),
    "crab": lambda: spider(pairs=5, name="crab"),
    "slime": slime,
    "mushroom": mushroom,
    "plant": plant,
    "octopus": octopus,
    "dog": dog,
    "lizard": lizard,
    "person": person,
    "person_hands": lambda: person(name="person_hands", fingers=True),
}
QUADRUPED_KINDS = ("dog", "lizard")
HUMANOID_KINDS = ("person", "person_hands")
GENERIC_KINDS = ("slime", "mushroom", "plant", "octopus")


def make(kind):
    if kind not in KINDS:
        raise ValueError(f"unknown creature {kind!r}; choose from {', '.join(KINDS)}")
    return KINDS[kind]()
