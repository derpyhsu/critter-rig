"""The Blender-free preview pipeline: model -> markers -> rig -> preview
weights -> clips -> checks -> .glb + report.

Weights here are PREVIEW weights (geometry/skin.py), not Blender bone heat.
Everything else (analysis, markers, rig, clips, checks, key reduction, export
settings) is the same code the Blender layer will call.
"""

import copy
import glob
import json
import math
import os

from . import checks, generic, legs, pose, quadruped
from .core import clip as clipmod
from .core import keys as keymod
from .core import mathutil as M
from .core.evaluate import evaluate
from .geometry import analyze_humanoid, analyze as analyzemod
from .geometry import analyze_generic
from .geometry import analyze_legs
from .geometry import analyze_quad
from .geometry import cleanup
from .geometry import creatures
from .geometry import rig as rigmod
from .geometry import skin as skinmod
from .io import glb_read, glb_write

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_THRESHOLDS = os.path.join(ROOT, "thresholds.json")
DEFAULT_CLIPS = os.path.join(ROOT, "presets", "clips")
DEFAULT_LEGGED_CLIPS = os.path.join(ROOT, "presets", "legged")
DEFAULT_GENERIC_CLIPS = os.path.join(ROOT, "presets", "generic")
DEFAULT_QUADRUPED_CLIPS = os.path.join(ROOT, "presets", "quadruped")
DEFAULT_HUMANOID_CLIPS = os.path.join(ROOT, "presets", "humanoid")


def load_thresholds(path=None, profile=None, max_bones=None, max_influences=None):
    with open(path or DEFAULT_THRESHOLDS, encoding="utf-8") as f:
        raw = json.load(f)
    name = profile or raw.get("profile", "mobile")
    if name not in raw["profiles"]:
        raise ValueError(f"unknown profile {name!r}; choose from {', '.join(raw['profiles'])}")
    th = {k: copy.deepcopy(v) for k, v in raw.items() if k not in ("profiles", "profile")}
    prof = raw["profiles"][name]
    for key in ("bones", "skin", "keys"):
        th.setdefault(key, {}).update(copy.deepcopy(prof.get(key, {})))
    if max_bones is not None:
        b = th["bones"]
        b["max"] = max_bones
        b.setdefault("legged", {})["max"] = max_bones
        b["spine_max"] = min(b["spine_max"], max(b["spine_min"], max_bones - 1))
        b["spine_min"] = min(b["spine_min"], b["spine_max"])
    if max_influences is not None:
        th["skin"]["max_influences"] = max_influences
    th["profile"] = name
    return th


def load_clips(paths):
    out = []
    for p in paths:
        files = sorted(glob.glob(os.path.join(p, "*.json"))) if os.path.isdir(p) else [p]
        for fp in files:
            out.append(clipmod.load(fp))
    names = [c["name"] for c in out]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        raise ValueError(f"duplicate clip names: {', '.join(sorted(dup))}")
    return out


def _markers_from(source):
    """{name: {"pos", "confidence", "confirmed"}} from a creature.json-like dict."""
    out = {}
    for k, v in source["markers"].items():
        if isinstance(v, dict):
            out[k] = {"pos": tuple(v["pos"]), "confidence": v.get("confidence", 1.0),
                      "confirmed": v.get("confirmed", False)}
        else:
            out[k] = {"pos": tuple(v), "confidence": 1.0, "confirmed": True}
    return out


BODIES = ("auto", "fish", "legged", "quadruped", "humanoid", "generic")


def analyze_model(mesh, body="auto"):
    """Markers for a model in creature space. body: 'auto' tries the legged
    analysis first (spec-v0.2-legs §5); without 6 legs, a long body (fish,
    snake) gets the single-spine analysis and any other shape the generic
    one (spec-generic). 'fish', 'legged' or 'generic' forces one."""
    if body not in BODIES:
        raise ValueError(f"body must be one of {', '.join(BODIES)}")
    if body == "generic":
        return analyze_generic.analyze(mesh, up=(0.0, 0.0, 1.0))
    if body in ("auto", "quadruped"):
        # Four feet on the ground first: the legged analysis would take a
        # dog's head and tail for two more legs (spec-quadruped).
        an = analyze_quad.analyze(mesh, up=(0.0, 0.0, 1.0))
        if an is not None:
            return an
        if body == "quadruped":
            raise ValueError("no four-legged animal found (needs 4 feet on the ground and a head)")
    if body in ("auto", "humanoid"):
        # Two feet, arms out to the sides, a head on top: a T-pose
        # (spec-humanoid). Before the legged analysis, which would take
        # the arms, fingers and toes for an insect's legs.
        an = analyze_humanoid.analyze(mesh, up=(0.0, 0.0, 1.0))
        if an is not None:
            return an
        if body == "humanoid":
            raise ValueError("no humanoid found (needs two feet on the ground, arms out to the sides "
                             "and a head on top: a T- or A-pose)")
    if body in ("auto", "legged"):
        an = analyze_legs.analyze(mesh, up=(0.0, 0.0, 1.0))
        if an is not None:
            return an
        if body == "legged":
            raise ValueError("no legs found (needs at least 6 long, thin parts growing from the body)")
    if body == "auto" and analyze_generic.elongation(mesh) < analyze_generic.LONG_BODY:
        return analyze_generic.analyze(mesh, up=(0.0, 0.0, 1.0))
    return analyzemod.analyze(mesh, up=(0.0, 0.0, 1.0))


def prepare(model=None, kind=None, creature=None, use_truth=False, up="z", body="auto"):
    """Load or make the mesh and get markers in creature space.

    Returns (mesh in creature space, markers, body_length, creature_json, notes).
    """
    notes = []
    if kind:
        mesh, truth = creatures.make(kind)
        name = kind
    else:
        mesh = glb_read.load_model(model, up=up)
        mesh, note = cleanup.main_part(mesh)
        if note:
            notes.append(note)
        note = cleanup.main_texture(mesh)
        if note:
            notes.append(note)
        truth = None
        name = mesh.name
    if creature:
        with open(creature, encoding="utf-8") as f:
            cj = json.load(f)
        frame = cj.get("frame")
        if frame:
            o, x, y, z = (tuple(frame[k]) for k in ("origin", "x", "y", "z"))
            mesh = mesh.transformed((x, y, z), M.scale(M.mat3_vec((x, y, z), o), -1.0))
        markers = _markers_from(cj)
        notes.append(f"markers from {os.path.basename(creature)}")
        return mesh, markers, cj.get("body_length"), cj, notes
    if use_truth and truth:
        markers = _markers_from(truth)
        notes.append("markers: true positions from the generator (analysis skipped)")
        cj = {"name": name, "body_length": truth["body_length"],
              "markers": {k: {"pos": list(v["pos"]), "confidence": 1.0, "confirmed": True}
                          for k, v in markers.items()}}
        return mesh, markers, truth["body_length"], cj, notes
    an = analyze_model(mesh, body)
    rot = an.rotation()
    mesh = mesh.transformed(rot, M.scale(M.mat3_vec(rot, an.frame["origin"]), -1.0))
    notes.extend(an.notes)
    cj = an.creature_json(name)
    return mesh, an.markers, an.body_length, cj, notes


def low_confidence(markers, th):
    m = th["markers"]["min_confidence"]
    return sorted(k for k, v in markers.items() if v["confidence"] < m and not v.get("confirmed"))


def build(mesh, markers, body_length, clips, th, fin_bones=1):
    rig = rigmod.build({k: v["pos"] for k, v in markers.items()}, th, fin_bones, body_length)
    weights = skinmod.compute(mesh, rig, th["skin"]["max_influences"], th["skin"]["min_weight"],
                              th["skin"].get("smooth_radius_bl", 0.04))
    bl = rig.body_length
    tol_deg = th["keys"]["reduce_tolerance_deg"]
    if rig.legs:
        # Planted feet: a small angle error on body or leg bones moves the
        # foot by angle x distance, so keys are kept tighter (spec-v0.2-legs §8).
        tol_deg = min(tol_deg, th.get("legs", {}).get("key_tolerance_deg", tol_deg))
    tol_loc = th["keys"]["reduce_tolerance_bl"] * bl
    if rig.legs:
        tol_loc = min(tol_loc, th.get("legs", {}).get("key_tolerance_bl", 1.0) * bl)

    tol_scale = th["keys"].get("reduce_tolerance_scale", 0.002)

    def reduce(times, values, kind):
        tol = {"rotation": tol_deg, "scale": tol_scale}.get(kind, tol_loc)
        return keymod.reduce(times, values, kind, tol)

    body = legs.body_samples(mesh, weights, rig) if rig.legs else None
    # four-legged bodies are held still under the head after evaluation
    # (quadruped.anchor_body): ops need not move the root to keep it there
    rig.skeleton.anchored = bool(rig.quadruped or rig.humanoid)
    rig.skeleton.upright = bool(rig.humanoid)
    ground = min(p[2] for p in mesh.positions)
    if body:
        # how high the body (legs left out) sits off the floor, for gaits
        # that crouch and bob
        rig.skeleton.clearance = (min(z for z, _ in body) - ground) / rig.body_length
    out_clips, infos = [], []
    for c in clips:
        ev = evaluate(c, rig.skeleton)
        settled = 0.0
        if rig.quadruped or rig.humanoid:
            quadruped.anchor_body(ev, rig)
        if rig.humanoid:
            # people stand with soft knees: the body sits a little lower
            # than in the straight-legged model, so it can breathe and sway
            # (after the anchor: what the clip asked of the root is unchanged)
            quadruped.soften_knees(ev, rig)
            quadruped.relax_hands(ev, rig)
        if rig.legs:
            _, settled = legs.fit_body(ev, rig, body)
        if rig.generic:
            generic.keep_above(ev, rig, ground, mesh, weights)
        full = pose.channels(ev, rig)
        reduced = pose.channels(ev, rig, reduce)
        err, kept, total = _reduction_stats(full, reduced)
        res = {"clip_length": checks.clip_length(ev, th), "joint_limit": checks.joint_limit(ev, th),
               "root_policy": checks.root_policy(ev, th),
               "scale_leak": checks.scale_leak(ev, rig, th)}
        if ev.clip["loop"]:
            res["loop_seam"] = checks.loop_seam(ev, th)
        if rig.legs:
            legs.measure_exported(ev, rig, reduced)
            res.update(legs.checks(ev, rig, th, body))
        if rig.generic:
            res["ground_penetration"] = generic.ground_check(ev, rig, ground, mesh, weights)
        res["key_reduction"] = {"ok": err <= tol_deg + 1e-6,
                                "value": f"{kept}/{total} keys, max {err:.3f}°"}
        infos.append({"name": ev.clip["name"], "frames": ev.clip["frames"], "fps": ev.clip["fps"],
                      "loop": ev.clip["loop"], "digest": ev.digest(),
                      "skipped": [f"{op} -> {t}" for _, op, t in ev.skipped], "checks": res,
                      "keys": kept, **({"settled_bl": round(settled, 4)} if settled > 1e-6 else {}),
                      **({"body_fitted": f"body motion down to x{ev.body_fit} in {getattr(ev, 'body_fit_frames', 0)} of {len(ev.frames)} frames"
                                       f" ({'/'.join({'bones': 'body bones only', 'root': 'root only', 'both': 'root and bones'}[m] for m in getattr(ev, 'body_fit_parts', []) or ['both'])}; the legs cannot reach further)"}
                         if getattr(ev, "body_fit", 1.0) < 1.0 else {}), **({"travel": legs.travel(ev)} if rig.legs and legs.travel(ev) else {})})
        out_clips.append((ev.clip["name"], reduced, full))
    out_clips = _pad_channels(out_clips, rig)
    rig_checks = {"bone_count": checks.bone_count(rig, th),
                  "max_influences": checks.influences(weights, th),
                  "unweighted_verts": checks.unweighted(weights),
                  "weight_gradient": checks.weight_gradient(mesh, weights, rig, th)}
    return rig, weights, out_clips, infos, rig_checks


def _pad_channels(out_clips, rig):
    """If any clip animates a joint's translation or scale, give every clip that
    channel. Otherwise switching clips (Blender actions, engine animation
    states) keeps the last clip's value: a bulge would stay swollen."""
    used = {(j, prop) for _, reduced, _ in out_clips for j, prop, _, _ in reduced
            if prop in ("translation", "scale")}
    padded = []
    for name, reduced, full in out_clips:
        have = {(j, prop) for j, prop, _, _ in reduced}
        end = max(t[-1] for _, _, t, _ in reduced)
        extra = []
        for j, prop in sorted(used - have):
            value = tuple(rig.rest_local(j)[0]) if prop == "translation" else (1.0, 1.0, 1.0)
            extra.append((j, prop, [0.0, end], [value, value]))
        padded.append((name, reduced + extra, full + extra))
    return padded


def _reduction_stats(full, reduced):
    worst, kept, total = 0.0, 0, 0
    for (j, prop, t_full, v_full), (_, _, t_red, v_red) in zip(full, reduced):
        total += len(t_full)
        kept += len(t_red)
        if prop != "rotation":
            continue
        for t, v in zip(t_full, v_full):
            got = keymod.sample(t_red, v_red, "rotation", t)
            worst = max(worst, math.degrees(M.quat_angle_between(got, v)))
    return worst, kept, total


def roundtrip(path, full_clips, th):
    """Read the written .glb and compare its animation to the unreduced poses."""
    g = glb_read.Glb.open(path)
    anims = {a["name"]: a for a in g.json.get("animations", [])}
    out = {}
    for name, _, full in full_clips:
        a = anims.get(name)
        if a is None:
            out[name] = {"ok": False, "value": "missing from file"}
            continue
        chans = {}
        for ch in a["channels"]:
            s = a["samplers"][ch["sampler"]]
            chans[(ch["target"]["node"], ch["target"]["path"])] = (
                g.accessor(s["input"]), g.accessor(s["output"]))
        worst = 0.0
        for j, prop, times, values in full:
            if prop != "rotation":
                continue
            tt, vv = chans[(j, "rotation")]
            vv = [(q[3], q[0], q[1], q[2]) for q in vv]
            for t, v in zip(times, values):
                got = keymod.sample(list(tt), vv, "rotation", t)
                worst = max(worst, math.degrees(M.quat_angle_between(got, v)))
        # Compared with the unreduced poses, so key reduction is part of the error.
        limit = th["keys"]["reduce_tolerance_deg"] + th["roundtrip"]["extra_deg"]
        out[name] = {"ok": worst <= limit, "value": f"max {worst:.3f}° / {limit:.2f}°"}
    return out


def run(out_path, model=None, kind=None, creature=None, clip_paths=None, th=None,
        use_truth=False, fin_bones=1, up="z", strict=False, body="auto"):
    th = th or load_thresholds()
    mesh, markers, bl, cj, notes = prepare(model, kind, creature, use_truth, up, body)
    legged = bool(rigmod.legs_in({k: v["pos"] for k, v in markers.items()}))
    generic = "mk_generic" in markers
    quadruped = "mk_quadruped" in markers
    humanoid = "mk_humanoid" in markers
    default = (DEFAULT_GENERIC_CLIPS if generic else DEFAULT_QUADRUPED_CLIPS if quadruped
               else DEFAULT_HUMANOID_CLIPS if humanoid
               else DEFAULT_LEGGED_CLIPS if legged else DEFAULT_CLIPS)
    clips = load_clips(clip_paths or [default])
    low = low_confidence(markers, th)
    if low and strict:
        return {"stopped": True, "low_confidence": low, "creature": cj, "notes": notes}
    rig, weights, out_clips, infos, rig_checks = build(mesh, markers, bl, clips, th, fin_bones)
    notes = notes + rig.notes + weights.notes
    if low:
        notes.append("low-confidence markers (fix them before production): " + ", ".join(low))
    extras = {
        "markers": {k: {"pos": [round(c, 6) for c in v["pos"]],
                        "confidence": round(v["confidence"], 3),
                        "confirmed": v.get("confirmed", False)} for k, v in sorted(markers.items())},
        "body_length": rig.body_length,
        "min_confidence": th["markers"]["min_confidence"],
        "profile": th["profile"],
        "clips": infos,
        "rig_checks": rig_checks,
        "notes": notes,
        "preview_skinning": True,
    }
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    size = glb_write.write(out_path, mesh, rig, weights, [(n, red) for n, red, _ in out_clips], extras)
    rt = roundtrip(out_path, out_clips, th)
    for info in infos:
        info["checks"]["export_roundtrip"] = rt[info["name"]]
    # Write again so the file's own report (read by the viewer) has the
    # roundtrip result too. The animation data is identical.
    size = glb_write.write(out_path, mesh, rig, weights, [(n, red) for n, red, _ in out_clips], extras)
    report = {
        "file": os.path.basename(out_path),
        "bytes": size,
        "profile": th["profile"],
        "vertices": len(mesh.positions),
        "triangles": len(mesh.triangles),
        "bones": [j.name for j in rig.joints],
        "body_length": rig.body_length,
        "rig_checks": rig_checks,
        "clips": infos,
        "low_confidence": low,
        "notes": notes,
        "creature": cj,
    }
    report["ok"] = all(v["ok"] for v in rig_checks.values()) and all(
        c["ok"] for i in infos for c in i["checks"].values())
    return report
