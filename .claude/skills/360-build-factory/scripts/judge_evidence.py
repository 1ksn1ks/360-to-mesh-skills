#!/usr/bin/env python3
"""judge_evidence.py - the gate, not the building agent, owns the frames the visual judge sees.

Agents were moving failing qa/sbs_* sheets into qa_dropped/, history/, archive/ or hist_* names.
visual_judge used to rglob qa/sbs*, so the moved sheets left the judged set and a building could
pass on one tight crop of a flat roof colour, or on a camera sitting inside the mesh.

This module:
  * ranks frames with the badness score pf_critic.py already uses on pf_fit's metrics.json
    (edge_med/4, plus (1-iou)*10 when the fit had masks; lower is a closer outline). frames_used.json is the fallback;
  * drops a frame only from judge_exclude.json, and only with a reason on the list plus a
    sentence, and never so few that fewer than min_frames remain;
  * renders those frames itself (render_cams.py) and composes the sheet with sbs.compose_sheet;
  * writes them under <building>/gate_judge/ with a manifest. qa/ is not the judged set.
  * rejects a sheet whose model panel is mostly black or one flat colour, whose building spans fewer
    than min_px pixels in the full frame (a speck the judge cannot read), or whose uncropped
    silhouette covers too much of the photo (the camera is inside the mesh). The sheet itself is
    cropped to the building, so a small building far away is judged at a readable size; the limit
    is in pixels, not a share of a wide 360 cut, where a correctly framed hut covers under 2 %.
  * stops with an evidence error when a selected frame renders no building at all (0 % cover):
    that is a camera or frame mismatch, not a judgement of the model.

A sanity failure is a failed frame. It stays in the set, so it cannot be used to shrink the set
below the minimum. Python 3.8+. Pillow + numpy (sbs.py). Blender only when the gate renders.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

_STAGED = Path(__file__).resolve().parents[2] / "360-staged-modelling" / "scripts"
if str(_STAGED) not in sys.path:
    sys.path.insert(0, str(_STAGED))
from newest_blend import find as newest_blend  # noqa: E402

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]
SBS_DIR = SKILLS / "360-metric-grid" / "scripts"
RENDER_CAMS = SKILLS / "360-visual-qa" / "scripts" / "render_cams.py"
OWNED = "gate_judge"
EXCLUDE_NAME = "judge_exclude.json"
# occluded/unusable is a recorded reason, not a renamed file
REASONS = ("occluded", "blur", "motion", "clipped", "no_building")
# full-frame silhouette. A solved facade is well above 4%; a fill of the view is the camera
# inside the mesh or a render with no background. Tuned for perspective cuts, not a raw 360 frame.
DEFAULTS = {
    "n": 4,
    "min_frames": 3,
    "uniform_frac": 0.90,     # one quantized colour over the whole model panel
    "flat_frac": 0.98,        # one colour over the building pixels (a flat roof fill on grey)
    "black_frac": 0.85,
    "black_level": 18,
    "min_cover": 0.0,         # share of the full frame; off by default (min_px is the speck test)
    "min_px": 64,             # longest side of the building's box in the full render, in pixels
    "max_cover": 0.85,
    "sheet_height": 640,
}
GAP = 4


def scene_root(bdir):
    bdir = Path(bdir).resolve()
    if bdir.parent.name.lower() == "wiki":
        return bdir.parent.parent
    return bdir.parent


def alignment_badness(rec):
    """Lower is a better-aligned frame. The edge/IoU form is pf_critic.pick's score, reversed
    there to take the worst frames for the critic montage; here the lowest scores are judged."""
    if "edge_med" in rec or "iou" in rec:
        edge = rec.get("edge_med")
        iou = rec.get("iou")
        edge = 99.0 if edge is None else float(edge)
        return edge / 4.0 + (0.0 if iou is None else (1.0 - float(iou)) * 10.0)          # no masks: the edges rank alone
    sharp = float(rec.get("sharp") or 0)
    vis = float(rec.get("vis") or 0)
    size = float(rec.get("size") or 0)
    return -(sharp * vis * min(size / 900.0, 1.0))


def load_metrics(path):
    """{frame: record} from pf_fit metrics.json, or from a list of {frame, edge_med, iou}."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if isinstance(data, dict) and isinstance(data.get("frames"), list):
        data = data["frames"]
    out = {}
    if isinstance(data, dict):
        items = data.items()
        for key, rec in items:
            if isinstance(rec, dict) and ("edge_med" in rec or "iou" in rec or "sharp" in rec):
                out[str(key)] = rec
    elif isinstance(data, list):
        for rec in data:
            if isinstance(rec, dict) and rec.get("frame") and (
                    "edge_med" in rec or "iou" in rec or "sharp" in rec):
                out[str(rec["frame"])] = rec
    return out


def find_alignment(bdir):
    """(path, records) of the outline-fit metrics. The file with the most frames wins, and a
    file outside the building folder beats one the agent can rewrite inside it. qa/ is never read.
    """
    bdir = Path(bdir).resolve()
    bid = bdir.name
    root = scene_root(bdir)
    cands = []
    for path in (root / "work" / "planefit" / bid / "metrics.json",
                 root / "work" / bid / "metrics.json",
                 bdir / "fit" / "metrics.json"):
        if path.is_file():
            cands.append(path)
    work = root / "work"
    if work.is_dir():
        for path in work.rglob("metrics.json"):
            if path not in cands and bid in path.parts:
                cands.append(path)
    for path in (root / "work" / "planefit" / bid / "frames_used.json",
                 root / "work" / bid / "frames_used.json",
                 bdir / "fit" / "frames_used.json"):
        if path.is_file():
            cands.append(path)
    parsed = []
    for path in cands:
        if any(part in ("qa", OWNED, "history", "archive", "qa_dropped") for part in path.parts):
            continue
        rec = load_metrics(path)
        if not rec:
            continue
        inside = bdir in path.parents or path.parent == bdir
        kind = 1 if path.name == "metrics.json" else 0   # edge/IoU beats a frames_used.json of the same length
        parsed.append((len(rec), kind, 0 if not inside else -1, path.stat().st_mtime, path, rec))
    if not parsed:
        return None, {}
    parsed.sort()
    best = parsed[-1]
    return best[4], best[5]


def _exclusion_problem(ex):
    if not isinstance(ex, dict):
        return "not an object"
    if not str(ex.get("frame") or "").strip():
        return "missing frame"
    reason = str(ex.get("reason") or "").strip().lower()
    if reason not in REASONS:
        return "reason must be one of " + ", ".join(REASONS)
    detail = str(ex.get("detail") or "").strip()
    letters = [c for c in detail if c.isalpha()]
    if len(detail) < 12 or len(letters) < 8:
        return "detail must be a short sentence saying why this frame cannot be judged"
    return None


def load_exclusions(bdir):
    path = Path(bdir) / EXCLUDE_NAME
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [{"frame": "", "reason": "", "detail": "", "_problem": f"{EXCLUDE_NAME} is not JSON"}]
    rows = data.get("frames") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return [{"frame": "", "reason": "", "detail": "", "_problem": f"{EXCLUDE_NAME} needs a frames list"}]
    return rows


def choose_frames(records, n=4, min_frames=3, exclusions=None):
    """Pick the best-aligned frames. An exclusion is kept only when the pool stays >= min_frames.

    -> {selected: [{frame, edge_med, iou, badness}], excluded, rejected, error}
    """
    n = max(int(n), int(min_frames))
    ranked = sorted(records, key=lambda k: (alignment_badness(records[k]), str(k).lower()))
    pool = list(ranked)
    excluded, rejected = [], []
    for ex in exclusions or []:
        problem = ex.get("_problem") if isinstance(ex, dict) else None
        problem = problem or _exclusion_problem(ex)
        frame = str((ex or {}).get("frame") or "").strip() if isinstance(ex, dict) else ""
        row = {"frame": frame,
               "reason": str((ex or {}).get("reason") or "").strip().lower() if isinstance(ex, dict) else "",
               "detail": str((ex or {}).get("detail") or "").strip() if isinstance(ex, dict) else ""}
        if problem:
            row.update(accepted=False, why=problem)
            rejected.append(row)
            continue
        if frame not in pool:
            row.update(accepted=False, why="frame is not in the alignment set")
            rejected.append(row)
            continue
        if len(pool) - 1 < int(min_frames):
            row.update(accepted=False, why=f"would leave fewer than {int(min_frames)} judged frames")
            rejected.append(row)
            continue
        pool.remove(frame)
        row.update(accepted=True, why="")
        excluded.append(row)
    if len(pool) < int(min_frames):
        return {"selected": [], "excluded": excluded, "rejected": rejected,
                "error": (f"{len(pool)} aligned frame(s) in the fit data, need >= {int(min_frames)}. "
                          "The judged set is the fit metrics, not the files in qa/.")}
    selected = []
    for frame in pool[:n]:
        rec = records[frame]
        selected.append({"frame": frame,
                         "edge_med": rec.get("edge_med"),
                         "iou": rec.get("iou"),
                         "badness": round(alignment_badness(rec), 4)})
    return {"selected": selected, "excluded": excluded, "rejected": rejected, "error": None}


def find_frames_json(bdir):
    root = scene_root(bdir)
    for path in (root / "raw" / "frames.json", root / "frames.json", Path(bdir) / "frames.json"):
        if path.is_file():
            return path
    return None


def photo_index(frames_json):
    """{frame name: absolute photo path} from a toolkit frames.json or a nerfstudio transforms.json."""
    data = json.loads(Path(frames_json).read_text(encoding="utf-8"))
    base = Path(frames_json).resolve().parent
    out = {}
    for fr in data.get("frames") or []:
        rel = fr.get("file") or fr.get("file_path") or ""
        name = fr.get("name") or (Path(rel).stem if rel else "")
        if not name or not rel:
            continue
        photo = Path(rel)
        if not photo.is_absolute():
            photo = base / photo
        out[name] = photo
    return out


def _safe(name):
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(name)) or "frame"


def render_with_blender(blender, blend, frames_json, names, out_dir, collection=None, timeout=900):
    """Photo-camera renders via render_cams.py. Returns {frame: png path}."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [str(blender), "-b", str(blend), "--python-exit-code", "1", "--python", str(RENDER_CAMS), "--",
           "--frames", str(frames_json), "--out-dir", str(out_dir), "--prefix", "model_"]
    for name in names:
        cmd += ["--frame", name]
    if collection:
        cmd += ["--collection", collection]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise RuntimeError(f"Blender not found ({blender}); pass --blender or set BLENDER")
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"judged-frame render timed out after {timeout} s")
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise RuntimeError("judged-frame render failed: " + (tail[-1] if tail else f"exit {proc.returncode}"))
    out = {}
    missing = []
    for name in names:
        path = out_dir / f"model_{name}.png"
        if path.is_file() and path.stat().st_size > 0:
            out[name] = path
        else:
            missing.append(name)
    if missing:
        raise RuntimeError(f"render wrote no image for {', '.join(missing)}")
    return out


def silhouette_cover(path):
    """Share of the uncropped render that is the building (alpha, else pixels unlike the corner)."""
    return silhouette_stats(path)[0]


def silhouette_stats(path):
    """(cover, side_px): the building's share of the uncropped render and the longest side of its box in pixels.

    Alpha is the silhouette when the background is transparent, else pixels unlike the corner colour.
    A render with no building pixels gives (0.0, 0); a solid fill (the camera inside the mesh) gives (1.0, max side).
    """
    from PIL import Image
    with Image.open(path) as im:
        im = im.convert("RGBA")
        raw = im.tobytes()
        w, h = im.size
    n = w * h
    if n == 0:
        return 0.0, 0
    alpha = [raw[i * 4 + 3] > 8 for i in range(n)]
    if sum(alpha) < n:                         # a transparent background: alpha is the silhouette
        mask = alpha
    else:
        # opaque render: the corner colour is the background, same test as sbs.auto_bbox.
        # a solid fill matches the corner everywhere, so the building (or the inside of the mesh) fills the frame.
        corner = raw[0:3]
        mask = [max(abs(raw[i * 4 + k] - corner[k]) for k in range(3)) > 12 for i in range(n)]
        if not any(mask):
            return 1.0, max(w, h)
    hit = sum(mask)
    if hit == 0:
        return 0.0, 0
    rows = [y for y in range(h) if any(mask[y * w:(y + 1) * w])]
    cols = [x for x in range(w) if any(mask[y * w + x] for y in rows)]
    return hit / n, max(rows[-1] - rows[0] + 1, cols[-1] - cols[0] + 1)


def model_panel_box(width, height):
    """Pixel box of the middle panel. compose_sheet uses 3 panels and 4 px gaps (width = 3*pw+8)."""
    if width > 8 and (width - 8) % 3 == 0:
        pw = (width - 8) // 3
        return pw + GAP, 0, 2 * pw + GAP, height
    pw = width // 3
    return pw, 0, 2 * pw, height


def _panel_stats(panel, black_level):
    raw = panel.tobytes()
    w, h = panel.size
    n = w * h
    bins, nonbg_bins = {}, {}
    black = nonbg = 0
    # background = median of the four corners (the grey sbs.py pastes behind the render)
    corners = []
    for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        o = (y * w + x) * 3
        corners.append(raw[o:o + 3])
    bg = bytes(sorted(c[k] for c in corners)[len(corners) // 2] for k in range(3))
    for i in range(n):
        o = i * 3
        c = raw[o:o + 3]
        if max(c) <= black_level:
            black += 1
        q = (c[0] // 16, c[1] // 16, c[2] // 16)
        bins[q] = bins.get(q, 0) + 1
        if max(abs(c[k] - bg[k]) for k in range(3)) > 24:
            nonbg += 1
            nonbg_bins[q] = nonbg_bins.get(q, 0) + 1
    return n, black, bins, nonbg, nonbg_bins


def sheet_problem(path, uniform_frac=0.90, flat_frac=0.98, black_frac=0.85, black_level=18,
                  cover=None, min_cover=0.0, max_cover=0.85, side_px=None, min_px=0):
    """None if the sheet can be judged, else the reason. `cover` is the uncropped silhouette share,
    `side_px` the longest side of the building's box in the uncropped render."""
    from PIL import Image
    reasons = []
    if side_px is not None and side_px < min_px:
        reasons.append(f"building spans {side_px} px in the frame (< {min_px:g} px: speck; the judge cannot read it, "
                       "pick a closer fit frame)")
    if cover is not None:
        if cover < min_cover:
            reasons.append(f"building covers {100.0 * cover:.1f}% of the frame "
                           f"(< {100.0 * min_cover:.0f}%: speck or empty render)")
        elif cover > max_cover:
            reasons.append(f"building covers {100.0 * cover:.1f}% of the frame "
                           f"(> {100.0 * max_cover:.0f}%: camera inside the mesh or no background)")
    with Image.open(path) as im:
        im = im.convert("RGB")
        box = model_panel_box(*im.size)
        panel = im.crop(box)
    n, black, bins, nonbg, nonbg_bins = _panel_stats(panel, black_level)
    if n == 0:
        return "model panel is empty"
    if black / n >= black_frac:
        reasons.append(f"model panel is mostly black ({100.0 * black / n:.0f}%)")
    dominant = max(bins.values()) / n
    if dominant >= uniform_frac:
        reasons.append(f"model panel is near-uniform colour ({100.0 * dominant:.0f}% one colour)")
    elif nonbg >= 0.02 * n and max(nonbg_bins.values()) / nonbg >= flat_frac:
        reasons.append("model silhouette is a single flat colour "
                       f"({100.0 * max(nonbg_bins.values()) / nonbg:.0f}% of the building)")
    return "; ".join(reasons) or None


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _compose(photo_path, render_path, dest, height):
    if str(SBS_DIR) not in sys.path:
        sys.path.insert(0, str(SBS_DIR))
    from PIL import Image
    import sbs
    sheet, _box = sbs.compose_sheet(Image.open(photo_path), Image.open(render_path), None, 0.08, height)
    dest.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(dest, quality=92)
    return dest


def build_evidence(bdir, n=None, min_frames=None, blender=None, collection=None,
                   uniform_frac=None, flat_frac=None, black_frac=None, black_level=None,
                   min_cover=None, max_cover=None, render_fn=None, sheet_height=None, min_px=None):
    """Select, render and write gate_judge/. The agent cannot add or drop sheets here: the
    directory is wiped at the start and only this function writes the manifest.

    render_fn(frame, dest_png, photo_path) writes an RGBA render. The CLI does not pass one;
    it shells out to Blender. Tests pass one so a flat or speck render can be planted.
    -> {ok, error, manifest, manifest_path, sheets}
    """
    opt = dict(DEFAULTS)
    local = dict(n=n, min_frames=min_frames, uniform_frac=uniform_frac, flat_frac=flat_frac,
                 black_frac=black_frac, black_level=black_level, min_cover=min_cover,
                 max_cover=max_cover, sheet_height=sheet_height, min_px=min_px)
    for key, val in local.items():
        if val is not None:
            opt[key] = val
    bdir = Path(bdir)
    owned = bdir / OWNED
    if owned.exists():
        shutil.rmtree(owned)
    owned.mkdir(parents=True)
    empty = {"ok": False, "error": None, "manifest": None, "manifest_path": None, "sheets": []}

    source, records = find_alignment(bdir)
    if not records:
        empty["error"] = (f"no outline-fit metrics for {bdir.name} "
                          f"(looked under {scene_root(bdir) / 'work'} and {bdir / 'fit'}). "
                          "The judge does not read qa/sbs_*.")
        return empty
    choice = choose_frames(records, opt["n"], opt["min_frames"], load_exclusions(bdir))
    if choice["error"]:
        empty["error"] = choice["error"]
        empty["manifest"] = {"source": str(source), "building": bdir.name, **choice}
        return empty
    frames_json = find_frames_json(bdir)
    if frames_json is None:
        empty["error"] = "no raw/frames.json; judged frames are rendered from the original photos"
        return empty
    try:
        photos = photo_index(frames_json)
    except (OSError, ValueError) as exc:
        empty["error"] = f"cannot read {frames_json}: {exc}"
        return empty
    missing_photos = [s["frame"] for s in choice["selected"] if not photos.get(s["frame"]) or not photos[s["frame"]].is_file()]
    if missing_photos:
        empty["error"] = f"original photo missing for {', '.join(missing_photos)}"
        return empty

    render_dir = owned / "renders"
    names = [s["frame"] for s in choice["selected"]]
    try:
        if render_fn is not None:
            render_dir.mkdir(parents=True, exist_ok=True)
            renders = {}
            for name in names:
                dest = render_dir / f"model_{_safe(name)}.png"
                render_fn(name, dest, photos[name])
                if not dest.is_file():
                    raise RuntimeError(f"render_fn wrote no image for {name}")
                renders[name] = dest
        else:
            blend = newest_blend(bdir)
            if blend is None:
                raise RuntimeError(f"no .blend in {bdir} to render judged frames from")
            exe = blender or os.environ.get("BLENDER") or "blender"
            renders = render_with_blender(exe, blend, frames_json, names, render_dir, collection)
    except RuntimeError as exc:
        empty["error"] = str(exc)
        return empty

    stats = {}
    for name in names:
        try:
            stats[name] = silhouette_stats(renders[name])
        except Exception as exc:  # noqa: BLE001
            empty["error"] = f"could not read the judged render for {name}: {exc}"
            return empty
    blank = [name for name in names if stats[name][1] == 0]
    if blank:
        empty["error"] = (f"evidence error: the render shows no building in {', '.join(blank)} (0% cover). "
                          "The camera or the frame does not match the fit; fix the frames or the pose, "
                          "not the model.")
        empty["manifest"] = {"source": str(source), "building": bdir.name, "blank": blank,
                             "selected": names}
        return empty

    manifest_sheets = []
    sheets = []
    for sel in choice["selected"]:
        name = sel["frame"]
        try:
            cover, side_px = stats[name]
            dest = owned / f"sbs_{_safe(name)}.jpg"
            _compose(photos[name], renders[name], dest, opt["sheet_height"])
        except Exception as exc:  # noqa: BLE001 — a broken render is a failed frame, not a crash
            empty["error"] = f"could not compose the judged sheet for {name}: {exc}"
            return empty
        why = sheet_problem(dest, opt["uniform_frac"], opt["flat_frac"], opt["black_frac"],
                            opt["black_level"], cover, opt["min_cover"], opt["max_cover"],
                            side_px=side_px, min_px=opt["min_px"])
        rel = f"{OWNED}/{dest.name}"
        digest = _sha256(dest)
        row = dict(sel, file=rel, cover=round(cover, 4), side_px=side_px, sha256=digest,
                   sanity_ok=not why, sanity=why or "")
        manifest_sheets.append(row)
        sheets.append({"frame": rel, "path": dest, "sanity_ok": not why, "sanity": why or "", "sha256": digest})
    manifest = {
        "building": bdir.name,
        "source": str(source),
        "n": opt["n"],
        "min_frames": opt["min_frames"],
        "selected": [s["frame"] for s in choice["selected"]],
        "excluded": choice["excluded"],
        "rejected": choice["rejected"],
        "sheets": manifest_sheets,
    }
    manifest_path = owned / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return {"ok": True, "error": None, "manifest": manifest, "manifest_path": str(manifest_path), "sheets": sheets}


def verify_sheet(sheet):
    """Re-read a sheet the gate just wrote. A mismatch means the file changed before the judge saw it."""
    path = Path(sheet["path"])
    if not path.is_file():
        return False, "judged sheet disappeared before the judge read it"
    digest = _sha256(path)
    if digest != sheet.get("sha256"):
        return False, "judged sheet changed after the gate wrote it"
    if not sheet.get("sanity_ok"):
        return False, sheet.get("sanity") or "sheet failed the sanity check"
    return True, ""
