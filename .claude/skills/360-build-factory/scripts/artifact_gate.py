#!/usr/bin/env python3
"""artifact_gate.py - mechanical "is this building really done?" gate (stdlib only).

A building may only be marked DONE when its folder holds ALL required artifacts:
  section*          point-cloud cross-sections
  grid*             numbered 1 m metric wall grids
  critic* or fit*   outline-fit / critic pass
  sbs*              tight-framed side-by-side overlays (photo | model | blend)
  walk*             full walk-around sheets
  >= 3 versioned .blend files
  >= 12 QA images (jpg/jpeg/png/webp) in qa/
  HANDOFF.md with all 5 fields, each non-empty
(closeup*/parts* images are reported as a warning; --strict makes them required.)
Names are matched case-insensitively as substrings of the file name, searched in qa/ (recursively)
and the building folder's top level. .blend files: <dir>/*.blend and <dir>/blends/*.blend.

Usage:  artifact_gate.py BUILDING_DIR [--min-blends 3] [--min-qa 12] [--photos N] [--strict] [--json]
Exit:   0 pass, 1 fail (report lists exactly what is missing), 2 usage error
"""
import argparse
import json
import re
import sys
from pathlib import Path

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp"}
HANDOFF_FIELDS = [
    ("current_blend", "current .blend path", re.compile(r"\.blend|current\s+version|current\s+\.?blend", re.I)),
    ("rebuild_order", "script rebuild order", re.compile(r"rebuild|script\s+order|script\s+rebuild", re.I)),
    ("locked_params", "locked parameters and why", re.compile(r"locked|lock\b", re.I)),
    ("next_step", "exact next step", re.compile(r"next\s+step", re.I)),
    ("qa_images", "QA image list", re.compile(r"qa\s+image|qa\s+list|qa\s+images", re.I)),
]


PLACEHOLDER_RE = re.compile(r"<(?!=)[^<>\n]*>")


def has_content(body):
    """True if the field has real content after removing <placeholders> and a 'Status:' label."""
    b = PLACEHOLDER_RE.sub("", body)
    b = re.sub(r"(?i)status\s*:", "", b)
    b = re.sub(r"(?m)^\s*(\d+[.)]|[-*])\s*", "", b)
    return len(re.sub(r"[^A-Za-z0-9]", "", b)) >= 3


def handoff_missing(path):
    """Return list of human-readable problems with HANDOFF.md ([] = complete)."""
    if not path.exists():
        return ["HANDOFF.md is missing (5 fields: current .blend, script rebuild order, locked params + why, exact next step, QA image list)"]
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    marks = []
    for i, line in enumerate(lines):
        s = line.strip()
        if not s or not (s.startswith("#") or re.match(r"^(\d+[.)]|\*\*|[-*]\s*\*\*)", s)):
            continue
        for key, _label, rx in HANDOFF_FIELDS:
            if rx.search(s) and not any(m[1] == key for m in marks):
                marks.append((i, key))
                break
    marks.sort()
    bodies = {}
    for k, (i, key) in enumerate(marks):
        end = marks[k + 1][0] if k + 1 < len(marks) else len(lines)
        body = re.sub(r"<!--.*?-->", "", "\n".join(lines[i + 1:end]), flags=re.S)
        tail = lines[i].split(":", 1)[1] if ":" in lines[i] else ""
        bodies[key] = body + " " + tail
    problems = []
    for key, label, _rx in HANDOFF_FIELDS:
        if key not in bodies:
            problems.append(f"HANDOFF.md lacks field: {label}")
        elif not has_content(bodies[key]):
            problems.append(f"HANDOFF.md field is empty: {label}")
    return problems


def check_building(bdir, min_blends=3, min_qa=12, strict=False):
    bdir = Path(bdir)
    qa = bdir / "qa"
    qa_files = [p for p in qa.rglob("*") if p.is_file()] if qa.is_dir() else []
    top_files = [p for p in bdir.glob("*") if p.is_file()] if bdir.is_dir() else []
    names = [p.name.lower() for p in qa_files + top_files]
    imgs = [p for p in qa_files if p.suffix.lower() in IMG_EXT]
    blends = sorted(set(bdir.glob("*.blend")) | set(bdir.glob("blends/*.blend")))

    def has(*subs):
        return any(any(s in n for s in subs) for n in names)

    checks = {
        "section": has("section"),
        "grid": has("grid"),
        "critic": has("critic", "fit"),
        "sbs": has("sbs"),
        "walk": has("walk"),
        "closeup": has("closeup", "close_up", "parts"),
        "blends": len(blends),
        "qa_images": len(imgs),
    }
    hand_problems = handoff_missing(bdir / "HANDOFF.md")
    checks["handoff"] = not hand_problems

    missing = []
    if not checks["section"]:
        missing.append("point-cloud cross-sections (qa/section_*.jpg)")
    if not checks["grid"]:
        missing.append("metric 1 m wall grids (qa/grid_*.jpg via grid.py)")
    if not checks["critic"]:
        missing.append("outline-fit critic pass (qa/*critic*.jpg or qa/*fit*.jpg)")
    if not checks["sbs"]:
        missing.append("tight-framed side-by-side overlays (qa/sbs_*.jpg via sbs.py)")
    if not checks["walk"]:
        missing.append("full walk-around sheet (qa/walk_*.jpg via views.py)")
    if len(blends) < min_blends:
        missing.append(f"at least {min_blends} versioned .blend files via save_new.py (currently {len(blends)})")
    if len(imgs) < min_qa:
        missing.append(f"at least {min_qa} QA images in qa/ (currently {len(imgs)})")
    missing.extend(hand_problems)
    warnings = []
    if not checks["closeup"]:
        msg = "straight-on eye-level close-ups of every part (qa/closeup_*.jpg)"
        (missing if strict else warnings).append(msg)
    return {"building_dir": str(bdir), "ok": not missing, "missing": missing, "warnings": warnings, "checks": checks}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Mechanical artifact gate for a finished 360-to-mesh building.")
    ap.add_argument("building_dir", help="building folder, e.g. my_scene/wiki/b01")
    ap.add_argument("--min-blends", type=int, default=3)
    ap.add_argument("--min-qa", type=int, default=12)
    ap.add_argument("--photos", type=int, help="photo count from the queue; 0 fails (nothing to build from)")
    ap.add_argument("--strict", action="store_true", help="also require closeup*/parts* images")
    ap.add_argument("--json", action="store_true", help="print a JSON report")
    a = ap.parse_args(argv)
    bdir = Path(a.building_dir).expanduser()
    if not bdir.is_dir():
        print(f"error: {bdir} is not a directory", file=sys.stderr)
        return 2
    rep = check_building(bdir, a.min_blends, a.min_qa, a.strict)
    if a.photos is not None and a.photos <= 0:
        rep["ok"] = False
        rep["missing"].insert(0, "0 photos: a building without photo evidence cannot be DONE (mark SKIP)")
    if a.json:
        print(json.dumps(rep, indent=2))
    else:
        c = rep["checks"]
        print(f"artifact_gate: {bdir}")
        for k in ("section", "grid", "critic", "sbs", "walk", "closeup", "handoff"):
            print(f"  [{'x' if c[k] else ' '}] {k}")
        print(f"  blends={c['blends']} (min {a.min_blends})  qa_images={c['qa_images']} (min {a.min_qa})")
        for m in rep["missing"]:
            print("  MISSING:", m)
        for m in rep["warnings"]:
            print("  warn:", m)
        print("result:", "PASS" if rep["ok"] else "FAIL")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
