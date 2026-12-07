from .. import params as P
from .base import AXIS_INDEX, Delta, ramp, register_op

PARAMS = [
    P.target("root", ("root",)),
    P.Param("angle", "number", required=True, minimum=-720, maximum=720,
            doc="Degrees about the body axis. 180 = belly up."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
]


@register_op("roll", PARAMS, "returning", "Roll the whole creature about its body axis.")
def evaluate(ctx, p, frame):
    r = ramp(p, ctx, frame)
    if r == 0.0:
        return {}
    d = Delta()
    d.rot[AXIS_INDEX["roll"]] = p["angle"] * r
    return {"root": d}
