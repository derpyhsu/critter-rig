"""reach: lift or move one or more feet to an offset (spec-v0.2-legs §7.2).

Raise the front legs in a threat display, wave a leg, strike, or shift a foot
to a new spot. The offset is in BL, creature space, from the leg's rest
foothold (or, with units "leg", in the leg's own length). With follow > 0 the raised foot moves with the body (a body that
lunges carries its raised legs along); with follow = 0 it stays put in the
world. The other legs stay planted.
"""

from .. import params as P
from .base import ramp, register_op

PARAMS = [
    P.target("legs_front", P.LEG_TARGETS),
    P.Param("offset", "vec3", required=True, minimum=-2, maximum=2,
            doc="Where the foot goes, [x, y, z] BL from its rest foothold, creature space "
                "(head -Y, up +Z, left +X). x is mirrored for right legs, so [0.1, 0, 0] "
                "moves every foot outward."),
    P.Param("units", "enum", default="bl", values=("bl", "leg"),
            doc="bl: offset in body lengths. leg: offset in that leg's own length, so the same "
                "clip lifts a spider's long legs and a beetle's short ones the same visible amount "
                "([0, 0, 0.5] raises each foot by half its leg)."),
    P.Param("follow", "number", default=1.0, minimum=0, maximum=1,
            doc="1: the moved foot rides with the body. 0: it stays put in the world "
                "(a foot stepping to a new spot on the ground)."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
]


def side_offset(chain, offset):
    """x is 'outward' in the clip: flip it for right legs (-X)."""
    x, y, z = offset
    return (x if chain[4] == "L" else -x, y, z)


@register_op("reach", PARAMS, "returning",
             "Move feet to an offset (lift, wave, strike, shift a foot). IK bends the knees; "
             "other legs stay planted.")
def evaluate(ctx, p, frame):
    r = ramp(p, ctx, frame)
    if r == 0.0:
        return {}
    out = {}
    for chain in ctx.skeleton.leg_chains(p["target"]) or []:
        x, y, z = side_offset(chain, p["offset"])
        if p["units"] == "leg":
            if chain not in ctx.skeleton.reach:
                continue
            k = ctx.skeleton.reach[chain][1]
            x, y, z = x * k, y * k, z * k
        out["limb:" + chain] = (x * r, y * r, z * r, p["follow"] * r)
    return out
