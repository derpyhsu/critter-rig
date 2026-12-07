"""Drop the parts of a scan that are not the creature.

Photogrammetry scans often ship with extras that are not attached to the
animal: a colour calibration card, a scale bar, a stand. They are separate
pieces of mesh. Left in, they stretch the bounding box (thin legs then vanish
in the voxel analysis), get counted as legs or body, and get skinned and
animated along with the creature.

Scans (and decimated scans) are often many loose pieces that touch or
nearly touch. So pieces are grouped first: two pieces whose bounding boxes
overlap, or come within GAP of each other, are one group. The creature is
the group with the most triangles; groups that stand apart from it are
dropped and reported.
"""

from . import mesh as meshmod
from .skin import weld

GAP = 0.01          # of the whole model's diagonal


def _find(parent, a):
    while parent[a] != a:
        parent[a] = parent[parent[a]]
        a = parent[a]
    return a


def main_part(mesh):
    """(mesh without the stray pieces, note or None)."""
    lo, hi = mesh.bounds()
    diag = sum((h - l) ** 2 for l, h in zip(lo, hi)) ** 0.5
    ids, n = weld(mesh.positions, diag)
    parent = list(range(n))
    for a, b, c in mesh.triangles:
        ra, rb, rc = _find(parent, ids[a]), _find(parent, ids[b]), _find(parent, ids[c])
        parent[rb] = ra
        parent[_find(parent, rc)] = ra
    comp_of_tri = [_find(parent, ids[t[0]]) for t in mesh.triangles]
    count, box = {}, {}
    for t, c in zip(mesh.triangles, comp_of_tri):
        count[c] = count.get(c, 0) + 1
        b = box.setdefault(c, [list(mesh.positions[t[0]]), list(mesh.positions[t[0]])])
        for i in t:
            p = mesh.positions[i]
            for k in range(3):
                b[0][k] = min(b[0][k], p[k])
                b[1][k] = max(b[1][k], p[k])
    if len(count) == 1:
        return mesh, None
    comps = sorted(count)
    pad = GAP * diag
    group = {c: c for c in comps}

    def g(c):
        while group[c] != c:
            group[c] = group[group[c]]
            c = group[c]
        return c

    order = sorted(comps, key=lambda c: box[c][0][0])     # sweep along x
    for i, a in enumerate(order):
        alo, ahi = box[a]
        for b in order[i + 1:]:
            blo, bhi = box[b]
            if blo[0] > ahi[0] + pad:
                break
            if all(blo[k] <= ahi[k] + pad and alo[k] <= bhi[k] + pad for k in (1, 2)):
                ra, rb = g(a), g(b)
                if ra != rb:
                    group[rb] = ra
    size = {}
    for c in comps:
        size[g(c)] = size.get(g(c), 0) + count[c]
    main = max(sorted(size), key=lambda r: size[r])
    keep = {c for c in comps if g(c) == main}
    if len(keep) == len(comps):
        return mesh, None
    tris = [i for i, c in enumerate(comp_of_tri) if c in keep]
    used = sorted({v for i in tris for v in mesh.triangles[i]})
    new = {v: k for k, v in enumerate(used)}
    out = meshmod.Mesh([mesh.positions[v] for v in used],
                       [tuple(new[v] for v in mesh.triangles[i]) for i in tris],
                       [mesh.uvs[v] for v in used] if mesh.uvs else None,
                       mesh.texture, mesh.base_color, mesh.name)
    mats = getattr(mesh, "tri_materials", None)
    if mats:
        out.tri_materials = [mats[i] for i in tris]
        out.material_info = getattr(mesh, "material_info", {})
        left = {m for m in out.tri_materials if m is not None}
        if out.texture is None and len(left) == 1:
            out.texture, out.base_color = out.material_info.get(next(iter(left)), (None, out.base_color))
            out.base_color = out.base_color or mesh.base_color
    dropped = [c for c in comps if c not in keep]
    groups = len({g(c) for c in dropped})
    note = (f"dropped {groups} separate part(s), {sum(count[c] for c in dropped)} triangles, "
            f"standing apart from the creature (a colour card, scale bar or stand?)")
    return out, note


def main_texture(mesh, share=0.9):
    """A mesh with several materials gets no texture (one texture per file
    here). If one material covers most triangles (the animal; the rest is a
    stray bit of a scan), use its texture. Returns a note or None."""
    mats = getattr(mesh, "tri_materials", None)
    info = getattr(mesh, "material_info", {})
    if mesh.texture is not None or not mats or not info:
        return None
    count = {}
    for m in mats:
        if m is not None:
            count[m] = count.get(m, 0) + 1
    if not count:
        return None
    top = max(sorted(count), key=lambda m: count[m])
    if count[top] < share * len(mats):
        return None
    tex, color = info.get(top, (None, None))
    if tex is None:
        return None
    mesh.texture = tex
    mesh.base_color = color or mesh.base_color
    if len(count) > 1:
        return (f"texture of the main material used for the whole mesh "
                f"({count[top] / len(mats):.0%} of the triangles)")
    return None

