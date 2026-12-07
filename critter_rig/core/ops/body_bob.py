"""body_bob: the body rises and sways while the feet stay planted
(spec-v0.2-legs §7.2). Breathing, waiting, a nervous idle. Works on any
creature (it moves the root), but it is meant for legs: with planted feet the
knees take up the motion."""

import math

from .. import params as P
from .base import Delta, envelope_gain, phase_x, register_op

PARAMS = [
    P.Param("height", "number", default=0.02, minimum=0, maximum=0.5,
            doc="Up and down, BL (half above, half below rest)."),
    P.Param("sway_deg", "number", default=0, minimum=0, maximum=30,
            doc="Side to side roll, degrees."),
    P.Param("pitch_deg", "number", default=0, minimum=0, maximum=30,
            doc="Nose up and down, degrees."),
    P.CYCLES,
    P.FREQ,
    P.AT, P.ENVELOPE,
]


@register_op("body_bob", PARAMS, "periodic", "Body rises, falls and sways; feet stay planted.")
def evaluate(ctx, p, frame):
    x = phase_x(p, ctx, frame)
    if x is None:
        return {}
    g = envelope_gain(p, ctx, frame)
    a = 2.0 * math.pi * x
    d = Delta()
    d.loc[2] = 0.5 * p["height"] * g * math.sin(a)
    d.rot[1] = p["sway_deg"] * g * math.sin(a)                  # roll: local Y of the root
    d.rot[0] = p["pitch_deg"] * g * math.sin(2.0 * a)
    return {"root": d}
