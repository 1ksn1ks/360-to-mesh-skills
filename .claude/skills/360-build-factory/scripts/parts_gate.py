#!/usr/bin/env python3
"""parts_gate.py - the universal method's checks that can be read from files (docs/research/gate-checks-universal-method.md).

    check(bdir, objects=None, newest_mtime=None, fresh_slack=5.0, need_objects=True) -> (ok, failure lines, info)

Reads wiki/<id>/PARTS.md (360-staged-modelling "Universal method", row rule A) and checks:
  registry   (360-visual-qa check 6) every object maps to one row (an object without a row is an invented part);
             the instance count of a row that has objects or is PASS equals its locked count; a PASS row has its
             object; every row has >= 2 distinct proof frames, a numeric count and a size source of fit|cloud|ratio.
             objects = {name: mesh_check record}; a record's "instances" (mesh_check.instance_count) counts the copies
             one object renders (fixed-count arrays, mirrors). None = no object list: with need_objects the registry
             fails and says so, without it (the gate's auto mode) that part is a warning in info["warnings"].
  held by    every row names the rows that hold it, or `ground`, and every chain of holders ends in the ground. joints()
             hands the cells to mesh_check.py --parts, which measures them on the model
             (docs/research/022-universal-contact-region.md).
  region     region_lines(): region.json, the boxes around the object in its photos, can be used on the cloud.
  negative   (check 5) a HANDOFF.md, JUDGE_NOTE.md or *review*.md|.txt line that names a PASS part and holds a word
             of check 5's list fails, unless a negation earlier in the same clause cancels it ("no gap").
  part fits  (360-outline-fit 4b) a `fit` row that is PASS or has objects passes only with >= 2 frames scoring
             metrics.json parts[<part>], each median <= 4 px with >= 10 samples, newer than the newest .blend minus
             fresh_slack. In the part's own folder work/planefit/<id>/<part>/ every frame must score the part.
             The file must hold pf_fit's displaced-copy test (else "not run", a failure). A part the photo lines do not
             tell from its moved copies is a NOTE in info["warnings"]; info["position_shown"] = all fitted parts together
             pass that test (docs/research/honest-checks.md).
  spread     (360-staged-modelling A) with raw/frames.json, every row's proof frames are solved cameras and two of them
             are >= 30 deg apart: the 3D angle between their viewing rays at the part centre (split_frames.py).
  held out   (4b, 360-visual-qa check 2) a `fit` row is also scored on frames the fit did not use: split.json held_out
             (else frames_used.json minus the fitted frames) is disjoint from the proof frames by name and by camera
             centre, and every held-out frame scores the part in metrics_heldout.json (<= 4 px, >= 10 samples), newer
             than params.json and the newest .blend. No held-out frame passes only when split.json says `few` and no
             other frame in frames_used.json sees the part (docs/research/held-out-frames.md).
  review     (360-visual-qa checks 3 and 4, review="auto"|"require") qa/blind_naming.json: every PASS part named
             blind as its PARTS.md noun from its current close-up, an organic part failing twice in a row asks for
             NEEDS_REVIEW (blind_naming.gate_lines); qa/planted_audit.json: the newest reviewer audit PASSED on the
             newest .blend and was run at >= 5 * floor((PASS rows - 1) / 5) PASS rows, else every PASS verdict is void
             (planted_defects.gate_lines). auto = missing records are warnings (docs/research/planted-defects-blind-naming.md).
Stdlib only (region_lines: numpy). No threshold here is new: 4 px and 10 samples are pf_fit's --edge-ok and PART_MIN_SAMPLES, 2 frames and
30 deg are the method's proof-frame rule, 1 mm is split_frames' same-centre test, fresh_slack is the gate's own.
"""
import review_common  # noqa: F401,E402
import json
import re
import sys
from pathlib import Path

_OUTLINE = Path(__file__).resolve().parents[2] / "360-outline-fit" / "scripts"
if str(_OUTLINE) not in sys.path:
    sys.path.insert(0, str(_OUTLINE))
import metrics_file  # noqa: E402
import split_frames  # noqa: E402

PARTS_FILE = "PARTS.md"
REGION_FILE = "region.json"
NOT_SHOWN = "NOTE position not shown by the photo lines"       # within 4 px, but its moved copies are too: look at it
SIZE_SOURCES = ("fit", "cloud", "ratio")
EDGE_PX = 4.0          # pf_fit --edge-ok default; 360-outline-fit section 4b
MIN_SAMPLES = 10       # pf_fit.PART_MIN_SAMPLES; section 4b
MIN_FRAMES = 2         # the universal method: >= 2 proof frames (two views for a 3D size)
MIN_SPREAD_DEG = split_frames.MIN_SPREAD_DEG     # 30: the method's rule, one view_budget sector
FRAMES_REL = ("raw", "frames.json")
HELDOUT_FILE = f"metrics_{split_frames.HELDOUT_TAG}.json"
NEGATIVE_WORDS = ("lumpy", "blocky", "fake", "gap", "floating", "sloppy", "odd", "crude", "wrong", "off")
_B = r"(?<![A-Za-z0-9])"
_E = r"(?![A-Za-z0-9])"
_NEGATIVE_RE = re.compile(_B + r"(lumpy|blocky|fake|gaps?|gapped|floating|sloppy|odd|crude|wrong|off)" + _E, re.I)
_NEGATION_RE = re.compile(_B + r"(?:no|not|never|without|none|nothing|zero)" + _E + r"|n't" + _E, re.I)
_CLAUSE_RE = re.compile(r"[.,;:!?|]|" + _B + r"(?:but|however|yet|still)" + _E, re.I)
_SUFFIX = r"(?:[._-](?:\d+|l|r))*"
COLUMNS = ("id", "noun", "parent", "family", "count", "symmetry", "held", "proof", "size", "status")


# ----------------------------------------------------------------------------- PARTS.md
def _clean(cell):
    return re.sub(r"[`*]", "", cell).strip()


def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _columns(head):
    cols = {}
    for i, h in enumerate(head):
        for key in COLUMNS:
            if key in cols:
                continue
            if (key == "id" and (h == "id" or h.startswith("id "))) or (key != "id" and key in h):
                cols[key] = i
                break
    return cols


def _no_parens(text):
    return re.sub(r"\([^)]*\)", " ", text)


def proof_frames(cell):
    """distinct frame ids in a proof-frames cell (text in parentheses is a note, not a frame)."""
    toks = re.split(r"[,;\s]+", _no_parens(cell))
    return sorted({t.lower() for t in toks if re.search(r"[A-Za-z0-9]", t)})


def read_parts(path):
    """-> (rows, problems). rows: dicts with the COLUMNS keys found plus 'line'; None when there is no table."""
    lines = Path(path).read_text(encoding="utf-8", errors="ignore").splitlines()
    start, cols = None, {}
    for i, ln in enumerate(lines):
        if ln.strip().startswith("|"):
            cols = _columns([_clean(c).lower() for c in _cells(ln)])
            if "id" in cols and "status" in cols:
                start = i
                break
    if start is None:
        return None, [f"{PARTS_FILE}: no table with an id and a status column (360-staged-modelling, Universal method A)"]
    rows = []
    for j in range(start + 1, len(lines)):
        ln = lines[j]
        if not ln.strip().startswith("|"):
            break
        cells = _cells(ln)
        if all(set(c) <= set("-: ") for c in cells):
            continue
        row = {k: _clean(cells[i]) if i < len(cells) else "" for k, i in cols.items()}
        row["id"] = row.get("id", "").lower()
        row["line"] = j + 1
        rows.append(row)
    return rows, []


def row_count(row):
    m = re.search(r"\d+", _no_parens(row.get("count", "")))
    return int(m.group(0)) if m else None


def row_size(row):
    w = re.findall(r"[a-z]+", row.get("size", "").lower())
    return w[0] if w else ""


def row_pass(row):
    w = re.findall(r"[A-Za-z_]+", row.get("status", ""))
    return bool(w) and w[0].upper() == "PASS"


# ----------------------------------------------------------------------------- registry
def part_of(name, ids, bid=""):
    """the row id an object name maps to: '<bid>_' dropped (case ignored), then a row id plus only instance
    suffixes (.001, _02, _L, _R). The longest row id wins. None = no row (an invented part)."""
    n = name.lower()
    pre = f"{bid.lower()}_" if bid else ""
    if pre and n.startswith(pre):
        n = n[len(pre):]
    for rid in sorted(ids, key=len, reverse=True):
        if rid and re.fullmatch(re.escape(rid) + _SUFFIX, n):
            return rid
    return None


def map_objects(objects, rows, bid=""):
    """-> ({row id: [(object, instances)]}, [objects with no row])."""
    ids = [r["id"] for r in rows]
    by, invented = {}, []
    for name in sorted(objects or {}):
        rid = part_of(name, ids, bid)
        rec = (objects or {}).get(name) or {}
        inst = rec.get("instances", 1) if isinstance(rec, dict) else 1
        if rid is None:
            invented.append(name)
        else:
            by.setdefault(rid, []).append((name, inst))
    return by, invented


def holders(row, ids, bid=""):
    """The `held by` cell -> ([(row id or "ground", set in)], [names that are no other row]). Commas or `and` separate the
    names, text in parentheses is a note, and `in <row>` says that the photos show the part set into that row."""
    found, unknown = [], []
    for text in re.split(r"[,;+&]|\sand\s", _no_parens(row.get("held", "")).lower()):
        how, name = re.fullmatch(r"\s*(?:((?:set\s+)?in(?:to)?|on)\s+)?(?:the\s+)?(.*?)\s*", text).groups()
        rid = "ground" if name == "ground" else part_of(name, ids, bid)
        if rid and rid != row["id"]:
            found.append((rid, bool(how) and how != "on"))
        elif name:
            unknown.append(name)
    return found, unknown


def held_by(rows, bid=""):
    """(failures, {row id: [(row id or "ground", set in)]}): what holds every row, down to the ground."""
    ids, fails, held, down = [r["id"] for r in rows if r["id"]], [], {}, {"ground"}
    for r in rows:
        if not r["id"]:
            continue
        held[r["id"]], unknown = holders(r, ids, bid)
        if unknown or not held[r["id"]]:
            down.add(r["id"])                                        # reported here, not again for what it holds
            fails.append(f"parts: row '{r['id']}' " + (f"is held by '{unknown[0]}', which is no other row" if unknown else
                                                       "has no `held by`") + ": name the rows that hold it, or `ground`")
    more = down
    while more:
        more = {i for i, hs in held.items() if i not in down and any(h in down for h, _in in hs)}
        down |= more
    loose = [i for i in held if i not in down]
    if loose:
        fails.append("parts: rows " + ", ".join(f"'{i}'" for i in loose) + " hold each other and nothing joins them to the "
                     "ground: one `held by` must name `ground` or a row that stands on it")
    return fails, held


def joints(rows, names, bid=""):
    """For mesh_check.py --parts -> (failures of the cells, {object: (its row, [(row id or "ground", set in, [the objects of
    that row])])}, the objects of organic rows). An object without a row is left out."""
    fails, held = held_by(rows, bid)
    ids, objs = list(held), {}
    of = {n: part_of(n, ids, bid) for n in names}
    for n, rid in of.items():
        objs.setdefault(rid, []).append(n)
    organic = {r["id"] for r in rows if "organic" in r.get("family", "").lower()}
    return (fails, {n: (rid, [(h, set_in, objs.get(h, [])) for h, set_in in held[rid]]) for n, rid in of.items() if rid},
            {n for n, rid in of.items() if rid in organic})


def registry(rows, objects, bid=""):
    """review check 6 + row rule A. objects None = no object list."""
    fails, seen = [], set()
    for r in rows:
        rid = r["id"]
        where = f"{PARTS_FILE}:{r['line']}"
        if not rid:
            fails.append(f"parts: {where} row has no id")
            continue
        if rid in seen:
            fails.append(f"parts: {where} row id '{rid}' appears twice")
        seen.add(rid)
        n = len(proof_frames(r.get("proof", "")))
        if n < MIN_FRAMES:
            fails.append(f"parts: row '{rid}' has {n} proof frame(s); a row needs >= {MIN_FRAMES} (not built)")
        if row_count(r) is None:
            fails.append(f"parts: row '{rid}' count '{r.get('count', '')}' is not a number (count it and lock it)")
        if row_size(r) not in SIZE_SOURCES:
            fails.append(f"parts: row '{rid}' size source '{r.get('size', '')}' is not one of fit, cloud, ratio")
    fails += held_by(rows, bid)[0]
    if objects is None:
        fails.append("parts: no object list to check PARTS.md against (run the gate with --mesh-check)")
        return fails
    by, invented = map_objects(objects, rows, bid)
    for name in invented:
        fails.append(f"parts: invented part: object '{name}' has no PARTS.md row")
    for r in rows:
        rid, count = r["id"], row_count(r)
        objs = by.get(rid, [])
        unfixed = [name for name, inst in objs if inst is None]
        for name in unfixed:
            fails.append(f"parts: row '{rid}' object '{name}': array count not fixed (use a fixed-count Array)")
        if row_pass(r) and not objs:
            fails.append(f"parts: row '{rid}' is PASS but the model has no object for it ({bid}_{rid})")
        elif (objs or row_pass(r)) and count is not None and not unfixed:
            inst = sum(int(i) for _n, i in objs)
            if inst != count:
                fails.append(f"parts: row '{rid}' has {inst} instance(s) in the model, PARTS.md count is {count} "
                             f"({', '.join(n for n, _i in objs)})")
    return fails


# ----------------------------------------------------------------------------- negative words
def review_files(bdir):
    bdir = Path(bdir)
    out = [p for p in (bdir / "HANDOFF.md", bdir / "JUDGE_NOTE.md") if p.is_file()]
    more = list(bdir.glob("*")) + (list((bdir / "qa").rglob("*")) if (bdir / "qa").is_dir() else [])
    out += sorted(p for p in more if p.is_file() and "review" in p.name.lower() and p.suffix.lower() in (".md", ".txt"))
    return out


def negative_hits(line):
    """check 5 words in a line that no earlier negation in the same clause cancels."""
    hits = []
    for m in _NEGATIVE_RE.finditer(line):
        cut = [c.end() for c in _CLAUSE_RE.finditer(line, 0, m.start())]
        clause = line[(cut[-1] if cut else 0):m.start()]
        if not _NEGATION_RE.search(clause):
            hits.append(m.group(1).lower())
    return hits


def _names_part(line, row, bid):
    terms = [row["id"]] + ([f"{bid}_{row['id']}"] if bid else [])
    noun = row.get("noun", "").strip().lower()
    if len(noun) >= 3:
        terms.append(noun)
    return any(re.search(_B + re.escape(t) + _E, line, re.I) for t in terms if t)


def negative_lines(bdir, rows, bid=""):
    """review check 5: a PASS part named on a review or HANDOFF line with a negative word fails."""
    passed = [r for r in rows if r["id"] and row_pass(r)]
    fails = []
    for p in review_files(bdir):
        for k, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            hits = negative_hits(line)
            if not hits:
                continue
            for r in passed:
                if _names_part(line, r, bid):
                    fails.append(f"parts: negative word '{hits[0]}' about PASS part '{r['id']}' in {p.name}:{k}: "
                                 f"{line.strip()[:140]} (fix the part now, or set its row to NEEDS_REVIEW)")
    return fails


# ----------------------------------------------------------------------------- per-part fits
def _metrics_docs(bdir):
    import factory_runner as stage_sessions
    out = []
    for p in stage_sessions.part_metrics_files(bdir):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict):
            continue
        frames = {k: v for k, v in doc.items() if isinstance(v, dict) and "pass" in v}
        raw = doc.get("_written_at")
        when = float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else p.stat().st_mtime
        out.append((p, frames, when))
    return out


def _part_entry(frame, rid):
    for k, v in (frame.get("parts") or {}).items():
        if str(k).lower() == rid:
            return v
    return None


def part_fit(rid, docs, newest_mtime=None, fresh_slack=5.0, proof=(), cams=None, ps=None):
    """(ok, line) for one part from [(path, frames, when)]: the proof fit, then its held-out score. proof = the row's
    PARTS.md proof frames, cams = read_cameras(raw/frames.json) or None (the same-centre test is then skipped).
    ps (a list) gets the displaced-copy p of a part that passes: the worse one of the proof and the held-out frames."""
    cands = [d for d in docs if any(_part_entry(v, rid) is not None for v in d[1].values())]
    if not cands:
        return False, (f"parts: part '{rid}' has no per-part fit result (metrics.json parts['{rid}'] from pf_fit.py "
                       f"--parts {rid}, 360-outline-fit section 4b)")
    path, frames, when = max(cands, key=lambda d: d[2])
    if newest_mtime is not None and when < newest_mtime - fresh_slack:
        return False, (f"parts: part '{rid}' fit result {path} is older than the newest .blend: re-score with "
                       "pf_fit.py --eval-only after the last save")
    scored = {f: _part_entry(v, rid) for f, v in frames.items() if _part_entry(v, rid) is not None}
    if path.parent.name.lower() == rid:
        unseen = sorted(set(frames) - set(scored))
        if unseen:
            return False, (f"parts: part '{rid}' is not scored (fewer than {MIN_SAMPLES} samples) in proof frame(s) "
                           f"{', '.join(unseen[:6])} of {path}")
    if len(scored) < MIN_FRAMES:
        return False, f"parts: part '{rid}' is scored in {len(scored)} frame(s) of {path}; needs >= {MIN_FRAMES}"
    bad = []
    for f in sorted(scored):
        v = scored[f]
        try:
            med, n = float(v[0]), int(v[1])
        except (TypeError, ValueError, IndexError):
            bad.append(f"{f} unreadable")
            continue
        if med > EDGE_PX or n < MIN_SAMPLES:
            bad.append(f"{f} {med:g} px ({n} samples)")
    if bad:
        return False, (f"parts: part '{rid}' per-part fit above {EDGE_PX:g} px or under {MIN_SAMPLES} samples in "
                       f"{len(bad)}/{len(scored)} frame(s) of {path}: " + ", ".join(bad[:6]))
    doc = _read_json(path)
    shown, why = metrics_file.displaced_ok(doc, rid)
    if shown is None:
        return False, f"parts: part '{rid}' proof frames of {path}: {why}"
    ok, line = held_out_fit(rid, path, frames, proof, cams, newest_mtime, fresh_slack)
    if not ok:
        return False, line
    if ps is not None:
        both = [metrics_file.displaced_p(d, rid) for d in (doc, _read_json(path.parent / HELDOUT_FILE))]
        ps.append(max(p for p in both if p is not None))
    return True, (f"parts: part '{rid}' {len(scored)}/{len(scored)} proof frames <= {EDGE_PX:g} px, {line} ({path}); "
                  + (why if shown else f"{NOT_SHOWN}: {why}"))


# ----------------------------------------------------------------------------- held-out frames
def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _frames_used(folder):
    doc = _read_json(Path(folder) / "frames_used.json")
    if not isinstance(doc, list):
        return None
    return doc


def _bad_frame(entry):
    """None when a part entry passes, else why not."""
    if entry is None:
        return f"not scored (< {MIN_SAMPLES} samples)"
    try:
        med, n = float(entry[0]), int(entry[1])
    except (TypeError, ValueError, IndexError):
        return "unreadable"
    if med > EDGE_PX or n < MIN_SAMPLES:
        return f"{med:g} px ({n} samples)"
    return None


def held_out_fit(rid, path, frames, proof=(), cams=None, newest_mtime=None, fresh_slack=5.0):
    """(ok, line): the held-out score of the fit whose metrics.json is `path` with frames `frames`."""
    folder = Path(path).parent
    split = split_frames.read_split(str(folder))
    used = _frames_used(folder)
    fit = {str(f) for f in frames} | {str(f) for f in proof} | {str(f) for f in (split or {}).get("proof") or []}
    fit_low = {f.lower() for f in fit}
    used_names = [str(o.get("frame")) for o in used or [] if isinstance(o, dict) and o.get("frame") is not None]
    if split is not None:
        held = [str(f) for f in split.get("held_out") or []]
        src = f"{folder / split_frames.SPLIT_FILE}"
    elif used is not None:
        held = [f for f in used_names if f.lower() not in fit_low]
        src = f"{folder / 'frames_used.json'} minus the fitted frames"
    else:
        return False, (f"parts: part '{rid}' has no held-out set: no {split_frames.SPLIT_FILE} or frames_used.json "
                       f"next to {path} (fit each `fit` part in work/planefit/<id>/<part>/ and run split_frames.py)")
    both = sorted({f for f in held if f.lower() in fit_low})
    if both:
        return False, (f"parts: part '{rid}' proof and held-out frames overlap ({', '.join(both[:6])}): a frame the "
                       f"fit used is not a held-out frame ({src})")
    if cams:
        fit_c = [(f, split_frames.lookup(cams, f)) for f in sorted(fit)]
        for h in held:
            hc = split_frames.lookup(cams, h)
            for f, fc in fit_c:
                if hc is not None and fc is not None and split_frames.same_place(hc["C"], fc["C"]):
                    return False, (f"parts: part '{rid}' held-out frame {h} shares a camera position with proof frame "
                                   f"{f} (same centre within 1 mm): it is not independent of the fit ({src})")
    if not held:
        others = [f for f in used_names if f.lower() not in fit_low and
                  f not in ((split or {}).get("set_aside") or [])]
        if others:
            return False, (f"parts: part '{rid}' has no held-out frame, but frames_used.json shows other frames that see "
                           f"the part ({', '.join(others[:6])}): score them with --eval-only --tag "
                           f"{split_frames.HELDOUT_TAG}")
        if split is not None and split.get("status") == "few":
            return True, "no held-out frame exists (split.json: few)"
        return False, (f"parts: part '{rid}' has no held-out frame and no split.json saying so: run split_frames.py "
                       f"in {folder}")
    hpath = folder / HELDOUT_FILE
    hdoc = _read_json(hpath)
    if not isinstance(hdoc, dict):
        return False, (f"parts: part '{rid}' was scored only on its proof frames: no {HELDOUT_FILE} in {folder} for "
                       f"{len(held)} held-out frame(s) (pf_fit.py --eval-only --tag {split_frames.HELDOUT_TAG} "
                       f"--only-frames {','.join(held[:8])}{',...' if len(held) > 8 else ''})")
    raw = hdoc.get("_written_at")
    when = float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else hpath.stat().st_mtime
    params = folder / "params.json"
    if params.is_file() and when < params.stat().st_mtime - fresh_slack:
        return False, (f"parts: part '{rid}' held-out result {hpath} is older than {params}: re-score the held-out "
                       f"frames after the last fit")
    if newest_mtime is not None and when < newest_mtime - fresh_slack:
        return False, (f"parts: part '{rid}' held-out result {hpath} is older than the newest .blend: re-score the "
                       "held-out frames after the last save")
    hframes = {str(k): v for k, v in hdoc.items() if isinstance(v, dict) and "pass" in v}
    used_fit = sorted(f for f in hframes if f.lower() in fit_low)
    if used_fit:
        return False, (f"parts: part '{rid}' {HELDOUT_FILE} scores proof frame(s) {', '.join(used_fit[:6])}: held-out "
                       f"scores use only frames the fit did not use")
    low = {k.lower(): v for k, v in hframes.items()}
    bad = []
    for h in held:
        why = _bad_frame(_part_entry(low[h.lower()], rid) if h.lower() in low else None)
        if why:
            bad.append(f"{h} {why}")
    if bad:
        return False, (f"parts: part '{rid}' held-out frame(s) above {EDGE_PX:g} px or under {MIN_SAMPLES} samples "
                       f"in {len(bad)}/{len(held)} of {hpath}: " + ", ".join(bad[:6]))
    shown, why = metrics_file.displaced_ok(hdoc, rid)
    if shown is None:
        return False, f"parts: part '{rid}' held-out frames of {hpath}: {why}"
    return True, (f"{len(held)}/{len(held)} held-out frames <= {EDGE_PX:g} px, "
                  + (why if shown else f"{NOT_SHOWN}: {why}"))


# ----------------------------------------------------------------------------- proof-frame spread
def frames_file(bdir):
    """raw/frames.json of the scene: in the object folder, its parent or the scene root (artifact_gate's roots)."""
    bdir = Path(bdir)
    for root in (bdir, bdir.parent, bdir.parent.parent):
        p = root.joinpath(*FRAMES_REL)
        if p.is_file():
            return p
    return None


def cameras(bdir):
    """(cams or None, problem or None)."""
    p = frames_file(bdir)
    if p is None:
        return None, None
    try:
        return split_frames.read_cameras(p), None
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        return None, f"parts: {p} cannot be read ({exc})"


def _fit_dirs(bdir):
    import factory_runner as stage_sessions
    return stage_sessions._work_dirs(bdir)


def _folder_centre(folder, cams):
    split = split_frames.read_split(str(folder))
    if split is not None and isinstance(split.get("centre"), list) and len(split["centre"]) == 3:
        return [float(x) for x in split["centre"]]
    return split_frames.centre_from_frames_used(_frames_used(folder), cams)


def row_centre(bdir, row, rows, cams):
    """(centre, source) of a row: its fit folder (split.json, then frames_used.json), then its parents' folders, then
    the object's fit, then the median of its other parts, then the point closest to the proof frames' optical axes."""
    ids = {r["id"]: r for r in rows}
    dirs = _fit_dirs(bdir)

    def part_dir(rid):
        for d in dirs:
            for c in sorted(d.iterdir()) if d.is_dir() else []:
                if c.is_dir() and c.name.lower() == rid:
                    return c
        return None

    seen, cur = set(), row
    while cur is not None and cur["id"] not in seen:
        seen.add(cur["id"])
        d = part_dir(cur["id"])
        c = _folder_centre(d, cams) if d is not None else None
        if c is not None:
            return c, str(d)
        par = re.sub(r"[^a-z0-9_.-]", "", cur.get("parent", "").lower())
        par = part_of(par, list(ids), Path(bdir).name) if par else None
        cur = ids.get(par) if par else None
    for d in dirs:
        c = _folder_centre(d, cams)
        if c is not None:
            return c, str(d)
    others = [c for c in (_folder_centre(x, cams) for d in dirs for x in sorted(d.iterdir()) if x.is_dir())
              if c is not None]
    if others:
        return [split_frames._median([c[k] for c in others]) for k in range(3)], "median of the part fits"
    cl = [split_frames.lookup(cams, f) for f in proof_frames(row.get("proof", ""))]
    c = split_frames.axes_centre([x for x in cl if x is not None])
    return (c, "proof frames' optical axes") if c is not None else (None, None)


def proof_spread(bdir, rows, cams):
    """the method's "two proof frames >= 30 deg apart", from the solved cameras."""
    fails = []
    for r in rows:
        names = proof_frames(r.get("proof", ""))
        if not r["id"] or len(names) < MIN_FRAMES:
            continue                                    # the registry already fails the count
        missing = [n for n in names if split_frames.lookup(cams, n) is None]
        if missing:
            fails.append(f"parts: row '{r['id']}' proof frame(s) {', '.join(missing[:6])} not in raw/frames.json "
                         "(a proof frame is a solved camera)")
            continue
        centre, src = row_centre(bdir, r, rows, cams)
        if centre is None:
            fails.append(f"parts: row '{r['id']}' proof-frame spread cannot be checked: no part centre (no split.json "
                         "or frames_used.json for it or its parent, and its proof frames' optical axes are parallel)")
            continue
        spread = split_frames.max_spread(centre, [split_frames.lookup(cams, n)["C"] for n in names])
        if spread < MIN_SPREAD_DEG:
            fails.append(f"parts: row '{r['id']}' proof frames {', '.join(names[:6])} are within {spread:.1f} deg of "
                         f"each other at the part centre ({src}); two must be >= {MIN_SPREAD_DEG:g} deg apart "
                         "(split_frames.py picks them)")
    return fails


def part_fits(bdir, rows, active, newest_mtime=None, fresh_slack=5.0, good=None, ps=None):
    """section 4b for every `fit` row in `active` (row ids that are PASS or have objects): proof fit and held-out.
    -> failure lines; the lists `good` and `ps` get the lines (NOT_SHOWN included) and p values of the parts that pass."""
    docs = _metrics_docs(bdir)
    cams, _prob = cameras(bdir)
    fails = []
    for r in rows:
        if r["id"] in active and row_size(r) == "fit":
            ok, line = part_fit(r["id"], docs, newest_mtime, fresh_slack, proof_frames(r.get("proof", "")), cams, ps)
            if not ok:
                fails.append(line)
            elif good is not None:
                good.append(line)
    return fails


# ----------------------------------------------------------------------------- all together
def load(bdir):
    """(rows, problems) of bdir/PARTS.md; rows None when it is missing or has no table."""
    p = Path(bdir) / PARTS_FILE
    if not p.is_file():
        return None, [f"parts: no {PARTS_FILE} (stage 0 writes the inventory, 360-staged-modelling Universal method A)"]
    rows, probs = read_parts(p)
    if rows is not None and not rows:
        return None, [f"parts: {PARTS_FILE} has no rows"]
    return rows, probs


def region_lines(bdir, frames, points, ground=None):
    """(failures, notes) of region.json: which points of the cloud are the object (sil_ref.Region). frames, points and
    ground are files; without solved photos and a cloud there is nothing to check it on."""
    path = Path(bdir) / REGION_FILE
    if not frames or not points:
        return [], [f"region: {REGION_FILE} not checked: no {'solved photos' if not frames else 'point cloud'}"]
    if not path.is_file():
        return [f"region: no {REGION_FILE}: draw the object's box in at least 4 photos (360-outline-fit, section 1b)"], []
    import pflib
    import sil_ref
    pts = pflib.load_points(str(points))
    ok = sil_ref.above_ground(pts, pflib.Terrain(str(ground)) if ground else None, float("-inf"))
    try:
        n = len(sil_ref.Region(str(path), pflib.load_frames(str(frames))).points(pts, ok)[0])
    except sil_ref.RegionError as exc:
        return [str(exc)], []
    few = " (too few: the coverage check will not run)" if n < sil_ref.MIN_POINTS else ""
    return [], [f"region: {n} cloud points in the boxes of {REGION_FILE}{few}"]


def review_lines(bdir, rows, mode="auto", fresh_slack=5.0):
    """(failures, warnings) of the blind-naming and planted-defect records (360-visual-qa checks 3 and 4)."""
    if mode == "off":
        return [], []
    import blind_naming
    import planted_defects
    f1, w1 = blind_naming.gate_lines(bdir, rows, mode)
    f2, w2 = planted_defects.gate_lines(bdir, rows, mode, fresh_slack)
    return f1 + f2, w1 + w2


def check(bdir, objects=None, newest_mtime=None, fresh_slack=5.0, need_objects=True, review="off"):
    """-> (ok, failure lines, info). objects None = no object list: a failure with need_objects, else a warning.
    review off | auto | require: the blind-naming and planted-defect records (review_lines)."""
    bdir = Path(bdir)
    rows, probs = load(bdir)
    if rows is None:
        return False, probs, {"rows": 0}
    bid = bdir.name
    fails = registry(rows, objects, bid)
    warns = []
    if objects is None and not need_objects:
        warns = [f for f in fails if "no object list" in f]
        fails = [f for f in fails if "no object list" not in f]
    by, _inv = map_objects(objects, rows, bid) if objects is not None else ({}, [])
    active = {r["id"] for r in rows if row_pass(r) or by.get(r["id"])}
    fails += negative_lines(bdir, rows, bid)
    cams, prob = cameras(bdir)
    if prob:
        fails.append(prob)
    elif cams is not None:
        fails += proof_spread(bdir, rows, cams)
    good, ps = [], []
    fails += part_fits(bdir, rows, active, newest_mtime, fresh_slack, good, ps)
    unclear = [g for g in good if NOT_SHOWN in g]
    rf, rw = review_lines(bdir, rows, review, fresh_slack)
    fails += rf
    warns = warns + unclear + rw
    info = {"rows": len(rows), "objects": None if objects is None else len(objects),
            "pass_rows": sum(1 for r in rows if row_pass(r)), "warnings": warns,
            "position_shown": metrics_file.shown_together(ps),
            "frames": str(frames_file(bdir)) if cams is not None else None}
    return not fails, fails, info
