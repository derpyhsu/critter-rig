"""grip: curl a hand's fingers into a fist, or open them (spec-humanoid).

Each finger bone bends toward the palm by the angle (the palm faces down in
the T-pose the model is bound in), so a whole finger curls by twice it.
Hands without finger bones are skipped.
"""

from .. import params as P
from .base import Delta, ramp, register_op

PARAMS = [
    P.target("fingers", P.FINGER_TARGETS),
    P.Param("angle", "number", default=75, minimum=-60, maximum=110,
            doc="Degrees each finger joint bends toward the palm: 75 a loose fist, 100 a "
                "tight one, 30 a relaxed hand; negative spreads the fingers back."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
]


@register_op("grip", PARAMS, "returning",
             "Curl the fingers (a fist, a grab, a relaxed hand) or bend them back; "
             "hands without finger bones are skipped.")
def evaluate(ctx, p, frame):
    r = ramp(p, ctx, frame)
    if r == 0.0:
        return {}
    out = {}
    for b in ctx.skeleton.resolve(p["target"]):
        if not b.chain.startswith("finger_"):
            continue
        # the left hand's fingers point to +X, the right hand's to -X: the
        # same turn about the bones' Z axis curls one down and one up
        sign = 1.0 if b.chain[7] == "L" else -1.0
        d = Delta()
        d.rot[2] = sign * p["angle"] * r
        out[b.name] = d
    return out
