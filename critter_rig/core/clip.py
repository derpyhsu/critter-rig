"""Clip (motion spec) validation, defaults and JSON Schema generation.

The Python validator is authoritative. The generated JSON Schema covers shapes
and ranges; rules that span fields (loop rules, 'at' inside the clip) are only
in the validator and are listed in the schema's description.
"""

import copy
import json
import math
import re

from . import params as P
from .ops import REGISTRY

NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")
MAX_FRAMES = 1000

CLIP_FIELDS = {
    "$schema": P.Param("$schema", "enum", values=None),  # free string, checked below
    "name": None,
    "description": None,
    "fps": P.Param("fps", "integer", default=30, minimum=1, maximum=240),
    "frames": P.Param("frames", "integer", required=True, minimum=1, maximum=MAX_FRAMES),
    "loop": P.Param("loop", "boolean", default=False),
    "root_policy": P.Param("root_policy", "enum", default="in_place", values=("in_place", "free")),
    "seed": P.Param("seed", "integer", default=0, minimum=0, maximum=2**31 - 1),
    "bpm": P.Param("bpm", "number", exclusive_minimum=0, maximum=400,
                   doc="Time in beats: with bpm set, 'frames' and every frame range and "
                       "envelope in the tracks count beats (fractions allowed), turned into "
                       "frames at fps x 60 / bpm when the clip loads. For motion set to music."),
    "airborne": P.Param("airborne", "boolean", default=False,
                        doc="legged clips: the creature really leaves the ground (a jump), so the "
                            "airborne check allows long stretches with nothing touching it"),
    "tracks": None,
}

LOOP_RULES_TEXT = (
    "Rules checked by the validator, not by this schema: "
    "'at' and 'return_at' must end at or before 'frames'; "
    "wave/fin_flutter/shake need exactly one of cycles or freq_hz; "
    "in loop clips: wave and fin_flutter use cycles over the whole clip, with no decay or envelope; "
    "translate/rotate/scale/curl/roll must set return: true; "
    "shake needs cycles over the whole clip, or an envelope with in > 0 and out > 0; "
    "return_at needs return: true and must start at or after 'at' ends; "
    "without bpm, frames and frame ranges are whole numbers."
)


def in_frames(clip):
    """A clip timed in beats ("bpm" set) as the same clip timed in frames:
    'frames', every frame range and envelope are beats x fps x 60 / bpm,
    rounded to whole frames. Other clips come back unchanged."""
    if not isinstance(clip, dict) or "bpm" not in clip:
        return clip
    out = copy.deepcopy(clip)
    bpm = out.pop("bpm")
    fpb = out.get("fps", CLIP_FIELDS["fps"].default) * 60.0 / bpm

    def fr(v):
        return int(math.floor(v * fpb + 0.5)) if isinstance(v, (int, float)) else v
    out["frames"] = fr(out.get("frames"))
    for track in out.get("tracks") or []:
        op = REGISTRY.get(track.get("op")) if isinstance(track, dict) else None
        if op is None:
            continue
        for name, value in list(track.items()):
            prm = op.param_map.get(name)
            if prm is None:
                continue
            if prm.kind == "frame_range" and isinstance(value, list):
                track[name] = [fr(v) for v in value]
            elif prm.kind == "envelope" and isinstance(value, dict):
                track[name] = {k: fr(v) for k, v in value.items()}
    return out


def validate(clip):
    """Return a list of human-readable errors. Empty list = valid."""
    errs = []
    if not isinstance(clip, dict):
        return ["clip: must be a JSON object"]
    if "bpm" in clip:
        errs = CLIP_FIELDS["bpm"].check(clip["bpm"], "bpm")
        if errs:
            return errs
        return validate(in_frames(clip))
    for key in clip:
        if key not in CLIP_FIELDS:
            errs.append(f"{key}: unknown field")
    name = clip.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        errs.append("name: required; letters, digits and _ only")
    if "description" in clip and not isinstance(clip["description"], str):
        errs.append("description: must be a string")
    if "$schema" in clip and not isinstance(clip["$schema"], str):
        errs.append("$schema: must be a string")
    for key in ("fps", "frames", "loop", "root_policy", "seed", "airborne"):
        prm = CLIP_FIELDS[key]
        if key in clip:
            errs.extend(prm.check(clip[key], key))
        elif prm.required:
            errs.append(f"{key}: required")
    tracks = clip.get("tracks")
    if not isinstance(tracks, list) or not tracks:
        errs.append("tracks: required, a non-empty list")
        return errs
    if errs:
        return errs
    frames = clip["frames"]
    loop = clip.get("loop", False)
    for i, track in enumerate(tracks):
        errs.extend(_validate_track(track, f"tracks[{i}]", frames, loop))
    return errs


def _validate_track(track, path, frames, loop):
    if not isinstance(track, dict):
        return [f"{path}: must be an object"]
    op = track.get("op")
    if op not in REGISTRY:
        return [f"{path}.op: unknown op {op!r}; known: {', '.join(sorted(REGISTRY))}"]
    d = REGISTRY[op]
    errs = []
    for key in track:
        if key != "op" and key not in d.param_map:
            errs.append(f"{path}.{key}: not a parameter of {op} "
                        f"(has: {', '.join(p.name for p in d.params)})")
    for prm in d.params:
        if prm.name in track:
            errs.extend(prm.check(track[prm.name], f"{path}.{prm.name}"))
        elif prm.required:
            errs.append(f"{path}.{prm.name}: required for {op}")
    if errs:
        return errs

    at = track.get("at") or [0, frames]
    if at[1] > frames:
        errs.append(f"{path}.at: ends at {at[1]}, after the clip's last frame {frames}")
    full = at == [0, frames]
    has_cycles = "cycles" in track
    has_freq = "freq_hz" in track
    env = track.get("envelope") or {}

    if d.loop_rule in ("periodic", "shake") and has_cycles == has_freq:
        errs.append(f"{path}: give exactly one of cycles or freq_hz")

    if "return_at" in track:
        ra = track["return_at"]
        if not track.get("return"):
            errs.append(f"{path}.return_at: needs return: true")
        if ra[0] < at[1]:
            errs.append(f"{path}.return_at: starts at {ra[0]}, before 'at' ends at {at[1]}")
        if ra[1] > frames:
            errs.append(f"{path}.return_at: ends at {ra[1]}, after the clip's last frame {frames}")

    if loop:
        if d.loop_rule == "periodic":
            if has_freq:
                errs.append(f"{path}.freq_hz: not allowed in loop clips; use cycles")
            if not full:
                errs.append(f"{path}.at: in loop clips {op} must run the whole clip")
            if track.get("decay", "none") != "none":
                errs.append(f"{path}.decay: not allowed in loop clips (the seam would pulse)")
            if env.get("in", 0) or env.get("out", 0):
                errs.append(f"{path}.envelope: not allowed in loop clips (the seam would pulse)")
        elif d.loop_rule == "returning":
            if not track.get("return"):
                errs.append(f"{path}.return: loop clips need return: true so the seam matches")
        elif d.loop_rule == "shake":
            periodic_ok = has_cycles and full and track.get("decay", "none") == "none"
            env_ok = env.get("in", 0) > 0 and env.get("out", 0) > 0
            if not (periodic_ok or env_ok):
                errs.append(f"{path}: in loop clips shake needs cycles over the whole clip "
                            "(no decay), or an envelope with in > 0 and out > 0")
    return errs


def normalize(clip):
    """Copy of a valid clip with every default filled in."""
    out = {"name": clip["name"]}
    for key in ("fps", "frames", "loop", "root_policy", "seed", "airborne"):
        prm = CLIP_FIELDS[key]
        out[key] = clip.get(key, prm.default)
    if "description" in clip:
        out["description"] = clip["description"]
    tracks = []
    for track in clip["tracks"]:
        d = REGISTRY[track["op"]]
        t = {"op": track["op"]}
        for prm in d.params:
            if prm.name in track:
                t[prm.name] = copy.deepcopy(track[prm.name])
            elif prm.default is not None:
                t[prm.name] = copy.deepcopy(prm.default)
        tracks.append(t)
    out["tracks"] = tracks
    return out


def load(path):
    """A clip file, validated, timed in frames (beats turned into frames)."""
    with open(path, encoding="utf-8") as f:
        clip = json.load(f)
    errs = validate(clip)
    if errs:
        raise ClipError(path, errs)
    return in_frames(clip)


def retime(clip, factor):
    """Stretch a clip in time: factor 1.5 = 50% slower, 0.8 = faster.

    Frame counts, every frame range and envelope scale; freq_hz divides;
    cycles, amplitudes and angles stay. Result is validated by the caller.
    """
    if factor <= 0:
        raise ValueError("factor must be > 0")

    def rnd(x):  # half up, not Python's half-to-even
        return int(math.floor(x + 0.5))

    out = copy.deepcopy(clip)
    frames = max(1, rnd(clip["frames"] * factor))
    out["frames"] = frames
    for track in out.get("tracks", []):
        op = REGISTRY.get(track.get("op"))
        if op is None:
            continue
        for name, value in list(track.items()):
            param = op.param_map.get(name)
            if param is None:
                continue
            if param.kind == "frame_range":
                a, b = (min(frames, rnd(v * factor)) for v in value)
                track[name] = [a, max(b, a + 1) if b < frames else frames]
            elif param.kind == "envelope":
                track[name] = {k: rnd(v * factor) for k, v in value.items()}
            elif name == "freq_hz":
                track[name] = round(value / factor, 4)
    return out


def dumps(clip):
    """Clip JSON with one track per line, so diffs stay readable."""
    head = {k: v for k, v in clip.items() if k != "tracks"}
    lines = ["{"]
    for k, v in head.items():
        lines.append(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)},")
    tracks = clip.get("tracks", [])
    lines.append('  "tracks": [')
    for i, t in enumerate(tracks):
        sep = "," if i < len(tracks) - 1 else ""
        lines.append("    " + json.dumps(t, ensure_ascii=False) + sep)
    lines.append("  ]")
    lines.append("}")
    return "\n".join(lines) + "\n"


class ClipError(ValueError):
    def __init__(self, path, errors):
        self.path = path
        self.errors = errors
        super().__init__(f"{path}:\n  " + "\n  ".join(errors))


# --- JSON Schema ---------------------------------------------------------------

def json_schema():
    track_schemas = []
    for name in sorted(REGISTRY):
        d = REGISTRY[name]
        props = {"op": {"const": name}}
        for prm in d.params:
            props[prm.name] = prm.json_schema()
        track_schemas.append({
            "title": name,
            "description": d.doc,
            "type": "object",
            "additionalProperties": False,
            "required": ["op"] + [p.name for p in d.params if p.required],
            "properties": props,
        })
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://github.com/derpyhsu/critter-rig/schema/motion.schema.json",
        "title": "critter-rig clip",
        "description": "One animation clip built from ops. Angles in degrees, distances in BL "
                       "(body lengths), time in frames. " + LOOP_RULES_TEXT,
        "type": "object",
        "additionalProperties": False,
        "required": ["name", "frames", "tracks"],
        "properties": {
            "$schema": {"type": "string"},
            "name": {"type": "string", "pattern": NAME_RE.pattern},
            "description": {"type": "string",
                            "description": "Free text, e.g. the prompt this clip came from."},
            "fps": CLIP_FIELDS["fps"].json_schema(),
            "frames": dict(CLIP_FIELDS["frames"].json_schema(), type="number",
                           description="Clip length in frames (whole), or in beats when bpm is set."),
            "loop": CLIP_FIELDS["loop"].json_schema(),
            "root_policy": CLIP_FIELDS["root_policy"].json_schema(),
            "seed": CLIP_FIELDS["seed"].json_schema(),
            "bpm": CLIP_FIELDS["bpm"].json_schema(),
            "airborne": CLIP_FIELDS["airborne"].json_schema(),
            "tracks": {"type": "array", "minItems": 1, "items": {"oneOf": track_schemas}},
        },
        "$defs": {"amp_profile": P.AMP_PROFILE_SCHEMA},
    }


def json_schema_text():
    return json.dumps(json_schema(), indent=2, ensure_ascii=False) + "\n"
