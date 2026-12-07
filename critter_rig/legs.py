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


def plant(ev, rig):
    """Write IK-solved rotation deltas for every leg into ev, in place.
    Sets ev.legs = {chain: [per frame {...}]} for the checks."""
    if not rig.legs:
        return ev
    bl = rig.body_length
    solved = pose._solve(ev, rig)
    rest_q = {i: M.quat_to_mat3(rig.rest_local(i)[1]) for i in range(len(rig.joints))}
    info = {c: [] for c in rig.legs}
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
            lx, ly, lz, w = limbs.get(chain, (0.0, 0.0, 0.0, 0.0))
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
            s = ik.two_bone(head, l1, l2, target, pole)
            side = ik.knee_side(head, s.knee, s.tip) or pole
            upper, lower = LEG_SPLITS[len(idx)]
            up_r, low_r = ik.leg_frames(head, s.knee, s.tip, side)
            frames = [up_r] * len(upper) + [low_r] * len(lower)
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
    worst, where = math.inf, ""
    for chain in sorted(ev.legs):
        nxt = f"leg_{chain[4]}{int(chain[5:]) + 1}"
        if nxt not in ev.legs:
            continue
        for f, (a, b) in enumerate(zip(ev.legs[chain], ev.legs[nxt])):
            d = M.dist(a["tip"], b["tip"]) / bl
            if d < worst:
                worst, where = d, f"{chain}/{nxt[4:]} @ {f}"
    if worst is math.inf:
        return {"ok": True, "value": "no neighbouring legs"}
    return {"ok": worst >= limit, "value": f"closest {worst:.3f} / {limit} BL ({where})"}


def checks(ev, rig, th):
    return {"foot_slip": foot_slip(ev, rig, th), "ground_penetration": ground_penetration(ev, rig, th),
            "leg_reach": leg_reach(ev, rig, th), "knee_flip": knee_flip(ev, rig, th),
            "leg_cross": leg_cross(ev, rig, th)}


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
    asked = tracks[0].get("stride", 0.25)
    used = gait.fitted_stride(ev.skeleton, ev.skeleton.leg_chains("legs") or [], direction, asked)
    if used < asked - 1e-9:
        out["stride_fitted"] = f"{asked} -> {used:.3f} BL (the legs cannot reach further)"
    return out
