"""Two-bone IK, solved analytically (spec-v0.2-legs §7.3).

Pure functions on plain tuples, no bpy. Used to bake legs: the foot target
for each frame goes in, the knee position and the two segment frames come
out, and those become ordinary bone rotations in the exported clip.

Conventions (spec-v0.2-legs §4.2): a segment's local +Y runs from its root to
its end, local +Z points to the side the knee bulges out to (the pole), local
+X = Y x Z is the hinge axis the knee bends about.
"""

import math

from . import mathutil as M

EPS = 1e-9


class Solution:
    __slots__ = ("knee", "tip", "reached", "miss")

    def __init__(self, knee, tip, reached, miss):
        self.knee = knee          # knee position
        self.tip = tip            # where the foot actually ends up
        self.reached = reached    # False when the target was out of reach
        self.miss = miss          # distance from tip to the requested target


def _perpendicular(v, axis):
    """Part of v at right angles to a unit axis, normalized; None if parallel."""
    p = M.sub(v, M.scale(axis, M.dot(v, axis)))
    n = M.norm(p)
    return None if n < EPS else M.scale(p, 1.0 / n)


def two_bone(root, l1, l2, target, pole, fallback_pole=(0.0, 0.0, 1.0)):
    """Place the knee so the chain root -(l1)- knee -(l2)- tip reaches target.

    pole: a direction; the knee bends toward it (its part at right angles to
    root->target is used). A target closer than |l1 - l2| or farther than
    l1 + l2 cannot be reached: the chain points at it as far as it can go
    (fully folded or fully straight) and `reached` is False.
    """
    if l1 <= 0 or l2 <= 0:
        raise ValueError("segment lengths must be positive")
    to = M.sub(target, root)
    d_req = M.norm(to)
    if d_req < EPS:
        # Target on the root: any direction is as good; fold toward the pole.
        axis = M.normalize(pole) if M.norm(pole) > EPS else fallback_pole
        to = M.scale(axis, -1.0)
        d_req = 0.0
    axis = M.scale(to, 1.0 / max(M.norm(to), EPS))
    d_min, d_max = abs(l1 - l2), l1 + l2
    reached = d_min - 1e-9 <= d_req <= d_max + 1e-9
    d = min(max(d_req, d_min), d_max)

    side = _perpendicular(pole, axis) or _perpendicular(fallback_pole, axis) \
        or _perpendicular((1.0, 0.0, 0.0), axis)
    if d < EPS:
        a, h = 0.0, l1
    else:
        a = (l1 * l1 - l2 * l2 + d * d) / (2.0 * d)
        h = math.sqrt(max(l1 * l1 - a * a, 0.0))
    knee = M.add(root, M.add(M.scale(axis, a), M.scale(side, h)))
    tip = M.add(root, M.scale(axis, d))
    return Solution(knee, tip, reached, M.dist(tip, target))


def segment_frame(start, end, pole):
    """World rotation (columns X, Y, Z) of a segment: Y along it, Z toward the
    pole side, X = Y x Z (the hinge)."""
    y = M.normalize(M.sub(end, start))
    z = _perpendicular(pole, y) or _perpendicular((0.0, 0.0, 1.0), y) \
        or _perpendicular((1.0, 0.0, 0.0), y)
    x = M.cross(y, z)
    return M.mat3_from_columns(x, y, z)


def leg_frames(root, knee, tip, pole):
    """World rotations (upper, lower) for a two-segment leg that share one
    hinge: X = the knee's axis, normal to the plane of root, knee and tip; Y
    along each segment; Z = X x Y (toward the knee side for the upper
    segment). The rest pose and every IK pose use this, so a leg only ever
    turns about its hinge and never twists along its length.

    Taking Z from the pole per segment instead breaks down when a segment
    points almost along the pole (a short thigh rising steeply to a high
    knee): the projection is tiny and its sign flips, giving 180 degree
    twists that wring the mesh."""
    a, b = M.sub(knee, root), M.sub(tip, knee)
    x = M.cross(b, a)
    scale = M.norm(a) * M.norm(b)
    if M.norm(x) <= 1e-6 * max(scale, EPS):          # straight leg: use the pole
        x = M.cross(M.sub(tip, root), pole)
        if M.norm(x) < EPS:
            x = M.cross(M.sub(tip, root), (0.0, 0.0, 1.0))
            if M.norm(x) < EPS:
                x = (1.0, 0.0, 0.0)
    x = M.normalize(x)
    out = []
    for seg in (a, b):
        y = M.normalize(seg)
        xx = M.normalize(M.sub(x, M.scale(y, M.dot(x, y))))
        out.append(M.mat3_from_columns(xx, y, M.cross(xx, y)))
    return out[0], out[1]


def knee_side(root, knee, tip):
    """Unit direction the knee bulges out to, at right angles to root->tip.
    None for a straight leg."""
    axis = M.sub(tip, root)
    if M.norm(axis) < EPS:
        return None
    return _perpendicular(M.sub(knee, root), M.normalize(axis))
