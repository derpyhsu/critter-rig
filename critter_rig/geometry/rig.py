"""Build the skeleton from markers (spec §7.3). Reads markers only.

Every rig follows the same template (spec §6.6): root at the origin, a spine
chain head -> tail, optional fin chains; bone local +Y runs along the bone,
local +Z is the creature's up.
"""

import math

from ..core import mathutil as M
from ..core.ops.base import Skeleton

FIN_CHAINS = ("fin_L", "fin_R", "fin_D", "fin_V")
DEFAULT_THRESHOLDS = {
    "bones": {"max": 16, "spine_max": 10, "spine_min": 5, "fin_max_per_chain": 3},
}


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
    def __init__(self, joints, skeleton, body_length, centerline, notes):
        self.joints = joints
        self.skeleton = skeleton
        self.body_length = body_length
        self.centerline = centerline   # [(point, arc fraction)] head -> tail
        self.notes = notes             # budget decisions, for the report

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
    keys = ["mk_head", "mk_spine_1", "mk_spine_2", "mk_spine_3", "mk_tail"]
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
    n_spine, fins, notes = allocate(fins_present, thresholds, fin_bones)

    if body_length is None:
        far = markers.get("mk_tail_fin_tip", markers["mk_tail"])
        body_length = spine_len + (M.dist(markers["mk_tail"], far) if has_tail_fin else 0.0)

    joints = [Joint("root", None, "root", 0.0, (0.0, 0.0, 0.0), M.IDENTITY3)]
    spine_pts = [point_at(line, i / n_spine) for i in range(n_spine + 1)]
    for i in range(n_spine):
        rot = bone_frame(M.sub(spine_pts[i + 1], spine_pts[i]), up)
        parent = 0 if i == 0 else len(joints) - 1
        joints.append(Joint(f"spine_{i:02d}", parent, "spine", i / n_spine, spine_pts[i], rot))
    spine_index = {i: 1 + i for i in range(n_spine)}

    chains = {"spine": [i / n_spine for i in range(n_spine)]}
    lengths = {"spine": spine_len / body_length}
    for chain in sorted(fins):
        n = fins[chain]
        if chain == "tail_fin":
            a, b = markers["mk_tail"], markers["mk_tail_fin_tip"]
            parent = spine_index[n_spine - 1]
        else:
            a, b = markers[f"mk_{chain}_root"], markers[f"mk_{chain}_tip"]
            f, _ = project(line, a)
            parent = spine_index[min(n_spine - 1, int(f * n_spine))]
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

    skeleton = Skeleton(chains, lengths)
    # Joint order must match the skeleton's bone order so names, indices and
    # glTF joints line up.
    assert [j.name for j in joints] == [b.name for b in skeleton.bones]
    return Rig(joints, skeleton, body_length, line, notes)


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
