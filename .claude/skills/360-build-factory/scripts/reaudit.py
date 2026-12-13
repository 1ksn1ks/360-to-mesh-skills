#!/usr/bin/env python3
"""reaudit.py - re-judge saved buildings when the judge card would otherwise sit idle.

Order is oldest save first (the earliest .blend mtime), then the building that was audited
longest ago, so the pass rolls. A live .claim.json is skipped.

What is judged, under the gate's own numbers (same fail ratio, same temperature, same seed):
  * the gate-owned side-by-side sheets. When Blender is available and the .blend is newer than
    gate_judge/manifest.json, judge_building renders them again (the gate renders its own
    evidence; qa/sbs_* is still not the judged set). Otherwise the sheets already in gate_judge/
    are re-judged and not re-rendered.
  * a 24-view walk-around the gate renders itself into factory_logs/reaudit/<id>/ (not into qa/,
    so the freshness check is untouched). Exterior: the eye-level ring of 24 from views.ring,
    one view every 15 degrees, the same ring views.hero starts with. Interior: the 24 looks
    from views.room. Sheets of 6 are sent one at a time.

A failure is written to factory_logs/reaudit_report.json and wiki/reaudit_queue.md, and the
queue cell becomes NEEDS_REVIEW reaudit so --pass2 can resend it. A pass clears that cell
back to DONE only when the cell was exactly the reaudit mark.

Python 3.8+. Blender is used only for the renders.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]
VIEWS = SKILLS / "360-metric-grid" / "scripts"
RENDER = SKILLS / "360-visual-qa" / "scripts" / "render_cams.py"
CONTACT = SKILLS / "360-visual-qa" / "scripts" / "contact_sheet.py"

WALK_SYSTEM = ("You are a strict, blind visual QA judge. You see ONE contact sheet of a 3D building "
               "from many eye-level walk-around cameras. You know nothing else about it.")
WALK_PROMPT = """Reply with ONLY this JSON object and nothing else:
{"defects": "...", "verdict": "PASS", "reason": "..."}
Rules:
1. verdict = "FAIL" when any view shows a floating part, a hole in a wall or roof, geometry intersecting
   itself, or a shell that is not closed. Otherwise "PASS".
2. defects names what you see, or "none". reason is one short sentence.
3. Ignore lighting, sky, ground and vegetation. No builder notes are provided; do not ask for any."""


def walk_cameras(scene_kind, center, radius, height):
    """Exactly 24 cameras. Exterior: eye-level ring every 15 degrees. Interior: the room's 24 wall looks."""
    sys.path.insert(0, str(VIEWS))
    import views
    cx, cy, cz = center
    if scene_kind == "interior":
        cams = views.room([cx, cy, cz], radius, height, n=24)
        return [c for c in cams if c["name"] not in ("room_ceiling", "room_floor")]
    return views.ring(cx, cy, 1.6, radius, 24, [cx, cy, cz], "audit_eye")


def building_center(walls):
    import numpy as np
    pts = []
    for wall in walls.values():
        origin = np.asarray(wall["origin"], float)
        u = np.asarray(wall["u"], float)
        v = np.asarray(wall["v"], float)
        pts.append(origin + u * float(wall["width"]) / 2.0 + v * float(wall["height"]) / 2.0)
    if not pts:
        return None
    c = np.mean(pts, axis=0)
    return [float(c[0]), float(c[1]), float(c[2])]


def render_command(blender, blend, rig, out_dir):
    return [blender, "-b", str(blend), "--python", str(RENDER), "--",
            "--rig", str(rig), "--out-dir", str(out_dir), "--prefix", "audit_", "--res", "640x400",
            "--engine", "workbench"]


def sheet_verdict(obj):
    if not isinstance(obj, dict):
        return False, "judge reply is not the JSON object asked for"
    verdict = str(obj.get("verdict", "")).strip().upper()
    if verdict == "PASS":
        return True, ""
    if verdict == "FAIL":
        return False, str(obj.get("reason") or obj.get("defects") or "judge verdict FAIL").strip()
    return False, "no PASS/FAIL verdict in the reply"


def judge_walk_sheets(url, sheets, model, max_fail_ratio, timeout, slot_dir, seed=0):
    """One sheet per request. The fail ratio is the gate's ratio (caller passes it; this does not pick a new one)."""
    import visual_judge
    import vlm_slot
    frames = []
    for path in sheets:
        try:
            text = visual_judge.complete(url, model, path, WALK_SYSTEM, WALK_PROMPT, timeout,
                                         slot_dir=slot_dir, priority=vlm_slot.REAUDIT, max_tokens=400, seed=seed)
            ok, why = sheet_verdict(visual_judge.parse_reply(text))
        except vlm_slot.Preempted:
            raise
        except visual_judge.Unreachable as exc:
            return {"ok": False, "error": f"unreachable: {exc}", "frames": frames,
                    "fails": 0, "total": len(sheets), "ratio": 1.0,
                    "summary": f"reaudit unreachable at {url} ({exc})"}
        except (RuntimeError, OSError) as exc:
            ok, why = False, f"judge error: {exc}"
        frames.append({"frame": Path(path).name, "ok": ok, "reason": why})
    fails = sum(1 for f in frames if not f["ok"])
    total = len(frames)
    ratio = round(fails / total, 3) if total else 1.0
    ok = total > 0 and ratio < max_fail_ratio
    bad = "; ".join(f"{f['frame']}: {f['reason']}" for f in frames if not f["ok"])
    summary = (f"reaudit walk ({model}): {fails}/{total} sheet(s) FAIL "
               f"({'>=' if not ok else '<'} {max_fail_ratio:g})" + (f": {bad}" if bad else ""))
    return {"ok": ok, "error": None, "frames": frames, "fails": fails, "total": total, "ratio": ratio,
            "summary": summary}


def _blender_bin(explicit):
    import shutil
    if explicit and str(explicit) not in ("blender",) and Path(str(explicit)).is_file():
        return str(explicit)
    if explicit and shutil.which(str(explicit)):
        return str(explicit)
    return shutil.which(os.environ.get("BLENDER") or "") or shutil.which("blender")


def render_walk(blender, blend, cameras, dest):
    """Render the 24 views and tile them into sheets of 6. Returns the sheet paths, or raises RuntimeError."""
    dest = Path(dest)
    view_dir = dest / "views"
    view_dir.mkdir(parents=True, exist_ok=True)
    rig = dest / "rig.json"
    rig.write_text(json.dumps({"cameras": cameras}, indent=1), encoding="utf-8")
    proc = subprocess.run(render_command(blender, blend, rig, view_dir), capture_output=True, text=True)
    images = sorted(view_dir.glob("audit_*.png")) + sorted(view_dir.glob("audit_*.jpg"))
    if proc.returncode != 0 or len(images) < 24:
        tail = (proc.stdout + proc.stderr)[-800:]
        raise RuntimeError(f"walk render returned {proc.returncode} with {len(images)} image(s): {tail}")
    sheets = []
    for i in range(0, 24, 6):
        out = dest / f"walk24_{i // 6:02d}.jpg"
        chunk = [str(p) for p in images[:24][i:i + 6]]
        tiled = subprocess.run([sys.executable, str(CONTACT), str(out), *chunk, "--cols", "6", "--width", "1800"],
                               capture_output=True, text=True)
        if tiled.returncode != 0 or not out.is_file():
            raise RuntimeError(f"contact sheet failed: {(tiled.stdout + tiled.stderr)[-400:]}")
        sheets.append(out)
    return sheets


def load_report(path):
    path = Path(path)
    if not path.is_file():
        return {"buildings": {}}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {"buildings": {}}
    doc.setdefault("buildings", {})
    return doc


def write_report(path, report):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")


def write_resend_queue(path, report):
    """Failures (resend with --pass2) and skips (recorded once, not resent)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Re-audit resend queue", "",
             "| id | audited | result | why |",
             "|----|---------|--------|-----|"]
    for bid, row in sorted((report.get("buildings") or {}).items()):
        if row.get("skipped"):
            result = "SKIP"
        elif row.get("ok") is False:
            result = "FAIL"
        else:
            continue
        why = (row.get("summary") or "").replace("|", "/")
        lines.append(f"| {bid} | {row.get('audited_at', '')} | {result} | {why} |")
    if len(lines) == 5:
        lines.append("| | | | none |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def combine(sbs, walk, render_note):
    """A building fails when either judged set fails. A missing set is not a failure by itself."""
    parts = []
    ok = True
    judged = False
    if sbs is not None:
        judged = True
        ok = ok and bool(sbs.get("ok"))
        parts.append(sbs.get("summary") or "")
    if walk is not None:
        judged = True
        ok = ok and bool(walk.get("ok"))
        parts.append(walk.get("summary") or "")
    if not judged:
        return {"ok": None, "summary": render_note or "nothing to re-judge", "sbs": sbs, "walk": walk,
                "render": render_note}
    return {"ok": ok, "summary": " | ".join(p for p in parts if p), "sbs": sbs, "walk": walk, "render": render_note}
