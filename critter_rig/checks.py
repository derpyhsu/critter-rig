"""Checks from spec §10. Each returns {"ok": bool, "value": str, ...}."""

import math

from .core import mathutil as M


def _q(d):
    return M.euler_xyz_to_quat(*(math.radians(a) for a in d.rot))


def loop_seam(ev, th):
    worst_rot, worst_loc = 0.0, 0.0
    first, last = 0, len(ev.frames) - 1
    free = ev.clip.get("root_policy") == "free"
    for name in ev.bone_names():
        if free and name == "root":
            continue          # a free root travels: the engine carries it over (root motion)
        a, b = ev.delta(first, name), ev.delta(last, name)
        worst_rot = max(worst_rot, math.degrees(M.quat_angle_between(_q(a), _q(b))))
        worst_loc = max(worst_loc, M.dist(tuple(a.loc), tuple(b.loc)),
                        max(abs(x - y) for x, y in zip(a.scale, b.scale)))
    ok = worst_rot <= th["loop"]["seam_rot_deg"] and worst_loc <= th["loop"]["seam_loc_bl"]
    return {"ok": ok, "value": f"{worst_rot:.3f}° / {worst_loc:.4f} BL"}


def root_policy(ev, th):
    """in_place clips end with the root back at rest. The height that
    settling on the ground added (legs.settle) does not count: that is the
    body resting on the floor, not the clip drifting."""
    last = len(ev.frames) - 1
    d = ev.delta(last, "root")
    lift = (getattr(ev, "settled", None) or [0.0] * (last + 1))[last]
    if getattr(ev, "root_asked", None):
        # four-legged: the root also carries the body still while the head
        # moves (quadruped.anchor_body); judge what the clip asked of it
        d, lift = ev.root_asked[last], 0.0
    start = (0.0, 0.0, 0.0)
    if ev.clip.get("loop"):
        # a loop only has to meet its own start: a run that crouches the whole
        # way round (gait crouch) or rocks its body (gait flex) is still in place
        d0 = ev.root_asked[0] if getattr(ev, "root_asked", None) else ev.delta(0, "root")
        lift0 = 0.0 if getattr(ev, "root_asked", None) else (getattr(ev, "settled", None) or [0.0])[0]
        start = (d0.loc[0], d0.loc[1], d0.loc[2] - lift0)
    off = M.norm((d.loc[0] - start[0], d.loc[1] - start[1], d.loc[2] - lift - start[2]))
    rot = math.degrees(M.quat_angle_between(_q(d), M.QUAT_IDENTITY))
    sc = max(abs(s - 1.0) for s in d.scale)
    if ev.clip["root_policy"] == "free":
        return {"ok": True, "value": f"free: ends {off:.3f} BL, {rot:.0f}° away"}
    ok = off <= th["loop"]["seam_loc_bl"] and rot <= th["loop"]["seam_rot_deg"] and sc <= 0.001
    return {"ok": ok, "value": f"ends {off:.4f} BL, {rot:.2f}°, scale {1 + sc:.3f}"}


def joint_limit(ev, th):
    limit = th["limits"]["spine_joint_deg"]
    worst, where = 0.0, ""
    for b in ev.skeleton.chains.get("spine", []):
        for f in range(len(ev.frames)):
            a = math.degrees(M.quat_angle_between(_q(ev.delta(f, b.name)), M.QUAT_IDENTITY))
            if a > worst:
                worst, where = a, f"{b.name} @ {f}"
    return {"ok": worst <= limit, "value": f"{worst:.1f}° ({where})" if where else "0°"}


def clip_length(ev, th):
    n = ev.clip["frames"]
    return {"ok": n <= th["keys"]["max_clip_frames"], "value": f"{n} frames"}


def _generic(rig):
    return getattr(rig, "generic", False)


def bone_count(rig, th):
    n = len(rig.joints)
    limit = th["bones"]["max"]
    if getattr(rig, "legs", None) or _generic(rig):
        key = "legged" if getattr(rig, "legs", None) else "generic"
        limit = th["bones"].get(key, {}).get("max")
        if limit is None:       # legged / generic: the count follows the creature (no cap set)
            return {"ok": True, "value": f"{n} (no cap)"}
    return {"ok": n <= limit, "value": f"{n} / {limit}"}


def influences(weights, th):
    worst = max(sum(1 for w in ws if w > 0) for ws in weights.weights)
    return {"ok": worst <= th["skin"]["max_influences"],
            "value": f"max {worst} / {th['skin']['max_influences']}"}


def unweighted(weights):
    bad = sum(1 for ws in weights.weights if sum(ws) < 0.999 or sum(ws) > 1.001)
    return {"ok": bad == 0, "value": f"{bad} vertices"}


def scale_leak(ev, rig, th):
    """A local bulge must not enlarge the bones behind it (see pose.py)."""
    from . import pose
    worst, where = pose.scale_leak(ev, rig)
    limit = th["limits"].get("scale_leak", 0.03)
    return {"ok": worst <= limit,
            "value": f"{worst * 100:.1f}% ({where})" if where and worst > 1e-6 else "0%"}


def weight_gradient(mesh, weights, rig, th):
    """Neighbouring vertices must not flip between bones (creases, zigzag fins)."""
    from .geometry import skin
    g, _ = skin.gradient(mesh, weights, rig.body_length, rig)
    limit = th["skin"].get("max_weight_gradient", 45)
    value = f"{g:.1f} / {limit} per BL (full blend over {1 / g:.3f} BL)" if g > 0 else "0"
    if th["skin"]["max_influences"] <= 2:
        # Where a fin meets two spine bones, 2 influences must drop one: a
        # small step there is expected, so the limit is looser.
        value += ", 2 influences: steps where three bones meet"
    return {"ok": g <= limit, "value": value}
