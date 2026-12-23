#!/usr/bin/env python3
"""planted_defects.py - 360-visual-qa check 4: the reviewer must fail copies of the model that are known to be wrong.

    planted_defects.py wiki/<id> --url http://127.0.0.1:8084/v1/chat/completions [--blender PATH]
    planted_defects.py wiki/<id> --prepare [--blender PATH]   # a fresh review session answers instead of the judge
    planted_defects.py wiki/<id> --score verdicts.json        # {"<token>": {"verdict": "PASS|FAIL", "defect": "..."}}

One run (docs/research/planted-defects-blind-naming.md):
  1. inventory of the newest .blend (360-visual-qa/scripts/plant_defects.py in Blender) and a seeded plan with ONE
     defect per copy, every kind that applies: removed (a part's objects deleted), scaled (x 1.2 about its box
     centre), moved (a sibling moved by its own largest box side along its widest horizontal axis), array_missing
     (a fixed-count Array lowered by 1, or one of a row's separate members deleted). A kind that does not apply is
     listed in `skipped` with the reason;
  2. the copies are saved by Blender under opaque names; the real file and every copy are rendered from the same
     photo cameras (the first two proof frames of every targeted row) by render_cams.py
     (judge_evidence.render_with_blender) and composed as photo | model sheets (judge_evidence._compose); metadata
     is stripped and the order shuffled with the run's seed;
  3. each sheet goes to the reviewer: the judge endpoint (visual_judge.complete, one image per request, temperature
     0) or a review session's verdicts file. A candidate FAILs when any sheet FAILs; its reason is the most frequent
     defect named on its failing sheets;
  4. PASSED only when the real copy passes and every planted copy fails with an accepted reason. The run is appended
     to <object>/qa/planted_audit.json with the .blend's sha1, the PASS row count and the seed.
gate_lines() is the gate's reading of that record (parts_gate.check, --review-audit). Exit 0 PASSED, 1 FAILED,
2 no judge / bad input. Standard library, plus what judge_evidence needs for sheets (Pillow, numpy) and Blender.
"""
import argparse
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import parts_gate  # noqa: E402
import review_common as rc  # noqa: E402

SCHEMA = "planted-audit/1"
KEY_SCHEMA = "planted-key/1"
RECORD = "planted_audit.json"
SCALE = 1.2            # the method: "a part scaled by 1.2"
EVERY = 5              # the method: "again every 5 parts"
KINDS = ("removed", "scaled", "moved", "array_missing")
ACCEPT = {"removed": ("missing_part",), "scaled": ("wrong_size",), "moved": ("moved_part",),
          "array_missing": ("missing_repeat", "missing_part")}
REASONS = ("none", "missing_part", "missing_repeat", "wrong_size", "moved_part", "other")
PLANT = Path(__file__).resolve().parents[2] / "360-visual-qa" / "scripts" / "plant_defects.py"
SYSTEM = ("You are a strict, blind reviewer of 3D models. You see ONE image of two panels: LEFT = a real photo, "
          "RIGHT = a 3D model rendered from the same camera. You know nothing else about the model or who built it.")
PROMPT = """Compare the model with the photo, part by part. Reply with ONLY this JSON object:
{"verdict": "PASS", "defect": "none", "note": "..."}
defect is exactly one of:
  none           - every part in the photo is in the model, in the right place and size
  missing_part   - a part seen in the photo is absent from the model
  missing_repeat - one of a set of identical repeated parts is missing
  wrong_size     - a part is visibly larger or smaller than in the photo
  moved_part     - a part is in the wrong place
  other          - any other mismatch of shape
verdict is "PASS" only when defect is "none", otherwise "FAIL". note = one short sentence.
Ignore colour, texture, light, shadow, sky, ground, vegetation and anything around the model."""


# ----------------------------------------------------------------------------- plan
def _box(objs, names):
    lo = [min(objs[n]["min"][k] for n in names) for k in range(3)]
    hi = [max(objs[n]["max"][k] for n in names) for k in range(3)]
    return lo, hi


def _parent(row, ids, bid):
    p = re.sub(r"[^a-z0-9_.-]", "", str(row.get("parent", "")).lower())
    return parts_gate.part_of(p, ids, bid) if p and p not in ("-", "none") else None


def plan(rows, inventory, bid="", seed=0):
    """-> {"defects": [...], "skipped": [{"kind", "reason"}]}. One defect per kind that applies; seeded choices."""
    rng = random.Random(seed)
    objs = (inventory or {}).get("objects") or {}
    by, _invented = parts_gate.map_objects({n: {} for n in objs}, rows, bid)
    by = {rid: sorted(n for n, _i in lst) for rid, lst in by.items() if lst}
    with_obj = sorted(by)
    passed = sorted(r["id"] for r in rows if parts_gate.row_pass(r) and r["id"] in by)

    def prefer(cands, key=lambda c: c):
        own = [c for c in cands if key(c) in passed]
        return sorted(own or cands)

    defects, skipped = [], []
    pool = passed or with_obj
    if not pool:
        return {"defects": [], "skipped": [{"kind": k, "reason": "no PARTS.md row has an object"} for k in KINDS]}
    t = rng.choice(pool)
    defects.append({"kind": "removed", "target": t, "delete": list(by[t])})
    t2 = rng.choice([r for r in pool if r != t] or pool)
    lo, hi = _box(objs, by[t2])
    defects.append({"kind": "scaled", "target": t2, "scale": {"objects": list(by[t2]), "factor": SCALE,
                                                              "centre": [round((a + b) / 2, 5) for a, b in zip(lo, hi)]}})
    ids = [r["id"] for r in rows]
    sib = {(rid, n) for rid in with_obj if len(by[rid]) >= 2 for n in by[rid]}
    groups = {}
    for r in rows:
        p = _parent(r, ids, bid)
        if p and r["id"] in by:
            groups.setdefault(p, []).append(r["id"])
    for rids in groups.values():
        if len(rids) >= 2:
            sib |= {(rid, by[rid][0]) for rid in rids}
    if sib:
        rid, name = rng.choice(prefer(list(sib), key=lambda c: c[0]))
        lo, hi = _box(objs, [name])
        d = [hi[k] - lo[k] for k in range(3)]
        axis = 0 if d[0] >= d[1] else 1
        off = [0.0, 0.0, 0.0]
        off[axis] = round(max(d), 5)
        defects.append({"kind": "moved", "target": rid, "move": {"object": name, "offset": off}})
    else:
        skipped.append({"kind": "moved", "reason": "no sibling: no row with two objects and no two rows under one parent"})
    arr = [(rid, n, m["modifier"], int(m["count"])) for rid in with_obj for n in by[rid]
           for m in objs[n].get("arrays") or [] if int(m.get("count", 0)) >= 2]
    multi = [rid for rid in with_obj if len(by[rid]) >= 2]
    if arr:
        rid, n, mod, count = rng.choice(prefer(arr, key=lambda c: c[0]))
        defects.append({"kind": "array_missing", "target": rid, "array": {"object": n, "modifier": mod, "count": count - 1}})
    elif multi:
        rid = rng.choice(prefer(multi))
        defects.append({"kind": "array_missing", "target": rid, "delete": [by[rid][-1]]})
    else:
        skipped.append({"kind": "array_missing", "reason": "no repeated part (no fixed-count array, no row with two members)"})
    return {"defects": defects, "skipped": skipped}


def proof_order(cell):
    """proof frame ids of a PARTS.md cell in written order, case kept (parentheses are notes)."""
    out = []
    for t in re.split(r"[,;\s]+", re.sub(r"\([^)]*\)", " ", str(cell or ""))):
        if re.search(r"[A-Za-z0-9]", t) and t not in out:
            out.append(t)
    return out


def frames_for(rows, defects, names, per_row=2):
    """the photo cameras every candidate is rendered from: the first `per_row` proof frames of each targeted row
    that exist in frames.json, sorted (the set does not tell which row was targeted)."""
    low = {n.lower(): n for n in names}
    by = {r["id"]: r for r in rows}
    out = set()
    for d in defects:
        got = [low[f.lower()] for f in proof_order(by.get(d["target"], {}).get("proof", "")) if f.lower() in low]
        out.update(got[:per_row])
    return sorted(out)


# ----------------------------------------------------------------------------- Blender (default; tests inject)
def _blender(exe, blend, args, timeout=900):
    cmd = [str(exe), "-b", str(blend), "--python-exit-code", "1", "--python", str(PLANT), "--"] + [str(a) for a in args]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise RuntimeError(f"Blender not found ({exe}); pass --blender or set BLENDER")
    if p.returncode != 0:
        tail = (p.stderr or p.stdout or "").strip().splitlines()
        raise RuntimeError("plant_defects.py failed: " + (tail[-1] if tail else f"exit {p.returncode}"))


def blender_inventory(exe):
    def run(blend, work):
        out = Path(work) / "inventory.json"
        _blender(exe, blend, ["--inventory", out])
        return json.loads(out.read_text(encoding="utf-8"))
    return run


def blender_plant(exe):
    def run(blend, specs, work):
        spec = Path(work) / "defects.json"
        spec.write_text(json.dumps(specs, indent=1), encoding="utf-8")
        _blender(exe, blend, ["--apply", spec])
        missing = [s["out"] for s in specs if not Path(s["out"]).is_file()]
        if missing:
            raise RuntimeError(f"plant_defects.py wrote no copy for {len(missing)} defect(s)")
    return run


def evidence_render(exe, frames_json):
    import judge_evidence

    def run(blend, names, out_dir):
        return judge_evidence.render_with_blender(exe, blend, frames_json, names, out_dir)
    return run


def evidence_compose(photo, render, dest):
    import judge_evidence
    return judge_evidence._compose(Path(photo), Path(render), Path(dest), judge_evidence.DEFAULTS["sheet_height"])


# ----------------------------------------------------------------------------- candidates
def build(bdir, sheet_dir, work, seed, blender=None, inventory_fn=None, plant_fn=None, render_fn=None,
          compose_fn=None, frames_json=None):
    """plan, plant, render and write the blinded sheets -> dict (candidates in the shuffled order)."""
    import judge_evidence
    bdir, work, sheet_dir = Path(bdir), Path(work), Path(sheet_dir)
    rows, probs = parts_gate.load(bdir)
    if rows is None:
        raise RuntimeError("; ".join(probs))
    blend = rc.newest_blend(bdir)
    if blend is None:
        raise RuntimeError(f"no .blend in {bdir} to plant defects in")
    frames_json = frames_json or judge_evidence.find_frames_json(bdir)
    if frames_json is None:
        raise RuntimeError("no raw/frames.json: planted copies are rendered from the photo cameras")
    photos = judge_evidence.photo_index(frames_json)
    exe = blender or os.environ.get("BLENDER") or "blender"
    inv = (inventory_fn or blender_inventory(exe))(blend, work)
    pl = plan(rows, inv, bdir.name, seed)
    if not pl["defects"]:
        raise RuntimeError("no defect can be planted: no PARTS.md row has an object in the .blend")
    frames = frames_for(rows, pl["defects"], list(photos))
    if not frames:
        raise RuntimeError("no proof frame of a targeted row is in raw/frames.json")
    cands = [{"token": rc.token(), "kind": "none", "target": "", "blend": str(blend)}]
    specs = []
    for d in pl["defects"]:
        tok = rc.token()
        out = work / f"{tok}.blend"
        specs.append(dict(d, out=str(out)))
        cands.append({"token": tok, "kind": d["kind"], "target": d["target"], "blend": str(out)})
    (plant_fn or blender_plant(exe))(blend, specs, work)
    random.Random(seed).shuffle(cands)
    render = render_fn or evidence_render(exe, frames_json)
    compose = compose_fn or evidence_compose
    sheet_dir.mkdir(parents=True, exist_ok=True)
    for c in cands:
        renders = render(c["blend"], frames, work / "renders" / c["token"])
        c["sheets"] = []
        for k, f in enumerate(frames):
            tmp = work / "sheets" / f"{c['token']}_{k}.jpg"
            tmp.parent.mkdir(parents=True, exist_ok=True)
            compose(photos[f], renders[f], tmp)
            dest = rc.strip_metadata(tmp, sheet_dir / f"{c['token']}_{k}.jpg")
            c["sheets"].append(str(dest))
    return {"blend": blend, "rows": rows, "plan": pl, "frames": frames, "candidates": cands, "seed": seed}


# ----------------------------------------------------------------------------- replies and score
def sheet_reply(obj_or_text):
    """-> (verdict, defect) of one sheet. An unreadable reply is a FAIL for the reason 'unreadable'."""
    obj = obj_or_text if isinstance(obj_or_text, dict) else rc.parse_reply(obj_or_text)
    if not isinstance(obj, dict):
        return "FAIL", "unreadable"
    v = str(obj.get("verdict", "")).strip().upper()
    d = re.sub(r"[\s-]+", "_", str(obj.get("defect", "")).strip().lower())
    if v not in ("PASS", "FAIL"):
        return "FAIL", "unreadable"
    if d not in REASONS:
        d = "other" if d else ("none" if v == "PASS" else "other")
    if v == "FAIL" or d != "none":
        return "FAIL", ("other" if d == "none" else d)
    return "PASS", "none"


def candidate_verdict(results):
    """sheets [(verdict, defect)] -> (verdict, reason): FAIL when any sheet fails; the most named reason wins,
    ties to the earlier sheet."""
    fails = [d for v, d in results if v == "FAIL"]
    if not fails:
        return "PASS", "none"
    best = max(fails, key=lambda d: (fails.count(d), -fails.index(d)))
    return "FAIL", best


def score(cands):
    """-> (result, reasons, candidate records)."""
    out, reasons = [], []
    for c in cands:
        kind, verdict, said = c["kind"], c.get("verdict"), c.get("said")
        if kind == "none":
            ok = verdict == "PASS"
            if not ok:
                reasons.append(f"the real copy was failed ('{said}'): the reviewer does not tell the real model from "
                               "planted ones, or the model has a defect")
        else:
            ok = verdict == "FAIL" and said in ACCEPT[kind]
            if verdict != "FAIL":
                reasons.append(f"planted '{kind}' on part '{c['target']}' was passed")
            elif not ok:
                reasons.append(f"planted '{kind}' on part '{c['target']}' was failed for '{said}', not "
                               f"{' or '.join(ACCEPT[kind])}")
        out.append({"token": c["token"], "kind": kind, "target": c.get("target", ""),
                    "accepted": list(ACCEPT.get(kind, ("none",))), "verdict": verdict, "said": said, "ok": ok})
    if not any(c["kind"] == "none" for c in cands) or not any(c["kind"] != "none" for c in cands):
        reasons.append("not an audit: it needs the real copy and at least one planted copy")
    return ("PASSED" if not reasons else "FAILED"), reasons, out


def load(bdir):
    return rc.load_record(Path(bdir) / "qa" / RECORD, SCHEMA)


def record_run(bdir, built, cands, reviewer, now=None):
    result, reasons, recs = score(cands)
    blend = Path(built["blend"])
    rows = built["rows"]
    run = {"when": round(now if now is not None else time.time(), 3), "blend": blend.name, "blend_sha1": rc.sha1(blend),
           "blend_mtime": round(blend.stat().st_mtime, 3), "pass_rows": sum(1 for r in rows if parts_gate.row_pass(r)),
           "rows": len(rows), "reviewer": reviewer, "seed": built["seed"], "frames": built["frames"],
           "candidates": recs, "skipped": built["plan"]["skipped"], "result": result, "reasons": reasons}
    doc = load(bdir) or {"schema": SCHEMA, "runs": []}
    doc["runs"].append(run)
    rc.write_record(Path(bdir) / "qa" / RECORD, doc)
    return run


def run_audit(bdir, url="", model="qa-judge", ask_fn=None, seed=None, timeout=120, slot_dir="", now=None, **build_kw):
    """the whole audit with the judge -> run record. rc.Unreachable propagates and nothing is recorded."""
    seed = secrets.randbits(32) if seed is None else int(seed)
    work = Path(tempfile.mkdtemp(prefix="pd_"))
    try:
        built = build(bdir, work / "blind", work, seed, **build_kw)
        for c in built["candidates"]:
            res = [sheet_reply(rc.ask_image(s, SYSTEM, PROMPT, url, model, timeout, slot_dir, ask_fn))
                   for s in c["sheets"]]
            c["verdict"], c["said"] = candidate_verdict(res)
        return record_run(bdir, built, built["candidates"], f"judge:{model}", now)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def prepare(bdir, seed=None, **build_kw):
    """blinded sheets for a review session in <scene>/work/review/<id>/planted/; the key outside -> package dir."""
    seed = secrets.randbits(32) if seed is None else int(seed)
    pkg, keys = rc.review_dirs(bdir)
    pkg = pkg / "planted"
    if pkg.exists():
        shutil.rmtree(pkg)
    work = keys / "planted_work"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    built = build(bdir, pkg, work, seed, **build_kw)
    (pkg / "REVIEW.md").write_text(
        "# Model review\n\nEach image is LEFT = a real photo, RIGHT = a 3D model from the same camera. Images that "
        "share a name before '_' are views of one model. Judge each model as PROMPT below says and write verdicts.json "
        "as {\"<name before _>\": {\"verdict\": \"PASS|FAIL\", \"defect\": \"...\"}}. Do not open any other file.\n\n"
        + PROMPT + "\n", encoding="utf-8")
    key = {"schema": KEY_SCHEMA, "blend": str(built["blend"]), "blend_sha1": rc.sha1(built["blend"]),
           "seed": seed, "frames": built["frames"], "plan": built["plan"],
           "candidates": [{k: c[k] for k in ("token", "kind", "target")} for c in built["candidates"]]}
    rc.write_record(keys / "planted_key.json", key)
    for f in work.glob("*.blend"):
        f.unlink()
    return pkg


def score_session(bdir, verdicts_path, now=None):
    """a review session's verdicts.json against the key -> run record."""
    _pkg, keys = rc.review_dirs(bdir)
    key = rc.load_record(keys / "planted_key.json", KEY_SCHEMA)
    if key is None:
        raise RuntimeError("no planted_key.json: run --prepare first")
    blend = rc.newest_blend(bdir)
    if blend is None or rc.sha1(blend) != key["blend_sha1"]:
        raise RuntimeError("the .blend changed since --prepare: prepare and review again")
    verdicts = json.loads(Path(verdicts_path).read_text(encoding="utf-8"))
    cands = []
    for c in key["candidates"]:
        v, d = sheet_reply(verdicts.get(c["token"]) if isinstance(verdicts.get(c["token"]), dict) else None)
        cands.append(dict(c, verdict=v, said=d))
    rows, _p = parts_gate.load(bdir)
    built = {"blend": blend, "rows": rows or [], "plan": key["plan"], "frames": key["frames"], "seed": key["seed"]}
    return record_run(bdir, built, cands, "session", now)


# ----------------------------------------------------------------------------- the gate's reading
def required_pass_rows(n):
    """an audit at 0 PASS rows covers PASS 1-5, one at >= 5 covers 6-10, ..."""
    return EVERY * ((int(n) - 1) // EVERY) if n > 0 else 0


def gate_lines(bdir, rows, mode="auto", fresh_slack=5.0):
    """(failures, warnings) of qa/planted_audit.json for the current PASS rows. mode off | auto | require."""
    if mode == "off":
        return [], []
    passed = [r["id"] for r in rows if parts_gate.row_pass(r)]
    n = len(passed)
    if n == 0:
        return [], []
    doc = load(bdir)
    runs = [r for r in (doc or {}).get("runs") or [] if isinstance(r, dict)]
    if not runs:
        msg = (f"planted: {n} PASS part(s) and no planted-defect audit (qa/{RECORD}; 360-visual-qa check 4, "
               "planted_defects.py)")
        return ([msg], []) if mode == "require" else ([], [msg])
    last = max(runs, key=lambda r: float(r.get("when") or 0))
    kinds = [c.get("kind") for c in last.get("candidates") or []]
    if "none" not in kinds or not any(k in KINDS for k in kinds):
        return [f"planted: the newest audit in qa/{RECORD} is not an audit (it needs the real copy and a planted copy)"], []
    if last.get("result") != "PASSED":
        why = "; ".join((last.get("reasons") or ["result not PASSED"])[:3])
        return [f"planted: reviewer audit FAILED ({why}): the PASS verdicts of {n} part(s) are void until the reviewer "
                f"catches every planted defect ({', '.join(passed[:8])}{', ...' if n > 8 else ''})"], []
    fails = []
    blend = rc.newest_blend(bdir)
    if blend is not None:
        if last.get("blend_sha1") and last["blend_sha1"] != rc.sha1(blend):
            fails.append(f"planted: the newest audit is of {last.get('blend')}, not the newest .blend {blend.name}: "
                         "audit the current version")
        elif float(last.get("when") or 0) < blend.stat().st_mtime - fresh_slack:
            fails.append(f"planted: the newest audit is older than {blend.name}: audit the current version")
    need = required_pass_rows(n)
    if int(last.get("pass_rows") or 0) < need:
        fails.append(f"planted: {n} PASS part(s) and the newest audit was run at {last.get('pass_rows')} PASS row(s); "
                     f"every {EVERY} parts need a new audit (run at >= {need} PASS rows)")
    return fails, []


def needed(bdir, rows, fresh_slack=5.0):
    """True when the gate would fail or warn on the audit (the gate then runs one, with a judge)."""
    f, w = gate_lines(bdir, rows, "require", fresh_slack)
    return bool(f or w)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("building_dir")
    ap.add_argument("--url", default="")
    ap.add_argument("--model", default="qa-judge")
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--blender", default=os.environ.get("BLENDER") or "blender")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--prepare", action="store_true", help="write blinded sheets for a review session")
    ap.add_argument("--score", help="verdicts.json from that session")
    a = ap.parse_args(argv)
    try:
        if a.prepare:
            print(f"planted_defects: package {prepare(a.building_dir, a.seed, blender=a.blender)}")
            return 0
        if a.score:
            run = score_session(a.building_dir, a.score)
        elif a.url:
            run = run_audit(a.building_dir, a.url, a.model, seed=a.seed, timeout=a.timeout, blender=a.blender)
        else:
            ap.error("give --url, --prepare or --score")
    except rc.Unreachable as exc:
        print(f"planted_defects: judge unreachable ({exc}); nothing recorded")
        return 2
    except RuntimeError as exc:
        print(f"planted_defects: {exc}")
        return 2
    print(f"planted_defects: {run['result']} ({len(run['candidates'])} copies, skipped "
          f"{[s['kind'] for s in run['skipped']]})")
    for r in run["reasons"]:
        print("  " + r)
    return 0 if run["result"] == "PASSED" else 1


if __name__ == "__main__":
    sys.exit(main())
