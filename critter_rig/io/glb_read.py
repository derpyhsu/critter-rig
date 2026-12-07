"""Read .glb files: static meshes (for real models) and, for tests, the raw
JSON plus accessor data.

Model loading merges every triangle primitive in the default scene with its
node's world transform, and converts glTF (Y up) to Blender-style Z up
(x, y, z) -> (x, -z, y). Only an embedded base color texture is kept.
"""

import base64
import json
import struct

from ..geometry.mesh import Mesh

FMT = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
SIZE = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
NORM_DIV = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}


class Glb:
    def __init__(self, data):
        magic, version, _ = struct.unpack_from("<4sII", data, 0)
        if magic != b"glTF" or version != 2:
            raise ValueError("not a glTF 2.0 .glb file")
        off = 12
        self.json = None
        self.bin = b""
        while off < len(data):
            length, ctype = struct.unpack_from("<I4s", data, off)
            chunk = data[off + 8: off + 8 + length]
            if ctype == b"JSON":
                self.json = json.loads(chunk.decode("utf-8"))
            elif ctype == b"BIN\x00":
                self.bin = chunk
            off += 8 + length

    @classmethod
    def open(cls, path):
        with open(path, "rb") as f:
            return cls(f.read())

    def view_bytes(self, index):
        v = self.json["bufferViews"][index]
        buf = self.json["buffers"][v["buffer"]]
        if "uri" in buf:
            raw = _data_uri(buf["uri"])
        else:
            raw = self.bin
        start = v.get("byteOffset", 0)
        return raw[start:start + v["byteLength"]], v.get("byteStride")

    def accessor(self, index):
        a = self.json["accessors"][index]
        width = WIDTH[a["type"]]
        ct = a["componentType"]
        count = a["count"]
        if "bufferView" not in a:
            return [tuple([0] * width) if width > 1 else 0 for _ in range(count)]
        raw, stride = self.view_bytes(a["bufferView"])
        base = a.get("byteOffset", 0)
        elem = SIZE[ct] * width
        stride = stride or elem
        fmt = "<%d%s" % (width, FMT[ct])
        out = []
        for i in range(count):
            vals = struct.unpack_from(fmt, raw, base + i * stride)
            if a.get("normalized") and ct in NORM_DIV:
                vals = tuple(max(v / NORM_DIV[ct], -1.0) for v in vals)
            out.append(vals if width > 1 else vals[0])
        return out


def _data_uri(uri):
    if not uri.startswith("data:"):
        raise ValueError("external .bin files are not supported; use a .glb")
    return base64.b64decode(uri.split(",", 1)[1])


# --- node transforms --------------------------------------------------------------

def _mat_mul(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def _node_matrix(node):
    if "matrix" in node:
        m = node["matrix"]
        return [[m[c * 4 + r] for c in range(4)] for r in range(4)]
    tx, ty, tz = node.get("translation", (0, 0, 0))
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    sx, sy, sz = node.get("scale", (1, 1, 1))
    r = [[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
         [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
         [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]]
    return [[r[0][0] * sx, r[0][1] * sy, r[0][2] * sz, tx],
            [r[1][0] * sx, r[1][1] * sy, r[1][2] * sz, ty],
            [r[2][0] * sx, r[2][1] * sy, r[2][2] * sz, tz],
            [0, 0, 0, 1]]


def _apply(m, p):
    return (m[0][0] * p[0] + m[0][1] * p[1] + m[0][2] * p[2] + m[0][3],
            m[1][0] * p[0] + m[1][1] * p[1] + m[1][2] * p[2] + m[1][3],
            m[2][0] * p[0] + m[2][1] * p[1] + m[2][2] * p[2] + m[2][3])


def load_mesh(path):
    g = Glb.open(path)
    j = g.json
    scene = j.get("scenes", [{}])[j.get("scene", 0)] if j.get("scenes") else {"nodes": list(range(len(j.get("nodes", []))))}
    positions, triangles, uvs = [], [], []
    tri_materials = []
    has_uv = True
    materials = set()
    stack = [(n, [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]) for n in scene.get("nodes", [])]
    while stack:
        ni, parent = stack.pop()
        node = j["nodes"][ni]
        world = _mat_mul(parent, _node_matrix(node))
        for c in node.get("children", []):
            stack.append((c, world))
        if "mesh" not in node:
            continue
        for prim in j["meshes"][node["mesh"]]["primitives"]:
            if prim.get("mode", 4) != 4 or "POSITION" not in prim["attributes"]:
                continue
            base = len(positions)
            pos = g.accessor(prim["attributes"]["POSITION"])
            positions.extend(_apply(world, p) for p in pos)
            if "TEXCOORD_0" in prim["attributes"]:
                uvs.extend(g.accessor(prim["attributes"]["TEXCOORD_0"]))
            else:
                has_uv = False
            if "indices" in prim:
                idx = g.accessor(prim["indices"])
            else:
                idx = list(range(len(pos)))
            triangles.extend((base + idx[k], base + idx[k + 1], base + idx[k + 2])
                             for k in range(0, len(idx) - 2, 3))
            tri_materials.extend([prim.get("material")] * (len(idx) // 3))
            if "material" in prim:
                materials.add(prim["material"])
    if not positions:
        raise ValueError(f"{path}: no triangle meshes found")
    # glTF Y up -> creature Z up
    positions = [(p[0], -p[2], p[1]) for p in positions]
    texture, color = None, None
    if len(materials) == 1:
        texture, color = _base_color(g, next(iter(materials)))
    name = path.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    mesh = Mesh(positions, triangles, uvs if has_uv and uvs else None,
                texture, color, name=name)
    # Per-triangle materials, so a texture can be picked again once stray
    # parts (with their own materials) are dropped: geometry/cleanup.py.
    mesh.tri_materials = tri_materials
    mesh.material_info = {mi: _base_color(g, mi) for mi in sorted(materials)}
    return mesh


def _base_color(g, mi):
    mat = g.json.get("materials", [])[mi]
    pbr = mat.get("pbrMetallicRoughness", {})
    color = tuple(pbr.get("baseColorFactor", (0.8, 0.8, 0.8, 1.0)))
    tex = pbr.get("baseColorTexture")
    if tex is None:
        return None, color
    src = g.json["textures"][tex["index"]].get("source")
    if src is None:
        return None, color
    img = g.json["images"][src]
    if "bufferView" in img:
        data, _ = g.view_bytes(img["bufferView"])
        return {"bytes": bytes(data), "mime": img.get("mimeType", "image/png")}, color
    if img.get("uri", "").startswith("data:"):
        head = img["uri"].split(",", 1)[0]
        mime = head[5:].split(";")[0] or "image/png"
        return {"bytes": _data_uri(img["uri"]), "mime": mime}, color
    return None, color


def load_obj(path):
    positions, triangles = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.split()
            if not parts:
                continue
            if parts[0] == "v":
                positions.append(tuple(float(c) for c in parts[1:4]))
            elif parts[0] == "f":
                idx = [int(p.split("/")[0]) for p in parts[1:]]
                idx = [i - 1 if i > 0 else len(positions) + i for i in idx]
                for k in range(1, len(idx) - 1):
                    triangles.append((idx[0], idx[k], idx[k + 1]))
    name = path.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return Mesh(positions, triangles, name=name)


def load_model(path, up="auto"):
    """.glb -> converted to Z up. .obj -> as stored; up='y' converts from Y up."""
    low = path.lower()
    if low.endswith(".glb"):
        return load_mesh(path)
    if low.endswith(".obj"):
        mesh = load_obj(path)
        if up == "y":
            mesh.positions = [(p[0], -p[2], p[1]) for p in mesh.positions]
        return mesh
    raise ValueError("supported model formats: .glb, .obj")
