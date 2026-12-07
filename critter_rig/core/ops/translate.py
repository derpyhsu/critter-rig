from .. import params as P
from .base import DIRECTION, Delta, ramp, register_op

PARAMS = [
    P.target("root", ("root",)),
    P.Param("dir", "enum", required=True, values=P.DIRS,
            doc="Direction in creature space."),
    P.Param("amount", "number", required=True, minimum=-5, maximum=5,
            doc="Distance in BL (body lengths)."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
]


@register_op("translate", PARAMS, "returning",
             "Move the whole creature (root only). Clips stay in place by default.")
def evaluate(ctx, p, frame):
    r = ramp(p, ctx, frame)
    if r == 0.0:
        return {}
    d = Delta()
    v = DIRECTION[p["dir"]]
    for i in range(3):
        d.loc[i] = v[i] * p["amount"] * r
    return {"root": d}
