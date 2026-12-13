#!/usr/bin/env python3
"""wiki_lint.py - lint a 360-to-mesh scene wiki (stdlib only).

Checks
  * HANDOFF.md has all 5 required fields, each non-empty
  * stale RUNNING / PASS2 queue rows
  * 0-photo rows that are not marked SKIP (and any 0-photo row marked DONE)
  * unknown scene_type, and an interior/mixed row past todo with no scale.json
  * orphan building folders (in wiki/ but not in the queue)
  * queue rows marked DONE whose folder is missing
  * broken QA image / file links in HANDOFF.md and other wiki pages

Usage: wiki_lint.py SCENE_DIR [--wiki-dir NAME] [--stale-hours H] [--json] [--strict]
Exit:  0 clean, 1 errors (or warnings with --strict), 2 usage error
"""
import argparse
import datetime
import json
import re
import sys
from pathlib import Path

HANDOFF_FIELDS = [
    ("current_blend", re.compile(r"\.blend|current\s+version|current\s+\.?blend", re.I)),
    ("rebuild_order", re.compile(r"rebuild|script\s+order|script\s+rebuild", re.I)),
    ("locked_params", re.compile(r"locked|lock\b", re.I)),
    ("next_step", re.compile(r"next\s+step", re.I)),
    ("qa_images", re.compile(r"qa\s+image|qa\s+list|qa\s+images", re.I)),
]
RESERVED_DIRS = {"raw", "shared", "templates", "assets", "tools", "scripts", "work", "logs", "parts_lib"}
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")
BARE_RE = re.compile(r"(?<![\w/.:-])((?:[\w.-]+/)*[\w.-]+\.(?:jpg|jpeg|png|webp|gif))\b", re.I)
ISO_RE = re.compile(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2})")
HM_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")


def parse_queue(path):
    """Header-driven markdown table parser. Returns list of dict rows (lower-case keys)."""
    rows = []
    if not path.exists():
        return rows
    header = None
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        low = [c.lower() for c in cells]
        if header is None:
            if "id" in low and "status" in low:
                header = low
            continue
        if all(re.fullmatch(r":?-{2,}:?", c) or c == "" for c in cells):
            continue
        if len(cells) != len(header):
            continue
        row = dict(zip(header, cells))
        row["_raw"] = s
        rows.append(row)
    return rows


def photos_n(row):
    """Photo count from the first column whose header starts with 'photos' ("photos", "photos <25 m", ...)."""
    col = next((k for k in row if k.startswith("photos")), None)
    m = re.search(r"\d+", row.get(col, "") or "") if col else None
    return int(m.group(0)) if m else None


SCENE_VALUES = {"exterior", "interior", "mixed", "mixed/needs-review"}


def scene_cell(row):
    """(column or None, cell text). Missing column -> ('', '')."""
    col = next((k for k in row if k.startswith("scene_type") or k.startswith("scene type")), None)
    if col is None:
        return None, ""
    return col, (row.get(col) or "").strip()


def split_fields(text):
    """Return {field: body} by locating heading/numbered lines that match each field."""
    lines = text.splitlines()
    marks = []  # (line_idx, field)
    for i, line in enumerate(lines):
        s = line.strip()
        if not s or not (s.startswith("#") or re.match(r"^(\d+[.)]|\*\*|[-*]\s*\*\*)", s)):
            continue
        for name, rx in HANDOFF_FIELDS:
            if rx.search(s) and not any(m[1] == name for m in marks):
                marks.append((i, name))
                break
    marks.sort()
    out = {}
    for k, (i, name) in enumerate(marks):
        end = marks[k + 1][0] if k + 1 < len(marks) else len(lines)
        body = "\n".join(lines[i + 1:end])
        body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
        inline = re.sub(r"^[#\s\d.)*:-]*", "", lines[i])
        out[name] = (body.strip() + " " + inline.split(":", 1)[1] if ":" in inline else body).strip()
    return out


PLACEHOLDER_RE = re.compile(r"<(?!=)[^<>\n]*>")


def has_content(body):
    """True if the field has real content after removing <placeholders> and a 'Status:' label."""
    b = PLACEHOLDER_RE.sub("", body)
    b = re.sub(r"(?i)status\s*:", "", b)
    b = re.sub(r"(?m)^\s*(\d+[.)]|[-*])\s*", "", b)
    return len(re.sub(r"[^A-Za-z0-9]", "", b)) >= 3


def stale_age_hours(status, now, fallback_mtime):
    m = ISO_RE.search(status)
    if m:
        t = datetime.datetime.strptime(f"{m.group(1)} {m.group(2)}:{m.group(3)}", "%Y-%m-%d %H:%M")
        return (now - t).total_seconds() / 3600.0
    m = HM_RE.search(status)
    if m:
        t = now.replace(hour=int(m.group(1)) % 24, minute=int(m.group(2)), second=0, microsecond=0)
        if t > now:
            t -= datetime.timedelta(days=1)
        return (now - t).total_seconds() / 3600.0
    if fallback_mtime is not None:
        return (now.timestamp() - fallback_mtime) / 3600.0
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description="Lint a 360-to-mesh scene wiki.")
    ap.add_argument("scene", help="scene directory (contains wiki/) or the wiki directory itself")
    ap.add_argument("--wiki-dir", default="wiki", help="name of the wiki folder inside the scene (default: wiki)")
    ap.add_argument("--stale-hours", type=float, default=3.0, help="RUNNING rows older than this are stale (default 3)")
    ap.add_argument("--json", action="store_true", help="print a JSON report")
    ap.add_argument("--strict", action="store_true", help="treat warnings as failures")
    args = ap.parse_args(argv)

    scene = Path(args.scene).expanduser().resolve()
    wiki = scene / args.wiki_dir
    if not wiki.is_dir():
        if (scene / "index.md").exists():
            wiki = scene
        else:
            print(f"error: no wiki folder found at {wiki}", file=sys.stderr)
            return 2

    issues = []  # (level, code, where, message)

    def add(level, code, where, msg):
        issues.append({"level": level, "code": code, "where": where, "message": msg})

    index = wiki / "index.md"
    if not index.exists():
        add("error", "no-index", "index.md", "queue file index.md is missing")
    for name in ("log.md", "materials.md", "neighbors.md"):
        if not (wiki / name).exists():
            add("warn", "missing-page", name, f"{name} is missing")

    rows = parse_queue(index)
    ids = {r.get("id", "").lower(): r for r in rows if r.get("id")}
    now = datetime.datetime.now()
    index_mtime = index.stat().st_mtime if index.exists() else None

    for r in rows:
        bid = r.get("id", "")
        status = r.get("status", "")
        su = status.upper()
        n = photos_n(r)
        bdir = wiki / bid.lower()
        if n == 0 and not su.startswith("SKIP"):
            lvl = "error" if su.startswith("DONE") else "warn"
            add(lvl, "zero-photos", bid, f"0 photos but status is '{status}' (mark 'SKIP no photos')")
        if su.startswith(("RUNNING", "PASS2")):
            age = stale_age_hours(status, now, index_mtime)
            if age is not None and age > args.stale_hours:
                add("warn", "stale-running", bid, f"status '{status}' is ~{age:.1f} h old (> {args.stale_hours} h)")
        if su.startswith("DONE") and not bdir.is_dir():
            add("error", "done-no-folder", bid, f"marked DONE but {bdir.name}/ does not exist")
        _, scene_txt = scene_cell(r)
        scene_l = scene_txt.lower()
        if scene_txt and scene_l not in SCENE_VALUES:
            add("warn", "scene-type", bid, f"unknown scene_type '{scene_txt}' (use exterior, interior, mixed, mixed/needs-review)")
        if scene_l.startswith("interior") or scene_l.startswith("mixed"):
            if not su.startswith(("TODO", "SKIP")) and not (bdir / "scale.json").is_file():
                add("warn", "missing-scale", bid,
                    "interior/mixed row has no scale.json (a recorded tape or known size, not GPS)")

    for d in sorted(p for p in wiki.iterdir() if p.is_dir()):
        if d.name.startswith(".") or d.name.lower() in RESERVED_DIRS:
            continue
        if d.name.lower() not in ids:
            add("warn", "orphan-folder", d.name, "folder is not listed in index.md")
            continue
        hand = d / "HANDOFF.md"
        row = ids[d.name.lower()]
        started = not row.get("status", "").lower().startswith(("todo", "skip"))
        if not hand.exists():
            if started:
                add("error", "missing-handoff", d.name, "HANDOFF.md is missing")
            continue
        fields = split_fields(hand.read_text(encoding="utf-8", errors="ignore"))
        for name, _ in HANDOFF_FIELDS:
            body = fields.get(name)
            if body is None:
                add("error", "handoff-field", d.name, f"HANDOFF.md lacks field: {name}")
            elif not has_content(body):
                add("error", "handoff-empty", d.name, f"HANDOFF.md field is empty: {name}")

    # broken links in wiki pages
    for md in sorted(wiki.rglob("*.md")):
        if "templates" in md.parts:
            continue
        text = re.sub(r"<!--.*?-->", "", md.read_text(encoding="utf-8", errors="ignore"), flags=re.S)
        text = re.sub(r"```.*?```".replace("`", chr(96)), "", text, flags=re.S)
        refs = set(LINK_RE.findall(text))
        refs |= {m for m in BARE_RE.findall(text)}
        for ref in sorted(refs):
            if re.match(r"^[a-z]+://|^#|^mailto:", ref, re.I) or "<" in ref or "*" in ref:
                continue
            target = ref.split("#", 1)[0]
            if not target or not target.lower().endswith(IMG_EXT + (".md", ".blend", ".json", ".py")):
                continue
            cands = [md.parent / target, wiki / target, scene / target]
            if not any(c.exists() for c in cands):
                add("error", "broken-link", str(md.relative_to(wiki)), f"missing file: {ref}")

    errors = [i for i in issues if i["level"] == "error"]
    warns = [i for i in issues if i["level"] == "warn"]
    ok = not errors and not (args.strict and warns)
    report = {"scene": str(scene), "wiki": str(wiki), "rows": len(rows), "errors": len(errors),
              "warnings": len(warns), "ok": ok, "issues": issues}
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"wiki_lint: {wiki}  ({len(rows)} queue rows)")
        for i in issues:
            tag = "ERROR" if i["level"] == "error" else "warn "
            print(f"  [{tag}] {i['code']:<14} {i['where']}: {i['message']}")
        print(f"result: {len(errors)} error(s), {len(warns)} warning(s) -> {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
