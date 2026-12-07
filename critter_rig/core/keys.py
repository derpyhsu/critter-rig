"""Keyframe reduction: drop keys that linear interpolation can rebuild within a
tolerance (Ramer-Douglas-Peucker over time). First and last keys always stay.
"""

import math

from . import mathutil as M


def _rot_err(a, b):
    return math.degrees(M.quat_angle_between(a, b))


def _vec_err(a, b):
    return M.dist(a, b)


def interpolate(kind, a, b, t):
    if kind == "rotation":
        return M.quat_slerp(a, b, t)
    return M.lerp(a, b, t)


def reduce(times, values, kind, tol):
    """tol: degrees for rotation, scene units for translation and scale.
    Returns (times, values) with the kept keys."""
    n = len(times)
    if n <= 2:
        return list(times), list(values)
    err = _rot_err if kind == "rotation" else _vec_err
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j - i < 2:
            continue
        worst, worst_k = -1.0, None
        for k in range(i + 1, j):
            t = (times[k] - times[i]) / (times[j] - times[i])
            e = err(interpolate(kind, values[i], values[j], t), values[k])
            if e > worst:
                worst, worst_k = e, k
        if worst > tol:
            keep[worst_k] = True
            stack.append((i, worst_k))
            stack.append((worst_k, j))
    tt = [times[k] for k in range(n) if keep[k]]
    vv = [values[k] for k in range(n) if keep[k]]
    return tt, vv


def sample(times, values, kind, t):
    """Value of a LINEAR channel at time t (clamped at the ends)."""
    if t <= times[0]:
        return values[0]
    if t >= times[-1]:
        return values[-1]
    for k in range(1, len(times)):
        if times[k] >= t:
            a = (t - times[k - 1]) / (times[k] - times[k - 1])
            return interpolate(kind, values[k - 1], values[k], a)
    return values[-1]
