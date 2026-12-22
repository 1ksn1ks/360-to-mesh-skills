#!/usr/bin/env python3
"""blind_naming.py - 360-visual-qa check 3: a reviewer that knows nothing names the part from its close-up.

    blind_naming.py wiki/<id> --url http://127.0.0.1:8084/v1/chat/completions [--part <row id> ...]
    blind_naming.py wiki/<id> --prepare            # a review session answers instead of the judge
    blind_naming.py wiki/<id> --score answers.json # {"<token>": "<noun>"} written by that session

The reviewer gets ONLY qa/closeup_<part>.<png|jpg>, copied to an opaque name with its text/time/EXIF data stripped,
and one fixed prompt: no HANDOFF, no PARTS.md, no part id, noun, object id or file name. Its one-noun answer is matched
to the PARTS.md noun (noun_match): the same head noun after normalising, or one of at most 3 alternatives in the noun
cell ("post / pole"), or, with a judge, a text-only synonym question that never shows the image. A generic answer
(thing, object, structure, ...) never matches. Each attempt is appended to qa/blind_naming.json with the close-up's
sha1, so a changed close-up is a stale result. docs/research/planted-defects-blind-naming.md has the rule.
Exit 0 = every named part matched, 1 = a mismatch, 2 = no judge / bad input. Standard library only.
"""
import argparse
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import parts_gate  # noqa: E402
import review_common as rc  # noqa: E402

SCHEMA = "blind-naming/1"
RECORD = "blind_naming.json"
MAX_ALTERNATIVES = 3
GENERIC = {"thing", "object", "item", "part", "piece", "structure", "shape", "model", "element", "component",
           "stuff", "render", "image", "picture", "scene", "3d", "mesh", "geometry", "unknown", "none"}
ARTICLES = {"a", "an", "the", "some"}
FIGURE_FAILS = 2       # the method: blind naming failing twice on a figure sets NEEDS_REVIEW
SYSTEM = ("You see ONE close-up image of a part of a 3D model. You know nothing else about it: not what the whole "
          "model is, not where it is, not what anyone calls it.")
PROMPT = ('Name the main thing this image shows with one common English noun (at most two words) that a stranger '
          'would use. Reply with ONLY this JSON object: {"noun": "..."}')
SYN_SYSTEM = "You compare two English nouns. You see no image."
SYN_PROMPT = ('Do these two nouns name the same kind of thing (synonyms, or one is a specific kind of the other)? '
              'A: "{a}"  B: "{b}". Reply with ONLY this JSON object: {{"same": true}} or {{"same": false}}')


# ----------------------------------------------------------------------------- matching
def singular(word):
    w = word
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    for end in ("sses", "xes", "ches", "shes"):
        if w.endswith(end):
            return w[:-2]
    if len(w) > 3 and w.endswith("s") and w[-2] not in "sui":
        return w[:-1]
    return w


def normalise(text):
    """lower case, letters and spaces, no leading article, each word singular -> phrase ('' when nothing left)."""
    words = re.findall(r"[a-z0-9]+", str(text or "").lower().replace("-", " "))
    while words and words[0] in ARTICLES:
        words = words[1:]
    return " ".join(singular(w) for w in words)


def head(phrase):
    return phrase.split()[-1] if phrase else ""


def alternatives(cell):
    """the expected names of a PARTS.md noun cell: split on / ; , (text in parentheses is a note), at most 3."""
    text = re.sub(r"\([^)]*\)", " ", str(cell or ""))
    out = []
    for part in re.split(r"[/;,]", text):
        n = normalise(part)
        if n and n not in out:
            out.append(n)
    return out


def noun_match(said, cell, synonym_fn=None):
    """-> (match, rule). rule: exact | synonym | generic | too-many-alternatives | no-noun | mismatch."""
    exp = alternatives(cell)
    if not exp:
        return False, "no-noun"
    if len(exp) > MAX_ALTERNATIVES:
        return False, "too-many-alternatives"
    s = normalise(said)
    if not s or head(s) in GENERIC or s in GENERIC:
        return False, "generic"
    for e in exp:
        if s == e or head(s) == head(e):
            return True, "exact"
    if synonym_fn is not None:
        for e in exp:
            if synonym_fn(s, e):
                return True, "synonym"
    return False, "mismatch"


def judge_synonym(url="", model="qa-judge", timeout=60, text_fn=None):
    """a synonym_fn that asks the judge, text only."""
    def same(a, b):
        reply = rc.parse_reply(rc.ask_text(SYN_SYSTEM, SYN_PROMPT.format(a=a, b=b), url, model, timeout, text_fn))
        v = (reply or {}).get("same")
        return v is True or (isinstance(v, str) and v.strip().lower() in ("true", "yes"))
    return same


# ----------------------------------------------------------------------------- close-ups and requests
def closeup_path(bdir, part):
    qa = Path(bdir) / "qa"
    if not qa.is_dir():
        return None
    want = f"closeup_{part}".lower()
    hits = sorted(p for p in qa.iterdir() if p.is_file() and p.stem.lower() == want and p.suffix.lower() in rc.IMAGE_EXT)
    return hits[0] if hits else None


def blind_copy(src, folder):
    """the close-up under an opaque name, metadata stripped -> (path, token)."""
    tok = rc.token()
    ext = ".png" if Path(src).suffix.lower() == ".png" else ".jpg"
    return rc.strip_metadata(src, Path(folder) / f"{tok}{ext}"), tok


def naming_request():
    """(system, prompt) sent with the image: the same text for every part."""
    return SYSTEM, PROMPT


def said_noun(reply_text):
    obj = rc.parse_reply(reply_text)
    if isinstance(obj, dict) and isinstance(obj.get("noun"), str):
        return obj["noun"].strip()
    m = re.search(r"[A-Za-z][A-Za-z -]{0,40}", str(reply_text or ""))
    return m.group(0).strip() if m else ""


# ----------------------------------------------------------------------------- records
def load(bdir):
    return rc.load_record(Path(bdir) / "qa" / RECORD, SCHEMA) or {"schema": SCHEMA, "parts": {}}


def add_attempt(bdir, part, attempt):
    doc = load(bdir)
    doc.setdefault("parts", {}).setdefault(part, []).append(attempt)
    rc.write_record(Path(bdir) / "qa" / RECORD, doc)
    return doc


def attempt_for(bdir, row, said, closeup, reviewer, synonym_fn=None, now=None):
    ok, rule = noun_match(said, row.get("noun", ""), synonym_fn)
    return {"when": round(now if now is not None else time.time(), 3), "closeup": f"qa/{Path(closeup).name}",
            "closeup_sha1": rc.sha1(closeup), "said": said, "expected": row.get("noun", ""), "match": ok, "rule": rule,
            "reviewer": reviewer}


def consecutive_fails(attempts):
    n = 0
    for a in reversed(attempts or []):
        if a.get("match"):
            break
        n += 1
    return n


# ----------------------------------------------------------------------------- the gate's reading
def gate_lines(bdir, rows, mode="auto"):
    """(failures, warnings) of qa/blind_naming.json for every PASS row. mode off | auto | require."""
    if mode == "off":
        return [], []
    parts = (rc.load_record(Path(bdir) / "qa" / RECORD, SCHEMA) or {}).get("parts") or {}
    fails, missing = [], []
    for r in rows:
        if not parts_gate.row_pass(r):
            continue
        atts = [a for a in parts.get(r["id"]) or [] if isinstance(a, dict)]
        if not atts:
            missing.append(r["id"])
            continue
        last = atts[-1]
        run = consecutive_fails(atts)
        if "organic" in str(r.get("family", "")).lower() and run >= FIGURE_FAILS:
            fails.append(f"naming: organic part '{r['id']}' failed blind naming {run} times in a row (last said "
                         f"'{last.get('said')}', expected '{last.get('expected')}'): set the row to NEEDS_REVIEW")
        elif not last.get("match"):
            fails.append(f"naming: PASS part '{r['id']}' blind-named '{last.get('said')}', PARTS.md says "
                         f"'{last.get('expected')}' ({last.get('rule')}): a stranger would not call it that")
        else:
            src = closeup_path(bdir, r["id"])
            if src is None or rc.sha1(src) != last.get("closeup_sha1"):
                fails.append(f"naming: part '{r['id']}' blind naming is of an older close-up: name the current "
                             f"qa/closeup_{r['id']} again (blind_naming.py)")
    if missing:
        msg = (f"naming: {len(missing)} PASS part(s) not blind-named ({', '.join(missing[:8])}; qa/{RECORD}, "
               "360-visual-qa check 3, blind_naming.py)")
        if mode == "require":
            fails.append(msg)
        else:
            return fails, [msg]
    return fails, []


# ----------------------------------------------------------------------------- runs
def name_part(bdir, row, url="", model="qa-judge", timeout=120, ask_fn=None, text_fn=None, slot_dir="", now=None):
    """send one close-up, record the attempt -> attempt dict. Raises rc.Unreachable (nothing recorded)."""
    bdir = Path(bdir)
    src = closeup_path(bdir, row["id"])
    if src is None:
        raise FileNotFoundError(f"no qa/closeup_{row['id']}.png|jpg to name")
    tmp = Path(tempfile.mkdtemp(prefix="bn_"))
    try:
        img, _tok = blind_copy(src, tmp)
        system, prompt = naming_request()
        said = said_noun(rc.ask_image(img, system, prompt, url, model, timeout, slot_dir, ask_fn))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    syn = judge_synonym(url, model, timeout, text_fn) if (url or text_fn) else None
    att = attempt_for(bdir, row, said, src, f"judge:{model}" if (url or ask_fn) else "session", syn, now)
    add_attempt(bdir, row["id"], att)
    return att


def needs_naming(bdir, row, doc=None):
    """True when the row's newest attempt is missing or names an older close-up."""
    src = closeup_path(bdir, row["id"])
    atts = ((doc or load(bdir)).get("parts") or {}).get(row["id"]) or []
    if not atts:
        return True
    return src is None or atts[-1].get("closeup_sha1") != rc.sha1(src)


def run(bdir, parts=None, only_needed=False, **kw):
    """name every PASS row (or `parts`) -> {part: attempt or error string}."""
    rows, _p = parts_gate.load(bdir)
    out = {}
    doc = load(bdir)
    for r in rows or []:
        if parts is not None and r["id"] not in parts:
            continue
        if parts is None and not parts_gate.row_pass(r):
            continue
        if only_needed and not needs_naming(bdir, r, doc):
            continue
        try:
            out[r["id"]] = name_part(bdir, r, **kw)
        except FileNotFoundError as exc:
            out[r["id"]] = str(exc)
    return out


def prepare(bdir, parts=None):
    """blind copies for a review session in <scene>/work/review/<id>/naming/, key outside -> package dir."""
    rows, _p = parts_gate.load(bdir)
    pkg, keys = rc.review_dirs(bdir)
    pkg = pkg / "naming"
    if pkg.exists():
        shutil.rmtree(pkg)
    pkg.mkdir(parents=True)
    key = {}
    for r in rows or []:
        if (parts is not None and r["id"] not in parts) or (parts is None and not parts_gate.row_pass(r)):
            continue
        src = closeup_path(bdir, r["id"])
        if src is None:
            continue
        _img, tok = blind_copy(src, pkg)
        key[tok] = {"part": r["id"], "closeup": str(src)}
    (pkg / "REVIEW.md").write_text(
        "# Blind naming\n\nFor each image in this folder, write one common English noun (at most two words) a stranger "
        "would use for the main thing it shows. Write answers.json as {\"<file name without extension>\": \"<noun>\"}. "
        "Do not open any other file.\n", encoding="utf-8")
    rc.write_record(keys / "naming_key.json", {"schema": "blind-naming-key/1", "key": key})
    return pkg


def score(bdir, answers_path, now=None):
    rows, _p = parts_gate.load(bdir)
    by = {r["id"]: r for r in rows or []}
    _pkg, keys = rc.review_dirs(bdir)
    key = (rc.load_record(keys / "naming_key.json", "blind-naming-key/1") or {}).get("key") or {}
    answers = json.loads(Path(answers_path).read_text(encoding="utf-8"))
    out = {}
    for tok, k in sorted(key.items()):
        row = by.get(k["part"])
        if row is None or not Path(k["closeup"]).is_file():
            continue
        att = attempt_for(bdir, row, str(answers.get(tok, "")), k["closeup"], "session", None, now)
        add_attempt(bdir, row["id"], att)
        out[row["id"]] = att
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("building_dir")
    ap.add_argument("--url", default="")
    ap.add_argument("--model", default="qa-judge")
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--part", action="append", help="row id (default: every PASS row)")
    ap.add_argument("--prepare", action="store_true", help="write blind copies for a review session")
    ap.add_argument("--score", help="answers.json from that session")
    a = ap.parse_args(argv)
    if a.prepare:
        print(f"blind_naming: package {prepare(a.building_dir, a.part)}")
        return 0
    if a.score:
        res = score(a.building_dir, a.score)
    elif a.url:
        try:
            res = run(a.building_dir, a.part, url=a.url, model=a.model, timeout=a.timeout)
        except rc.Unreachable as exc:
            print(f"blind_naming: judge unreachable ({exc}); nothing recorded")
            return 2
    else:
        ap.error("give --url, --prepare or --score")
    bad = 0
    for part, att in sorted(res.items()):
        if isinstance(att, str):
            print(f"  {part}: {att}")
            bad += 1
        else:
            print(f"  {part}: said '{att['said']}', expected '{att['expected']}': {'MATCH' if att['match'] else 'MISMATCH'} ({att['rule']})")
            bad += 0 if att["match"] else 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
