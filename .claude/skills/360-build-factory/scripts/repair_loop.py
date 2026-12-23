#!/usr/bin/env python3
"""repair_loop.py - convergent repair state for one building (stdlib only).

The shape is the Level-4 loop and the Level-6 gate from @m4lkxx, "Harness, Loops, Graphs"
(https://x.com/i/status/2114338456750997922): a red gate is not feedback, and work that already
passed is not reopened.

  EXPECTED     what the photo or the spec shows
  SAW          what the judge or the hygiene check actually saw, and in which view
  FENCE        the only parts this attempt may touch
  DEAD ENDS    approaches already tried for this failure

The note is written next to HANDOFF.md (FAILURE.md for the agent, repair_state.json for the
runner) so it survives a context reset. The same normalised part + SAW on two attempts in a row
stops the building (needs-human). So does running out of max_attempts. A part that passed is
locked: its transform, mesh stats and vertex hash are compared after the attempt, and an attempt
that changes a locked part is reverted. Only an object a check explicitly names as passing is locked
(gate report `passed_objects`, checks listed in repair.lock_checks); an object nobody named, or any
miss about the whole building (alignment, colour), locks nothing. Advisory results never touch locks.

    python3 repair_loop.py --unlock wiki/b01 [--part b01_wall]     # explicit unlock
    python3 repair_loop.py --status wiki/b01
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_STAGED = Path(__file__).resolve().parents[2] / "360-staged-modelling" / "scripts"
if str(_STAGED) not in sys.path:
    sys.path.insert(0, str(_STAGED))
import newest_blend  # noqa: E402

NOTE_FILE = "FAILURE.md"
STATE_FILE = "repair_state.json"
DEFAULT_MAX_ATTEMPTS = 3
GENERIC_PARTS = {
    "section", "grid", "critic", "fit", "sbs", "walk", "closeup", "handoff", "blend", "gate",
    "qa", "invalid", "mesh", "alignment", "outline", "building", "photos", "colour", "color",
}
_FINGER_KEYS = ("location", "rotation", "scale", "verts", "edges", "faces", "bbox", "mesh_hash")

# Run inside Blender. Prints nothing; writes one JSON object of renderable meshes.
SNAPSHOT_SRC = r"""
import hashlib, json, re, sys
import bpy
out = sys.argv[sys.argv.index("--") + 1]
qa = re.compile(r"(^|_)qa(_|$)")
objs = {}
for ob in bpy.data.objects:
    if ob.type != "MESH" or ob.hide_render or qa.search(ob.name):
        continue
    mw = ob.matrix_world
    loc = [round(float(mw.to_translation()[i]), 4) for i in range(3)]
    eu = mw.to_euler()
    rot = [round(float(eu[i]), 4) for i in range(3)]
    sc = [round(float(mw.to_scale()[i]), 4) for i in range(3)]
    me = ob.data
    coords = []
    for v in me.vertices:
        c = mw @ v.co
        coords.append((round(float(c.x), 4), round(float(c.y), 4), round(float(c.z), 4)))
    xs = [c[0] for c in coords] or [0.0]
    ys = [c[1] for c in coords] or [0.0]
    zs = [c[2] for c in coords] or [0.0]
    objs[ob.name] = {
        "name": ob.name, "location": loc, "rotation": rot, "scale": sc,
        "verts": len(me.vertices), "edges": len(me.edges), "faces": len(me.polygons),
        "bbox": [[min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)]],
        "mesh_hash": hashlib.sha1(repr(tuple(coords)).encode("utf-8")).hexdigest(),
    }
with open(out, "w", encoding="utf-8") as fh:
    json.dump(objs, fh)
"""


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def normalise(text):
    """comparison key: case, counts, file names and punctuation do not make a new failure."""
    t = (text or "").lower()
    t = re.sub(r"\b[\w./\\-]+\.(?:jpg|jpeg|png|webp|blend)\b", " ", t)
    t = re.sub(r"\bcurrently\s+\d+\b", " ", t)
    t = re.sub(r"\b\d+(?:\.\d+)?\b", " ", t)
    t = re.sub(r"[^a-z+]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def failure_key(failure):
    return normalise(failure.get("part")) + "|" + normalise(failure.get("saw"))


def same_failure(a, b):
    """True when two consecutive attempts share a part + SAW (normalised)."""
    if not a or not b:
        return False
    return bool({failure_key(f) for f in a} & {failure_key(f) for f in b})


def _fresh(building):
    return {"building": building, "attempts": 0, "max_attempts": None, "stop": None,
            "locked": {}, "history": [], "note": None}


def load_state(bdir):
    path = Path(bdir) / STATE_FILE
    if not path.is_file():
        return _fresh(Path(bdir).name)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _fresh(Path(bdir).name)
    if not isinstance(data, dict):
        return _fresh(Path(bdir).name)
    data.setdefault("locked", {})
    data.setdefault("history", [])
    return data


def save_state(bdir, state):
    path = Path(bdir) / STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(path))


def render_note(note):
    """the four-field block the next repair attempt reads."""
    note = note or {}
    fence = note.get("fence") or []
    dead = note.get("dead_ends") or []
    fence_s = ", ".join(str(p) for p in fence) if fence else "(none)"
    dead_s = "; ".join(str(d) for d in dead) if dead else "(none yet)"
    return (f"FAILED      {note.get('failed') or ', '.join(str(p) for p in fence) or 'gate'}\n"
            f"EXPECTED    {note.get('expected') or ''}\n"
            f"SAW         {note.get('saw') or ''}\n"
            f"FENCE       {fence_s}\n"
            f"DEAD ENDS   {dead_s}\n")


def write_note(bdir, note):
    path = Path(bdir) / NOTE_FILE
    if not note:
        if path.exists():
            path.unlink()
        return
    path.write_text(render_note(note), encoding="utf-8")


def for_prompt(bdir):
    """text to put in the repair prompt; the on-disk note wins so a reset still sees it."""
    path = Path(bdir) / NOTE_FILE
    if path.is_file():
        return path.read_text(encoding="utf-8")
    state = load_state(bdir)
    if state.get("note"):
        return render_note(state["note"])
    locked = sorted((state.get("locked") or {}))
    if locked:
        return "LOCKED PARTS (do not modify): " + ", ".join(locked) + "\n"
    return ""


# ----------------------------------------------------------------------------- failures from a gate report
def _judge_bits(reason):
    """one judge reason may name a colour miss and a misalignment; each becomes its own failure."""
    bits = [b.strip() for b in re.split(r";\s*", reason or "") if b.strip()] or [reason or "judge FAIL"]
    out = []
    for bit in bits:
        m = re.search(r"photo\s+(\w+)\s+(.+?)\s*!=\s*model\s+\1\s+(.+)$", bit, re.I)
        if m:
            part, exp, saw = m.group(1), m.group(2).strip(), m.group(3).strip()
            out.append((part, f"photo {part} {exp}", f"model {part} {saw}"))
            continue
        low = bit.lower()
        if "misalign" in low or low.startswith("aligned"):
            out.append(("alignment", "model outline, roof line and openings sit on the photo", bit))
        elif "colour" in low or "color" in low:
            out.append(("colour", "model roof and wall colours match the photo", bit))
        else:
            out.append(("sbs", "the model matches the photo in this view", bit))
    return out


def _hygiene_part(line):
    low = line.lower()
    for needle, part in (("cross-section", "section"), ("section_", "section"), ("wall grid", "grid"),
                         ("grid_", "grid"), ("critic", "critic"), ("side-by-side", "sbs"), ("sbs", "sbs"),
                         ("walk-around", "walk"), ("walk*", "walk"), ("close-up", "closeup"),
                         ("closeup", "closeup"), ("handoff", "handoff"), ("invalid file", "invalid"),
                         ("qa image", "qa"), (".blend", "blend"), ("0 photos", "photos"),
                         ("mesh_check", "mesh"), ("colour_check", "colour")):
        if needle in low:
            return part
    return "gate"


_EXPECTED = {
    "section": "point-cloud cross-sections on the original reconstruction",
    "grid": "numbered 1 m wall grid on the original photos before any opening",
    "critic": "outline-fit critic or fit montage at edge error <= 4 px and silhouette IoU >= 0.9",
    "sbs": "tight photo | model | blend overlay rendered after the newest version",
    "walk": "walk-around sheet rendered after the newest version",
    "closeup": "straight-on eye-level close-up of every part",
    "blend": "enough distinct versioned .blend files",
    "qa": "enough distinct decodable QA images",
    "handoff": "HANDOFF.md with all 5 fields filled",
    "invalid": "every QA file real, decodable and not a duplicate",
    "photos": "at least one source photo",
    "mesh": "mesh_check passes: closed solid, on the building, not floating, no other building's meshes",
    "gate": "the artifact gate passes",
    "alignment": "model outline, roof line and openings sit on the photo",
    "colour": "model roof and wall colours match the photo (shader colour within the colour check dE of the measured median)",
    "lines": "strong photo lines offset from the model are geometry, or are stated as not geometry (shadow, stain, open door)",
}


def _mesh_names(line):
    names = []
    for m in re.finditer(r"\b([A-Za-z][\w.-]*_[\w.-]+)\b", line):
        n = m.group(1)
        if n.lower().endswith((".blend", ".jpg", ".jpeg", ".png", ".webp", ".py")):
            continue
        if n not in names:
            names.append(n)
    return names


def failures_from_report(rep):
    """gate report -> [{part, view, expected, saw, source}]. Passing judge frames are skipped."""
    rep = rep or {}
    out = []
    vj = rep.get("visual_judge") or {}
    for frame in ([] if vj.get("mode") == "advisory" else vj.get("frames") or []):   # advisory: never a failure
        if frame.get("ok"):
            continue
        view = frame.get("frame") or ""
        if view and not str(view).startswith("qa/"):
            view = "qa/" + str(view)
        for part, expected, saw in _judge_bits(frame.get("reason") or ""):
            out.append({"part": part, "view": view, "expected": expected, "saw": saw[:300],
                        "source": "visual_judge"})
    for line in rep.get("missing") or []:
        text = str(line).strip()
        if text.lower().startswith("visual judge"):
            continue
        low = text.lower()
        if "no edge overlay" in low or low.startswith("line-edge") or " line-edge " in f" {low} ":
            out.append({"part": "lines", "view": "", "expected": _EXPECTED["lines"],
                        "saw": text[:500], "source": "line_edges"})
            continue
        if "mesh_check" in text.lower():
            names = _mesh_names(text) or ["mesh"]
            for name in names:
                out.append({"part": name, "view": "", "expected": _EXPECTED["mesh"], "saw": text[:300],
                            "source": "mesh"})
            continue
        part = _hygiene_part(text)
        out.append({"part": part, "view": "", "expected": _EXPECTED.get(part, _EXPECTED["gate"]),
                    "saw": text[:300], "source": "hygiene"})
    if not rep.get("ok") and not out:
        out.append({"part": "gate", "view": "", "expected": _EXPECTED["gate"], "saw": "gate failed",
                    "source": "gate"})
    return out


def _saw_text(failure):
    saw, view = failure.get("saw") or "", failure.get("view") or ""
    if view and view not in saw:
        return f"{saw} ({view})"
    return saw


def _make_note(failures, dead_ends):
    parts = []
    for f in failures:
        if f.get("part") not in parts:
            parts.append(f.get("part"))
    return {"failed": ", ".join(str(p) for p in parts),
            "expected": " | ".join(f.get("expected") or "" for f in failures),
            "saw": " | ".join(_saw_text(f) for f in failures),
            "fence": parts,
            "dead_ends": dead_ends}


def _dead_ends(history, failures, limit=8):
    want = {normalise(f.get("part")) for f in failures}
    lines = []
    for entry in history:
        for f in entry.get("failures") or []:
            if want and normalise(f.get("part")) not in want:
                continue
            ap = f.get("approach")
            if ap and ap not in lines:
                lines.append(ap)
    return lines[:limit]


def _approach(attempt, failure):
    return f"attempt {attempt}: {failure.get('part')} -> {normalise(failure.get('saw'))[:120]}"


def is_specific(part):
    return normalise(part) not in GENERIC_PARTS and bool(normalise(part))


_LINE_TOKENS = ("shell", "wall", "walls", "roof", "block", "volume", "parapet", "pergola", "eave", "dormer")


def implicated(obj_name, part):
    """b01_wall matches part 'wall' or 'b01_wall'; b01_wall does not match 'roof'.

    A line-edge miss implicates the shell (roof, walls, parapet) so those stay editable.
    """
    n, p = normalise(obj_name).replace(" ", "_"), normalise(part).replace(" ", "_")
    if not p:
        return False
    if n == p or p in n.split("_"):
        return True
    if p == "lines":
        return any(tok in n.split("_") for tok in _LINE_TOKENS)
    return False


# checks that compare an object with the data (structure card, splat); mesh_check is hygiene, so its
# per-object pass is reported but does not lock by default. Config: repair.lock_checks.
DEFAULT_LOCK_CHECKS = ("card_check", "splat_check")
# failures that are about files or paperwork, not about any object's geometry
_FILE_PARTS = {"section", "grid", "critic", "sbs", "walk", "closeup", "handoff", "blend", "qa", "invalid",
               "photos"}


def _whole_building(failure):
    """a blocking failure that names no object but is about the geometry (alignment, colour, a gate or
    mesh miss): it could be any object, so nothing may be frozen while it stands."""
    part = normalise(failure.get("part"))
    if is_specific(failure.get("part")):
        return False
    if failure.get("source") == "hygiene" and part in _FILE_PARTS:
        return False
    return True


def explicit_passes(rep, lock_checks=DEFAULT_LOCK_CHECKS):
    """object name -> checks that named it as passing. Only rep['passed_objects'] counts (each check
    writes the objects it verified and found right); advisory checks never count."""
    out = {}
    advisory = set((rep or {}).get("advisory_checks") or ())
    for name, checks in ((rep or {}).get("passed_objects") or {}).items():
        ok = [c for c in (checks or []) if c in lock_checks and c not in advisory]
        if ok:
            out[name] = ok
    return out


def update_locks(state, snapshot, failures, rep, lock_checks=DEFAULT_LOCK_CHECKS):
    """lock an object only when a check explicitly names it as passing and no blocking failure implicates
    it. Objects nobody named stay editable; advisory results never add or drop a lock."""
    if not snapshot:
        return
    locked = state.setdefault("locked", {})
    blocking = [f for f in failures if not f.get("advisory")]
    if any(_whole_building(f) for f in blocking):
        return
    for name, checks in explicit_passes(rep, lock_checks).items():
        spec = snapshot.get(name)
        if spec is None or name in locked:
            continue
        if any(is_specific(f.get("part")) and implicated(name, f.get("part")) for f in blocking):
            continue
        locked[name] = {"fingerprint": object_fingerprint(spec), "why": "passed " + ", ".join(checks),
                        "locked_at": now_iso()}


def repeated_parts(prev, curr):
    prev_keys = {failure_key(f) for f in prev}
    out = []
    for f in curr:
        if failure_key(f) in prev_keys and f.get("part") not in out:
            out.append(f.get("part"))
    return out


def record(bdir, rep, max_attempts=DEFAULT_MAX_ATTEMPTS, extra=None, snapshot=None,
           lock_checks=DEFAULT_LOCK_CHECKS):
    """append this attempt. stop is 'repeat', 'budget' or None. Writes FAILURE.md unless the gate passed
    with no lock violation."""
    bdir = Path(bdir)
    state = load_state(bdir)
    failures = failures_from_report(rep) + list(extra or [])
    prev = (state["history"][-1].get("failures") or []) if state.get("history") else []
    repeat = same_failure(prev, failures)
    attempt_n = len(state.get("history") or []) + 1
    green = bool(rep.get("ok")) and not extra
    stored = []
    # a pass is not a previous SAW: below-ratio warnings must not make the next miss look like a repeat
    if not green:
        for f in failures:
            item = dict(f)
            item["approach"] = _approach(attempt_n, f)
            stored.append(item)
    state.setdefault("history", []).append({"attempt": attempt_n, "failures": stored,
                                            "keys": [failure_key(f) for f in stored]})
    state["attempts"] = attempt_n
    state["max_attempts"] = int(max_attempts)
    limit = max(1, int(max_attempts))
    if green:
        stop = None
    elif repeat:
        stop = "repeat"
    elif attempt_n >= limit:
        stop = "budget"
    else:
        stop = None
    state["stop"] = stop
    if green:
        state["note"] = None
        write_note(bdir, None)
    else:
        state["note"] = _make_note(failures, _dead_ends(state["history"], failures))
        write_note(bdir, state["note"])
    if snapshot:
        update_locks(state, snapshot, failures, rep if not extra else dict(rep, ok=False), lock_checks)
    save_state(bdir, state)
    return {"stop": stop, "attempt": attempt_n, "note": state.get("note"), "failures": failures,
            "repeated": repeated_parts(prev, failures), "green": green}


def queue_status(stop, pass2, wid, mins, label=""):
    """queue cell for a stopped building. None when the loop has not stopped."""
    if stop not in ("repeat", "budget"):
        return None
    p2 = "pass2 " if pass2 else ""
    if stop == "repeat":
        return f"NEEDS_REVIEW {p2}needs-human repeat {label or 'same'} (W{wid}, {mins:.0f}m)"
    return f"NEEDS_REVIEW {p2}needs-human budget (W{wid}, {mins:.0f}m)"


def repeat_label(parts):
    uniq = []
    for p in parts or []:
        if p not in uniq:
            uniq.append(str(p))
    return "+".join(uniq[:3]) or "same"


# ----------------------------------------------------------------------------- locks
def _round(value, nd=4):
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return round(float(value), nd)
    if isinstance(value, (list, tuple)):
        return [_round(v, nd) for v in value]
    return value


def object_fingerprint(spec):
    """stable hash of transform + mesh stats + vertex hash. Floats are rounded to 1/10 mm."""
    body = {k: _round((spec or {}).get(k)) for k in _FINGER_KEYS}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def changed_locked(locked, snapshot):
    """locked name -> {fingerprint}. A missing object or a different fingerprint is a change."""
    changed = []
    for name, info in (locked or {}).items():
        cur = (snapshot or {}).get(name)
        if cur is None:
            changed.append({"name": name, "why": "missing"})
        elif object_fingerprint(cur) != (info or {}).get("fingerprint"):
            changed.append({"name": name, "why": "hash/transform/mesh changed"})
    return changed


def _blend_files(bdir):
    bdir = Path(bdir)
    if not bdir.is_dir():
        return []
    return sorted(set(bdir.glob("*.blend")) | set(bdir.glob("blends/*.blend")))


def backup_blends(bdir, dest):
    """copy current .blend files to dest. Returns {relative posix path: backup path}."""
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    saved = {}
    bdir = Path(bdir)
    for p in _blend_files(bdir):
        rel = p.relative_to(bdir).as_posix()
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(p), str(target))
        saved[rel] = target
    return saved


def restore_blends(bdir, saved):
    """put the backup back: delete blends the attempt added, overwrite the ones it edited."""
    bdir = Path(bdir)
    keep = set(saved or {})
    for p in _blend_files(bdir):
        if p.relative_to(bdir).as_posix() not in keep:
            p.unlink()
    for rel, src in (saved or {}).items():
        dest = bdir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(src), str(dest))


def blender_bin(cfg):
    """explicit Blender only (gate.blender or $BLENDER). Never guessed from PATH."""
    if not cfg:
        return None
    exe = ((cfg.get("gate") or {}).get("blender")) or os.environ.get("BLENDER")
    return str(exe) if exe else None


def snapshot_building(bdir, blender, timeout=180):
    """newest .blend -> (objects_by_name, ok). ok is False when Blender did not write a snapshot."""
    blends = _blend_files(bdir)
    if not blends:
        return {}, True
    if not blender:
        return {}, False
    blend = newest_blend.pick(blends)
    out_fd, out_name = tempfile.mkstemp(suffix=".json")
    script_fd, script_name = tempfile.mkstemp(suffix=".py")
    os.close(out_fd)
    try:
        with os.fdopen(script_fd, "w", encoding="utf-8") as fh:
            fh.write(SNAPSHOT_SRC)
        try:
            r = subprocess.run([str(blender), "-b", str(blend), "--python-exit-code", "1", "--python", script_name, "--",
                                out_name], capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            return {}, False
        if r.returncode != 0:
            return {}, False
        try:
            data = json.loads(Path(out_name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}, False
        return (data if isinstance(data, dict) else {}), True
    finally:
        for name in (out_name, script_name):
            try:
                os.unlink(name)
            except OSError:
                pass


def lock_failures(observed):
    """extra failures for an attempt that touched a lock or could not be checked."""
    out = []
    for c in (observed or {}).get("changed") or []:
        out.append({"part": c["name"], "view": "blend",
                    "expected": f"locked part {c['name']} stays as it was when it passed",
                    "saw": f"locked part {c['name']} changed ({c['why']}) and the attempt was reverted",
                    "source": "lock"})
    if (observed or {}).get("unverified"):
        out.append({"part": "lock", "view": "blend",
                    "expected": "locked parts verified against the .blend",
                    "saw": "locked parts could not be read back from the .blend",
                    "source": "lock"})
    return out


def after_attempt(bdir, blender, backup):
    """compare the .blend with locked fingerprints. A change restores `backup` and is not a pass."""
    state = load_state(bdir)
    locked = state.get("locked") or {}
    blends = _blend_files(bdir)
    if not locked and not (blender and blends):
        return {"changed": [], "reverted": False, "unverified": False, "snapshot": {}}
    if locked and not blends:
        if backup:
            restore_blends(bdir, backup)
        return {"changed": [{"name": n, "why": "missing"} for n in locked],
                "reverted": bool(backup), "unverified": False, "snapshot": {}}
    snap, ok = snapshot_building(bdir, blender)
    if locked and not ok:
        return {"changed": [], "reverted": False, "unverified": True, "snapshot": {}}
    changed = changed_locked(locked, snap) if locked else []
    if not changed:
        return {"changed": [], "reverted": False, "unverified": False, "snapshot": snap if ok else {}}
    restore_blends(bdir, backup)
    snap2, ok2 = snapshot_building(bdir, blender)
    return {"changed": changed, "reverted": True, "unverified": not ok2,
            "snapshot": snap2 if ok2 else {}}


def unlock(bdir, parts=None):
    """drop every lock, or only the named object(s). Returns the names still locked."""
    state = load_state(bdir)
    locked = state.setdefault("locked", {})
    if parts:
        for name in parts:
            locked.pop(name, None)
    else:
        locked.clear()
    state["unlocked_at"] = now_iso()
    save_state(bdir, state)
    return sorted(locked)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Inspect or unlock a building's repair locks.")
    ap.add_argument("--unlock", metavar="DIR", help="unlock passed parts in this building folder")
    ap.add_argument("--status", metavar="DIR", help="print repair_state.json")
    ap.add_argument("--part", action="append", help="with --unlock, only these object names")
    a = ap.parse_args(argv)
    if not a.unlock and not a.status:
        ap.error("--unlock or --status is required")
    if a.status:
        print(json.dumps(load_state(a.status), indent=2))
        return 0
    left = unlock(a.unlock, a.part)
    print(f"unlocked {a.unlock}" + (f"; still locked: {', '.join(left)}" if left else "; no parts locked"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
