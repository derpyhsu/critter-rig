"""Four-legged animals (spec-quadruped): a dog, a cat, a lizard, a horse.

Finds four feet on the ground, a head and maybe a tail, and writes the same
markers a legged creature has (legs leg_L1/R1 front, leg_L2/R2 hind, each
with root, knee, ankle and tip), with a body line that runs from the nose
over the neck, back and tail. The legged rig, IK, gait and checks then work
as they do for insects.

Steps (shared with the generic analysis, spec-generic):

1. Frame and solid voxels as for any shape (up from the file, long axis Y).
2. Depth of every solid cell (steps to the outside); the deepest cell is the
   core, inside the chest or belly.
3. Walk from the core; band pieces make a tree. Its leaves are the far ends
   of the shape; a leaf counts if its branch runs on long enough before it
   joins a longer one (persistence).
4. Feet: the far ends near the ground. Exactly four, two per side, or this
   is not a four-legged animal (None).
5. Head and tail: the far ends not on the ground, front and back. The
   end that is thicker on average is the head (tails taper).
6. Per leg: its root is where the path from the core to the foot leaves the
   thick body; knee and ankle are the two bends of the rest of it.
"""

import math
from collections import deque

from ..core import mathutil as M
from .analyze import Analysis, sample_surface, edge_points
from . import analyze_generic as G

GRID = 64
PERSIST = 0.12        # a far end counts if its branch runs this share of the size on its own...
PERSIST_H = 0.15      # ...or this share of the height (short legs on a long body: pig, sheep)
FOOT_HEIGHT = 0.12    # a far end this low (share of the height) is a foot
SPINE_POINTS = 9
FOOT_MAX = {"1": 0.3, "2": 0.4}   # the last leg bone's largest share of the leg (front, hind)
ROOT_UP = 0.85      # a leg root sits this share of the way up from the belly to the back
KNEE_BEND = 0.08    # a knee stands off the root-tip line at least this share of the leg
ROOT_SIDE = 0.85    # a leg root keeps at least this share of the leg's sideways offset
N_SAMPLES = 40000
EXTRA_SIDE = 0.1      # a far end this far off the midline (share of the size)...
STUB_SHARE = 0.3      # head/tail: a far end this much shorter than the other is a stub...
STUB_REACH = 2.0      # ...and not the head if the other sticks out this much further past the feet
STUB_UP = 0.4         # ...held at least this share of the height off the ground
EXTRA_LONG = 0.6      # ...and this long (share of a leg) is a limb, not an ear      # mk_head, mk_spine_1..7, mk_tail


def _depth(solid):
    depth = {}
    q = deque()
    for c in solid:
        i, j, k = c
        if any((i + a, j + b, k + d) not in solid
               for a, b, d in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))):
            depth[c] = 1
            q.append(c)
    while q:
        c = q.popleft()
        i, j, k = c
        for a, b, d in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
            n = (i + a, j + b, k + d)
            if n in solid and n not in depth:
                depth[n] = depth[c] + 1
                q.append(n)
    return depth


def _far_ends(nodes, root, min_bands):
    """Leaves whose own branch is at least min_bands long before it joins a
    longer one: (leaf, junction)."""
    far = {}            # node -> (deepest band below it, the leaf there)
    for n in sorted(range(len(nodes)), key=lambda m: -nodes[m]["band"]):
        node = nodes[n]
        best = (node["band"], n)
        for c in node["children"]:
            if far[c][0] > best[0]:
                best = far[c]
        far[n] = best
    out = []
    for n, node in enumerate(nodes):
        if node["children"]:
            continue
        a = n
        while nodes[a]["parent"] is not None:
            p = nodes[a]["parent"]
            if far[p][1] != n:
                break
            a = p
        junction = nodes[a]["parent"] if nodes[a]["parent"] is not None else a
        if nodes[n]["band"] - nodes[junction]["band"] >= min_bands:
            out.append((n, junction))
    return out


def _path(nodes, leaf):
    """Node indices from the root to the leaf."""
    out = [leaf]
    while nodes[out[-1]]["parent"] is not None:
        out.append(nodes[out[-1]]["parent"])
    return out[::-1]


def _bends(pts):
    """Two points that split a polyline into the three pieces closest to
    straight (knee, ankle); for a near-straight leg, the 45% and 80% points."""
    n = len(pts)
    if n < 5:
        return M.lerp(pts[0], pts[-1], 0.45), M.lerp(pts[0], pts[-1], 0.8)

    def dev(a, b):
        worst = 0.0
        for k in range(a, b + 1):
            ab = M.sub(pts[b], pts[a])
            ll = M.dot(ab, ab) or 1e-12
            t = max(0.0, min(1.0, M.dot(M.sub(pts[k], pts[a]), ab) / ll))
            worst = max(worst, M.dist(pts[k], M.add(pts[a], M.scale(ab, t))))
        return worst
    best = None
    for i in range(1, n - 3):
        for j in range(i + 1, n - 1):
            e = max(dev(0, i), dev(i, j), dev(j, n - 1))
            if best is None or e < best[0]:
                best = (e, i, j)
    straight = dev(0, n - 1)
    if straight < 0.04 * G._length(pts) or best is None:
        return M.lerp(pts[0], pts[-1], 0.45), M.lerp(pts[0], pts[-1], 0.8)
    return pts[best[1]], pts[best[2]]


def _bend_knee(leg, back):
    """A leg that stands nearly straight in the model has no knee direction
    to read: bend it toward the back (front leg: elbow) or the front (hind
    leg: stifle) by KNEE_BEND of the leg's length; the ankle keeps its place
    along the shin."""
    root, knee, tip = leg["root"], leg["knee"], leg["tip"]
    axis = M.sub(tip, root)
    length = M.norm(axis)
    if length < 1e-9:
        return
    u = M.scale(axis, 1.0 / length)
    t = max(0.2, min(0.8, M.dot(M.sub(knee, root), u) / length))
    on_line = M.add(root, M.scale(axis, t))
    # the side the knee should point to: along +Y (back) or -Y (front),
    # square to the leg
    want = (0.0, 1.0 if back else -1.0, 0.0)
    want = M.sub(want, M.scale(u, M.dot(want, u)))
    if M.norm(want) < 1e-6:
        return
    want = M.normalize(want)
    off = M.dot(M.sub(knee, on_line), want)
    if off >= KNEE_BEND * length or (not back and off <= -KNEE_BEND * length):
        # a clear bend the right way is the model's; a hind leg's clear bend
        # either way too (a horse's visible hind bend is its hock, pointing
        # back). A front elbow never bends forward.
        return
    old_knee = knee
    leg["knee"] = M.add(on_line, M.scale(want, KNEE_BEND * length))
    # move the ankle with the shin
    ak = M.sub(leg["ankle"], old_knee)
    s = M.dot(ak, M.sub(tip, old_knee)) / max(1e-9, M.dot(M.sub(tip, old_knee), M.sub(tip, old_knee)))
    s = max(0.1, min(0.9, s))
    leg["ankle"] = M.lerp(leg["knee"], tip, s)


def _bbox_size(mesh):
    P = mesh.positions
    return max(max(p[i] for p in P) - min(p[i] for p in P) for i in range(3))


def analyze(mesh, up=(0.0, 0.0, 1.0)):
    # dense enough that the finer grid's shell has no holes for the outside to leak through
    pts = sample_surface(mesh, N_SAMPLES)
    frame, _ = G._frame(pts)
    o = frame["origin"]

    def to_c(p):
        d = M.sub(p, o)
        return (M.dot(d, frame["x"]), M.dot(d, frame["y"]), M.dot(d, frame["z"]))
    coords = [to_c(p) for p in pts + edge_points(mesh, _bbox_size(mesh) / GRID / 2)]
    ext = [max(p[i] for p in coords) - min(p[i] for p in coords) for i in range(3)]
    size, height = max(ext), ext[2]
    saved = G.GRID
    G.GRID = GRID
    try:
        solid, center, h = G._voxelize(coords, size)
    finally:
        G.GRID = saved
    depth = _depth(solid)
    core = max(solid, key=lambda q: (depth[q], -abs(center(q)[0]), -q[1]))
    dist = G._walk(solid, core)
    nodes = G._tree(dist)
    G._measure(nodes, center)
    for node in nodes:
        node["depth_max"] = max(depth[q] for q in node["cells"])
    root = next(n for n, node in enumerate(nodes) if core in node["cells"])
    ends = _far_ends(nodes, root, min(PERSIST * size, PERSIST_H * height) / (G.BAND * h))
    feet = [e for e in ends if nodes[e[0]]["pos"][2] <= FOOT_HEIGHT * height]
    if len(feet) != 4:
        return None
    left = [e for e in feet if nodes[e[0]]["pos"][0] > 0]
    right = [e for e in feet if nodes[e[0]]["pos"][0] <= 0]
    if len(left) != 2 or len(right) != 2:
        return None
    others = [e for e in ends if e not in feet]
    # A pair of long limbs held up off the midline (a mantis's raptorial
    # legs) makes it an insect on four walking legs, not a four-legged
    # animal: heads and tails sit on the midline, ears are short.
    def persist(e):
        return nodes[e[0]]["band"] - nodes[e[1]]["band"]
    foot_len = sorted(persist(e) for e in feet)[1:3]
    long_side = [e for e in others if abs(nodes[e[0]]["pos"][0]) > EXTRA_SIDE * size
                 and persist(e) >= EXTRA_LONG * sum(foot_len) / 2]
    if any(nodes[e[0]]["pos"][0] > 0 for e in long_side) and any(nodes[e[0]]["pos"][0] < 0 for e in long_side):
        return None
    notes = ["four-legged: 4 feet on the ground (spec-quadruped)"]

    # Front and back: the head is the thicker far end (a tail tapers). The
    # creature frame has the head toward -Y; flip if it came out at +Y.
    # Thick on average over the outer part, not at its thickest point: a
    # tail is thin all along even where it joins a broad rump (a dog's came
    # out as thick as its head at the root, and it ran backwards).
    def thick(e):
        path = _path(nodes, e[0])
        tail_part = path[int(len(path) * 0.6):]
        return (sum(nodes[n]["depth_max"] for n in tail_part) / len(tail_part),
                max(nodes[n]["depth_max"] for n in tail_part))
    head = tail = None
    if others:
        fronts = sorted(others, key=lambda e: nodes[e[0]]["pos"][1])
        a, b = fronts[0], fronts[-1]
        if a is b:
            head = a
        else:
            head, tail = (a, b) if thick(a) >= thick(b) else (b, a)
            # A broad rump can end in a short stub (the top of a cow's hips)
            # that comes out thicker than a long neck and head. The stub is
            # not the head when the other end is a long branch held up off
            # the ground that sticks out much further past the feet (a
            # lizard's long tail lies on the ground).
            fy = sorted(nodes[e[0]]["pos"][1] for e in feet)
            fz = min(nodes[e[0]]["pos"][2] for e in feet)

            def past_feet(e):
                y = nodes[e[0]]["pos"][1]
                return max(fy[0] - y, y - fy[-1], 0.0)
            if (persist(head) <= STUB_SHARE * persist(tail)
                    and past_feet(tail) >= STUB_REACH * past_feet(head)
                    and nodes[tail[0]]["pos"][2] - fz >= STUB_UP * height):
                head, tail = tail, head
    else:
        return None
    flip = nodes[head[0]]["pos"][1] > nodes[root]["pos"][1]
    if flip:
        frame = {"origin": frame["origin"], "x": M.scale(frame["x"], -1.0), "y": M.scale(frame["y"], -1.0),
                 "z": frame["z"]}

        def fix(p):
            return (-p[0], -p[1], p[2])
    else:
        def fix(p):
            return p
    pos = {n: fix(node["pos"]) for n, node in enumerate(nodes)}

    markers = {}

    def put(name, p, conf=0.8):
        markers[name] = {"pos": tuple(p), "confidence": conf, "confirmed": False}

    # Legs: numbered front (1) to back (2) on each side.
    body_depth = nodes[root]["depth_max"]
    legs = []
    for e in feet:
        path = _path(nodes, e[0])
        line = [pos[n] for n in path]
        # the root: coming up from the foot, the first place as thick as
        # half the body (the leg has gone into it)
        k0 = 0
        for k in range(len(path) - 1, -1, -1):
            if nodes[path[k]]["depth_max"] >= 0.5 * body_depth:
                k0 = k
                break
        # the first thin piece of the leg below it
        k1 = next((k for k in range(k0 + 1, len(path))
                   if nodes[path[k]]["depth_max"] < 0.5 * body_depth), min(k0 + 1, len(path) - 1))
        leg = G._smooth(line[k1:])
        # The hip or shoulder sits inside the body, between where the leg
        # comes out and the thick body above it, at the body's middle height
        # or halfway down to where the leg comes out.
        top = M.lerp(line[k0], line[k1], 0.5)
        # Stay over the leg: a shoulder or hip sits at the body's side,
        # above where the leg comes out. Placed inward (where the walk meets
        # the thick body, often the midline: a pug's hips, a dog's chest),
        # the legs would splay out from the spine like an A and swing about
        # it.
        # where the leg leaves the body; the leg's own mean side if that is
        # near the midline (a pug's hind legs leave its body underneath)
        mean_x = sum(q[0] for q in leg[1:]) / max(1, len(leg) - 1)
        out_x = line[k1][0] if abs(line[k1][0]) >= 0.5 * abs(mean_x) else mean_x
        x = top[0] if top[0] * out_x > 0 and abs(top[0]) >= ROOT_SIDE * abs(out_x) else ROOT_SIDE * out_x
        leg[0] = (x, top[1], 0.5 * (line[k1][2] + pos[root][2]))
        tip = (leg[-1][0], leg[-1][1], 0.0)
        leg[-1] = tip
        legs.append((leg, tip))
    legs.sort(key=lambda t: (t[1][0] <= 0, t[1][1]))       # left front, left hind, right front, right hind
    found = {}
    for (leg, tip), name in zip(legs, ("leg_L1", "leg_L2", "leg_R1", "leg_R2")):
        knee, ankle = _bends(leg)
        found[name] = {"root": leg[0], "knee": knee, "ankle": ankle, "tip": tip}
    # A knee too straight to read bends the way a four-legged animal's does
    # (elbow back, stifle forward). The legs stay where the model has them,
    # so the skin follows them; a model posed mid-stride is evened out by
    # the rig (paired footholds and parent bones), not here.
    for name, leg in found.items():
        _bend_knee(leg, back=(name[5:] == "1"))
    # The last bone (paw, hoof and pastern) is a short piece of the leg: a
    # leg reaching out in a mid-stride model can put its ankle halfway up,
    # and the paw would then flip half the leg. Both feet of a pair get the
    # shorter one's share, at most FOOT_MAX.
    for k in ("1", "2"):
        pair = [found[f"leg_{s}{k}"] for s in "LR"]
        shares = []
        for leg in pair:
            L = (M.dist(leg["root"], leg["knee"]) + M.dist(leg["knee"], leg["ankle"])
                 + M.dist(leg["ankle"], leg["tip"]))
            shares.append((M.dist(leg["ankle"], leg["tip"]) / L if L > 1e-9 else 0.0, L))
        want = min(min(sh for sh, _ in shares), FOOT_MAX[k])
        for leg, (sh, L) in zip(pair, shares):
            if sh > want + 1e-9:
                leg["ankle"] = M.lerp(leg["tip"], leg["ankle"], want / sh)
    for name, leg in found.items():
        for part in ("root", "knee", "ankle", "tip"):
            put(f"mk_{name}_{part}", leg[part])

    # Body line: nose .. core .. tail tip (or the rump).
    head_line = [pos[n] for n in _path(nodes, head[0])][::-1]
    if tail is not None:
        tail_line = [pos[n] for n in _path(nodes, tail[0])][1:]
    else:
        hips = M.scale(M.add(markers["mk_leg_L2_root"]["pos"], markers["mk_leg_R2_root"]["pos"]), 0.5)
        tail_line = [pos[root], (0.0, hips[1] + 0.1 * size, hips[2])]
        notes.append("no tail found: the body line ends past the hips")
    line = G._smooth(head_line + tail_line, rounds=3)
    # A shoulder or hip joint sits high, just under the back: the upper arm
    # and thigh run from there down through the body to the elbow and
    # stifle. Rooted at the belly, the legs are short stubs that barely
    # swing.
    for name in ("leg_L1", "leg_L2", "leg_R1", "leg_R2"):
        r = markers[f"mk_{name}_root"]["pos"]
        back = min(line, key=lambda q: abs(q[1] - r[1]))[2]
        if back > r[2]:
            put(f"mk_{name}_root", (r[0], r[1], r[2] + ROOT_UP * (back - r[2])))
    sp = G._resample(line, SPINE_POINTS)
    put("mk_head", sp[0])
    for k in range(1, SPINE_POINTS - 1):
        put(f"mk_spine_{k}", sp[k])
    put("mk_tail", sp[-1])
    if tail is not None:
        # where the tail leaves the body: going out from the core, the first
        # place thinner than half the body (the rig gives the tail bones of
        # its own from here)
        tp = _path(nodes, tail[0])
        k = next((i for i in range(len(tp)) if nodes[tp[i]]["depth_max"] < 0.5 * body_depth), None)
        if k is not None and 0 < k < len(tp) - 1:
            put("mk_tail_root", pos[tp[k]])
    put("mk_up", M.add(pos[root], (0.0, 0.0, 0.3 * size)))
    put("mk_ground", (0.0, 0.0, 0.0), 1.0)
    put("mk_quadruped", sp[0], 1.0)
    notes.append(f"head and {'tail' if tail else 'no tail'} found; {len(others)} far ends besides the feet")
    an = Analysis({k: list(v) for k, v in frame.items()}, markers, G._length(line), notes,
                  {"cells": len(solid), "nodes": len(nodes)})
    an.body = "quadruped"
    return an
