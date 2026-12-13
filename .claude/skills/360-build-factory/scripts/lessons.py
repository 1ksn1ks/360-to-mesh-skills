#!/usr/bin/env python3
"""lessons.py - plain-text lesson memory for any builder model (stdlib only).

The shape follows Reflexion (Shinn et al. 2023, arXiv 2303.11366; code MIT at
https://github.com/noahshinn/reflexion): a verbal lesson from a failed trial is stored and
put back into the next prompt. Their code keeps a per-environment list and asks an LLM to
write the reflection. This store does not. The judge's own words are the defect, the fix is
a short generic sentence plus what the mesh diff shows, and retrieval is token overlap.
No model call, so a local Qwen worker and a Claude worker read the same text.

A lesson is recorded only when a visual-judge failure is absent on a later attempt.
Dedupe merges a similar part + defect. `helped` counts passes that saw the lesson.
A lesson shown `retire_after` times with helped 0 is retired and is not injected again.
Nothing here can flip a gate result.
"""
import datetime
import hashlib
import json

import learn_text as lt
import repair_loop

ADVICE = {
    "colour": "assign the measured median colour through color_mgmt and do not keep the failed base colour",
    "alignment": "seat the part on the photo outline and the 1 m grid and do not keep the failed shift",
    "floating": "attach the part to the shell so it is not floating",
    "scale": "match the part proportions to the photo and the 1 m grid",
    "missing": "add the part the photo shows, sized from the 1 m grid",
    "material": "set measured roughness and metallic on a principled material, never a photo texture",
    "shape": "change the mesh until the reported defect is gone and do not restore the failed shape",
}
_HEADER = "LESSONS (plain text from earlier passes; a judge FAIL still fails):\n"
_STAGE_CAP = 2


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _id_for(part, category, defect):
    key = "%s|%s|%s" % (part, category, " ".join(sorted(lt.tokens(defect))))
    return "lsn_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _similar(old, new):
    if old.get("part_type") != new.get("part_type"):
        return False
    overlap = lt.jaccard(lt.tokens(old.get("defect")), lt.tokens(new.get("defect")))
    if old.get("category") == new.get("category"):
        if overlap < 0.5:
            return False
    elif overlap < 0.72:
        return False
    if old.get("retired") and lt.jaccard(lt.tokens(old.get("fix")), lt.tokens(new.get("fix"))) < 0.45:
        return False
    return True


def _prefer_text(old, new):
    if int(old.get("helped") or 0) > int(new.get("helped") or 0):
        return old
    if len(new.get("defect") or "") < len(old.get("defect") or ""):
        return new
    return old


def render_md(rows):
    active = [r for r in rows if not r.get("retired")]
    retired = [r for r in rows if r.get("retired")]
    active.sort(key=lambda r: (-int(r.get("helped") or 0), -int(r.get("seen") or 0), r.get("part_type") or ""))

    def block(row):
        return ("### %s | %s | helped %d / shown %d | seen %d\n\nDefect: %s\n\nFix: %s\n"
                % (row.get("part_type"), row.get("category"), int(row.get("helped") or 0),
                   int(row.get("shown") or 0), int(row.get("seen") or 0),
                   row.get("defect") or "", row.get("fix") or ""))

    lines = ["# Lessons", "",
             "Plain-text memory for any model. A judge FAIL still fails. "
             "Retired lessons stay here so the same advice is not relearned.", ""]
    lines.append("## Active")
    lines.append("")
    if not active:
        lines.append("None yet.")
        lines.append("")
    for row in active:
        lines.append(block(row))
    lines.append("## Retired")
    lines.append("")
    if not retired:
        lines.append("None.")
        lines.append("")
    for row in retired:
        lines.append(block(row))
    return "\n".join(lines).rstrip() + "\n"


def _write(path, md_path, rows):
    lt.save_jsonl(path, rows)
    if md_path:
        md = md_path
        text = render_md(rows)
        tmp = md.with_suffix(md.suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os_replace(tmp, md)


def os_replace(tmp, dest):
    import os
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(str(tmp), str(dest))


def record(path, md_path, part_type, category, defect, fix):
    """Merge into a similar lesson or append one. Returns the stored row, or None if it is empty."""
    part_type = lt.part_type_of(part_type) if part_type else "part"
    defect = lt.clip(defect, 180)
    fix = lt.clip(fix, 220)
    if len(lt.tokens(defect)) < 2 or len(lt.tokens(fix)) < 2:
        return None
    fresh = {
        "id": _id_for(part_type, category or "shape", defect),
        "part_type": part_type, "category": category or "shape",
        "defect": defect, "fix": fix, "helped": 0, "shown": 0, "seen": 1,
        "retired": False, "created": now_iso(), "updated": now_iso(),
    }
    with lt.file_lock(path):
        rows = lt.load_jsonl(path)
        for row in rows:
            if _similar(row, fresh):
                keep = _prefer_text(row, fresh)
                row["defect"] = keep.get("defect") or row.get("defect")
                row["fix"] = keep.get("fix") or row.get("fix")
                row["category"] = row.get("category") or fresh["category"]
                row["seen"] = int(row.get("seen") or 1) + 1
                row["updated"] = now_iso()
                _write(path, md_path, rows)
                return row
        rows.append(fresh)
        _write(path, md_path, rows)
        return fresh


def _rank(row, part_types, defect):
    overlap = lt.jaccard(lt.tokens(defect), lt.tokens(row.get("defect"))) if defect else 0.0
    type_bonus = 5 if (not part_types or row.get("part_type") in part_types) else 0
    return type_bonus + overlap * 20 + int(row.get("helped") or 0) * 3 + min(int(row.get("seen") or 0), 5)


def _line(row):
    defect = (row.get("defect") or "").replace('"', "'")
    fix = (row.get("fix") or "").replace('"', "'")
    return "- %s / %s: judge saw \"%s\". Fix: %s. (helped %d/%d)\n" % (
        row.get("part_type"), row.get("category"), defect, fix,
        int(row.get("helped") or 0), int(row.get("shown") or 0))


def select(path, part_types=None, defect="", budget_tokens=400, fallback=True):
    """Top relevant active lessons inside the token budget. Does not change the store."""
    part_types = [p for p in (part_types or []) if p and p != "part"]
    with lt.file_lock(path):
        rows = [r for r in lt.load_jsonl(path) if not r.get("retired")]
    if not rows:
        return "", []
    matched = []
    for row in rows:
        part = row.get("part_type")
        type_hit = bool(part_types) and (part in part_types or any(part in p or p in part for p in part_types))
        defect_hit = bool(defect) and lt.jaccard(lt.tokens(defect), lt.tokens(row.get("defect"))) >= 0.34
        if type_hit or defect_hit or (not part_types and not defect):
            matched.append(row)
    pool = matched
    if not pool and fallback:
        pool = list(rows)
    elif not pool:
        return "", []
    pool.sort(key=lambda r: -_rank(r, part_types, defect))
    chosen = []
    per = {}
    out = _HEADER
    if lt.approx_tokens(out) > budget_tokens:
        return "", []
    for row in pool:
        part = row.get("part_type") or "part"
        if per.get(part, 0) >= _STAGE_CAP:
            continue
        line = _line(row)
        if lt.approx_tokens(out + line) > budget_tokens:
            continue
        out += line
        chosen.append(row["id"])
        per[part] = per.get(part, 0) + 1
    if not chosen:
        return "", []
    return out, chosen


def mark_shown(path, md_path, ids):
    ids = [i for i in dict.fromkeys(ids or [])]
    if not ids:
        return
    with lt.file_lock(path):
        rows = lt.load_jsonl(path)
        want = set(ids)
        changed = False
        for row in rows:
            if row.get("id") in want:
                row["shown"] = int(row.get("shown") or 0) + 1
                row["updated"] = now_iso()
                changed = True
        if changed:
            _write(path, md_path, rows)


def credit(path, md_path, ids, failing_parts, gate_ok, previously_failing, retire_after):
    """helped += 1 when the gate passed, or when this part failed last time and does not now.

    Retirement happens after that update, so the attempt that finally helps is not retired.
    """
    ids = set(ids or [])
    if not ids:
        return
    failing_parts = set(failing_parts or [])
    previously_failing = set(previously_failing or [])
    limit = max(1, int(retire_after or 4))
    with lt.file_lock(path):
        rows = lt.load_jsonl(path)
        for row in rows:
            if row.get("id") not in ids or row.get("retired"):
                continue
            part = row.get("part_type")
            fixed = part in previously_failing and part not in failing_parts
            if gate_ok or fixed:
                row["helped"] = int(row.get("helped") or 0) + 1
            shown = int(row.get("shown") or 0)
            helped = int(row.get("helped") or 0)
            if shown >= limit and helped <= 0:
                row["retired"] = True
                row["retired_reason"] = "shown %d times and helped 0" % shown
            row["updated"] = now_iso()
        _write(path, md_path, rows)


def mesh_verbs(before, after, part):
    """Categorical mesh edits only. Coordinates are not copied into the lesson."""
    before = before or {}
    after = after or {}
    names = []
    for name in set(before) | set(after):
        low = str(name).lower()
        if any(skip in low for skip in ("qa", "cutter", "helper", "camera")):
            continue
        if lt.part_type_of(name) == part or (part and part in low):
            names.append(name)
    verbs = []
    for name in names:
        old, new = before.get(name), after.get(name)
        if old is None and new is not None:
            verbs.append("added")
            continue
        if new is None and old is not None:
            verbs.append("removed")
            continue
        if not old or not new:
            continue
        if old.get("mesh_hash") != new.get("mesh_hash") or old.get("faces") != new.get("faces"):
            verbs.append("remeshed")
        if old.get("location") != new.get("location"):
            verbs.append("moved")
        if old.get("scale") != new.get("scale"):
            verbs.append("rescaled")
        if old.get("rotation") != new.get("rotation"):
            verbs.append("rotated")
        if _ratio(old.get("bbox")) and _ratio(old.get("bbox")) != _ratio(new.get("bbox")):
            verbs.append("reproportioned")
    out = []
    for verb in verbs:
        if verb not in out:
            out.append(verb)
    return out[:4]


def _ratio(bbox):
    if not bbox or len(bbox) != 2:
        return None
    try:
        dims = [abs(float(bbox[1][i]) - float(bbox[0][i])) for i in range(3)]
    except (TypeError, ValueError, IndexError):
        return None
    scale = max(dims) or 1.0
    return tuple(round(v / scale, 2) for v in dims)


def fix_sentence(part, category, verbs):
    advice = ADVICE.get(category or "shape", ADVICE["shape"])
    if verbs:
        return "the passing attempt %s the %s; %s" % (", ".join(verbs), part, advice)
    return advice


def _judge_rows(entry):
    return [f for f in (entry or {}).get("failures") or [] if f.get("source") == "visual_judge"]


def record_from_attempt(path, md_path, state, snapshot, previous_snapshot, forbid):
    """One lesson per judge failure on the previous attempt that this attempt no longer reports."""
    hist = (state or {}).get("history") or []
    if len(hist) < 2:
        return []
    prev = _judge_rows(hist[-2])
    curr_keys = {repair_loop.failure_key(f) for f in _judge_rows(hist[-1])}
    saved = []
    seen = set()
    for failure in prev:
        key = repair_loop.failure_key(failure)
        if key in curr_keys or key in seen:
            continue
        seen.add(key)
        part = lt.part_type_of(failure.get("part"), failure.get("saw"))
        defect = lt.clip(lt.scrub(failure.get("saw") or "", forbid), 180)
        category = lt.category_of(failure.get("saw") or "", failure.get("part") or "")
        verbs = mesh_verbs(previous_snapshot, snapshot, part)
        fix = lt.clip(lt.scrub(fix_sentence(part, category, verbs), forbid), 220)
        row = record(path, md_path, part, category, defect, fix)
        if row:
            saved.append(row)
    return saved


def load_snapshot(path):
    path = path if hasattr(path, "is_file") else __import__("pathlib").Path(path)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_snapshot(path, snapshot):
    import os
    path = path if hasattr(path, "parent") else __import__("pathlib").Path(path)
    if not snapshot:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(snapshot, sort_keys=True), encoding="utf-8")
    os.replace(str(tmp), str(path))
