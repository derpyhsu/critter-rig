"""Easing curves on [0, 1]. Every curve maps 0 -> 0 and 1 -> 1."""

import math

C1 = 1.70158
C3 = C1 + 1.0


def linear(t):
    return t


def ease_in(t):
    return t * t * t


def ease_out(t):
    return 1.0 - (1.0 - t) ** 3


def ease_in_out(t):
    return 4 * t * t * t if t < 0.5 else 1.0 - (-2.0 * t + 2.0) ** 3 / 2.0


def back_out(t):
    return 1.0 + C3 * (t - 1.0) ** 3 + C1 * (t - 1.0) ** 2


def elastic_out(t):
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return 2.0 ** (-10.0 * t) * math.sin((t * 10.0 - 0.75) * (2.0 * math.pi / 3.0)) + 1.0


def bounce_out(t):
    n1, d1 = 7.5625, 2.75
    if t < 1.0 / d1:
        return n1 * t * t
    if t < 2.0 / d1:
        t -= 1.5 / d1
        return n1 * t * t + 0.75
    if t < 2.5 / d1:
        t -= 2.25 / d1
        return n1 * t * t + 0.9375
    t -= 2.625 / d1
    return n1 * t * t + 0.984375


CURVES = {
    "linear": linear,
    "ease_in": ease_in,
    "ease_out": ease_out,
    "ease_in_out": ease_in_out,
    "back_out": back_out,
    "elastic_out": elastic_out,
    "bounce_out": bounce_out,
}


def apply(name, t):
    t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
    return CURVES[name](t)


def smoothstep(e0, e1, x):
    if e1 == e0:
        return 0.0 if x < e0 else 1.0
    t = (x - e0) / (e1 - e0)
    t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
    return t * t * (3.0 - 2.0 * t)
