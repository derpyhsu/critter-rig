"""Turn an evaluation (per-frame deltas) into per-joint local poses.

local rotation    = rest rotation * delta rotation (delta in the bone's frame)
local translation = rest translation + delta.loc * body length (root only moves)
local scale       = root: delta.scale; other bones: see below

Bone scale (bulge): glTF and engines always pass a parent's scale to its
children, but a spine bone's scale is a local swelling and must not enlarge the
tail behind it. A non-root bone's scale is therefore taken as uniform and
applied about the middle of its segment (where its skin weights peak). Each
bone's intended placement is then a similarity transform (rotation, uniform
scale, translation) in root space, and the local TRS that reproduces it
exactly is parent^-1 * own. Children keep their size and position; nothing
leaks. Root scale (squash, grow) still passes to everything, as intended.
`scale_leak` checks that this holds.
"""

import math

from .core import mathutil as M

_I3 = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def _uniform(s):
    return (abs(s[0] * s[1] * s[2])) ** (1.0 / 3.0)


def _segments(rig):
    """Length of each bone along its local Y (to the next bone in its chain)."""
    joints = rig.joints
    nxt = {}
    for i, j in enumerate(joints):
        if j.parent is not None and joints[j.parent].chain == j.chain:
            nxt[j.parent] = i
    out = []
    for i, j in enumerate(joints):
        if i in nxt:
            out.append(M.dist(j.pos, joints[nxt[i]].pos))
        elif j.parent is not None and joints[j.parent].chain == j.chain:
            out.append(M.dist(j.pos, joints[j.parent].pos))
        else:
            out.append(0.0)
    return out


def _mul(r, v):
    return M.mat3_vec(r, v)


def _transpose(r):
    return tuple(tuple(r[c][k] for c in range(3)) for k in range(3))





def _solve(evaluation, rig):
    """Per frame: local (t, q, s) for each joint, plus the intended placement
    (sigma, R, t) of every non-root joint in root space."""
    bl = rig.body_length
    joints = rig.joints
    rest = [rig.rest_local(i) for i in range(len(joints))]
    seg = _segments(rig)
    frames = []
    for f in range(len(evaluation.frames)):
        local, placed = [None] * len(joints), [None] * len(joints)
        unscaled = [None] * len(joints)   # (rotation, head) in root space, no bone scale
        for i, j in enumerate(joints):
            d = evaluation.delta(f, j.name)
            t_rest, q_rest = rest[i]
            q = M.quat_normalize(M.quat_mul(
                q_rest, M.euler_xyz_to_quat(*(math.radians(a) for a in d.rot))))
            t = M.add(t_rest, M.scale(tuple(d.loc), bl))
            if j.parent is None:
                local[i] = (t, q, tuple(d.scale))
                placed[i] = (1.0, _I3, (0.0, 0.0, 0.0))   # root space itself
                unscaled[i] = (_I3, (0.0, 0.0, 0.0))
                continue
            sp, rp, tp_scaled = placed[j.parent]
            gp_r, gp_t = unscaled[j.parent]
            r = M.mat3_mul(gp_r, M.quat_to_mat3(q))
            head = M.add(gp_t, _mul(gp_r, t))
            unscaled[i] = (r, head)
            sigma = _uniform(d.scale)
            half = _mul(r, (0.0, seg[i] / 2.0, 0.0))
            t_world = M.sub(head, M.scale(half, sigma - 1.0))   # scale about the segment middle
            placed[i] = (sigma, r, t_world)
            # local = placed(parent)^-1 * placed(self); rotations are unchanged.
            t_local = M.scale(_mul(_transpose(rp), M.sub(t_world, tp_scaled)), 1.0 / sp)
            local[i] = (t_local, q, (sigma / sp,) * 3)
        frames.append((local, placed))
    return frames


def joint_poses(evaluation, rig):
    """[(joint index, [(t, q, s) per frame])] for every joint."""
    frames = _solve(evaluation, rig)
    return [(i, [fr[0][i] for fr in frames]) for i in range(len(rig.joints))]


def scale_leak(evaluation, rig):
    """Rebuild every bone the way an engine does (parent * local TRS) and compare
    with the intended placement: own rotation, own scale only. Returns the
    largest difference (0.03 = 3%) and 'bone @ frame'."""
    joints = rig.joints
    bl = rig.body_length or 1.0
    solved = _solve(evaluation, rig)
    # Rebuild from what is written to the file: joints without a channel keep
    # their rest translation and unit scale, as an engine would.
    exported = {(j, prop): vals for j, prop, _, vals in
                channels(evaluation, rig, poses=[(i, [fr[0][i] for fr in solved])
                                                 for i in range(len(joints))])}
    worst, where = 0.0, ""
    for f, (local, placed) in enumerate(solved):
        built = [None] * len(joints)
        for i, j in enumerate(joints):
            if j.parent is None:
                built[i] = (_I3, (0.0, 0.0, 0.0))
                continue
            t = exported.get((i, "translation"), [rig.rest_local(i)[0]] * (f + 1))[f]
            q = exported[(i, "rotation")][f]
            s = exported.get((i, "scale"), [(1.0, 1.0, 1.0)] * (f + 1))[f]
            pl, pt = built[j.parent]
            lin = M.mat3_mul(pl, tuple(tuple(c * s[k] for k, c in enumerate(row))
                                       for row in M.quat_to_mat3(q)))
            built[i] = (lin, M.add(pt, _mul(pl, t)))
            own = evaluation.delta(f, j.name).scale
            sigma, r, t_want = placed[i]
            want = tuple(tuple(r[a][b] * own[b] for b in range(3)) for a in range(3))
            e = max(max(abs(lin[a][b] - want[a][b]) for a in range(3) for b in range(3)),
                    M.dist(built[i][1], t_want) / bl)
            if e > worst:
                worst, where = e, f"{j.name} @ {f}"
    return worst, where


def channels(evaluation, rig, reduce=None, poses=None):
    """glTF channels for one clip. Rotation for every joint; translation and
    scale for the root, and for any other joint whose translation leaves its
    rest value or whose scale leaves 1 (bulge and its compensation).

    reduce: optional callable(times, values, kind) -> (times, values).
    """
    fps = evaluation.clip["fps"]
    times = [f / fps for f in range(len(evaluation.frames))]
    out = []
    eps = 1e-9 * (rig.body_length or 1.0)
    for i, frames in poses or joint_poses(evaluation, rig):
        props = [("rotation", [q for _, q, _ in frames])]
        trans = [t for t, _, _ in frames]
        scales = [s for _, _, s in frames]
        rest_t = rig.rest_local(i)[0]
        is_root = rig.joints[i].parent is None
        if is_root or any(M.dist(t, rest_t) > eps for t in trans):
            props.append(("translation", trans))
        if is_root or any(abs(c - 1.0) > 1e-9 for s in scales for c in s):
            props.append(("scale", scales))
        for prop, values in props:
            tt, vv = (times, values) if reduce is None else reduce(times, values, prop)
            out.append((i, prop, list(tt), list(vv)))
    return out
