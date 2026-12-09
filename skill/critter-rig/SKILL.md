---
name: critter-rig
description: Rig and animate a non-humanoid creature (fish, eel, snake, worm, spider, insect, crab, centipede) from a model, and turn a plain-language motion request into a clip JSON. Use when the user gives a creature model, asks for a new animation ("被打到往後縮", "游快一點"), or asks to change an existing clip (slower, bigger, fewer bones).
---

# critter-rig

Model → markers → rig → clips → .glb. You write JSON; the code does the rest.

## Rules

1. **Write JSON only.** Add or edit `clips/*.json` (or `examples/clips/`) and `creature.json`. Never write keyframes with `bpy`, never edit the `.glb`.
2. **Validate before baking.** `python -m critter_rig validate <clip>` must print `ok` before you run `preview`.
3. **Save tokens.** Read `out/<name>.report.json` → `ok`, then only the failing `checks`. Look at the viewer only when the question is how it looks.
4. **Put the user's words in `description`.** The source prompt stays with the clip.
5. **Do not change the profile or bone budget unless asked.** Bones, influences and key tolerance are performance decisions (see below).

## Commands

```
python -m critter_rig preview <model.glb|.obj> [--clips DIR...] [--profile mobile_low|mobile|hero]
python -m critter_rig preview --kind fish|eel|snake|worm|fish_nodorsal     # built-in test creatures
python -m critter_rig preview --kind spider|spider_long|insect|crab          # legged (v0.2): presets/legged/
python -m critter_rig preview <model> --body auto|fish|legged                # auto finds legs (>= 6) or falls back to one spine
python -m critter_rig validate <clip.json>...
python -m critter_rig retime <clip.json> <factor> [--out F] [--name N]      # 1.5 = slower
python -m critter_rig analyze <model> --out creature.json                   # markers only
python -m critter_rig profiles
python -m unittest discover -s tests -t .
```

Viewer: serve the repo root (`python -m http.server 8765`) and open `/viewer/?file=<name>.glb&clip=<clip>`. `&clip=rest` shows the markers; red = below confidence 0.7.

## Prompt → clip

Read `schema/motion.schema.json` for the parameters. The ops:

| op | does | typical words |
|---|---|---|
| `wave` | traveling S-wave along a chain | 游、擺動、甩尾 (`span: [0.5, 1]` = tail only) |
| `fin_flutter` | fins beat | 鰭、划水 |
| `translate` | move root (BL units) | 往後縮、衝、彈開 |
| `rotate` | turn root | 轉頭、回頭 |
| `scale` | squash/stretch | 被打扁、膨脹、出生 |
| `shake` | seeded jitter, decays | 被打到、發抖 |
| `curl` | bend whole chain into a C | 縮成一團、轉彎 |
| `roll` | roll about body axis | 翻肚、死亡 |
| `bulge` | swell part of the spine; `to` makes the bulge slide | 鼓肚子、河豚、吞東西、呼吸起伏 |
| `gait` | legged only: feet step, plant and slide back (IK baked); `pattern`, `direction`, `stride`, `lift`, `duty` | 走、跑、爬、轉身、後退 |
| `body_bob` | body rises, sways or nods while planted feet stay put | 呼吸、待機、緊張地晃 |
| `reach` | legged only: move feet to an `offset` (BL, x = outward); `follow` 1 rides with the body, 0 stays in the world | 舉腳、示威、揮腳、攻擊、挪一隻腳 |
| `leg_curl` | legged only: fold legs in, knees up; folded legs ride with the body; `spread` 0 folds them along the body | 死掉縮腳、嚇到縮起來、空降時收腳 |
| `knee_turn` | legged only: turn knees toward the belly (a creature on its back) | 翻肚、四腳朝天、仰躺掙扎 |
| four-legged | a dog, a cat, a lizard: legs `leg_L1/R1` front, `leg_L2/R2` hind; the body line runs nose (u 0) → neck → back → tail tip (u 1): tail ≈ `span: [0.78, 1]`, head and neck ≈ `[0, 0.3]`. `gait` `pattern`: `walk4` (one foot at a time, duty ≥ 0.7), default = trot, `gallop` (duty 0.5). Head and neck bends do not move the body. Presets: `presets/quadruped/` | 走、小跑、奔跑、搖尾巴、撲咬 |
| `limbs` targets | generic shapes (a slime, a plant, an octopus, anything that is not a long body or a body on legs): `limbs` = every limb, `limb_01`.. one. `curl` with `limbs` bends each limb by the whole angle; `wave` `stagger` (degrees) moves limbs one after another. On an upright trunk `yaw` sways side to side, `pitch` leans front/back; on a limb `pitch` raises or drops it. Presets: `presets/generic/` | 觸手擺動、葉子搖、史萊姆彈跳 |
| `look` | legged, body split at its joints (insects, four-legged): turn (`yaw`) or nod (`pitch`) the head about the neck, body still | 轉頭、東張西望、點頭、低頭看 |
| humanoid | a person in a T- or A-pose: arms `leg_L1/R1` (held, hang at the sides at rest), legs `leg_L2/R2` (flat feet); body line top of head (u 0) → pelvis (u 1). Body bones: `pitch` bend forward/back, `yaw` bend sideways, `roll` twist; `look` `yaw` turns the head. `gait` `swing` swings the arms with the opposite leg. Fingers (when the hands have gaps between them): `finger_L1`.. (1 = thumb), targets `fingers`, `fingers_L`, `fingers_R`. Walks and runs are in place: move the object at the reported `bl_per_s`. Presets: `presets/humanoid/` (idle, walk, run, wave, punch) | 走路、跑步、揮手、轉頭、出拳 |
| `rear_up` | legged: stand up on the hind legs; the hind roots stay put on any model; other legs fold paws in front of the chest, the tail lifts off the floor. `angle` 90 upright, 65 begging, 45 a rearing horse; `crouch` bends the hind legs | 站起來、討東西、馬抬前腳、熊站起來、用後腳跳舞 |
| `sit` | legged: sit down; tips up about the shoulders, front legs straight, rump down, hind feet slide in. `angle` 0 = as far as this body allows | 坐下、坐著等、坐著舉手 |
| `bow` | legged: play bow / curtsy; chest down near the floor, hips up, all feet planted. `angle` 0 = as low as this body allows | 鞠躬、伸懶腰、邀玩 |
| `grip` | humanoid fingers: curl into a fist; `angle` 75 default, negative opens the hand wide; no-op without fingers | 握拳、張開手、抓東西 |
| `lie_down` | legged: lie on the belly; body sinks on bending legs, then the legs tuck under | 趴下、躺下休息 |

Words → numbers:

| request | change |
|---|---|
| 慢一點 / 快一點 | `retime <clip> 1.5` / `0.7` (keeps `cycles` and amplitudes) |
| 大力一點 / 小一點 | `amp`, `angle`, `amount` × 1.3–1.5 / × 0.7 |
| 甩 N 下 | `cycles: N` inside that `at` window |
| 只有尾巴 | `span: [0.5, 1]`, `amp_profile: {"type":"power","p":1.3}` |
| 彈回來 | `return: true`, `return_curve: "back_out"` or `"elastic_out"` |
| 循環 | `loop: true`; periodic ops need `cycles`, whole-clip `at`, no `decay`/`envelope`; others `return: true` |

A wave that starts mid-clip needs `envelope.in` (≥ 3 frames) or it pops.

Set to music: put `"bpm": 128` on the clip and write `frames`, every `at`, `return_at` and `envelope` in beats (fractions fine: `[7.5, 8]`); they turn into frames at `fps × 60 / bpm` when the clip loads. A clip that ends in a new pose (sat down, lying) uses `"root_policy": "free"`.

Legged creatures (`presets/legged/`: idle, walk, run, turn_left, turn_right, hit, death, spawn, attack):

- Leg targets: `legs`, `legs_L`/`legs_R`, `legs_front`/`legs_back` (first/last pair), `legs_fore`/`legs_hind` (front/back half), `group_A`/`group_B`, or one leg `leg_L1`, `leg_R2`… (pairs counted from the head; held limbs such as claws come first). Legs a creature lacks are skipped and listed.
- Any leg no op moves stays planted; the body can bob, turn, get hit and the knees take it up. IK is baked into plain bone keys.
- 先做別的再走（往後一縮再逃走、張望一下再衝）→ give `gait` an `at` window (non-loop clips); the steps ease in and out and the report's `travel.frames` says when the object moves.
- How far a leg moves: `reach` offsets are in BL by default, and a spider's leg is over 1 BL long while a centipede's is 0.05. For a raised leg that reads on any creature use `"units": "leg"`: `[0, 0, 0.3]` lifts each foot by 30% of its own leg (a visible lift is 0.25–0.5; a strike forward is about `[0, -0.5, 0.1]`). Check the side view before you settle for a small number: a clip can pass every check and barely move.
- 走快一點 → more `cycles` or a shorter clip; 步伐大一點 → `stride` (too long fails `leg_reach`); 跑 → `duty` 0.5. `pitch` angle < 0 = nose up.
- `in_place` (default): the report's `travel` gives `bl_per_s` / `deg_per_s` for the engine to move the object at. `root_policy: "free"`: the root really walks or turns.
- Leg checks: `foot_slip`, `ground_penetration` (feet and knees), `leg_reach`, `knee_flip`, `leg_cross`, `body_ground`, `airborne`, `knee_angle`. A body that rolls over must stay on the ground (tip onto a side, then the back): fold the legs it lands on with `spread` 0 and `knee_turn` them so the knees clear the floor.
- Body motion too big for the legs is scaled down frame by frame, only where the feet would lose the floor and only the part to blame (root or body bones); the report's `body_fitted` says how far and in how many frames. Big poses on four legs go through `rear_up`, `sit`, `bow`, `lie_down`: they keep the feet planted on every model, so prefer them to hand-tuned `rotate` + `translate`.
- The pipeline keeps the creature on the ground for you: when no foot is planted it rests on its lowest point, and the body is never pushed into the floor (report: `settled_bl`). So don't tune `translate` heights per creature to make a fall land. Jumps and drops from the air: set `"airborne": true` on the clip, or settling pulls it back down.
- Insects with room in the bone budget get a body bone per segment (head, prothorax, thorax, abdomen; the report notes it). Rear up = `rotate` root pitch (negative, nose up) plus a `curl` pitch on `span` [0.7, 1] to keep the abdomen level. Spiders and crabs keep two body bones; `look` does nothing on them.
- Limbs held off the ground in the model (claws, a mantis's front legs) are listed in the report notes: they ride with the body and `gait` skips them. Move them with `reach` (wave a claw, snap) or `leg_curl`.
- Strides, turns and raised legs are fitted to each leg's reach automatically (the report says so). Body moves (translate, rotate, shake) are not: on short or straight legs keep them small.

After a change, show the user the diff, not the whole file.

## Ask the user when

- A marker is below confidence and not confirmed: name it, show `?clip=rest`, ask them to drag it in Blender (or edit `creature.json`). A worm's head/tail and up cannot be guessed from shape.
- A check fails and parameter changes did not fix it in two tries.
- The request needs something no op does (e.g. legs, a jaw). Explain why, propose a new op with its parameters, and build it only after a yes: one file in `critter_rig/core/ops/`, import it in `ops/__init__.py`, add its loop case in `tests/test_core.py`, run `python -m critter_rig schema`.

## Performance

Bones are one cost, not the only one. In order of usual impact on mobile: number of creatures on screen × vertices × influences per vertex; whether the engine skins on the GPU and pauses off-screen animation; then bone count and key count.

- `--profile mobile_low` (10 bones, 2 influences, 0.6° keys) for schools and small enemies; `mobile` default; `hero` for close-ups.
- Override: `--max-bones`, `--max-influences`, `--fin-bones`. Clips do not change: ops work on `u` (0 head → 1 tail), so the same clip fits 6 or 20 spine bones.
- The report's `notes` say what the budget cut (fins to 1 bone, dorsal/ventral merged, spine shortened).

## Limits

- One spine, or a body with paired legs, from 2–5 pairs up to a centipede's twenty-odd; four-legged animals (walk, trot, gallop); any other shape gets a generic trunk-and-limbs rig (moves, but humanoids do not walk yet). No wings or jaws yet.
- Flat ground only; slopes need engine-side IK on top of the baked clip.
- Preview weights are distance-based; final weights come from Blender bone heat.
- Small fins (e.g. a thin ventral fin) can be missed; add them by hand.
