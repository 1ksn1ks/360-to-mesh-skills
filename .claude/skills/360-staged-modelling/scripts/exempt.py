#!/usr/bin/env python3
"""exempt.py - record a deliberate exception to one rule on named objects, so it is shown, never silent.

    python3 exempt.py --building wiki/b01 --object b01_roof_N --object b01_roof_S --rule pitch \
                      --reason "saltbox: photo 00123 shows the long north slope" [--by NAME] [--blender PATH]
    python3 exempt.py --building wiki/b01 --list
    python3 exempt.py --building wiki/b01 --object b01_roof_N --rule pitch --remove

The exception is the object's custom property logic_exempt = "rule: reason [by NAME, DATE]; rule2: ..." in the
building's newest .blend. The script opens that file in Blender (headless), adds, replaces or removes the rule,
and saves a NEW version with save_new.py (the old one stays). mesh_check prints every exemption as an EXEMPT line
and the artifact gate lists them as warnings, so each one is in the report with its reason.

Rules: the roof_logic rules (ridge, pitch, level, eave, gable, stretch, overlap, mirror, downpipe), mesh_check's
inside_out, and support. A reason is required; an unknown rule or object name is an error. Exit 0 = saved (or
listed), 1 = error.
support skips only the part's contact test (terrain and roof meeting). The part stays in the photo cover and the
two-photo evidence rule. It is valid only on a wall, post, base or roof: on a window, door, opening or any part with
no contact test it fails as an invalid waiver (support.waiver_problem, docs/research/shell-fit-and-infill-support.md).
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RULES = ("ridge", "pitch", "level", "eave", "gable", "stretch", "overlap", "mirror", "downpipe", "inside_out",
         "support")


def merge(text, rule, reason, remove=False):
    """logic_exempt text with one rule added, replaced or removed (order kept)."""
    items = []
    for chunk in re.split(r"[;\n]", str(text or "")):
        if ":" in chunk:
            k, v = chunk.split(":", 1)
            if k.strip() and k.strip().lower() != rule:
                items.append((k.strip().lower(), v.strip()))
    if not remove:
        items.append((rule, reason))
    return "; ".join(f"{k}: {v}" for k, v in items)


def newest_blend(bdir):
    bdir = Path(bdir)
    blends = sorted(set(bdir.glob("*.blend")) | set(bdir.glob("blends/*.blend")), key=lambda p: p.stat().st_mtime)
    return blends[-1] if blends else None


def prefix_of(blend):
    m = re.match(r"^(.*)_v\d+$", blend.stem)
    return m.group(1) if m else blend.stem


def in_blender(job):
    """runs inside Blender: apply the job, save a new version, print a JSON result line."""
    import bpy
    sys.path.insert(0, str(HERE))
    out = {"listed": {}, "changed": [], "error": None, "saved": None}
    for ob in bpy.data.objects:
        if "logic_exempt" in ob.keys():
            out["listed"][ob.name] = str(ob["logic_exempt"])
    if job.get("list"):
        print("EXEMPT_JSON " + json.dumps(out))
        return
    missing = [n for n in job["objects"] if n not in bpy.data.objects]
    if missing:
        out["error"] = f"no object(s) named {', '.join(missing)} in {bpy.data.filepath}"
        print("EXEMPT_JSON " + json.dumps(out))
        return
    for n in job["objects"]:
        ob = bpy.data.objects[n]
        ob["logic_exempt"] = merge(ob.get("logic_exempt", ""), job["rule"], job["reason"], job["remove"])
        if not ob["logic_exempt"]:
            del ob["logic_exempt"]
        out["changed"].append(n)
    import save_new
    out["saved"] = save_new.save(job["dir"], job["prefix"])
    print("EXEMPT_JSON " + json.dumps(out))


def main(argv=None):
    if "--" in sys.argv and argv is None:                   # inside Blender
        in_blender(json.loads(sys.argv[sys.argv.index("--") + 1]))
        return 0
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--building", required=True, help="building folder, e.g. wiki/b01")
    ap.add_argument("--object", action="append", default=[], help="object name (repeat for several)")
    ap.add_argument("--rule", choices=RULES)
    ap.add_argument("--reason", default="", help="why the photos show this (required unless --remove/--list)")
    ap.add_argument("--by", default=os.environ.get("USER") or os.environ.get("USERNAME") or "")
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--blender", default=os.environ.get("BLENDER") or "blender")
    a = ap.parse_args(argv)
    blend = newest_blend(a.building)
    if blend is None:
        print(f"exempt: no .blend in {a.building}")
        return 1
    if not a.list:
        if not a.object or not a.rule:
            ap.error("--object and --rule are required (or --list)")
        if not a.remove and not a.reason.strip():
            ap.error("--reason is required: say what the photos show")
    stamp = datetime.date.today().isoformat()
    reason = f"{a.reason.strip()} [by {a.by or '?'}, {stamp}]"
    job = {"list": a.list, "objects": a.object, "rule": a.rule, "reason": reason, "remove": a.remove,
           "dir": str(blend.parent), "prefix": prefix_of(blend)}
    r = subprocess.run([a.blender, "-b", str(blend), "--python", str(Path(__file__).resolve()), "--", json.dumps(job)],
                       capture_output=True, text=True)
    line = next((ln for ln in (r.stdout + r.stderr).splitlines() if ln.startswith("EXEMPT_JSON ")), None)
    if line is None:
        print(f"exempt: Blender gave no result (exit {r.returncode}): {(r.stderr or r.stdout)[-400:]}")
        return 1
    res = json.loads(line[len("EXEMPT_JSON "):])
    if res["error"]:
        print("exempt:", res["error"])
        return 1
    if a.list:
        for n, t in sorted(res["listed"].items()):
            print(f"{n}: {t}")
        print(f"exempt: {len(res['listed'])} object(s) with exemptions in {blend.name}")
        return 0
    print(f"exempt: {'removed' if a.remove else 'set'} {a.rule} on {', '.join(res['changed'])} -> {res['saved']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
