"""Import a critter-rig .glb into Blender and measure it. Run:
blender -b --factory-startup --python tools/blender_check.py -- out/fish.glb

Prints one line: RESULT {json}. Sizes are the skinned mesh bounds per frame
(x wide, y long, z tall in Blender space); a clip that leaves no trace has the
same size at frame 0 as the rest pose.
"""
import json
import sys

import bpy

path = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.render.fps = 30
try:
    # Blender 4.2+ draws imported bones as spheres (an "Icosphere" custom
    # shape, also added to the scene as a mesh); keep the usual bone shapes.
    bpy.ops.import_scene.gltf(filepath=path, disable_bone_shape=True)
except TypeError:
    bpy.ops.import_scene.gltf(filepath=path)

arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
meshes = [o for o in bpy.data.objects if o.type == "MESH"]
arm, me = arms[0], meshes[0]
out = {
    "blender": bpy.app.version_string,
    "fps": bpy.context.scene.render.fps,
    "armatures": len(arms),
    "meshes": len(meshes),
    "bones": len(arm.data.bones),
    "bone_names": [b.name for b in arm.data.bones][:6],
    "actions": sorted(a.name for a in bpy.data.actions),
    "nla_tracks": [t.name for t in (arm.animation_data.nla_tracks if arm.animation_data else [])][:20],
    "vertex_groups": len(me.vertex_groups),
}


def world_head(name):
    return list(arm.matrix_world @ arm.data.bones[name].head_local)


out["spine_00_head"] = [round(c, 3) for c in world_head("spine_00")]
last = sorted(b.name for b in arm.data.bones if b.name.startswith("spine_"))[-1]
out["last_spine_head"] = [round(c, 3) for c in world_head(last)]


def find_action(clip):
    for a in bpy.data.actions:
        if a.name == clip or a.name.startswith(clip + "_") or a.name.startswith(clip + "."):
            return a
    return None


def use_action(act):
    ad = arm.animation_data or arm.animation_data_create()
    for t in ad.nla_tracks:
        t.mute = True
    ad.action = act
    if hasattr(ad, "action_slot") and getattr(act, "slots", None):
        ad.action_slot = act.slots[0]


def size_at(frame):
    bpy.context.scene.frame_set(frame)
    dg = bpy.context.evaluated_depsgraph_get()
    ev = me.evaluated_get(dg)
    m = ev.to_mesh()
    pts = [ev.matrix_world @ v.co for v in m.vertices]
    lo = [min(p[i] for p in pts) for i in range(3)]
    hi = [max(p[i] for p in pts) for i in range(3)]
    ev.to_mesh_clear()
    return [round(hi[i] - lo[i], 3) for i in range(3)]


def channels(act):
    paths = set()
    fcs = []
    if hasattr(act, "layers") and act.layers:
        for layer in act.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    fcs.extend(bag.fcurves)
    else:
        fcs = list(getattr(act, "fcurves", []))
    for fc in fcs:
        bone = fc.data_path.split('"')[1] if '"' in fc.data_path else "-"
        paths.add((bone.split("_")[0], fc.data_path.rsplit(".", 1)[-1]))
    return sorted(paths)


checks = {}
for clip, frames in (("swim", (0, 7, 15)), ("puffer_inflate", (0, 18)), ("swallow_bulge", (0, 22)),
                     ("torpedo_spin_dash", (0, 20, 40))):
    act = find_action(clip)
    if act is None:
        checks[clip] = "missing"
        continue
    use_action(act)
    checks[clip] = {"action": act.name, "range": [round(x, 2) for x in act.frame_range],
                    "channels": channels(act),
                    "size_xyz": {f: size_at(f) for f in frames}}
out["clips"] = checks
print("RESULT " + json.dumps(out))
