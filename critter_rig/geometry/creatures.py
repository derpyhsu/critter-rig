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


def _truth(markers, name):
    return {
        "name": name,
        "body_length": 1.0,
        "markers": {k: [round(c, 6) for c in v] for k, v in sorted(markers.items())},
    }


KINDS = {
    "fish": fish,
    "fish_nodorsal": lambda: fish(dorsal=False, ventral=False, name="fish_nodorsal"),
    "eel": eel,
    "snake": snake,
    "worm": worm,
}


def make(kind):
    if kind not in KINDS:
        raise ValueError(f"unknown creature {kind!r}; choose from {', '.join(KINDS)}")
    return KINDS[kind]()
