"""leg_curl: fold legs in under the body (spec-v0.2-legs §7.2).

The classic dead spider, a startled creature pulling its legs in, a spawn that
drops in with its legs tucked. Each foot is drawn in toward the side of the
body, knees up, as close as the leg can fold. The folded legs ride with the
body, so a body that rolls over keeps them tucked.
"""

import math

from .. import mathutil as M
from .. import params as P
from .base import ramp, register_op
from .gait import FOLD_SAFETY

PARAMS = [
    P.target("legs", P.LEG_TARGETS),
    P.Param("amount", "number", default=1.0, minimum=0, maximum=1,
            doc="0 rest, 1 fully tucked."),
    P.Param("spread", "number", default=0.35, minimum=0, maximum=1,
            doc="How far out to the side the tucked feet point. 0: along the body, "
                "hugging its sides (lets the body roll onto that side)."),
    P.Param("fold", "enum", default="out", values=("out", "under"),
            doc="out: front feet tuck forward, back feet backward (insects, spiders). "
                "under: all feet fold in under the belly, front feet back and hind feet "
                "forward (a four-legged animal lying down)."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
]

TUCK = 0.5       # tucked foot distance from the leg root, as a share of the leg's full reach


def tucked(skeleton, chain, k=1.0, spread=0.35, fold="out"):
    """Offset (BL) from the rest foothold to the foot tucked by k (0..1), or
    None. The foot swings around its leg root, so a half-tucked leg never
    passes closer to its root than the leg can fold. Tucked feet are drawn in beside the body, knees high,
    and stay off the ground while the creature stands. Rolling over still
    needs room: lift the body while it rolls."""
    if chain not in skeleton.reach or chain not in skeleton.feet:
        return None
    root, length, folded = skeleton.reach[chain]
    foot = skeleton.feet[chain]
    side = 1.0 if root[0] >= 0 else -1.0
    r1 = min(max(TUCK * length, 1.25 * FOLD_SAFETY * folded), 0.9 * length)
    # Drop as far as the ground allows (a standing creature keeps its tucked
    # feet off the floor), at most 60% of the way; the rest goes outward.
    ground = min(f[2] for f in skeleton.feet.values())
    drop = min(0.6 * r1, max(0.0, root[2] - ground - 0.03))
    h1 = math.sqrt(r1 * r1 - drop * drop)
    # Blend height and the sideways reach separately (both straight lines),
    # so the foot never dips below the lower of its two ends, and its
    # distance from the root only shrinks.
    v0 = M.sub(foot, root)
    h0 = math.hypot(v0[0], v0[1])
    a0 = math.atan2(v0[1], v0[0])
    # Tucked feet point mostly forward (front half of the legs) or back (back
    # half), a little outward: the body is short across, so it can roll over
    # without the folded feet sweeping through the floor.
    ys = sorted(skeleton.reach[c][0][1] for c in skeleton.reach)
    mid = 0.5 * (ys[0] + ys[-1])
    front = root[1] <= mid
    if fold == "under":
        front = not front          # fold in toward the belly instead
    a1 = math.atan2(-0.94 if front else 0.94, spread * side)
    da = (a1 - a0 + math.pi) % (2.0 * math.pi) - math.pi
    a = a0 + da * k
    h = h0 + (h1 - h0) * k
    z = v0[2] + (-drop - v0[2]) * k
    c = M.add(root, (h * math.cos(a), h * math.sin(a), z))
    return M.sub(c, foot)


@register_op("leg_curl", PARAMS, "returning",
             "Fold legs in under the body (death, fright, tucked for a drop). "
             "The folded legs ride with the body.")
def evaluate(ctx, p, frame):
    r = ramp(p, ctx, frame)
    if r == 0.0:
        return {}
    out = {}
    for chain in ctx.skeleton.leg_chains(p["target"]) or []:
        off = tucked(ctx.skeleton, chain, r * p["amount"], p["spread"], p.get("fold", "out"))
        if off is not None:
            out["limb:" + chain] = off + (r,)
    return out
