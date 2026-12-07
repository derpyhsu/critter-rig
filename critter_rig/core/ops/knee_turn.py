"""knee_turn: turn knees from their rest side toward the belly.

A standing spider's knees rise above its legs. Lying on its back, its folded
legs should rise above its belly instead, or the knees go through the floor.
This op only says which way the knees point; legs.plant bends the legs.
"""

from .. import params as P
from .base import ramp, register_op

PARAMS = [
    P.target("legs", P.LEG_TARGETS),
    P.Param("amount", "number", default=1.0, minimum=0, maximum=1,
            doc="0 knees on their rest side (up), 1 knees toward the belly."),
    P.Param("outward", "number", default=0.75, minimum=0, maximum=1,
            doc="How much the turned knees also lean out from the body. 0: straight to the "
                "belly (the legs a body is lying on)."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
]


@register_op("knee_turn", PARAMS, "returning",
             "Turn knees toward the belly side (legs folded on a creature lying on its back).")
def evaluate(ctx, p, frame):
    r = ramp(p, ctx, frame)
    if r == 0.0:
        return {}
    return {"knee:" + c: (r * p["amount"], p["outward"]) for c in ctx.skeleton.leg_chains(p["target"]) or []}
