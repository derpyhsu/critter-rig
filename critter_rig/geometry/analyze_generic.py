"""The fallback for shapes that are neither one long body nor a body on legs
(spec-generic): a slime, a mushroom, a plant, an octopus, a prop with a
face. Finds a trunk and limbs from the shape alone, so any model gets a rig.

Steps (all on area-weighted surface samples, pure Python):

1. Up is trusted from the file; the long horizontal axis (PCA) is creature Y.
2. Voxelize: cells the surface passes through, then everything the outside
   cannot reach by flooding in from the border is solid.
3. Base: the solid cell nearest the bottom middle (where the shape stands).
4. Walk the solid from the base (Dijkstra over neighbouring cells). Cut the
   walk into bands of equal distance; each connected piece of a band is a node.
   A node's parent is the piece of the band before it that it touches most.
   This gives a tree that follows the shape: one branch per arm, leaf, tentacle.
5. Trunk: from the base, always into the heaviest branch, to its end. Every
   other branch long enough to move on its own is a limb, followed the same way
   from where it leaves the trunk.

Markers out: mk_head (the base) .. mk_spine_1..3 .. mk_tail (the trunk's end),
mk_up, and per limb mk_limb_NN_root, mk_limb_NN_p1.., mk_limb_NN_tip.
"""

import heapq
import math

from ..core import mathutil as M
from .analyze import Analysis, _principal_2d, sample_surface, edge_points

GRID = 44              # cells along the model's largest extent
BAND = 1.5             # band width of the walk, in cells
LIMB_MIN = 0.18        # a branch this long (share of the trunk's size) moves on its own
LIMB_MAX = 12
LIMB_POINTS = 4        # points per limb marker polyline (root .. tip)
TRUNK_POINTS = 5       # head, spine_1..3, tail
NEIGHBOURS = [(dx, dy, dz) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)
              if (dx, dy, dz) != (0, 0, 0)]


def _frame(pts):
    """Creature frame: origin at the bottom middle, Z the file's up, Y the
    long horizontal axis, X = Y x Z."""
    c = tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))
    flat = [(p[0] - c[0], p[1] - c[1]) for p in pts]
    (a1, a2), l1, l2 = _principal_2d(flat)
    y = (a1, a2, 0.0)
    z = (0.0, 0.0, 1.0)
    x = M.cross(y, z)
    zmin = min(p[2] for p in pts)
    return {"origin": (c[0], c[1], zmin), "x": x, "y": y, "z": z}, l2 > 0.6 * l1


LONG_BODY = 1.8        # a shape this many times longer than wide and tall is a long body (fish, snake)


def elongation(mesh):
    """Length along the long horizontal axis over the larger of width and
    height. Fish, eels and snakes are 2.5 and up; blobs, plants and
    octopuses about 1."""
    pts = sample_surface(mesh, 3000)
    frame, _ = _frame(pts)
    o = frame["origin"]
    ext = []
    for ax in ("x", "y", "z"):
        vals = [M.dot(M.sub(p, o), frame[ax]) for p in pts]
        ext.append(max(vals) - min(vals))
    return ext[1] / max(ext[0], ext[2], 1e-12)


def _voxelize(coords, size):
    h = size / GRID
    lo = [min(p[i] for p in coords) - 2 * h for i in range(3)]
    dims = [int((max(p[i] for p in coords) - lo[i]) / h) + 3 for i in range(3)]

    def cell(p):
        return tuple(min(dims[i] - 1, max(0, int((p[i] - lo[i]) / h))) for i in range(3))
    shell = set()
    for p in coords:
        shell.add(cell(p))
    # close pinholes between samples: a cell with shell on both sides
    grown = set(shell)
    for (i, j, k) in shell:
        for d in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
            q = (i + 2 * d[0], j + 2 * d[1], k + 2 * d[2])
            if q in shell:
                grown.add((i + d[0], j + d[1], k + d[2]))
    shell = grown
    outside = set()
    stack = [(0, 0, 0)]
    while stack:
        q = stack.pop()
        if q in outside or q in shell:
            continue
        if not all(0 <= q[i] < dims[i] for i in range(3)):
            continue
        outside.add(q)
        i, j, k = q
        stack.extend(((i + 1, j, k), (i - 1, j, k), (i, j + 1, k), (i, j - 1, k), (i, j, k + 1), (i, j, k - 1)))
    solid = {(i, j, k) for i in range(dims[0]) for j in range(dims[1]) for k in range(dims[2])
             if (i, j, k) not in outside}

    def center(q):
        return tuple(lo[i] + (q[i] + 0.5) * h for i in range(3))
    return solid, center, h


def _walk(solid, seed):
    dist = {seed: 0.0}
    heap = [(0.0, seed)]
    while heap:
        d, q = heapq.heappop(heap)
        if d > dist[q]:
            continue
        for dx, dy, dz in NEIGHBOURS:
            r = (q[0] + dx, q[1] + dy, q[2] + dz)
            if r in solid:
                nd = d + math.sqrt(dx * dx + dy * dy + dz * dz)
                if nd < dist.get(r, math.inf):
                    dist[r] = nd
                    heapq.heappush(heap, (nd, r))
    return dist


def _tree(dist):
    """Nodes (bands' connected pieces) and their parents."""
    band = {q: int(d / BAND) for q, d in dist.items()}
    by_band = {}
    for q, b in band.items():
        by_band.setdefault(b, []).append(q)
    node_of, nodes = {}, []
    for b in sorted(by_band):
        cells = set(by_band[b])
        while cells:
            start = cells.pop()
            piece, stack = [start], [start]
            while stack:
                q = stack.pop()
                for dx, dy, dz in NEIGHBOURS:
                    r = (q[0] + dx, q[1] + dy, q[2] + dz)
                    if r in cells:
                        cells.discard(r)
                        piece.append(r)
                        stack.append(r)
            for q in piece:
                node_of[q] = len(nodes)
            nodes.append({"band": b, "cells": piece, "parent": None, "children": []})
    for n, node in enumerate(nodes):
        if node["band"] == 0:
            continue
        touch = {}
        for q in node["cells"]:
            for dx, dy, dz in NEIGHBOURS:
                r = (q[0] + dx, q[1] + dy, q[2] + dz)
                m = node_of.get(r)
                if m is not None and nodes[m]["band"] == node["band"] - 1:
                    touch[m] = touch.get(m, 0) + 1
        if touch:
            p = max(touch, key=lambda m: (touch[m], -m))
            node["parent"] = p
            nodes[p]["children"].append(n)
    return nodes


def _measure(nodes, center):
    """Per node: centroid, subtree cell count, and how far the subtree reaches
    (in bands) below it."""
    for node in nodes:
        cs = [center(q) for q in node["cells"]]
        node["pos"] = tuple(sum(c[i] for c in cs) / len(cs) for i in range(3))
    for n in sorted(range(len(nodes)), key=lambda m: -nodes[m]["band"]):
        node = nodes[n]
        node["mass"] = len(node["cells"]) + sum(nodes[c]["mass"] for c in node["children"])
        node["depth"] = 1 + max((nodes[c]["depth"] for c in node["children"]), default=0)


def _heaviest_path(nodes, start):
    path = [start]
    while nodes[path[-1]]["children"]:
        path.append(max(nodes[path[-1]]["children"], key=lambda c: (nodes[c]["mass"], -c)))
    return path


def _resample(points, n):
    """n points evenly along a polyline (by length)."""
    seg = [M.dist(a, b) for a, b in zip(points, points[1:])]
    total = sum(seg)
    if total < 1e-12:
        return [points[0]] * n
    out = []
    for k in range(n):
        want = total * k / (n - 1)
        acc = 0.0
        for (a, b), s in zip(zip(points, points[1:]), seg):
            if acc + s >= want or s == seg[-1] and b is points[-1]:
                t = 0.0 if s == 0 else min(1.0, (want - acc) / s)
                out.append(M.lerp(a, b, t))
                break
            acc += s
        else:
            out.append(points[-1])
    return out


def _length(points):
    return sum(M.dist(a, b) for a, b in zip(points, points[1:]))


def _smooth(points, rounds=2):
    pts = list(points)
    for _ in range(rounds):
        pts = [pts[0]] + [M.scale(M.add(M.add(a, b), M.add(b, c)), 0.25)
                          for a, b, c in zip(pts, pts[1:], pts[2:])] + [pts[-1]]
    return pts


def analyze(mesh, up=(0.0, 0.0, 1.0)):
    notes = ["generic shape: trunk and limbs found from the shape (spec-generic)"]
    pts = sample_surface(mesh)
    frame, weak = _frame(pts)
    o = frame["origin"]

    def to_c(p):
        d = M.sub(p, o)
        return (M.dot(d, frame["x"]), M.dot(d, frame["y"]), M.dot(d, frame["z"]))
    P = mesh.positions
    bb = max(max(p[i] for p in P) - min(p[i] for p in P) for i in range(3))
    coords = [to_c(p) for p in pts + edge_points(mesh, bb / GRID / 2)]
    size = max(max(p[i] for p in coords) - min(p[i] for p in coords) for i in range(3))
    solid, center, h = _voxelize(coords, size)
    # Base: the solid cell nearest the bottom middle.
    seed = min(solid, key=lambda q: M.dist(center(q), (0.0, 0.0, 0.0)))
    dist = _walk(solid, seed)
    nodes = _tree(dist)
    _measure(nodes, center)
    root = next(n for n, node in enumerate(nodes) if node["band"] == 0 and seed in node["cells"])

    trunk = _heaviest_path(nodes, root)
    trunk_pts = [nodes[n]["pos"] for n in trunk]
    # The trunk starts on the ground under the base and ends at the shape's
    # far surface, not at the last band's middle.
    trunk_pts[0] = (trunk_pts[0][0], trunk_pts[0][1], 0.0)
    trunk_pts = _smooth(trunk_pts)
    trunk_len = _length(trunk_pts)
    limbs = []
    on_trunk = set(trunk)
    for i, n in enumerate(trunk):
        for c in nodes[n]["children"]:
            if c in on_trunk:
                continue
            # How far the branch goes on past the trunk, by the walk (bands),
            # not by its centroids: where a band breaks up into pieces at a
            # round body's surface, a piece sits far from the middle but goes
            # nowhere.
            reach = nodes[c]["depth"] * BAND * h
            if reach < LIMB_MIN * max(trunk_len, size * 0.5):
                continue
            # The limb starts where it leaves the trunk (its first piece),
            # not at the trunk's middle: its bones and weights stay out of
            # the body.
            path = _heaviest_path(nodes, c)
            if len(path) < 2:
                path = [n] + path
            limbs.append((i, _smooth([nodes[m]["pos"] for m in path]), nodes[c]["mass"]))
    limbs.sort(key=lambda t: -t[2])
    if len(limbs) > LIMB_MAX:
        notes.append(f"{len(limbs)} limbs found; the {LIMB_MAX} biggest get bones")
        limbs = limbs[:LIMB_MAX]
    # Number limbs around the trunk, from the base up, then by angle: stable
    # names (limb_01 ..) for the same model.
    def order(t):
        i, p, _ = t
        tip = p[-1]
        return (round(i / max(1, len(trunk)) * 4), math.atan2(tip[1], tip[0]))
    limbs.sort(key=order)

    markers = {}

    def put(name, p, conf=0.7):
        markers[name] = {"pos": tuple(p), "confidence": conf, "confirmed": False}
    tp = _resample(trunk_pts, TRUNK_POINTS)
    put("mk_generic", tp[0], 1.0)      # tells the rig: trunk and limbs, no gait
    put("mk_head", tp[0])
    for k in range(1, TRUNK_POINTS - 1):
        put(f"mk_spine_{k}", tp[k])
    put("mk_tail", tp[-1])
    mid = tp[TRUNK_POINTS // 2]
    put("mk_up", M.add(mid, (0.0, -0.25 * size, 0.0)) if _upright(tp) else M.add(mid, (0.0, 0.0, 0.25 * size)))
    for k, (_, p, _) in enumerate(limbs, 1):
        lp = _resample(p, LIMB_POINTS)
        put(f"mk_limb_{k:02d}_root", lp[0])
        for j in range(1, LIMB_POINTS - 1):
            put(f"mk_limb_{k:02d}_p{j}", lp[j])
        put(f"mk_limb_{k:02d}_tip", lp[-1])
    shape = "upright" if _upright(tp) else "lying"
    notes.append(f"trunk {shape}, {trunk_len / size:.2f} of the model's size; {len(limbs)} limbs")
    if weak:
        notes.append("no long horizontal axis: front and back are a guess")
    an = Analysis({k: list(v) for k, v in frame.items()}, markers, max(size, trunk_len), notes,
                  {"cells": len(solid), "nodes": len(nodes), "voxel": h})
    an.body = "generic"
    return an


def _upright(tp):
    d = M.sub(tp[-1], tp[0])
    return abs(d[2]) >= 0.7 * M.norm(d)
