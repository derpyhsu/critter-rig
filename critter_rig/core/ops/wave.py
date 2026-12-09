import math

from .. import params as P
from .base import AXIS_INDEX, Delta, chain_weight, decay_gain, envelope_gain, phase_x, register_op, tau

PARAMS = [
    P.target("spine", P.CHAIN_TARGETS),
    P.Param("axis", "enum", default="yaw", values=P.AXES),
    P.Param("amp", "number", required=True, minimum=0, maximum=90,
            doc="Peak angle per bone, degrees."),
    P.CYCLES,
    P.FREQ,
    P.Param("wavelength", "number", default=1.0, exclusive_minimum=0, maximum=20,
            doc="Wave length along the body, in BL. Shorter = more S-bends."),
    P.Param("phase", "number", default=0, minimum=-360, maximum=360, doc="Degrees."),
    P.Param("stagger", "number", default=0, minimum=-360, maximum=360,
            doc="Phase step from one chain to the next, degrees: with 'limbs' or 'fins' they wave "
                "one after another instead of together."),
    P.DECAY,
    P.SPAN, P.FALLOFF, P.AMP_PROFILE, P.AT, P.ENVELOPE,
]


@register_op("wave", PARAMS, "periodic",
             "Traveling sine wave along a chain: the core of swimming.")
def evaluate(ctx, p, frame):
    x = phase_x(p, ctx, frame)
    if x is None:
        return {}
    gain = envelope_gain(p, ctx, frame) * decay_gain(p, tau(p, ctx, frame))
    axis = AXIS_INDEX[p["axis"]]
    phase = math.radians(p.get("phase", 0))
    out = {}
    order = {}
    for b in ctx.skeleton.resolve(p["target"]):
        order.setdefault(b.chain, len(order))
        chain_phase = math.radians(p.get("stagger", 0)) * order[b.chain]
        length = ctx.skeleton.lengths.get(b.chain, 1.0) or 1.0
        lam_u = p["wavelength"] / length
        w = chain_weight(p, b)
        if w == 0.0:
            continue
        d = Delta()
        d.rot[axis] = p["amp"] * w * gain * math.sin(
            2.0 * math.pi * x - 2.0 * math.pi * b.u / lam_u + phase - chain_phase)
        out[b.name] = d
    return out
