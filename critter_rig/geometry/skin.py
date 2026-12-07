"""PREVIEW skinning: distance-based weights from the rig's centerline and fin
segments.

This is not Blender's bone-heat weighting. It exists so the whole pipeline
(markers -> rig -> clips -> glb) can be seen without Blender. Production
weights come from the bpy layer (spec §7.4).
"""

import math

from ..core import mathutil as M
from ..core.curves import smoothstep
from . import rig as rigmod

PREVIEW_ONLY = True
N_BINS = 40


class Weights:
    def __init__(self, joints, weights, notes):
        self.joints = joints     # per vertex: 4 joint indices
        self.weights = weights   # per vertex: 4 floats summing to 1
        self.notes = notes


def _segment_param(p, a, b):
    ab = M.sub(b, a)
    ll = M.dot(ab, ab)
    t = 0.0 if ll == 0 else max(0.0, min(1.0, M.dot(M.sub(p, a), ab) / ll))
    return t, M.dist(p, M.add(a, M.scale(ab, t)))


def _fast_projector(line):
    """Project onto a coarser copy of the centerline for speed."""
    step = max(1, len(line) // 120)
    coarse = line[::step]
    if coarse[-1] is not line[-1]:
        coarse.append(line[-1])
    return lambda p: rigmod.project(coarse, p)


def compute(mesh, rig, max_influences=4, min_weight=0.01, smooth_radius_bl=0.04):
    joints = rig.joints
    spine = [i for i, j in enumerate(joints) if j.chain == "spine"]
    n = len(spine)
    proj = _fast_projector(rig.centerline)

    fins = {}
    for i, j in enumerate(joints):
        if j.chain not in ("root", "spine"):
            fins.setdefault(j.chain, []).append(i)
    fin_segments = {}
    for chain, idx in fins.items():
        fin_segments[chain] = (joints[idx[0]].pos, _fin_tip(rig, chain, idx, joints))

    # Pass 1: where along the body each vertex sits, and how far out.
    sp = [proj(p) for p in mesh.positions]
    bins = [[] for _ in range(N_BINS)]
    for s, d in sp:
        bins[min(N_BINS - 1, int(s * N_BINS))].append(d)
    radius = []
    for b in bins:
        b.sort()
        radius.append(b[len(b) // 2] if b else 0.0)
    for k in range(N_BINS):
        if radius[k] == 0.0:
            radius[k] = max(radius) * 0.2

    # Pass 2: raw weights per vertex.
    raw = []
    fin_counts = {c: 0 for c in fins}
    bl = rig.body_length
    for p, (s, d) in zip(mesh.positions, sp):
        r_body = radius[min(N_BINS - 1, int(s * N_BINS))]
        w = {}
        # How far outside the body surface (0 inside .. 1 clearly outside).
        # Every factor is continuous in the vertex position, so weights never
        # jump between neighbouring vertices (no tearing where fins meet body).
        outside = smoothstep(1.0 * r_body, 1.3 * r_body + 0.004 * bl, d)
        best = None
        if fin_segments and outside > 0.0:
            for chain, (a, b) in fin_segments.items():
                t, df = _segment_param(p, a, b)
                length = M.dist(a, b)
                near = 1.0 - smoothstep(0.6 * length, 0.9 * length + 0.02 * bl, df)
                wf = outside * near * smoothstep(0.0, 0.35, t)
                if wf > 0.0 and (best is None or wf > best[1]):
                    best = (chain, wf, t)
        if best is not None:
            chain, wf, t = best
            if wf > 0.5:
                fin_counts[chain] += 1
            _hat(w, fins[chain], t, wf)
            _hat(w, spine, s, 1.0 - wf)
        else:
            _hat(w, spine, s, 1.0)
        raw.append(w)

    # Pass 3: smooth along the surface where weights change abruptly (fin
    # roots, tail fin), so neighbouring vertices never flip between bones.
    raw, smoothed = _smooth(raw, mesh, bl, smooth_radius_bl)
    out_j, out_w = [], []
    for w in raw:
        js, ws = _top(w, max_influences, min_weight)
        out_j.append(js)
        out_w.append(ws)
    notes = ["preview skinning (distance based, not Blender bone heat)",
             f"weights smoothed along the surface at {smoothed} vertices"]
    notes += [f"{c}: {k} vertices" for c, k in sorted(fin_counts.items())]
    return Weights(out_j, out_w, notes)


def weld(positions, body_length):
    """Map vertices at the same position (UV or normal seams) to one id."""
    q = 1e-5 * (body_length or 1.0)
    ids, seen = [], {}
    for p in positions:
        key = (round(p[0] / q), round(p[1] / q), round(p[2] / q))
        ids.append(seen.setdefault(key, len(seen)))
    return ids, len(seen)


def edges(mesh, ids):
    """Unique edges between welded vertex ids."""
    out = set()
    for tri in mesh.triangles:
        a, b, c = (ids[i] for i in tri)
        for x, y in ((a, b), (b, c), (c, a)):
            if x != y:
                out.add((x, y) if x < y else (y, x))
    return out


def _smooth(raw, mesh, bl, radius_bl):
    """Diffuse weights over the mesh graph near abrupt changes.

    Only vertices within reach of an edge whose weights differ by more than
    0.25 move; the rest of the body keeps its tent weights. The number of
    passes follows the mesh density so the blend spans about radius_bl.
    """
    if radius_bl <= 0 or not mesh.triangles:
        return raw, 0
    ids, n = weld(mesh.positions, bl)
    pos = [None] * n
    merged = [dict() for _ in range(n)]
    count = [0] * n
    for v, i in enumerate(ids):
        pos[i] = mesh.positions[v]
        count[i] += 1
        for k, x in raw[v].items():
            merged[i][k] = merged[i].get(k, 0.0) + x
    for i in range(n):
        if count[i] > 1:
            merged[i] = {k: x / count[i] for k, x in merged[i].items()}
    es = edges(mesh, ids)
    nbr = [[] for _ in range(n)]
    lengths = []
    for a, b in es:
        nbr[a].append(b)
        nbr[b].append(a)
        lengths.append(M.dist(pos[a], pos[b]))
    lengths.sort()
    e = lengths[len(lengths) // 2] or 1e-9
    passes = int(min(60, max(2, math.ceil(2.0 * (radius_bl * bl / e) ** 2))))

    def jump(a, b):
        wa, wb = merged[a], merged[b]
        return max(abs(wa.get(k, 0.0) - wb.get(k, 0.0)) for k in set(wa) | set(wb))

    active = {x for a, b in es if jump(a, b) > 0.25 for x in (a, b)}
    ring = set(active)
    for _ in range(passes):             # grow by as many rings as passes
        ring = {y for x in ring for y in nbr[x]} - active
        active |= ring
    active = sorted(active)
    for _ in range(passes):
        new = {}
        for i in active:
            ns = nbr[i]
            if not ns:
                continue
            acc = {}
            for j in ns:
                for k, x in merged[j].items():
                    acc[k] = acc.get(k, 0.0) + x
            inv = 0.5 / len(ns)
            w = {k: 0.5 * x for k, x in merged[i].items()}
            for k, x in acc.items():
                w[k] = w.get(k, 0.0) + x * inv
            new[i] = w
        for i, w in new.items():
            merged[i] = w
    return [merged[i] for i in ids], len(active)


def gradient(mesh, weights, body_length):
    """Steepest weight change along any edge, per body length, and where.
    1/value is the shortest distance (in BL) over which a bone's influence
    goes from 0 to 1."""
    ids, _ = weld(mesh.positions, body_length)
    first = {}
    for v, i in enumerate(ids):
        first.setdefault(i, v)
    worst, where = 0.0, None
    for a, b in edges(mesh, ids):
        va, vb = first[a], first[b]
        length = M.dist(mesh.positions[va], mesh.positions[vb]) / (body_length or 1.0)
        if length <= 0:
            continue
        wa = dict(zip(weights.joints[va], weights.weights[va]))
        wb = dict(zip(weights.joints[vb], weights.weights[vb]))
        j = max(abs(wa.get(k, 0.0) - wb.get(k, 0.0)) for k in set(wa) | set(wb))
        g = j / length
        if g > worst:
            worst, where = g, va
    return worst, where


def _fin_tip(rig, chain, idx, joints):
    """Tip of a fin chain: the last bone's end. Joints only store heads, so
    extend the last bone by the per-bone length."""
    seg = rig.skeleton.lengths.get(chain, 0.0) * rig.body_length / len(idx)
    last = joints[idx[-1]]
    return M.add(last.pos, M.scale(M.mat3_column(last.rot, 1), seg))


def _hat(w, idx, s, total):
    """Spread `total` over a chain with tent functions centered on bone mids."""
    n = len(idx)
    x = s * n - 0.5
    b = int(math.floor(x))
    f = x - b
    if b < 0:
        w[idx[0]] = w.get(idx[0], 0.0) + total
    elif b >= n - 1:
        w[idx[-1]] = w.get(idx[-1], 0.0) + total
    else:
        w[idx[b]] = w.get(idx[b], 0.0) + total * (1 - f)
        w[idx[b + 1]] = w.get(idx[b + 1], 0.0) + total * f


def _top(w, k, min_weight):
    items = sorted(w.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
    items = [(j, v) for j, v in items if v >= min_weight] or items[:1]
    total = sum(v for _, v in items)
    items = [(j, v / total) for j, v in items]
    while len(items) < 4:
        items.append((0, 0.0))
    return [j for j, _ in items], [v for _, v in items]
