"""Evaluate a clip on a skeleton: per-frame Delta for every bone.

Composition (spec §8.4): per bone, rotations add (Euler degrees, Blender XYZ
order), locations add, scales multiply, in track order. The result depends only
on the clip, the skeleton and the seed.

Legged creatures (spec-v0.2-legs §7.3): an op may also return entries keyed
"foot:<leg chain>" holding an (x, y, z) offset in BL, creature space, from that
leg's rest foothold. Offsets from several tracks add up. Legs with no offset
stay planted on their rest foothold; legs.plant turns this into leg rotations.
"""

import hashlib
import struct

from . import clip as clipmod
from .ops import REGISTRY
from .ops.base import Context, Delta


FOOT = "foot:"


class Evaluation:
    def __init__(self, clip, skeleton, frames, skipped, feet=None):
        self.clip = clip              # normalized clip
        self.skeleton = skeleton
        self.frames = frames          # list over frame 0..N of {bone: Delta}
        self.skipped = skipped        # [(track index, op, target)] with no bones
        self.feet = feet or [dict() for _ in frames]   # per frame {leg chain: offset BL}
        self.legs = None              # set by legs.plant: per-leg results for the checks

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
        for f in self.feet:
            for chain in sorted(f):
                h.update(chain.encode())
                for v in f[chain]:
                    h.update(struct.pack("<d", round(v, 9) + 0.0))
        return h.hexdigest()


def evaluate(clip, skeleton):
    errs = clipmod.validate(clip)
    if errs:
        raise clipmod.ClipError(clip.get("name", "<clip>"), errs)
    clip = clipmod.normalize(clip)
    frames = [dict() for _ in range(clip["frames"] + 1)]
    feet = [dict() for _ in range(clip["frames"] + 1)]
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
                if bone.startswith(FOOT):
                    chain = bone[len(FOOT):]
                    old = feet[f].get(chain, (0.0, 0.0, 0.0))
                    feet[f][chain] = tuple(a + b for a, b in zip(old, d))
                    continue
                acc = frames[f].get(bone)
                if acc is None:
                    acc = frames[f][bone] = Delta()
                acc.add(d)
    return Evaluation(clip, skeleton, frames, skipped, feet)
