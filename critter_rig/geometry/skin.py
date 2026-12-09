"""PREVIEW skinning: distance-based weights from the rig's centerline and fin
segments.

This is not Blender's bone-heat weighting. It exists so the whole pipeline
(markers -> rig -> clips -> glb) can be seen without Blender. Production
weights come from the bpy layer (spec §7.4).
"""

import heapq
import math

from ..core import mathutil as M
from ..core.curves import smoothstep
from . import rig as rigmod

PREVIEW_ONLY = True
N_BINS = 40


class Weights:
    def __init__(self, joints, weights, notes):
        self.joints = joints     # per vertex: 4 joint indices
        self.weights = weights   # per vertex: 4 floats summing to 1
        self.notes = notes


def _segment_param(p, a, b):
    ab = M.sub(b, a)
    ll = M.dot(ab, ab)
    t = 0.0 if ll == 0 else max(0.0, min(1.0, M.dot(M.sub(p, a), ab) / ll))
    return t, M.dist(p, M.add(a, M.scale(ab, t)))


def _fast_projector(line):
    """Project onto a coarser copy of the centerline for speed."""
    step = max(1, len(line) // 120)
    coarse = line[::step]
    if coarse[-1] is not line[-1]:
        coarse.append(line[-1])
    return lambda p: rigmod.project(coarse, p)


def compute(mesh, rig, max_influences=4, min_weight=0.01, smooth_radius_bl=0.04):
    joints = rig.joints
    spine = [i for i, j in enumerate(joints) if j.chain == "spine"]
    n = len(spine)
    # Body bones evenly spaced (the usual) or at segment joints (§6.5).
    su = [joints[i].u for i in spine]
    even = all(abs(u - k / n) < 1e-9 for k, u in enumerate(su))
    spine_bounds = su + [1.0]

    def body(w, s, total):
        if even:
            _hat(w, spine, s, total)
        else:
            _hat_at(w, spine, spine_bounds, s, total)
    proj = _fast_projector(rig.centerline)

    # Generic shapes' limbs (a tentacle, a leaf) are skinned like legs: each
    # weights only its own vertices, found by walking the surface from its tip.
    legs = dict(getattr(rig, "legs", {}) or {})
    legs.update(getattr(rig, "limbs", {}) or {})
    fins, leg_idx = {}, {}
    for i, j in enumerate(joints):
        if j.chain in legs:
            leg_idx.setdefault(j.chain, []).append(i)
        elif j.chain not in ("root", "spine") and j.chain not in (getattr(rig, "fingers", None) or {}):
            fins.setdefault(j.chain, []).append(i)
    fin_segments = {}
    for chain, idx in fins.items():
        fin_segments[chain] = (joints[idx[0]].pos, _fin_tip(rig, chain, idx, joints))
    leg_paths = {c: _leg_path(rig, c, idx) for c, idx in leg_idx.items()}
    bl = rig.body_length

    # Pass 1: where along the body each vertex sits, and how far out. Each
    # vertex also gets its nearest leg (legs only ever weight their own
    # vertices, spec-v0.2-legs §6.2).
    sp = [proj(p) for p in mesh.positions]
    near_leg = [_nearest_leg(p, leg_paths) for p in mesh.positions] if leg_paths \
        else [None] * len(mesh.positions)
    if leg_paths:
        # Which leg a vertex is on, and how far along it, by walking the
        # surface from each foot: curved legs (crabs) wander far from their
        # straight bones, and the straight-line distance then hands half a
        # leg to the body. Falls back to the bones where the walk finds nothing.
        surf, walked = _surface_legs(mesh, leg_paths, bl)
        if surf is not None:
            near_leg = [(s_[0], s_[1], 0.0) if s_ is not None else
                        (nl if nl is not None and nl[0] not in walked else None)
                        for s_, nl in zip(surf, near_leg)]
    bins = [[] for _ in range(N_BINS)]
    for (s, d), nl in zip(sp, near_leg):
        if nl is not None and nl[1] > 0.15 and nl[2] < 0.5 * d:
            continue          # a leg vertex: keep it out of the body's thickness
        bins[min(N_BINS - 1, int(s * N_BINS))].append(d)
    radius = []
    for b in bins:
        b.sort()
        radius.append(b[len(b) // 2] if b else 0.0)
    for k in range(N_BINS):
        if radius[k] == 0.0:
            radius[k] = max(radius) * 0.2

    # A person's lower legs and feet (below the knees) belong to the legs.
    humanoid_feet = None
    if getattr(rig, "humanoid", False):
        humanoid_feet = {c: v["knee"][2] for c, v in rig.legs.items() if not v.get("raised")}
    # Pass 2: raw weights per vertex.
    raw = []
    fin_counts = {c: 0 for c in fins}
    leg_counts = {c: 0 for c in leg_paths}
    for p, (s, d), nl in zip(mesh.positions, sp, near_leg):
        r_body = radius[min(N_BINS - 1, int(s * N_BINS))]
        w = {}
        # How far outside the body surface (0 inside .. 1 clearly outside).
        # Every factor is continuous in the vertex position, so weights never
        # jump between neighbouring vertices (no tearing where fins meet body).
        outside = smoothstep(1.0 * r_body, 1.3 * r_body + 0.004 * bl, d)
        if nl is not None:
            # Legs: weight grows with the distance along the leg from its root
            # (0 at the root, full after 12% of the leg). Body shape is not
            # used: a flat, wide body would look "outside" itself and pull
            # neighbouring legs onto its surface. The reach is wide enough for
            # thick, curved real legs around their straight bones.
            chain, v, dl = nl
            near = 1.0 - smoothstep(0.15 * bl, 0.3 * bl, dl)
            if humanoid_feet is not None and chain in humanoid_feet:
                # a person's heel is behind the line to the toes: anything
                # below the knee belongs to the leg, however far off it
                if p[2] <= humanoid_feet[chain]:
                    near = 1.0
            wl = near * smoothstep(0.0, 0.12, v)
            # A side leg fades out at the midline: the left hind leg must not
            # move the right half of the back (a stocky body: the surface walk
            # from both feet meets on the spine, and the two legs would flip
            # between neighbouring vertices there).
            rx = leg_paths[chain][0][-1][0]      # the foot says which side
            if abs(rx) > MIDLINE_FADE * bl and _near_body(p, leg_paths[chain][0]):
                wl *= smoothstep(0.0, MIDLINE_FADE * bl, p[0] if rx > 0 else -p[0])
            if wl > 0.0:
                if wl > 0.5:
                    leg_counts[chain] += 1
                _hat_at(w, leg_idx[chain], leg_paths[chain][1], v, wl)
                body(w, s, 1.0 - wl)
                raw.append(w)
                continue
        best = None
        if fin_segments and outside > 0.0:
            for chain, (a, b) in fin_segments.items():
                t, df = _segment_param(p, a, b)
                length = M.dist(a, b)
                near = 1.0 - smoothstep(0.6 * length, 0.9 * length + 0.02 * bl, df)
                wf = outside * near * smoothstep(0.0, 0.35, t)
                if wf > 0.0 and (best is None or wf > best[1]):
                    best = (chain, wf, t)
        if best is not None:
            chain, wf, t = best
            if wf > 0.5:
                fin_counts[chain] += 1
            _hat(w, fins[chain], t, wf)
            body(w, s, 1.0 - wf)
        else:
            body(w, s, 1.0)
        raw.append(w)

    # Pass 3: smooth along the surface where weights change abruptly (fin
    # roots, tail fin), so neighbouring vertices never flip between bones.
    raw, smoothed = _smooth(raw, mesh, bl, smooth_radius_bl)
    if leg_idx:
        leg_of = {i: c for c, idx in leg_idx.items() for i in idx}
        raw = [_one_leg(w, leg_of) for w in raw]
        # Smoothing spreads a leg's weight back over the midline: fade again.
        side_x = {c: leg_paths[c][0][-1][0] for c in leg_paths}
        faded = []
        for p, w in zip(mesh.positions, raw):
            out = {}
            for j, x in w.items():
                c = leg_of.get(j)
                if c is not None and abs(side_x[c]) > MIDLINE_FADE * bl and _near_body(p, leg_paths[c][0]):
                    x *= smoothstep(0.0, MIDLINE_FADE * bl, p[0] if side_x[c] > 0 else -p[0])
                out[j] = x
            total = sum(out.values()) or 1.0
            faded.append({j: x / total for j, x in out.items()})
        raw = faded
    if getattr(rig, "fingers", None):
        raw = _finger_weights(raw, mesh, rig)
    out_j, out_w = [], []
    for w in raw:
        js, ws = _top(w, max_influences, min_weight)
        out_j.append(js)
        out_w.append(ws)
    notes = ["preview skinning (distance based, not Blender bone heat)",
             f"weights smoothed along the surface at {smoothed} vertices"]
    notes += [f"{c}: {k} vertices" for c, k in sorted(fin_counts.items())]
    notes += [f"{c}: {k} vertices" for c, k in sorted(leg_counts.items())]
    return Weights(out_j, out_w, notes)


def weld(positions, body_length):
    """Map vertices at the same position (UV or normal seams) to one id."""
    q = 1e-5 * (body_length or 1.0)
    ids, seen = [], {}
    for p in positions:
        key = (round(p[0] / q), round(p[1] / q), round(p[2] / q))
        ids.append(seen.setdefault(key, len(seen)))
    return ids, len(seen)


def edges(mesh, ids):
    """Unique edges between welded vertex ids."""
    out = set()
    for tri in mesh.triangles:
        a, b, c = (ids[i] for i in tri)
        for x, y in ((a, b), (b, c), (c, a)):
            if x != y:
                out.add((x, y) if x < y else (y, x))
    return out


def _smooth(raw, mesh, bl, radius_bl):
    """Diffuse weights over the mesh graph near abrupt changes.

    Only vertices within reach of an edge whose weights differ by more than
    0.25 move; the rest of the body keeps its tent weights. The number of
    passes follows the mesh density so the blend spans about radius_bl.
    """
    if radius_bl <= 0 or not mesh.triangles:
        return raw, 0
    ids, n = weld(mesh.positions, bl)
    pos = [None] * n
    merged = [dict() for _ in range(n)]
    count = [0] * n
    for v, i in enumerate(ids):
        pos[i] = mesh.positions[v]
        count[i] += 1
        for k, x in raw[v].items():
            merged[i][k] = merged[i].get(k, 0.0) + x
    for i in range(n):
        if count[i] > 1:
            merged[i] = {k: x / count[i] for k, x in merged[i].items()}
    es = edges(mesh, ids)
    nbr = [[] for _ in range(n)]
    lengths = []
    for a, b in es:
        nbr[a].append(b)
        nbr[b].append(a)
        lengths.append(M.dist(pos[a], pos[b]))
    lengths.sort()
    e = lengths[len(lengths) // 2] or 1e-9
    passes = int(min(60, max(2, math.ceil(2.0 * (radius_bl * bl / e) ** 2))))

    def jump(a, b):
        wa, wb = merged[a], merged[b]
        return max(abs(wa.get(k, 0.0) - wb.get(k, 0.0)) for k in set(wa) | set(wb))

    active = {x for a, b in es if jump(a, b) > 0.25 for x in (a, b)}
    ring_of = {x: 0 for x in active}
    ring = set(active)
    for r in range(1, passes + 1):      # grow by as many rings as passes
        ring = {y for x in ring for y in nbr[x]} - active
        active |= ring
        for x in ring:
            ring_of[x] = r
    active = sorted(active)
    orig = {i: dict(merged[i]) for i in active}
    for _ in range(passes):
        new = {}
        for i in active:
            ns = nbr[i]
            if not ns:
                continue
            acc = {}
            for j in ns:
                for k, x in merged[j].items():
                    acc[k] = acc.get(k, 0.0) + x
            inv = 0.5 / len(ns)
            w = {k: 0.5 * x for k, x in merged[i].items()}
            for k, x in acc.items():
                w[k] = w.get(k, 0.0) + x * inv
            new[i] = w
        for i, w in new.items():
            merged[i] = w
    # Taper the smoothing out towards the edge of the zone, so its rim does
    # not leave a new step against the untouched vertices next to it.
    for i in active:
        keep = ring_of[i] / (passes + 1)
        if keep > 0.0:
            a, b = orig[i], merged[i]
            merged[i] = {k: keep * a.get(k, 0.0) + (1.0 - keep) * b.get(k, 0.0) for k in set(a) | set(b)}
    return [merged[i] for i in ids], len(active)


MIN_STEP = 0.1     # weight steps smaller than this do not show as a crease


LEG_REF = 0.25   # BL: legs shorter than this are judged at this scale (gradient)


def gradient(mesh, weights, body_length, rig=None):
    """Steepest weight change along any edge, per body length, and where.
    1/value is the shortest distance (in BL) over which a bone's influence
    goes from 0 to 1."""
    ids, _ = weld(mesh.positions, body_length)
    first = {}
    for v, i in enumerate(ids):
        first.setdefault(i, v)
    chain_of = None
    if rig is not None:
        chain_of = [j.chain for j in rig.joints]

    def leg_of(w):
        if chain_of is None:
            return None
        k = max(w, key=w.get)
        c = chain_of[k]
        return c if c.startswith(("leg_", "limb_")) else None

    worst, where = 0.0, None
    for a, b in edges(mesh, ids):
        va, vb = first[a], first[b]
        length = M.dist(mesh.positions[va], mesh.positions[vb]) / (body_length or 1.0)
        if length <= 0:
            continue
        wa = dict(zip(weights.joints[va], weights.weights[va]))
        wb = dict(zip(weights.joints[vb], weights.weights[vb]))
        la, lb = leg_of(wa), leg_of(wb)
        if la and lb and la != lb:
            continue          # two legs (limbs) touching in the model: they move apart, a seam is right
        j = max(abs(wa.get(k, 0.0) - wb.get(k, 0.0)) for k in set(wa) | set(wb))
        if j < MIN_STEP:
            continue          # too small to show, however short the edge
        g = j / length
        # Where a tiny leg (a centipede's, a twentieth of the body) meets the
        # body the blend spans a share of that leg: judge it at LEG_REF scale.
        if chain_of is not None and getattr(rig, "legs", None):
            near = {chain_of[k] for w in (wa, wb) for k, x in w.items() if x >= MIN_STEP}
            spans = []
            for leg in near:
                if leg in rig.legs:
                    v = rig.legs[leg]
                    spans.append((M.dist(v["root"], v["knee"]) + M.dist(v["knee"], v["tip"])) / (body_length or 1.0))
                elif leg in (getattr(rig, "fingers", None) or {}):
                    a, b, c = rig.fingers[leg]["points"]
                    spans.append((M.dist(a, b) + M.dist(b, c)) / (body_length or 1.0))
            if spans:
                g /= max(1.0, LEG_REF / max(min(spans), 1e-9))
        if g > worst:
            worst, where = g, va
    return worst, where


def _fin_tip(rig, chain, idx, joints):
    """Tip of a fin chain: the last bone's end. Joints only store heads, so
    extend the last bone by the per-bone length."""
    seg = rig.skeleton.lengths.get(chain, 0.0) * rig.body_length / len(idx)
    last = joints[idx[-1]]
    return M.add(last.pos, M.scale(M.mat3_column(last.rot, 1), seg))


def _leg_path(rig, chain, idx):
    """(points, bone start fractions + [1.0]) for a leg: every bone head, then
    the tip; fractions are by length along the leg."""
    info = rig.legs.get(chain) or getattr(rig, "limbs", {})[chain]
    pts = [rig.joints[i].pos for i in idx] + [info["tip"]]
    seg = [M.dist(a, b) for a, b in zip(pts, pts[1:])]
    total = sum(seg) or 1.0
    starts, acc = [], 0.0
    for L in seg:
        starts.append(acc / total)
        acc += L
    return pts, starts + [1.0], seg, total


MIDLINE_FADE = 0.03  # side legs fade to nothing over this distance (BL) before the midline


FINGER_RADIUS = 0.14   # a finger's skin is within this share of its length of its line


def _finger_weights(raw, mesh, rig):
    """Vertices along a finger move with its two bones (spec-humanoid): the
    nearest finger line within FINGER_RADIUS of its length (fading out to
    1.5 times that), past its root; the rest of the weight stays where it
    was (the hand)."""
    names = {j.name: i for i, j in enumerate(rig.joints)}
    lines = []
    for chain, f in rig.fingers.items():
        a, b, c = f["points"]
        la, lb = M.dist(a, b), M.dist(b, c)
        if la + lb <= 1e-9:
            continue
        arm = {i for i, j in enumerate(rig.joints) if j.chain == f["arm"]}
        lines.append((a, b, c, la, lb, names[f"{chain}_00"], names[f"{chain}_01"], arm))
    out = []
    for p, w in zip(mesh.positions, raw):
        best = None
        for a, b, c, la, lb, j0, j1, arm in lines:
            if not any(j in arm for j in w):
                continue        # only skin that the arm moves can belong to its fingers
            t1, d1 = _segment_param(p, a, b)
            t2, d2 = _segment_param(p, b, c)
            if d1 <= d2:
                t, d = t1 * la / (la + lb), d1
            else:
                t, d = (la + t2 * lb) / (la + lb), d2
            r = FINGER_RADIUS * (la + lb)
            wf = (1.0 - smoothstep(0.8 * r, 1.8 * r, d)) * smoothstep(0.0, 0.25, t)
            if wf > 0.0 and (best is None or wf > best[0]):
                best = (wf, t, la / (la + lb), j0, j1)
        if best is None:
            out.append(w)
            continue
        wf, t, mid, j0, j1 = best
        # the middle joint blends over a little of each bone
        k1 = smoothstep(mid - 0.12, mid + 0.12, t)
        nw = {j: x * (1.0 - wf) for j, x in w.items()}
        nw[j0] = nw.get(j0, 0.0) + wf * (1.0 - k1)
        nw[j1] = nw.get(j1, 0.0) + wf * k1
        out.append(nw)
    return out


def _near_body(p, path):
    """Is p in the upper half of the leg (root to foot heights)? The midline
    fade is for the body the legs hang from; a person's feet, standing
    close together, reach the midline far below it."""
    top, low = path[0][2], path[-1][2]
    return p[2] >= low + 0.5 * (top - low)
SURFACE_REACH = 1.3   # the walk from a foot goes this far past the leg's root
WALK_MAX_RATIO = 1.8  # foot-to-root walk longer than this x the bones: not a clean leg


def _surface_legs(mesh, leg_paths, bl):
    """Per vertex: (leg chain, fraction along the leg from its root) or None,
    found by walking the mesh surface (Dijkstra over edges) from each foot.
    The fraction is 1 - d / D, where d is the walk from the foot and D the
    walk from the foot to the leg's root; a vertex goes to the leg it is
    relatively closest to. Past the root (fraction < 0) is body.
    Also returns the legs that were walked; (None, set()) when the mesh has
    no usable triangles."""
    if not getattr(mesh, "triangles", None):
        return None, set()
    ids, n = weld(mesh.positions, bl)
    pos = [None] * n
    for i, k in enumerate(ids):
        if pos[k] is None:
            pos[k] = mesh.positions[i]
    adj = [[] for _ in range(n)]
    for a, b in edges(mesh, ids):
        d = M.dist(pos[a], pos[b])
        adj[a].append((b, d))
        adj[b].append((a, d))

    def nearest(p):
        return min(range(n), key=lambda k: M.dist(pos[k], p))

    best = [None] * n            # (relative distance, chain)
    walked = set()
    for chain, (pts, _, _, total) in sorted(leg_paths.items()):
        src, root = nearest(pts[-1]), nearest(pts[0])
        dist = {src: 0.0}
        heap = [(0.0, src)]
        limit = math.inf
        reach_root = None
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist.get(u, math.inf) or d > limit:
                continue
            if u == root and reach_root is None:
                reach_root = d
                limit = SURFACE_REACH * d
            for v, e in adj[u]:
                nd = d + e
                if nd < dist.get(v, math.inf):
                    dist[v] = nd
                    heapq.heappush(heap, (nd, v))
        if not reach_root or reach_root > WALK_MAX_RATIO * total:
            # Foot and root not connected, or the surface between them is far
            # longer than the leg (a claw or a fused part taken for a leg):
            # use the bones for this one.
            continue
        walked.add(chain)
        for k, d in dist.items():
            if d <= limit:
                g = d / reach_root
                if best[k] is None or g < best[k][0]:
                    best[k] = (g, chain)
    out = []
    for k in ids:
        b = best[k]
        out.append(None if b is None else (b[1], 1.0 - b[0]))
    return out, walked


def _nearest_leg(p, leg_paths):
    """(chain, fraction along the leg, distance) of the closest leg."""
    best = None
    for chain, (pts, _, seg, total) in leg_paths.items():
        acc = 0.0
        for k, (a, b) in enumerate(zip(pts, pts[1:])):
            t, d = _segment_param(p, a, b)
            if best is None or d < best[2]:
                best = (chain, (acc + t * seg[k]) / total, d)
            acc += seg[k]
    return best


def _one_leg(w, leg_of):
    """Keep only the leg with the most weight on this vertex (smoothing along
    the body can mix two neighbouring legs near their roots)."""
    per = {}
    for j, x in w.items():
        if j in leg_of:
            per[leg_of[j]] = per.get(leg_of[j], 0.0) + x
    if len(per) < 2:
        return w
    keep = max(per, key=lambda c: (per[c], c))
    out = {j: x for j, x in w.items() if j not in leg_of or leg_of[j] == keep}
    total = sum(out.values()) or 1.0
    return {j: x / total for j, x in out.items()}


def _hat_at(w, idx, bounds, v, total):
    """Like _hat, for a chain whose bones have different lengths: tents centered
    on each bone's middle, using the bone bounds (fractions, ending in 1.0)."""
    mids = [(a + b) / 2 for a, b in zip(bounds, bounds[1:])]
    if v <= mids[0]:
        w[idx[0]] = w.get(idx[0], 0.0) + total
        return
    if v >= mids[-1]:
        w[idx[-1]] = w.get(idx[-1], 0.0) + total
        return
    for k in range(len(mids) - 1):
        if mids[k] <= v <= mids[k + 1]:
            f = (v - mids[k]) / (mids[k + 1] - mids[k])
            w[idx[k]] = w.get(idx[k], 0.0) + total * (1 - f)
            w[idx[k + 1]] = w.get(idx[k + 1], 0.0) + total * f
            return


def _hat(w, idx, s, total):
    """Spread `total` over a chain with tent functions centered on bone mids."""
    n = len(idx)
    x = s * n - 0.5
    b = int(math.floor(x))
    f = x - b
    if b < 0:
        w[idx[0]] = w.get(idx[0], 0.0) + total
    elif b >= n - 1:
        w[idx[-1]] = w.get(idx[-1], 0.0) + total
    else:
        w[idx[b]] = w.get(idx[b], 0.0) + total * (1 - f)
        w[idx[b + 1]] = w.get(idx[b + 1], 0.0) + total * f


def _top(w, k, min_weight):
    items = sorted(w.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
    items = [(j, v) for j, v in items if v >= min_weight] or items[:1]
    total = sum(v for _, v in items)
    items = [(j, v / total) for j, v in items]
    while len(items) < 4:
        items.append((0, 0.0))
    return [j for j, _ in items], [v for _, v in items]
