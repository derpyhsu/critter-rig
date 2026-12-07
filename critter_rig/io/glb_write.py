"""Write a skinned, animated .glb from a mesh, a rig, weights and clip samples.

Axis handling: everything is computed in creature space (Blender style, Z up,
head at -Y). One wrapper node rotates the skeleton by -90 degrees about X, so
in glTF the creature is Y up with the head toward +Z (spec §6.2). The skinned
mesh node stays untransformed, as glTF requires.
"""

import json
import math
import struct

from .. import __version__
from ..core import mathutil as M

FLOAT, U8, U16, U32 = 5126, 5121, 5123, 5125
ARRAY_BUFFER, ELEMENT_ARRAY_BUFFER = 34962, 34963
SPACE_NODE = "critter_rig_space"
SPACE_ROTATION_XYZW = [-math.sqrt(0.5), 0.0, 0.0, math.sqrt(0.5)]


class _Builder:
    def __init__(self):
        self.bin = bytearray()
        self.views = []
        self.accessors = []

    def view(self, data, target=None):
        while len(self.bin) % 4:
            self.bin.append(0)
        v = {"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)}
        if target:
            v["target"] = target
        self.bin.extend(data)
        self.views.append(v)
        return len(self.views) - 1

    def accessor(self, values, ctype, atype, target=None, minmax=False):
        width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[atype]
        fmt = {FLOAT: "f", U8: "B", U16: "H", U32: "I"}[ctype]
        flat = [c for v in values for c in (v if width > 1 else (v,))]
        data = struct.pack("<%d%s" % (len(flat), fmt), *flat)
        acc = {"bufferView": self.view(data, target), "componentType": ctype,
               "count": len(values), "type": atype}
        if minmax:
            cols = [flat[i::width] for i in range(width)]
            acc["min"] = [min(c) for c in cols]
            acc["max"] = [max(c) for c in cols]
        self.accessors.append(acc)
        return len(self.accessors) - 1


def xyzw(q):
    return [q[1], q[2], q[3], q[0]]


def write(path, mesh, rig, weights, clips, extras=None):
    """clips: list of (name, channels); channels: list of
    (joint_index, path, times[], values[]) with path in
    translation|rotation|scale and rotation values as (w, x, y, z)."""
    b = _Builder()
    gltf = {
        "asset": {"version": "2.0", "generator": f"critter-rig {__version__} (preview)"},
        "scene": 0,
        "scenes": [{"nodes": [], "extras": {"critter_rig": extras or {}}}],
        "nodes": [],
        "meshes": [],
        "skins": [],
        "materials": [],
        "animations": [],
        "buffers": [],
        "bufferViews": b.views,
        "accessors": b.accessors,
    }

    # --- skeleton nodes ---
    joints = rig.joints
    for i, j in enumerate(joints):
        t, q = rig.rest_local(i)
        node = {"name": j.name, "translation": list(t), "rotation": xyzw(q)}
        kids = [k for k, c in enumerate(joints) if c.parent == i]
        if kids:
            node["children"] = kids
        gltf["nodes"].append(node)
    space = len(gltf["nodes"])
    gltf["nodes"].append({"name": SPACE_NODE, "rotation": SPACE_ROTATION_XYZW, "children": [0]})

    # --- mesh ---
    normals = mesh.vertex_normals()
    attrs = {
        "POSITION": b.accessor(mesh.positions, FLOAT, "VEC3", ARRAY_BUFFER, minmax=True),
        "NORMAL": b.accessor(normals, FLOAT, "VEC3", ARRAY_BUFFER),
    }
    if mesh.uvs:
        attrs["TEXCOORD_0"] = b.accessor(mesh.uvs, FLOAT, "VEC2", ARRAY_BUFFER)
    jtype = U8 if len(joints) < 256 else U16
    attrs["JOINTS_0"] = b.accessor(weights.joints, jtype, "VEC4", ARRAY_BUFFER)
    attrs["WEIGHTS_0"] = b.accessor(weights.weights, FLOAT, "VEC4", ARRAY_BUFFER)
    flat_idx = [i for t in mesh.triangles for i in t]
    itype = U16 if len(mesh.positions) < 65536 else U32
    indices = b.accessor(flat_idx, itype, "SCALAR", ELEMENT_ARRAY_BUFFER)

    material = {"name": f"{mesh.name}_mat", "doubleSided": True,
                "pbrMetallicRoughness": {"baseColorFactor": list(mesh.base_color),
                                         "metallicFactor": 0.0, "roughnessFactor": 0.55}}
    if mesh.texture and mesh.uvs:
        img_view = b.view(mesh.texture["bytes"])
        gltf["images"] = [{"bufferView": img_view, "mimeType": mesh.texture["mime"]}]
        gltf["samplers"] = [{"magFilter": 9729, "minFilter": 9987}]
        gltf["textures"] = [{"source": 0, "sampler": 0}]
        material["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
        material["pbrMetallicRoughness"]["baseColorFactor"] = [1.0, 1.0, 1.0, 1.0]
    gltf["materials"].append(material)
    gltf["meshes"].append({"name": mesh.name, "primitives": [
        {"attributes": attrs, "indices": indices, "material": 0, "mode": 4}]})

    # --- skin ---
    ibms = [M.mat4_column_major(M.mat4_rigid_inverse(j.rot, j.pos)) for j in joints]
    gltf["skins"].append({"name": "critter_rig", "joints": list(range(len(joints))),
                          "skeleton": 0,
                          "inverseBindMatrices": b.accessor(ibms, FLOAT, "MAT4")})
    mesh_node = len(gltf["nodes"])
    gltf["nodes"].append({"name": mesh.name, "mesh": 0, "skin": 0})
    gltf["scenes"][0]["nodes"] = [space, mesh_node]

    # --- animations ---
    for name, channels in clips:
        anim = {"name": name, "samplers": [], "channels": []}
        for joint, prop, times, values in channels:
            if prop == "rotation":
                vals = _continuous([xyzw(q) for q in values])
                atype = "VEC4"
            else:
                vals = [list(v) for v in values]
                atype = "VEC3"
            inp = b.accessor(times, FLOAT, "SCALAR", minmax=True)
            out = b.accessor(vals, FLOAT, atype)
            anim["samplers"].append({"input": inp, "output": out, "interpolation": "LINEAR"})
            anim["channels"].append({"sampler": len(anim["samplers"]) - 1,
                                     "target": {"node": joint, "path": prop}})
        gltf["animations"].append(anim)

    for key in ("skins", "animations", "meshes", "materials"):
        if not gltf[key]:
            del gltf[key]
    while len(b.bin) % 4:
        b.bin.append(0)
    gltf["buffers"].append({"byteLength": len(b.bin)})

    js = json.dumps(gltf, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    js += b" " * ((4 - len(js) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(b.bin)
    with open(path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, total))
        f.write(struct.pack("<I4s", len(js), b"JSON"))
        f.write(js)
        f.write(struct.pack("<I4s", len(b.bin), b"BIN\x00"))
        f.write(bytes(b.bin))
    return total


def _continuous(quats):
    """Flip signs so neighbouring keys take the short path."""
    out = []
    for q in quats:
        if out and sum(a * c for a, c in zip(out[-1], q)) < 0:
            q = [-c for c in q]
        out.append(q)
    return out
