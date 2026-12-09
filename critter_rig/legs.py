"""Planted feet: turn foot targets into leg rotations, and check the result
(spec-v0.2-legs §7.3, §8).

After a clip is evaluated, every frame:
  1. the body (root, spine) is posed from the ops as usual;
  2. each foot's target is its rest foothold plus any offset the ops gave
     (gait swing, reach...); a foot with no offset stays where it stood;
  3. two-bone IK places the knee, with the pole following the body;
  4. the solved bone frames become the leg bones' rotation deltas.
The exported clip is plain bone rotations: the IK is baked.
"""

import math

from . import pose
from .core import ik
from .core.ops import gait as gaitmod
from .core import keys as keymod
from .core import mathutil as M
from .core.ops.base import Delta
from .geometry.rig import LEG_SPLITS

SINK_MAX = 60.0   # degrees from upright: the flattest a sinking foot gets (gait sink)
ON_GROUND = 1e-6     # BL: a foot whose target is this close to the ground is planted


def _root_xf(local_root):
    t, q, s = local_root
    return t, M.quat_to_mat3(q), s


def _to_world(xf, p):
    t, r, s = xf
    return M.add(t, M.mat3_vec(r, (p[0] * s[0], p[1] * s[1], p[2] * s[2])))


def _to_root(xf, p):
    t, r, s = xf
    q = M.mat3_vec(M.mat3_transpose(r), M.sub(p, t))
    return (q[0] / s[0], q[1] / s[1], q[2] / s[2])


def _chain(rig, chain):
    return [i for i, j in enumerate(rig.joints) if j.chain == chain]


def _sway_footholds(ev, rig, solved):
    """Footholds of stepping legs when the body bends on its own as it walks
    (a centipede's body swaying in an S): each foothold is carried along by
    the leg's parent bone, as the rest foothold would be. Only legs that
    step, and only bends of the body (not the root's motion), count.
    Returns {chain: [per frame shift in root space]}, empty when no body
    bone moves."""
    out = {}
    if not any(b != "root" and (any(d.rot) or any(d.loc)) for fr in ev.frames for b, d in fr.items()
               if not b.startswith("leg_")):
        return out
    n = len(solved)
    gaits = [t for t in ev.clip.get("tracks", []) if t["op"] == "gait"]
    walks = set()
    for t in gaits:
        a, b = t.get("at") or (0, n)
        walks.update(range(a, b + 1))
    if not walks:
        return out
    # How far each body bone has turned (yaw, beyond the root's own turn),
    # and where along the midline it sits: a foothold turns with the body by
    # the turn at its own spot, blended between bones, so the feet of
    # neighbouring bones do not swing into each other at a joint.
    spine = [i for i, j in enumerate(rig.joints) if j.chain == "spine"]

    def yaw(r):
        return math.atan2(r[1][1], r[0][1])

    def turns(placed):
        r0 = M.mat3_mul(placed[0][1], M.mat3_transpose(rig.joints[0].rot))
        out_ = []
        for i in spine:
            r = M.mat3_mul(M.mat3_transpose(r0), placed[i][1])
            d = yaw(r) - yaw(rig.joints[i].rot)
            out_.append((d + math.pi) % (2.0 * math.pi) - math.pi)
        return out_

    def along(pt):
        """(bone list position, 0..1 within it) of the midline point nearest pt."""
        best = None
        for k, i in enumerate(spine):
            j = rig.joints[i]
            far = rig.joints[spine[k + 1]].pos if k + 1 < len(spine) else None
            ln = M.dist(j.pos, far) if far is not None else rig.skeleton.frames.get(j.name, (None, 0.0))[1] * rig.body_length
            axis = (j.rot[0][1], j.rot[1][1], j.rot[2][1])
            s_ = M.dot(M.sub(pt, j.pos), axis)
            f_ = min(1.0, max(0.0, s_ / ln)) if ln > 1e-9 else 0.0
            off = M.dist(pt, M.add(j.pos, M.scale(axis, f_ * ln)))
            if best is None or off < best[0]:
                best = (off, k, f_)
        return best[1], best[2]

    per_frame = [turns(placed) for _, placed in solved] if spine else []
    mean_turn = [sum(c) / len(c) for c in zip(*per_frame)] if per_frame else []
    for chain, leg in rig.legs.items():
        feet = [(ev.feet[f] if f < len(ev.feet) else {}).get(chain, (0.0, 0.0, 0.0)) for f in range(n)]
        up = [ft[2] > ON_GROUND for ft in feet]
        if not any(up) or all(up):
            continue
        idx = _chain(rig, chain)
        p = rig.joints[idx[0]].parent
        stand = leg.get("stance", leg["tip"])
        # the point of the midline beside the hip, carried by its bone
        j = rig.joints[p]
        axis = (j.rot[0][1], j.rot[1][1], j.rot[2][1])
        hip = rig.joints[idx[0]].pos
        mid = M.add(j.pos, M.scale(axis, M.dot(M.sub(hip, j.pos), axis)))
        k, f_ = along(mid) if spine else (0, 0.0)
        disp = []
        for fr, (local, placed) in enumerate(solved):
            r0 = M.mat3_mul(placed[0][1], M.mat3_transpose(rig.joints[0].rot))
            carried = M.add(placed[p][2], M.mat3_vec(
                M.mat3_mul(placed[p][1], M.mat3_transpose(j.rot)), M.sub(mid, j.pos)))
            by_root_mid = M.add(placed[0][2], M.mat3_vec(r0, M.sub(mid, rig.joints[0].pos)))
            # The bone's steady turn (a curled scan straightened) carries the
            # foot rigidly; the changing turn (the S running down the body) is
            # blended between bones at the foot's spot.
            tw = [t - m for t, m in zip(per_frame[fr], mean_turn)]
            if f_ < 0.5 and k > 0:
                w = 0.5 + f_
                turn = tw[k - 1] * (1.0 - w) + tw[k] * w
            elif f_ >= 0.5 and k + 1 < len(tw):
                w = f_ - 0.5
                turn = tw[k] * (1.0 - w) + tw[k + 1] * w
            else:
                turn = tw[k]
            turn += mean_turn[spine.index(p)] if p in spine else 0.0
            # the whole foothold turns, the step's slide included: a turned
            # part of the body steps along its own line
            foot = M.add(stand, M.scale(feet[fr], rig.body_length))
            off = M.mat3_vec(r0, M.sub(foot, mid))
            turned = M.mat3_vec(M.rot_z(turn), off)
            dd = M.add(M.sub(carried, by_root_mid), M.sub(turned, off))
            # only while it walks, and along the ground: a foot standing still
            # (before a walk starts) or a bend that lifts the head keeps its spot
            disp.append((dd[0], dd[1], 0.0) if fr in walks else (0.0, 0.0, 0.0))
        # The footholds ride the body's own sway, step by step: a foot down
        # stays put along the body but moves sideways with the bend under it
        # (a centipede's legs are too short to hold a fixed spot while the
        # body swings an S through them).
        shift = disp
        out[chain] = shift
    return out


def plant(ev, rig):
    """Write IK-solved rotation deltas for every leg into ev, in place.
    Sets ev.legs = {chain: [per frame {...}]} for the checks."""
    if not rig.legs:
        return ev
    bl = rig.body_length
    solved = pose._solve(ev, rig)
    rest_q = {i: M.quat_to_mat3(rig.rest_local(i)[1]) for i in range(len(rig.joints))}
    info = {c: [] for c in rig.legs}
    sway = _sway_footholds(ev, rig, solved)
    for f, (local, placed) in enumerate(solved):
        root = _root_xf(local[0])
        feet = ev.feet[f] if f < len(ev.feet) else {}
        limbs = ev.limbs[f] if f < len(ev.limbs) else {}
        for chain, leg in sorted(rig.legs.items()):
            idx = _chain(rig, chain)
            p = rig.joints[idx[0]].parent
            r_parent = placed[p][1]
            head = placed[idx[0]][2]
            l1 = M.dist(leg["root"], leg["knee"])
            l2 = M.dist(leg["knee"], leg["tip"])
            pole = M.mat3_vec(M.mat3_mul(r_parent, M.mat3_transpose(rig.joints[p].rot)), leg["side"])
            offset = feet.get(chain, (0.0, 0.0, 0.0))
            stand = leg.get("stance", leg["tip"])
            target_w = M.add(stand, M.scale(offset, bl))
            target = _to_root(root, target_w)
            if chain in sway:
                target = M.add(target, sway[chain][f])
                target_w = _to_world(root, target)
            lx, ly, lz, w = limbs.get(chain, (0.0, 0.0, 0.0, 0.0))
            if leg.get("raised"):
                w = 1.0          # held up (a claw): rides with the body
            if w > 0.0 or lx or ly or lz:
                # Carried by the body: the rest foothold (plus the limb offset)
                # follows the leg's parent bone, blended in by w.
                q = M.add(stand, M.scale((lx, ly, lz), bl))
                carried = M.add(placed[p][2], M.mat3_vec(
                    M.mat3_mul(r_parent, M.mat3_transpose(rig.joints[p].rot)), M.sub(q, rig.joints[p].pos)))
                if w < 1.0:
                    # The world foothold moves by the limb offset too, so a
                    # reach with w = 0 slides the foot along the ground.
                    target = _to_root(root, M.add(target_w, M.scale((lx, ly, lz), bl)))
                target = M.lerp(target, carried, w) if w < 1.0 else carried
                target_w = _to_world(root, target)
                if target_w[2] < rig.ground_z:
                    # A foot carried by the body never goes through the floor
                    # when the body bobs down: it touches down instead.
                    target_w = (target_w[0], target_w[1], rig.ground_z)
                    target = _to_root(root, target_w)
            k, lean = (ev.knees[f] if f < len(ev.knees) else {}).get(chain, (0.0, 0.0))
            if k > 0.0:
                # Turn the knee from its rest side toward the belly, leaning
                # out from the body (legs folded on a creature on its back).
                out = 1.0 if leg["root"][0] >= 0 else -1.0
                belly = M.normalize((lean * out, 0.0, -1.0))
                belly = M.mat3_vec(M.mat3_mul(r_parent, M.mat3_transpose(rig.joints[p].rot)), belly)
                turned = M.add(M.scale(pole, 1.0 - k), M.scale(belly, k))
                if M.norm(turned) > 1e-6:
                    pole = M.normalize(turned)
            pulled = False
            if w > 0.0 or lz > ON_GROUND or offset[2] > ON_GROUND:
                # A raised leg (reach, curl, a step in the air) aimed further
                # than it can go is pulled in to where it can go: on short legs
                # a motion written for long ones still lifts the leg instead of
                # failing. Feet on the ground are never moved.
                d = M.dist(head, target)
                lo_r, hi_r = gaitmod.FOLD_SAFETY * abs(l1 - l2), gaitmod.REACH_SAFETY * (l1 + l2)
                if d > hi_r or (d < lo_r and d > 1e-9):
                    target = M.add(head, M.scale(M.sub(target, head), (hi_r if d > hi_r else lo_r) / d))
                    target_w = _to_world(root, target)
                    pulled = True
            upper, lower = LEG_SPLITS[len(idx)]
            g_up, g_low = leg.get("groups", (None, None))
            flat = leg.get("flat") and w <= 0.0
            toe = (ev.toes[f] if f < len(ev.toes) else {}).get(chain, 0.0)
            sink = (toe < 0.0 and not leg.get("flat") and w <= 0.0 and len(lower) == 2
                    and "ankle" in leg and "shin_rest" in leg)
            if sink:
                # Sink only a foot that points down, by what it has room for
                # (no flatter than SINK_MAX from upright: a model posed
                # mid-stride may hold a foot tilted already), and only where
                # the leg still reaches the ankle.
                v = M.sub(leg["tip"], leg["ankle"])
                tilt0 = math.degrees(math.atan2(-v[1], -v[2]))
                amount = min(-toe, max(0.0, SINK_MAX - tilt0)) if v[2] < 0.0 else 0.0
                rr0 = root[1]
                yaw0 = M.rot_z(math.atan2(rr0[1][0], rr0[0][0]))
                tilt_m = M.quat_to_mat3(M.quat_axis_angle(M.mat3_vec(yaw0, (1.0, 0.0, 0.0)), -math.radians(amount)))
                ankle_try = _to_root(root, M.sub(target_w, M.mat3_vec(M.mat3_mul(tilt_m, yaw0), v)))
                l2a0 = M.dist(leg["knee"], leg["ankle"])
                if (amount <= 0.0 or l2a0 < 0.2 * (l1 + l2)
                        or M.dist(head, ankle_try) > gaitmod.REACH_SAFETY * (l1 + l2a0)):
                    # (a leg whose ankle sits on its knee in the model has no
                    # shin to carry the sink)
                    sink = False
            if flat or sink:
                # A flat foot: the last bone stays level and turns only with
                # the body's heading; the IK places the ankle. A sinking foot
                # (gait sink) is the same, tilted down about its toe by the
                # sink: the fetlock drops and the knee above it can stay
                # straighter.
                rr = root[1]
                yaw = M.rot_z(math.atan2(rr[1][0], rr[0][0]))
                if sink:
                    yaw = M.mat3_mul(tilt_m, yaw)
                toe_w = M.mat3_vec(yaw, M.sub(leg["tip"], leg["ankle"]))
                ankle_t = _to_root(root, M.sub(target_w, toe_w))
                l2a = M.dist(leg["knee"], leg["ankle"])
                s = ik.two_bone(head, l1, l2a, ankle_t, pole)
                side = ik.knee_side(head, s.knee, s.tip) or pole
                up_r, shin_r = ik.leg_frames(head, s.knee, s.tip, side)
                toe_r = M.mat3_mul(M.mat3_transpose(rr), M.mat3_mul(yaw, rig.joints[idx[-1]].rot))
                frames = []
                for k, i in enumerate(idx):
                    if k < len(upper):
                        frames.append(M.mat3_mul(M.mat3_mul(up_r, M.mat3_transpose(g_up)), rig.joints[i].rot))
                    elif i != idx[-1]:
                        frames.append(M.mat3_mul(M.mat3_mul(shin_r, M.mat3_transpose(leg["shin_rest"])),
                                                 rig.joints[i].rot))
                    else:
                        frames.append(toe_r)
            else:
                s = ik.two_bone(head, l1, l2, target, pole)
                side = ik.knee_side(head, s.knee, s.tip) or pole
                up_r, low_r = ik.leg_frames(head, s.knee, s.tip, side)
                # Each group of bones (above / below the knee) turns as one rigid
                # piece: a bone set along a bend keeps its angle to the others.
                frames = []
                for k, i in enumerate(idx):
                    pose_r, rest_g = (up_r, g_up) if k < len(upper) else (low_r, g_low)
                    frames.append(pose_r if rest_g is None else
                                  M.mat3_mul(M.mat3_mul(pose_r, M.mat3_transpose(rest_g)), rig.joints[i].rot))
            if toe > 0.0 and len(lower) == 2 and not flat and w <= 0.0:
                # the paw or hoof flips back about the ankle (its tip goes
                # back and up): the foot is in the air, nothing else moves
                frames[-1] = M.mat3_mul(M.rot_x(math.radians(toe)), frames[-1])
            parent_w = r_parent
            for k, i in enumerate(idx):
                local_r = M.mat3_mul(M.mat3_transpose(parent_w), frames[k])
                delta_r = M.mat3_mul(M.mat3_transpose(rest_q[i]), local_r)
                d = Delta()
                d.rot = [math.degrees(a) for a in M.mat3_to_euler_xyz(delta_r)]
                ev.frames[f][rig.joints[i].name] = d
                parent_w = frames[k]
            info[chain].append({
                "target": target_w, "reached": s.reached, "miss": s.miss * _mean(root[2]) / bl,
                "planted": offset[2] <= ON_GROUND and w <= 0.0 and lz <= ON_GROUND, "flip": M.dot(side, pole) < 0.0,
                "knee_deg": _knee_angle(l1, l2, M.dist(head, s.tip)), "pulled": pulled,
            })
    _measure_tips(ev, rig, info)
    ev.legs = info
    return ev


def _knee_angle(l1, l2, d):
    """Inside angle at the knee, degrees: 180 straight, 0 folded flat."""
    c = (l1 * l1 + l2 * l2 - d * d) / (2.0 * l1 * l2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def _mean(s):
    return (abs(s[0]) + abs(s[1]) + abs(s[2])) / 3.0


def _measure_tips(ev, rig, info):
    """Forward kinematics from the deltas just written, the way they will be
    exported: where each foot really ends up."""
    solved = pose._solve(ev, rig)
    for f, (local, placed) in enumerate(solved):
        root = _root_xf(local[0])
        for chain, leg in rig.legs.items():
            last = _chain(rig, chain)[-1]
            seg = M.dist(rig.joints[last].pos, leg["tip"])
            _, r, head = placed[last]
            tip = M.add(head, M.scale(M.mat3_column(r, 1), seg))
            knee_i = _chain(rig, chain)[len(LEG_SPLITS[len(_chain(rig, chain))][0])]
            info[chain][f]["knee"] = _to_world(root, placed[knee_i][2])
            info[chain][f]["tip"] = _to_world(root, tip)


def measure_exported(ev, rig, channels):
    """Where each foot ends up when the clip is played from `channels` (the
    reduced keys that go into the file), frame by frame, in creature space.
    Stored as r["tip"], replacing the unreduced measurement: foot_slip is
    about what an engine will show."""
    fps = ev.clip["fps"]
    ev.world = []
    by = {(j, prop): (t, v) for j, prop, t, v in channels}
    joints = rig.joints
    for f in range(len(ev.frames)):
        time = f / fps
        world = [None] * len(joints)
        for i, j in enumerate(joints):
            rest_t, _ = rig.rest_local(i)
            t = keymod.sample(*by[(i, "translation")], "translation", time) if (i, "translation") in by else rest_t
            q = keymod.sample(*by[(i, "rotation")], "rotation", time)
            s = keymod.sample(*by[(i, "scale")], "scale", time) if (i, "scale") in by else (1.0, 1.0, 1.0)
            lin = tuple(tuple(c * s[k] for k, c in enumerate(row)) for row in M.quat_to_mat3(q))
            if j.parent is None:
                world[i] = (lin, tuple(t))
            else:
                pl, pt = world[j.parent]
                world[i] = (M.mat3_mul(pl, lin), M.add(pt, M.mat3_vec(pl, t)))
        for chain, leg in rig.legs.items():
            last = _chain(rig, chain)[-1]
            seg = M.dist(joints[last].pos, leg["tip"])
            lin, head = world[last]
            ev.legs[chain][f]["tip"] = M.add(head, M.mat3_vec(lin, (0.0, seg, 0.0)))
            idx = _chain(rig, chain)
            ev.legs[chain][f]["knee"] = world[idx[len(LEG_SPLITS[len(idx)][0])]][1]
            ev.legs[chain][f]["root"] = world[idx[0]][1]
            if "ankle" in leg and len(LEG_SPLITS[len(idx)][1]) == 2:
                ev.legs[chain][f]["ankle"] = head       # the last bone starts at the ankle
        ev.world.append(world)


# --- checks (spec-v0.2-legs §8) ------------------------------------------------

def _worst(ev, rig, key):
    worst, where = 0.0, ""
    for chain, frames in sorted(ev.legs.items()):
        for f, r in enumerate(frames):
            v = key(r)
            if v is not None and v > worst:
                worst, where = v, f"{chain} @ {f}"
    return worst, where


def foot_slip(ev, rig, th):
    """Planted feet: distance between where the foot is and where it should be."""
    bl = rig.body_length
    worst, where = _worst(ev, rig, lambda r: M.dist(r["tip"], r["target"]) / bl if r["planted"] else None)
    limit = th["legs"]["foot_slip_bl"]
    return {"ok": worst <= limit, "value": f"{worst:.4f} / {limit} BL" + (f" ({where})" if worst > 1e-6 else "")}


def ground_penetration(ev, rig, th):
    bl = rig.body_length
    g = rig.ground_z
    # Knees too: a leg folded the wrong way round (a creature on its back)
    # can push its knee through the floor while the foot stays above it.
    worst, where = _worst(ev, rig, lambda r: (g - min(r["tip"][2], r.get("knee", r["tip"])[2])) / bl)
    limit = th["legs"]["ground_bl"]
    return {"ok": worst <= limit, "value": f"{max(worst, 0.0):.4f} / {limit} BL" + (f" ({where})" if worst > 1e-6 else "")}


def leg_reach(ev, rig, th):
    bad = sorted({f"{c} @ {f}" for c, frames in ev.legs.items() for f, r in enumerate(frames) if not r["reached"]})
    pulled = sum(1 for frames in ev.legs.values() for r in frames if r.get("pulled"))
    note = f" ({pulled} raised-leg frames pulled in to reach)" if pulled else ""
    return {"ok": not bad, "value": ("all feet reached" if not bad else
            f"{len(bad)} out of reach, first {bad[0]}") + note}


def knee_flip(ev, rig, th):
    bad = [f"{c} @ {f}" for c, frames in sorted(ev.legs.items()) for f, r in enumerate(frames) if r["flip"]]
    return {"ok": not bad, "value": "none" if not bad else f"{len(bad)} frames, first {bad[0]}"}


def leg_cross(ev, rig, th):
    """Neighbouring feet on one side must not come too close (legs tangled)."""
    bl = rig.body_length
    limit = th["legs"].get("leg_cross_bl", 0.02)
    # Measured against how far apart the feet stand at rest: a centipede's
    # feet stand closer than leg_cross_bl to begin with. Feet may not come
    # closer than that limit, or than CROSS_REST of their rest spacing if that is less.
    worst, where, worst_lim = math.inf, "", limit
    for chain in sorted(ev.legs):
        nxt = f"leg_{chain[4]}{int(chain[5:]) + 1}"
        if nxt not in ev.legs:
            continue
        lim = limit
        feet = rig.skeleton.feet          # where the feet stand (BL)
        if chain in feet and nxt in feet:
            lim = min(limit, CROSS_REST * M.dist(feet[chain], feet[nxt]))
        for f, (a, b) in enumerate(zip(ev.legs[chain], ev.legs[nxt])):
            d = M.dist(a["tip"], b["tip"]) / bl
            if d / lim < worst / worst_lim:
                worst, where, worst_lim = d, f"{chain}/{nxt[4:]} @ {f}", lim
    if worst is math.inf:
        return {"ok": True, "value": "no neighbouring legs"}
    return {"ok": worst >= worst_lim, "value": f"closest {worst:.3f} / {worst_lim:.3f} BL ({where})"}


CROSS_REST = 0.4     # neighbouring feet keep at least this share of their rest spacing
                     # (a centipede's S bunches the feet on its inner side)

BODY_SAMPLES = 400


def body_samples(mesh, weights, rig, n=BODY_SAMPLES):
    """Up to n body vertices (not on a leg), each bound to its bones the way
    the skin binds it: [(rest z, [(joint, weight, offset in the joint's rest
    frame)])]. Used to follow the body through a clip without skinning the
    whole mesh."""
    leg_joints = {i for i, j in enumerate(rig.joints) if j.chain in rig.legs}
    cand = []
    for v, (js, ws) in enumerate(zip(weights.joints, weights.weights)):
        top = max(range(len(ws)), key=lambda k: ws[k])
        if js[top] not in leg_joints:
            cand.append(v)
    if not cand:
        return []
    # Keep the lowest vertices for sure (they meet the floor first), then
    # spread the rest evenly.
    cand.sort(key=lambda v: mesh.positions[v][2])
    low = cand[: n // 4]
    rest = cand[n // 4:]
    step = max(1, len(rest) // max(1, n - len(low)))
    out = []
    for v in low + rest[::step]:
        p = mesh.positions[v]
        binds = []
        for jnt, w in zip(weights.joints[v], weights.weights[v]):
            if w <= 0:
                continue
            j = rig.joints[jnt]
            binds.append((jnt, w, M.mat3_vec(M.mat3_transpose(j.rot), M.sub(p, j.pos))))
        out.append((p[2], binds))
    return out[:n]


def _sample_z(root, placed, binds):
    """World z of one body sample from a pose._solve frame."""
    p = (0.0, 0.0, 0.0)
    for jnt, w, off in binds:
        sigma, r, t = placed[jnt]
        p = M.add(p, M.scale(M.add(t, M.scale(M.mat3_vec(r, off), sigma)), w))
    return _to_world(root, p)[2]


SETTLE_HOVER = 0.01     # BL: a resting creature is never held further than this above its contact point
SETTLE_SMOOTH = 2    # frames: the correction is averaged over +-this many frames


BODY_FIT_STEPS = (1.0, 0.8, 0.65, 0.5, 0.4, 0.3, 0.2, 0.14, 0.1, 0.07, 0.05, 0.035, 0.025)
FIT_GROUND_TOL = 0.001   # BL a foot may dip below the floor before the body motion is fitted
                         # (half the check's limit: the keys written to the file move it a little)
BODY_FIT_EASE = 4        # frames a per-frame body scale eases in and out over


def fit_body(ev, rig, body=None):
    """Scale the body's own motion (root and body bones) down until every
    standing foot stays within reach: a centipede's legs are a twentieth of
    its body, too short to keep their footing under a lunge or a bob sized
    for a spider. Like the gait's fitted stride, the clip asks and the legs
    decide. Clips that walk (their stride is fitted already) or jump are left
    alone; a clip that walks only in part ('at') is fitted outside the walk. Plants and settles the legs; returns (scale used, settled lift)."""
    tracks = ev.clip.get("tracks", [])
    gaits = [t for t in tracks if t["op"] == "gait"]
    frames_n = ev.clip.get("frames", len(ev.frames))
    whole = any(not t.get("at") or list(t["at"]) == [0, frames_n] for t in gaits)
    # A walk in part of the clip (gait 'at'): only the frames outside it are fitted.
    walking_frames = {f for t in gaits if t.get("at") for f in range(t["at"][0], t["at"][1] + 1)}
    if whole or ev.clip.get("airborne"):
        plant(ev, rig)
        ev.body_fit, ev.body_fit_frames = 1.0, 0
        return 1.0, settle(ev, rig, body)
    legs = {rig.joints[i].name for c in rig.legs for i in _chain(rig, c)}
    orig = [{b: (list(d.rot), list(d.loc), list(d.scale)) for b, d in fr.items()} for fr in ev.frames]
    n = len(ev.frames)

    root_name = next(j.name for j in rig.joints if j.parent is None)
    travelled, last = [], ((0.0,) * 3, (0.0,) * 3)
    for f in range(n):
        if f in walking_frames and root_name in orig[f]:
            last = (tuple(orig[f][root_name][0]), tuple(orig[f][root_name][1]))
        travelled.append(last if f not in walking_frames else ((0.0,) * 3, (0.0,) * 3))

    def apply(kr, kb):
        """Plant with the root's motion scaled by kr[f] and the body bones'
        by kb[f]; per frame, are all standing feet within reach?"""
        for f, (fr, o) in enumerate(zip(ev.frames, orig)):
            for b in list(fr):
                if b not in o:
                    del fr[b]           # written by the last plant
            for b, (rot, loc, sc) in o.items():
                d = Delta()
                k = (1.0 if b in legs or f in walking_frames
                     else kr[f] if b == root_name else kb[f])
                # a root that walked somewhere ('at' walk, free root) keeps
                # where the walk took it: only the motion since is scaled
                base_r, base_l = travelled[f] if b == root_name else ((0.0,) * 3, (0.0,) * 3)
                d.rot = [br + k * (v - br) for v, br in zip(rot, base_r)]
                d.loc = [bl_ + k * (v - bl_) for v, bl_ in zip(loc, base_l)]
                d.scale = [1.0 + k * (v - 1.0) for v in sc]
                fr[b] = d
        plant(ev, rig)
        lift = settle(ev, rig, body)
        floor = rig.ground_z - FIT_GROUND_TOL * rig.body_length
        ok = [all((frames[f]["reached"] and frames[f]["tip"][2] >= floor) or rig.legs[c].get("raised")
                  for c, frames in ev.legs.items())
              for f in range(n)]
        return ok, lift

    # Each frame keeps as much of the body's motion as its own feet allow:
    # a big move in one part of the clip (standing up, a lunge) no longer
    # shrinks the rest of it. And only the motion that takes the feet out of
    # reach shrinks: a frame that is fine with the root's motion alone (a
    # body standing up on its hind legs while the back sways) shrinks the
    # body bones only, one fine with the bones alone the root only. Every
    # scale is tried on the whole clip, each frame takes the largest that
    # worked there, eased in and out over BODY_FIT_EASE frames.
    one, zero = [1.0] * n, [0.0] * n
    ok, lift = apply(one, one)
    if all(ok):
        ev.body_fit, ev.body_fit_frames = 1.0, 0
        return 1.0, lift
    root_ok, _ = apply(one, zero)          # the bones are what is too much
    bones_ok, _ = apply(zero, one)         # the root is
    mode = ["none" if ok[f] else "bones" if root_ok[f] else "root" if bones_ok[f] else "both"
            for f in range(n)]

    def scales(k):
        kr = [k[f] if mode[f] in ("root", "both") else 1.0 for f in range(n)]
        kb = [k[f] if mode[f] in ("bones", "both") else 1.0 for f in range(n)]
        return kr, kb
    best = [1.0 if m == "none" else None for m in mode]
    for s_ in BODY_FIT_STEPS[1:]:
        ok, lift = apply(*scales([s_] * n))
        for f in range(n):
            if ok[f] and best[f] is None:
                best[f] = s_
        if all(b_ is not None for b_ in best):
            break
    ks = [BODY_FIT_STEPS[-1] if b_ is None else b_ for b_ in best]
    loop = bool(ev.clip.get("loop"))
    for _ in range(4):
        kr, kb = scales(ks)
        kr = _ease_min(kr, BODY_FIT_EASE, loop)
        kb = _ease_min(kb, BODY_FIT_EASE, loop)
        ok, lift = apply(kr, kb)
        if all(ok):
            break
        # still short somewhere (the eased neighbours changed the pose):
        # one step less there
        for f in range(n):
            if not ok[f]:
                if mode[f] == "none":
                    mode[f] = "both"
                i = BODY_FIT_STEPS.index(ks[f]) if ks[f] in BODY_FIT_STEPS else len(BODY_FIT_STEPS) - 1
                ks[f] = BODY_FIT_STEPS[min(i + 1, len(BODY_FIT_STEPS) - 1)]
    least = [min(a_, b_) for a_, b_ in zip(kr, kb)]
    ev.body_fit = round(min(least), 3)
    ev.body_fit_frames = sum(1 for k in least if k < 0.999)
    ev.body_fit_parts = sorted({m for m, k in zip(mode, least) if k < 0.999 and m != "none"})
    return ev.body_fit, lift


def _ease_min(ks, w, loop):
    """Per-frame scales no larger than any within w frames (so a frame that
    needs less is reached gradually), then averaged over w frames; never
    above what a frame itself allows."""
    n = len(ks)
    if loop and n > 2:
        # the last frame is the first one again: one scale for both, and
        # the easing wraps round the loop
        ks = list(ks)
        ks[0] = ks[-1] = min(ks[0], ks[-1])
        period = n - 1
    else:
        period = None

    def idx(f, k):
        return (f + k) % period if period else min(n - 1, max(0, f + k))
    low = [min(ks[idx(f, k)] for k in range(-w, w + 1)) for f in range(n)]
    out = [sum(low[idx(f, k)] for k in range(-w, w + 1)) / (2 * w + 1) for f in range(n)]
    out = [min(a, b) for a, b in zip(out, ks)]
    if period:
        out[-1] = out[0]
    return out


def settle(ev, rig, samples):
    """Keep the creature resting on the ground (spec-v0.2-legs §7.4).

    Per frame, after the legs are planted:
      - the body never sinks below the floor (the ground, or its own rest
        height if the scan already sits lower): the root is lifted out;
      - when no foot is planted (legs folded in, rolling over, playing
        dead), the creature rests on whatever is lowest, a foot, a knee or
        its back: the root is moved so that point touches the ground.
        Clips with "airborne": true (jumps) skip this part.
    The correction goes into the root's location, then the legs are planted
    again. Planted feet stay on their footholds; only the leg angles change.
    Returns the largest correction in BL (0 when nothing moved)."""
    if not samples or not rig.legs:
        return 0.0
    bl = rig.body_length
    g = rig.ground_z
    floor = min(g, min(z for z, _ in samples))
    air = bool(ev.clip.get("airborne"))
    root_name = next(j.name for j in rig.joints if j.parent is None)
    solved = pose._solve(ev, rig)
    want, need, resting = [], [], []
    for f, (local, placed) in enumerate(solved):
        root = _root_xf(local[0])
        low_body = min(_sample_z(root, placed, b) for _, b in samples)
        rows = [frames[f] for frames in ev.legs.values()]
        lift = max(0.0, floor - low_body)        # the least it must move up
        # Held limbs ride with the body: one resting low in the model (a whip
        # scorpion's pedipalps) must not be carried through the floor.
        held = [ev.legs[c][f] for c, v in rig.legs.items() if v.get("raised") and c in ev.legs]
        if held:
            lift = max(lift, g - min(min(r["tip"][2], r["knee"][2]) for r in held))
        dz = lift
        resting.append(not air and not any(r["planted"] for r in rows))
        if resting[-1]:
            low = min([low_body] + [min(r["tip"][2], r["knee"][2]) for r in rows])
            dz = max(g - low, floor - low_body)
        want.append(dz)
        # Resting frames: never below the contact point. Others: only out of the floor.
        need.append(dz if dz != lift else lift if held else floor - low_body)
    if max(abs(d) for d in want) < 1e-9:
        return 0.0
    # Smooth the correction a little where the contact point jumps (a leg
    # leaving the ground), but never so the body ends up in the floor.
    n = len(want)
    loop = bool(ev.clip.get("loop")) and n > 2
    if loop:
        # The last frame is the first one again: one correction for both,
        # and smoothing wraps around, so the seam stays closed.
        want[0] = want[-1] = max(want[0], want[-1])
        need[0] = need[-1] = max(need[0], need[-1])
    done = []
    for f in range(n):
        if loop:
            period = n - 1
            idx = [(f + k) % period for k in range(-SETTLE_SMOOTH, SETTLE_SMOOTH + 1)]
            avg = sum(want[i] for i in idx) / len(idx)
        else:
            lo, hi = max(0, f - SETTLE_SMOOTH), min(n, f + SETTLE_SMOOTH + 1)
            avg = sum(want[lo:hi]) / (hi - lo)
        d = max(avg, need[f])
        if not resting[f]:
            # a foot on the ground holds the body up: smoothing a resting
            # neighbour's drop (a creature dropping in, legs tucked) must not
            # pull it down onto folded legs
            d = max(d, 0.0)
        if resting[f]:
            # Resting on its back or side: smoothing may lag a fast roll,
            # but never leave it hovering over its contact point.
            d = min(d, need[f] + SETTLE_HOVER * bl)
        done.append(d)
    if loop:
        done[-1] = done[0]
    ev.settled = [dz / bl for dz in done]      # BL, per frame: checks.root_policy discounts it
    for f, dz in enumerate(done):
        if abs(dz) < 1e-12:
            continue
        d = ev.frames[f].get(root_name)
        if d is None:
            d = Delta()
            ev.frames[f][root_name] = d
        d.loc[2] += dz / bl
    plant(ev, rig)
    return max(abs(d) for d in done) / bl


def _body_low(world, samples):
    low = math.inf
    for _, binds in samples:
        z = 0.0
        for jnt, w, off in binds:
            lin, t = world[jnt]
            z += w * (t[2] + M.dot(lin[2], off))
        low = min(low, z)
    return low


def body_ground(ev, rig, th, samples):
    """The body itself must not sink through the floor. The floor here is the
    ground, or the body's own rest height if the model already sits lower
    (a belly resting on the ground in the scan)."""
    if not samples or not getattr(ev, "world", None):
        return {"ok": True, "value": "no body samples"}
    bl = rig.body_length
    floor = min(rig.ground_z, min(z for z, _ in samples))
    worst, where = 0.0, ""
    for f, world in enumerate(ev.world):
        d = (floor - _body_low(world, samples)) / bl
        if d > worst:
            worst, where = d, f"@ {f}"
    limit = th["legs"].get("body_ground_bl", 0.01)
    return {"ok": worst <= limit, "value": f"{worst:.4f} / {limit} BL" + (f" ({where})" if worst > 1e-6 else "")}


def airborne(ev, rig, th, samples):
    """Something must touch the ground: a foot, a knee or the body. A creature
    hanging in the air with nothing under it (the floating play-dead flip) is
    caught here. Clips that really jump set "airborne": true."""
    if not getattr(ev, "world", None):
        return {"ok": True, "value": "not measured"}
    bl = rig.body_length
    g = rig.ground_z
    gap_limit = th["legs"].get("airborne_gap_bl", 0.02)
    max_s = th["legs"].get("airborne_max_s", 0.2)
    run, longest, start, worst_gap = 0, 0, 0, 0.0
    for f, world in enumerate(ev.world):
        rows = [frames[f] for frames in ev.legs.values()]
        low = min(min(r["tip"][2], r["knee"][2]) for r in rows)
        if samples:
            low = min(low, _body_low(world, samples))
        # A planted foot holds the creature up even where the scan's foothold
        # sits a little above the lowest one.
        gap = 0.0 if any(r["planted"] for r in rows) else (low - g) / bl
        worst_gap = max(worst_gap, gap)
        run = run + 1 if gap > gap_limit else 0
        if run > longest:
            longest, start = run, f - run + 1
    secs = longest / ev.clip["fps"]
    allowed = bool(ev.clip.get("airborne"))
    value = f"longest {secs:.2f} s off the ground / {max_s} s" + (f" (from {start})" if longest else "")
    if allowed:
        value += ", clip allows airborne"
    return {"ok": allowed or secs <= max_s, "value": value}


def knee_angle(ev, rig, th):
    """Inside angle at each knee, from the exported keys: below the limit the
    leg is folded so flat the mesh crushes. The shin ends at the ankle where
    the leg has one (a paw flipping back is not the knee folding)."""
    limit = th["legs"].get("knee_min_deg", 20.0)
    quad = getattr(rig, "quadruped", False)
    worst, where = 180.0, ""
    for chain, frames in sorted(ev.legs.items()):
        for f, r in enumerate(frames):
            if "root" not in r:
                continue
            a = M.sub(r["root"], r["knee"])
            # (four-legged only: an insect's shin runs to the tip)
            b = M.sub(r["ankle"] if quad and "ankle" in r else r["tip"], r["knee"])
            la, lb = math.sqrt(M.dot(a, a)), math.sqrt(M.dot(b, b))
            if la < 1e-12 or lb < 1e-12:
                continue
            ang = math.degrees(math.acos(max(-1.0, min(1.0, M.dot(a, b) / (la * lb)))))
            if ang < worst:
                worst, where = ang, f"{chain} @ {f}"
    return {"ok": worst >= limit, "value": f"tightest {worst:.1f}° / {limit}° ({where})"}


def checks(ev, rig, th, body=None):
    out = {"foot_slip": foot_slip(ev, rig, th), "ground_penetration": ground_penetration(ev, rig, th),
           "leg_reach": leg_reach(ev, rig, th), "knee_flip": knee_flip(ev, rig, th),
           "leg_cross": leg_cross(ev, rig, th), "knee_angle": knee_angle(ev, rig, th),
           "airborne": airborne(ev, rig, th, body)}
    if body is not None:
        out["body_ground"] = body_ground(ev, rig, th, body)
    return out


def travel(ev):
    """Body speed the gait tracks imply, for in_place clips: the engine moves
    the object at this speed so planted feet do not slide. None without gait."""
    from .core.ops import gait
    tracks = [t for t in ev.clip["tracks"] if t["op"] == "gait"]
    if not tracks:
        return None
    speed, turn = 0.0, 0.0
    for t in tracks:
        s, r = gait.travel_speed(t, ev.clip["fps"], ev.clip["frames"], ev.skeleton)
        speed = max(speed, s)
        if abs(r) > abs(turn):
            turn = r
    direction = tracks[0].get("direction", "forward")
    out = {"direction": direction, "bl_per_s": round(speed, 4), "deg_per_s": round(turn, 3),
           "root_policy": ev.clip["root_policy"]}
    if tracks[0].get("at"):
        # walks only in part of the clip: move the object only then
        out["frames"] = list(tracks[0]["at"])
    asked = tracks[0].get("stride", 0.25)
    used, _, _, bend, _ = gait.fit(ev.skeleton, tracks[0])
    asked_flex = tracks[0].get("flex", 0)
    if asked_flex and bend < asked_flex - 1e-9:
        out["flex_fitted"] = f"{asked_flex} -> {bend:.1f}° (the legs cannot keep up with more)"
    if used < asked - 1e-9:
        out["stride_fitted"] = f"{asked} -> {used:.3f} BL (the legs cannot reach further)"
    return out
