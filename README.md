# critter-rig

**Auto-rig and animate fish, eels, snakes and worms — then describe new motions in plain words.**

Mixamo does this for humanoids. critter-rig does it for creatures with one long spine, and for many-legged ones like spiders: drop in a model, it finds the head, tail, up direction and fins, builds a skeleton, skins it, and bakes a set of animations into a `.glb` you can load in any engine. New motions are short JSON files, so an AI agent (or you) can write "jolt back, then whip the tail twice" and get a clip that passes its checks.

> **Status: early (M0).** Everything below runs today with plain Python and has been checked headless in Blender 5.3, but only on built-in test creatures. Real models have not been tried yet. Expect rough edges.

[繁體中文說明](README.zh-TW.md)

## What you get

```
model.glb ──▶ markers ──▶ skeleton ──▶ skin weights ──▶ clips ──▶ checks ──▶ out/model.glb
            (head, tail,   (fits a     (preview,       (JSON      (loops close,
             up, fins,      bone        distance-       motion     joints in range,
             confidence)    budget)     based)          specs)     export round-trips)
```

- **Markers with confidence.** Each marker says how sure it is. Low ones are shown red, so you fix one point instead of rigging by hand. A worm (same at both ends) is flagged on purpose rather than guessed.
- **One skeleton template for every creature.** Motions address the body by position (`u`: 0 = head, 1 = tail), not bone names, so the same clip fits a 6-bone sardine and a 20-bone eel.
- **Motions as data.** 9 building blocks — `wave`, `fin_flutter`, `translate`, `rotate`, `scale`, `shake`, `curl`, `roll`, `bulge` — composed in a JSON file, plus `gait`, `body_bob`, `reach` and `leg_curl` for legged creatures (v0.2). Deterministic: same file, same animation, every time.
- **Checks on every clip.** Loop seams, joint limits, root motion policy, key reduction error, scale leaking into child bones, and a read-back of the exported file. The rig is checked too: bone budget, bones per vertex, and skin weights that flip between neighbouring vertices (creases at fin roots).
- **Performance profiles.** `mobile_low`, `mobile`, `hero` set bone budget, bones per vertex and key tolerance; the rig shrinks to fit and says what it cut.
- **A viewer.** three.js page with playback, markers, per-clip checks and one-click MP4 export.

## Quick start

Needs Python 3 (tested on 3.12 and Blender 5.3's 3.13). No packages to install.

```
git clone https://github.com/derpyhsu/critter-rig.git
cd critter-rig
python -m critter_rig preview --kind fish --clips presets/clips examples/clips
python -m http.server 8765
```

Open <http://127.0.0.1:8765/viewer/>, pick a clip, press play. Built-in test creatures: `fish`, `fish_nodorsal`, `eel`, `snake`, `worm`. Legged ones for v0.2 (idle, walk, run, turn, hit, death, spawn, attack with planted feet; legs are found on real models too, tried on a scanned CC0 spider): `spider`, `spider_long`, `insect`, `crab`; see [`docs/spec-v0.2-legs.md`](docs/spec-v0.2-legs.md).

Your own model:

```
python -m critter_rig preview path/to/fish.glb
python -m critter_rig preview path/to/fish.glb --up y            # if it comes out lying on its side
python -m critter_rig preview path/to/fish.glb --profile mobile_low
python -m critter_rig preview path/to/spider.glb                  # legs are found on their own (--body auto)
```

Writes `out/<name>.glb`, `out/<name>.report.json` (checks and notes) and `out/<name>.creature.json` (markers). If a marker is red, edit its position in `creature.json` and rerun with `--creature out/<name>.creature.json`.

## Making a new motion

A clip is a list of tracks. This is the built-in swim:

```json
{
  "name": "swim",
  "fps": 30,
  "frames": 30,
  "loop": true,
  "tracks": [
    { "op": "wave", "axis": "yaw", "amp": 14, "cycles": 1, "wavelength": 1.1,
      "amp_profile": { "type": "power", "p": 1.6, "min": 0.15 } },
    { "op": "fin_flutter", "target": "fins", "amp": 18, "cycles": 2 }
  ]
}
```

```
python -m critter_rig validate my_clip.json                  # rules and schema
python -m critter_rig retime my_clip.json 1.5                # 50% slower, keeps the shape
python -m critter_rig preview --kind fish --clips presets/clips my_clips/
```

Every parameter is in [`schema/motion.schema.json`](schema/motion.schema.json) (editors autocomplete it via `"$schema"`).

### With an AI agent

[`skill/critter-rig/SKILL.md`](skill/critter-rig/SKILL.md) tells an agent such as Claude Code how to turn a request into a clip: write JSON only, validate before baking, show diffs, ask when a marker is uncertain or no building block fits. Clips in [`examples/clips/`](examples/clips) were made this way, with the original request kept in `description`:

| Clip | Request |
|---|---|
| `hit_recoil_whip` | Jolts back when hit, whips the tail twice on the way back |
| `torpedo_spin_dash` | Dashes forward spinning like a torpedo |
| `puffer_inflate` | Puffs up its belly like a pufferfish, holds, deflates |
| `swallow_bulge` | Swallows something; a bulge slides from head to tail |
| `standing_tango` | Stands up on its tail and dances a tango |
| `situps` | Lies belly-up and does five sit-ups, the last one a struggle |
| `breakdance_headspin` | Headstand, three turns of headspin, freeze |

## Performance

| Profile | Bones | Bones per vertex | Key tolerance | For |
|---|---|---|---|---|
| `mobile_low` | 10 | 2 | 0.6° | Schools of fish, many on screen |
| `mobile` (default) | 16 | 4 | 0.25° | Regular characters |
| `hero` | 32 | 4 | 0.1° | Bosses, close-ups |

Override with `--max-bones`, `--max-influences`, `--fin-bones`. When the budget is tight the rig cuts fins to one bone, merges dorsal/ventral fins into the spine, then shortens the spine, and lists each step in the report. Bone count is only one cost: vertex count, bones per vertex, creatures on screen and whether your engine skins on the GPU usually matter more.

## Limits

- One spine, or a short body with 2–5 pairs of legs (spiders, insects, crabs). No four-legged vertebrates, wings or jaws (a "bite" needs a mouth bone).
- Legged clips assume flat ground; the IK is baked into the clip.
- Skin weights are a distance-based preview. Fine for judging motion; production weights should come from Blender (planned).
- Small fins (e.g. thin ventral fins) can be missed; add them in `creature.json`.
- `.glb` (uncompressed) and `.obj` in; convert `.fbx` with Blender first.
- The root pivots at the body's centre, so spins on the head or tail are approximate.

## Blender

The code is plain Python and runs in Blender's own Python:

```
blender -b --python-expr "import sys; sys.path.insert(0, '.'); from critter_rig.cli import main; sys.exit(main(['preview', '--kind', 'fish']))"
blender -b --factory-startup --python tools/blender_check.py -- out/fish.glb
```

[`docs/blender-smoke-test.md`](docs/blender-smoke-test.md) is the checklist and the record of past runs. A Blender panel (drag markers, apply clips) is planned.

## Layout

```
critter_rig/core/       motion spec: schema, ops (one file each), curves, evaluation, key reduction
critter_rig/geometry/   mesh analysis, test creatures, rig, preview skinning
critter_rig/io/         .glb read/write, .obj read
critter_rig/pose.py     poses and glTF channels (incl. scale that does not leak to children)
critter_rig/checks.py   per-clip and rig checks
presets/clips/          8 built-in clips          examples/clips/   prompt-made clips
viewer/                 three.js viewer           tools/            Blender check script
tests/                  python -m unittest discover -s tests -t .
SPEC.md                 full design (Traditional Chinese)
```

## Contributing

Issues and ideas welcome, especially real models that break it (CC0 or your own). To add a building block, see "Ask the user when" in the skill file: one file in `critter_rig/core/ops/`, a loop test, then `python -m critter_rig schema`.

## License

[GPL-3.0](LICENSE), the same family as Blender, so the code can run inside Blender as an add-on. Animations and models you make with critter-rig are yours; the license covers the tool's code, not its output.
