"""Evaluate a clip on a skeleton: per-frame Delta for every bone.

Composition (spec §8.4): per bone, rotations add (Euler degrees, Blender XYZ
order), locations add, scales multiply, in track order. The result depends only
on the clip, the skeleton and the seed.
"""

import hashlib
import struct

from . import clip as clipmod
from .ops import REGISTRY
from .ops.base import Context, Delta


class Evaluation:
    def __init__(self, clip, skeleton, frames, skipped):
        self.clip = clip              # normalized clip
        self.skeleton = skeleton
        self.frames = frames          # list over frame 0..N of {bone: Delta}
        self.skipped = skipped        # [(track index, op, target)] with no bones

    def bone_names(self):
        return [b.name for b in self.skeleton.bones]

    def delta(self, frame, bone):
        return self.frames[frame].get(bone) or Delta()

    def digest(self):
        """sha256 over rounded values in a fixed bone order."""
        h = hashlib.sha256()
        names = self.bone_names()
        for f in self.frames:
            for name in names:
                d = f.get(name) or Delta()
                for v in d.rot + d.loc + d.scale:
                    h.update(struct.pack("<d", round(v, 9) + 0.0))
        return h.hexdigest()


def evaluate(clip, skeleton):
    errs = clipmod.validate(clip)
    if errs:
        raise clipmod.ClipError(clip.get("name", "<clip>"), errs)
    clip = clipmod.normalize(clip)
    frames = [dict() for _ in range(clip["frames"] + 1)]
    skipped = []
    for ti, track in enumerate(clip["tracks"]):
        op = REGISTRY[track["op"]]
        target = track.get("target")
        if target is not None and not skeleton.resolve(target):
            skipped.append((ti, track["op"], target))
            continue
        ctx = Context(skeleton, clip, ti)
        for f in range(clip["frames"] + 1):
            for bone, d in op.evaluate(ctx, track, f).items():
                acc = frames[f].get(bone)
                if acc is None:
                    acc = frames[f][bone] = Delta()
                acc.add(d)
    return Evaluation(clip, skeleton, frames, skipped)
