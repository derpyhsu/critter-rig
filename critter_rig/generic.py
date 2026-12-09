"""Generic shapes on the ground (spec-generic §6.1).

A limb that rests on the ground in the model (an octopus's arm, a plant's
low leaf) must not swing down through it, nor the trunk bend into it. After a clip is evaluated, each
limb bone whose far end would go below its floor is turned up (about its
own pitch axis) just enough to stay on it. The points kept up are the
bone's own vertices (the ones it weights most), each bone turned as a rigid
piece: a limb lying on the ground stays on it, a raised one can drop down to
it, not through.
"""

import math

from . import pose
from .core import mathutil as M
from .core.ops.base import Delta
from .legs import _root_xf, _to_world

FLOOR_TOL = 0.002      # BL below its floor before a limb point counts as through the ground
SEARCH_DEG = 120.0
SEARCH_STEPS = 14
POINTS_PER_BONE = 40   # a bone's surface, thinned out


class _OneFrame:
    """An evaluation's single frame, for pose._solve."""

    def __init__(self, ev, f):
        self.frames = [ev.frames[f]]

    def delta(self, _, bone):
        return self.frames[0].get(bone) or Delta()


def floors(rig, ground, mesh=None, weights=None):
    """Per limb chain: (joint indices, per bone the rest points to keep up,
    per bone their floor). With a mesh and weights the points are the
    bone's own vertices (those it weights most): its surface, not its
    centre line, stays above the ground. Without, the bone's far end."""
    out = {}
    own = {}
    if mesh is not None and weights is not None:
        for v, (js, ws) in enumerate(zip(weights.joints, weights.weights)):
            k = max(range(len(ws)), key=lambda n: ws[n])
            own.setdefault(js[k], []).append(mesh.positions[v])
    from .geometry.rig import point_at
    chains = [("spine", point_at(rig.centerline, 1.0))] if own else []
    chains += [(c, info["tip"]) for c, info in sorted(rig.limbs.items())]
    for chain, tip in chains:
        idx = [i for i, j in enumerate(rig.joints) if j.chain == chain]
        ends = [rig.joints[i].pos for i in idx[1:]] + [tip]
        pts, fl = [], []
        for i, e in zip(idx, ends):
            p = own.get(i) or [e]
            # only the part ahead of the bone's head: behind it the skin
            # blends with the parent and does not turn with this bone
            j = rig.joints[i]
            y = M.mat3_column(j.rot, 1)
            ahead = [q for q in p if M.dot(M.sub(q, j.pos), y) >= 0.0]
            p = ahead or [e]
            if len(p) > POINTS_PER_BONE:
                step = len(p) / POINTS_PER_BONE
                p = [p[int(k * step)] for k in range(POINTS_PER_BONE)] + [min(p, key=lambda q: q[2])]
            pts.append(p)
            # never above where it rests: a point below the ground at rest
            # (a scan's sagging edge) may stay there
            fl.append(min(ground, min(q[2] for q in p)) if own.get(i) else ground)
        if not own:
            heights = [rig.joints[idx[0]].pos[2] - ground] + [e[2] - ground for e in ends]
            clear = max(0.0, min(heights))
            fl = [ground + min(max(0.0, e[2] - ground), clear) for e in ends]
        out[chain] = (idx, pts, fl)
    return out


def _end_world(placed, local_root, rig, i, end):
    sigma, r, t = placed[i]
    j = rig.joints[i]
    off = M.mat3_vec(M.mat3_transpose(j.rot), M.sub(end, j.pos))
    p = M.add(t, M.scale(M.mat3_vec(r, off), sigma))
    return _to_world(_root_xf(local_root), p)


def _low_z(placed, local_root, rig, i, points):
    return min(_end_world(placed, local_root, rig, i, q)[2] for q in points)


def _end_z(ev, f, rig, i, points):
    local, placed = pose._solve(_OneFrame(ev, f), rig)[0]
    return _low_z(placed, local[0], rig, i, points)


def _floor_now(ev, f, z_min, ground):
    """A floor shrinks with the whole creature (spawn pops in from tiny)."""
    root = ev.frames[f].get("root")
    sz = root.scale[2] if root is not None else 1.0
    return ground + (z_min - ground) * sz


def _lift(ev, f, rig, turn, i, points, z_min):
    """Turn bone `turn` about its pitch axis, as little as it takes, so the
    points of bone i clear z_min; if no turn clears them, the turn that
    lifts them most. Returns True when cleared."""
    name = rig.joints[turn].name
    d = ev.frames[f].get(name) or Delta()
    ev.frames[f][name] = d
    base = d.rot[0]
    z0 = _end_z(ev, f, rig, i, points)
    best = None
    for sign in (1.0, -1.0):
        d.rot[0] = base + sign * SEARCH_DEG
        if _end_z(ev, f, rig, i, points) < z_min:
            continue
        lo, hi = 0.0, SEARCH_DEG
        for _ in range(SEARCH_STEPS):
            mid = 0.5 * (lo + hi)
            d.rot[0] = base + sign * mid
            if _end_z(ev, f, rig, i, points) >= z_min:
                hi = mid
            else:
                lo = mid
        if best is None or hi < abs(best):
            best = sign * hi
    if best is not None:
        d.rot[0] = base + best
        return True
    tries = [k * 5.0 for k in range(-int(SEARCH_DEG / 5), int(SEARCH_DEG / 5) + 1)]

    def low(a):
        d.rot[0] = base + a
        return _end_z(ev, f, rig, i, points)
    best = max(tries, key=lambda a: (round(low(a), 9), -abs(a)))
    d.rot[0] = base + (best if low(best) > z0 else 0.0)
    return False


def keep_above(ev, rig, ground, mesh=None, weights=None):
    """Turn trunk and limb bones up where they would go through the floor:
    the bone itself first, then (if it cannot) the bones above it in its
    chain. Returns how many bone-frames were lifted."""
    if not rig.limbs and mesh is None:
        return 0
    fl = floors(rig, ground, mesh, weights)
    lifted = 0
    for f in range(len(ev.frames)):
        for chain, (idx, ends, floor) in fl.items():
            for k, (i, points, z_rest) in enumerate(zip(idx, ends, floor)):
                z_min = _floor_now(ev, f, z_rest, ground)
                if _end_z(ev, f, rig, i, points) >= z_min - 1e-9:
                    continue
                lifted += 1
                for turn in [i] + idx[:k][::-1]:
                    if _lift(ev, f, rig, turn, i, points, z_min):
                        break
    return lifted


def ground_check(ev, rig, ground, mesh=None, weights=None):
    """Deepest a limb point (bone end) goes below its floor, in BL."""
    if not rig.limbs and mesh is None:
        return {"ok": True, "value": "no limbs"}
    fl = floors(rig, ground, mesh, weights)
    worst, where = 0.0, None
    for f in range(len(ev.frames)):
        local, placed = pose._solve(_OneFrame(ev, f), rig)[0]
        for chain, (idx, ends, floor) in fl.items():
            for i, end, z_rest in zip(idx, ends, floor):
                z_min = _floor_now(ev, f, z_rest, ground)
                below = (z_min - _low_z(placed, local[0], rig, i, end)) / rig.body_length
                if below > worst:
                    worst, where = below, f"{rig.joints[i].name} @ {f}"
    value = f"{worst:.4f} / {FLOOR_TOL} BL" + (f" ({where})" if where and worst > FLOOR_TOL else "")
    return {"ok": worst <= FLOOR_TOL, "value": value}
