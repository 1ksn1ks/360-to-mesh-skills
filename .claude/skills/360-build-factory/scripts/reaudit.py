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

Every result is written to factory_logs/reaudit_report.json with a verdict:
  pass        the judge passed every judged set
  judge_fail  the judge itself answered FAIL on enough frames to reach the gate's fail ratio
  infra       no usable verdict: missing metrics, an unreachable judge, a broken reply, a render error,
              or frames that failed only the sheet sanity check (a speck or an empty render)
  infra_error a model did not load: the outline-fit model for the edge overlay, or the judge's own model
              (unreachable endpoint, HTTP 404/502/503/504). Logged with the reason, never demotes, retried
              next run (docs/research/model-load-infra-error.md)
  skip        nothing to re-judge (recorded once, not retried this run)
Only judge_fail changes the queue: the cell becomes NEEDS_REVIEW reaudit so --pass2 can resend it.
A pass clears that cell back to DONE only when the cell was exactly the reaudit mark. infra,
infra_error and skip never touch the queue. restore_unverdicted() puts DONE back on reaudit rows whose report has
no judge_fail (the runner calls it before every queue or --pass2 run).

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
    return [blender, "-b", str(blend), "--python-exit-code", "1", "--python", str(RENDER), "--",
            "--rig", str(rig), "--out-dir", str(out_dir), "--prefix", "audit_", "--res", "640x400",
            "--engine", "workbench"]


VERDICTS = ("pass", "judge_fail", "infra", "infra_error", "skip")
SANITY_MARKERS = ("building covers", "model panel", "sanity", "silhouette is a single flat")
REAUDIT_MARK = "NEEDS_REVIEW REAUDIT"


def frame_kind(frame):
    """'verdict', 'sanity' or 'error'. Reports written before the kind was recorded are read from the reason."""
    kind = frame.get("kind")
    if kind in ("verdict", "sanity", "error"):
        return kind
    reason = str(frame.get("reason") or "").strip().lower()
    if reason.startswith(("judge error", "judge reply is not", "no pass/fail verdict")):
        return "error"
    if any(m in reason for m in SANITY_MARKERS):
        return "sanity"
    return "verdict"


def set_verdict(judged, max_fail_ratio):
    """Verdict of one judged set (gate sheets or walk sheets); None when the set was not judged."""
    if not isinstance(judged, dict):
        return None
    if judged.get("ok") is True:
        return "pass"
    if judged.get("infra_error"):
        return "infra_error"
    if judged.get("error"):
        return "infra"
    frames = judged.get("frames") or []
    total = len(frames) or int(judged.get("total") or 0)
    if not total:
        return "infra"
    ratio = judged.get("max_fail_ratio")
    ratio = float(max_fail_ratio if ratio is None else ratio)
    said_fail = sum(1 for f in frames if not f.get("ok") and frame_kind(f) == "verdict")
    return "judge_fail" if said_fail / total >= ratio else "infra"


def verdict_of(entry, max_fail_ratio):
    """Verdict of a combined result or a stored report entry (old entries included)."""
    if not isinstance(entry, dict):
        return "skip"
    if entry.get("verdict") in VERDICTS:
        return entry["verdict"]
    if entry.get("skipped"):
        return "skip"
    if entry.get("ok") is True:
        return "pass"
    kinds = [set_verdict(entry.get(k), max_fail_ratio) for k in ("sbs", "walk")]
    kinds = [k for k in kinds if k]
    if "judge_fail" in kinds:
        return "judge_fail"
    if "infra_error" in kinds:
        return "infra_error"
    if entry.get("ok") is None and not kinds:
        return "skip"
    return "infra"


SPLAT_MARK = "NEEDS_REVIEW splat-check"


def splat_flags(splat_report_path):
    """{id: [flag, ...]} for the buildings splat_check.py flagged; {} when there is no report."""
    if not splat_report_path:
        return {}
    path = Path(splat_report_path)
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    rows = doc.get("buildings") or {}
    return {bid: list(rows.get(bid, {}).get("flags") or ["flagged by splat_check"]) for bid in doc.get("flagged") or []}


def restore_unverdicted(queue, report_path, max_fail_ratio, dry=False, splat_report=None):
    """Set NEEDS_REVIEW reaudit rows back to DONE unless the report holds a judge_fail for them.

    A row that splat_check.py flagged (stretched part, gross misfit, consistent offset) is not restored: it becomes
    NEEDS_REVIEW splat-check, which --pass2 resends with the flags as the repair reason.

    `queue` needs rows() and set_status(id, status). Returns [(id, why)] for the rows restored
    (or that would be, with dry=True). A row with a live claim or a running build is not one of them,
    because its cell is not the reaudit mark.
    """
    buildings = load_report(report_path).get("buildings") or {}
    held = splat_flags(splat_report)
    out = []
    for row in queue.rows():
        if not str(row.get("status") or "").strip().upper().startswith(REAUDIT_MARK):
            continue
        entry = buildings.get(row["id"])
        kind = verdict_of(entry, max_fail_ratio) if entry else None
        if kind == "judge_fail":
            continue
        why = f"re-audit verdict {kind}" if kind else "no re-audit verdict in the report"
        if row["id"] in held:
            out.append((row["id"], f"{why}; held back by the splat check: {'; '.join(held[row['id']])}"))
            if not dry:
                queue.set_status(row["id"], SPLAT_MARK)
            continue
        out.append((row["id"], why))
        if not dry:
            queue.set_status(row["id"], "DONE")
    return out


def judge_failed(report_path, bid, max_fail_ratio):
    """True when the stored re-audit of `bid` is a judge_fail (the only reason to resend it with --pass2)."""
    entry = (load_report(report_path).get("buildings") or {}).get(bid)
    return bool(entry) and verdict_of(entry, max_fail_ratio) == "judge_fail"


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
                    "infra_error": f"reaudit walk judge model not available at {url} ({exc})",
                    "fails": 0, "total": len(sheets), "ratio": 1.0, "max_fail_ratio": max_fail_ratio,
                    "summary": f"reaudit unreachable at {url} ({exc})"}
        except (RuntimeError, OSError) as exc:
            ok, why = False, f"judge error: {exc}"
        kind = "error" if not ok and why.lower().startswith(("judge error", "judge reply is not", "no pass/fail verdict")) else "verdict"
        frames.append({"frame": Path(path).name, "ok": ok, "reason": why, "kind": kind})
    fails = sum(1 for f in frames if not f["ok"])
    total = len(frames)
    ratio = round(fails / total, 3) if total else 1.0
    ok = total > 0 and ratio < max_fail_ratio
    bad = "; ".join(f"{f['frame']}: {f['reason']}" for f in frames if not f["ok"])
    summary = (f"reaudit walk ({model}): {fails}/{total} sheet(s) FAIL "
               f"({'>=' if not ok else '<'} {max_fail_ratio:g})" + (f": {bad}" if bad else ""))
    return {"ok": ok, "error": None, "frames": frames, "fails": fails, "total": total, "ratio": ratio,
            "max_fail_ratio": max_fail_ratio, "summary": summary}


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


def write_resend_queue(path, report, max_fail_ratio=0.34):
    """Judge failures (resend with --pass2), infra results (retried, never demote) and skips (recorded once)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Re-audit resend queue", "",
             "| id | audited | result | why |",
             "|----|---------|--------|-----|"]
    labels = {"judge_fail": "FAIL", "infra": "INFRA", "infra_error": "INFRA_ERROR", "skip": "SKIP"}
    for bid, row in sorted((report.get("buildings") or {}).items()):
        result = labels.get(verdict_of(row, max_fail_ratio))
        if not result:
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
