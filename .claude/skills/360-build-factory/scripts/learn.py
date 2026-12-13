#!/usr/bin/env python3
"""learn.py - config-gated glue between the factory runner and the three learning stores.

Level 1 writes wiki/lessons.jsonl and lessons.md (Reflexion-style text).
Level 2 grows wiki/parts_lib when a part passes the judge (Voyager-style library, local only).
Level 3 appends wiki/training_examples.jsonl for a later LoRA. Nothing is trained.

Each level has a flag under "learn" in factory.config.json. Missing flags default to on.
A lesson or a library hit is text in the prompt. It is not a gate input. after_attempt
never writes gate["ok"].
"""
import json
from pathlib import Path

import learn_text as lt
import lessons
import parts_library
import repair_loop
import training_log

DEFAULTS = {
    "lessons": True,
    "parts_library": True,
    "training_log": True,
    "lesson_budget_tokens": 400,
    "library_budget_tokens": 500,
    "retire_after_shown": 4,
    "lessons_file": "wiki/lessons.jsonl",
    "parts_lib_dir": "wiki/parts_lib",
    "training_log_file": "wiki/training_examples.jsonl",
}
STAGE_PARTS = ("shell", "wall", "door", "window", "arch", "opening", "roof", "attachment", "gutter", "downpipe", "hood")
_SKIP_NAME = ("qa", "cutter", "helper", "camera", "light", "sun")


def settings(cfg):
    cfg = cfg or {}
    out = dict(DEFAULTS)
    user = cfg.get("learn") or {}
    if isinstance(user, dict):
        out.update({k: v for k, v in user.items() if not str(k).startswith("_")})
    root = Path(cfg.get("_root") or ".")
    out["lessons_path"] = _abs(root, out["lessons_file"])
    out["md_path"] = out["lessons_path"].with_suffix(".md")
    out["library_path"] = _abs(root, out["parts_lib_dir"])
    out["training_path"] = _abs(root, out["training_log_file"])
    out["parts_lib_rel"] = str(out["parts_lib_dir"]).replace("\\", "/")
    return out


def _abs(root, value):
    path = Path(value)
    if path.is_absolute():
        return path
    return Path(root) / path


def _enabled(lc, key):
    return bool(lc.get(key))


def _pending_path(bdir):
    return Path(bdir) / "learn_pending.json"


def _snapshot_path(bdir):
    return Path(bdir) / "learn_snapshot.json"


def _write_pending(bdir, ids):
    path = _pending_path(bdir)
    if not ids:
        if path.exists():
            path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"ids": list(ids)}, sort_keys=True) + "\n", encoding="utf-8")
    import os
    os.replace(str(tmp), str(path))


def _read_pending(bdir):
    path = _pending_path(bdir)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    ids = data.get("ids") if isinstance(data, dict) else None
    return [i for i in ids or [] if isinstance(i, str)]


def known_types(bdir, snapshot):
    found = []

    def add(value):
        kind = lt.part_type_of(value)
        if kind in ("part",) or kind in found:
            return
        found.append(kind)

    src = Path(bdir) / "scripts" / "parts_lib.py"
    if src.is_file():
        try:
            for name, _seg in parts_library.parse_functions(src.read_text(encoding="utf-8", errors="ignore")):
                add(lt.type_of_function(name))
        except SyntaxError:
            pass
    for row in parts_library.load_part_params(bdir):
        add(row.get("type") or row.get("part") or "")
    for name in snapshot or {}:
        low = str(name).lower()
        if any(skip in low for skip in _SKIP_NAME):
            continue
        add(name)
    return found


def passed_part_types(bdir, gate, snapshot):
    """Types the judge accepted. A red judge with no passing frame yields nothing.

    With no visual judge, only a green artifact gate counts as accepted.
    """
    gate = gate or {}
    known = known_types(bdir, snapshot)
    frames = ((gate.get("visual_judge") or {}).get("frames") or [])
    if frames:
        any_ok = any(frame.get("ok") for frame in frames)
        failed = set()
        for failure in repair_loop.failures_from_report(gate):
            if failure.get("source") == "visual_judge":
                failed.add(lt.part_type_of(failure.get("part"), failure.get("saw")))
        if gate.get("ok"):
            return known
        if not any_ok:
            return []
        return [kind for kind in known if kind not in failed]
    if gate.get("ok"):
        return known
    return []


def _part_sets(state):
    hist = (state or {}).get("history") or []

    def kinds(entry):
        out = set()
        for failure in entry.get("failures") or []:
            if failure.get("source") == "visual_judge":
                out.add(lt.part_type_of(failure.get("part"), failure.get("saw")))
        return out

    current = kinds(hist[-1]) if hist else set()
    previous = kinds(hist[-2]) if len(hist) >= 2 else set()
    return current, previous


def prompt_block(cfg, row, repair=False):
    """Text appended to a builder prompt. Credit (shown counts) only when the runner asks."""
    lc = settings(cfg)
    if not _enabled(lc, "lessons") and not _enabled(lc, "parts_library"):
        return ""
    bdir = Path(cfg.get("_wiki") or ".") / str((row or {}).get("id") or "").lower()
    chunks = []
    if _enabled(lc, "lessons"):
        if repair:
            state = repair_loop.load_state(bdir)
            note = state.get("note") or {}
            part_types = [lt.part_type_of(p) for p in (note.get("fence") or [])]
            defect = note.get("saw") or ""
            fallback = False
        else:
            part_types = list(STAGE_PARTS)
            defect = ""
            fallback = True
        text, ids = lessons.select(
            lc["lessons_path"], part_types=part_types, defect=defect,
            budget_tokens=int(lc["lesson_budget_tokens"] or 400), fallback=fallback)
        if text:
            chunks.append(text.rstrip("\n"))
        if cfg.get("_credit_learn"):
            lessons.mark_shown(lc["lessons_path"], lc["md_path"], ids)
            _write_pending(bdir, ids)
    if _enabled(lc, "parts_library"):
        if repair and bdir:
            state = repair_loop.load_state(bdir)
            note = (state.get("note") or {})
            part_types = [lt.part_type_of(p) for p in (note.get("fence") or [])]
            query = note.get("saw") or ""
        else:
            part_types = list(STAGE_PARTS)
            query = ""
        block = parts_library.prompt_block(
            lc["library_path"], lc["parts_lib_rel"], part_types=part_types, query=query,
            budget_tokens=int(lc["library_budget_tokens"] or 500))
        if block:
            chunks.append(block.rstrip("\n"))
    if not chunks:
        return ""
    return "\n\n" + "\n\n".join(chunks) + "\n"


def after_attempt(cfg, row, bdir, prompt, gate, decision, observed):
    """Update the stores from this attempt. Does not read or write gate['ok']."""
    lc = settings(cfg)
    bdir = Path(bdir)
    gate = gate or {}
    observed = observed or {}
    reverted = bool(observed.get("reverted"))
    snapshot = observed.get("snapshot") or {}
    state = repair_loop.load_state(bdir)
    forbid = lt.row_forbid(row)
    pending = _read_pending(bdir)
    if _enabled(lc, "lessons") and not reverted:
        current, previous = _part_sets(state)
        lessons.credit(
            lc["lessons_path"], lc["md_path"], pending, current, bool(gate.get("ok")), previous,
            lc["retire_after_shown"])
        previous_snapshot = lessons.load_snapshot(_snapshot_path(bdir))
        lessons.record_from_attempt(
            lc["lessons_path"], lc["md_path"], state, snapshot, previous_snapshot, forbid)
    if pending and (_pending_path(bdir)).exists():
        _pending_path(bdir).unlink()
    if reverted:
        return
    types = passed_part_types(bdir, gate, snapshot)
    warnings = []
    if _enabled(lc, "parts_library") and types:
        _ids, warnings = parts_library.harvest(
            bdir, lc["library_path"], types, snapshot=snapshot, forbid=forbid)
    if _enabled(lc, "training_log") and (gate.get("ok") or types):
        log_types = types if types else (["building"] if gate.get("ok") else [])
        if log_types:
            training_log.append_accepted(
                lc["training_path"], cfg.get("_root") or bdir.parent.parent, bdir, prompt,
                log_types, gate, forbid=lt.row_forbid(row, keep_id=True))
    if snapshot and _enabled(lc, "lessons"):
        lessons.save_snapshot(_snapshot_path(bdir), snapshot)
    for note in warnings:
        print("WARNING: parts library: " + note, flush=True)
