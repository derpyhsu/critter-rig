from .. import params as P
from .base import Delta, ramp, register_op

PARAMS = [
    P.target("root", ("root",)),
    P.Param("factor", "factor", required=True,
            doc="Scale reached at the end of 'at': a number or [x, y, z]."),
    P.Param("from", "factor", default=1.0,
            doc="Scale before 'at' (and after a return). Use 0.001, not 0, to pop in."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
]


def _vec(v):
    return list(v) if isinstance(v, list) else [float(v)] * 3


@register_op("scale", PARAMS, "returning",
             "Scale the whole creature: pop-in on spawn, squash on hit.")
def evaluate(ctx, p, frame):
    r = ramp(p, ctx, frame)
    a = _vec(p.get("from", 1.0))
    b = _vec(p["factor"])
    s = [a[i] + (b[i] - a[i]) * r for i in range(3)]
    if s == [1.0, 1.0, 1.0]:
        return {}
    d = Delta()
    d.scale = s
    return {"root": d}
