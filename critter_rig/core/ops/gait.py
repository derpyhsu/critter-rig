"""gait: walking for legged creatures (spec-v0.2-legs §7.2).

Each leg runs the same step cycle, shifted by its phase. In the stance part of
the cycle the foot is on the ground and slides back under the body; in the
swing part it lifts and arcs forward to its next foothold. The op only says
where each foot should be; legs.plant solves the leg bones with IK.

root_policy in_place (default): the body stays at the origin, like a
treadmill; the engine moves the object at travel_speed(). root_policy free:
the root really travels (or turns) and feet on the ground stay put in the
world.

A foot slides `stride` under the body during the stance part of the cycle,
so the body travels stride / duty per cycle; a turn turns turn_deg per cycle.
"""

import math

from .. import mathutil as M
from .. import params as P
from .. import curves
from .base import Delta, register_op, window

PATTERNS = ("auto", "alternating_tetrapod", "metachronal", "walk4", "gallop")
# Four legs (spec-quadruped): when each foot comes down, as a share of the
# cycle. walk4: the lateral-sequence walk of dogs, cats and horses (left hind,
# left fore, right hind, right fore); gallop: hinds close together, then the
# fores. The two-group tetrapod gait on four legs is a trot.
FOUR_BEAT = {
    "walk4": {"leg_L2": 0.0, "leg_L1": 0.25, "leg_R2": 0.5, "leg_R1": 0.75},
    "gallop": {"leg_L2": 0.0, "leg_R2": 0.08, "leg_L1": 0.38, "leg_R1": 0.48},
}
WAVE_PAIRS = 12      # metachronal on a long body: one wave runs over this many pairs
MYRIAPOD_PAIRS = 6  # more pairs than this: a long many-legged body
SLITHER_WAVES = 1.25  # bends along a walking centipede: a snake shows one to two
STRAIGHTEN_MAX = 15   # straighten a curled scan by at most this many degrees per joint
PAW_HIND = 0.5      # hind paws flip back this share of the front ones
PAW_DOWN = 0.8      # the paw is straight again this far into the swing
FLEX_CLEAR = 0.08   # BL: a body closer to the floor than this keeps its back straight
CLEAR_SHARE = 0.6   # crouch + bob stay within this share of the belly's height off the floor
HEAD_STEADY = 0.7   # galloping, the head turns back this share of the body's pitch
PITCH_KEEP = 0.5    # galloping: share of the shoulders' and hips' height difference that pitches the body
MAX_SWEEP = 45.0    # degrees: a planted leg leans at most this far from upright (bending back)
SWEEP_TAN = math.tan(math.radians(MAX_SWEEP))
FLEX_PEAK = -0.08   # cycle position (0 = first hind footfall) of the most arched back
FLEX_SAG = 0.35     # stretched out, the back dips this share of the arch
FLEX_STEPS = (1.0, 0.8, 0.6, 0.45, 0.3, 0.2, 0.0)   # shares of the asked bend scored
FLEX_KEEP = 0.95    # the strongest bend whose stride is at least this share of the best
FIT_SAMPLES = 48    # cycle positions checked per leg when fitting a stride to a bending back
# reach, per leg pair: ((back, centre, rise), (forward, centre, rise)):
# how far (shares of `reach` x leg length) the foot stretches back after
# lift-off and forward before touch-down, when in the swing (0 lift-off,
# 1 touch-down) and how high it rises then (share of the leg's length). A
# galloping hind leg trails long and high after it pushes off and comes
# forward low under the belly; a fore leg folds back low under the chest,
# then reaches far forward and up before it lands (Muybridge's dog).
REACH_SHAPE = {"1": ((0.25, 0.2, 0.05), (1.0, 0.7, 0.4)),
               "2": ((1.0, 0.3, 0.45), (0.35, 0.8, 0.0))}
REACH_WIDTH = 0.28   # half-width (swing share) of each stretch
REACH_OUT = 0.15     # a hind foot swinging forward passes this share of its leg's length out to the side
SWING_RISE = 0.25   # a swinging arm rises this much of how far it swings
GALLOP_WIDE = 0.2   # galloping, the hind feet land this share of the stride wider, outside the fore feet
LIFT_SHARE = 0.35   # a step lifts a foot at most this share of its leg's length
DIRECTIONS = ("forward", "back", "left", "right", "turn_left", "turn_right")
_MOVE = {"forward": (0.0, -1.0, 0.0), "back": (0.0, 1.0, 0.0),
         "left": (1.0, 0.0, 0.0), "right": (-1.0, 0.0, 0.0)}

PARAMS = [
    P.target("legs", P.LEG_TARGETS),
    P.Param("cycles", "integer", required=True, minimum=1, maximum=64,
            doc="Whole step cycles in the clip; every leg steps once per cycle."),
    P.Param("pattern", "enum", default="auto", values=PATTERNS,
            doc="alternating_tetrapod: L1 R2 L3 R4 step together, then the other four. "
                "metachronal: a wave of steps from the front leg to the back, sides half a cycle apart "
                "(on a long body several waves, one every 12 pairs). "
                "auto: tetrapod up to 6 pairs, metachronal for more (a centipede). "
                "Four legs: tetrapod is a trot; walk4 the four-beat walk (one foot at a time, "
                "use duty 0.7 or more); gallop: hinds, then fores (a run, duty 0.5)."),
    P.Param("direction", "enum", default="forward", values=DIRECTIONS,
            doc="Which way the body travels. in_place clips: the engine moves the object "
                "(speed in the report); free clips: the root moves."),
    P.Param("stride", "number", default=0.25, minimum=0, maximum=2,
            doc="Step length in BL: how far a foot slides under the body per cycle."),
    P.Param("turn_deg", "number", default=30, minimum=0, maximum=180,
            doc="turn_left / turn_right only: how far the body turns per cycle, degrees."),
    P.Param("lift", "number", default=0.06, minimum=0, maximum=1,
            doc="How high a foot lifts at the middle of its swing, BL."),
    P.Param("duty", "number", default=0.65, minimum=0.2, maximum=0.95,
            doc="Part of the cycle a foot is on the ground. Walk ~0.65, trot ~0.5, a dog's "
                "gallop ~0.25 (all four feet off the ground twice a stride: set the clip's "
                "airborne). Below 0.5 only with the gallop pattern."),
    P.Param("follow", "number", default=0, minimum=0, maximum=1,
            doc="How much of the ground's speed a foot keeps as it lifts and as it lands: it "
                "carries on backward a little after lift-off and sweeps back to meet the ground, "
                "so fast feet do not stop dead at each end of the step (a gallop: ~0.5). The "
                "foot's swing grows a little, and the stride is fitted to it."),
    P.Param("reach", "number", default=0, minimum=0, maximum=1,
            doc="How far (share of the leg's length) a foot in the air stretches out past where it "
                "lifts and lands, rising as it goes so the leg lies out straight: a galloping hind leg "
                "trails far back after it pushes off and swings forward under the belly, a front leg "
                "folds back under the chest and then reaches far forward before it lands. 0: the foot "
                "swings straight from where it lifts to where it lands."),
    P.Param("swing", "number", default=0, minimum=0, maximum=1,
            doc="Limbs held off the ground (a person's arms) swing forward and back as the "
                "body walks, each with the leg on the other side, this share of their length "
                "each way. 0: they ride with the body."),
    P.Param("paw", "number", default=0, minimum=0, maximum=150,
            doc="How far (degrees) a front foot's last bone (paw, hoof) flips back while the foot "
                "is in the air, hind feet half of it: the wrist and fetlock folding of a running "
                "dog or horse. 0: the foot keeps its angle to the shin."),
    P.Param("sink", "number", default=0, minimum=0, maximum=60,
            doc="How far (degrees) the leg's last bone (pastern, paw) sinks toward the ground while "
                "the foot carries weight, most in the middle of the stance, the toe staying put: a "
                "horse's fetlock dropping, so the knee above stays straighter."),
    P.Param("crouch", "number", default=0, minimum=0, maximum=0.4,
            doc="Lower the body this share of its standing height while it walks, so legs that "
                "stand straight (most four-legged models) can reach further and take a longer "
                "stride; 0 keeps the standing height (insects, spiders)."),
    P.Param("flex", "number", default=0, minimum=0, maximum=40,
            doc="Four-legged gallop: how far (degrees, over the whole back) the back arches and "
                "stretches once per stride, most arched just before the hind feet land and "
                "straightest after they push off; the shoulders and hips draw together and apart, "
                "so the legs reach further. 0: the back stays still."),
    P.Param("bob", "number", default=0.01, minimum=0, maximum=0.2,
            doc="Body dips this much (BL) as each group of feet takes the weight. Galloping, "
                "shoulders and hips each dip this much in the middle of their own feet's time on "
                "the ground and rise in the air, which also rocks the body nose-down and up."),
    P.Param("sway", "number", default=0.03, minimum=0, maximum=0.2,
            doc="Many-legged bodies only (a centipede, over 6 pairs): how far (BL) the body swings "
                "to each side in the snake-like S that runs from head to tail as it walks; 0 for none."),
    P.Param("at", "frame_range",
            doc="[start, end] frames: walk only inside this window, standing still before and after "
                "(\"jump back, then run\"). The steps ease in and out over half a cycle at each end. "
                "Default: the whole clip. Loop clips walk the whole clip."),
]


REACH_SAFETY = 0.97     # keep feet inside this fraction of the leg's full reach
FOLD_SAFETY = 1.05      # ... and this much farther than the leg's folded reach


def _margin(p, u, r_min, r_max):
    """How far a foot at p (relative to its leg root) can move along unit u
    and stay between r_min (leg folded) and r_max (leg stretched). The
    distance along the move is a parabola in the step, so leaving the outer
    circle or entering the inner one are both roots of a quadratic."""
    pu, pp = M.dot(p, u), M.dot(p, p)
    out = -pu + math.sqrt(max(0.0, pu * pu - (pp - r_max * r_max)))
    disc = pu * pu - (pp - r_min * r_min)
    if disc > 0:
        enter = -pu - math.sqrt(disc)
        if enter >= 0:
            out = min(out, enter)
    return out


def crouch_drop(skeleton, chains, crouch):
    """How far (BL) the body sinks for a crouch: that share of the mean
    height of the leg roots above their feet."""
    if not crouch:
        return 0.0
    hs = [skeleton.reach[c][0][2] - skeleton.feet[c][2] for c in chains
          if c in skeleton.reach and c in skeleton.feet]
    return crouch * sum(hs) / len(hs) if hs else 0.0


def _foot_rel(skeleton, chain, drop):
    """The foot relative to its leg root once the body has sunk by drop."""
    root = skeleton.reach[chain][0]
    p = M.sub(skeleton.feet[chain], root)
    return (p[0], p[1], p[2] + drop)


def step_center(skeleton, chain, u, stride, drop=0.0, reach=0.5):
    """Where along u (BL) to center this leg's step so both ends are within
    reach. A leg standing stretched forward steps back from where it stands;
    the stride stays the same, so every foot slides at the body's speed.
    Returns 0 when nothing is known about the leg."""
    if chain not in skeleton.reach or chain not in skeleton.feet:
        return 0.0
    root, length, folded = skeleton.reach[chain]
    p = _foot_rel(skeleton, chain, drop)
    r_min, r_max = FOLD_SAFETY * folded, REACH_SAFETY * length
    fwd = _margin(p, u, r_min, r_max)
    back = _margin(p, M.scale(u, -1.0), r_min, r_max)
    lo, hi = reach * stride - back, fwd - reach * stride
    if lo > hi:                       # the stride does not fit: split the miss
        return 0.5 * (lo + hi)
    return min(max(0.0, lo), hi)


def fitted_stride(skeleton, chains, direction, stride, drop=0.0, reach=0.5):
    """The stride, shortened if some leg cannot take it: short or straight
    legs (a beetle's) cannot step as far as a spider's. Every leg takes the
    same stride, so the body still moves at one speed. Turns are not fitted."""
    u = _MOVE.get(direction)
    if u is None:
        return stride
    best = stride
    for c in chains:
        if c not in skeleton.reach or c not in skeleton.feet:
            continue
        root, length, folded = skeleton.reach[c]
        p = _foot_rel(skeleton, c, drop)
        r_min, r_max = FOLD_SAFETY * folded, REACH_SAFETY * length
        room = _margin(p, u, r_min, r_max) + _margin(p, M.scale(u, -1.0), r_min, r_max)
        best = min(best, 0.95 * room * 0.5 / reach)
    return max(0.0, best)


def gallop_wide(skeleton, chain, stride, drop):
    """How far (BL, creature space) a galloping hind foot lands out to the
    side, past the fore foot: GALLOP_WIDE of the stride, no wider than the
    leg has room for (a lizard's legs already sprawl)."""
    foot = skeleton.feet.get(chain)
    if foot is None or abs(foot[0]) < 1e-6 or chain not in skeleton.reach or chain[5:] != "2":
        return (0.0, 0.0, 0.0)
    out_u = (math.copysign(1.0, foot[0]), 0.0, 0.0)
    _, length, folded = skeleton.reach[chain]
    room = _margin(_foot_rel(skeleton, chain, drop), out_u, FOLD_SAFETY * folded, REACH_SAFETY * length)
    return M.scale(out_u, min(GALLOP_WIDE * stride, 0.3 * room))


def _stance_windows(pattern, n_pairs, duty):
    """{pair number: (start, end)} of the time on the ground of each pair of
    legs, as cycle positions measured from the first hind footfall."""
    ph2 = phase_of("leg_L2", pattern, n_pairs)
    out = {}
    for k in ("1", "2"):
        starts = sorted(((1.0 - phase_of(f"leg_{s}{k}", pattern, n_pairs)) + ph2) % 1.0 for s in "LR")
        if starts[1] - starts[0] > 0.5:
            starts = [starts[1], starts[0] + 1.0]
        out[k] = (starts[0], starts[1] + duty)
    return out


def girdle_motion(skeleton, bob, c, pattern, n_pairs, duty):
    """Galloping, shoulders and hips each dip by bob in the middle of their
    own feet's stance and rise in the air: (root z (BL), root pitch
    (degrees), {leg chain: how far its root moved}). The two heights are
    met with a lift and a pitch of the whole body."""
    roots = {c_: skeleton.reach[c_][0] for c_ in skeleton.reach}
    fr = [roots[c_] for c_ in roots if c_[5:] == "1"]
    hi = [roots[c_] for c_ in roots if c_[5:] == "2"]
    if not bob or not fr or not hi:
        return 0.0, 0.0, {}
    win = _stance_windows(pattern, n_pairs, duty)
    def dip(k):
        a, b = win[k]
        x = (c - a) % 1.0
        if x > b - a:
            return 0.0
        return math.sin(math.pi * x / (b - a))
    zf, zh = -bob * dip("1"), -bob * dip("2")
    yf = sum(r[1] for r in fr) / len(fr)
    yh = sum(r[1] for r in hi) / len(hi)
    theta = (zh - zf) / (yh - yf) if abs(yh - yf) > 1e-6 else 0.0   # small: radians ~ slope
    # Only part of the difference becomes a pitch (a galloping horse's body
    # stays near level); the body's mean height still rises and falls in full.
    theta *= PITCH_KEEP
    rz = 0.5 * (zf + zh) - 0.5 * (yf + yh) * theta
    # The pitch about the creature's origin, plus the lift (R_x(theta)).
    ct, st = math.cos(theta), math.sin(theta)
    moved = {}
    for c_, r in roots.items():
        y2 = r[1] * ct - r[2] * st
        z2 = r[1] * st + r[2] * ct + rz
        moved[c_] = (0.0, y2 - r[1], z2 - r[2])
    return rz, math.degrees(theta), moved


def head_steady(skeleton, angle):
    """{bone: Delta} pitching the head by angle (degrees, about the
    creature's X axis) about the joint behind it, the rest of the body
    unmoved (the root is put back by quadruped.anchor_body)."""
    spine = skeleton.chains.get("spine", [])
    if abs(angle) < 1e-9 or len(spine) < 3:
        return {}
    head, neck = spine[0].name, spine[1].name
    if head not in skeleton.frames or neck not in skeleton.frames:
        return {}
    out = {}
    for name, a in ((head, angle), (neck, -angle)):
        frame = skeleton.frames[name][0]
        # the creature's X axis seen from the bone, turned the same way for
        # both bones (the neck's turn undoes the head's for what hangs below)
        ax = M.mat3_vec(M.mat3_transpose(frame), (1.0, 0.0, 0.0))
        if name == neck:
            ax = M.mat3_vec(M.mat3_transpose(frame), (1.0, 0.0, 0.0))
        rot = M.quat_to_mat3(M.quat_axis_angle(ax, math.radians(a)))
        d = Delta()
        d.rot = [math.degrees(x) for x in M.mat3_to_euler_xyz(rot)]
        out[name] = d
    return out


def flex_bones(skeleton):
    """[(body bone, share of the bend)] between the bone the front legs hang
    from and the one the hind legs hang from, more towards the hips (the
    lumbar back bends most). [] when the body has no such stretch."""
    lp = skeleton.leg_parent
    front = lp.get("leg_L1") or lp.get("leg_R1")
    hind = lp.get("leg_L2") or lp.get("leg_R2")
    spine = [b.name for b in skeleton.chains.get("spine", [])]
    if front not in spine or hind not in spine:
        return []
    i, j = spine.index(front), spine.index(hind)
    names = [n for n in spine[i + 1:j + 1] if n in skeleton.frames and n in skeleton.heads]
    if not names:
        return []
    w = list(range(1, len(names) + 1))
    return [(n, k / sum(w)) for n, k in zip(names, w)]


def _bend(skeleton, bones, angle, point):
    """Where point (BL, creature space) goes when each bone pitches by
    angle x its share about its own start, the body in front held still."""
    for name, w in reversed(bones):                 # far bones first: rest axes stay valid
        axis = M.mat3_column(skeleton.frames[name][0], 0)
        rot = M.quat_to_mat3(M.quat_axis_angle(axis, math.radians(angle * w)))
        h = skeleton.heads[name]
        point = M.add(h, M.mat3_vec(rot, M.sub(point, h)))
    return point


def _arch_sign(skeleton, bones):
    """+1 or -1: the pitch that arches the back (the hips go down)."""
    hind = skeleton.reach.get("leg_L2") or skeleton.reach.get("leg_R2")
    if hind is None:
        return 1.0
    return -1.0 if _bend(skeleton, bones, 1.0, hind[0])[2] > hind[0][2] else 1.0


def flex_profile(c):
    """How arched the back is at cycle position c (0 = first hind footfall):
    1 at FLEX_PEAK (gathered: the hind feet about to land under the belly),
    down to -FLEX_SAG half a cycle later (stretched out)."""
    k = math.cos(2.0 * math.pi * (c - FLEX_PEAK))
    return k if k >= 0.0 else FLEX_SAG * k


def flex_pose(skeleton, flex, c):
    """For the back bent at cycle position c: ({bone: pitch}, root shift,
    {leg chain: how far its root moved}), all BL / degrees.

    The back bows as an arc: the first bent bone tilts its far end up by
    half the bend, each next one turns down so the last tilts down by half
    the bend (a curve with the shoulders and hips at the ends, the middle of
    the back up), and the pelvis tilts with the last bone, so the hips draw
    in under the body instead of the whole rear swinging down."""
    bones = flex_bones(skeleton)
    if not bones or not flex:
        return {}, (0.0, 0.0, 0.0), {}
    sign = _arch_sign(skeleton, bones)
    angle = sign * flex * flex_profile(c)
    n = len(bones)
    if n == 1:
        tilts = [angle]
    else:
        # absolute tilts from -angle/2 (far end up) to +angle/2 (down)
        tilts = [angle * (-0.5 + i / (n - 1)) for i in range(n)]
    lp = skeleton.leg_parent
    names = [nm for nm, _ in bones]

    def hips_at(tilts):
        rel = [t - (tilts[i - 1] if i else 0.0) for i, t in enumerate(tilts)]
        bends = {name: r for name, r in zip(names, rel)}
        out = {}
        for chain, (root, _, _) in skeleton.reach.items():
            if lp.get(chain) in bends:
                pt = root
                for nm in reversed(names[:names.index(lp[chain]) + 1]):
                    axis = M.mat3_column(skeleton.frames[nm][0], 0)
                    rot = M.quat_to_mat3(M.quat_axis_angle(axis, math.radians(bends[nm])))
                    h = skeleton.heads[nm]
                    pt = M.add(h, M.mat3_vec(rot, M.sub(pt, h)))
                out[chain] = M.sub(pt, root)
        return bends, out

    if n > 1 and abs(angle) > 1e-9:
        # The tilts run evenly from the first bone's to the last one's, the
        # last as far down as it takes to keep the hips at their height:
        # the back bows up between shoulders and hips.
        def even(t_last):
            return [tilts[0] + (t_last - tilts[0]) * i / (n - 1) for i in range(n)]

        def rise(t_last):
            _, hp = hips_at(even(t_last))
            return sum(v[2] for v in hp.values()) / max(1, len(hp))
        # (no further than the whole bend: the pelvis and tail stay in reach)
        a, b = -abs(angle), abs(angle)
        fa, fb = rise(a), rise(b)
        if fa * fb < 0.0:
            for _ in range(30):
                m = 0.5 * (a + b)
                fm = rise(m)
                if (fm < 0.0) == (fa < 0.0):
                    a, fa = m, fm
                else:
                    b = m
            tilts = even(0.5 * (a + b))
        else:
            tilts = even(a if abs(fa) < abs(fb) else b)
    bends, hips = hips_at(tilts)
    rel = list(bends.values())
    # The body slides back by half the hips' travel: shoulders and hips draw
    # together from both ends, as a running dog's do.
    k = len(hips) or 1
    shift = (0.0, -0.5 * sum(v[1] for v in hips.values()) / k, 0.0)
    moved = {ch: M.add(shift, hips.get(ch, (0.0, 0.0, 0.0))) for ch in skeleton.reach}
    # The tail keeps its line: the bone after the last bent one turns back
    # by the bent bones' whole turn.
    spine = [b.name for b in skeleton.chains.get("spine", [])]
    j = spine.index(bones[-1][0]) + 1
    if j < len(spine):
        bends[spine[j]] = -sum(rel)
    return bends, shift, moved


def _fit_flex(skeleton, legs, d, stride, drop, p, n_pairs):
    """Stride and per-leg step centers for a bending back, found by checking
    each leg at FIT_SAMPLES points of its cycle (its root moves as the back
    bends): the longest stride up to the one asked that every leg can reach."""
    u = _MOVE[d]
    duty, flex = p.get("duty", 0.65), p.get("flex", 0)
    pattern = p.get("pattern", "auto")
    cache = skeleton.__dict__.setdefault("_flex_fit", {})
    key = (d, stride, drop, duty, flex, p.get("lift", 0.06), p.get("bob", 0.01), pattern, p.get("follow", 0.0))
    if key in cache:
        return cache[key]
    xs = [i / FIT_SAMPLES for i in range(FIT_SAMPLES)]
    moved_at = {}
    def leg_shift(chain, s):
        root, length, folded = skeleton.reach[chain]
        r_min, r_max = FOLD_SAFETY * folded, REACH_SAFETY * length
        lift = min(p.get("lift", 0.06), LIFT_SHARE * length)
        ph = phase_of(chain, pattern, n_pairs)
        base = _foot_rel(skeleton, chain, drop)
        pts = []
        for x in xs:
            along, h = step(x, duty, p.get("follow", 0.0))
            c = (x - ph + phase_of("leg_L2", pattern, n_pairs)) % 1.0
            # the nearest sampled body pose
            cx = xs[int(round(c * FIT_SAMPLES)) % FIT_SAMPLES]
            o = moved_at[cx].get(chain, (0.0, 0.0, 0.0))
            pts.append((M.add(M.sub(base, o), (0.0, 0.0, lift * h)), along, h))
        if resolve_pattern(pattern, n_pairs) == "gallop":
            wide = gallop_wide(skeleton, chain, s, drop)
            pts = [(M.add(q, wide), along, h) for q, along, h in pts]
        best = None
        n = 60
        for k in range(n + 1):
            sh = (k / n - 0.5) * 2.0 * length
            ok = True
            for q, along, h in pts:
                v = M.add(q, M.scale(u, along * s + sh))
                r = M.norm(v)
                if r > r_max or r < r_min:
                    ok = False
                    break
                if h == 0.0 and abs(M.dot(v, u)) > SWEEP_TAN * abs(v[2]):
                    # a leg on the ground leans at most MAX_SWEEP from
                    # upright: past that a horse's hind leg lies flat
                    ok = False
                    break
            if ok and (best is None or abs(sh) < abs(best)):
                best = sh
        return best
    def shifts(s):
        out = {}
        for c in legs:
            if c not in skeleton.reach or c not in skeleton.feet:
                out[c] = 0.0
                continue
            sh = leg_shift(c, s)
            if sh is None:
                return None
            out[c] = sh
        return out
    # Every bend in FLEX_STEPS (none included) is scored with the same
    # model; the strongest bend whose stride is within FLEX_KEEP of the best
    # one wins: the back's motion is what makes a gallop read, but not at the
    # cost of the stride (a pig cannot arch as far as a wolf).
    pat = resolve_pattern(pattern, n_pairs)
    kb = 2 if pat in ("alternating_tetrapod", "walk4") else 1
    results = []
    for k in FLEX_STEPS:
        fl = flex * k
        for x in xs:
            if pat == "gallop":
                body = girdle_motion(skeleton, p.get("bob", 0.01), x, pattern, n_pairs, duty)[2]
            else:
                bob = p.get("bob", 0.01) * 0.5 * (1.0 - math.cos(2.0 * math.pi * kb * x))
                body = {c: (0.0, 0.0, -bob) for c in skeleton.reach}
            moved_at[x] = {c: M.add(o, body.get(c, (0.0, 0.0, 0.0)))
                           for c, o in flex_pose(skeleton, fl, x)[2].items()}
        got = shifts(stride)
        if got is not None:
            results.append((stride, got, fl))
            continue
        lo, hi, lo_sh = 0.0, stride, shifts(0.0)
        if lo_sh is None:
            continue
        for _ in range(12):
            mid = 0.5 * (lo + hi)
            sh = shifts(mid)
            if sh is None:
                hi = mid
            else:
                lo, lo_sh = mid, sh
        results.append((lo, lo_sh, fl))
    if not results:
        reach = swing_reach(duty, p.get("follow", 0.0))
        plain = fitted_stride(skeleton, legs, d, stride, drop, reach)
        cache[key] = (plain, {c: step_center(skeleton, c, u, plain, drop, reach) for c in legs}, 0.0)
        return cache[key]
    best = max(r[0] for r in results)
    cache[key] = max((r for r in results if r[0] >= FLEX_KEEP * best), key=lambda r: r[2])
    return cache[key]


def fit(skeleton, p):
    """(stride, {leg: step center}, body drop, back bend, bob) for a gait
    track."""
    legs = walking(skeleton)
    d = p.get("direction", "forward")
    drop = crouch_drop(skeleton, legs, p.get("crouch", 0))
    stride = p.get("stride", 0.25)
    bob = p.get("bob", 0.01)
    # The crouch and the bob together keep the belly off the floor: a
    # lizard's body is a finger above the ground (skeleton.clearance, BL,
    # set by the pipeline from the mesh).
    clear = getattr(skeleton, "clearance", None)
    if getattr(skeleton, "upright", False):
        clear = None        # a person's body is over the legs, not slung low between them
    if clear is not None and drop + bob > CLEAR_SHARE * clear:
        k = CLEAR_SHARE * max(0.0, clear) / (drop + bob)
        drop, bob = drop * k, bob * k
    p = dict(p, bob=bob)
    if d not in _MOVE or not legs:
        return stride, {}, drop, 0.0, bob
    n_pairs = max(int(c[5:]) for c in legs)
    if clear is not None and clear < FLEX_CLEAR:
        # a belly a finger off the floor (a lizard) has no room for the hips
        # to dip as the back arches
        p = dict(p, flex=0)
    if p.get("flex") and n_pairs == 2 and flex_bones(skeleton):
        s, sh, fl = _fit_flex(skeleton, legs, d, stride, drop, p, n_pairs)
        return s, sh, drop, fl, bob
    reach = swing_reach(p.get("duty", 0.65), p.get("follow", 0.0))
    s = fitted_stride(skeleton, legs, d, stride, drop, reach)
    return s, {c: step_center(skeleton, c, _MOVE[d], s, drop, reach) for c in legs}, drop, 0.0, bob


def fitted_turn(skeleton, chains, turn_deg, duty):
    """The turn per cycle, made smaller if some foot cannot sweep that far:
    on the ground a foot sweeps turn_deg x duty around the body's centre."""
    best = turn_deg
    for c in chains:
        if c not in skeleton.reach or c not in skeleton.feet:
            continue
        root, length, folded = skeleton.reach[c]
        foot = skeleton.feet[c]
        r_min, r_max = FOLD_SAFETY * folded, REACH_SAFETY * length

        def fits(deg):
            for s in (-0.5, 0.5):
                a = math.radians(deg * duty * s)
                q = M.mat3_vec(M.rot_z(a), (foot[0], foot[1], 0.0))
                d = M.dist((q[0], q[1], foot[2]), root)
                if not r_min <= d <= r_max:
                    return False
            return True
        if fits(best):
            continue
        lo, hi = 0.0, best
        for _ in range(30):
            mid = 0.5 * (lo + hi)
            lo, hi = (mid, hi) if fits(mid) else (lo, mid)
        best = 0.95 * lo
    return best


def _heading(rot):
    """Yaw of a bone's rest direction (its local Y), degrees."""
    return math.degrees(math.atan2(rot[1][1], rot[0][1]))


def slither(skeleton, sway, waves, x):
    """Yaw per spine bone (degrees) for a long many-legged body walking like a
    snake: the body is first straightened along its mean heading (a scan
    curled at rest would otherwise walk in a banana), then bent into a sine
    of `sway` BL to each side with `waves` bends over its length, the S
    running from head to tail as x (cycles) grows. Each bone turns by the
    change of heading from the bone before it, so the body keeps its line."""
    bones = skeleton.resolve("spine")
    frames = [skeleton.frames.get(b.name) for b in bones]
    if len(bones) < 3 or any(f is None for f in frames):
        return {}
    rest = [_heading(f[0]) for f in frames]
    lens = [f[1] for f in frames]
    total = sum(lens) or 1.0
    # unwrap, then aim the body down the line it walks along
    for i in range(1, len(rest)):
        rest[i] = rest[i - 1] + (rest[i] - rest[i - 1] + 180.0) % 360.0 - 180.0
    # the line the body walks along: straight back from where it walks to
    back = (-_MOVE["forward"][0], -_MOVE["forward"][1])
    mean = math.degrees(math.atan2(back[1], back[0]))
    mean = rest[0] + (mean - rest[0] + 180.0) % 360.0 - 180.0
    k = 2.0 * math.pi * waves / total          # radians per BL
    amp = math.degrees(sway * k)                 # peak heading swing of y = sway*sin(.)
    want, s = [], 0.0
    for l in lens:
        mid = s + 0.5 * l
        want.append(mean + amp * math.cos(2.0 * math.pi * x - k * mid))
        s += l
    # A part wave (1.7 bends) would tilt the whole body back and forth as the
    # S runs: take out the tilt of the body's best-fit line.
    xs, ys, px, py = [], [], 0.0, 0.0
    for w, l in zip(want, lens):
        a = math.radians(w - mean)
        xs.append(px + 0.5 * l * math.cos(a))
        ys.append(py + 0.5 * l * math.sin(a))
        px, py = px + l * math.cos(a), py + l * math.sin(a)
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x_ - mx) ** 2 for x_ in xs) or 1.0
    tilt = math.degrees(math.atan(sum((x_ - mx) * (y_ - my) for x_, y_ in zip(xs, ys)) / sxx))
    want = [w - tilt for w in want]
    out, prev_rest, prev_want = {}, None, None
    for b, r, w in zip(bones, rest, want):
        if prev_rest is None:
            out[b.name] = w - r
        else:
            # a sharp curl (a tail bent at rest) is only partly undone
            fix = max(-STRAIGHTEN_MAX, min(STRAIGHTEN_MAX, prev_rest - r))
            out[b.name] = (w - prev_want) + fix
        prev_rest, prev_want = r, w
    return out


def resolve_pattern(pattern, n_pairs):
    """auto: the two-group tetrapod gait for up to MYRIAPOD_PAIRS pairs of
    legs, a metachronal wave for more (adjacent legs of a centipede stepping
    in opposite groups would cross)."""
    if pattern == "auto":
        return "alternating_tetrapod" if n_pairs <= MYRIAPOD_PAIRS else "metachronal"
    return pattern


def phase_of(chain, pattern, n_pairs):
    """Where in the cycle a leg starts, 0..1."""
    side, k = chain[4], int(chain[5:])
    pattern = resolve_pattern(pattern, n_pairs)
    if pattern in FOUR_BEAT:
        if n_pairs == 2 and chain in FOUR_BEAT[pattern]:
            # a foot comes down where its cycle wraps to 0: earlier footfall,
            # later in the cycle
            return (1.0 - FOUR_BEAT[pattern][chain]) % 1.0
        pattern = "alternating_tetrapod"      # not four legs: the usual
    if pattern == "alternating_tetrapod":
        return 0.0 if (side == "L") == (k % 2 == 1) else 0.5
    wave = min(n_pairs, WAVE_PAIRS) if n_pairs > MYRIAPOD_PAIRS else n_pairs
    # Front pairs are ahead in the cycle: the wave runs front to back, as in
    # a centipede (and with the body's S).
    return ((n_pairs - k) / wave + (0.5 if side == "R" else 0.0)) % 1.0


def step(x, duty, follow=0.0):
    """(along, height) for cycle position x in 0..1: along runs +0.5 -> -0.5
    on the ground (stance), then back to +0.5 in the air (swing). With
    follow > 0 the swing starts and ends moving back at that share of the
    ground's speed (a cubic): a lifting paw carries on backward a little
    before it swings forward, and one about to land sweeps back to meet the
    ground, instead of stopping dead at each end."""
    x %= 1.0
    if x < duty:
        return 0.5 - x / duty, 0.0
    s = (x - duty) / (1.0 - duty)
    h = math.sin(math.pi * s)
    if follow <= 0.0:
        return -0.5 + 0.5 * (1.0 - math.cos(math.pi * s)), h
    m = -follow * (1.0 - duty) / duty
    s2, s3 = s * s, s * s * s
    along = ((2 * s3 - 3 * s2 + 1) * -0.5 + (s3 - 2 * s2 + s) * m
             + (-2 * s3 + 3 * s2) * 0.5 + (s3 - s2) * m)
    return along, h


def _bump(s, c, w):
    """Smooth bump: 1 at c, 0 (and flat) from w away."""
    x = abs(s - c) / w
    return 0.0 if x >= 1.0 else math.cos(0.5 * math.pi * x) ** 2


def stretch(chain, s, reach, length):
    """(along, up, out) BL a swinging foot moves past its plain swing at
    swing share s: back after lift-off and forward before touch-down
    (REACH_SHAPE), rising so a leg cannot reach it and lies out straight
    instead; a hind foot coming forward also swings out to the side, past
    the fore foot on its way back."""
    if reach <= 0.0 or not (0.0 < s < 1.0):
        return 0.0, 0.0, 0.0
    (tb, tc, tr), (fw, fc, fr) = REACH_SHAPE.get(chain[5:], REACH_SHAPE["1"])
    bb, bf = _bump(s, tc, REACH_WIDTH), _bump(s, fc, REACH_WIDTH)
    along = reach * length * (fw * bf - tb * bb)
    up = min(1.0, reach) * length * (tr * bb + fr * bf)
    out = REACH_OUT * min(1.0, reach) * length * _bump(s, 0.65, 0.35) \
        if chain[5:] == "2" else 0.0
    return along, up, out


def swing_reach(duty, follow=0.0):
    """How far (share of the stride) a foot goes from the middle of its step
    at the far ends: 0.5, more when the swing follows the ground."""
    if follow <= 0.0:
        return 0.5
    return max(abs(step(duty + (1.0 - duty) * i / 200.0, duty, follow)[0]) for i in range(201))


def walking(skeleton):
    """Leg chains that walk: every leg but those held off the ground."""
    raised = getattr(skeleton, "raised", set())
    return [c for c in (skeleton.leg_chains("legs") or []) if c not in raised]


def travel_speed(p, fps, frames, skeleton=None):
    """How fast the body moves for this gait track: (BL per second, degrees
    per second). For in_place clips the engine should move or turn the object
    at this speed so planted feet do not appear to slide."""
    at = p.get("at") or [0, frames]
    seconds = (at[1] - at[0]) / fps      # while it walks (the 'at' window)
    per_cycle = p["cycles"] / seconds
    d = p.get("direction", "forward")
    if d in _MOVE:
        stride = p.get("stride", 0.25)
        if skeleton is not None:
            stride = fit(skeleton, p)[0]
        return stride / p.get("duty", 0.65) * per_cycle, 0.0
    sign = 1.0 if d == "turn_left" else -1.0
    turn = p.get("turn_deg", 30)
    if skeleton is not None:
        turn = fitted_turn(skeleton, walking(skeleton), turn, p.get("duty", 0.65))
    return 0.0, sign * turn * per_cycle


@register_op("gait", PARAMS, "periodic",
             "Walk, run or turn on legs: feet plant, slide back under the body and step forward. "
             "Feet are placed with IK. in_place clips stay at the origin; free clips travel.")
def evaluate(ctx, p, frame):
    raised = getattr(ctx.skeleton, "raised", set())
    legs = [c for c in (ctx.skeleton.leg_chains(p["target"]) or []) if c not in raised]
    if not legs:
        return {}
    every = walking(ctx.skeleton)
    n_pairs = max(int(c[5:]) for c in every)
    t0, t1 = window(p, ctx)
    free = ctx.root_policy == "free"
    d = p["direction"]
    # Inside 'at' the legs walk; before it they stand at rest, after it a free
    # root stays where the walk took it.
    t = min(1.0, max(0.0, (frame - t0) / (t1 - t0)))
    g = 1.0
    if p.get("at") and list(p["at"]) != [0, ctx.frames]:
        if frame < t0 or frame > t1:
            g = 0.0
        else:
            # ease the steps in and out over half a cycle so the feet start
            # and end at rest instead of jumping into mid-stride
            h = min(0.5, 0.5 / p["cycles"])
            g = curves.smoothstep(0.0, h, t) * (1.0 - curves.smoothstep(1.0 - h, 1.0, t))
    progress = p["cycles"] * t           # cycles done so far: how far a free root has gone
    stride, centers, drop, flex, bob = fit(ctx.skeleton, p)
    turn = fitted_turn(ctx.skeleton, every, p["turn_deg"], p["duty"]) if d not in _MOVE else p["turn_deg"]
    out = {}
    for chain in legs:
        x = p["cycles"] * t + phase_of(chain, p["pattern"], n_pairs)
        along, h = step(x, p["duty"], p.get("follow", 0.0))
        # A step lifts the foot at most LIFT_SHARE of the leg's length: a
        # centipede's legs are shorter than a spider's lift.
        lift = p["lift"]
        if chain in ctx.skeleton.reach:
            lift = min(lift, LIFT_SHARE * ctx.skeleton.reach[chain][1])
        up = (0.0, 0.0, lift * h * g)
        ex, side = 0.0, 0.0
        if p.get("reach") and h > 0.0 and d in _MOVE and chain in ctx.skeleton.reach:
            sw = (x % 1.0 - p["duty"]) / (1.0 - p["duty"])
            ex, rise, side = stretch(chain, sw, p["reach"], ctx.skeleton.reach[chain][1])
            up = (0.0, 0.0, (lift * h + rise) * g)
            foot = ctx.skeleton.feet.get(chain)
            side = math.copysign(side, foot[0]) if foot is not None and abs(foot[0]) > 1e-6 else 0.0
            up = (side * g, 0.0, up[2])
        if d in _MOVE:
            shift = centers.get(chain, 0.0)
            slide = (along * stride + shift + ex) * g
            if free:
                slide += progress * stride / p["duty"]
            move = M.scale(_MOVE[d], slide)
        else:
            foot = ctx.skeleton.feet.get(chain)
            if foot is None:
                continue
            sign = 1.0 if d == "turn_left" else -1.0
            a = sign * math.radians(turn) * p["duty"] * along * g
            if free:
                a += sign * math.radians(turn) * progress
            moved = M.mat3_vec(M.rot_z(a), (foot[0], foot[1], 0.0))
            move = (moved[0] - foot[0], moved[1] - foot[1], 0.0)
        if (d in _MOVE and n_pairs == 2 and chain[5:] == "2"
                and resolve_pattern(p["pattern"], n_pairs) == "gallop"):
            # A galloping dog's hind feet reach past the fore feet on the
            # outside instead of striking them.
            foot = ctx.skeleton.feet.get(chain)
            if foot is not None:
                move = M.add(move, M.scale(gallop_wide(ctx.skeleton, chain, stride, drop), g))
        out["foot:" + chain] = M.add(move, up)
        if p.get("sink") and h == 0.0 and d in _MOVE:
            # on the ground: the fetlock or wrist sinks, most at mid-stance
            st = (x % 1.0) / p["duty"]
            out["toe:" + chain] = -p["sink"] * g * math.sin(math.pi * min(1.0, st))
        if p.get("paw") and h > 0.0:
            # in the air: the paw flips back soon after lift-off and is
            # straight again before it lands
            sw = (x % 1.0 - p["duty"]) / (1.0 - p["duty"])
            share = 1.0 if chain[5:] == "1" else PAW_HIND
            out["toe:" + chain] = p["paw"] * share * g * math.sin(math.pi * min(1.0, sw / PAW_DOWN))
    if p.get("swing") and d in ("forward", "back"):
        # held limbs (arms) swing with the leg on the other side: forward
        # when that foot comes down
        fwd = 1.0 if d == "forward" else -1.0
        for chain in sorted(raised):
            if chain not in ctx.skeleton.reach:
                continue
            other = [c for c in every if c[4] != chain[4]]
            if not other:
                continue
            x = p["cycles"] * t + phase_of(other[0], p["pattern"], n_pairs)
            k = math.cos(2.0 * math.pi * (x % 1.0)) * p["swing"] * ctx.skeleton.reach[chain][1] * g
            out["limb:" + chain] = (0.0, -fwd * k, SWING_RISE * abs(k), 1.0)
    root = None
    if drop > 0.0:
        root = Delta()
        root.loc[2] = -drop * g
    if flex and d in _MOVE and n_pairs == 2:
        # the back arches and stretches once a stride (first hind footfall at 0)
        c = p["cycles"] * t + phase_of("leg_L2", p["pattern"], n_pairs)
        bends, shift_b, _ = flex_pose(ctx.skeleton, flex * g, c)
        for name, a in bends.items():
            bd = out.get(name) or Delta()
            bd.rot[0] += a
            out[name] = bd
        if bends:
            root = root or Delta()
            for i in range(3):
                root.loc[i] += shift_b[i]
    if free:
        root = root or Delta()
        if d in _MOVE:
            for i in range(3):
                root.loc[i] += _MOVE[d][i] * progress * stride / p["duty"]
        else:
            root.rot[2] = (1.0 if d == "turn_left" else -1.0) * turn * progress
    if root is not None:
        out["root"] = root
    many = n_pairs > MYRIAPOD_PAIRS and resolve_pattern(p["pattern"], n_pairs) == "metachronal"
    if many and d in _MOVE:
        for name, a in slither(ctx.skeleton, p["sway"], SLITHER_WAVES, p["cycles"] * t).items():
            bd = out.get(name) or Delta()
            bd.rot[2] += a * g
            out[name] = bd
    if bob > 0 and not many:
        # (A many-legged wave always has most feet down: the body glides.
        # A bob per wave would buzz at 10 Hz.)
        # Lowest when a group has just taken the weight: twice per cycle for
        # the two-group tetrapod gait, n_pairs times for metachronal.
        pat = resolve_pattern(p["pattern"], n_pairs)
        r = root or Delta()
        if pat == "gallop" and n_pairs == 2 and d in _MOVE:
            c = p["cycles"] * t + phase_of("leg_L2", p["pattern"], n_pairs)
            rz, pitch, _ = girdle_motion(ctx.skeleton, bob, c, p["pattern"], n_pairs, p["duty"])
            r.loc[2] += rz * g
            r.rot[0] += pitch * g
            # The head stays steady while the body rocks under it: the
            # head bone turns back by most of the pitch and the next bone
            # turns forward again (as look does), so only the head moves.
            for name, dlt in head_steady(ctx.skeleton, -HEAD_STEADY * pitch * g).items():
                bd = out.get(name) or Delta()
                bd.rot = [a + b for a, b in zip(bd.rot, dlt.rot)]
                out[name] = bd
        else:
            k = (2 if pat in ("alternating_tetrapod", "walk4") else 1 if pat == "gallop"
                 else min(n_pairs, WAVE_PAIRS) if n_pairs > MYRIAPOD_PAIRS else n_pairs)
            r.loc[2] += -bob * g * 0.5 * (1.0 - math.cos(2.0 * math.pi * k * p["cycles"] * t))
        out["root"] = r
    return out
