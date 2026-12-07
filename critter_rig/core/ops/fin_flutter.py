import math

from .. import params as P
from .base import AXIS_INDEX, Delta, envelope_gain, phase_x, register_op

FIN_TARGETS = ("fins", "fin_L", "fin_R", "fin_D", "fin_V", "tail_fin")
# Pectoral fins flap up and down; dorsal, ventral and tail fins sway sideways.
DEFAULT_AXIS = {"fin_L": "pitch", "fin_R": "pitch"}
LAG_PER_U = math.radians(60)

PARAMS = [
    P.target("fins", FIN_TARGETS),
    P.Param("axis", "enum", values=P.AXES,
            doc="Override the axis. Default: pitch for fin_L/fin_R, yaw for the rest."),
    P.Param("amp", "number", required=True, minimum=0, maximum=90, doc="Degrees."),
    P.CYCLES,
    P.FREQ,
    P.Param("lr_phase", "number", default=0, minimum=-360, maximum=360,
            doc="Phase of fin_R relative to fin_L, degrees. 0 = flap together."),
    P.AT, P.ENVELOPE,
]


@register_op("fin_flutter", PARAMS, "periodic", "Fins flapping or swaying.")
def evaluate(ctx, p, frame):
    x = phase_x(p, ctx, frame)
    if x is None:
        return {}
    gain = envelope_gain(p, ctx, frame)
    lr = math.radians(p.get("lr_phase", 0))
    out = {}
    for b in ctx.skeleton.resolve(p["target"]):
        axis = p.get("axis") or DEFAULT_AXIS.get(b.chain, "yaw")
        phase = lr if b.chain == "fin_R" else 0.0
        d = Delta()
        d.rot[AXIS_INDEX[axis]] = p["amp"] * gain * math.sin(
            2.0 * math.pi * x - LAG_PER_U * b.u + phase)
        out[b.name] = d
    return out
