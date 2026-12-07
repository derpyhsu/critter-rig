import math

from .. import params as P
from .base import Delta, ramp, register_op, window

PARAMS = [
    P.target("spine", ("spine",)),
    P.Param("amount", "number", required=True, minimum=0.2, maximum=3,
            doc="Scale at the peak: 1.5 = 50% fatter, 0.7 = pinched."),
    P.Param("center", "number", default=0.5, minimum=0, maximum=1,
            doc="Where the bulge peaks: u, 0 head -> 1 tail."),
    P.Param("to", "number", minimum=0, maximum=1,
            doc="Optional: the peak slides from 'center' to here over the whole move "
                "(e.g. food going down: center 0.15, to 0.85)."),
    P.Param("width", "number", default=0.25, minimum=0.05, maximum=1,
            doc="Half-width of the bulge in u; the bulge fades to nothing this far from its peak."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
]


def _peak(p, ctx, frame):
    c = p.get("center", 0.5)
    if p.get("to") is None:
        return c
    t0, t1 = window(p, ctx)
    if p.get("return_at"):
        t1 = p["return_at"][1]
    s = min(1.0, max(0.0, (frame - t0) / (t1 - t0)))
    return c + (p["to"] - c) * s


@register_op("bulge", PARAMS, "returning",
             "Swell or pinch part of the body (scale on spine bones). "
             "The scale stays local: bones behind the bulge are not enlarged.")
def evaluate(ctx, p, frame):
    r = ramp(p, ctx, frame)
    if r == 0.0:
        return {}
    peak = _peak(p, ctx, frame)
    width = p.get("width", 0.25)
    out = {}
    bones = ctx.skeleton.resolve(p["target"])
    n = len(bones) or 1
    for b in bones:
        mid = b.u + 0.5 / n          # middle of the bone's segment
        x = abs(mid - peak) / width
        if x >= 1.0:
            continue
        w = 0.5 * (1.0 + math.cos(math.pi * x))
        d = Delta()
        # Uniform: each bone scales about its segment middle (pose.py), and with
        # skin weights that peak at the middles the lengthwise part cancels out
        # between neighbours, leaving a swelling of the cross-section.
        d.scale = [1.0 + (p["amount"] - 1.0) * w * r] * 3
        out[b.name] = d
    return out
