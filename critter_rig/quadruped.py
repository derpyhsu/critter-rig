"""Four-legged animals (spec-quadruped §5.2): keep the body still when the
neck or head moves.

The body line runs nose -> tail and each bone hangs off the one in front, so
bending the neck turns everything behind it: the back, the legs' roots, the
tail. An animal snapping at something keeps its shoulders where they were.
After a clip is evaluated, the root is moved so the anchor bone (the one the
front legs hang from) ends up where the clip's own root motion puts it, as if
the neck and head bends had not happened. The head then moves relative to the
body; the legs stay within reach.
"""

import math

from . import pose
from .core import mathutil as M
from .core.ops.base import Delta
from .generic import _OneFrame


def anchor_index(rig):
    """The body bone the front legs hang from (a humanoid's: the pelvis,
    which the legs hang from; its arms are held up)."""
    for c in (("leg_L2", "leg_R2") if getattr(rig, "humanoid", False) else ("leg_L1", "leg_R1")):
        idx = [i for i, j in enumerate(rig.joints) if j.chain == c]
        if idx:
            return rig.joints[idx[0]].parent
    return None


def anchor_body(ev, rig):
    """Move the root, frame by frame, so the anchor bone sits where the root
    motion alone would put it. Returns the largest correction (degrees)."""
    a = anchor_index(rig)
    if a is None:
        return 0.0
    rest = rig.joints[a]
    bl = rig.body_length
    worst = 0.0
    # What the clip asked of the root, before the anchor: the in_place check
    # looks at this (the head's own pose moving the root is not drift).
    ev.root_asked = []
    for f in range(len(ev.frames)):
        root = ev.frames[f].get("root") or Delta()
        ev.frames[f]["root"] = root
        asked = Delta()
        asked.rot, asked.loc, asked.scale = list(root.rot), list(root.loc), list(root.scale)
        ev.root_asked.append(asked)
        r_ops = M.euler_xyz_to_mat3(*(math.radians(x) for x in root.rot))
        t_ops = M.scale(tuple(root.loc), bl)
        s = tuple(root.scale)
        # the anchor in root space with every bone's delta but no root motion
        saved = (list(root.rot), list(root.loc))
        root.rot, root.loc = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
        _, placed = pose._solve(_OneFrame(ev, f), rig)[0]
        root.rot, root.loc = saved
        _, r_now, t_now = placed[a]
        # want: R' r_now = R_ops r_rest ; t' + R' (s * t_now) = t_ops + R_ops (s * p_rest)
        r_new = M.mat3_mul(M.mat3_mul(r_ops, rest.rot), M.mat3_transpose(r_now))
        want = M.add(t_ops, M.mat3_vec(r_ops, (s[0] * rest.pos[0], s[1] * rest.pos[1], s[2] * rest.pos[2])))
        t_new = M.sub(want, M.mat3_vec(r_new, (s[0] * t_now[0], s[1] * t_now[1], s[2] * t_now[2])))
        root.rot = [math.degrees(x) for x in M.mat3_to_euler_xyz(r_new)]
        root.loc = list(M.scale(t_new, 1.0 / bl))
        worst = max(worst, max(abs(x - y) for x, y in zip(root.rot, saved[0])))
    return worst


SOFT_KNEES = 0.03   # a person's body stands this share of the leg's length lower than the model


def soften_knees(ev, rig):
    """Lower the root of every frame by SOFT_KNEES of the legs' length (a
    humanoid modelled with straight legs has no room to move otherwise)."""
    walk = [c for c, v in rig.legs.items() if not v.get("raised")]
    if not walk:
        return
    reach = rig.skeleton.reach
    drop = SOFT_KNEES * sum(reach[c][1] for c in walk if c in reach) / max(1, len(walk))
    for fr in ev.frames:
        d = fr.get("root") or Delta()
        d.loc[2] -= drop
        fr["root"] = d


RELAXED_FINGERS = 20.0   # degrees a person's finger joints curl at rest


def relax_hands(ev, rig):
    """Fingers curl a little at rest (a hand hanging at the side is not
    flat), on top of whatever the clip asks (grip)."""
    bones = [j.name for j in rig.joints if j.chain.startswith("finger_")]
    for fr in ev.frames:
        for name in bones:
            d = fr.get(name) or Delta()
            d.rot[2] += (1.0 if name[7] == "L" else -1.0) * RELAXED_FINGERS
            fr[name] = d
