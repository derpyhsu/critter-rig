from .. import params as P
from .base import AXIS_INDEX, Delta, chain_weight, ramp, register_op

PARAMS = [
    P.target("spine", P.CHAIN_TARGETS),
    P.Param("axis", "enum", default="yaw", values=P.AXES),
    P.Param("angle", "number", required=True, minimum=-720, maximum=720,
            doc="Total bend in degrees, shared out along the span."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
    P.SPAN, P.FALLOFF, P.AMP_PROFILE,
]


@register_op("curl", PARAMS, "returning",
             "Bend a chain into an arc. The total angle is split across its bones, "
             "so the arc is the same whatever the bone count.")
def evaluate(ctx, p, frame):
    r = ramp(p, ctx, frame)
    if r == 0.0:
        return {}
    bones = ctx.skeleton.resolve(p["target"])
    weights = [chain_weight(p, b) for b in bones]
    total = sum(weights)
    if total == 0.0:
        return {}
    # Every limb bends by the whole angle ("limbs": each tentacle curls, not
    # the angle shared out over all of them).
    per = {}
    if p["target"] == "limbs":
        for b, w in zip(bones, weights):
            per[b.chain] = per.get(b.chain, 0.0) + w
    axis = AXIS_INDEX[p["axis"]]
    out = {}
    for b, w in zip(bones, weights):
        if w == 0.0:
            continue
        d = Delta()
        d.rot[axis] = p["angle"] * r * w / (per.get(b.chain) or total)
        out[b.name] = d
    return out
