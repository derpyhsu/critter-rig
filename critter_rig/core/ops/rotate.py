from .. import params as P
from .base import AXIS_INDEX, Delta, chain_weight, ramp, register_op

PARAMS = [
    P.target("root"),
    P.Param("axis", "enum", required=True, values=P.AXES),
    P.Param("angle", "number", required=True, minimum=-360, maximum=360,
            doc="Degrees, applied to every targeted bone (times its span weight)."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
    P.SPAN, P.FALLOFF, P.AMP_PROFILE,
]


@register_op("rotate", PARAMS, "returning",
             "Rotate the root or each bone of a chain by the same angle.")
def evaluate(ctx, p, frame):
    r = ramp(p, ctx, frame)
    if r == 0.0:
        return {}
    axis = AXIS_INDEX[p["axis"]]
    out = {}
    for b in ctx.skeleton.resolve(p["target"]):
        w = chain_weight(p, b)
        if w == 0.0:
            continue
        d = Delta()
        d.rot[axis] = p["angle"] * w * r
        out[b.name] = d
    return out
