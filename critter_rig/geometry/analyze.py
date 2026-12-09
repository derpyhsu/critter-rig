"""Analyze a model and place markers with confidences (spec §7.1, §7.2).

Works on area-weighted surface samples, so vertex density does not bias it.
Steps: up axis (trusted from the file) -> body axis (PCA across the plane
perpendicular to up) -> slices -> body vs tail-fin slices -> head end ->
centerline -> side fins -> up confidence from symmetry and cross-section.

Everything returned is in creature space (head -Y, up +Z, left +X), plus the
frame that maps the input model into it.
"""

import bisect
import math
import random

from ..core import mathutil as M
from .mesh import triangle_area

N_SAMPLES = 12000
N_SLICES = 48
FIN_RHO = 1.35          # outside this many local radii = fin candidate
FIN_MIN_SAMPLES = 15


class Analysis:
    def __init__(self, frame, markers, body_length, notes, debug):
        self.frame = frame              # {"origin", "x", "y", "z"} in input coordinates
        self.markers = markers          # name -> {"pos", "confidence", "confirmed"}
        self.body_length = body_length
        self.notes = notes
        self.debug = debug

    def to_creature(self, p):
        d = M.sub(p, self.frame["origin"])
        return (M.dot(d, self.frame["x"]), M.dot(d, self.frame["y"]), M.dot(d, self.frame["z"]))

    def rotation(self):
        return (tuple(self.frame["x"]), tuple(self.frame["y"]), tuple(self.frame["z"]))

    def creature_json(self, name):
        return {
            "name": name,
            "body_length": round(self.body_length, 6),
            "frame": {k: [round(c, 6) for c in v] for k, v in self.frame.items()},
            "markers": {k: {"pos": [round(c, 6) for c in m["pos"]],
                            "confidence": round(m["confidence"], 3),
                            "confirmed": m.get("confirmed", False)}
                        for k, m in sorted(self.markers.items())},
            "notes": self.notes,
        }


# --- sampling -------------------------------------------------------------------

def sample_surface(mesh, n=N_SAMPLES, seed=0):
    rng = random.Random(f"critter-rig:sample:{seed}")
    pos = mesh.positions
    acc, total = [], 0.0
    tris = []
    for t in mesh.triangles:
        a = triangle_area(pos[t[0]], pos[t[1]], pos[t[2]])
        if a > 0:
            total += a
            acc.append(total)
            tris.append(t)
    if not tris:
        raise ValueError("mesh has no area")
    out = []
    for _ in range(n):
        k = bisect.bisect_left(acc, rng.random() * total)
        a, b, c = (pos[i] for i in tris[min(k, len(tris) - 1)])
        r1, r2 = rng.random(), rng.random()
        if r1 + r2 > 1:
            r1, r2 = 1 - r1, 1 - r2
        out.append(M.add(a, M.add(M.scale(M.sub(b, a), r1), M.scale(M.sub(c, a), r2))))
    return out


def edge_points(mesh, step):
    """Points along every triangle edge, at most `step` apart. Area sampling
    leaves long thin (sliver) triangles almost bare, and the voxel shell then
    has gaps the outside leaks through: low-poly game models have many."""
    pos = mesh.positions
    seen, out = set(), []
    for t in mesh.triangles:
        for u, v in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            e = (u, v) if u < v else (v, u)
            if e in seen:
                continue
            seen.add(e)
            a, b = pos[u], pos[v]
            n = max(1, int(M.norm(M.sub(b, a)) / step) + 1)
            for i in range(n + 1):
                out.append(M.add(a, M.scale(M.sub(b, a), i / n)))
    return out


def _pct(vals, q):
    if not vals:
        return 0.0
    s = sorted(vals)
    return s[min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))]


def _median(vals):
    return _pct(vals, 0.5)


def _principal_2d(points):
    sxx = sum(p[0] * p[0] for p in points) / len(points)
    syy = sum(p[1] * p[1] for p in points) / len(points)
    sxy = sum(p[0] * p[1] for p in points) / len(points)
    tr, det = sxx + syy, sxx * syy - sxy * sxy
    l1 = tr / 2 + math.sqrt(max(0.0, tr * tr / 4 - det))
    l2 = tr - l1
    if abs(sxy) > 1e-12:
        v = (l1 - syy, sxy)
    else:
        v = (1.0, 0.0) if sxx >= syy else (0.0, 1.0)
    n = math.hypot(*v)
    return (v[0] / n, v[1] / n), l1, l2


# --- main -----------------------------------------------------------------------

def analyze(mesh, up=(0.0, 0.0, 1.0)):
    notes = []
    U = M.normalize(up)
    pts = sample_surface(mesh)
    c = tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))

    # Body axis: PCA in the plane perpendicular to up.
    e1 = M.normalize(M.cross(U, (1.0, 0.0, 0.0)) if abs(U[0]) < 0.9 else M.cross(U, (0.0, 1.0, 0.0)))
    e2 = M.cross(U, e1)
    flat = [(M.dot(M.sub(p, c), e1), M.dot(M.sub(p, c), e2)) for p in pts]
    (a1, a2), l1, l2 = _principal_2d(flat)
    A = M.normalize(M.add(M.scale(e1, a1), M.scale(e2, a2)))
    if l2 > 0.6 * l1:
        notes.append("body axis is weak: the model is nearly as wide as it is long")
    L = M.cross(U, A)

    coords = [(M.dot(M.sub(p, c), A), M.dot(M.sub(p, c), L), M.dot(M.sub(p, c), U)) for p in pts]
    tmin = min(q[0] for q in coords)
    tmax = max(q[0] for q in coords)
    span = tmax - tmin
    bins = [[] for _ in range(N_SLICES)]
    for i, q in enumerate(coords):
        k = min(N_SLICES - 1, int((q[0] - tmin) / span * N_SLICES))
        bins[k].append(i)

    slices = []
    for k, idx in enumerate(bins):
        if not idx:
            slices.append(None)
            continue
        cw, ch, aw, ah = _fit_section(coords, idx)
        ws = [coords[i][1] for i in idx]
        hs = [coords[i][2] for i in idx]
        slices.append({"k": k, "t": tmin + (k + 0.5) * span / N_SLICES, "cw": cw, "ch": ch,
                       "width": 2 * aw, "height": 2 * ah, "idx": idx,
                       # Raw spread of every point: a forked tail fin has an
                       # empty middle, which the ellipse fit would collapse.
                       "raw_w": _pct(ws, 0.95) - _pct(ws, 0.05),
                       "raw_h": _pct(hs, 0.95) - _pct(hs, 0.05)})

    max_w = max(s["width"] for s in slices if s)
    max_h = max(s["height"] for s in slices if s)

    def fin_like(s):
        """A thin, tall plate: a tail fin seen in cross-section."""
        return s is not None and s["raw_h"] > 3.0 * s["raw_w"] and s["raw_h"] > 0.08 * max_h \
            and s["raw_w"] < 0.2 * max_w

    present = [k for k in range(N_SLICES) if slices[k]]
    lo, hi = present[0], present[-1]
    b0 = lo
    while b0 <= hi and fin_like(slices[b0]):
        b0 += 1
    b1 = hi
    while b1 >= b0 and fin_like(slices[b1]):
        b1 -= 1
    caudal_lo = b0 > lo
    caudal_hi = b1 < hi

    # Head end.
    body_bins = [k for k in range(b0, b1 + 1) if slices[k]]
    _smooth_sections(slices, body_bins)
    n_end = max(2, int(0.15 * len(body_bins)))

    def thickness(ks):
        return sum(slices[k]["width"] * slices[k]["height"] for k in ks) / len(ks)

    th_lo = thickness(body_bins[:n_end])
    th_hi = thickness(body_bins[-n_end:])
    if caudal_lo != caudal_hi:
        head_hi = caudal_lo
        head_conf = 0.9
    else:
        ratio = max(th_lo, th_hi) / max(min(th_lo, th_hi), 1e-12)
        head_hi = th_hi > th_lo
        head_conf = min(0.88, 0.5 + 0.35 * math.log(ratio))
        if caudal_lo and caudal_hi:
            notes.append("tail-fin-like shapes at both ends; head end is a guess")
            head_conf = min(head_conf, 0.5)
    F = A if head_hi else M.scale(A, -1.0)   # forward (toward the head)

    # Ordered head -> tail in slice space.
    order = body_bins[::-1] if head_hi else body_bins
    s_head, s_tail = slices[order[0]], slices[order[-1]]

    def to_input(t, w, h):
        return M.add(c, M.add(M.scale(A, t), M.add(M.scale(L, w), M.scale(U, h))))

    head_pts = [coords[i][0] for i in s_head["idx"]]
    t_head = max(head_pts) if head_hi else min(head_pts)
    p_head = to_input(t_head, s_head["cw"], s_head["ch"])
    has_caudal = caudal_hi if not head_hi else caudal_lo
    if has_caudal:
        edge_k = order[-1] + (1 if not head_hi else 0)
        t_tail = tmin + edge_k * span / N_SLICES
        fin_ks = range(b1 + 1, hi + 1) if not head_hi else range(lo, b0)
        fin_idx = [i for k in fin_ks if slices[k] for i in slices[k]["idx"]]
        t_far = (max if not head_hi else min)(coords[i][0] for i in fin_idx)
        far_idx = [i for i in fin_idx if abs(coords[i][0] - t_far) < 0.25 * span / N_SLICES * 4]
        p_tail_fin = to_input(t_far, sum(coords[i][1] for i in far_idx) / len(far_idx),
                              sum(coords[i][2] for i in far_idx) / len(far_idx))
    else:
        tail_pts = [coords[i][0] for i in s_tail["idx"]]
        t_tail = min(tail_pts) if head_hi else max(tail_pts)
    p_tail = to_input(t_tail, s_tail["cw"], s_tail["ch"])

    # Centerline through smoothed slice centers, head -> tail.
    inner = _smooth_order(order, slices)
    sw = _moving_average([slices[k]["cw"] for k in inner], 5)
    sh = _moving_average([slices[k]["ch"] for k in inner], 5)
    line = [p_head] + [to_input(slices[k]["t"], w_, h_) for k, w_, h_ in zip(inner, sw, sh)] + [p_tail]
    acc = [0.0]
    for a_, b_ in zip(line, line[1:]):
        acc.append(acc[-1] + M.dist(a_, b_))

    def at_frac(f):
        target = f * acc[-1]
        for i in range(1, len(acc)):
            if acc[i] >= target:
                t = (target - acc[i - 1]) / max(acc[i] - acc[i - 1], 1e-12)
                return M.lerp(line[i - 1], line[i], t)
        return line[-1]

    far_t = abs((t_far if has_caudal else t_tail) - t_head)
    body_length = acc[-1] + (M.dist(p_tail, p_tail_fin) if has_caudal else 0.0)
    bl = body_length

    # Creature frame: Y = backward, Z = up, X = left = Y x Z.
    Y = M.scale(F, -1.0)
    X = M.cross(Y, U)
    mid_t = t_head - (far_t / 2.0) * (1 if head_hi else -1)
    origin = to_input(mid_t, 0.0, 0.0)
    frame = {"origin": origin, "x": X, "y": Y, "z": U}

    markers = {}

    def put(name, p_input, conf):
        d = M.sub(p_input, origin)
        markers[name] = {"pos": (M.dot(d, X), M.dot(d, Y), M.dot(d, U)), "confidence": conf,
                         "confirmed": False}

    straight = _straightness(line)
    spine_conf = 0.9 if straight > 0.6 else 0.7
    put("mk_head", p_head, head_conf)
    put("mk_tail", p_tail, head_conf)
    for i, f in ((1, 0.25), (2, 0.5), (3, 0.75)):
        put(f"mk_spine_{i}", at_frac(f), spine_conf)
    if has_caudal:
        put("mk_tail_fin_tip", p_tail_fin, 0.9)

    # Side, top and bottom fins.
    left_sign = 1.0 if M.dot(L, X) > 0 else -1.0
    fins, fin_debug = _find_fins(coords, slices, body_bins, left_sign, bl)
    for chain, info in fins.items():
        put(f"mk_{chain}_root", to_input(*info["root"]), info["confidence"])
        put(f"mk_{chain}_tip", to_input(*info["tip"]), info["confidence"])
    # Pectoral fins sit in the front half; one far back hints the head guess is off.
    for chain in ("fin_L", "fin_R"):
        if chain in fins:
            y = markers[f"mk_{chain}_root"]["pos"][1]
            if y > 0.1 * bl:
                notes.append(f"{chain} found in the back half: check the head end")
                for k in ("mk_head", "mk_tail"):
                    markers[k]["confidence"] = min(markers[k]["confidence"], 0.55)

    # Up: trust the file's up axis, score how well the shape agrees.
    up_conf, up_debug = _up_confidence(coords, slices, body_bins, bl, "fin_D" in fins,
                                       "fin_V" in fins)
    mid = at_frac(0.5)
    s_mid = slices[order[len(order) // 2]]
    put("mk_up", M.add(mid, M.scale(U, s_mid["height"] / 2 + 0.08 * bl)), up_conf)
    if up_conf < 0.7:
        notes.append("up direction is uncertain: the shape is nearly the same upside down")

    debug = {"caudal": has_caudal, "head_thickness": [th_lo, th_hi], "straightness": straight,
             "fins": fin_debug, "up": up_debug}
    return Analysis(frame, markers, body_length, notes, debug)


def _smooth_sections(slices, body_bins, n=5):
    """Running median of each slice's fit over its body neighbours. The body
    changes smoothly along its length; a fin only covers a few slices."""
    h = n // 2
    for key in ("cw", "ch", "width", "height"):
        vals = [slices[k][key] for k in body_bins]
        for j, k in enumerate(body_bins):
            win = sorted(vals[max(0, j - h): j + h + 1])
            slices[k][key + "_s"] = win[len(win) // 2]


def _section_at(slices, body_bins, t):
    """Smoothed cross-section interpolated at position t along the axis."""
    ts = [slices[k]["t"] for k in body_bins]
    if t <= ts[0]:
        k = body_bins[0]
        return slices[k]["cw_s"], slices[k]["ch_s"], slices[k]["width_s"] / 2, slices[k]["height_s"] / 2
    if t >= ts[-1]:
        k = body_bins[-1]
        return slices[k]["cw_s"], slices[k]["ch_s"], slices[k]["width_s"] / 2, slices[k]["height_s"] / 2
    j = bisect.bisect_left(ts, t)
    a, b = slices[body_bins[j - 1]], slices[body_bins[j]]
    f = (t - a["t"]) / (b["t"] - a["t"])
    return tuple(a[key] + (b[key] - a[key]) * f for key in ("cw_s", "ch_s")) +         tuple((a[key] + (b[key] - a[key]) * f) / 2 for key in ("width_s", "height_s"))


def _fit_section(coords, idx, iterations=4):
    """Body cross-section as an axis-aligned ellipse (center, half extents).

    Start from medians and the 5-95% spread of every point, then repeatedly
    drop points outside the ellipse (fins) and refit from the 2-98% spread of
    what is left. Fins are a minority of a slice, so they fall away.
    """
    ws = [coords[i][1] for i in idx]
    hs = [coords[i][2] for i in idx]
    cw, ch = _median(ws), _median(hs)
    aw = max((_pct(ws, 0.95) - _pct(ws, 0.05)) / 2, 1e-9)
    ah = max((_pct(hs, 0.95) - _pct(hs, 0.05)) / 2, 1e-9)
    for _ in range(iterations):
        keep = [i for i in idx
                if ((coords[i][1] - cw) / aw) ** 2 + ((coords[i][2] - ch) / ah) ** 2 <= 1.25 ** 2]
        if len(keep) < 8:
            break
        kw = [coords[i][1] for i in keep]
        kh = [coords[i][2] for i in keep]
        lo_w, hi_w = _pct(kw, 0.05), _pct(kw, 0.95)
        lo_h, hi_h = _pct(kh, 0.05), _pct(kh, 0.95)
        cw, ch = (lo_w + hi_w) / 2, (lo_h + hi_h) / 2
        aw, ah = max((hi_w - lo_w) / 2, 1e-9), max((hi_h - lo_h) / 2, 1e-9)
    return cw, ch, aw, ah


def _smooth_order(order, slices):
    """Skip the end slices (their centers are pulled by the caps)."""
    return order[1:-1] if len(order) > 4 else order


def _moving_average(vals, n):
    h = n // 2
    out = []
    for i in range(len(vals)):
        win = vals[max(0, i - h): i + h + 1]
        out.append(sum(win) / len(win))
    return out


def _clusters_along_t(items, coords, gap):
    """Split fin candidates into groups separated by more than `gap` along t."""
    items = sorted(items, key=lambda e: coords[e[0]][0])
    groups, cur = [], []
    for e in items:
        if cur and coords[e[0]][0] - coords[cur[-1][0]][0] > gap:
            groups.append(cur)
            cur = []
        cur.append(e)
    if cur:
        groups.append(cur)
    return groups


def _straightness(line):
    chord = M.dist(line[0], line[-1])
    arc = sum(M.dist(a, b) for a, b in zip(line, line[1:]))
    return chord / arc if arc > 0 else 1.0


def _find_fins(coords, slices, body_bins, left_sign, bl):
    groups = {"fin_D": [], "fin_V": [], "fin_L": [], "fin_R": []}
    for k in body_bins:
        for i in slices[k]["idx"]:
            cw, ch, aw, ah = _section_at(slices, body_bins, coords[i][0])
            dw = coords[i][1] - cw
            dh = coords[i][2] - ch
            nw, nh = dw / aw, dh / ah
            rho = math.hypot(nw, nh)
            if rho <= FIN_RHO:
                continue
            surface = 1.0 / rho        # fraction of the way out where the ellipse is
            out_dist = math.hypot(dw, dh) * (1 - surface)
            entry = (i, k, nw, nh, out_dist, min(aw, ah))
            if nh > abs(nw):
                groups["fin_D"].append(entry)
            elif nh < -abs(nw):
                groups["fin_V"].append(entry)
            elif nw * left_sign > 0:
                groups["fin_L"].append(entry)
            else:
                groups["fin_R"].append(entry)

    fins, debug = {}, {}
    slice_len = abs(slices[body_bins[-1]]["t"] - slices[body_bins[0]]["t"]) / max(len(body_bins) - 1, 1)
    for chain, items in groups.items():
        debug[chain] = len(items)
        if len(items) < FIN_MIN_SAMPLES:
            continue
        # A fin is one compact group; stray points elsewhere along the body
        # (noise, bumps) must not drag its root around.
        clusters = _clusters_along_t(items, coords, 2.5 * slice_len)
        items = max(clusters, key=lambda g: sum(e[4] for e in g))
        if len(items) < FIN_MIN_SAMPLES:
            continue
        reach = max(e[4] for e in items)
        local = sorted(e[5] for e in items)[len(items) // 2]
        if reach < max(0.025 * bl, 0.5 * local):
            continue
        items.sort(key=lambda e: e[4])
        n = len(items)
        tip_set = items[int(0.95 * n):] or items[-1:]
        root_set = items[:max(3, n // 4)]

        def mean(es, j):
            return sum(coords[e[0]][j] for e in es) / len(es)

        # Root: base of the fin, pulled onto the body surface.
        rt = mean(root_set, 0)
        cw, ch, aw, ah = _section_at(slices, body_bins, rt)
        rw, rh = mean(root_set, 1) - cw, mean(root_set, 2) - ch
        rho = math.hypot(rw / aw, rh / ah) or 1.0
        root = (rt, cw + rw / rho, ch + rh / rho)
        tip = (mean(tip_set, 0), mean(tip_set, 1), mean(tip_set, 2))
        conf = 0.8 if n >= 3 * FIN_MIN_SAMPLES else 0.6
        fins[chain] = {"root": root, "tip": tip, "confidence": conf, "samples": n}

    if "fin_L" in fins and "fin_R" in fins:
        a, b = fins["fin_L"], fins["fin_R"]
        mirror = (abs(a["tip"][0] - b["tip"][0]) + abs(a["tip"][1] + b["tip"][1])
                  + abs(a["tip"][2] - b["tip"][2]))
        if mirror < 0.06 * bl:
            a["confidence"] = b["confidence"] = 0.9
    elif "fin_L" in fins or "fin_R" in fins:
        only = fins.get("fin_L") or fins.get("fin_R")
        only["confidence"] = min(only["confidence"], 0.5)
    return fins, debug


def _up_confidence(coords, slices, body_bins, bl, has_dorsal, has_ventral):
    aspect = _median([slices[k]["height"] / slices[k]["width"] for k in body_bins])
    lr, ud = _mirror_scores(coords, slices, body_bins, bl)
    conf = 0.5
    if aspect > 1.25:
        conf += 0.2
    elif aspect < 0.8:
        conf -= 0.1
    if ud > 1.6 * lr and ud > 0.004:
        conf += 0.15
    if lr > 1.6 * ud and lr > 0.004:
        conf -= 0.2
    if has_dorsal and not has_ventral:
        conf += 0.1
    conf = max(0.1, min(0.95, conf))
    return conf, {"aspect": round(aspect, 3), "lr_mirror": round(lr, 5), "ud_mirror": round(ud, 5)}


def _mirror_scores(coords, slices, body_bins, bl, n_query=400):
    """Mean nearest-neighbour distance (in BL) after mirroring left-right and
    up-down about each slice center. Small = symmetric that way."""
    pts = []
    for k in body_bins:
        s = slices[k]
        for i in s["idx"]:
            pts.append((coords[i][0], coords[i][1] - s["cw"], coords[i][2] - s["ch"]))
    if not pts:
        return 0.0, 0.0
    cell = 0.02 * bl
    grid = {}
    for p in pts:
        grid.setdefault((int(p[0] // cell), int(p[1] // cell), int(p[2] // cell)), []).append(p)
    step = max(1, len(pts) // n_query)
    query = pts[::step]

    def nn(q):
        cx, cy, cz = int(q[0] // cell), int(q[1] // cell), int(q[2] // cell)
        best = float("inf")
        for r in range(0, 4):
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    for dz in range(-r, r + 1):
                        if max(abs(dx), abs(dy), abs(dz)) != r:
                            continue
                        for p in grid.get((cx + dx, cy + dy, cz + dz), ()):
                            d = (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2
                            if d < best:
                                best = d
            if best <= (r * cell) ** 2:
                break
        return math.sqrt(best) if best < float("inf") else 4 * cell

    lr = sum(nn((q[0], -q[1], q[2])) for q in query) / len(query) / bl
    ud = sum(nn((q[0], q[1], -q[2])) for q in query) / len(query) / bl
    return lr, ud
