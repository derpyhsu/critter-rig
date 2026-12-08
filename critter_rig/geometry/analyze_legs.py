"""Find the body and the legs of a legged creature (spec-v0.2-legs §5).

Pure Python, no bpy. Steps:
  1. Voxelize the mesh as a solid (surface voxels, closed by one dilation,
     then everything the outside cannot reach).
  2. Depth of every solid voxel (steps to the outside). Legs are thin, so
     nothing in a leg is deep; the body is thick. Voxels deep enough form the
     body core; growing the core back by that depth gives the body.
  3. Vertices outside the body, joined by mesh edges, fall into groups: each
     long group is a leg, short ones (pedipalps, spinnerets) are noted and
     skipped.
  4. Body axis by PCA across the up axis; the head is the end the legs grow
     from (spiders and insects carry their legs on the front body part).
  5. Per leg: root (where it leaves the body), tip (farthest along the leg),
     knee (highest point of the leg's middle). Legs are numbered front to back
     on each side; left/right counts and mirror symmetry set the confidences.

Returns an analyze.Analysis (creature space: head -Y, up +Z, left +X), or None
when the model does not look legged (fewer than 6 legs found).
"""

import heapq
import math
from collections import deque

from ..core import mathutil as M
from .analyze import Analysis, _principal_2d
from .skin import weld

RES = 96                 # voxels along the longest side
MIN_LEGS = 6
LEG_MIN_FRACTION = 0.45  # a group shorter than this x the longest is not a leg
PAIR_MIN_FRACTION = 0.3  # ...but to complete a pair, a group this long still counts
SIDE_MIN_FRACTION = 0.15  # ...and to even up the two sides
MIDLINE_BL = 0.12        # a "leg" that never leaves this band around the midline is a horn or tail...
CURVED_BL = 0.04         # a long body (CURVED_LONG x its half-width) whose midline strays
CURVED_LONG = 8          # this far from the frame's is curved (a centipede lying in an S)
MIDLINE_SIDE = 1.2       # ...nor gets further out than this times the body's half-width beside it
THIN_DEPTH = 6           # a body fewer voxels deep than this is looked at again on a finer grid...
THIN_TARGET = 8          # ...fine enough for it to be about this deep


# --- voxels ----------------------------------------------------------------------

class _Grid:
    def __init__(self, lo, hi, res):
        size = max(h - l for h, l in zip(hi, lo))
        self.h = size / res
        self.lo = tuple(l - 2 * self.h for l in lo)
        self.n = tuple(int(math.ceil((h - l) / self.h)) + 5 for h, l in zip(hi, lo))
        self.cells = bytearray(self.n[0] * self.n[1] * self.n[2])

    def key(self, p):
        i = min(self.n[0] - 1, max(0, int((p[0] - self.lo[0]) / self.h)))
        j = min(self.n[1] - 1, max(0, int((p[1] - self.lo[1]) / self.h)))
        k = min(self.n[2] - 1, max(0, int((p[2] - self.lo[2]) / self.h)))
        return (i * self.n[1] + j) * self.n[2] + k

    def neighbors(self, c):
        nx, ny, nz = self.n
        k = c % nz
        j = (c // nz) % ny
        i = c // (ny * nz)
        if i > 0:
            yield c - ny * nz
        if i < nx - 1:
            yield c + ny * nz
        if j > 0:
            yield c - nz
        if j < ny - 1:
            yield c + nz
        if k > 0:
            yield c - 1
        if k < nz - 1:
            yield c + 1


def _solid(mesh, grid):
    """Mark surface voxels (1), close one-voxel gaps, flood the outside (2);
    return the set of solid voxels (surface and inside)."""
    pos = mesh.positions
    h = grid.h
    cells = grid.cells
    for a, b, c in mesh.triangles:
        pa, pb, pc = pos[a], pos[b], pos[c]
        longest = max(M.dist(pa, pb), M.dist(pb, pc), M.dist(pc, pa))
        n = max(1, int(math.ceil(longest / (0.5 * h))))
        for u in range(n + 1):
            for v in range(n + 1 - u):
                w = n - u - v
                p = ((pa[0] * u + pb[0] * v + pc[0] * w) / n,
                     (pa[1] * u + pb[1] * v + pc[1] * w) / n,
                     (pa[2] * u + pb[2] * v + pc[2] * w) / n)
                cells[grid.key(p)] = 1
    surface = [i for i, v in enumerate(cells) if v == 1]
    for c in surface:                       # close pinholes in scanned meshes
        for d in grid.neighbors(c):
            cells[d] = 1
    q = deque([0])
    cells[0] = 2
    while q:
        c = q.popleft()
        for d in grid.neighbors(c):
            if cells[d] == 0:
                cells[d] = 2
                q.append(d)
    return {i for i, v in enumerate(cells) if v != 2}


def _depth(solid, grid):
    depth = {}
    q = deque()
    for c in solid:
        if any(d not in solid for d in grid.neighbors(c)):
            depth[c] = 1
            q.append(c)
    while q:
        c = q.popleft()
        for d in grid.neighbors(c):
            if d in solid and d not in depth:
                depth[d] = depth[c] + 1
                q.append(d)
    return depth


def _ijk(c, grid):
    nz, ny = grid.n[2], grid.n[1]
    return (c // (ny * nz), (c // nz) % ny, c % nz)


def _center(c, grid):
    i, j, k = _ijk(c, grid)
    return (grid.lo[0] + (i + 0.5) * grid.h, grid.lo[1] + (j + 0.5) * grid.h, grid.lo[2] + (k + 0.5) * grid.h)


def _balls(core, depth, allowed, grid, extra=1):
    """Union of balls around core voxels, each as big as its own depth (+extra):
    rebuilds the thick body without running out along the thin legs.
    Multi-source BFS that remembers which core voxel each cell came from."""
    order = sorted(core)                    # set order differs across Python versions
    origin = {c: c for c in order}
    radius = {c: depth[c] + extra for c in order}
    q = deque(order)
    while q:
        c = q.popleft()
        o = origin[c]
        oi, oj, ok = _ijk(o, grid)
        r2 = radius[o] ** 2
        for d in grid.neighbors(c):
            if d in origin or d not in allowed:
                continue
            di, dj, dk = _ijk(d, grid)
            if (di - oi) ** 2 + (dj - oj) ** 2 + (dk - ok) ** 2 <= r2:
                origin[d] = o
                q.append(d)
    return set(origin)


# --- mesh helpers ------------------------------------------------------------------

def _adjacency(mesh, ids, n):
    """Edges between welded vertices: glTF splits a vertex wherever UVs or
    normals change, which would cut every leg into islands."""
    adj = [set() for _ in range(n)]
    for a, b, c in mesh.triangles:
        a, b, c = ids[a], ids[b], ids[c]
        adj[a].update((b, c))
        adj[b].update((a, c))
        adj[c].update((a, b))
    for i, s in enumerate(adj):
        s.discard(i)
    return adj


def _components(vertices, adj):
    left = set(vertices)
    out = []
    for start in sorted(vertices):
        if start not in left:
            continue
        left.discard(start)
        comp, stack = [start], [start]
        while stack:
            v = stack.pop()
            for w in sorted(adj[v]):
                if w in left:
                    left.discard(w)
                    comp.append(w)
                    stack.append(w)
        out.append(comp)
    return out


def _geodesic(sources, members, adj, pos):
    """Dijkstra along mesh edges inside `members`, from all `sources` at 0."""
    dist = {s: 0.0 for s in sources}
    heap = [(0.0, s) for s in sources]
    while heap:
        d, v = heapq.heappop(heap)
        if d > dist.get(v, math.inf):
            continue
        for w in adj[v]:
            if w in members:
                nd = d + M.dist(pos[v], pos[w])
                if nd < dist.get(w, math.inf):
                    dist[w] = nd
                    heapq.heappush(heap, (nd, w))
    return dist


FORK_SHARE = 0.4    # a side branch this long (x the limb's reach) is a second limb fused to the first...
FORK_NEAR = 0.25    # ...when it parts from it this close to the body (a pincer's fingers part far out)
FORK_MIN = 0.1      # only groups at least this long (x the model's size) are looked at


def _forks(comp, roots, dist, adj, pos):
    """Split a group that is two limbs touching (a crab's back legs pressed
    together): a second far end whose way back joins the first limb's only
    after FORK_SHARE of its reach is a limb of its own. A pincer's fingers
    are shorter. Returns [(vertices, distance from root)]."""
    reach = [v for v in comp if v in dist]
    if not reach:
        return [(comp, dist)]
    tip1 = max(reach, key=lambda v: dist[v])
    far = dist[tip1]
    members = set(comp)
    d1 = _geodesic([tip1], members, adj, pos)
    # detour through v on the way root -> tip1: twice v's distance from the fork
    tip2 = max(reach, key=lambda v: dist[v] + d1.get(v, 0.0) - far)
    branch = 0.5 * (dist[tip2] + d1.get(tip2, 0.0) - far)
    fork_at = dist[tip2] - branch
    if branch < FORK_SHARE * far or fork_at > FORK_NEAR * far:
        return [(comp, dist)]
    d2 = _geodesic([tip2], members, adj, pos)
    a = [v for v in comp if d1.get(v, math.inf) <= d2.get(v, math.inf)]
    b = [v for v in comp if d1.get(v, math.inf) > d2.get(v, math.inf)]
    out = []
    for part in (a, b):
        ps = set(part)
        src = [v for v in part if v in roots] or [v for v in part if any(w in members and w not in ps for w in adj[v])]
        if src:
            out.append((part, _geodesic(src, ps, adj, pos)))
    return out or [(comp, dist)]


def _centerline(comp, dist, pos, n=24):
    """Leg centerline: mean position of vertices in n bins of distance from the root."""
    far = max(dist[v] for v in comp if v in dist)
    if far <= 0.0:
        return [], 0.0                  # all on the body's edge: no length to it
    bins = [[] for _ in range(n)]
    for v in comp:
        if v in dist:
            bins[min(n - 1, int(dist[v] / far * n))].append(pos[v])
    line = []
    for b in bins:
        if b:
            line.append(tuple(sum(p[i] for p in b) / len(b) for i in range(3)))
    return line, far


SPLIT_GAP_BL = 0.25   # pairs 1 and 2 this far apart (BL): a long front segment between them
SPLIT_TAIL_BL = 0.2   # body going on this far (BL) behind the last pair: an abdomen
SPLIT_HEAD_BL = 0.1   # body reaching this far (BL) ahead of the first pair: a head on a neck


def _body_splits(mk, body_pts, placed, bl):
    """Where the body bends: [(point on the body line, note)], most important
    first. Arthropod bodies are segmented around their legs:
      1. the abdomen behind the last leg pair (a spider's pedicel, an
         insect's waist);
      2. a long front segment when pairs 1 and 2 are far apart (a mantis's
         prothorax): the joint sits just ahead of pair 2;
      3. the head, when it reaches well ahead of pair 1.
    Body width is not used: the narrowest place on a mantis is the middle
    of its prothorax, not a joint."""
    head, tail = mk["mk_head"]["pos"], mk["mk_tail"]["pos"]
    y0, y1 = head[1], tail[1]
    if y1 - y0 <= 0 or not placed:
        return []
    sides = {}
    for q in placed:
        sides.setdefault(q["side"], []).append(q["root"][1])
    if len(sides) == 2:
        ys = [sum(v) / 2 for v in zip(sorted(sides["L"]), sorted(sides["R"]))]
    else:
        ys = sorted(next(iter(sides.values())))
    ys.sort()
    out = []
    if y1 - ys[-1] > SPLIT_TAIL_BL * bl:
        y = ys[-1] + 0.25 * (y1 - ys[-1])
        out.append(y)
    if len(ys) >= 2 and ys[1] - ys[0] > SPLIT_GAP_BL * bl:
        out.append(ys[1] - 0.25 * (ys[1] - ys[0]))
    if ys[0] - y0 > SPLIT_HEAD_BL * bl:
        out.append(_neck(body_pts, y0, ys[0], bl, mk))
    return [((0.0, y, _mid_z(mk, y)), None) for y in out]


def _neck(body_pts, y0, y_first, bl, mk):
    """Where the head ends: behind its widest point, the first place the body
    is clearly narrower (under 75% of the head's width), but in front of the
    first leg pair (their coxae sit on the body behind the head). Without a
    clear narrowing: 80% of the way to the first pair."""
    n = 24
    span = y_first - y0
    width = [0.0] * n
    for p in body_pts:
        u = (p[1] - y0) / span
        if 0.0 <= u < 1.0:
            k = int(u * n)
            width[k] = max(width[k], math.hypot(p[0], p[2] - _mid_z(mk, p[1])))
    top = max(range(n), key=lambda k: width[k])
    for k in range(top + 1, n):
        if 0.0 < width[k] < 0.75 * width[top]:
            return y0 + min(k / n, 0.92) * span
    return y0 + 0.8 * span


def _mid_z(mk, y):
    """Height of the body line at y (from the head, spine and tail markers)."""
    pts = sorted((v["pos"] for k, v in mk.items() if k in ("mk_head", "mk_tail") or k.startswith("mk_spine_")),
                 key=lambda p: p[1])
    for a, b in zip(pts, pts[1:]):
        if a[1] <= y <= b[1]:
            t = (y - a[1]) / max(b[1] - a[1], 1e-12)
            return a[2] + t * (b[2] - a[2])
    return pts[0][2] if y < pts[0][1] else pts[-1][2]


CORNER_GAIN = 0.5     # switch to the best-fit corners only if they halve the misfit ...
CORNER_MIN_BL = 0.02  # ... and the knee-on-top bones miss the leg by this much (mean, BL)
CORNER_DEBUG = []


def _poly_miss(points, poly):
    """Mean distance from points to a polyline."""
    tot = 0.0
    for p in points:
        best = math.inf
        for a, b in zip(poly, poly[1:]):
            ab = M.sub(b, a)
            t = max(0.0, min(1.0, M.dot(M.sub(p, a), ab) / max(M.dot(ab, ab), 1e-12)))
            best = min(best, M.dist(p, M.add(a, M.scale(ab, t))))
        tot += best
    return tot / max(len(points), 1)


def _corners(line, root, knee, ankle, bl):
    """(knee, ankle) at the two centerline points that make root -> knee ->
    ankle -> tip follow the leg best, if that fits far better than the
    knee-on-top choice; else None."""
    tip = line[-1]
    now = _poly_miss(line, [root, knee] + ([ankle] if ankle is not None else []) + [tip])
    n = len(line)
    best, pick = math.inf, None
    for i in range(1, n - 2):
        for j in range(i + 1, n - 1):
            m = _poly_miss(line, [root, line[i], line[j], tip])
            if m < best:
                best, pick = m, (line[i], line[j])
    CORNER_DEBUG.append((now / bl, best / bl))
    if pick is not None and now > CORNER_MIN_BL * bl and best < CORNER_GAIN * now:
        return pick
    return None


BEND_MIN_BL = 0.01   # a leg piece bowing less than this is straight: no bend marker


def _bend(points, lo, hi, bl):
    """The point of a leg piece (a polyline from one joint to the next) that
    bows furthest from the straight line between its ends, if it lies lo..hi
    of the way along and bows at least BEND_MIN_BL; else None."""
    if len(points) < 3:
        return None
    a, b = points[0], points[-1]
    seg = [M.dist(p, q) for p, q in zip(points, points[1:])]
    total = sum(seg)
    if total <= 0.0:
        return None
    best, best_d, acc = None, BEND_MIN_BL * bl, 0.0
    for i in range(1, len(points) - 1):
        acc += seg[i - 1]
        if not lo <= acc / total <= hi:
            continue
        ab = M.sub(b, a)
        t = max(0.0, min(1.0, M.dot(M.sub(points[i], a), ab) / max(M.dot(ab, ab), 1e-12)))
        d = M.dist(points[i], M.add(a, M.scale(ab, t)))
        if d > best_d:
            best, best_d = points[i], d
    return best


def _attach(exit_, core, skin_w, half_width, mid_x=lambda y: 0.0):
    """Where a leg is hinged on the body: on the surface of the body core
    (core + its skin) facing the point where the leg leaves the body, but not
    further out than 85% of the body's half-width there."""
    k = min(core, key=lambda q: M.dist(q, exit_))
    d = M.sub(exit_, k)
    n = M.norm(d)
    root = exit_ if n <= skin_w else M.add(k, M.scale(d, skin_w / n))
    hw = half_width(root[1])
    m = mid_x(root[1])
    if hw > 0 and abs(root[0] - m) > 0.85 * hw:
        root = (m + math.copysign(0.85 * hw, root[0] - m), root[1], root[2])
    return root


def _blobs(cells, grid):
    """26-connected groups of voxel cells, biggest first."""
    nz, ny = grid.n[2], grid.n[1]
    left, out = set(cells), []
    while left:
        seed = left.pop()
        blob, stack = {seed}, [seed]
        while stack:
            i, j, k = _ijk(stack.pop(), grid)
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    for dk in (-1, 0, 1):
                        ii, jj, kk = i + di, j + dj, k + dk
                        if ii < 0 or jj < 0 or kk < 0 or jj >= ny or kk >= nz:
                            continue
                        c = (ii * ny + jj) * nz + kk
                        if c in left:
                            left.discard(c)
                            blob.add(c)
                            stack.append(c)
        out.append(blob)
    return sorted(out, key=len, reverse=True)


MANY_LEGS = 16        # this many groups at least MANY_MIN of the longest: a many-legged body...
MANY_LONG = 2.0       # ...and parts over this times that median are feelers or trailing legs
MANY_MIN = 0.3        # ...whose legs are measured against their own median length
GIANT_PAIR = 0.6      # a pair of legs this much longer than everything else (x their length)...
FEELER_THIN = 0.5     # a part this much thinner than the legs (median radius) is a feeler
SPECK_GAP = 4         # voxels: a speck at least this far from the body is on a limb
SPECK_GROW = 0.25     # ...and taking them out must lengthen a leg this much
CORE_SPECK = 0.01     # a core blob under this share of the biggest is a thick spot on a limb
HELD_SHARE = 0.3      # a part with this share of its vertices at a thick limb taken out of the body is that limb


def _thickness(g, pos):
    """Median distance of a group's vertices from its centerline."""
    line = g["line"]
    rs = []
    for v in g["v"]:
        p = pos[v]
        best = math.inf
        for a, b in zip(line, line[1:]):
            ab = M.sub(b, a)
            t = max(0.0, min(1.0, M.dot(M.sub(p, a), ab) / max(M.dot(ab, ab), 1e-12)))
            best = min(best, M.dist(p, M.add(a, M.scale(ab, t))))
        rs.append(best)
    rs.sort()
    return rs[len(rs) // 2] if rs else 0.0


def _dilate(cells, allowed, grid, steps):
    """cells grown by `steps` voxel steps inside `allowed`."""
    out, front = set(cells), list(cells)
    for _ in range(steps):
        nxt = []
        for k in front:
            for n in grid.neighbors(k):
                if n in allowed and n not in out:
                    out.add(n)
                    nxt.append(n)
        front = nxt
    return out


def _unfork(legs, shorts, adj, pos):
    """Split leg-length groups of the chosen split that are two legs pressed
    together (_forks); both halves must be leg-length. Returns (legs, shorts)."""
    groups = legs + shorts
    if not groups:
        return legs, shorts
    longest = max(g["length"] for g in groups)
    size = max(max(p[i] for p in pos) - min(p[i] for p in pos) for i in range(3))
    out_legs = []
    for g in legs:
        reach = max(g["dist"].values()) if g.get("dist") else 0.0   # along the mesh
        if g.get("held") or reach < FORK_MIN * size:
            out_legs.append(g)
            continue
        made = []
        parts = _forks(g["v"], g["roots"], g["dist"], adj, pos)
        if len(parts) > 1:
            for part, pdist in parts:
                line, length = _centerline(part, pdist, pos)
                if len(line) >= 4:
                    made.append({"v": part, "line": line, "length": length})
        if len(made) == 2 and all(m["length"] >= LEG_MIN_FRACTION * longest for m in made):
            out_legs.extend(made)
        else:
            out_legs.append(g)
    return out_legs, shorts


def _split(t, depth, solid, grid, vkey, adj, pos, drop=None, base=True, specks=False):
    """Body = balls around voxels at least t deep; legs = long groups of the
    vertices outside it. Returns (core, body cells, body vertices, legs,
    short groups) or None. Cells in `drop` (thick limbs found on a first
    pass) never count as body."""
    core = {c for c, d in depth.items() if d >= t}
    if drop:
        core -= drop
    # specks: a few deep cells off the body are a thick spot on a limb (a
    # grasshopper's knee), not body: as body they would cut the leg there.
    if specks:
        blobs = _blobs(core, grid)
        if len(blobs) > 1:
            big = len(blobs[0])
            # Only specks well away from the body: crumbs of the body itself
            # (a thin mantis breaks up into a row of them) stay body.
            near = _dilate(set(blobs[0]), solid, grid, SPECK_GAP)
            core = {k for b in blobs
                    if len(b) >= CORE_SPECK * big or any(c in near for c in b) for k in b}
    if not core:
        return None
    core = sorted(core)
    body_cells = _balls(core, depth, solid, grid)
    body_v = [i for i, k in enumerate(vkey) if k in body_cells]
    rest_v = [i for i, k in enumerate(vkey) if k not in body_cells]
    if len(body_v) < 20:
        return None
    body_set = set(body_v)
    groups = []
    for comp in _components(rest_v, adj):
        members = set(comp)
        roots = [v for v in comp if any(w in body_set for w in adj[v])]
        if not roots:
            continue                                  # a loose piece, not attached
        dist = _geodesic(roots, members, adj, pos)
        if len(dist) < 8:
            continue
        line, length = _centerline(comp, dist, pos)
        if len(line) < 4:
            continue
        groups.append({"v": comp, "line": line, "length": length, "roots": roots, "dist": dist})
    if not groups:
        return None
    if drop:
        # Parts grown out of the thick limbs taken out of the body (a claw,
        # a pedipalp) are limbs, however short: they are held, not walked on.
        base_ok = base
        near = _dilate(drop, solid, grid, t + 2)
        parts = [[_center(k, grid) for k in b] for b in _blobs(drop, grid)]
        cp = [_center(k, grid) for k in core]
        for g in groups:
            if sum(1 for v in g["v"] if vkey[v] in near) >= HELD_SHARE * len(g["v"]):
                g["held"] = True
                # The limb starts where its thick part meets the body, not
                # where the thin end leaves it: run the line back to there.
                start = g["line"][0]
                part = min(parts, key=lambda ps: min(M.dist(q, start) for q in ps))
                base = min(cp, key=lambda k: min(M.dist(q, k) for q in part))
                if base_ok and M.dist(base, start) > grid.h:
                    g["line"] = [base] + g["line"]
                    g["length"] += M.dist(base, start)
    longest = max(g["length"] for g in groups)
    legs = [g for g in groups if g.get("held") or g["length"] >= LEG_MIN_FRACTION * longest]
    shorts = [g for g in groups if not g.get("held") and g["length"] < LEG_MIN_FRACTION * longest]
    cand = [g for g in groups if g["length"] >= MANY_MIN * longest]
    if len(cand) >= MANY_LEGS:
        # Many short legs (a centipede): next to its long feelers and last
        # pair the legs look short. Measure them against their own median,
        # leaving out feelers (much thinner than the legs).
        # Much longer than the median leg: the feelers in front and the
        # trailing last pair; they do not walk, so they ride with the body.
        mid = sorted(g["length"] for g in cand)[len(cand) // 2]
        cand = [g for g in groups if g.get("held") or LEG_MIN_FRACTION * mid <= g["length"] <= MANY_LONG * mid]
        thick = {id(g): _thickness(g, pos) for g in cand}
        tmid = sorted(thick.values())[len(thick) // 2]
        legs = [g for g in cand if thick[id(g)] >= FEELER_THIN * tmid]
        # The long ones go along, marked: once the head is known, those in
        # front are feelers and those behind trailing legs, held off the gait.
        for g in groups:
            if g["length"] > MANY_LONG * mid and not g.get("held"):
                g["long"] = True
                legs.append(g)
        shorts = [g for g in groups if all(g is not c for c in legs)]
    elif len(legs) == 2 and shorts and max(g["length"] for g in shorts) < GIANT_PAIR * longest:
        # One giant pair (a grasshopper's jumping legs, twice as long as the
        # rest) makes the other legs look short: measure them against the
        # longest of the rest, leaving out feelers (antennae), much thinner.
        ref = max(g["length"] for g in shorts)
        cand = [g for g in shorts if g["length"] >= LEG_MIN_FRACTION * ref]
        thick = {id(g): _thickness(g, pos) for g in cand}
        mid = sorted(thick.values())[len(thick) // 2]
        cand = [g for g in cand if thick[id(g)] >= FEELER_THIN * mid]
        if len(legs) + len(cand) >= MIN_LEGS:
            legs = legs + cand
            shorts = [g for g in shorts if all(g is not c for c in cand)]
    if len(legs) % 2 == 1 and shorts:
        # Legs come in pairs. An odd count usually means one leg hugs the
        # body (a huntsman's back leg along its abdomen) and only its end
        # shows: take the longest short part if it is clearly leg-sized.
        cand = max(shorts, key=lambda g: g["length"])
        if cand["length"] >= PAIR_MIN_FRACTION * longest:
            legs.append(cand)
            shorts.remove(cand)
    if len(legs) < MIN_LEGS:
        return None
    return core, body_cells, body_v, legs, shorts


# --- body axis from the legs' mirror symmetry ------------------------------------------

def _mirror_error(A, U, c, legs, size):
    """How badly the legs fail to mirror across the plane through c that
    contains A and the up axis: each leg's (root, tip) mirrored should land
    on another leg's. Plus a penalty when the sides have unequal counts."""
    x = M.normalize(M.cross(A, U))
    ends = [(g["line"][0], g["line"][-1]) for g in legs]

    def mirror(p):
        d = M.dot(M.sub(p, c), x)
        return M.sub(p, M.scale(x, 2.0 * d))

    err = 0.0
    for i, (r, t) in enumerate(ends):
        mr, mt = mirror(r), mirror(t)
        err += min(M.dist(mr, r2) + M.dist(mt, t2) for j, (r2, t2) in enumerate(ends) if j != i)
    left = sum(1 for r, _ in ends if M.dot(M.sub(r, c), x) > 0)
    return err / (len(ends) * size) + 0.2 * abs(2 * left - len(ends)) / len(ends)


def _symmetry_axis(A, U, c, legs, size, step_deg=3):
    """The head-tail axis of a legged body is its plane of mirror symmetry,
    not always its longest direction: a crab is wider than it is long.
    Keep the long axis A unless another direction across the up axis is
    clearly more symmetric. Returns (axis, note or None)."""
    base = _mirror_error(A, U, c, legs, size)
    side = M.normalize(M.cross(A, U))
    best, best_axis = base, A
    for k in range(1, 180 // step_deg):
        a = math.radians(k * step_deg)
        cand = M.normalize(M.add(M.scale(A, math.cos(a)), M.scale(side, math.sin(a))))
        e = _mirror_error(cand, U, c, legs, size)
        if e < best - 1e-12:
            best, best_axis = e, cand
    if best < 0.7 * base:
        turn = math.degrees(math.acos(max(-1.0, min(1.0, abs(M.dot(best_axis, A))))))
        return best_axis, (f"body axis turned {turn:.0f} degrees from the longest direction "
                           f"to where the legs mirror best (a body wider than long, like a crab?)")
    return A, None


# --- tails --------------------------------------------------------------------------

END_AT = 0.6        # a root this far out along the half-length is at an end of the body
END_MID = 0.15      # ...and on the midline when this close to it (x the half-length)
END_PAIR = 0.25     # another root this close to its mirror image makes it one of a pair


def _end_parts(legs, bp, c, A, U):
    """Take out long parts that grow from an end of the body on its midline
    and have no mirror partner: a whip scorpion's whip, a scorpion's tail, a
    beetle's horn. They curl off the midline, so the midline test on the
    placed legs misses them, and as legs they spoil the side count and the
    vote for which end is the head. Returns (legs kept, number taken out)."""
    if len(legs) <= MIN_LEGS:
        return legs, 0
    side = M.normalize(M.cross(A, U))
    ext = [M.dot(M.sub(p, c), A) for p in bp]
    half = 0.5 * (max(ext) - min(ext)) or 1.0
    rc = [(M.dot(M.sub(g["line"][0], c), A) / half, M.dot(M.sub(g["line"][0], c), side) / half) for g in legs]
    out = set()
    for i, (a, x) in enumerate(rc):
        if abs(a) < END_AT or abs(x) > END_MID:
            continue
        if any(j != i and math.hypot(a2 - a, x2 + x) < END_PAIR for j, (a2, x2) in enumerate(rc)):
            continue
        out.add(i)
    if len(legs) - len(out) < MIN_LEGS:
        return legs, 0
    return [g for i, g in enumerate(legs) if i not in out], len(out)


# --- thick limbs fused to the body ------------------------------------------------------

FUSED_PAIR = 0.25     # the two blobs of a pair mirror each other within this (x their distance apart)


def _fused_limbs(core, depth, t, grid, x, c):
    """Core cells that belong to a pair of thick limbs joined to the body,
    or an empty set. One step deeper than the core, the body stays one blob
    and the limbs leave two small ones, beside it and mirrored across the
    midline. Each core cell goes to whichever of those it reaches first
    through the core."""
    deep = {k for k in core if depth[k] >= t + 1}
    blobs = _blobs(deep, grid)
    if len(blobs) < 3:
        return set()
    main = blobs[0]
    mp = [_center(k, grid) for k in main]
    side = max(abs(M.dot(M.sub(p, c), x)) for p in mp)
    cands = []
    for b in blobs[1:]:
        bc = [_center(k, grid) for k in b]
        cb = tuple(sum(p[i] for p in bc) / len(bc) for i in range(3))
        if abs(M.dot(M.sub(cb, c), x)) > LIMB_BLOB_OUT * side:
            cands.append((b, cb))
    pair = None
    for i in range(len(cands)):
        for j in range(i + 1, len(cands)):
            a, b = cands[i][1], cands[j][1]
            da, db = M.dot(M.sub(a, c), x), M.dot(M.sub(b, c), x)
            if da * db >= 0:
                continue
            mirrored = M.sub(b, M.scale(x, 2.0 * db))
            if M.dist(a, mirrored) < FUSED_PAIR * M.dist(a, b):
                pair = (cands[i][0], cands[j][0])
                break
        if pair:
            break
    if not pair:
        return set()
    owner = {}
    q = deque()
    for tag, cells in ((0, main), (1, pair[0]), (1, pair[1])):
        for k in cells:
            owner[k] = tag
            q.append(k)
    while q:
        k = q.popleft()
        for n in grid.neighbors(k):
            if n in core and n not in owner:
                owner[n] = owner[k]
                q.append(n)
    return {k for k, tag in owner.items() if tag == 1}


# --- head cue from held limbs ---------------------------------------------------------

HELD_UP = 0.4        # a leg whose tip is this share of its length above the lowest tip is held up
HELD_CUE_AT = 0.15   # held limbs this far from the middle (x the half-length) mark an end


def _held_cue(legs, c, A, U, half_len):
    """Mean position along A (x the half-length) of the tips of the limbs held up off the
    ground (claws, raptorial legs) or taken out of the body as limbs, when
    there are some, fewer than the walking legs, and all on one side of the
    middle; else None."""
    if not legs:
        return None
    ground = min(M.dot(g["line"][-1], U) for g in legs)
    held = [g for g in legs if g.get("held") or M.dot(g["line"][-1], U) - ground > HELD_UP * g["length"]]
    if not held or 2 * len(held) >= len(legs):
        return None
    # By the tips: held limbs reach forward (a crab's claws grow from the
    # front corners, and the analysis may root one far out at its elbow).
    a = [M.dot(M.sub(g["line"][-1], c), A) / half_len for g in held]
    if all(v < -HELD_CUE_AT for v in a) or all(v > HELD_CUE_AT for v in a):
        return sum(a) / len(a)
    return None


# --- main ----------------------------------------------------------------------------

END_SIDE_BL = 0.05    # a body end further than this to the side of the body next to it is pulled in
LIMB_BLOB_OUT = 1.0   # a deep blob centered beyond the main blob's side is a limb


def analyze(mesh, up=(0.0, 0.0, 1.0), _limbs=None, _res=None):
    U = M.normalize(up)
    pos = mesh.positions
    lo = tuple(min(p[i] for p in pos) for i in range(3))
    hi = tuple(max(p[i] for p in pos) for i in range(3))
    res = _res or RES
    grid = _Grid(lo, hi, res)
    solid = _solid(mesh, grid)
    depth = _depth(solid, grid)
    if not depth:
        return None
    dmax = max(depth.values())
    if _res is None and dmax < THIN_DEPTH:
        # A flat body among long legs (a whip scorpion: the legs and the whip
        # set the grid's size) is only a few voxels deep, too few to tell the
        # abdomen from a leg: look again on a finer grid.
        return analyze(mesh, up, _limbs, _res=int(round(RES * THIN_TARGET / dmax)))
    size = max(h - l for h, l in zip(hi, lo))
    ids, n_ids = weld(pos, size)
    upos = [None] * n_ids
    for v, i in enumerate(ids):
        upos[i] = pos[v]
    pos = upos                      # from here on, welded vertices
    vkey = [grid.key(p) for p in pos]
    adj = _adjacency(mesh, ids, n_ids)

    # Pass 1 with a depth threshold from the body alone; then measure how
    # thick the legs found really are and, if needed, raise the threshold
    # above them and split again: thick legs (a real spider's femurs) would
    # otherwise count as body and the legs found would start at the knee.
    t = max(3, int(round(0.4 * dmax)))
    # _limbs: cells of thick limbs to take out of the body, or (cells, False)
    # when their lines must not be run back into the body (see _split).
    limb_base = True
    if isinstance(_limbs, tuple):
        _limbs, limb_base = _limbs
    split = _split(t, depth, solid, grid, vkey, adj, pos, _limbs, limb_base)
    if split is None:
        # A flat body (a huntsman spider) is only a few cells deep, so the
        # first threshold can leave no core at all or join the legs up:
        # try deeper ones and keep the one that finds the most legs.
        tries = [(tt, _split(tt, depth, solid, grid, vkey, adj, pos, _limbs, limb_base)) for tt in range(t + 1, dmax)]
        tries = [(tt, sp) for tt, sp in tries if sp is not None]
        if not tries:
            return None
        t, split = max(tries, key=lambda x: (len(x[1][3]), -x[0]))
    leg_depth = max((depth.get(vkey[v], 0) for g in split[3] if not g.get("held") for v in g["v"]), default=0)
    t2 = min(dmax - 1, max(t, leg_depth + 2))
    if t2 > t:
        again = _split(t2, depth, solid, grid, vkey, adj, pos, _limbs, limb_base)
        if again is not None and len(again[3]) >= max(MIN_LEGS, len(split[3])):
            t, split = t2, again
    # Thick knees: without the deep specks on its limbs as body, a leg cut
    # at the knee (a grasshopper's jumping leg) grows back its thigh. Kept
    # only when no leg is lost and some leg grows by a quarter.
    alt = _split(t, depth, solid, grid, vkey, adj, pos, _limbs, limb_base, specks=True)
    if alt is not None and len(alt[3]) >= len(split[3]):
        old_len = sorted(g["length"] for g in split[3])
        new_len = sorted(g["length"] for g in alt[3])
        if max(new_len) > (1 + SPECK_GROW) * max(old_len):
            split = alt
    core, body_cells, body_v, legs, shorts = split
    n_before = len(legs)
    legs, shorts = _unfork(legs, shorts, adj, pos)
    if len(legs) > n_before:
        notes_fork = [f"{len(legs) - n_before} pair(s) of legs pressed together split apart"]
    else:
        notes_fork = []
    short = len(shorts)

    notes = list(notes_fork)
    # Body axis from the core only (the thick parts: legs never reach that
    # deep), PCA across the up axis. Body vertices near the legs would tilt it.
    bp = [_center(k, grid) for k in sorted(core)]
    c = tuple(sum(p[i] for p in bp) / len(bp) for i in range(3))
    e1 = M.normalize(M.cross(U, (1.0, 0.0, 0.0)) if abs(U[0]) < 0.9 else M.cross(U, (0.0, 1.0, 0.0)))
    e2 = M.cross(U, e1)
    (a1, a2), l1, l2 = _principal_2d([(M.dot(M.sub(p, c), e1), M.dot(M.sub(p, c), e2)) for p in bp])
    A = M.normalize(M.add(M.scale(e1, a1), M.scale(e2, a2)))
    A0 = A
    A, sym_note = _symmetry_axis(A0, U, c, legs, size)
    legs, tails = _end_parts(legs, bp, c, A, U)
    if tails:
        A, sym_note = _symmetry_axis(A0, U, c, legs, size)
    if sym_note:
        notes.append(sym_note)
    # Head. Short appendages (pedipalps, chelicerae, antennae) sit at the head:
    # when there are a few and they are all near one end, that end is the head.
    # Otherwise the legs vote: they grow from the front body part. Orient A to
    # point from head to tail.
    ext = [M.dot(M.sub(p, c), A) for p in bp]
    half_len = 0.5 * (max(ext) - min(ext)) or 1.0
    cue = [M.dot(M.sub(g["line"][0], c), A) / half_len for g in shorts]
    if 1 <= len(cue) <= 4 and (all(v < -0.4 for v in cue) or all(v > 0.4 for v in cue)):
        if cue[0] > 0:
            A = M.scale(A, -1.0)
        head_conf = 0.85
        notes.append(f"head: the end with the {len(cue)} short appendages")
    elif _held_cue(legs, c, A, U, half_len) is not None:
        # Claws, pedipalps and raptorial legs are held up in front: the end
        # they grow from is the head.
        if _held_cue(legs, c, A, U, half_len) > 0:
            A = M.scale(A, -1.0)
        head_conf = 0.85
        notes.append("head: the end with the limbs held up (claws?)")
    else:
        along = [M.dot(M.sub(g["line"][0], c), A) for g in legs]
        front_votes = sum(1 for a in along if a < 0)
        if front_votes < len(along) / 2:
            A = M.scale(A, -1.0)
            front_votes = len(along) - front_votes
        head_conf = 0.9 if front_votes >= 0.75 * len(along) else 0.6
        if head_conf < 0.9 and tails:
            # A split vote on a body with a tail or whip (a whip scorpion:
            # legs all along a long front body). Legs grow from the front
            # body part and the abdomen behind it carries none: the end with
            # the longer stretch of body past the last leg root is the tail.
            # (Only with a tail: a crab's split vote is no such case.)
            sx = M.normalize(M.cross(A, U))
            hw = max(abs(M.dot(M.sub(p, c), sx)) for p in bp)
            zz = [M.dot(M.sub(p, c), U) for p in bp]
            mid = [M.dot(M.sub(p, c), A) for p in pos
                   if abs(M.dot(M.sub(p, c), sx)) < 0.35 * hw and min(zz) <= M.dot(M.sub(p, c), U) <= max(zz)]
            if mid:
                gap_front = min(along) - min(mid)
                gap_back = max(mid) - max(along)
                if gap_front > 1.5 * gap_back:
                    A = M.scale(A, -1.0)
                    notes.append("head: the end nearer the legs (the other end has a long legless abdomen)")
    # Creature frame: y runs head -> tail, z up, x = y x z (left).
    y = A
    z = U
    x = M.cross(y, z)
    if _limbs is None:
        # A thick limb (a crab's claw: its palm is as deep as the body) shows
        # up as a separate deep blob beside the body. Counted as body it cuts
        # the limb into stubs; take it out and look again. Blobs on the
        # midline (a spider's abdomen behind its waist) stay body.
        blobs = _blobs(core, grid)
        if len(blobs) > 1:
            main = [_center(k, grid) for k in blobs[0]]
            mc = tuple(sum(p[i] for p in main) / len(main) for i in range(3))
            side = max(abs(M.dot(M.sub(p, mc), x)) for p in main)
            out = set()
            for b in blobs[1:]:
                bc = [_center(k, grid) for k in b]
                cb = tuple(sum(p[i] for p in bc) / len(bc) for i in range(3))
                if abs(M.dot(M.sub(cb, mc), x)) > LIMB_BLOB_OUT * side:
                    out |= b
            if out:
                again = analyze(mesh, up, _limbs=out, _res=res)
                if again is not None:
                    again.notes.append("a thick part beside the body taken as a limb (a claw?)")
                    return again
        # A thick limb joined to the body (a whip scorpion's pedipalps: their
        # bases fuse with the head) shows up only one step deeper, as a pair
        # of small blobs mirrored beside the body. The core cells nearer to
        # them than to the body are the limbs.
        out = _fused_limbs(core, depth, t, grid, x, c)
        if out:
            # Fused limbs keep their roots where they leave the body: run back
            # into it, the root sits beside the next limb's and creases the skin.
            again = analyze(mesh, up, _limbs=(out, False), _res=res)
            if again is not None and sum(1 for k in again.markers if k.endswith("_root")) > len(legs):
                again.notes.append("a pair of thick parts joined to the body taken as limbs (pedipalps?)")
                return again
    skin_w = t * grid.h                 # the core sits this far inside the surface
    ts = [M.dot(M.sub(p, c), y) for p in bp]
    # Body ends from the mesh itself: vertices close to the body's centerline
    # (legs reach out sideways; the snout and the abdomen tip do not).
    half_w = max(abs(M.dot(M.sub(p, c), x)) for p in bp) + skin_w
    zs = [M.dot(M.sub(p, c), z) for p in bp]
    z_lo, z_hi = min(zs) - skin_w, max(zs) + skin_w
    along_mid = [M.dot(M.sub(p, c), y) for p in pos
                 if abs(M.dot(M.sub(p, c), x)) < 0.35 * half_w and z_lo <= M.dot(M.sub(p, c), z) <= z_hi]
    if along_mid:
        tmin, tmax = min(along_mid), max(along_mid)
    else:
        tmin, tmax = min(ts) - skin_w, max(ts) + skin_w
    bl = tmax - tmin

    body_pts = [pos[v] for v in body_v]
    body_ts = [M.dot(M.sub(p, c), y) for p in body_pts]

    def slab(t0, width=0.04):
        sel = [p for p, tt in zip(bp, ts) if abs(tt - t0) <= width * bl]
        if sel:
            return tuple(sum(p[i] for p in sel) / len(sel) for i in range(3))
        line_p = M.add(c, M.scale(y, t0))
        # Too thin here for the deep core (a mantis's prothorax): take the
        # height from the body's surface, staying on the midline (stray parts
        # on one side would pull it off).
        sel = [p for p, tt in zip(body_pts, body_ts) if abs(tt - t0) <= width * bl]
        if not sel:
            return line_p
        hz = sorted(M.dot(M.sub(p, line_p), z) for p in sel)
        return M.add(line_p, M.scale(z, 0.5 * (hz[0] + hz[-1])))

    def at_end(t_end, t_in):
        p = slab(t_in)                       # centered in the body near that end
        return M.add(p, M.scale(y, t_end - M.dot(M.sub(p, c), y)))

    head_w = at_end(tmin, min(ts))
    tail_w = at_end(tmax, max(ts))
    # The very ends of the core can sit to one side (a whip scorpion's thick
    # pedipalp bases): keep the ends on the body's midline, beside the body
    # points next to them, so the body line does not run across the body.
    for end, f in (("head", 0.125), ("tail", 0.875)):
        p_end = head_w if end == "head" else tail_w
        q = slab(tmin + f * bl)
        off = M.dot(M.sub(q, p_end), x)
        if abs(off) > END_SIDE_BL * bl:
            p_end = M.add(p_end, M.scale(x, off))
        if end == "head":
            head_w = p_end
        else:
            tail_w = p_end
    origin = M.lerp(head_w, tail_w, 0.5)
    frame = {"origin": origin, "x": x, "y": y, "z": z}
    an = Analysis(frame, {}, bl, notes, {})
    to = an.to_creature

    mk = {}

    def put(name, p, conf):
        mk[name] = {"pos": to(p), "confidence": conf, "confirmed": False}

    put("mk_head", head_w, head_conf)
    put("mk_tail", tail_w, head_conf)
    # Seven points along the body (every 1/8): a body line through only three
    # cuts across a curved body (a mantis's prothorax rises to its head).
    for k, f in ((1, 0.25), (2, 0.5), (3, 0.75), (4, 0.125), (5, 0.375), (6, 0.625), (7, 0.875)):
        put(f"mk_spine_{k}", slab(tmin + f * bl), head_conf)
    heights = [M.dot(M.sub(p, c), z) for p in bp]
    top = max(heights) + skin_w
    tips_z = [M.dot(M.sub(g["line"][-1], c), z) for g in legs]
    up_conf = 0.9 if sum(tips_z) / len(tips_z) < 0 else 0.4
    if up_conf < 0.7:
        notes.append("the legs point up: the model may be upside down (try --up y)")
    put("mk_up", M.add(slab(tmin + 0.5 * bl), M.scale(z, top + 0.3 * bl)), up_conf)

    # Body half-width along y, to put each leg's joint inside the body: the
    # leg leaves the surface further out than where it is hinged.
    body_c = [to(p) for p in bp]
    n_bins = 40

    def _bin(yy):
        return min(n_bins - 1, max(0, int((yy / bl + 0.5) * n_bins)))
    bins = [[] for _ in range(n_bins)]
    for q in body_c:
        bins[_bin(q[1])].append(q[0])
    # The body's own midline beside each point: a long body lying curved (a
    # centipede) leaves the straight y axis.
    mids = [sorted(b)[len(b) // 2] if b else None for b in bins]
    width = max((abs(q[0]) for q in body_c), default=0.0)
    if max((abs(m) for m in mids if m is not None), default=0.0) < CURVED_BL * bl or bl < CURVED_LONG * width:
        mids = [0.0] * n_bins            # straight or not long: keep the frame's midline exactly

    def mid_x(yy):
        k = _bin(yy)
        for d in range(n_bins):
            for j in (k - d, k + d):
                if 0 <= j < n_bins and mids[j] is not None:
                    return mids[j]
        return 0.0

    def half_width(yy):
        xs = [abs(x0 - mid_x(yy)) for x0 in bins[_bin(yy)]]
        return (max(xs) + skin_w) if xs else 0.0

    # Legs: side by the root's x, numbered front (most -y) to back.
    # Something long that grows from the midline and stays on it is a horn,
    # a tail or a stinger, not a leg: legs leave the body sideways.
    def place(g):
        line = [to(p) for p in g["line"]]
        exit_, tip = line[0], line[-1]
        lo_i = int(0.15 * len(line))
        hi_i = max(lo_i + 1, int(0.8 * len(line)))
        k_i = max(range(lo_i, hi_i), key=lambda i: line[i][2])
        knee = line[k_i]
        root = _attach(exit_, body_c, skin_w, half_width, mid_x)
        l1, l2 = M.dist(root, knee), M.dist(knee, tip)
        # Where the leg really bends between its joints: real legs arch, and
        # a bone straight from knee to tip cuts across the arch, off the leg.
        ankle = _bend(line[k_i:], 0.3, 0.85, bl)
        hip = _bend(line[:k_i + 1], 0.2, 0.8, bl)
        # A leg folded on itself (a mantis's raptorial leg: coxa down, femur
        # forward, tibia folded back) is not an arch with its knee on top:
        # when two other corners let three straight bones follow the leg far
        # better, use them as knee and ankle.
        fit = _corners(line, root, knee, ankle, bl)
        if fit is not None:
            knee, ankle = fit
            hip = None
            l1, l2 = M.dist(root, knee), M.dist(knee, tip)
        if fit is None and not 0.15 <= l1 / max(l1 + l2, 1e-12) <= 0.7:
            # A leg mostly hidden (under the body, against another leg) shows
            # only its end, so its highest point says little: put the knee
            # 40% of the way out, raised a little, so the leg can bend both ways.
            span = M.dist(root, tip)
            k = M.lerp(root, tip, 0.4)
            knee = (k[0], k[1], k[2] + 0.15 * span)
            ankle = hip = None
        return {"root": root, "knee": knee, "tip": tip, "side": "L" if root[0] > mid_x(root[1]) else "R", "line": line,
                "ankle": ankle, "hip": hip, "held": bool(g.get("held")), "long": bool(g.get("long"))}

    placed, midline = [], 0
    for g in legs:
        line = [to(p) for p in g["line"]]
        # On the midline: within MIDLINE_BL of it and not out past the body's
        # side (a centipede's legs are short next to its long body, but they
        # leave its sides).
        band = min(MIDLINE_BL * bl, MIDLINE_SIDE * max(half_width(q[1]) for q in line))
        if len(legs) - midline > MIN_LEGS and max(abs(q[0] - mid_x(q[1])) for q in line) < band:
            midline += 1
            continue
        placed.append(place(g))
    feelers = [q for q in placed if q["long"] and q["root"][1] < 0]
    placed = [q for q in placed if q not in feelers]
    for q in placed:
        q["trailing"] = q["long"]          # a centipede's last pair, held out behind
    if feelers:
        notes.append(f"{len(feelers)} long part(s) at the head taken as feelers (antennae), not legs")
    midline += tails
    if midline:
        notes.append(f"{midline} long part(s) on the midline skipped (a horn, tail or stinger?)")
    # One side short of legs: legs pressed under the body or against each
    # other in the scan show only a stub. Take the longest stubs on that side
    # (at least SIDE_MIN_FRACTION of the longest leg) until the sides match.
    longest_leg = max(g["length"] for g in legs)
    promoted = 0
    for side in "LR":
        mine = sum(1 for q in placed if q["side"] == side)
        theirs = len(placed) - mine
        stubs = sorted((g for g in shorts if g["length"] >= SIDE_MIN_FRACTION * longest_leg),
                       key=lambda g: -g["length"])
        for g in stubs:
            if mine >= theirs:
                break
            q = place(g)
            if q["side"] == side:
                placed.append(q)
                shorts.remove(g)
                mine += 1
                promoted += 1
    if promoted:
        notes.append(f"{promoted} short part(s) taken as legs to match the other side "
                     f"(legs hidden under the body or against each other?): check them")
    # Front to back; limbs taken out of the body (claws, pedipalps) are the
    # first pair, even when their root sits far out at the elbow.
    sides = {s: sorted([p for p in placed if p["side"] == s], key=lambda p: (not p["held"], p["root"][1]))
             for s in "LR"}
    n_l, n_r = len(sides["L"]), len(sides["R"])
    base = 0.9 if n_l == n_r else 0.5
    if n_l != n_r:
        notes.append(f"{n_l} legs found on the left, {n_r} on the right: check the leg markers")
    for s in "LR":
        other = sides["R" if s == "L" else "L"]
        for k, leg in enumerate(sides[s], start=1):
            conf = base
            if k <= len(other):
                o = other[k - 1]
                mirror = lambda p: (-p[0], p[1], p[2])
                err = max(M.dist(leg["root"], mirror(o["root"])), 0.5 * M.dist(leg["tip"], mirror(o["tip"])))
                if err > 0.25 * bl:
                    conf = min(conf, 0.6)
            knee_lift = leg["knee"][2] - max(leg["root"][2], leg["tip"][2])
            knee_conf = conf if knee_lift > 0.02 * bl else min(conf, 0.6)
            name = f"leg_{s}{k}"
            mk[f"mk_{name}_root"] = {"pos": leg["root"], "confidence": conf, "confirmed": False}
            mk[f"mk_{name}_knee"] = {"pos": leg["knee"], "confidence": knee_conf, "confirmed": False}
            mk[f"mk_{name}_tip"] = {"pos": leg["tip"], "confidence": conf, "confirmed": False}
            if leg.get("held") or leg.get("trailing"):
                mk[f"mk_{name}_held"] = {"pos": leg["tip"], "confidence": conf, "confirmed": False}
            for part in ("ankle", "hip"):
                if leg.get(part) is not None:
                    mk[f"mk_{name}_{part}"] = {"pos": leg[part], "confidence": knee_conf, "confirmed": False}
    # The ground is under the lowest foot: a scanned specimen's feet are not
    # all at one height, and no foot may start below the ground.
    ground = min(p["tip"][2] for p in placed)
    mk["mk_ground"] = {"pos": (0.0, 0.0, ground), "confidence": up_conf, "confirmed": False}
    notes.insert(0, f"legged: {len(placed)} legs found ({n_l} left, {n_r} right)"
                    + (f", {len(shorts)} short appendages skipped (pedipalps, spinnerets...)" if shorts else ""))
    for k, sp in enumerate(_body_splits(mk, [to(pos[v]) for v in body_v], placed, bl), start=1):
        mk[f"mk_body_split_{k}"] = {"pos": sp[0], "confidence": head_conf, "confirmed": False}
        if sp[1]:
            notes.append(sp[1])
    an.markers = mk
    an.debug = {"voxel": grid.h, "depth_max": dmax, "core_depth": t,
                "body_vertices": len(body_v), "legs": len(placed), "short": len(shorts)}
    return an
