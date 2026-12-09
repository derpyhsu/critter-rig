"""rear_up: stand up on the hind legs (spec-quadruped §5.6).

A dog begging, a horse rearing, a bear standing to look around, a dancer on
two legs. The body pitches nose-up about the hind legs' roots, which stay
where they are, so the hind feet keep their footing on any model without
per-model numbers. The other legs ride with the body, paws folded in front
of the chest; the tail turns back by most of the pitch so it does not swing
into the floor.
"""

import math

from .. import params as P
from .base import Delta, ramp, register_op

PARAMS = [
    P.Param("angle", "number", default=65, minimum=0, maximum=90,
            doc="How far the body pitches up, degrees: 90 stands straight up, 65 a dog "
                "begging, 45 a horse rearing."),
    P.Param("fold", "number", default=1.0, minimum=0, maximum=1,
            doc="How far the raised legs fold their paws in front of the chest. 0: they "
                "keep their standing pose and stick forward with the body."),
    P.Param("tail", "number", default=0.8, minimum=0, maximum=1,
            doc="Share of the pitch the tail turns back by (over its first three bones), so it "
                "stays off the floor."),
    P.Param("crouch", "number", default=0.12, minimum=0, maximum=0.5,
            doc="How far the hips sink as the body comes up, a share of the hind legs' "
                "length: bent hind legs, as a real animal stands, with room to sway."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
]

TAIL_MAX = 40.0           # degrees a tail bone turns at most (joints stay inside their limit)
FOLD = (0.0, 0.5, 0.3)    # raised paw offset, in the leg's own length, body space (back, up)


def hind_legs(skeleton):
    """The last pair of walking legs: what the creature stands on."""
    legs = [c for c in skeleton.leg_chains("legs") or [] if c in skeleton.reach]
    if not legs:
        return [], []
    last = max(int(c[5:]) for c in legs)
    return [c for c in legs if int(c[5:]) == last], [c for c in legs if int(c[5:]) != last]


def pivot(skeleton):
    """Mean root of the hind legs (BL, creature space), or None."""
    hind, _ = hind_legs(skeleton)
    if not hind:
        return None
    roots = [skeleton.reach[c][0] for c in hind]
    return tuple(sum(r[i] for r in roots) / len(roots) for i in range(3))


def stand(pivot_pt, angle):
    """Root (rotation X degrees, translation BL) pitching the body nose-up by
    angle about pivot_pt, which stays put."""
    th = -math.radians(angle)            # nose up is a negative turn about X (head at -Y)
    c, s = math.cos(th), math.sin(th)
    _, y, z = pivot_pt
    return -angle, (0.0, y - (y * c - z * s), z - (y * s + z * c))


@register_op("rear_up", PARAMS, "returning",
             "Stand up on the hind legs: the body pitches up about the hind legs' roots, "
             "which stay put; the other legs fold their paws in front of the chest and the "
             "tail stays off the floor.")
def evaluate(ctx, p, frame):
    r = ramp(p, ctx, frame)
    if r == 0.0:
        return {}
    sk = ctx.skeleton
    pt = pivot(sk)
    if pt is None:
        return {}
    rot_x, loc = stand(pt, p["angle"] * r)
    hind, raised = hind_legs(sk)
    sink = p["crouch"] * r * sum(sk.reach[c][1] for c in hind) / len(hind)
    # Hind roots that are not side by side (a cat's, one set ahead) turn
    # about their mean and one of them rises: sink by that too, so its
    # straight leg still reaches the floor.
    th = math.radians(rot_x)
    c_, s_ = math.cos(th), math.sin(th)
    rise = max(loc[2] + sk.reach[c][0][1] * s_ + sk.reach[c][0][2] * c_ - sk.reach[c][0][2] for c in hind)
    sink += max(0.0, rise)
    root = Delta()
    root.rot[0] = rot_x
    root.loc = [loc[0], loc[1], loc[2] - sink]
    out = {"root": root}
    for chain in raised:
        k = sk.reach[chain][1] * p["fold"]
        out["limb:" + chain] = (FOLD[0] * k * r, FOLD[1] * k * r, FOLD[2] * k * r, r)
    # the tail: the first body bone behind the one the hind legs hang from
    spine = [b.name for b in sk.chains.get("spine", [])]
    hp = sk.leg_parent.get(hind[0])
    if p["tail"] > 0 and hp in spine:
        tail = spine[spine.index(hp) + 1:spine.index(hp) + 4]
        for name in tail:
            d = Delta()
            d.rot[0] = min(TAIL_MAX, p["angle"] * p["tail"] / len(tail)) * r
            out[name] = d
    return out


# --- bow, sit, lie_down: the same body turns about other points -------------

def _girdle(skeleton, chains):
    roots = [skeleton.reach[c][0] for c in chains]
    return tuple(sum(r[i] for r in roots) / len(roots) for i in range(3))


def _turn_about(sk, chains, angle):
    """Root (rotation X, translation) turning the body nose-up by angle
    (negative: nose-down) about the mean root of chains, which stays put;
    lowered by however far any one of those roots would rise (roots not side
    by side), so their straight legs still reach the floor."""
    rot_x, loc = stand(_girdle(sk, chains), angle)
    th = math.radians(rot_x)
    c, s = math.cos(th), math.sin(th)
    rise = max(loc[2] + sk.reach[ch][0][1] * s + sk.reach[ch][0][2] * c - sk.reach[ch][0][2]
               for ch in chains)
    return rot_x, (loc[0], loc[1], loc[2] - max(0.0, rise))


def _tail_up(sk, hind, angle, share, r, out):
    spine = [b.name for b in sk.chains.get("spine", [])]
    hp = sk.leg_parent.get(hind[0]) if hind else None
    if share <= 0 or hp not in spine:
        return
    tail = spine[spine.index(hp) + 1:spine.index(hp) + 4]
    for name in tail:
        d = Delta()
        d.rot[0] = min(TAIL_MAX, angle * share / len(tail)) * r
        out[name] = d


BOW_PARAMS = [
    P.Param("angle", "number", default=0, minimum=0, maximum=45,
            doc="How far the front end goes down, degrees, the hips staying up. 0: as far as "
                "brings the chest down near the floor for this body; never further."),
    P.Param("reach", "number", default=0.08, minimum=0, maximum=1,
            doc="How far (share of the leg's length) the front feet slide forward along the "
                "floor as the chest goes down, the forelegs stretching out in front."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
]


BOW_CHEST = 0.45   # bowing, the chest comes down to this share of its height off the floor
BOW_REACH = 1.2    # the bottom of the chest lies this much further from the hips than the shoulders


def bow_angle(sk):
    """Degrees the body tips nose-down about the hips to bring the chest down
    near the floor (BOW_CHEST of its height) and no further."""
    hind, front = hind_legs(sk)
    clear = getattr(sk, "clearance", None)
    if not hind or not front:
        return 0.0
    hp, fp = _girdle(sk, hind), _girdle(sk, front)
    if clear is None:
        clear = 0.5 * fp[2]
    d = BOW_REACH * abs(hp[1] - fp[1])
    if d < 1e-6:
        return 0.0
    return min(45.0, math.degrees(math.asin(min(1.0, (1.0 - BOW_CHEST) * max(0.0, clear) / d))))


@register_op("bow", BOW_PARAMS, "returning",
             "Bow (a dog's play bow, a curtsy): the chest goes down toward the floor, the front "
             "legs fold, the hips stay up on straight hind legs; all feet stay planted.")
def evaluate_bow(ctx, p, frame):
    r = ramp(p, ctx, frame)
    sk = ctx.skeleton
    hind, front = hind_legs(sk)
    if r == 0.0 or not hind:
        return {}
    angle = min(p["angle"], bow_angle(sk)) if p["angle"] else bow_angle(sk)
    rot_x, loc = _turn_about(sk, hind, -angle * r)
    root = Delta()
    root.rot[0] = rot_x
    root.loc = list(loc)
    out = {"root": root}
    for chain in front:
        k = sk.reach[chain][1] * p["reach"] * r
        out["limb:" + chain] = (0.0, -k, 0.0, 0.0)       # forward along the floor
    return out


SIT_PARAMS = [
    P.Param("angle", "number", default=0, minimum=0, maximum=60,
            doc="How far the body tips up, degrees. 0: as far as brings the rump down "
                "near the floor for this body."),
    P.Param("tuck", "number", default=0.35, minimum=0, maximum=1,
            doc="How far (share of the leg's length) the hind feet slide forward under the "
                "body as it sits, so the hind legs fold."),
    P.Param("tail", "number", default=0.6, minimum=0, maximum=1,
            doc="Share of the tip-up the tail turns back by, so it lies along the floor."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
]

SIT_HIPS = 1.4     # sitting, the hips rest this many folded hind-leg reaches off the floor
SIT_GIVE = 0.06    # sitting, the shoulders sink this share of the front legs' length
SIT_RUMP = 1.4     # the bottom of the rump lies this much further from the shoulders than the hips


def sit_angle(sk):
    """Degrees the body tips up about the shoulders to bring the hips down
    near the floor (SIT_HIPS folded reaches off it)."""
    hind, front = hind_legs(sk)
    if not hind or not front:
        return 0.0
    hp, fp = _girdle(sk, hind), _girdle(sk, front)
    ground = min(f[2] for f in sk.feet.values()) if sk.feet else 0.0
    folded = sum(sk.reach[c][2] for c in hind) / len(hind)
    drop = max(0.0, hp[2] - ground - SIT_HIPS * folded)
    d = abs(hp[1] - fp[1])
    if d < 1e-6:
        return 0.0
    a = math.asin(min(1.0, drop / d))
    clear = getattr(sk, "clearance", None)
    if clear is not None:
        # the rump behind the hips goes down further than they do: it may
        # come down to the floor, not through it
        a = min(a, math.asin(min(1.0, max(0.0, clear) / (SIT_RUMP * d))))
    return math.degrees(a)


@register_op("sit", SIT_PARAMS, "returning",
             "Sit down: the body tips up about the shoulders, so the front legs stay straight "
             "and the rump goes down near the floor; the hind feet slide in under it and the "
             "hind legs fold.")
def evaluate_sit(ctx, p, frame):
    r = ramp(p, ctx, frame)
    sk = ctx.skeleton
    hind, front = hind_legs(sk)
    if r == 0.0 or not hind or not front:
        return {}
    angle = p["angle"] or sit_angle(sk)
    rot_x, loc = _turn_about(sk, front, angle * r)
    # front legs not quite locked straight: room for the head and a paw to move
    give = SIT_GIVE * r * sum(sk.reach[c][1] for c in front) / len(front)
    root = Delta()
    root.rot[0] = rot_x
    root.loc = [loc[0], loc[1], loc[2] - give]
    out = {"root": root}
    for chain in hind:
        k = sk.reach[chain][1] * p["tuck"] * r
        out["limb:" + chain] = (0.0, -k, 0.0, 0.0)       # forward along the floor
    _tail_up(sk, hind, angle, p["tail"], r, out)
    return out


LIE_PARAMS = [
    P.Param("fold", "enum", default="under", values=("under", "out"),
            doc="under: the legs fold in under the belly (a dog lying down); out: they fold "
                "out to the sides (an insect)."),
    P.CURVE, P.AT, P.RETURN, P.RETURN_AT, P.RETURN_CURVE,
]

LIE_FOLD_FROM = 0.55   # share of the way down at which the feet start to tuck in
LIE_GAP = 0.01         # BL left between the belly and the floor as it sinks


def _smooth(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3.0 - 2.0 * x)


@register_op("lie_down", LIE_PARAMS, "returning",
             "Lie down on the belly: the body sinks to the floor on bending legs, feet "
             "planted, and the legs tuck in under it at the end.")
def evaluate_lie(ctx, p, frame):
    from .leg_curl import tucked
    r = ramp(p, ctx, frame)
    sk = ctx.skeleton
    if r == 0.0 or not sk.reach:
        return {}
    clear = getattr(sk, "clearance", None)
    if clear is None:
        roots = [v[0][2] for v in sk.reach.values()]
        clear = 0.5 * sum(roots) / len(roots)
    root = Delta()
    root.loc[2] = -max(0.0, clear - LIE_GAP) * _smooth(r / 0.9)
    out = {"root": root}
    k = _smooth((r - LIE_FOLD_FROM) / (1.0 - LIE_FOLD_FROM))
    if k > 0.0:
        for chain in sk.leg_chains("legs") or []:
            off = tucked(sk, chain, k, 0.5, p["fold"])
            if off is not None:
                out["limb:" + chain] = off + (k,)
    return out
