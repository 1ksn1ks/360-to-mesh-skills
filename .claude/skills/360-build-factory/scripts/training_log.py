#!/usr/bin/env python3
"""training_log.py - append accepted build steps as JSONL for a later LoRA (stdlib only).

Each line is one accepted step: the prompt the worker saw, photo paths (not pixels), the
action (builder source and measured params) and the judge verdict. This module does not
train, does not load a model, and does not read image bytes into the log.

A failed gate is not an accepted step and is not written.
"""
import datetime
import hashlib
import json
from pathlib import Path

import learn_text as lt

IMG = (".jpg", ".jpeg", ".png", ".webp")


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def photo_refs(root, forbid=(), limit=12):
    """Relative frame names only. Absolute paths and parent segments are dropped."""
    root = Path(root)
    names = []
    index = root / "raw" / "photo_index.json"
    if index.is_file():
        try:
            data = json.loads(index.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            names = list(data.keys())
    if not names:
        frames = root / "raw" / "frames"
        if frames.is_dir():
            names = [p.name for p in sorted(frames.iterdir()) if p.suffix.lower() in IMG]
    out = []
    for name in names:
        base = Path(str(name)).name
        if not base or base in (".", "..") or "/" in base or "\\" in base:
            continue
        low = base.lower()
        if any(str(tok).lower() in low for tok in (forbid or []) if tok and len(str(tok)) >= 3):
            continue
        out.append("raw/frames/" + base)
        if len(out) >= limit:
            break
    return out


def _excerpt(bdir, part, forbid):
    scripts = Path(bdir) / "scripts"
    if not scripts.is_dir():
        return {"part_type": part, "function": "", "code": "", "sha1": "", "params": {}}
    lib = scripts / "parts_lib.py"
    code = ""
    function = ""
    if lib.is_file():
        text = lib.read_text(encoding="utf-8", errors="ignore")
        try:
            import parts_library
            pairs = parts_library.parse_functions(text)
        except SyntaxError:
            pairs = []
        for name, seg in pairs:
            if lt.type_of_function(name) == part or part == "building":
                function = name
                code = seg
                break
        if not code and part == "building":
            code = text
    if not code:
        chunks = []
        for path in sorted(scripts.glob("*.py")):
            if path.parent.name == "ref" or "ref" in path.parts:
                continue
            chunks.append("# " + path.name + "\n" + path.read_text(encoding="utf-8", errors="ignore")[:800])
            if sum(len(c) for c in chunks) > 2000:
                break
        code = "\n".join(chunks)
    code = lt.scrub(code, forbid, code=True)
    if len(code) > 2000:
        code = code[:2000]
    params = {}
    params_path = scripts / "part_params.json"
    if params_path.is_file():
        try:
            raw = json.loads(params_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        rows = raw.get("parts") if isinstance(raw, dict) else raw
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and lt.part_type_of(row.get("type") or "") == part:
                    params = lt.scrub_obj(row, forbid)
                    break
    return {
        "part_type": part,
        "function": function,
        "code": code,
        "sha1": hashlib.sha1(code.encode("utf-8")).hexdigest() if code else "",
        "params": params,
    }


def append_accepted(path, root, bdir, prompt, part_types, gate, forbid=()):
    """One JSON object per accepted part. A red gate with no passed part writes nothing."""
    part_types = list(part_types or [])
    if not part_types and not (gate or {}).get("ok"):
        return []
    if not part_types:
        part_types = ["building"]
    frames = ((gate or {}).get("visual_judge") or {}).get("frames") or []
    fails = sum(1 for frame in frames if not frame.get("ok"))
    prompt_text = lt.clip(lt.scrub(lt.relativize(prompt or "", root), forbid), 4000)
    photos = photo_refs(root, forbid)
    path = Path(path)
    written = []
    with lt.file_lock(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            for part in part_types:
                row = {
                    "schema": 1,
                    "ts": now_iso(),
                    "prompt": prompt_text,
                    "photos": photos,
                    "action": _excerpt(bdir, part, forbid),
                    "verdict": {
                        "ok": True,
                        "part_type": part,
                        "building_gate": bool((gate or {}).get("ok")),
                        "judge_fails": fails,
                        "judge_total": len(frames),
                    },
                }
                fh.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
                written.append(row)
    return written
