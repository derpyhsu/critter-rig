"""Command line. Runs in plain Python and in Blender's Python:

    python -m critter_rig preview --kind fish
    python -m critter_rig preview path/to/model.glb --profile mobile_low
    python -m critter_rig validate presets/clips/*.json
"""

import argparse
import glob
import json
import os
import sys

from . import pipeline
from .core import clip as clipmod
from .geometry import cleanup, creatures
from .io import glb_read

OUT = os.path.join(pipeline.ROOT, "out")
SCHEMA = os.path.join(pipeline.ROOT, "schema", "motion.schema.json")


def _expand(paths):
    out = []
    for p in paths:
        hits = glob.glob(p)
        out.extend(sorted(hits) if hits else [p])
    return out


def cmd_validate(a):
    bad = 0
    for p in _expand(a.clips):
        try:
            with open(p, encoding="utf-8") as f:
                errs = clipmod.validate(json.load(f))
        except (OSError, ValueError) as e:
            errs = [str(e)]
        if errs:
            bad += 1
            print(f"FAIL {p}")
            for e in errs:
                print(f"  - {e}")
        else:
            print(f"ok   {p}")
    return 1 if bad else 0


def cmd_retime(a):
    with open(a.clip, encoding="utf-8") as f:
        clip = json.load(f)
    out = clipmod.retime(clip, a.factor)
    if a.name:
        out["name"] = a.name
    errs = clipmod.validate(out)
    if errs:
        print("FAIL retimed clip:")
        for e in errs:
            print(f"  - {e}")
        return 1
    path = a.out or a.clip
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(clipmod.dumps(out))
    print(f"ok   {path}  frames {clip['frames']} -> {out['frames']}")
    return 0


def cmd_schema(a):
    text = clipmod.json_schema_text()
    if a.check:
        with open(SCHEMA, encoding="utf-8") as f:
            same = f.read() == text
        print("schema is up to date" if same else "schema is stale: run `python -m critter_rig schema`")
        return 0 if same else 1
    os.makedirs(os.path.dirname(SCHEMA), exist_ok=True)
    with open(SCHEMA, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(f"wrote {os.path.relpath(SCHEMA)}")
    return 0


def cmd_make(a):
    mesh, truth = creatures.make(a.kind)
    out = a.out or os.path.join(OUT, f"{a.kind}.obj")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"# critter-rig test creature: {a.kind} (Z up, head toward -Y)\n")
        for p in mesh.positions:
            f.write("v %.6f %.6f %.6f\n" % p)
        for t in mesh.triangles:
            f.write("f %d %d %d\n" % (t[0] + 1, t[1] + 1, t[2] + 1))
    with open(os.path.splitext(out)[0] + ".truth.json", "w", encoding="utf-8") as f:
        json.dump(truth, f, indent=2)
    print(f"wrote {out} and its .truth.json")
    return 0


def cmd_analyze(a):
    mesh = glb_read.load_model(a.model, up=a.up)
    mesh, dropped = cleanup.main_part(mesh)
    an = pipeline.analyze_model(mesh, a.body)
    if dropped:
        an.notes.insert(0, dropped)
    cj = an.creature_json(mesh.name)
    out = a.out or os.path.splitext(a.model)[0] + ".creature.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(cj, f, indent=2, ensure_ascii=False)
    th = pipeline.load_thresholds()
    low = pipeline.low_confidence(an.markers, th)
    print(f"wrote {out}: {len(an.markers)} markers, body length {an.body_length:.3f}")
    for n in an.notes:
        print(f"  note: {n}")
    if low:
        print("  low confidence (check these): " + ", ".join(low))
    return 0


def cmd_profiles(a):
    with open(pipeline.DEFAULT_THRESHOLDS, encoding="utf-8") as f:
        raw = json.load(f)
    for name, p in raw["profiles"].items():
        mark = "*" if name == raw.get("profile") else " "
        print(f"{mark} {name:11s} bones<={p['bones']['max']:<3d} influences<={p['skin']['max_influences']} "
              f"keys±{p['keys']['reduce_tolerance_deg']}°  {p.get('description', '')}")
    return 0


def cmd_preview(a):
    th = pipeline.load_thresholds(a.thresholds, a.profile, a.max_bones, a.max_influences)
    name = a.kind or os.path.splitext(os.path.basename(a.model))[0]
    out = a.out or os.path.join(OUT, f"{name}.glb")
    report = pipeline.run(out, model=a.model, kind=a.kind, creature=a.creature,
                          clip_paths=a.clips, th=th, use_truth=a.use_truth,
                          fin_bones=a.fin_bones, up=a.up, strict=a.strict, body=a.body)
    base = os.path.splitext(out)[0]
    with open(base + ".creature.json", "w", encoding="utf-8") as f:
        json.dump(report["creature"], f, indent=2, ensure_ascii=False)
    if report.get("stopped"):
        print("stopped: low-confidence markers: " + ", ".join(report["low_confidence"]))
        print(f"fix them in {base}.creature.json (or in Blender) and run again with --creature")
        return 2
    with open(base + ".report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    _index(out)
    print(f"{'OK  ' if report['ok'] else 'FAIL'} {out}  ({report['bytes'] // 1024} KB, profile {th['profile']}, "
          f"{len(report['bones'])} bones, {report['vertices']} vertices)")
    for k, v in report["rig_checks"].items():
        print(f"  {'ok  ' if v['ok'] else 'FAIL'} {k}: {v['value']}")
    for c in report["clips"]:
        fails = [k for k, v in c["checks"].items() if not v["ok"]]
        status = "ok  " if not fails else "FAIL"
        extra = f"  failed: {', '.join(fails)}" if fails else ""
        skipped = f"  skipped: {', '.join(c['skipped'])}" if c["skipped"] else ""
        print(f"  {status} clip {c['name']:12s} {c['frames']:3d}f {c['keys']:5d} keys{extra}{skipped}")
    if report["low_confidence"]:
        print("  low-confidence markers: " + ", ".join(report["low_confidence"]))
    for n in report["notes"]:
        print(f"  note: {n}")
    return 0 if report["ok"] else 1


def _index(out):
    d = os.path.dirname(os.path.abspath(out))
    if os.path.abspath(d) != os.path.abspath(OUT):
        return
    files = sorted(f for f in os.listdir(d) if f.endswith(".glb"))
    with open(os.path.join(d, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"files": files}, f, indent=2)


def _console_safe():
    """Windows consoles often use a legacy code page: keep output readable."""
    enc = (getattr(sys.stdout, "encoding", None) or "").lower()
    if enc.replace("-", "") != "utf8":
        import builtins
        table = str.maketrans({"°": " deg", "→": "->", "±": "+/-", "×": "x"})
        real = builtins.print

        def safe(*args, **kw):
            real(*(str(x).translate(table).encode(enc or "ascii", "replace").decode(enc or "ascii")
                   for x in args), **kw)
        globals()["print"] = safe


def main(argv=None):
    _console_safe()
    ap = argparse.ArgumentParser(prog="critter_rig", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("preview", help="model -> markers -> rig -> clips -> .glb (preview weights)")
    p.add_argument("model", nargs="?", help=".glb or .obj")
    p.add_argument("--kind", choices=sorted(creatures.KINDS), help="use a built-in test creature")
    p.add_argument("--creature", help="creature.json with markers (skips analysis)")
    p.add_argument("--clips", nargs="+", help="clip files or folders (default: presets/clips)")
    p.add_argument("--out", help="output .glb (default: out/<name>.glb)")
    p.add_argument("--profile", help="performance profile from thresholds.json")
    p.add_argument("--max-bones", type=int, help="override the profile's bone budget")
    p.add_argument("--max-influences", type=int, choices=(1, 2, 3, 4), help="bones per vertex")
    p.add_argument("--fin-bones", type=int, default=1, help="bones per fin chain (budget allowing)")
    p.add_argument("--thresholds", help="thresholds.json path")
    p.add_argument("--use-truth", action="store_true", help="built-in creatures: skip analysis")
    p.add_argument("--up", choices=("z", "y"), default="z", help=".obj up axis")
    p.add_argument("--strict", action="store_true", help="stop when markers are low confidence")
    p.add_argument("--body", choices=pipeline.BODIES, default="auto",
                   help="auto: four feet on the ground (a dog), else legs (spiders, insects), else one spine "
                        "for a long body (fish), else the generic trunk-and-limbs rig (any other shape)")
    p.set_defaults(fn=cmd_preview)

    p = sub.add_parser("analyze", help="place markers on a model -> creature.json")
    p.add_argument("model")
    p.add_argument("--out")
    p.add_argument("--up", choices=("z", "y"), default="z")
    p.add_argument("--body", choices=pipeline.BODIES, default="auto")
    p.set_defaults(fn=cmd_analyze)

    p = sub.add_parser("validate", help="check clip JSON files")
    p.add_argument("clips", nargs="+")
    p.set_defaults(fn=cmd_validate)

    p = sub.add_parser("retime", help="make a clip slower (>1) or faster (<1)")
    p.add_argument("clip")
    p.add_argument("factor", type=float)
    p.add_argument("--out", help="default: overwrite the clip")
    p.add_argument("--name", help="new clip name")
    p.set_defaults(fn=cmd_retime)

    p = sub.add_parser("schema", help="write schema/motion.schema.json from the op definitions")
    p.add_argument("--check", action="store_true", help="fail if the file is stale")
    p.set_defaults(fn=cmd_schema)

    p = sub.add_parser("make", help="write a built-in test creature as .obj")
    p.add_argument("kind", choices=sorted(creatures.KINDS))
    p.add_argument("--out")
    p.set_defaults(fn=cmd_make)

    p = sub.add_parser("profiles", help="list performance profiles")
    p.set_defaults(fn=cmd_profiles)

    a = ap.parse_args(argv)
    if a.cmd == "preview" and bool(a.model) == bool(a.kind):
        ap.error("preview needs a model path or --kind (not both)")
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
