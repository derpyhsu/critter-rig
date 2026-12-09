"""Humanoids standing in a T-pose (or A-pose): two feet on the ground, two
arms out to the sides, a head on top (spec-humanoid).

Writes the markers of a legged creature so the legged rig, IK, gait and
checks work as they do for four-legged animals:

- arms: leg_L1 / leg_R1, held off the ground (they ride with the body and
  do not walk), root at the shoulder, knee at the elbow, ankle at the wrist,
  tip at the end of the hand;
- legs: leg_L2 / leg_R2, root at the hip, knee, ankle, tip at the toes; the
  foot lies flat on the ground;
- body line: top of the head (mk_head) down the neck and spine to the
  middle of the hips (mk_tail), with joints at the neck, the chest and the
  waist (mk_body_split_*), so the body gets head, chest, belly and pelvis
  bones.

Creature space as for animals: up +Z, the face toward -Y, the left hand at
+X. The model's front is the side its toes point to.

Steps:

1. Frame: Z the file's up; X the widest horizontal direction (the arms).
2. Solid voxels, depth, the deepest cell (the chest) as the core, a tree of
   bands walked out from it; far ends with branches of their own.
3. Feet: the two far ends near the ground, one each side. Hands: on each
   side the far end furthest out, well above the feet. Head: the highest far
   end near the middle. Missing any: not a humanoid (None).
4. Each limb: where the path from the core leaves the thick body is its
   root (shoulder, hip); its two bends are the elbow and wrist, or the knee
   and ankle. Straight limbs bend a little the way people bend (elbows
   back, knees forward).
"""

import math

from ..core import mathutil as M
from .analyze import Analysis, sample_surface, edge_points
from . import analyze_generic as G
from . import analyze_quad as Q

GRID = 72
N_SAMPLES = 40000
PERSIST = 0.06       # a far end counts if its branch runs this share of the height on its own
FOOT_HEIGHT = 0.1    # a far end this low (share of the height) is a foot
FOOT_APART = 0.2     # far ends on the ground further apart than this (share of the height) are two feet
HAND_UP = 0.35       # hands are at least this share of the height above the ground
HAND_OUT = 0.25      # ...and this share of the arm span out from the middle
SPAN_MIN = 0.5       # the arm span is at least this share of the height (T or A pose)
HEAD_MID = 0.15      # the head is within this share of the span of the middle
KNEE_BEND = 0.04     # a straight knee or elbow is bent this share of the limb
FOOT_SHARE = 0.35    # the foot (ankle to toes) is at most this share of the leg
HAND_SHARE = 0.3     # the hand (wrist to fingertips) is at most this share of the arm
SPINE_POINTS = 9
ELBOW_AT = 0.4       # the elbow, share of the way from the shoulder to the fingertips
WRIST_AT = 0.76      # the wrist
FINGER_GAP = 3.0     # finger pieces are apart when more than this many sample spacings lie between them
FINGER_SAMPLES = 6000  # surface samples over each hand
FINGER_SLICES = 24   # slices across the hand, wrist to fingertips
FINGER_MIN = 0.2     # a finger runs at least this share of the hand on its own
KNEE_AT = 0.5        # the knee, share of the way from the hip to the ankle
TORSO_LO = 0.4      # the torso's width is measured from this share of the height up
ARMPIT = 0.08        # the torso's width is measured this share of the height below the arms
GAP = 0.006          # the legs are apart where the middle this close to the centre line is empty
CROTCH_MAX = 0.6     # the crotch is below this share of the height
FOOT_ROWS = 0.05     # the bottom of a foot (share of the height)
ANKLE_UP = 0.06      # the ankle is this share of the height off the ground
ARM_BAND = 0.12      # arm cells are within this share of the height of the hands' height
SHOULDER_IN = 0.75   # the shoulder joint sits this share of the torso's half width out
HIP_UP = 0.04        # the hip joint sits this share of the height above the crotch
NECK_UP = 0.3        # the neck joint is this share of the way from the shoulders to the top of the head


def _frame(pts):
    """Z up; X along the arms (the widest horizontal spread), Y = Z x X."""
    c = tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))
    flat = [(p[0] - c[0], p[1] - c[1]) for p in pts]
    # the widest horizontal direction, not the principal axis: a T-pose's
    # arms are thin, but they are what is furthest out
    best = None
    for k in range(90):
        a = math.pi * k / 90
        u = (math.cos(a), math.sin(a))
        s = [p[0] * u[0] + p[1] * u[1] for p in flat]
        spread = max(s) - min(s)
        if best is None or spread > best[0]:
            best = (spread, u)
    x = (best[1][0], best[1][1], 0.0)
    z = (0.0, 0.0, 1.0)
    y = M.cross(z, x)
    lo = min(p[2] for p in pts)
    return {"origin": (c[0], c[1], lo), "x": x, "y": y, "z": z}


def _limb(nodes, pos, path, body_depth):
    """(root, polyline from where the limb leaves the body to its end)."""
    line = [pos[n] for n in path]
    k0 = 0
    for k in range(len(path) - 1, -1, -1):
        if nodes[path[k]]["depth_max"] >= 0.5 * body_depth:
            k0 = k
            break
    k1 = next((k for k in range(k0 + 1, len(path))
               if nodes[path[k]]["depth_max"] < 0.5 * body_depth), min(k0 + 1, len(path) - 1))
    return line[k0], G._smooth(line[k1:])


def _bend(root, mid, tip, want, share):
    """mid moved off the root-tip line toward want by share of the limb
    when the model has it (nearly) straight."""
    axis = M.sub(tip, root)
    length = M.norm(axis)
    if length < 1e-9:
        return mid
    u = M.scale(axis, 1.0 / length)
    t = max(0.25, min(0.75, M.dot(M.sub(mid, root), u) / length))
    on = M.add(root, M.scale(axis, t))
    w = M.sub(want, M.scale(u, M.dot(want, u)))
    if M.norm(w) < 1e-6:
        return mid
    w = M.normalize(w)
    if M.dot(M.sub(mid, on), w) >= share * length:
        return mid
    return M.add(on, M.scale(w, share * length))


def _at(line, t):
    """The point t of the way along a polyline (by length)."""
    seg = [M.dist(a, b) for a, b in zip(line, line[1:])]
    want, acc = t * sum(seg), 0.0
    for (a, b), s_ in zip(zip(line, line[1:]), seg):
        if acc + s_ >= want and s_ > 0:
            return M.lerp(a, b, (want - acc) / s_)
        acc += s_
    return line[-1]


def _cap_end(root, a, b, tip, share):
    """The last joint b no further from the tip than share of the limb."""
    L = M.dist(root, a) + M.dist(a, b) + M.dist(b, tip)
    end = M.dist(b, tip)
    if L > 1e-9 and end > share * L:
        b = M.lerp(tip, b, share * L / end)
    return b


def _clusters(pts, gap):
    """Groups of 2D points (y, z) closer than gap to one another (single link)."""
    n = len(pts)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    cell = {}
    for i, p in enumerate(pts):
        cell.setdefault((int(p[0] // gap), int(p[1] // gap)), []).append(i)
    for (cx, cy), idx in cell.items():
        near = [j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for j in cell.get((cx + dx, cy + dy), [])]
        for i in idx:
            for j in near:
                if j > i and (pts[i][0] - pts[j][0]) ** 2 + (pts[i][1] - pts[j][1]) ** 2 <= gap * gap:
                    parent[find(i)] = find(j)
    out = {}
    for i in range(n):
        out.setdefault(find(i), []).append(i)
    return list(out.values())


def _fingers(pts, sg, wrist, tip, gap):
    """[(root, middle joint, tip)] of the fingers of one hand, from surface
    points past the wrist: the hand is cut across in slices from the
    fingertips in; each slice falls apart into one piece per finger, and a
    finger runs in until its piece joins the others (the palm). Fingers
    shorter than FINGER_MIN of the hand are bumps, not fingers."""
    hand = abs(tip[0] - wrist[0])
    if hand < 1e-6 or len(pts) < 40:
        return []
    n = FINGER_SLICES
    x0 = sg * wrist[0]
    x1 = max(sg * q[0] for q in pts)
    step = (x1 - x0) / n
    tracks = []          # [{"pts": [(x, centroid)], "open": bool}]
    many = False         # the hand has fallen apart into fingers
    for k in range(n - 1, -1, -1):
        lo, hi = x0 + k * step, x0 + (k + 1) * step
        sl = [q for q in pts if lo <= sg * q[0] < hi]
        if not sl:
            continue
        groups = _clusters([(q[1], q[2]) for q in sl], gap)
        cents = [tuple(sum(sl[i][d] for i in g) / len(g) for d in range(3)) for g in groups if len(g) >= 3]
        if len(cents) <= 1 and many:
            break        # the palm: everything is one piece again
        many = many or len(cents) >= 2
        for c in cents:
            best = None
            for t in tracks:
                if not t["open"]:
                    continue
                last = t["pts"][-1]
                d = math.hypot(last[1] - c[1], last[2] - c[2])
                if d < 2.5 * gap and (best is None or d < best[0]):
                    best = (d, t)
            if best is None:
                tracks.append({"pts": [c], "open": True})
            else:
                best[1]["pts"].append(c)
    out = []
    for t in tracks:
        line = t["pts"][::-1]                  # base -> tip
        length = sum(M.dist(a, b) for a, b in zip(line, line[1:]))
        if len(line) < 3 or length < FINGER_MIN * hand:
            continue
        tip_p = max(pts, key=lambda q: (sg * q[0] if abs(q[1] - line[-1][1]) < gap and abs(q[2] - line[-1][2]) < 2 * gap else -1e9))
        out.append((line[0], line[len(line) // 2], tip_p))
    if len(out) < 2:
        return []        # one piece all along: a mitten or a fist, not fingers
    # thumb first: front to back (-Y to +Y)
    out.sort(key=lambda f: f[0][1])
    return out[:5]


def _no(k):
    """Not a humanoid (k: which test failed, for debugging)."""
    import os
    if os.environ.get("CRITTER_DEBUG"):
        print("humanoid: no", k)
    return None


def analyze(mesh, up=(0.0, 0.0, 1.0)):
    pts = sample_surface(mesh, N_SAMPLES)
    frame = _frame(pts)
    o = frame["origin"]

    def to_c(p):
        d = M.sub(p, o)
        return (M.dot(d, frame["x"]), M.dot(d, frame["y"]), M.dot(d, frame["z"]))
    coords = [to_c(p) for p in pts + edge_points(mesh, Q._bbox_size(mesh) / GRID / 2)]
    ext = [max(p[i] for p in coords) - min(p[i] for p in coords) for i in range(3)]
    size, height, span = max(ext), ext[2], ext[0]
    if height < 1e-9 or span < SPAN_MIN * height or ext[1] > 0.8 * height:
        return _no(1)          # lying down, or not spread like a T
    saved = G.GRID
    G.GRID = GRID
    try:
        solid, center, h = G._voxelize(coords, size)
    finally:
        G.GRID = saved
    cells = [center(q) for q in solid]
    ground = min(c[2] for c in cells)
    mid_x = 0.5 * (min(c[0] for c in cells) + max(c[0] for c in cells))
    cells = [(c[0] - mid_x, c[1], c[2] - ground) for c in cells]
    height = max(c[2] for c in cells)
    span = max(c[0] for c in cells) - min(c[0] for c in cells)
    rows = {}
    for c in cells:
        rows.setdefault(int(c[2] / h), []).append(c)
    nz = max(rows) + 1

    def row(k):
        return rows.get(k, [])

    # Arms: the rows the furthest cells are in; on each side the hand is the
    # cell furthest out, and the arm runs in from there.
    far_l = max(cells, key=lambda c: c[0])
    far_r = min(cells, key=lambda c: c[0])
    arm_z = 0.5 * (far_l[2] + far_r[2])
    if arm_z < HAND_UP * height or min(far_l[0], -far_r[0]) < HAND_OUT * span:
        return _no(2)
    # Torso: the widest the body is below the armpits, above the hips.
    # per row between the hips and the arms, how far the body runs out from
    # the middle without a gap (hands hanging lower are apart from it)
    widths = []
    for k in sorted(rows):
        z = (k + 0.5) * h
        if not (TORSO_LO * height <= z <= arm_z - ARMPIT * height):
            continue
        xs = sorted(abs(c[0]) for c in rows[k])
        if not xs or xs[0] > 2 * h:
            continue
        w = xs[0]
        for x in xs[1:]:
            if x - w > 2.5 * h:
                break
            w = x
        widths.append(w)
    if not widths:
        return _no(3)
    widths.sort()
    torso_w = widths[int(0.75 * (len(widths) - 1))]
    if torso_w > 0.6 * min(far_l[0], -far_r[0]):
        return _no(4)          # no arms standing out from the body
    # Legs: rows near the ground where the middle is empty and both sides
    # are not; the highest such row under the body is the crotch. (Feet
    # often touch, so the run may start a little above the ground.)
    gap = max(GAP * height, 0.75 * h)
    sep = []
    for k in range(nz):
        r = [c for c in row(k) if abs(c[0]) <= torso_w]
        if not r:
            continue
        mid = any(abs(c[0]) < gap for c in r)
        left = any(c[0] >= gap for c in r)
        right = any(c[0] <= -gap for c in r)
        sep.append((k, (not mid) and left and right))
    crotch = None
    for k, ok in sep:
        z = (k + 0.5) * h
        if ok and FOOT_HEIGHT * height <= z <= CROTCH_MAX * height:
            crotch = z
    if crotch is None:
        return _no(5)
    # head: the top of the body over the middle
    top = max(c[2] for c in cells if abs(c[0]) < torso_w)
    if top <= arm_z:
        return _no(6)
    notes = ["humanoid: two feet on the ground, two arms out, a head on top (spec-humanoid)"]

    def centroid(cs):
        return tuple(sum(c[i] for c in cs) / len(cs) for i in range(3))

    # leg lines: per row, the cells of that side under the body
    legs = {}
    for side, sg in (("L", 1.0), ("R", -1.0)):
        line = []
        for k in range(nz):
            z = (k + 0.5) * h
            if z > crotch:
                break
            r = [c for c in row(k) if sg * c[0] > 0 and abs(c[0]) <= torso_w]
            if r:
                line.append(centroid(r))
        if len(line) < 4:
            return _no(7)
        legs[side] = line
    # The front is where the toes point: the bottom rows of a foot reach
    # further one way than the ankle above them.
    def foot_cells(sg):
        return [c for c in cells if c[2] <= FOOT_ROWS * height and sg * c[0] > 0 and abs(c[0]) <= torso_w]
    fy = []
    for sg, side in ((1.0, "L"), (-1.0, "R")):
        fc = foot_cells(sg)
        ank = legs[side][min(len(legs[side]) - 1, int(ANKLE_UP * height / h))]
        ys = [c[1] for c in fc]
        fy.append((min(ys) - ank[1], max(ys) - ank[1]))
    front_minus = sum(-a for a, _ in fy) >= sum(b for _, b in fy)    # toes reach further to -Y
    flip = not front_minus

    def fix(p):
        return (-p[0], -p[1], p[2]) if flip else p
    if flip:
        frame = {"origin": frame["origin"], "x": M.scale(frame["x"], -1.0),
                 "y": M.scale(frame["y"], -1.0), "z": frame["z"]}
        cells = [fix(c) for c in cells]
        rows = {}
        for c in cells:
            rows.setdefault(int(c[2] / h), []).append(c)
        legs = {("R" if s == "L" else "L"): [fix(q) for q in ln] for s, ln in legs.items()}
        far_l, far_r = fix(far_r), fix(far_l)
    # origin: middle between the hands, at the feet (input coordinates)
    sx = -mid_x if flip else mid_x
    frame["origin"] = M.add(o, M.add(M.scale(frame["x"], sx), M.scale(frame["z"], ground)))
    # (o + mid_x * x_old + ground * z: x_old = -x_new when flipped)

    markers = {}

    def put(name, p, conf=0.8):
        markers[name] = {"pos": tuple(p), "confidence": conf, "confirmed": False}

    found = {}
    for side, sg in (("L", 1.0), ("R", -1.0)):
        # arm: per column outward from the torso, the middle of that column
        far = far_l if sg > 0 else far_r
        cols = {}
        for c in cells:
            if sg * c[0] > torso_w and abs(c[2] - arm_z) < ARM_BAND * height:
                cols.setdefault(int(sg * c[0] / h), []).append(c)
        arm = [centroid(cols[k]) for k in sorted(cols)]
        if len(arm) < 4:
            return _no(8)
        shoulder = (sg * SHOULDER_IN * torso_w, arm[0][1], arm[0][2])
        pts_a = [shoulder] + arm[1:-1] + [far]
        # a T-pose arm is straight: elbow and wrist by the arm's proportions
        elbow, wrist = _at(pts_a, ELBOW_AT), _at(pts_a, WRIST_AT)
        elbow = _bend(shoulder, elbow, far, (0.0, 1.0, 0.0), KNEE_BEND)
        found[f"leg_{side}1"] = {"root": shoulder, "knee": elbow, "ankle": wrist, "tip": far}
        # leg: from the hip down; the foot's tip is its furthest forward
        # bottom cell
        line = legs[side][::-1]
        hip = (line[0][0], line[0][1], crotch + HIP_UP * height)
        fc = [c for c in cells if c[2] <= FOOT_ROWS * height and sg * c[0] > 0 and abs(c[0]) <= torso_w]
        toe = min(fc, key=lambda c: c[1])
        toe = (toe[0], toe[1], 0.0)
        ankle_k = min(len(legs[side]) - 1, int(ANKLE_UP * height / h))
        ankle = legs[side][ankle_k]
        # the knee: the bend of the leg between hip and ankle
        upper = [hip] + [q for q in line if q[2] > ankle[2]] + [ankle]
        # the knee halfway down (thigh and shin are about as long)
        knee = _at(upper, KNEE_AT)
        knee = _bend(hip, knee, ankle, (0.0, -1.0, 0.0), KNEE_BEND)
        found[f"leg_{side}2"] = {"root": hip, "knee": knee, "ankle": ankle, "tip": toe}
    for c, leg in found.items():
        for part in ("root", "knee", "ankle", "tip"):
            put(f"mk_{c}_{part}", leg[part])
        if c.endswith("1"):
            put(f"mk_{c}_held", leg["tip"])
    # Fingers: past the wrist, the hand splits into separate fingers.
    n_fingers = {}
    cpos = [fix((q[0] - mid_x, q[1], q[2] - ground)) for q in (to_c(p) for p in mesh.positions)]
    for side, sg in (("L", 1.0), ("R", -1.0)):
        arm = found[f"leg_{side}1"]
        cut = sg * arm["ankle"][0] - 0.02 * height
        tris = [t for t in mesh.triangles if all(sg * cpos[i][0] > cut for i in t)]
        if not tris:
            continue
        from .mesh import Mesh as _Mesh
        hand = _Mesh(cpos, tris)
        area = sum(M.norm(M.cross(M.sub(cpos[b], cpos[a]), M.sub(cpos[c], cpos[a]))) * 0.5 for a, b, c in tris)
        hp = sample_surface(hand, FINGER_SAMPLES)
        spacing = math.sqrt(area / FINGER_SAMPLES)
        fingers = _fingers(hp, sg, arm["ankle"], arm["tip"], FINGER_GAP * spacing)
        n_fingers[side] = len(fingers)
        for k, (root_f, mid_f, tip_f) in enumerate(fingers, start=1):
            put(f"mk_finger_{side}{k}_root", root_f)
            put(f"mk_finger_{side}{k}_mid", mid_f)
            put(f"mk_finger_{side}{k}_tip", tip_f)

    # Body line: from the top of the head down the middle of the body to the hips.
    hips = M.scale(M.add(found["leg_L2"]["root"], found["leg_R2"]["root"]), 0.5)
    shoulders = M.scale(M.add(found["leg_L1"]["root"], found["leg_R1"]["root"]), 0.5)
    spine = []
    for k in range(nz - 1, -1, -1):
        z = (k + 0.5) * h
        if z < hips[2]:
            break
        r = [c for c in rows.get(k, []) if abs(c[0]) < (0.5 * torso_w if z < arm_z + ARM_BAND * height
                                                         and z > arm_z - ARM_BAND * height else torso_w)]
        if r:
            q = centroid(r)
            spine.append((0.0, q[1], q[2]))
    spine = [(0.0, spine[0][1], top)] + spine + [(0.0, hips[1], hips[2])]
    line = G._smooth(spine, rounds=3)
    sp = G._resample(line, SPINE_POINTS)
    put("mk_head", sp[0])
    for k in range(1, SPINE_POINTS - 1):
        put(f"mk_spine_{k}", sp[k])
    put("mk_tail", sp[-1])
    # body joints: neck (a little above the shoulders), chest, waist
    neck_z = shoulders[2] + NECK_UP * (top - shoulders[2])
    waist_z = hips[2] + 0.4 * (shoulders[2] - hips[2])
    chest_z = 0.5 * (shoulders[2] + waist_z)
    fine = G._resample(line, 80)
    for k, zv in enumerate((neck_z, waist_z, chest_z), start=1):
        put(f"mk_body_split_{k}", min(fine, key=lambda q: abs(q[2] - zv)))
    # the back (+Y) is "up" for the bones of an upright body
    put("mk_up", M.add(shoulders, (0.0, 0.5 * height, 0.0)))
    put("mk_ground", (0.0, 0.0, 0.0), 1.0)
    put("mk_humanoid", sp[0], 1.0)
    if n_fingers.get("L") or n_fingers.get("R"):
        notes.append(f"fingers: {n_fingers.get('L', 0)} on the left hand, {n_fingers.get('R', 0)} on the right")
    notes.append(f"height {height:.3f}, arm span {span:.3f}, crotch at {crotch / height:.2f} of the height"
                 + ("; turned round (the toes point to +Y in the file)" if flip else ""))
    an = Analysis({k: list(v) for k, v in frame.items()}, markers, G._length(line), notes,
                  {"cells": len(solid)})
    an.body = "humanoid"
    return an
