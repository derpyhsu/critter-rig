"""Small vector, matrix and quaternion helpers.

Conventions (fixed for the whole project, including the future bpy bake):

- Vectors are 3-tuples. Matrices are 3x3 tuples of rows.
- Quaternions are (w, x, y, z) internally; glTF wants (x, y, z, w) and the
  writer converts.
- Euler angles follow Blender's 'XYZ' rotation mode: R = Rz @ Ry @ Rx, i.e.
  X is applied first, then Y, then Z, all about the parent-fixed axes.
"""

import math

EPS = 1e-9


# --- vectors -----------------------------------------------------------------

def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def norm(a):
    return math.sqrt(dot(a, a))


def normalize(a):
    n = norm(a)
    if n < EPS:
        raise ValueError("cannot normalize a zero vector")
    return (a[0] / n, a[1] / n, a[2] / n)


def lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t,
            a[1] + (b[1] - a[1]) * t,
            a[2] + (b[2] - a[2]) * t)


def dist(a, b):
    return norm(sub(a, b))


# --- 3x3 matrices --------------------------------------------------------------

IDENTITY3 = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def mat3_from_columns(c0, c1, c2):
    return ((c0[0], c1[0], c2[0]),
            (c0[1], c1[1], c2[1]),
            (c0[2], c1[2], c2[2]))


def mat3_column(m, i):
    return (m[0][i], m[1][i], m[2][i])


def mat3_transpose(m):
    return ((m[0][0], m[1][0], m[2][0]),
            (m[0][1], m[1][1], m[2][1]),
            (m[0][2], m[1][2], m[2][2]))


def mat3_mul(a, b):
    return tuple(
        tuple(sum(a[r][k] * b[k][c] for k in range(3)) for c in range(3))
        for r in range(3))


def mat3_vec(m, v):
    return (m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
            m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
            m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2])


def rot_x(a):
    c, s = math.cos(a), math.sin(a)
    return ((1.0, 0.0, 0.0), (0.0, c, -s), (0.0, s, c))


def rot_y(a):
    c, s = math.cos(a), math.sin(a)
    return ((c, 0.0, s), (0.0, 1.0, 0.0), (-s, 0.0, c))


def rot_z(a):
    c, s = math.cos(a), math.sin(a)
    return ((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0))


def euler_xyz_to_mat3(rx, ry, rz):
    """Blender 'XYZ' mode, radians: R = Rz @ Ry @ Rx."""
    return mat3_mul(rot_z(rz), mat3_mul(rot_y(ry), rot_x(rx)))


def mat3_to_euler_xyz(m):
    """Inverse of euler_xyz_to_mat3: (rx, ry, rz) in radians."""
    sy = max(-1.0, min(1.0, -m[2][0]))
    ry = math.asin(sy)
    if abs(sy) < 1.0 - 1e-12:
        rx = math.atan2(m[2][1], m[2][2])
        rz = math.atan2(m[1][0], m[0][0])
    else:                       # gimbal lock: fold everything into rx
        rx = math.atan2(-m[1][2], m[1][1])
        rz = 0.0
    return rx, ry, rz


# --- quaternions (w, x, y, z) --------------------------------------------------

QUAT_IDENTITY = (1.0, 0.0, 0.0, 0.0)


def quat_mul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw)


def quat_axis_angle(axis, angle):
    ax = normalize(axis)
    h = angle * 0.5
    s = math.sin(h)
    return (math.cos(h), ax[0] * s, ax[1] * s, ax[2] * s)


def quat_normalize(q):
    n = math.sqrt(sum(c * c for c in q))
    return tuple(c / n for c in q)


def quat_conj(q):
    return (q[0], -q[1], -q[2], -q[3])


def quat_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]


def quat_angle_between(a, b):
    """Rotation angle (radians) taking a to b."""
    d = min(1.0, abs(quat_dot(quat_normalize(a), quat_normalize(b))))
    return 2.0 * math.acos(d)


def euler_xyz_to_quat(rx, ry, rz):
    """Blender 'XYZ' mode, radians: q = qz * qy * qx."""
    qx = quat_axis_angle((1.0, 0.0, 0.0), rx)
    qy = quat_axis_angle((0.0, 1.0, 0.0), ry)
    qz = quat_axis_angle((0.0, 0.0, 1.0), rz)
    return quat_mul(qz, quat_mul(qy, qx))


def quat_to_mat3(q):
    w, x, y, z = quat_normalize(q)
    return ((1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)),
            (2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)),
            (2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)))


def mat3_to_quat(m):
    tr = m[0][0] + m[1][1] + m[2][2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        w = 0.25 * s
        x = (m[2][1] - m[1][2]) / s
        y = (m[0][2] - m[2][0]) / s
        z = (m[1][0] - m[0][1]) / s
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2
        w = (m[2][1] - m[1][2]) / s
        x = 0.25 * s
        y = (m[0][1] + m[1][0]) / s
        z = (m[0][2] + m[2][0]) / s
    elif m[1][1] > m[2][2]:
        s = math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2
        w = (m[0][2] - m[2][0]) / s
        x = (m[0][1] + m[1][0]) / s
        y = 0.25 * s
        z = (m[1][2] + m[2][1]) / s
    else:
        s = math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2
        w = (m[1][0] - m[0][1]) / s
        x = (m[0][2] + m[2][0]) / s
        y = (m[1][2] + m[2][1]) / s
        z = 0.25 * s
    q = quat_normalize((w, x, y, z))
    return q if q[0] >= 0 else tuple(-c for c in q)


def quat_rotate(q, v):
    return mat3_vec(quat_to_mat3(q), v)


def quat_slerp(a, b, t):
    """Spherical interpolation, the same as glTF LINEAR for rotations."""
    d = quat_dot(a, b)
    if d < 0:
        b = tuple(-c for c in b)
        d = -d
    if d > 0.9995:
        return quat_normalize(tuple(a[i] + (b[i] - a[i]) * t for i in range(4)))
    th = math.acos(d)
    s = math.sin(th)
    wa = math.sin((1 - t) * th) / s
    wb = math.sin(t * th) / s
    return tuple(wa * a[i] + wb * b[i] for i in range(4))


def quat_nlerp(a, b, t):
    if quat_dot(a, b) < 0:
        b = tuple(-c for c in b)
    return quat_normalize(tuple(a[i] + (b[i] - a[i]) * t for i in range(4)))


# --- 4x4 rigid transforms (row-major tuples) ---------------------------------

def mat4_from_rt(r, t):
    return ((r[0][0], r[0][1], r[0][2], t[0]),
            (r[1][0], r[1][1], r[1][2], t[1]),
            (r[2][0], r[2][1], r[2][2], t[2]),
            (0.0, 0.0, 0.0, 1.0))


def mat4_rigid_inverse(r, t):
    rt = mat3_transpose(r)
    ti = scale(mat3_vec(rt, t), -1.0)
    return mat4_from_rt(rt, ti)


def mat4_column_major(m):
    return [m[r][c] for c in range(4) for r in range(4)]
