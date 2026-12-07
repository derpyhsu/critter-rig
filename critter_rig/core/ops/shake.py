import math
import random

from .. import params as P
from .base import AXIS_INDEX, Delta, chain_weight, decay_gain, envelope_gain, phase_x, register_op, tau

PARAMS = [
    P.target("root"),
    P.Param("amp", "number", required=True, minimum=0, maximum=60, doc="Peak angle, degrees."),
    P.Param("axes", "axes", default=["yaw"]),
    P.CYCLES,
    P.FREQ,
    P.DECAY,
    P.SPAN, P.FALLOFF, P.AMP_PROFILE, P.AT, P.ENVELOPE,
]


def _components(ctx, axis_name, periodic):
    """Three sine components with seeded phases. Seeding uses a string so the
    result does not depend on PYTHONHASHSEED or the process."""
    rng = random.Random(f"critter-rig:shake:{ctx.seed}:{ctx.track_index}:{axis_name}")
    mults = (1, 2, 3) if periodic else (1.0, 1.0 + rng.random(), 2.0 + rng.random())
    weights = (1.0, 0.6, 0.35)
    phases = [rng.random() * 2 * math.pi for _ in mults]
    return list(zip(mults, weights, phases))


@register_op("shake", PARAMS, "shake",
             "Seeded jitter. Same seed, same shake. Loops need cycles or an envelope.")
def evaluate(ctx, p, frame):
    x = phase_x(p, ctx, frame)
    if x is None:
        return {}
    gain = envelope_gain(p, ctx, frame) * decay_gain(p, tau(p, ctx, frame))
    periodic = p.get("cycles") is not None
    values = {}
    for axis_name in p.get("axes", ["yaw"]):
        comps = _components(ctx, axis_name, periodic)
        total = sum(w for _, w, _ in comps)
        values[axis_name] = sum(w * math.sin(2 * math.pi * m * x + ph) for m, w, ph in comps) / total
    out = {}
    for b in ctx.skeleton.resolve(p["target"]):
        w = chain_weight(p, b)
        if w == 0.0:
            continue
        d = Delta()
        for axis_name, v in values.items():
            d.rot[AXIS_INDEX[axis_name]] = p["amp"] * w * gain * v
        out[b.name] = d
    return out
