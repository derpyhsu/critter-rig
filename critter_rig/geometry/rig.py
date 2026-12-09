"""Build the skeleton from markers (spec §7.3). Reads markers only.

Every rig follows the same template (spec §6.6): root at the origin, a spine
chain head -> tail, optional fin chains; bone local +Y runs along the bone,
local +Z is the creature's up.
"""

import math
import re

from ..core import ik
from ..core import mathutil as M
from ..core.ops.base import Skeleton

FIN_CHAINS = ("fin_L", "fin_R", "fin_D", "fin_V")
INSECT_LEGS = 6        # more legs than this: an arachnid or crab, two body parts...
MYRIAPOD_LEGS = 12     # ...more than this: a centipede or millipede, many even body bones
LEGGED_DEFAULT = {"max": None, "spine_max": 2, "spine_min": 1, "leg_bones": 3}
DEFAULT_THRESHOLDS = {
    "bones": {"max": 16, "spine_max": 10, "spine_min": 5, "fin_max_per_chain": 3,
              "legged": dict(LEGGED_DEFAULT)},
}
_LEG_MARKER = re.compile(r"^mk_(leg_[LR][1-9][0-9]*)_root$")
_LIMB_MARKER = re.compile(r"^mk_(limb_[0-9]{2})_root$")
GENERIC_DEFAULT = {"spine": 5, "limb_bones": 3}
# How a leg's bones split its two parts (root->knee, knee->tip), by bone count
# (spec-v0.2-legs §6.1). The knee is always a joint.
STAGGER = 0.35      # four-legged: how far (share of the leg) a long leg's foot may stand off its shoulder
STANCE_QUAD = 0.97   # four-legged: a standing leg spans at most this share of its length
TAIL_BONES = 3      # four-legged: bones of the tail, from where it leaves the body
TAIL_MIN = 0.08     # ... when the tail is at least this share of the body line
LEG_SPLITS = {2: ((1.0,), (1.0,)), 3: ((1.0,), (0.65, 0.35)), 4: ((0.3, 0.7), (0.65, 0.35))}


class Joint:
    __slots__ = ("name", "parent", "chain", "u", "pos", "rot")

    def __init__(self, name, parent, chain, u, pos, rot):
        self.name = name
        self.parent = parent      # index or None
        self.chain = chain
        self.u = u
        self.pos = pos            # rest world position (creature space, meters)
        self.rot = rot            # rest world rotation, 3x3 (columns = local X, Y, Z)


class Rig:
    def __init__(self, joints, skeleton, body_length, centerline, notes, legs=None, limbs=None):
        self.joints = joints
        self.skeleton = skeleton
        self.body_length = body_length
        self.centerline = centerline   # [(point, arc fraction)] head -> tail
        self.notes = notes             # budget decisions, for the report
        # Per leg chain: {"root", "knee", "tip", "side"} in creature space; side
        # is the unit direction the knee bulges out to (the IK pole).
        self.legs = legs or {}
        self.ground_z = None           # legged: height of the flat ground
        # Generic shapes: per limb chain {"points": [root .. tip]} (spec-generic).
        self.limbs = limbs or {}
        self.generic = False
        self.quadruped = False
        self.humanoid = False
        self.fingers = {}

    def index(self, name):
        for i, j in enumerate(self.joints):
            if j.name == name:
                return i
        raise KeyError(name)

    def rest_local(self, i):
        j = self.joints[i]
        if j.parent is None:
            return j.pos, M.mat3_to_quat(j.rot)
        p = self.joints[j.parent]
        rt = M.mat3_transpose(p.rot)
        return M.mat3_vec(rt, M.sub(j.pos, p.pos)), M.mat3_to_quat(M.mat3_mul(rt, j.rot))


class RigError(ValueError):
    pass


# --- centerline ----------------------------------------------------------------

def _catmull_rom(points, samples_per_segment=40):
    """Centripetal Catmull-Rom through points; returns a dense polyline."""
    pts = [points[0]] + list(points) + [points[-1]]
    pts[0] = M.sub(M.scale(points[0], 2), points[1])
    pts[-1] = M.sub(M.scale(points[-1], 2), points[-2])
    out = []
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]

        def tj(ti, a, b):
            return ti + max(M.dist(a, b), 1e-6) ** 0.5
        t0 = 0.0
        t1 = tj(t0, p0, p1)
        t2 = tj(t1, p1, p2)
        t3 = tj(t2, p2, p3)
        for k in range(samples_per_segment):
            t = t1 + (t2 - t1) * k / samples_per_segment
            a1 = M.add(M.scale(p0, (t1 - t) / (t1 - t0)), M.scale(p1, (t - t0) / (t1 - t0)))
            a2 = M.add(M.scale(p1, (t2 - t) / (t2 - t1)), M.scale(p2, (t - t1) / (t2 - t1)))
            a3 = M.add(M.scale(p2, (t3 - t) / (t3 - t2)), M.scale(p3, (t - t2) / (t3 - t2)))
            b1 = M.add(M.scale(a1, (t2 - t) / (t2 - t0)), M.scale(a2, (t - t0) / (t2 - t0)))
            b2 = M.add(M.scale(a2, (t3 - t) / (t3 - t1)), M.scale(a3, (t - t1) / (t3 - t1)))
            out.append(M.add(M.scale(b1, (t2 - t) / (t2 - t1)), M.scale(b2, (t - t1) / (t2 - t1))))
    out.append(points[-1])
    return out


def centerline(markers):
    # Body points in order from head to tail (mk_spine_1..3 are the quarter
    # points; legged analyses add mk_spine_4..7 at the eighths).
    if "mk_head" in markers and "mk_tail" in markers:
        h, t = markers["mk_head"], markers["mk_tail"]
        ax = M.sub(t, h)
        spine = sorted((k for k in markers if k.startswith("mk_spine_") and k[9:].isdigit()),
                       key=lambda k: M.dot(M.sub(markers[k], h), ax))
    else:
        spine = []
    keys = ["mk_head"] + spine + ["mk_tail"]
    pts = [tuple(markers[k]) for k in keys if k in markers]
    if len(pts) < 2 or "mk_head" not in markers or "mk_tail" not in markers:
        raise RigError("markers need at least mk_head and mk_tail")
    dense = _catmull_rom(pts)
    acc = [0.0]
    for a, b in zip(dense, dense[1:]):
        acc.append(acc[-1] + M.dist(a, b))
    total = acc[-1]
    return [(p, a / total) for p, a in zip(dense, acc)], total


def point_at(line, f):
    for (pa, fa), (pb, fb) in zip(line, line[1:]):
        if fb >= f:
            t = 0.0 if fb == fa else (f - fa) / (fb - fa)
            return M.lerp(pa, pb, t)
    return line[-1][0]


def project(line, p):
    """Closest point on the polyline: (arc fraction, distance)."""
    best = (0.0, float("inf"))
    for (a, fa), (b, fb) in zip(line, line[1:]):
        ab = M.sub(b, a)
        ll = M.dot(ab, ab)
        t = 0.0 if ll == 0 else max(0.0, min(1.0, M.dot(M.sub(p, a), ab) / ll))
        q = M.add(a, M.scale(ab, t))
        d = M.dist(p, q)
        if d < best[1]:
            best = (fa + (fb - fa) * t, d)
    return best


# --- frames --------------------------------------------------------------------

def bone_frame(y_dir, up, fallback_ref=(0.0, 1.0, 0.0)):
    y = M.normalize(y_dir)
    ref = up if abs(M.dot(y, M.normalize(up))) < 0.9 else fallback_ref
    z = M.sub(ref, M.scale(y, M.dot(ref, y)))
    z = M.normalize(z)
    x = M.cross(y, z)
    return M.mat3_from_columns(x, y, z)


# --- budget --------------------------------------------------------------------

def allocate(fins_present, thresholds, fin_bones=1):
    """Bone counts per chain under the budget (spec §7.3 step 4)."""
    b = thresholds["bones"]
    notes = []
    spine = b["spine_max"]
    fins = {f: min(fin_bones, b["fin_max_per_chain"]) for f in fins_present}

    def total():
        return 1 + spine + sum(fins.values())

    if total() > b["max"] and any(n > 1 for n in fins.values()):
        fins = {f: 1 for f in fins}
        notes.append("fin chains cut to 1 bone each to fit the bone budget")
    for small in ("fin_D", "fin_V"):
        if total() > b["max"] and small in fins:
            del fins[small]
            notes.append(f"{small} merged into the spine (no own bone) to fit the bone budget")
    while total() > b["max"] and spine > b["spine_min"]:
        spine -= 1
    if spine < b["spine_max"]:
        notes.append(f"spine cut to {spine} bones to fit the bone budget")
    if total() > b["max"]:
        raise RigError(f"needs {total()} bones even after cuts; budget is {b['max']}")
    return spine, fins, notes


STANCE_MAX = 0.8   # a standing leg spans at most this share of its length
FLAT_ANKLE = 0.08   # ankle this low (share of leg length) ...
FLAT_SLOPE = 0.2    # ... and a last bone this level (rise / length): a flat foot
SEGMENT_MIN = 0.09  # body segments at least this share of the body line
FOLD_MARGIN_DEG = 5   # steps keep a knee this much more open than the knee check's limit
RAISED_SHARE = 0.4  # a leg whose tip is higher than this share of its length is held up, not walked on


ARM_HANG = (0.14, 0.08, 0.93)   # humanoid arms at rest: tip out, forward, down from the shoulder (arm lengths)


def _stance(leg):
    """Where the foot stands in the animations. A leg modelled almost straight
    (a beetle's legs lie flat in the scan) has no room left to reach: the body
    could not rise, a foot could not step. Pull such a foot in toward its root,
    along the ground, until the leg spans STANCE_MAX of its length; the knee
    bends up. Other legs stand where they were modelled."""
    root, knee, tip = leg["root"], leg["knee"], leg["tip"]
    length = M.dist(root, knee) + M.dist(knee, tip)
    if M.dist(root, tip) <= STANCE_MAX * length:
        return tip
    flat = (tip[0] - root[0], tip[1] - root[1])
    h = math.hypot(*flat)
    dz = tip[2] - root[2]
    folded = abs(M.dist(root, knee) - M.dist(knee, tip))
    span = max(STANCE_MAX * length, min(M.dist(root, tip), 1.15 * folded))   # never closer than it can fold
    want = math.sqrt(max(0.0, span ** 2 - dz * dz))
    if h < 1e-9 or want >= h:
        return tip
    k = want / h
    return (root[0] + flat[0] * k, root[1] + flat[1] * k, tip[2])


def legs_in(markers):
    """Leg chains with all three markers (root, knee, tip), sorted."""
    out = []
    for k in markers:
        m = _LEG_MARKER.match(k)
        if m and f"mk_{m.group(1)}_knee" in markers and f"mk_{m.group(1)}_tip" in markers:
            out.append(m.group(1))
    return sorted(out)


def limbs_in(markers):
    """Limb chains of a generic shape (limb_01 ..) with root and tip markers, sorted."""
    out = []
    for k in markers:
        m = _LIMB_MARKER.match(k)
        if m and f"mk_{m.group(1)}_tip" in markers:
            out.append(m.group(1))
    return sorted(out)


def limb_points(markers, chain):
    """A limb's marker polyline: root, p1, p2 .., tip."""
    pts = [markers[f"mk_{chain}_root"]]
    k = 1
    while f"mk_{chain}_p{k}" in markers:
        pts.append(markers[f"mk_{chain}_p{k}"])
        k += 1
    pts.append(markers[f"mk_{chain}_tip"])
    return pts


def resample(points, n):
    """n + 1 points evenly along a polyline by length (n bones' heads and the tip)."""
    seg = [M.dist(a, b) for a, b in zip(points, points[1:])]
    total = sum(seg)
    out = []
    for k in range(n + 1):
        want = total * k / n
        acc = 0.0
        for (a, b), s_ in zip(zip(points, points[1:]), seg):
            if acc + s_ >= want - 1e-12:
                out.append(M.lerp(a, b, 0.0 if s_ == 0 else min(1.0, (want - acc) / s_)))
                break
            acc += s_
        else:
            out.append(points[-1])
    return out


def allocate_legged(n_legs, fins_present, thresholds, n_splits=0, quadruped=False):
    """Bone counts for a legged creature (spec-v0.2-legs §4.3). Legs are never
    dropped: a missing leg is a visible error, not a performance trade.

    With no cap ("max" unset, the default) the count follows the creature:
    every leg gets the profile's leg bones and the body one bone per segment
    the analysis found (up to spine_segments_max). A cap (--max-bones) cuts
    legs to 2 bones, then fins, then the body, and fails if that is not
    enough."""
    lb = dict(LEGGED_DEFAULT)
    lb.update(thresholds["bones"].get("legged", {}))
    cap = lb.get("max")
    notes = []
    spine = min(lb["spine_max"], 2)
    # More than two body bones only where the analysis found that many body
    # segments (a mantis: head, prothorax, thorax, abdomen).
    spine_up = min(lb.get("spine_segments_max", lb["spine_max"]), 1 + n_splits)
    myriapod = n_legs > MYRIAPOD_LEGS
    if quadruped:
        # A four-legged animal: one line from the nose over the neck, back
        # and tail, evenly boned (spec-quadruped).
        spine = spine_up = lb.get("spine_quadruped", 9)
        myriapod = True
    elif myriapod:
        # A centipede: a long body of many like segments that bends all
        # along. Evenly spaced bones, as many as the profile gives.
        spine = spine_up = lb.get("spine_myriapod", 8)
    elif n_legs > INSECT_LEGS:
        # Spiders, scorpions and crabs have two body parts (prosoma and
        # abdomen): the extra cuts the analysis offers (a "neck" ahead of
        # the first pair) are not joints on them.
        spine_up = min(spine_up, 2)
    leg_bones = min(max(lb["leg_bones"], 2), max(LEG_SPLITS))
    fins = {f: 1 for f in fins_present}

    def total():
        return 1 + spine + leg_bones * n_legs + sum(fins.values())

    def over():
        return cap is not None and total() > cap

    if over() and leg_bones > 2:
        leg_bones = 2
        notes.append("legs cut to 2 bones each to fit the bone budget")
    for small in ("fin_D", "fin_V", "tail_fin", "fin_L", "fin_R"):
        if over() and small in fins:
            del fins[small]
            notes.append(f"{small} merged into the body (no own bone) to fit the bone budget")
    while over() and spine > lb["spine_min"]:
        spine -= 1
    if not myriapod and spine < min(lb["spine_max"], 2):
        notes.append(f"body cut to {spine} bones to fit the bone budget")
    while spine >= 2 and spine < spine_up and (cap is None or total() < cap):
        spine += 1
    if over():
        raise RigError(f"needs {total()} bones even after cuts; legged budget is {cap}")
    return spine, leg_bones, fins, notes


def _leg_points(root, knee, tip, n, hip=None, ankle=None):
    """Every bone's head, then the tip (n + 1 points). A leg split into two
    bones above or below the knee puts the split where the leg bends (the
    hip / ankle markers) when there is one, else along the straight line."""
    upper, lower = LEG_SPLITS[n]
    pts, acc = [root], 0.0
    for f in upper:
        acc += f
        pts.append(hip if hip is not None and len(upper) == 2 and acc < 1.0 else M.lerp(root, knee, acc))
    pts[-1] = knee
    acc = 0.0
    for f in lower:
        acc += f
        pts.append(ankle if ankle is not None and len(lower) == 2 and acc < 1.0 else M.lerp(knee, tip, acc))
    pts[-1] = tip
    return pts


def _bone_rot(a, b, group):
    """A leg bone's rest frame: Y from a to b, X the hinge of its group (the
    leg_frames rotation of the straight piece it belongs to)."""
    y = M.normalize(M.sub(b, a))
    hx = M.mat3_column(group, 0)
    x = M.sub(hx, M.scale(y, M.dot(hx, y)))
    if M.norm(x) < 1e-9:
        return group
    x = M.normalize(x)
    return M.mat3_from_columns(x, y, M.cross(x, y))


# --- build ---------------------------------------------------------------------

def build(markers, thresholds=None, fin_bones=1, body_length=None):
    thresholds = thresholds or DEFAULT_THRESHOLDS
    markers = {k: tuple(v) for k, v in markers.items()}
    line, spine_len = centerline(markers)
    mid = point_at(line, 0.5)
    if "mk_up" not in markers:
        raise RigError("markers need mk_up")
    up = M.normalize(M.sub(markers["mk_up"], mid))

    fins_present = [f for f in FIN_CHAINS
                    if f"mk_{f}_root" in markers and f"mk_{f}_tip" in markers]
    has_tail_fin = "mk_tail_fin_tip" in markers
    if has_tail_fin:
        fins_present.append("tail_fin")
    legs = legs_in(markers)
    splits = sorted((k for k in markers if k.startswith("mk_body_split_")), key=lambda k: int(k.rsplit("_", 1)[1]))
    generic = "mk_generic" in markers
    limbs = limbs_in(markers) if generic else []
    if generic:
        gb = dict(GENERIC_DEFAULT)
        gb.update(thresholds["bones"].get("generic", {}))
        n_spine, fins, notes, leg_bones = max(2, gb["spine"]), {}, [], 0
        limb_bones = max(1, gb["limb_bones"])
        has_tail_fin = False
    elif legs:
        n_spine, leg_bones, fins, notes = allocate_legged(len(legs), fins_present, thresholds, len(splits),
                                                          quadruped="mk_quadruped" in markers)
        has_tail_fin = "tail_fin" in fins
    else:
        n_spine, fins, notes = allocate(fins_present, thresholds, fin_bones)
        leg_bones = 0

    if body_length is None:
        far = markers.get("mk_tail_fin_tip", markers["mk_tail"])
        body_length = spine_len + (M.dist(markers["mk_tail"], far) if has_tail_fin else 0.0)

    joints = [Joint("root", None, "root", 0.0, (0.0, 0.0, 0.0), M.IDENTITY3)]
    # Body bones: evenly spaced, or (legged, more than two bones) at the
    # body's segment joints found by the analysis, most important first
    # (spec-v0.2-legs §6.5).
    su = [i / n_spine for i in range(n_spine)]
    if legs and n_spine > 2 and len(legs) <= MYRIAPOD_LEGS and "mk_quadruped" not in markers:
        # Most important joints first; a joint closer than SEGMENT_MIN to an
        # end of the body or to a joint already taken would make a sliver.
        cut = []
        for k in splits:
            u = project(line, markers[k])[0]
            if SEGMENT_MIN <= u <= 1.0 - SEGMENT_MIN and all(abs(u - v) >= SEGMENT_MIN for v in cut):
                cut.append(u)
            if len(cut) == n_spine - 1:
                break
        if len(cut) >= 2:
            n_spine = len(cut) + 1
            su = [0.0] + sorted(cut)
            notes.append(f"body split into {n_spine} segments at its joints (head, thorax, abdomen)")
        else:
            n_spine = 2
            su = [0.0, 0.5]
    if "mk_quadruped" in markers and "mk_tail_root" in markers and n_spine >= 6:
        # Four-legged with a tail: the tail gets TAIL_BONES of its own from
        # where it leaves the body (a horse's hanging tail would otherwise
        # share one bone with the rump, and swing the rump with it).
        ut = project(line, markers["mk_tail_root"])[0]
        if TAIL_MIN <= 1.0 - ut and ut > 0.3:
            nb = n_spine - TAIL_BONES
            su = [ut * i / nb for i in range(nb)] + [ut + (1.0 - ut) * i / TAIL_BONES for i in range(TAIL_BONES)]
            notes.append(f"tail of {TAIL_BONES} bones from u={ut:.2f}")
    spine_pts = [point_at(line, u) for u in su + [1.0]]
    for i in range(n_spine):
        rot = bone_frame(M.sub(spine_pts[i + 1], spine_pts[i]), up)
        parent = 0 if i == 0 else len(joints) - 1
        joints.append(Joint(f"spine_{i:02d}", parent, "spine", su[i], spine_pts[i], rot))
    spine_index = {i: 1 + i for i in range(n_spine)}

    def spine_of(f):
        return spine_index[max(i for i in range(n_spine) if su[i] <= f or i == 0)]

    chains = {"spine": list(su)}
    lengths = {"spine": spine_len / body_length}
    leg_info = {}
    limb_info = {}
    for chain in limbs:
        # A limb hangs off the body bone nearest its root; its bones follow
        # the limb's own line (a curled tentacle, a leaf).
        pts = resample(limb_points(markers, chain), limb_bones)
        parent = spine_of(project(line, pts[0])[0])
        total = sum(M.dist(a, b) for a, b in zip(pts, pts[1:]))
        if total < 1e-6:
            raise RigError(f"{chain}: root and tip markers are at the same place")
        for k in range(limb_bones):
            rot = bone_frame(M.sub(pts[k + 1], pts[k]), up)
            joints.append(Joint(f"{chain}_{k:02d}", parent, chain, k / limb_bones, pts[k], rot))
            parent = len(joints) - 1
        chains[chain] = [k / limb_bones for k in range(limb_bones)]
        lengths[chain] = total / body_length
        limb_info[chain] = {"points": pts, "tip": pts[-1]}
    if generic:
        notes.append(f"generic shape: trunk of {n_spine} bones, {len(limbs)} limbs of {limb_bones}")
    for chain in sorted(list(fins) + legs):
        if chain in legs:
            root, knee, tip = (markers[f"mk_{chain}_{p}"] for p in ("root", "knee", "tip"))
            if M.dist(root, tip) < 1e-6 or M.dist(root, knee) < 1e-6 or M.dist(knee, tip) < 1e-6:
                raise RigError(f"{chain}: root, knee and tip markers must be apart")
            side = ik.knee_side(root, knee, tip) or up
            if "mk_humanoid" in markers and f"mk_{chain}_ankle" in markers:
                # a person's foot reaches well forward of the ankle: the knee
                # bends forward of the hip-ankle line, though behind the
                # line to the toes
                side = ik.knee_side(root, knee, markers[f"mk_{chain}_ankle"]) or side
            pts = _leg_points(root, knee, tip, leg_bones,
                              markers.get(f"mk_{chain}_hip"), markers.get(f"mk_{chain}_ankle"))
            seg = [M.dist(a, b) for a, b in zip(pts, pts[1:])]
            total = sum(seg)
            hang = root
            twin = "leg_" + ("R" if chain[4] == "L" else "L") + chain[5:]
            if "mk_quadruped" in markers and f"mk_{twin}_root" in markers:
                # Four-legged: both legs of a pair hang off the same body
                # bone, found from their mean root (a model posed mid-stride
                # has one leg a bone further back than the other).
                t = markers[f"mk_{twin}_root"]
                hang = (root[0], 0.5 * (root[1] + t[1]), 0.5 * (root[2] + t[2]))
            f, _ = project(line, hang)
            parent = spine_of(f)
            us, acc = [], 0.0
            upper_rot, lower_rot = ik.leg_frames(root, knee, tip, side)
            n_upper = len(LEG_SPLITS[leg_bones][0])
            for k in range(leg_bones):
                us.append(acc / total)
                acc += seg[k]
                rot = _bone_rot(pts[k], pts[k + 1], upper_rot if k < n_upper else lower_rot)
                joints.append(Joint(f"{chain}_{k:02d}", parent, chain, us[-1], pts[k], rot))
                parent = len(joints) - 1
            chains[chain] = us
            lengths[chain] = total / body_length
            leg_info[chain] = {"root": root, "knee": knee, "tip": tip, "side": side,
                               "groups": (upper_rot, lower_rot)}
            ankle = markers.get(f"mk_{chain}_ankle")
            if ankle is not None and len(LEG_SPLITS[leg_bones][1]) == 2:
                leg_info[chain]["ankle"] = ankle
                leg_info[chain]["shin_rest"] = ik.leg_frames(root, knee, ankle, side)[1]
            continue
        n = fins[chain]
        if chain == "tail_fin":
            a, b = markers["mk_tail"], markers["mk_tail_fin_tip"]
            parent = spine_index[n_spine - 1]
        else:
            a, b = markers[f"mk_{chain}_root"], markers[f"mk_{chain}_tip"]
            f, _ = project(line, a)
            parent = spine_of(f)
        if M.dist(a, b) < 1e-6:
            raise RigError(f"{chain}: root and tip markers are at the same place")
        for k in range(n):
            pa = M.lerp(a, b, k / n)
            pb = M.lerp(a, b, (k + 1) / n)
            rot = bone_frame(M.sub(pb, pa), up)
            joints.append(Joint(f"{chain}_{k:02d}", parent, chain, k / n, pa, rot))
            parent = len(joints) - 1
        chains[chain] = [k / n for k in range(n)]
        lengths[chain] = M.dist(a, b) / body_length

    # Fingers (a person's hands, spec-humanoid): two bones each, root ->
    # middle joint -> tip, hanging off the hand (the arm's last bone).
    fingers = sorted({k[3:-5] for k in markers if k.startswith("mk_finger_") and k.endswith("_root")})
    finger_info = {}
    for chain in fingers:
        side = chain[7]
        arm = f"leg_{side}1"
        if arm not in leg_info or f"mk_{chain}_tip" not in markers:
            continue
        pts = [markers[f"mk_{chain}_root"], markers.get(f"mk_{chain}_mid"), markers[f"mk_{chain}_tip"]]
        if pts[1] is None:
            pts[1] = M.lerp(pts[0], pts[2], 0.5)
        if min(M.dist(a, b) for a, b in zip(pts, pts[1:])) < 1e-6:
            continue
        parent = max(i for i, j in enumerate(joints) if j.chain == arm)
        total = M.dist(pts[0], pts[1]) + M.dist(pts[1], pts[2])
        us = [0.0, M.dist(pts[0], pts[1]) / total]
        for k in range(2):
            rot = bone_frame(M.sub(pts[k + 1], pts[k]), up)
            joints.append(Joint(f"{chain}_{k:02d}", parent, chain, us[k], pts[k], rot))
            parent = len(joints) - 1
        chains[chain] = us
        lengths[chain] = total / body_length
        finger_info[chain] = {"points": pts, "arm": arm}
    if finger_info:
        notes.append(f"{len(finger_info)} fingers of 2 bones each")

    # Limbs held up off the ground in the model (a crab's claws, a mantis's
    # raptorial legs) do not walk: they ride with
    # the body and stay out of the gait (spec-v0.2-legs §6.3).
    if leg_info:
        g = markers["mk_ground"][2] if "mk_ground" in markers else min(v["tip"][2] for v in leg_info.values())
        for c, v in leg_info.items():
            length = M.dist(v["root"], v["knee"]) + M.dist(v["knee"], v["tip"])
            # Held: up in the model, or a thick limb the analysis marked
            # (a whip scorpion's pedipalps rest low but are not walked on).
            # Only the front pair is held up for good (claws, raptorial legs,
            # pedipalps); a walking leg lifted in the scan (a crab holding its
            # first walking legs out level) still walks.
            front = c.endswith("1") and not c[-2].isdigit()
            v["raised"] = (front and v["tip"][2] - g > RAISED_SHARE * length) or f"mk_{c}_held" in markers
        # One front foot alone off the ground counts from the other front
        # foot, not the lowest foot: a grasshopper on a slope, one front leg
        # a little higher, still walks; a fiddler crab's one big claw is held.
        fronts = [c for c in leg_info if c in ("leg_L1", "leg_R1")]
        if len(fronts) == 2 and sum(leg_info[c]["raised"] for c in fronts) == 1:
            up, down = sorted(fronts, key=lambda c: not leg_info[c]["raised"])
            v = leg_info[up]
            length = M.dist(v["root"], v["knee"]) + M.dist(v["knee"], v["tip"])
            if f"mk_{up}_held" not in markers and \
                    v["tip"][2] - leg_info[down]["tip"][2] <= RAISED_SHARE * length:
                v["raised"] = False
        up_legs = sorted(c for c, v in leg_info.items() if v["raised"])
        if up_legs and len(up_legs) < len(leg_info):
            notes.append("held off the ground in the model, ride with the body and do not walk: "
                         + ", ".join(up_legs))
        elif up_legs:
            for v in leg_info.values():
                v["raised"] = False          # every foot up: the scan floats, they all walk
    # Feet that lie flat on the ground (a mantis's tarsus): the ankle is on
    # the ground and the last bone runs level from it to the tip. The IK
    # places the ankle and keeps that bone level, like a foot (§6.4).
    if leg_info:
        g = markers["mk_ground"][2] if "mk_ground" in markers else min(v["tip"][2] for v in leg_info.values())
        flat = []
        for c, v in leg_info.items():
            a = v.get("ankle")
            if a is None or v.get("raised"):
                continue
            length = M.dist(v["root"], v["knee"]) + M.dist(v["knee"], a) + M.dist(a, v["tip"])
            toe = M.dist(a, v["tip"])
            if a[2] - g <= FLAT_ANKLE * length and toe > 0 and abs(a[2] - v["tip"][2]) <= FLAT_SLOPE * toe:
                v["flat"] = True
                flat.append(c)
        if flat:
            notes.append("feet lie flat on the ground, placed at the ankle: " + ", ".join(sorted(flat)))
    stance_notes = []
    paired = "mk_quadruped" in markers
    humanoid = "mk_humanoid" in markers
    if humanoid:
        # A person's foot is flat on the ground from the ankle to the toes,
        # and stands where it is modelled: legs straight under the hips are
        # how people stand (the walk bends the knees).
        for c, v in leg_info.items():
            if not v.get("raised") and v.get("ankle") is not None:
                v["flat"] = True
    for c, v in sorted(leg_info.items()):
        if humanoid and v.get("raised"):
            # A person's arms hang at the sides at rest, a little out and
            # forward, the elbow a little bent: animations start from there,
            # not from the T-pose the model is bound in.
            L = M.dist(v["root"], v["knee"]) + M.dist(v["knee"], v["tip"])
            sg = 1.0 if v["root"][0] >= 0 else -1.0
            v["stance"] = M.add(v["root"], (sg * ARM_HANG[0] * L, -ARM_HANG[1] * L, -ARM_HANG[2] * L))
        elif v.get("raised") or humanoid:
            v["stance"] = v["tip"]
        elif v.get("flat"):
            # the leg that has to bend ends at the ankle; the foot rides along
            toe = M.sub(v["tip"], v["ankle"])
            v["stance"] = M.add(_stance(dict(v, tip=v["ankle"])), toe)
        else:
            v["stance"] = _stance(v)
        moved = M.dist(v["stance"], v["tip"]) / body_length
        if moved > 1e-6 and not (humanoid and v.get("raised")):
            stance_notes.append(f"{c} {moved:.3f}")
    if humanoid and any(v.get("raised") for v in leg_info.values()):
        notes.append("arms hang at the sides at rest (bound in the model's T-pose)")
    if stance_notes:
        notes.append("legs nearly straight in the model: feet stand closer in so the knees can bend "
                     "(BL): " + ", ".join(stance_notes))
    if paired:
        # Four-legged: each foot stands under its shoulder or hip (the mean
        # of the pair's roots along the body, its own side across), the leg
        # as straight as it is in the model. A model posed mid-stride has one
        # fore foot far ahead of the other: standing it level would fold the
        # other leg double. The gait crouches when it needs room to step.
        moved = []
        for k in ("1", "2"):
            a, b = leg_info.get(f"leg_L{k}"), leg_info.get(f"leg_R{k}")
            if a is None or b is None or a.get("raised") or b.get("raised"):
                continue
            y = 0.5 * (a["root"][1] + b["root"][1])
            for leg in (a, b):
                end = leg["ankle"] if leg.get("flat") else leg["tip"]
                toe = M.sub(leg["tip"], end)
                l1, l2 = M.dist(leg["root"], leg["knee"]), M.dist(leg["knee"], end)
                reach = STANCE_QUAD * (l1 + l2)
                x, z = leg["tip"][0], leg["tip"][2]
                # the end of the bending leg (ankle of a flat foot), pulled in
                # sideways if it is out of reach
                ex, ez = x - toe[0], z - toe[2]
                r = leg["root"]
                dz = r[2] - ez
                side = math.sqrt(max(0.0, reach * reach - dz * dz))
                if abs(ex - r[0]) > side:
                    ex = r[0] + math.copysign(side, ex - r[0])
                    x = ex + toe[0]
                # A leg longer than its shoulder is high (modelled reaching
                # out) stands a little ahead or behind, the way the model
                # reaches, so it is not folded double; at most STAGGER of it.
                dlat = ex - r[0]
                fore = math.sqrt(max(0.0, reach * reach - dz * dz - dlat * dlat))
                lean = math.copysign(min(fore, STAGGER * (l1 + l2)), end[1] - r[1]) if fore > 1e-9 else 0.0
                new = (x, y + lean + (leg["tip"][1] - end[1]), z)
                moved.append(M.dist(new, leg["stance"]) / body_length)
                leg["stance"] = new
        if moved and max(moved) > 0.01:
            notes.append(f"feet stand under their shoulders and hips: moved up to {max(moved):.3f} BL")
    feet = {c: M.scale(v["stance"], 1.0 / body_length) for c, v in leg_info.items()}
    def _reach(v):
        # A flat foot's tip is the ankle plus a fixed foot: reach from a root
        # shifted by the foot, with the leg ending at the ankle.
        end = v["ankle"] if v.get("flat") else v["tip"]
        root = M.add(v["root"], M.sub(v["tip"], end))
        l1, l2 = M.dist(v["root"], v["knee"]), M.dist(v["knee"], end)
        # Folded as far as the knee check allows (plus a margin), not flat
        # shut: a leg with equal thigh and shin would otherwise fold to 0.
        k = math.radians(knee_min + FOLD_MARGIN_DEG)
        folded = math.sqrt(max(0.0, l1 * l1 + l2 * l2 - 2.0 * l1 * l2 * math.cos(k)))
        return (M.scale(root, 1.0 / body_length), (l1 + l2) / body_length, folded / body_length)
    knee_min = (thresholds or {}).get("legs", {}).get("knee_min_deg", 20)
    reach = {c: _reach(v) for c, v in leg_info.items()}
    body_frames = {}
    spine_j = [j for j in joints if j.chain == "spine"]
    for a, b in zip(spine_j, spine_j[1:] + [None]):
        far = b.pos if b is not None else point_at(line, 1.0)
        body_frames[a.name] = (a.rot, M.dist(a.pos, far) / body_length)
    heads = {j.name: M.scale(j.pos, 1.0 / body_length) for j in spine_j}
    leg_parent = {}
    for c in leg_info:
        first = next((j for j in joints if j.chain == c), None)
        if first is not None and first.parent is not None and joints[first.parent].chain == "spine":
            leg_parent[c] = joints[first.parent].name
    skeleton = Skeleton(chains, lengths, feet, reach,
                        raised={c for c, v in leg_info.items() if v.get("raised")}, frames=body_frames,
                        heads=heads, leg_parent=leg_parent)
    # Joint order must match the skeleton's bone order so names, indices and
    # glTF joints line up.
    assert [j.name for j in joints] == [b.name for b in skeleton.bones]
    rig = Rig(joints, skeleton, body_length, line, notes, leg_info, limb_info)
    rig.generic = generic
    rig.quadruped = "mk_quadruped" in markers
    rig.humanoid = "mk_humanoid" in markers
    rig.fingers = finger_info
    if leg_info:
        tips_z = [v["tip"][2] for v in leg_info.values()]
        rig.ground_z = markers["mk_ground"][2] if "mk_ground" in markers else min(tips_z)
    return rig


def rest_world_check(rig):
    """Re-derive world transforms from rest locals; returns max position error."""
    world = []
    err = 0.0
    for i, j in enumerate(rig.joints):
        t, q = rig.rest_local(i)
        r = M.quat_to_mat3(q)
        if j.parent is None:
            world.append((r, t))
        else:
            pr, pt = world[j.parent]
            world.append((M.mat3_mul(pr, r), M.add(pt, M.mat3_vec(pr, t))))
        err = max(err, M.dist(world[-1][1], j.pos))
    return err


def angle_deg(a, b):
    return math.degrees(math.acos(max(-1.0, min(1.0, M.dot(M.normalize(a), M.normalize(b))))))
