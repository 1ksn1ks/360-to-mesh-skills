#!/usr/bin/env python3
"""parts_library.py - a local, growing library of parts that passed the judge (stdlib only).

Voyager (Wang et al. 2023, arXiv 2305.16291; code MIT at https://github.com/MineDojo/Voyager)
stores a skill as executable code plus a description and retrieves the closest skills for the
next task. Their SkillManager embeds that description with OpenAI and Chroma. This library
does not. An entry is the builder function (when the building wrote one), measured
proportions, roughness / metallic / median colour, a small thumbnail, and a pass count.
Search is token overlap, so it runs offline for every agent.

Photo textures and bakes are refused. Identical siblings must be one function; a file that
defines two functions of one type is warned about and only the first is stored.

Promotion is not automatic. `--export` writes a local folder and strips paths, site names
and image metadata. It does not upload, and it does not push to github.com/1ksn1ks/realworld-parts.
"""
import ast
import datetime
import hashlib
import json
import re
from pathlib import Path

import learn_text as lt

_PHOTO = ("shadernodeteximage", "teximage", "project_from_view", "uv_project", "image_texture",
          "bpy.ops.object.bake")
_SKIP_NAME = ("qa", "cutter", "helper", "camera", "light", "sun")
_STOP = {"build", "make", "add", "create", "part", "the", "and", "with"}
_PUBLIC_NOTE = (
    "Local parts export.\n"
    "This command does not upload and does not publish to github.com/1ksn1ks/realworld-parts.\n"
    "Site names, paths, host names and image metadata (EXIF, PNG text chunks) are removed.\n"
    "Materials are measured PBR numbers only. There are no photo textures.\n"
)


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def uses_photo_texture(src):
    low = (src or "").lower()
    return any(needle in low for needle in _PHOTO)


def parse_functions(src):
    """Module-level functions as (name, source). Nested helpers are not entries."""
    tree = ast.parse(src)
    lines = src.splitlines()
    out = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name.startswith("_") or node.name == "main":
            continue
        end = getattr(node, "end_lineno", None) or node.lineno
        seg = "\n".join(lines[node.lineno - 1:end])
        out.append((node.name, seg))
    return out


def sibling_warnings(src):
    """Two module-level functions of one type break the shared-function rule."""
    try:
        functions = parse_functions(src)
    except SyntaxError:
        return ["parts_lib.py did not parse; no function was stored"]
    by = {}
    for name, _seg in functions:
        by.setdefault(lt.type_of_function(name), []).append(name)
    out = []
    for part, names in sorted(by.items()):
        if len(names) > 1:
            out.append("part type %s has %s; identical siblings must call one shared function"
                       % (part, ", ".join(names)))
    return out


def clean_material(raw):
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key in ("roughness", "metallic"):
        try:
            value = float(raw.get(key))
        except (TypeError, ValueError):
            continue
        if 0.0 <= value <= 1.0:
            out[key] = round(value, 3)
    colour = raw.get("color_srgb")
    if isinstance(colour, (list, tuple)) and len(colour) == 3:
        try:
            channels = [float(c) for c in colour]
        except (TypeError, ValueError):
            channels = []
        if len(channels) == 3 and all(0.0 <= c <= 255.0 for c in channels):
            if any(c > 1.0 for c in channels):
                channels = [c / 255.0 for c in channels]
            if all(0.0 <= c <= 1.0 for c in channels):
                out["color_srgb"] = [round(c, 3) for c in channels]
    return out


def interpret_proportions(raw):
    """Returns (ratios, size_m or None). Location is never accepted."""
    if not isinstance(raw, dict):
        return None, None
    vals = []
    for key in ("w", "d", "h"):
        try:
            vals.append(float(raw[key]))
        except (KeyError, TypeError, ValueError):
            return None, None
    if any(v <= 0 or v > 80 for v in vals):
        return None, None
    scale = max(vals)
    ratios = {key: round(val / scale, 3) for key, val in zip(("w", "d", "h"), vals)}
    size = {key: round(val, 3) for key, val in zip(("w", "d", "h"), vals)} if scale > 1.05 else None
    return ratios, size


def proportions_from_spec(spec):
    bbox = (spec or {}).get("bbox")
    if not bbox or len(bbox) != 2:
        return None, None
    try:
        dims = [abs(float(bbox[1][i]) - float(bbox[0][i])) for i in range(3)]
    except (TypeError, ValueError, IndexError):
        return None, None
    return interpret_proportions({"w": dims[0], "d": dims[1], "h": dims[2]})


def _median(values):
    ys = sorted(values)
    n = len(ys)
    if not n:
        return 0.0
    mid = n // 2
    if n % 2:
        return ys[mid]
    return (ys[mid - 1] + ys[mid]) / 2.0


def median_proportions(specs):
    ratios, sizes = [], []
    for spec in specs or []:
        ratio, size = proportions_from_spec(spec)
        if ratio:
            ratios.append(ratio)
        if size:
            sizes.append(size)
    if not ratios:
        return None, None
    ratio = {key: round(_median([item[key] for item in ratios]), 3) for key in ("w", "d", "h")}
    size = None
    if sizes and len(sizes) == len(ratios):
        size = {key: round(_median([item[key] for item in sizes]), 3) for key in ("w", "d", "h")}
    return ratio, size


def load_part_params(bdir):
    path = Path(bdir) / "scripts" / "part_params.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("parts") or []
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict)]


def _params_for(rows, part):
    material, ratios, size = {}, None, None
    for row in rows:
        kind = lt.part_type_of(row.get("type") or row.get("part") or "")
        if kind != part:
            continue
        material = clean_material(row)
        ratios, size = interpret_proportions(row.get("proportions") or row.get("size_m"))
        break
    return material, ratios, size


def _snapshot_groups(snapshot):
    groups = {}
    for name, spec in (snapshot or {}).items():
        low = str(name).lower()
        if any(skip in low for skip in _SKIP_NAME):
            continue
        kind = lt.part_type_of(name)
        if kind in ("part", "outline"):
            continue
        groups.setdefault(kind, []).append(spec)
    return groups


def _closeup(bdir, part):
    qa = Path(bdir) / "qa"
    if not qa.is_dir():
        return None
    hits = []
    for path in sorted(qa.iterdir()):
        if path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            continue
        name = path.name.lower()
        if "closeup" in name and part in name:
            hits.append(path)
    return hits[0] if hits else None


def _swatch(material):
    colour = (material or {}).get("color_srgb") or [0.55, 0.55, 0.55]
    return tuple(int(round(c * 255)) for c in colour)


def _tags(part, function_name):
    bag = [part]
    for bit in re.split(r"[_\s]+", function_name or ""):
        bit = bit.lower()
        if len(bit) >= 3 and bit not in _STOP and bit not in bag:
            bag.append(bit)
    return bag[:8]


def _prop_close(a, b, tol=0.08):
    if not a or not b:
        return False
    try:
        return max(abs(float(a[k]) - float(b[k])) for k in ("w", "d", "h")) <= tol
    except (KeyError, TypeError, ValueError):
        return False


def _entry_id(part, source_hash):
    return "prt_" + hashlib.sha1(("%s|%s" % (part, source_hash)).encode("utf-8")).hexdigest()[:12]


def _index_path(lib):
    return Path(lib) / "index.jsonl"


def _write_entry(lib, meta, code, params, thumb_src, swatch):
    folder = Path(lib) / "entries" / meta["id"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "meta.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (folder / "params.json").write_text(json.dumps(params, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (folder / "build.py").write_text(code, encoding="utf-8")
    kind = lt.clean_image(thumb_src, folder / "thumb.png", swatch)
    meta = dict(meta)
    meta["thumb"] = kind
    (folder / "meta.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return meta


def _stub(part):
    return ('"""Reusable %s part. Measured PBR only. Identical siblings call this function.\n'
            'No builder function was recorded; proportions and material are in params.json.\n'
            '"""\n' % part)


def _code_for(part, function):
    if function:
        return ('"""Reusable %s part. Measured PBR only. No photo textures.\n'
                'Identical siblings must call this function.\n"""\n%s\n'
                % (part, function[2].rstrip()))
    return ('"""Reusable %s part. Measured PBR only. No photo textures.\n'
            'Identical siblings must call this function.\n'
            'No builder function was recorded; proportions and material are in params.json.\n'
            '"""\n' % part)


def harvest(bdir, lib, part_types, snapshot=None, forbid=()):
    """Save one entry per passed type. Returns (ids, warnings). Does not publish anywhere."""
    bdir = Path(bdir)
    warnings = []
    functions = []
    src_path = bdir / "scripts" / "parts_lib.py"
    if src_path.is_file():
        src = src_path.read_text(encoding="utf-8", errors="ignore")
        warnings.extend(sibling_warnings(src))
        try:
            parsed = parse_functions(src)
        except SyntaxError:
            parsed = []
        seen_types = set()
        for name, seg in parsed:
            kind = lt.type_of_function(name)
            if kind in seen_types:
                continue
            if uses_photo_texture(seg):
                warnings.append("skipped %s: photo texture or bake; the part was not stored" % name)
                continue
            seen_types.add(kind)
            functions.append((kind, name, lt.scrub(seg, forbid, code=True)))
    params = load_part_params(bdir)
    groups = _snapshot_groups(snapshot)
    wanted = []
    for part in part_types or []:
        kind = lt.part_type_of(part)
        if kind not in wanted and kind != "part":
            wanted.append(kind)
    saved = []
    index = _index_path(lib)
    with lt.file_lock(index):
        rows = lt.load_jsonl(index)
        for part in wanted:
            function = next((item for item in functions if item[0] == part), None)
            material, ratios, size = _params_for(params, part)
            if ratios is None:
                ratios, size = median_proportions(groups.get(part))
            if function is None and not material and not ratios:
                continue
            code = _code_for(part, function)
            source_hash = hashlib.sha1(code.encode("utf-8")).hexdigest()
            match = None
            for row in rows:
                if row.get("type") != part:
                    continue
                same_code = row.get("source_hash") == source_hash
                same_shape = _prop_close(row.get("proportions"), ratios) and (
                    not function or not row.get("function") or row.get("function") == (function[1] if function else None))
                if same_code or same_shape:
                    match = row
                    break
            thumb = _closeup(bdir, part)
            swatch = _swatch(material)
            if match:
                match["pass_count"] = int(match.get("pass_count") or 1) + 1
                match["updated"] = now_iso()
                if material:
                    match["material"] = material
                if ratios and not match.get("proportions"):
                    match["proportions"] = ratios
                if function and not match.get("function"):
                    match["function"] = function[1]
                    match["source_hash"] = source_hash
                    match["tags"] = _tags(part, function[1])
                params_doc = {"type": part, "proportions": match.get("proportions"), "material": match.get("material") or {}}
                if size:
                    params_doc["size_m"] = size
                meta = _write_entry(lib, match, code if function and not match.get("has_function") else _read_code(lib, match),
                                    params_doc, thumb, swatch)
                meta["has_function"] = bool(match.get("function"))
                match.update(meta)
                saved.append(match["id"])
                continue
            meta = {
                "id": _entry_id(part, source_hash),
                "type": part,
                "tags": _tags(part, function[1] if function else ""),
                "pass_count": 1,
                "proportions": ratios,
                "material": material,
                "function": function[1] if function else "",
                "has_function": bool(function),
                "source_hash": source_hash,
                "created": now_iso(),
                "updated": now_iso(),
            }
            params_doc = {"type": part, "proportions": ratios, "material": material}
            if size:
                params_doc["size_m"] = size
            meta = _write_entry(lib, meta, code, params_doc, thumb, swatch)
            meta["has_function"] = bool(function)
            rows.append(meta)
            saved.append(meta["id"])
        lt.save_jsonl(index, rows)
    return saved, warnings


def _read_code(lib, meta):
    path = Path(lib) / "entries" / meta["id"] / "build.py"
    if path.is_file():
        return path.read_text(encoding="utf-8", errors="ignore")
    return _stub(meta.get("type") or "part")


def _score(entry, query, part_types):
    bag = lt.tokens("%s %s %s" % (entry.get("type") or "", entry.get("function") or "", " ".join(entry.get("tags") or [])))
    asked = lt.tokens(query)
    overlap = len(bag & asked) if asked else 0
    bonus = 8 if entry.get("type") in (part_types or []) else 0
    if asked and entry.get("type") in asked:
        bonus += 8
    return bonus + overlap * 3 + min(int(entry.get("pass_count") or 0), 12)


def search(lib, query, part_types=None, limit=3):
    index = _index_path(lib)
    if not index.is_file():
        return []
    with lt.file_lock(index):
        rows = lt.load_jsonl(index)
    ranked = sorted(rows, key=lambda row: (-_score(row, query, part_types), -int(row.get("pass_count") or 0), row.get("id") or ""))
    if part_types or (query and str(query).strip()):
        ranked = [row for row in ranked if _score(row, query, part_types) > 0]
    return ranked[:limit]


def prompt_block(lib, rel_dir, part_types=None, query="", budget_tokens=500, limit=3):
    """Plain text for the builder prompt. Empty library still tells the worker to search later."""
    header = ("LOCAL PARTS LIBRARY: reuse or adapt the closest entry. "
              "Identical siblings call one shared function in scripts/parts_lib.py. "
              "Write measured roughness, metallic and median colour in scripts/part_params.json "
              "(proportions w, d, h). Never a photo texture. "
              "A judge FAIL still fails.\n"
              "Search again with: python3 parts_library.py --search TYPE --lib %s\n" % (rel_dir or "wiki/parts_lib"))
    index = _index_path(lib)
    rows = search(lib, query or " ".join(part_types or []), part_types, limit=limit)
    if not index.is_file():
        text = header + "No saved parts yet.\n"
        return text if lt.approx_tokens(text) <= budget_tokens else header
    if not rows:
        text = header + "No entry matched this part.\n"
        return text if lt.approx_tokens(text) <= budget_tokens else header
    out = header
    for row in rows:
        code = _read_code(lib, row)
        code = "\n".join(code.splitlines()[:40])
        if len(code) > 900:
            code = code[:900] + "\n"
        material = row.get("material") or {}
        block = ("- type %s  passes %s  proportions %s  material %s\n%s\n"
                 % (row.get("type"), int(row.get("pass_count") or 0),
                    json.dumps(row.get("proportions"), sort_keys=True),
                    json.dumps(material, sort_keys=True), code))
        if lt.approx_tokens(out + block) > budget_tokens:
            continue
        out += block
    return out


def export_library(lib, dest, forbid=()):
    """Copy the library to dest with site strings and image metadata removed. Does not upload."""
    lib, dest = Path(lib), Path(dest)
    if dest.exists():
        raise SystemExit("export destination already exists: %s" % dest)
    rows = lt.load_jsonl(_index_path(lib))
    dest.mkdir(parents=True)
    (dest / "README.txt").write_text(_PUBLIC_NOTE, encoding="utf-8")
    exported = []
    for row in rows:
        folder = lib / "entries" / row.get("id", "")
        if not folder.is_dir():
            continue
        meta = lt.scrub_obj(dict(row), forbid)
        for drop in ("source_hash",):
            meta.pop(drop, None)
        code = ""
        build = folder / "build.py"
        if build.is_file():
            code = lt.scrub(build.read_text(encoding="utf-8", errors="ignore"), forbid, code=True)
        params = {}
        params_path = folder / "params.json"
        if params_path.is_file():
            try:
                params = lt.scrub_obj(json.loads(params_path.read_text(encoding="utf-8")), forbid)
            except (OSError, ValueError):
                params = {}
        out = dest / "entries" / meta.get("id", row.get("id", "part"))
        out.mkdir(parents=True)
        (out / "meta.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        (out / "params.json").write_text(json.dumps(params, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        (out / "build.py").write_text(code, encoding="utf-8")
        thumb = folder / "thumb.png"
        src = thumb if thumb.is_file() else None
        if src is None:
            for extra in folder.iterdir():
                if extra.suffix.lower() in (".jpg", ".jpeg", ".webp", ".png"):
                    src = extra
                    break
        lt.clean_image(src, out / "thumb.png")
        exported.append(meta)
    lt.save_jsonl(dest / "index.jsonl", exported)
    return len(exported)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Search or export the local parts library. Export does not upload.")
    ap.add_argument("--lib", required=True, help="local library directory (wiki/parts_lib)")
    ap.add_argument("--search", help="part type or words to match")
    ap.add_argument("--export", metavar="DEST", help="write a scrubbed copy here; does not publish")
    ap.add_argument("--lint", help="warn when a parts_lib.py has two functions of one type")
    ap.add_argument("--limit", type=int, default=3)
    args = ap.parse_args(argv)
    if args.lint:
        text = Path(args.lint).read_text(encoding="utf-8")
        notes = sibling_warnings(text)
        if notes:
            print("\n".join(notes))
            return 1
        print("parts_lib: one function per type")
        return 0
    if args.export:
        n = export_library(args.lib, args.export)
        print("exported %d entries to %s" % (n, args.export))
        print("this command does not publish; promotion to github.com/1ksn1ks/realworld-parts is manual")
        return 0
    if args.search:
        rows = search(args.lib, args.search, limit=args.limit)
        if not rows:
            print("no parts matched")
            return 0
        for row in rows:
            print("%s  type=%s  passes=%s  proportions=%s  material=%s" % (
                row.get("id"), row.get("type"), row.get("pass_count"),
                json.dumps(row.get("proportions"), sort_keys=True),
                json.dumps(row.get("material") or {}, sort_keys=True)))
        return 0
    ap.error("one of --search, --export or --lint is required")
    return 2


if __name__ == "__main__":
    import sys
    sys.exit(main())
