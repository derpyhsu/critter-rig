"""look: turn or nod the head (spec-v0.2-legs §7.2).

The body chain runs head -> tail and the head bone is its parent, so turning
that bone on its own would swing the whole body behind it. look turns the
first body segment about the joint behind it (the neck) instead: the head
bone turns, the next bone turns back by the same angle, and the root moves
so the neck stays put. The rest of the body does not move.
"""

import math

from .. import params as P
from ..mathutil import (rot_x, rot_y, rot_z, mat3_vec, mat3_mul, mat3_transpose, mat3_column,
                        quat_axis_angle, quat_to_mat3, mat3_to_euler_xyz)
from .base import AXIS_INDEX, Delta, ramp, register_op

PARAMS = [
    P.Param("axis", "enum", default="yaw", values=("yaw", "pitch"),
            doc="yaw: look left (+) or right (-). pitch: look down (+) or up (-)."),
    P.Param("angle", "number", required=True, minimum=-90, maximum=90, doc="Degrees."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
]


@register_op("look", PARAMS, "returning",
             "Turn or nod the head about the neck; the body stays still. Only on bodies split at their joints (3+ body bones, e.g. insects); elsewhere it does nothing.")
def evaluate(ctx, p, frame):
    r = ramp(p, ctx, frame)
    if r == 0.0:
        return {}
    spine = ctx.skeleton.chains.get("spine", [])
    if len(spine) < 3 or not ctx.skeleton.frames:
        # Only a body split at its joints has a head bone of its own; with
        # two bones the first one is half the body (a spider's
        # cephalothorax, legs and all).
        return {}
    a = p["angle"] * r
    axis = AXIS_INDEX[p["axis"]]
    if getattr(ctx.skeleton, "upright", False) and p["axis"] == "yaw":
        # an upright body (a person): the head bone runs down the neck, so
        # turning left and right is about the bone's own length
        axis = AXIS_INDEX["roll"]
    head, neck = spine[0], spine[1]
    d = Delta()
    d.rot[axis] = a
    # The head bone turns about its own start (the front of the head); the
    # neck, d along the bone, moves with it: shift the root back by that much.
    frame, length = ctx.skeleton.frames.get(
        head.name, (((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
                    (neck.u - head.u) * ctx.skeleton.lengths.get("spine", 1.0)))
    rot = rot_x(math.radians(a)) if axis == 0 else rot_z(math.radians(a)) if axis == 2 else \
        rot_y(math.radians(a))
    moved = mat3_vec(rot, (0.0, length, 0.0))
    shift = mat3_vec(frame, (moved[0], moved[1] - length, moved[2]))   # in creature space
    root = Delta()
    root.loc = [-shift[0], -shift[1], -shift[2]]
    # The neck bone turns back about the head's axis (seen in its own frame),
    # so everything behind keeps its rest orientation exactly.
    neck_frame = ctx.skeleton.frames.get(neck.name, (frame, 0.0))[0]
    ax = mat3_vec(mat3_transpose(neck_frame), mat3_column(frame, axis))
    undo = quat_to_mat3(quat_axis_angle(ax, -math.radians(a)))
    back = Delta()
    back.rot = [math.degrees(x) for x in mat3_to_euler_xyz(undo)]
    if getattr(ctx.skeleton, "anchored", False):
        # a four-legged body is put back under the head after the clip is
        # evaluated (quadruped.anchor_body); a root shift here would only
        # push it off its feet, more so on a body that is tipped up or down
        return {head.name: d, neck.name: back}
    return {head.name: d, neck.name: back, "root": root}
