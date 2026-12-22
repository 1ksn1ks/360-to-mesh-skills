#!/usr/bin/env python3
"""artifact_gate.py - mechanical "is this building really done?" gate.

A building may only be marked DONE when its folder holds ALL required artifacts, and every one of them is REAL:
  section*          point-cloud cross-sections
  grid*             numbered 1 m metric wall grids
  critic* or fit*   outline-fit / critic pass
  sbs*              tight-framed side-by-side overlays (photo | model | blend)
  walk*             full walk-around sheets
  >= 3 versioned .blend files with DIFFERENT content
  >= 12 QA images (jpg/jpeg/png/webp) in qa/ with DIFFERENT content
  HANDOFF.md with all 5 fields, each non-empty; the .blend named in field 1 must exist
(closeup*/parts* images are reported as a warning; --strict makes them required.)
--detail-level low|high (detail_levels.py): high = hero building: >= 6 .blend versions, >= 24 QA images, --strict,
--mesh-check with --max-tris 60000, and a WARNING (never a fail) under 15k triangles; low = the defaults below.
Options you type yourself win over the level's preset.

"Real" means (a file that fails does not count, and is listed under "invalid"):
  * size > 0
  * .blend: starts with the Blender header "BLENDER", or is a compressed .blend (gzip or zstd magic)
  * image: decodes with Pillow (full decode) and is at least --min-dim px on its shorter side. Without Pillow the
    gate falls back to a header check (JPEG/PNG/WebP magic + size from the header) and says so in the warnings.
  * freshness: at least one sbs* and one walk* image must be NEWER than the newest .blend (re-render the final QA
    after the last save, so the evidence shows the version that is handed in). --fresh-slack allows clock jitter.
Optional: --mesh-check runs 360-staged-modelling/scripts/mesh_check.py headless on the newest .blend
(--blender PATH, --max-tris, --collection); its exit code must be 0. Besides nm/closed/triangles it then also fails
  * scene bleed: a mesh named after ANOTHER building of the scene (ids from the queue, --queue, default
    <building_dir>/../index.md, plus sibling building folders), e.g. b02_* meshes inside b04's file;
  * outliers: a mesh lying entirely more than --outlier-m (default 15 m; 0 = off) from the median mesh centre;
  * builder logic: floating parts, gutters at the top edge of a sloped roof, missing (unpacked) image textures.
  * support contact: a gap or an overlap between a part and what holds it up, and roof or wall area in the photos
    that the silhouette misses. --evidence also fails a detail seen in fewer than two photos.

Universal method (parts_gate.py, docs/research/gate-checks-universal-method.md), --parts-check off|auto|require
(auto = when PARTS.md exists, default; without --mesh-check its registry-against-the-model part is a warning, under
require a failure): PARTS.md registry and counts against the mesh_check object list (an
object without a row fails), >= 2 proof frames per row, negative words on HANDOFF/review lines about a PASS part, and
the per-part fit of every `fit` row (work/planefit/<id>/<part>/ included; <= 4 px, >= 10 samples, newer than the
newest .blend). Card checks apply only where the card has roofed volumes (parts); with card checks on and an empty or
(auto) absent card, the PARTS.md check runs instead whatever --parts-check says.

Names are matched case-insensitively as substrings of the file name, searched in qa/ (recursively) and the building
folder's top level. .blend files: <dir>/*.blend and <dir>/blends/*.blend.

Usage:  artifact_gate.py BUILDING_DIR [--min-blends 3] [--min-qa 12] [--min-dim 200] [--photos N] [--strict]
                         [--mesh-check [--blender PATH] [--max-tris 15000] [--collection NAME] [--queue FILE]
                                       [--outlier-m 15]] [--json]
Exit:   0 pass, 1 fail (report lists exactly what is missing), 2 usage error
Python 3.8+, stdlib only; Pillow is optional but recommended (real image decode).

Optional BLIND visual judge (visual_judge.py + judge_evidence.py; skipped unless --visual-judge-url is given):
  --visual-judge-url URL            OpenAI-compatible /v1/chat/completions endpoint of a vision model, ideally of a
                                    DIFFERENT family than the builder (e.g. http://127.0.0.1:8084/v1/chat/completions)
  --visual-judge-model qa-judge     model name sent in the request
  --visual-judge-max-fail-ratio 0.34 fail the gate when failing judged frames / all judged frames >= this
  --visual-judge-timeout 120        seconds per request
  --judge-frames 4                  how many best-aligned fit frames to render and judge (never below the minimum)
  --min-judge-frames 3              fewer aligned frames than this fails before any request
The gate selects those frames from the outline-fit metrics (not from qa/sbs_*), renders the sheets itself into
gate_judge/, and sends each sheet alone with temperature 0 and a fixed seed. No HANDOFF.md or other builder text.
A sheet whose model panel is flat or mostly black, or whose silhouette is a speck or fills the frame, counts as
FAIL. A frame is skipped only via judge_exclude.json (reason + a sentence), and never below the minimum count.
It asks for the roof/wall colours of photo and model and an alignment note BEFORE the verdict, and prints every
failing frame's reason plus a deterministic model-vs-photo colour delta. An unreachable endpoint fails the gate.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    from PIL import Image  # optional: full decode
except Exception:  # pragma: no cover
    Image = None

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp"}
BLEND_MAGIC = (b"BLENDER", b"\x1f\x8b", b"\x28\xb5\x2f\xfd")      # plain, gzip (<= 2.9x), zstd (3.0+)
MESH_CHECK = Path(__file__).resolve().parents[2] / "360-staged-modelling" / "scripts" / "mesh_check.py"
PASSED_PREFIX = "mesh_check passed objects:"
CARD_CHECK = MESH_CHECK.with_name("card_check.py")
CARD_PREFIX = "card_check passed objects:"
CARD_FILE = "structure.json"
HANDOFF_FIELDS = [
    ("current_blend", "current .blend path", re.compile(r"\.blend|current\s+version|current\s+\.?blend", re.I)),
    ("rebuild_order", "script rebuild order", re.compile(r"rebuild|script\s+order|script\s+rebuild", re.I)),
    ("locked_params", "locked parameters and why", re.compile(r"locked|lock\b", re.I)),
    ("next_step", "exact next step", re.compile(r"next\s+step", re.I)),
    ("qa_images", "QA image list", re.compile(r"qa\s+image|qa\s+list|qa\s+images", re.I)),
]
PLACEHOLDER_RE = re.compile(r"<(?!=)[^<>\n]*>")
DETAIL = {"warn_below_tris": None}     # set by --detail-level (CLI only): high-detail triangle warning


# ----------------------------------------------------------------------------- HANDOFF
def has_content(body):
    """True if the field has real content after removing <placeholders> and a 'Status:' label."""
    b = PLACEHOLDER_RE.sub("", body)
    b = re.sub(r"(?i)status\s*:", "", b)
    b = re.sub(r"(?m)^\s*(\d+[.)]|[-*])\s*", "", b)
    return len(re.sub(r"[^A-Za-z0-9]", "", b)) >= 3


def handoff_fields(path):
    """{field_key: body text} of HANDOFF.md (missing fields absent)."""
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    marks = []
    for i, line in enumerate(lines):
        s = line.strip()
        if not s or not (s.startswith("#") or re.match(r"^(\d+[.)]|\*\*|[-*]\s*\*\*)", s)):
            continue
        for key, _label, rx in HANDOFF_FIELDS:
            if rx.search(s) and not any(m[1] == key for m in marks):
                marks.append((i, key))
                break
    marks.sort()
    bodies = {}
    for k, (i, key) in enumerate(marks):
        end = marks[k + 1][0] if k + 1 < len(marks) else len(lines)
        body = re.sub(r"<!--.*?-->", "", "\n".join(lines[i + 1:end]), flags=re.S)
        tail = lines[i].split(":", 1)[1] if ":" in lines[i] else ""
        bodies[key] = body + " " + tail
    return bodies


def handoff_missing(path):
    """Return list of human-readable problems with HANDOFF.md ([] = complete)."""
    if not path.exists():
        return ["HANDOFF.md is missing (5 fields: current .blend, script rebuild order, locked params + why, exact next step, QA image list)"]
    bodies = handoff_fields(path)
    problems = []
    for key, label, _rx in HANDOFF_FIELDS:
        if key not in bodies:
            problems.append(f"HANDOFF.md lacks field: {label}")
        elif not has_content(bodies[key]):
            problems.append(f"HANDOFF.md field is empty: {label}")
    return problems


# ----------------------------------------------------------------------------- file validity
def _sha1(p):
    h = hashlib.sha1()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def blend_problem(p):
    """None if p looks like a real .blend, else the reason."""
    try:
        if p.stat().st_size == 0:
            return "empty file (0 bytes)"
        with open(p, "rb") as fh:
            head = fh.read(8)
    except OSError as exc:
        return f"unreadable ({exc})"
    if not head.startswith(BLEND_MAGIC):
        return "not a .blend (no BLENDER / gzip / zstd header)"
    return None


def _header_size(p):
    """(w, h) from the JPEG/PNG/WebP header, stdlib only; raises ValueError if it is not such an image."""
    with open(p, "rb") as fh:
        d = fh.read(64)
        if d.startswith(b"\x89PNG\r\n\x1a\n") and d[12:16] == b"IHDR":
            return struct.unpack(">II", d[16:24])
        if d[:4] == b"RIFF" and d[8:12] == b"WEBP":
            kind = d[12:16]
            if kind == b"VP8 ":
                w, h = struct.unpack("<HH", d[26:30]); return w & 0x3FFF, h & 0x3FFF
            if kind == b"VP8L":
                b = d[21:25]; v = int.from_bytes(b, "little"); return (v & 0x3FFF) + 1, ((v >> 14) & 0x3FFF) + 1
            if kind == b"VP8X":
                return int.from_bytes(d[24:27], "little") + 1, int.from_bytes(d[27:30], "little") + 1
            raise ValueError("unknown WebP chunk")
        if d[:3] == b"\xff\xd8\xff":
            fh.seek(2)
            while True:
                m = fh.read(2)
                if len(m) < 2 or m[0] != 0xFF:
                    raise ValueError("broken JPEG marker stream")
                code = m[1]
                if code in (0xD8, 0x01) or 0xD0 <= code <= 0xD7:
                    continue
                ln = struct.unpack(">H", fh.read(2))[0]
                if 0xC0 <= code <= 0xCF and code not in (0xC4, 0xC8, 0xCC):
                    _prec, h, w = struct.unpack(">BHH", fh.read(5)); return w, h
                fh.seek(ln - 2, 1)
    raise ValueError("not a JPEG/PNG/WebP image")


def image_problem(p, min_dim):
    """(problem or None, (w, h) or None)."""
    try:
        if p.stat().st_size == 0:
            return "empty file (0 bytes)", None
        if Image is not None:
            with Image.open(p) as im:
                im.load()                      # full decode: truncated / fake files raise here
                w, h = im.size
        else:
            w, h = _header_size(p)
    except Exception as exc:
        return f"not a decodable image ({exc.__class__.__name__}: {str(exc)[:80]})", None
    if min(w, h) < min_dim:
        return f"too small ({w}x{h} px, shorter side must be >= {min_dim})", (w, h)
    return None, (w, h)


# ----------------------------------------------------------------------------- optional mesh_check
def known_building_ids(bdir, queue=None):
    """ids of the OTHER buildings of the scene: the queue's id column plus sibling folders that hold a HANDOFF.md
    or a .blend."""
    bdir = Path(bdir)
    ids = set()
    q = Path(queue) if queue else bdir.parent / "index.md"
    if q.is_file():
        col = None
        for line in q.read_text(encoding="utf-8", errors="ignore").splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.strip().startswith("|") else []
            if not cells:
                col = None if not line.strip() else col
                continue
            low = [c.lower() for c in cells]
            if "id" in low:
                col = low.index("id")
            elif col is not None and col < len(cells) and cells[col] and not set(cells[col]) <= set("-: "):
                ids.add(cells[col])
    if bdir.parent.is_dir():
        for d in bdir.parent.iterdir():
            if d.is_dir() and ((d / "HANDOFF.md").is_file() or any(d.glob("*.blend"))):
                ids.add(d.name)
    return sorted(i for i in ids if i.lower() != bdir.name.lower() and re.match(r"^[\w\-]+$", i))


def _scene_roots(building_dir):
    bdir = Path(building_dir)
    roots = [bdir]
    if bdir.parent != bdir:
        roots.append(bdir.parent)
    if bdir.parent.parent != bdir.parent:
        roots.append(bdir.parent.parent)
    return roots


def _first_file(roots, rels):
    for rel in rels:
        for root in roots:
            p = Path(root) / rel
            if p.is_file():
                return p
    return None


def support_paths(building_dir):
    """Files the support check reads. Openings come only from the building folder."""
    roots = _scene_roots(building_dir)
    bdir = Path(building_dir)
    return {
        "dem": _first_file(roots, ("terrain/dem.npz", "survey/dem.npz")),
        "bases": _first_file(roots, ("terrain/bases.json",)),
        "frames": _first_file(roots, ("raw/frames.json",)),
        "points": _first_file(roots, ("raw/reconstruction/points.npz", "raw/points.npz")),
        "openings": _first_file([bdir], ("scripts/opening_dets.json", "opening_index.json")),
        "index": _first_file(roots, ("raw/photo_index.json",)),
    }


def mesh_check_tail(building_dir=None, support=True, evidence=False, support_tol=None):
    """argv after the hygiene flags. --support always when support is on; --evidence only when asked."""
    tail = []
    if not support and not evidence:
        return tail
    found = support_paths(building_dir) if building_dir else {}
    if support:
        tail.append("--support")
        for flag, key in (("--dem", "dem"), ("--bases", "bases"), ("--frames", "frames"), ("--points", "points")):
            if found.get(key):
                tail += [flag, str(found[key])]
    if evidence:
        tail.append("--evidence")
        if found.get("openings"):
            tail += ["--openings", str(found["openings"])]
        if found.get("index"):
            tail += ["--index", str(found["index"])]
    if support_tol is not None:
        tail += ["--support-tol", str(support_tol)]
    return tail


def mesh_check_args(blend, blender=None, max_tris=15000, collection=None, building_id=None, other_ids=(),
                    outlier_m=15.0, building_dir=None, support=True, evidence=False, json_out=None):
    exe = blender or os.environ.get("BLENDER") or "blender"
    cmd = [exe, "-b", str(blend), "--python", str(MESH_CHECK), "--", "--max-tris", str(max_tris)]
    if collection:
        cmd += ["--collection", collection]
    if building_id:
        cmd += ["--building-id", building_id]
    if other_ids:
        cmd += ["--other-ids", ",".join(other_ids)]
    if outlier_m:
        cmd += ["--outlier-m", str(outlier_m)]
    cmd += mesh_check_tail(building_dir, support=support, evidence=evidence)
    if json_out:
        cmd += ["--json", str(json_out)]
    return cmd


def run_mesh_check(blend, blender=None, max_tris=15000, collection=None, timeout=900, building_id=None,
                   other_ids=(), outlier_m=15.0, building_dir=None, support=True, evidence=False, json_out=None):
    cmd = mesh_check_args(blend, blender, max_tris, collection, building_id, other_ids, outlier_m,
                          building_dir, support, evidence, json_out)
    exe = cmd[0]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return False, f"Blender not found ({exe}); pass --blender PATH or set BLENDER", []
    except subprocess.TimeoutExpired:
        return False, f"mesh_check timed out after {timeout} s", []
    out = (r.stdout + r.stderr).splitlines()
    passed = []
    for ln in out:
        if ln.startswith(PASSED_PREFIX):
            passed = [n.strip() for n in ln[len(PASSED_PREFIX):].split(",") if n.strip()]
    return r.returncode == 0, mesh_line(out) or f"exit {r.returncode}", passed


def mesh_line(out):
    """The gate's mesh_check line: FAIL lines first, then the applied waivers (EXEMPT, kept for the warnings).

    Waivers used to come first, so a long waiver reason pushed the real FAIL out of the cut stage log and a worker
    read "FAIL mesh: EXEMPT ..." as a rejected waiver (docs/research/shell-fit-and-infill-support.md, B1)."""
    lines = [ln for ln in out if ln.startswith(("mesh_check", "FAIL")) and not ln.startswith(PASSED_PREFIX)]
    exempt = [ln for ln in out if ln.startswith("EXEMPT ")]
    return " | ".join(lines[-12:] + exempt)


def run_card_check(bdir, newest, blender=None, collection=None, stage="all", timeout=900):
    """the newest .blend against the building's locked structure card. Returns (ok, line, passed objects)."""
    card = Path(bdir) / CARD_FILE
    if newest is None:
        return False, "card_check: no valid .blend to check", []
    exe = blender or os.environ.get("BLENDER") or "blender"
    cmd = [exe, "-b", str(newest), "--python", str(CARD_CHECK), "--", "--card", str(card), "--stage", stage]
    if collection:
        cmd += ["--collection", collection]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return False, f"card_check: Blender not found ({exe}); pass --blender PATH or set BLENDER", []
    except subprocess.TimeoutExpired:
        return False, f"card_check timed out after {timeout} s", []
    out = (r.stdout + r.stderr).splitlines()
    passed = []
    for ln in out:
        if ln.startswith(CARD_PREFIX):
            passed = [n.strip() for n in ln[len(CARD_PREFIX):].split(",") if n.strip()]
    lines = [ln for ln in out if ln.startswith(("FAIL", "NOTE", "card_check")) and not ln.startswith(CARD_PREFIX)]
    return r.returncode == 0, " | ".join(lines[-12:]) or f"exit {r.returncode}", passed


def read_objects(path):
    """{object name: record} from a mesh_check --json report, or None when it is missing or unreadable."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    objs = doc.get("objects") if isinstance(doc, dict) else None
    return objs if isinstance(objs, dict) else None


def card_parts(bdir):
    """the card's parts (roofed volumes: structure_card.py makes parts only from roof surfaces), [] for none, None
    when there is no card or it cannot be read."""
    try:
        doc = json.loads((Path(bdir) / CARD_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    parts = doc.get("parts") if isinstance(doc, dict) else None
    return parts if isinstance(parts, list) else None


# ----------------------------------------------------------------------------- gate
def run_colour_check(bdir, newest, blender=None, collection=None, max_de=None):
    """measured colours (qa/materials_*.json from sample_materials.py) vs the newest .blend's shader colours.
    Returns (ok or None when there is nothing to check, line, result)."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "360-visual-qa" / "scripts"))
    import colour_check
    found = sorted((Path(bdir) / "qa").glob("materials_*.json"), key=lambda p: p.stat().st_mtime)
    if not found:
        return False, ("colour_check: no measured colours (qa/materials_<id>.json from 360-visual-qa/scripts/"
                       "sample_materials.py --json); colour cannot be checked"), None
    measured = json.loads(found[-1].read_text(encoding="utf-8"))
    shaders = None
    if newest is not None:
        try:
            shaders = colour_check.shader_colours(newest, blender or os.environ.get("BLENDER") or "blender", collection)
        except (OSError, RuntimeError) as exc:
            return False, f"colour_check: could not read shader colours from {newest.name}: {exc}", None
    res = colour_check.check(measured, shaders, **({"max_de": float(max_de)} if max_de else {}))
    return res["ok"], colour_check.report_line(res), res


def check_building(bdir, min_blends=3, min_qa=12, strict=False, min_dim=200, fresh_slack=5.0,
                   mesh_check=False, blender=None, max_tris=15000, collection=None, queue=None, outlier_m=15.0,
                   colour_check=False, colour_max_de=None, card_check="off", card_stage="all", require_fit_pass=False,
                   support_evidence=False, parts_check="off", review_audit="off"):
    bdir = Path(bdir)
    qa = bdir / "qa"
    qa_files = [p for p in qa.rglob("*") if p.is_file()] if qa.is_dir() else []
    top_files = [p for p in bdir.glob("*") if p.is_file()] if bdir.is_dir() else []
    blends_all = sorted(set(bdir.glob("*.blend")) | set(bdir.glob("blends/*.blend")))
    invalid, warnings = [], []

    blends = []
    for p in blends_all:
        why = blend_problem(p)
        if why:
            invalid.append(f"{p.relative_to(bdir)}: {why}")
        else:
            blends.append(p)
    blend_hashes = {}
    for p in blends:
        blend_hashes.setdefault(_sha1(p), p)
    distinct_blends = len(blend_hashes)
    if distinct_blends < len(blends):
        warnings.append(f"{len(blends) - distinct_blends} .blend file(s) are byte-identical copies of another version (not counted)")
    newest = max(blends, key=lambda q: q.stat().st_mtime) if blends else None

    imgs, img_hashes = [], {}
    for p in sorted(set(qa_files + top_files)):
        if p.suffix.lower() not in IMG_EXT:
            continue
        why, _wh = image_problem(p, min_dim)
        if why:
            invalid.append(f"{p.relative_to(bdir)}: {why}")
            continue
        h = _sha1(p)
        if h in img_hashes:
            invalid.append(f"{p.relative_to(bdir)}: byte-identical copy of {img_hashes[h].relative_to(bdir)}")
            continue
        img_hashes[h] = p
        imgs.append(p)
    qa_imgs = [p for p in imgs if qa in p.parents]
    if Image is None:
        warnings.append("Pillow not installed: images were checked by header only (pip install Pillow for a full decode)")

    names = [p.name.lower() for p in imgs]

    def has(*subs):
        return any(any(s in n for s in subs) for n in names)

    def fresh(*subs):
        if newest is None:
            return False
        t = newest.stat().st_mtime - fresh_slack
        return any(any(s in p.name.lower() for s in subs) and p.stat().st_mtime >= t for p in imgs)

    checks = {
        "section": has("section"),
        "grid": has("grid"),
        "critic": has("critic", "fit"),
        "sbs": has("sbs"),
        "walk": has("walk"),
        "closeup": has("closeup", "close_up", "parts"),
        "fresh_sbs": fresh("sbs"),
        "fresh_walk": fresh("walk"),
        "blends": distinct_blends,
        "qa_images": len(qa_imgs),
        "invalid_files": len(invalid),
        "pillow": Image is not None,
    }
    hand = bdir / "HANDOFF.md"
    hand_problems = handoff_missing(hand)
    if not hand_problems:
        named = re.findall(r"[\w.\-]+\.blend\b", handoff_fields(hand).get("current_blend", ""))
        if named:
            have = {p.name.lower(): p for p in blends}
            if named[-1].lower() not in have:
                hand_problems.append(f"HANDOFF.md field 1 names {named[-1]}, which is not a valid .blend in this folder")
            elif newest is not None and have[named[-1].lower()] != newest:
                warnings.append(f"HANDOFF.md field 1 names {named[-1]} but the newest .blend is {newest.name}")
    checks["handoff"] = not hand_problems

    missing = []
    if not checks["section"]:
        missing.append("point-cloud cross-sections (qa/section_*.jpg)")
    if not checks["grid"]:
        missing.append("metric 1 m wall grids (qa/grid_*.jpg via grid.py)")
    if not checks["critic"]:
        missing.append("outline-fit critic pass (qa/*critic*.jpg or qa/*fit*.jpg)")
    if not checks["sbs"]:
        missing.append("tight-framed side-by-side overlays (qa/sbs_*.jpg via sbs.py)")
    elif not checks["fresh_sbs"] and newest is not None:
        missing.append(f"an sbs* overlay rendered AFTER the newest .blend ({newest.name}): re-render the final sbs")
    if not checks["walk"]:
        missing.append("full walk-around sheet (qa/walk_*.jpg via views.py)")
    elif not checks["fresh_walk"] and newest is not None:
        missing.append(f"a walk* sheet rendered AFTER the newest .blend ({newest.name}): re-render the final walk-around")
    if distinct_blends < min_blends:
        missing.append(f"at least {min_blends} distinct versioned .blend files via save_new.py (currently {distinct_blends} valid + distinct)")
    if len(qa_imgs) < min_qa:
        missing.append(f"at least {min_qa} distinct, decodable QA images (>= {min_dim} px) in qa/ (currently {len(qa_imgs)})")
    missing.extend(hand_problems)
    if invalid:
        missing.append(f"{len(invalid)} invalid file(s) (empty, fake, broken, too small or duplicated): fix or delete them")
    if not checks["closeup"]:
        msg = "straight-on eye-level close-ups of every part (qa/closeup_*.jpg)"
        (missing if strict else warnings).append(msg)

    checks["mesh_check"] = None
    mesh_report = None
    passed_objects = {}
    objects = None                                          # mesh_check's object list, for the PARTS.md registry
    if mesh_check:
        if newest is None:
            missing.append("mesh_check: no valid .blend to check")
            checks["mesh_check"] = False
        else:
            with tempfile.TemporaryDirectory() as td:
                jpath = Path(td) / "mesh_check.json"
                ok, mesh_report, passed = run_mesh_check(newest, blender, max_tris, collection, building_id=bdir.name,
                                                         other_ids=known_building_ids(bdir, queue), outlier_m=outlier_m,
                                                         building_dir=bdir, support=True,
                                                         evidence=bool(support_evidence), json_out=jpath)
                objects = read_objects(jpath)
            for name in passed:
                passed_objects.setdefault(name, []).append("mesh_check")
            warnings += [x for x in (mesh_report or "").split(" | ") if x.startswith("EXEMPT ")]   # shown, never silent
            checks["mesh_check"] = ok
            if not ok:
                missing.append(f"mesh_check failed on {newest.name}: {mesh_report}")
    import parts_gate
    has_card = (bdir / CARD_FILE).is_file()
    roofed = card_parts(bdir) if has_card else None
    no_roof = card_check in ("auto", "require") and ((has_card and roofed == []) or (card_check == "auto" and not has_card))
    has_parts = (bdir / parts_gate.PARTS_FILE).is_file()
    run_parts = parts_check == "require" or no_roof or (parts_check == "auto" and has_parts)
    checks["fit_pass"] = None
    if require_fit_pass:                                    # the critic RESULT, not only a critic image
        import stage_sessions
        if run_parts and has_parts and stage_sessions.metrics_choice(bdir)[0] is None:
            warnings.append("fit_pass: no whole-model metrics.json; the per-part fits (parts check) are the verdict")
        else:
            ok, line = stage_sessions.fit_result(bdir)
            checks["fit_pass"] = ok
            if not ok:
                missing.append(line)
    checks["parts"] = None
    parts_info = None
    if run_parts:
        ok, lines, parts_info = parts_gate.check(bdir, objects, newest.stat().st_mtime if newest else None, fresh_slack,
                                                 need_objects=parts_check == "require", review=review_audit)
        checks["parts"] = ok
        missing.extend(lines)
        warnings.extend(parts_info.get("warnings") or [])
        if no_roof:
            warnings.append("card: no roofed volumes" + (" (empty card)" if has_card else " (no card)") +
                            ": card_check skipped, the PARTS.md inventory is checked instead")
    checks["card_check"] = None
    card_report = None
    if no_roof:
        pass
    elif card_check == "require" and not has_card:
        checks["card_check"] = False
        missing.append(f"card_check: no {CARD_FILE} (360-outline-fit/scripts/structure_card.py writes it before "
                       "the model is built)")
    elif card_check in ("auto", "require") and has_card:
        ok, card_report, passed = run_card_check(bdir, newest, blender, collection, card_stage)
        for name in passed:
            passed_objects.setdefault(name, []).append("card_check")
        checks["card_check"] = ok
        if not ok:
            missing.append(f"card_check failed on {newest.name if newest else '-'}: {card_report}")
    checks["colour_check"] = None
    colour = None
    if colour_check:
        ok, line, colour = run_colour_check(bdir, newest, blender, collection, colour_max_de)
        checks["colour_check"] = ok
        if not ok:
            missing.append(line)
    if DETAIL["warn_below_tris"] and mesh_report:
        import detail_levels
        w = detail_levels.triangle_warning(mesh_report, DETAIL["warn_below_tris"])
        if w:
            warnings.append(w)
    return {"building_dir": str(bdir), "ok": not missing, "missing": missing, "warnings": warnings,
            "invalid": invalid, "checks": checks, "newest_blend": newest.name if newest else None, "mesh_check": mesh_report,
            "passed_objects": passed_objects, "colour_check": colour, "card_check": card_report, "parts": parts_info}


def run_review(bdir, url, model, timeout=120, blender=None, slot_dir="", fresh_slack=5.0, ask_fn=None, **plant_kw):
    """with a judge: blind-name every PASS part whose record is missing or of an older close-up, and run the
    planted-defect audit when the gate would fail or warn on it (360-visual-qa checks 3 and 4). -> infra error lines
    (an unreachable judge or a render that could not run; the records are left as they were)."""
    import blind_naming
    import parts_gate
    import planted_defects
    import review_common
    rows, _probs = parts_gate.load(bdir)
    if not rows or not any(parts_gate.row_pass(r) for r in rows):
        return []
    errs = []
    try:
        blind_naming.run(bdir, only_needed=True, url=url, model=model, timeout=timeout, ask_fn=ask_fn, slot_dir=slot_dir)
    except review_common.Unreachable as exc:
        errs.append(f"blind naming: judge model not available at {url} ({exc})")
    if not errs and planted_defects.needed(bdir, rows, fresh_slack):
        try:
            planted_defects.run_audit(bdir, url, model, ask_fn=ask_fn, timeout=timeout, slot_dir=slot_dir,
                                      blender=blender, **plant_kw)
        except review_common.Unreachable as exc:
            errs.append(f"planted defects: judge model not available at {url} ({exc})")
        except RuntimeError as exc:
            errs.append(f"planted defects: the audit could not run ({exc})")
    return errs


def main(argv=None):
    ap = argparse.ArgumentParser(description="Mechanical artifact gate for a finished 360-to-mesh building.")
    ap.add_argument("building_dir", help="building folder, e.g. my_scene/wiki/b01")
    ap.add_argument("--min-blends", type=int, default=3)
    ap.add_argument("--min-qa", type=int, default=12)
    ap.add_argument("--min-dim", type=int, default=200, help="shorter side of a QA image, px (default 200)")
    ap.add_argument("--fresh-slack", type=float, default=5.0, help="seconds of clock slack for the freshness check")
    ap.add_argument("--photos", type=int, help="photo count from the queue; 0 fails (nothing to build from)")
    ap.add_argument("--strict", action="store_true", help="also require closeup*/parts* images")
    ap.add_argument("--detail-level", choices=("low", "high"),
                    help="apply the level's preset to every option not typed here (high: 6 blends, 24 QA images, "
                         "--strict, --mesh-check --max-tris 60000)")
    ap.add_argument("--mesh-check", action="store_true", help="also run mesh_check.py headless on the newest .blend")
    ap.add_argument("--evidence", action="store_true",
                    help="with --mesh-check, fail a detail that fewer than two photos support")
    ap.add_argument("--colour-check", action="store_true",
                    help="fail materials whose shader colour is more than --colour-max-de (CIEDE2000) from the colour "
                         "sample_materials.py measured (qa/materials_*.json)")
    ap.add_argument("--colour-max-de", type=float, default=None, help="default 13 (settings log entry 73)")
    ap.add_argument("--card-check", choices=("off", "auto", "require"), default="off",
                    help="the newest .blend against the building's structure.json (card_check.py): auto = when the "
                         "file exists, require = fail without it (default off)")
    ap.add_argument("--require-fit-pass", action="store_true",
                    help="the outline-fit metrics.json (pf_fit.py; a _written_at stamp wins over a touched mtime; "
                         "in the building folder or <scene>/work/planefit/<id>/) must exist with every frame PASS: "
                         "a critic image alone is not proof")
    ap.add_argument("--parts-check", choices=("off", "auto", "require"), default="auto",
                    help="universal method checks from PARTS.md (registry and counts, proof frames, negative words, "
                         "per-part fits): auto = when PARTS.md exists (default), require = fail without it, off. "
                         "The registry needs --mesh-check (its object list)")
    ap.add_argument("--review-audit", choices=("off", "auto", "require"), default="auto",
                    help="with the parts check: 360-visual-qa checks 3 and 4 from qa/blind_naming.json and "
                         "qa/planted_audit.json (blind_naming.py, planted_defects.py). auto = enforced when the records "
                         "exist, missing = warning (default); require = missing fails; off. With --visual-judge-url and "
                         "a visual judge mode other than off the gate runs both reviewers first when a record is "
                         "missing or stale")
    ap.add_argument("--card-stage", choices=("shell", "roof", "all"), default="all",
                    help="which card checks apply: shell (walls), roof, all (default)")
    ap.add_argument("--blender", help="Blender executable for --mesh-check (default: $BLENDER or 'blender')")
    ap.add_argument("--max-tris", type=int, default=15000)
    ap.add_argument("--collection", help="mesh_check only this collection (recursive), e.g. the building's own")
    ap.add_argument("--queue", help="queue file listing the scene's building ids (default <building_dir>/../index.md)")
    ap.add_argument("--outlier-m", type=float, default=15.0,
                    help="--mesh-check: fail a mesh lying entirely this far from the median mesh centre (0 = off)")
    ap.add_argument("--json", action="store_true", help="print a JSON report")
    ap.add_argument("--visual-judge-url", default="",
                    help="blind VLM judge of the gate-rendered sheets (not qa/sbs_*): OpenAI-compatible "
                         "/v1/chat/completions URL (default empty = skipped)")
    ap.add_argument("--visual-judge-model", default="qa-judge", help="model name for the visual judge")
    ap.add_argument("--visual-judge-mode", choices=("off", "advisory", "block"), default="block",
                    help="with --visual-judge-url: block fails the gate (default), advisory only writes JUDGE_NOTE.md "
                         "and a warning, off skips the judge")
    ap.add_argument("--visual-judge-prompt", default="",
                    help="file with the judge prompt: JSON {system, prompt} or plain text (default: built-in)")
    ap.add_argument("--visual-judge-max-fail-ratio", type=float, default=0.34,
                    help="fail when failing judged frames / all judged frames >= this (default 0.34)")
    ap.add_argument("--visual-judge-timeout", type=float, default=120, help="seconds per judge request (default 120)")
    ap.add_argument("--visual-judge-seed", type=int, default=0, help="seed sent with temperature 0 (default 0)")
    ap.add_argument("--judge-frames", type=int, default=4,
                    help="best-aligned fit frames the gate renders and judges (default 4, never below --min-judge-frames)")
    ap.add_argument("--min-judge-frames", type=int, default=3,
                    help="fail when fewer aligned frames than this can be judged (default 3)")
    ap.add_argument("--judge-uniform-frac", type=float, default=0.90)
    ap.add_argument("--judge-flat-frac", type=float, default=0.98)
    ap.add_argument("--judge-black-frac", type=float, default=0.85)
    ap.add_argument("--judge-black-level", type=int, default=18)
    ap.add_argument("--judge-min-cover", type=float, default=0.0,
                    help="smallest share of the full frame the building may cover (default 0 = off; --judge-min-px is the speck test)")
    ap.add_argument("--judge-min-px", type=float, default=64,
                    help="smallest longest side of the building's box in the full render, px (default 64)")
    ap.add_argument("--judge-max-cover", type=float, default=0.85)
    ap.add_argument("--vlm-slot-dir", default="",
                    help="shared vision-endpoint queue; the gate takes it at priority 0 (ahead of scout). Empty = no queue.")
    ap.add_argument("--edge-gate-mode", choices=("warn", "block"), default="",
                    help="edge lines: warn (record, do not fail) or block. A missing overlay is always "
                         "'no edge overlay'. Empty = do not run.")
    a = ap.parse_args(argv)
    bdir = Path(a.building_dir).expanduser()
    if not bdir.is_dir():
        print(f"error: {bdir} is not a directory", file=sys.stderr)
        return 2
    if a.detail_level:
        import detail_levels
        DETAIL["warn_below_tris"] = detail_levels.apply_to_gate_args(
            a, sys.argv[1:] if argv is None else [str(t) for t in argv], a.detail_level)
    review_infra = []
    if a.visual_judge_url and a.visual_judge_mode != "off" and a.review_audit != "off" and a.parts_check != "off":
        review_infra = run_review(bdir, a.visual_judge_url, a.visual_judge_model, a.visual_judge_timeout,
                                  a.blender, a.vlm_slot_dir, a.fresh_slack)
    rep = check_building(bdir, a.min_blends, a.min_qa, a.strict, a.min_dim, a.fresh_slack,
                         a.mesh_check, a.blender, a.max_tris, a.collection, a.queue, a.outlier_m,
                         a.colour_check, a.colour_max_de, a.card_check, a.card_stage, a.require_fit_pass,
                         a.evidence, a.parts_check, a.review_audit)
    for msg in review_infra:
        rep["ok"] = False
        rep.setdefault("infra_errors", []).append(msg)
        rep["missing"].append("infra_error: " + msg)
    if a.photos is not None and a.photos <= 0:
        rep["ok"] = False
        rep["missing"].insert(0, "0 photos: a building without photo evidence cannot be DONE (mark SKIP)")
    if a.edge_gate_mode:
        scripts = Path(__file__).resolve().parents[2] / "360-outline-fit" / "scripts"
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        import line_edges
        line_edges.apply_to_report(rep, bdir, a.edge_gate_mode, log=print)
    if a.visual_judge_url and a.visual_judge_mode != "off":
        import visual_judge
        visual_judge.load_prompt(a.visual_judge_prompt)
        visual_judge.apply_to_report(
            rep, bdir, a.visual_judge_url, a.visual_judge_model, a.visual_judge_max_fail_ratio,
            a.visual_judge_timeout, blender=a.blender, n=a.judge_frames, min_frames=a.min_judge_frames,
            seed=a.visual_judge_seed, collection=a.collection, uniform_frac=a.judge_uniform_frac,
            flat_frac=a.judge_flat_frac, black_frac=a.judge_black_frac, black_level=a.judge_black_level,
            min_cover=a.judge_min_cover, max_cover=a.judge_max_cover, min_px=a.judge_min_px, slot_dir=a.vlm_slot_dir,
            mode=a.visual_judge_mode)
    if a.json:
        print(json.dumps(rep, indent=2))
    else:
        c = rep["checks"]
        print(f"artifact_gate: {bdir}")
        for k in ("section", "grid", "critic", "sbs", "walk", "closeup", "fresh_sbs", "fresh_walk", "handoff"):
            print(f"  [{'x' if c[k] else ' '}] {k}")
        if c["mesh_check"] is not None:
            print(f"  [{'x' if c['mesh_check'] else ' '}] mesh_check")
        if c.get("fit_pass") is not None:
            print(f"  [{'x' if c['fit_pass'] else ' '}] fit_pass")
        if c.get("parts") is not None:
            print(f"  [{'x' if c['parts'] else ' '}] parts{' + review' if a.review_audit != 'off' else ''}")
        if c.get("card_check") is not None:
            print(f"  [{'x' if c['card_check'] else ' '}] card_check")
        if c.get("colour_check") is not None:
            print(f"  [{'x' if c['colour_check'] else ' '}] colour_check")
        if c.get("line_edges") is not None:
            print(f"  [{'x' if c['line_edges'] else ' '}] line_edges")
        if rep.get("visual_judge"):
            import visual_judge
            print("\n".join(visual_judge.report_lines(rep["visual_judge"])))
        print(f"  blends={c['blends']} (min {a.min_blends})  qa_images={c['qa_images']} (min {a.min_qa})  "
              f"invalid={c['invalid_files']}  newest={rep['newest_blend']}")
        for m in rep["missing"]:
            print("  MISSING:", m)
        for m in rep["invalid"]:
            print("  invalid:", m)
        for m in rep["warnings"]:
            print("  warn:", m)
        for m in rep.get("infra_errors") or []:
            print("  INFRA_ERROR:", m)
        print("result:", "PASS" if rep["ok"] else ("INFRA_ERROR (a model did not load; not a building failure, "
                                                    "status unchanged, retry next run)"
                                                    if rep.get("infra_errors") else "FAIL"))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
