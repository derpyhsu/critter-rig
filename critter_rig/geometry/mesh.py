"""A minimal triangle mesh."""

import math

from ..core import mathutil as M


class Mesh:
    def __init__(self, positions, triangles, uvs=None, texture=None, base_color=None, name="mesh"):
        self.positions = [tuple(map(float, p)) for p in positions]
        self.triangles = [tuple(map(int, t)) for t in triangles]
        self.uvs = uvs                  # list of (u, v) or None
        self.texture = texture          # {"bytes": b"...", "mime": "image/png"} or None
        self.base_color = base_color or (0.85, 0.55, 0.25, 1.0)
        self.name = name

    def vertex_normals(self):
        acc = [[0.0, 0.0, 0.0] for _ in self.positions]
        for a, b, c in self.triangles:
            pa, pb, pc = self.positions[a], self.positions[b], self.positions[c]
            n = M.cross(M.sub(pb, pa), M.sub(pc, pa))  # length = 2 * area
            for i in (a, b, c):
                acc[i][0] += n[0]
                acc[i][1] += n[1]
                acc[i][2] += n[2]
        out = []
        for v in acc:
            ln = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
            out.append((v[0] / ln, v[1] / ln, v[2] / ln) if ln > 1e-12 else (0.0, 0.0, 1.0))
        return out

    def transformed(self, rot, offset=(0.0, 0.0, 0.0), scale=1.0):
        pos = [M.add(M.scale(M.mat3_vec(rot, p), scale), offset) for p in self.positions]
        return Mesh(pos, self.triangles, self.uvs, self.texture, self.base_color, self.name)

    def bounds(self):
        xs, ys, zs = zip(*self.positions)
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def triangle_area(a, b, c):
    return 0.5 * M.norm(M.cross(M.sub(b, a), M.sub(c, a)))
