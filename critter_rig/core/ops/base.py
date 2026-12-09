"""Op plumbing: the registry, the evaluation context, and shared helpers.

An op is a pure function evaluate(ctx, p, frame) -> {bone_name: Delta}.
`p` is the track with defaults filled in. Angles are degrees, distances are
BL (body lengths), time is frames.
"""

import math

from .. import curves
from ..params import AXES

# Euler index for each named axis, in the bone's local frame (spec §6.4):
# local +Y runs head -> tail, local +Z is the creature's up.
AXIS_INDEX = {"pitch": 0, "roll": 1, "yaw": 2}

# Unit directions in creature space (spec §6.1): head at -Y, up +Z, left +X.
DIRECTION = {
    "forward": (0.0, -1.0, 0.0),
    "back": (0.0, 1.0, 0.0),
    "up": (0.0, 0.0, 1.0),
    "down": (0.0, 0.0, -1.0),
    "left": (1.0, 0.0, 0.0),
    "right": (-1.0, 0.0, 0.0),
}

REGISTRY = {}


class OpDef:
    """loop_rule: 'periodic' (wave-like), 'returning' (must return in loops)
    or 'shake'."""

    def __init__(self, name, params, evaluate, loop_rule, doc):
        self.name = name
        self.params = params
        self.evaluate = evaluate
        self.loop_rule = loop_rule
        self.doc = doc
        self.param_map = {p.name: p for p in params}


def register_op(name, params, loop_rule, doc):
    def deco(fn):
        if name in REGISTRY:
            raise ValueError(f"op {name} registered twice")
        REGISTRY[name] = OpDef(name, params, fn, loop_rule, doc)
        return fn
    return deco


class Delta:
    """Local change for one bone at one frame.

    rot: Euler degrees about local X, Y, Z (Blender 'XYZ' order).
    loc: BL, in the bone's parent-aligned frame (only root moves).
    scale: multiplicative.
    """

    __slots__ = ("rot", "loc", "scale")

    def __init__(self):
        self.rot = [0.0, 0.0, 0.0]
        self.loc = [0.0, 0.0, 0.0]
        self.scale = [1.0, 1.0, 1.0]

    def add(self, other):
        for i in range(3):
            self.rot[i] += other.rot[i]
            self.loc[i] += other.loc[i]
            self.scale[i] *= other.scale[i]


class BoneInfo:
    __slots__ = ("name", "chain", "u", "index")

    def __init__(self, name, chain, u, index):
        self.name = name
        self.chain = chain
        self.u = u
        self.index = index


class Skeleton:
    """What ops see of a rig: chains of bones with normalized positions u.

    chains: {chain_name: [u, ...]} ordered head->tail (or root->tip for fins)
    lengths: {chain_name: length in BL}
    """

    def __init__(self, chains, lengths, feet=None, reach=None, raised=None, frames=None,
                 heads=None, leg_parent=None):
        self.chains = {}
        self.lengths = dict(lengths)
        # Legged creatures: rest foot (leg tip) per leg chain, in BL, creature
        # space. Ops such as gait turn feet about the body with it.
        self.feet = dict(feet or {})
        # Legged creatures: (root, longest reach, folded reach) per leg chain,
        # in BL, so ops can keep feet within reach.
        self.reach = dict(reach or {})
        # Legged creatures: legs held off the ground (claws): they ride with
        # the body and take no steps.
        self.raised = set(raised or ())
        # Body bones' rest frames and lengths (BL): {name: (rotation, length)},
        # for ops that pivot a bone about its far end (look).
        self.frames = dict(frames or {})
        # Body bones' rest start points (BL, creature space) and the body bone
        # each leg hangs from: for ops that bend the back under the legs
        # (gait flex).
        self.heads = dict(heads or {})
        self.leg_parent = dict(leg_parent or {})
        self.bones = [BoneInfo("root", "root", 0.0, 0)]
        # Fixed order: root, spine, then the other chains by name, fingers
        # last. Parents always come before children (fins hang off the
        # spine, fingers off a hand).
        for chain in sorted(chains, key=lambda c: (c != "spine", c.startswith("finger_"), c)):
            infos = []
            for i, u in enumerate(chains[chain]):
                b = BoneInfo(f"{chain}_{i:02d}", chain, float(u), i)
                infos.append(b)
                self.bones.append(b)
            self.chains[chain] = infos

    def resolve(self, target):
        """Bones for a target name; [] when the creature lacks that chain."""
        if target == "root":
            return [self.bones[0]]
        if target == "limbs":
            return [b for chain in sorted(self.chains) if chain.startswith("limb_")
                    for b in self.chains[chain]]
        if target in ("fingers", "fingers_L", "fingers_R"):
            side = target[-1] if target != "fingers" else ""
            return [b for chain in sorted(self.chains) if chain.startswith("finger_" + side)
                    for b in self.chains[chain]]
        if target == "fins":
            out = []
            for chain in sorted(self.chains):
                if chain.startswith("fin_") or chain == "tail_fin":
                    out.extend(self.chains[chain])
            return out
        legs = self.leg_chains(target)
        if legs is not None:
            return [b for c in legs for b in self.chains[c]]
        return list(self.chains.get(target, []))

    def leg_chains(self, target):
        """Leg chain names for a leg target (spec-v0.2-legs §7.1), or None when
        target is not a leg group. Legs are leg_L1.. (front) to leg_Rn (back)."""
        legs = sorted(c for c in self.chains if c.startswith("leg_"))
        if target.startswith("leg_"):
            return [target] if target in self.chains else []
        if target not in ("legs", "legs_L", "legs_R", "legs_front", "legs_back", "legs_fore",
                          "legs_hind", "group_A", "group_B"):
            return None
        if not legs:
            return []
        last = max(int(c[5:]) for c in legs)
        fore = max(1, last // 2)          # front half of the pairs (L1 L2 R1 R2 on a spider)
        pick = {
            "legs": lambda s, k: True,
            "legs_L": lambda s, k: s == "L",
            "legs_R": lambda s, k: s == "R",
            "legs_front": lambda s, k: k == 1,
            "legs_back": lambda s, k: k == last,
            "legs_fore": lambda s, k: k <= fore,
            "legs_hind": lambda s, k: k > last - fore,
            "group_A": lambda s, k: (s == "L") == (k % 2 == 1),   # L1 R2 L3 R4
            "group_B": lambda s, k: (s == "L") != (k % 2 == 1),
        }[target]
        return [c for c in legs if pick(c[4], int(c[5:]))]


def uniform_u(n):
    """u of n bones' heads spread evenly from 0 (head) toward 1 (tail)."""
    return [i / n for i in range(n)]


def template(spine=8, fins=("fin_L", "fin_R", "fin_D", "fin_V", "tail_fin"), fin_bones=1):
    """A synthetic skeleton for tests and dry runs."""
    chains = {"spine": uniform_u(spine)}
    lengths = {"spine": 0.85}
    for f in fins:
        chains[f] = uniform_u(fin_bones)
        lengths[f] = 0.15
    return Skeleton(chains, lengths)


class Context:
    def __init__(self, skeleton, clip, track_index):
        self.skeleton = skeleton
        self.fps = clip["fps"]
        self.frames = clip["frames"]
        self.loop = clip["loop"]
        self.seed = clip["seed"]
        self.root_policy = clip.get("root_policy", "in_place")
        self.track_index = track_index


# --- shared helpers -------------------------------------------------------------

def window(p, ctx):
    t0, t1 = p["at"] if p.get("at") else (0, ctx.frames)
    return t0, t1


def tau(p, ctx, frame):
    """Position inside 'at' in 0..1, or None outside it."""
    t0, t1 = window(p, ctx)
    if frame < t0 or frame > t1:
        return None
    return (frame - t0) / (t1 - t0)


def envelope_gain(p, ctx, frame):
    env = p.get("envelope")
    if not env:
        return 1.0
    t0, t1 = window(p, ctx)
    g = 1.0
    if env.get("in", 0) > 0:
        g *= curves.smoothstep(t0, t0 + env["in"], frame)
    if env.get("out", 0) > 0:
        g *= 1.0 - curves.smoothstep(t1 - env["out"], t1, frame)
    return g


def decay_gain(p, t):
    d = p.get("decay", "none")
    if d == "linear":
        return 1.0 - t
    if d == "exp":
        return math.exp(-4.0 * t)
    return 1.0


def span_weight(p, u):
    u0, u1 = p.get("span") or (0, 1)
    if u < u0 - 1e-9 or u > u1 + 1e-9:
        return 0.0
    f = p.get("falloff", 0.1)
    w = 1.0
    if u0 > 0 and f > 0:
        w *= curves.smoothstep(u0, u0 + f, u)
    if u1 < 1 and f > 0:
        w *= 1.0 - curves.smoothstep(u1 - f, u1, u)
    return w


def profile_weight(p, u):
    prof = p.get("amp_profile") or {"type": "flat"}
    t = prof["type"]
    if t == "flat":
        return 1.0
    if t == "power":
        mn = prof.get("min", 0.1)
        return mn + (1.0 - mn) * (u ** prof.get("p", 1.0))
    pts = prof["values"]
    if u <= pts[0][0]:
        return pts[0][1]
    for (ua, wa), (ub, wb) in zip(pts, pts[1:]):
        if u <= ub:
            return wa + (wb - wa) * ((u - ua) / (ub - ua) if ub > ua else 1.0)
    return pts[-1][1]


def chain_weight(p, bone):
    if bone.chain == "root":
        return 1.0
    return span_weight(p, bone.u) * profile_weight(p, bone.u)


def phase_x(p, ctx, frame):
    """Cycle position (in cycles) inside 'at'; None outside it."""
    t = tau(p, ctx, frame)
    if t is None:
        return None
    if p.get("cycles") is not None:
        return p["cycles"] * t
    t0, _ = window(p, ctx)
    return p["freq_hz"] * (frame - t0) / ctx.fps


def ramp(p, ctx, frame):
    """0..1 progress for one-shot ops (translate, rotate, scale, curl, roll).

    Without return: 0 before 'at', eased rise inside, 1 after.
    return + return_at: rise over 'at', hold, fall over 'return_at', 0 after.
    return alone: out and back inside 'at', 0 outside.
    """
    t0, t1 = window(p, ctx)
    curve = p.get("curve", "ease_in_out")
    if not p.get("return"):
        if frame <= t0:
            return 0.0
        if frame >= t1:
            return 1.0
        return curves.apply(curve, (frame - t0) / (t1 - t0))
    if p.get("return_at"):
        r0, r1 = p["return_at"]
        if frame <= t0 or frame >= r1:
            return 0.0
        if frame < t1:
            return curves.apply(curve, (frame - t0) / (t1 - t0))
        if frame <= r0:
            return 1.0
        return 1.0 - curves.apply(p.get("return_curve", "ease_in_out"), (frame - r0) / (r1 - r0))
    if frame <= t0 or frame >= t1:
        return 0.0
    x = (frame - t0) / (t1 - t0)
    return curves.apply(curve, 1.0 - abs(2.0 * x - 1.0))


def axis_list():
    return list(AXES)
