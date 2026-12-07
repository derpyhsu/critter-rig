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


def compute(mesh, rig, max_influences=4, min_weight=0.01):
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

    # Pass 2: weights.
    out_j, out_w = [], []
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
        js, ws = _top(w, max_influences, min_weight)
        out_j.append(js)
        out_w.append(ws)
    notes = ["preview skinning (distance based, not Blender bone heat)"]
    notes += [f"{c}: {k} vertices" for c, k in sorted(fin_counts.items())]
    return Weights(out_j, out_w, notes)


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
