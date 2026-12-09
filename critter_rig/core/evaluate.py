"""Evaluate a clip on a skeleton: per-frame Delta for every bone.

Composition (spec §8.4): per bone, rotations add (Euler degrees, Blender XYZ
order), locations add, scales multiply, in track order. The result depends only
on the clip, the skeleton and the seed.

Legged creatures (spec-v0.2-legs §7.3): an op may also return entries keyed
"foot:<leg chain>" holding an (x, y, z) offset in BL, creature space, from that
leg's rest foothold. Offsets from several tracks add up. Legs with no offset
stay planted on their rest foothold; legs.plant turns this into leg rotations.

An op may also return "limb:<leg chain>" holding (x, y, z, w): an offset in BL
from the rest foothold that moves with the body (the leg's parent bone), and a
follow weight w in 0..1. w = 0 keeps the foot on its foothold in the world;
w = 1 carries it with the body (a raised or folded leg). Offsets add up, the
weight is the largest one given.

"toe:<leg chain>" holds degrees: the leg's last bone (paw, hoof) turns about
its own start by that much, its tip going back and up, while the foot is in
the air (a running dog's paw flipping back). Entries add up.

"knee:<leg chain>" holds (turn, outward): how far (0..1) that leg's knee
turns from its rest side (up) toward the belly, and how much it leans out
from the body on the way (0..1). The entry with the largest turn wins. A creature lying on its back folds its legs that way.
"""

import hashlib
import struct

from . import clip as clipmod
from .ops import REGISTRY
from .ops.base import Context, Delta


FOOT = "foot:"
LIMB = "limb:"
KNEE = "knee:"
TOE = "toe:"


class Evaluation:
    def __init__(self, clip, skeleton, frames, skipped, feet=None, limbs=None, knees=None, toes=None):
        self.clip = clip              # normalized clip
        self.skeleton = skeleton
        self.frames = frames          # list over frame 0..N of {bone: Delta}
        self.skipped = skipped        # [(track index, op, target)] with no bones
        self.feet = feet or [dict() for _ in frames]   # per frame {leg chain: offset BL}
        self.limbs = limbs or [dict() for _ in frames]  # per frame {leg chain: (x, y, z, w)}
        self.knees = knees or [dict() for _ in frames]  # per frame {leg chain: turn 0..1}
        self.toes = toes or [dict() for _ in frames]    # per frame {leg chain: degrees}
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
        for f in self.limbs:
            for chain in sorted(f):
                h.update(b"limb:" + chain.encode())
                for v in f[chain]:
                    h.update(struct.pack("<d", round(v, 9) + 0.0))
        for f in self.knees:
            for chain in sorted(f):
                h.update(b"knee:" + chain.encode())
                for v in f[chain]:
                    h.update(struct.pack("<d", round(v, 9) + 0.0))
        for f in self.toes:
            for chain in sorted(f):
                h.update(b"toe:" + chain.encode())
                h.update(struct.pack("<d", round(f[chain], 9) + 0.0))
        return h.hexdigest()


def evaluate(clip, skeleton):
    errs = clipmod.validate(clip)
    if errs:
        raise clipmod.ClipError(clip.get("name", "<clip>"), errs)
    clip = clipmod.normalize(clip)
    frames = [dict() for _ in range(clip["frames"] + 1)]
    feet = [dict() for _ in range(clip["frames"] + 1)]
    limbs = [dict() for _ in range(clip["frames"] + 1)]
    knees = [dict() for _ in range(clip["frames"] + 1)]
    toes = [dict() for _ in range(clip["frames"] + 1)]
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
                if bone.startswith(TOE):
                    chain = bone[len(TOE):]
                    toes[f][chain] = toes[f].get(chain, 0.0) + d
                    continue
                if bone.startswith(KNEE):
                    chain = bone[len(KNEE):]
                    if d[0] > knees[f].get(chain, (0.0, 0.0))[0]:
                        knees[f][chain] = (min(1.0, d[0]), d[1])
                    continue
                if bone.startswith(LIMB):
                    chain = bone[len(LIMB):]
                    ox, oy, oz, ow = limbs[f].get(chain, (0.0, 0.0, 0.0, 0.0))
                    limbs[f][chain] = (ox + d[0], oy + d[1], oz + d[2], min(1.0, max(ow, d[3])))
                    continue
                acc = frames[f].get(bone)
                if acc is None:
                    acc = frames[f][bone] = Delta()
                acc.add(d)
    return Evaluation(clip, skeleton, frames, skipped, feet, limbs, knees, toes)
