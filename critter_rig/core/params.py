"""Parameter definitions shared by ops.

One source of truth: each op lists Param objects. The Python validator and the
generated JSON Schema (schema/motion.schema.json) both come from these.
"""

from . import curves

# Generic shapes (spec-generic): "limbs" is every limb, limb_01.. one.
LIMB_TARGETS = ("limbs",) + tuple(f"limb_{k:02d}" for k in range(1, 13))
TARGETS = ("root", "spine", "fin_L", "fin_R", "fin_D", "fin_V", "tail_fin", "fins") + LIMB_TARGETS
CHAIN_TARGETS = ("spine", "fin_L", "fin_R", "fin_D", "fin_V", "tail_fin", "fins") + LIMB_TARGETS
FINGER_TARGETS = ("fingers", "fingers_L", "fingers_R") + tuple(f"finger_{s}{k}" for s in "LR" for k in range(1, 6))
LEG_GROUPS = ("legs", "legs_L", "legs_R", "legs_front", "legs_back", "legs_fore", "legs_hind",
              "group_A", "group_B")
LEG_TARGETS = LEG_GROUPS + tuple(f"leg_{s}{k}" for s in "LR" for k in range(1, 6))
# (a target names one leg; more legs, a centipede's, are reached through the groups)
AXES = ("yaw", "pitch", "roll")
DIRS = ("forward", "back", "up", "down", "left", "right")
DECAYS = ("none", "linear", "exp")
CURVE_NAMES = tuple(curves.CURVES)


class Param:
    """kind: number | integer | boolean | enum | frame_range | u_range |
    factor | vec3 | amp_profile | envelope | axes"""

    def __init__(self, name, kind, default=None, required=False, doc="",
                 minimum=None, maximum=None, exclusive_minimum=None, values=None):
        self.name = name
        self.kind = kind
        self.default = default
        self.required = required
        self.doc = doc
        self.minimum = minimum
        self.maximum = maximum
        self.exclusive_minimum = exclusive_minimum
        self.values = values

    # -- validation ------------------------------------------------------------

    def check(self, value, path):
        """Return a list of error strings for one value."""
        k = self.kind
        if k in ("number", "integer"):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return [f"{path}: must be a number"]
            if k == "integer" and not (isinstance(value, int) or float(value).is_integer()):
                return [f"{path}: must be an integer"]
            errs = []
            if self.minimum is not None and value < self.minimum:
                errs.append(f"{path}: must be >= {self.minimum}")
            if self.exclusive_minimum is not None and value <= self.exclusive_minimum:
                errs.append(f"{path}: must be > {self.exclusive_minimum}")
            if self.maximum is not None and value > self.maximum:
                errs.append(f"{path}: must be <= {self.maximum}")
            return errs
        if k == "boolean":
            return [] if isinstance(value, bool) else [f"{path}: must be true or false"]
        if k == "enum":
            return [] if value in self.values else [
                f"{path}: must be one of {', '.join(self.values)} (got {value!r})"]
        if k == "frame_range":
            if (not isinstance(value, list) or len(value) != 2 or
                    not all(isinstance(v, int) and not isinstance(v, bool) for v in value)):
                return [f"{path}: must be [start, end] whole frame numbers"]
            if value[0] < 0 or value[1] <= value[0]:
                return [f"{path}: needs 0 <= start < end"]
            return []
        if k == "u_range":
            if (not isinstance(value, list) or len(value) != 2 or
                    not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)):
                return [f"{path}: must be [u0, u1] with numbers in 0..1"]
            if not (0 <= value[0] < value[1] <= 1):
                return [f"{path}: needs 0 <= u0 < u1 <= 1"]
            return []
        if k == "factor":
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return [] if value > 0 else [f"{path}: must be > 0"]
            if (isinstance(value, list) and len(value) == 3 and
                    all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
                        for v in value)):
                return []
            return [f"{path}: must be a number > 0 or [x, y, z] of numbers > 0"]
        if k == "vec3":
            if (not isinstance(value, list) or len(value) != 3 or
                    not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)):
                return [f"{path}: must be [x, y, z] numbers"]
            lo, hi = self.minimum, self.maximum
            if any((lo is not None and v < lo) or (hi is not None and v > hi) for v in value):
                return [f"{path}: each value must be within {lo}..{hi}"]
            return []
        if k == "amp_profile":
            return _check_profile(value, path)
        if k == "envelope":
            if not isinstance(value, dict) or set(value) - {"in", "out"}:
                return [f"{path}: must be {{\"in\": frames, \"out\": frames}}"]
            errs = []
            for key in ("in", "out"):
                v = value.get(key, 0)
                if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                    errs.append(f"{path}.{key}: must be a whole number >= 0")
            return errs
        if k == "axes":
            if (not isinstance(value, list) or not value or
                    any(a not in AXES for a in value) or len(set(value)) != len(value)):
                return [f"{path}: must be a non-empty list of distinct {', '.join(AXES)}"]
            return []
        raise AssertionError(f"unknown param kind {k}")

    # -- JSON Schema -----------------------------------------------------------

    def json_schema(self):
        k = self.kind
        s = {}
        if k in ("number", "integer"):
            s["type"] = k
            if self.minimum is not None:
                s["minimum"] = self.minimum
            if self.exclusive_minimum is not None:
                s["exclusiveMinimum"] = self.exclusive_minimum
            if self.maximum is not None:
                s["maximum"] = self.maximum
        elif k == "boolean":
            s["type"] = "boolean"
        elif k == "enum":
            s["enum"] = list(self.values)
        elif k == "frame_range":
            # numbers: a clip timed in beats (bpm) may use fractions; the
            # validator wants whole frames once beats are turned into frames
            s.update({"type": "array", "items": {"type": "number", "minimum": 0},
                      "minItems": 2, "maxItems": 2})
        elif k == "u_range":
            s.update({"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 1},
                      "minItems": 2, "maxItems": 2})
        elif k == "factor":
            s["oneOf"] = [{"type": "number", "exclusiveMinimum": 0},
                          {"type": "array", "items": {"type": "number", "exclusiveMinimum": 0},
                           "minItems": 3, "maxItems": 3}]
        elif k == "vec3":
            item = {"type": "number"}
            if self.minimum is not None:
                item["minimum"] = self.minimum
            if self.maximum is not None:
                item["maximum"] = self.maximum
            s.update({"type": "array", "items": item, "minItems": 3, "maxItems": 3})
        elif k == "amp_profile":
            s["$ref"] = "#/$defs/amp_profile"
        elif k == "envelope":
            s.update({"type": "object", "additionalProperties": False,
                      "properties": {"in": {"type": "number", "minimum": 0},
                                     "out": {"type": "number", "minimum": 0}}})
        elif k == "axes":
            s.update({"type": "array", "items": {"enum": list(AXES)},
                      "minItems": 1, "uniqueItems": True})
        if self.doc:
            s["description"] = self.doc
        if self.default is not None:
            s["default"] = self.default
        return s


def _check_profile(value, path):
    if not isinstance(value, dict) or "type" not in value:
        return [f"{path}: must be an object with a \"type\""]
    t = value["type"]
    if t == "flat":
        extra = set(value) - {"type"}
    elif t == "power":
        extra = set(value) - {"type", "p", "min"}
        p = value.get("p", 1.0)
        mn = value.get("min", 0.1)
        if isinstance(p, bool) or not isinstance(p, (int, float)) or p <= 0:
            return [f"{path}.p: must be a number > 0"]
        if isinstance(mn, bool) or not isinstance(mn, (int, float)) or not 0 <= mn <= 1:
            return [f"{path}.min: must be a number in 0..1"]
    elif t == "points":
        extra = set(value) - {"type", "values"}
        pts = value.get("values")
        if (not isinstance(pts, list) or len(pts) < 2 or
                not all(isinstance(q, list) and len(q) == 2 and
                        all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in q)
                        for q in pts)):
            return [f"{path}.values: must be a list of at least two [u, weight] pairs"]
        us = [q[0] for q in pts]
        if us != sorted(us) or us[0] < 0 or us[-1] > 1:
            return [f"{path}.values: u must rise from 0..1"]
    else:
        return [f"{path}.type: must be flat, power or points"]
    if extra:
        return [f"{path}: unknown key(s) {', '.join(sorted(extra))}"]
    return []


AMP_PROFILE_SCHEMA = {
    "oneOf": [
        {"type": "object", "additionalProperties": False, "required": ["type"],
         "properties": {"type": {"const": "flat"}}},
        {"type": "object", "additionalProperties": False, "required": ["type"],
         "properties": {"type": {"const": "power"},
                        "p": {"type": "number", "exclusiveMinimum": 0, "default": 1.0},
                        "min": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.1}}},
        {"type": "object", "additionalProperties": False, "required": ["type", "values"],
         "properties": {"type": {"const": "points"},
                        "values": {"type": "array", "minItems": 2,
                                   "items": {"type": "array", "minItems": 2, "maxItems": 2,
                                             "items": {"type": "number"}}}}},
    ],
    "description": "Amplitude along the chain (u: 0 head, 1 tail).",
}


# --- shared params -------------------------------------------------------------

def target(default, allowed=TARGETS):
    return Param("target", "enum", default=default, values=tuple(allowed),
                 doc="Which bones: root, a chain, 'fins' for every fin chain, or (generic shapes) "
                     "'limbs' for every limb, limb_01.. for one.")


SPAN = Param("span", "u_range", default=[0, 1],
             doc="Only bones with u inside [u0, u1] (0 head, 1 tail).")
FALLOFF = Param("falloff", "number", default=0.1, minimum=0, maximum=0.5,
                doc="Fade width (in u) at span edges that are not 0 or 1.")
AMP_PROFILE = Param("amp_profile", "amp_profile",
                    doc="Weight along the chain. Default flat.")
AT = Param("at", "frame_range", doc="[start, end] frames, inclusive. Default: whole clip.")
ENVELOPE = Param("envelope", "envelope", doc="Fade strength in/out over this many frames.")
CURVE = Param("curve", "enum", default="ease_in_out", values=CURVE_NAMES,
              doc="Easing from start to full value.")
RETURN = Param("return", "boolean", default=False,
               doc="Go back to rest. Without return_at: out and back inside 'at'.")
RETURN_AT = Param("return_at", "frame_range", doc="Frames to come back over; starts at or after 'at' end.")
RETURN_CURVE = Param("return_curve", "enum", default="ease_in_out", values=CURVE_NAMES)
CYCLES = Param("cycles", "integer", minimum=1, maximum=64,
               doc="Whole cycles inside 'at'. Required in loop clips.")
FREQ = Param("freq_hz", "number", exclusive_minimum=0, maximum=30,
             doc="Cycles per second. Non-loop clips only.")
DECAY = Param("decay", "enum", default="none", values=DECAYS,
              doc="Fade amplitude over 'at'. Non-loop clips only.")
