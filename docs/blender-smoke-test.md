# Blender smoke test

Run this on a computer that has Blender (4.2 LTS or newer). Nothing here needs `pip`.
Write down the Blender version and OS, and any line that fails.

## 1. Code runs in Blender's Python

```
cd critter-rig
blender -b --python-expr "import sys, unittest; sys.path.insert(0, '.'); r = unittest.main(module=None, argv=['x', 'discover', '-s', 'tests', '-t', '.'], exit=False); sys.exit(0 if r.result.wasSuccessful() else 1)"
```

- [ ] All tests pass (same count as plain `python -m unittest discover -s tests -t .`).
- If only `DeterminismTest` fails, it starts a child process with `sys.executable`, which in Blender may not be a plain Python. Note the value of `sys.executable` and carry on.

## 2. CLI makes files

```
blender -b --python-expr "import sys; sys.path.insert(0, '.'); from critter_rig.cli import main; sys.exit(main(['preview', '--kind', 'fish']))"
```

- [ ] `out/fish.glb` and `out/fish.report.json` exist; report `ok: true`.

## 3. Import the .glb into Blender

File → Import → glTF 2.0 → `out/fish.glb`, default settings, except: in Blender 4.2 and
later tick **Bones → Disable Bone Shape**. Otherwise every bone is drawn as a sphere (a
custom shape from an extra `Icosphere` object) instead of Blender's usual pointed bones.
glTF stores no bone lengths, so the importer guesses them; how long a bone is drawn has no
effect on the animation or the skin.

Use an empty scene (File → New, or delete everything first). Blender renames a second
import's actions to `swim.001` and so on, and every creature uses the same bone names,
so picking a clip by name can play another creature's clip on this one. A small fish's
clip on a large model looks like a stretched body.

- [ ] One armature, one mesh. Bone count matches `bones` in the report.
- [ ] Fish faces −Y (Blender front view shows the head), back up.
- [ ] Action list has `swim idle turn_left turn_right dash hit death spawn`.
- [ ] Play `swim`: S-wave, tail moves most, no mesh tearing at fins.
- [ ] Play `death`: rolls belly up, does not jump at the end.
- [ ] Pose mode, rotate `spine_05` about its local Z: body bends sideways (local Z is up).

## 4. Export back out

File → Export → glTF 2.0 with: Animation ✓, Sampling Rate 1, Always Sample Animations ✓, Optimize Animation Size off.

- [ ] Re-import the export: `swim` still loops without a hitch.

## 5. A real model (not company assets)

Use a CC0 fish, for example from Poly Haven or Quaternius.

```
python -m critter_rig preview path/to/fish.glb
```

- [ ] Note which markers came out red and how far off the others are.
- [ ] If the model is Y-up and the result is sideways, try `--up y` and note it.

Send back: the report JSON, a screenshot of the viewer at `?clip=rest`, and any failing lines above.

## Automated part of step 3

```
blender -b --factory-startup --python tools/blender_check.py -- out/fish.glb
```

Imports the file in an empty scene and prints bone count, action names, the
channels each action keys, and the skinned mesh size at a few frames.

## Results

| Date | Blender | OS | Step 1 | Step 2 | Step 3 (script) | Notes |
|---|---|---|---|---|---|---|
| 2026-12-07 | 5.3.0 (Python 3.13.13) | Windows 10 | 49/49 pass (50 after fix) | ok | 1 armature, 15 bones, 13 actions; head at −Y, up +Z; bulge sizes match the three.js viewer | Found: clips without scale/translation keys kept the previous clip's bulge. Fixed by giving every clip the same translation/scale channels. Viewport, re-export (step 4) and a real model (step 5) not done yet. Blender's importer adds an `Icosphere` mesh as the bone display shape. |
| 2026-12-07 | 5.0.1 (Python 3.11.13) | Windows 10 (19041) | 53/53 pass | ok, weight_gradient 31.9/45 | 1 armature, 15 bones, 8 actions; head at −Y, up +Z | At 94d488e. Step 3 by script with all 16 clips: bone names match the report, switching between 8 clips leaves no residual pose, puffer_inflate length ratio 1.006. Step 4 (Animation ✓, Sampling Rate 1, Always Sample ✓, Optimize off): 16 actions survive, swim frame 0 = frame 30, wrap step 0.127 vs median 0.121 (no hitch). Fin-root fix vs ccb0c42, max triangle stretch: swim 3.0→1.8, puffer_inflate 11.7→5.2, torpedo_spin_dash 6.7→2.9, breakdance_headspin 7.6→3.9; tail-fin root folds gone. Still seen: dorsal fin front root pulls during puffer_inflate; a thin dark line on the body in death and standing_tango, unchanged by the fix (looks like the pectoral fin lying flat, not confirmed). Step 5 (real model) not done. |
| 2026-12-07 | 5.0.1 (Python 3.11.13) | Windows 10 (19041) | – | – | – | Step 5 at 221316c, real model: CC0 Grass Puffer (*Takifugu niphobles*) by ffish.asia / floraZia.com on Sketchfab, a photogrammetry scan in 12 meshes, one of them a 24-vertex reference cube. Raw (444k vertices): `preview` did not finish within 3 minutes and printed no progress. Prepared in Blender (cube removed, parts joined, merged by distance, decimated to 8,172 vertices): `preview` 14 s, ok, 13 bones. The model lay along X; head, tail and up still came out right (up confidence 0.75). Red: mk_fin_D_root and mk_fin_D_tip (0.60). Not found: the anal fin and the small pectoral fins, so 4 clips skip their fin tracks. weight_gradient 41.0/45. puffer_inflate at its peak: width ×1.68, height ×1.48, length ×0.99. A 20% stretch seen first was the built-in fish's clip played on this model (see the note in step 3). |
