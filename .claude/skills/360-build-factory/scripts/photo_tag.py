#!/usr/bin/env python3
"""photo_tag.py - which original frames show which part, with a % box, and the best-aligned frames.

Two ways, same output shape as photo_index.json (written under wiki/<id>/, never under raw/):

  * When the building already has an outline model, photo_index.py measures the boxes (it projects
    the model through the known cameras). This script then ranks frames per part the way
    pick_sides.py ranks a wall and the way sample_materials.py ranks a colour sample: on the
    outward side, close, and square-on. The top 5 go to scripts/best_frames.json for the later
    median. This script does not read pixel colours and does not bake anything.
  * When there is no model yet, the judge model (same endpoint, other prompt) names the visible
    parts and their percent boxes. The rank is then confidence times box area, until an outline
    exists and the geometric pass replaces it.

    photo_tag.py --building-dir wiki/b01 --frames raw/frames.json [--model path/model.py]
                 [--params path/params.json] [--url ...] [--slot-dir ...]
Python 3.8+. The geometric pass needs numpy (photo_index.py). The VLM pass does not.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]
PHOTO_INDEX = SKILLS / "360-outline-fit" / "scripts" / "photo_index.py"
OUTLINE = SKILLS / "360-outline-fit" / "scripts"
TOP_N = 5

SYSTEM = ("You tag which parts of a building are visible in ONE original photograph. "
          "Reply with JSON only. You do not measure metres.")
PROMPT = """Reply with ONLY this JSON object and nothing else:
{"parts": [{"part": "wall", "box": [left, top, right, bottom], "confidence": 0.0}]}
Rules:
1. part is one of: wall, roof, door, window, other.
2. box is left, top, right, bottom in percent of this full original frame (0 to 100), one box per visible instance.
3. confidence is from 0 to 1. Omit anything below 0.25. No prose and no markdown."""


def find_outline(building_dir):
    """(model.py, params.json or None) under the building's scripts/, or (None, None)."""
    root = Path(building_dir) / "scripts"
    if not root.is_dir():
        return None, None
    models = sorted(root.rglob("model.py"))
    if not models:
        return None, None
    model = models[0]
    sibling = model.parent / "params.json"
    if sibling.is_file():
        return model, sibling
    found = sorted(root.rglob("params.json"))
    return model, (found[0] if found else None)


def run_photo_index(frames, model, params, out, prefix):
    """Shell out to photo_index.py. Returns (ok, tail of the output)."""
    cmd = [sys.executable, str(PHOTO_INDEX), "--frames", str(frames), "--model", str(model),
           "--out", str(out), "--prefix", prefix]
    if params:
        cmd += ["--params", str(params)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    tail = (proc.stdout + proc.stderr)[-1500:]
    return proc.returncode == 0, tail


def _part_points(model_path, params_path):
    sys.path.insert(0, str(OUTLINE))
    from pflib import load_model, load_params, model_world
    import photo_index
    model = load_model(str(model_path))
    faces, _, _, _ = model_world(model, load_params(model, str(params_path) if params_path else None))
    parts = {}
    for name, verts in faces:
        parts.setdefault(model.part_of(name), []).append(photo_index.sample_face(verts, 0.5))
    import numpy as np
    return {k: np.vstack(v) for k, v in parts.items() if len(v)}


def _score_frame(frame, points):
    """Square-on and close wins. None when the camera is behind the part or very far."""
    import numpy as np
    sys.path.insert(0, str(SKILLS / "360-metric-grid" / "scripts"))
    from frame import camera_center
    centre = points.mean(0)
    cam = camera_center(frame)
    delta = cam - centre
    dist = float(np.linalg.norm(delta))
    if dist < 0.3 or dist > 40.0:
        return None
    view = delta / dist
    cov = np.cov((points - centre).T) if len(points) >= 3 else None
    if cov is None or not np.isfinite(cov).all():
        facing = 1.0
    else:
        normal = np.linalg.eigh(cov)[1][:, 0]
        normal = normal / (np.linalg.norm(normal) or 1.0)
        if float(np.dot(normal, view)) < 0:
            normal = -normal
        facing = float(np.dot(normal, view))
    if facing < 0.15:
        return None
    score = 0.65 * facing + 0.35 * (1.0 / (1.0 + dist / 25.0))
    return {"score": round(score, 4), "distance_m": round(dist, 2), "facing": round(facing, 3)}


def rank_geometric(frames_path, model_path, params_path, index_doc):
    """{part: [top frames]} from the outline. part names match the photo index (with the prefix stripped)."""
    try:
        points = _part_points(model_path, params_path)
    except Exception as exc:  # noqa: BLE001 — a model that will not import falls back to the VLM
        return None, str(exc)
    sys.path.insert(0, str(OUTLINE))
    from pflib import load_frames
    frames = load_frames(str(frames_path))
    by_file = {}
    for name, frame in frames.items():
        by_file[os.path.basename(frame.get("file") or "") or name] = frame
        by_file[name] = frame
    parts = {}
    for key, boxes in (index_doc or {}).items():
        if not isinstance(boxes, dict):
            continue
        frame = by_file.get(key) or by_file.get(os.path.basename(str(key)))
        if frame is None:
            continue
        for part, box in boxes.items():
            bare = part.split("/", 1)[-1]
            pts = points.get(bare) or points.get(part)
            if pts is None:
                continue
            scored = _score_frame(frame, pts)
            if scored is None:
                continue
            parts.setdefault(bare, []).append(dict(scored, frame=frame["name"], file=os.path.basename(frame.get("file") or key),
                                                   box=box))
    ranked = {}
    for part, rows in parts.items():
        rows.sort(key=lambda r: -r["score"])
        ranked[part] = rows[:TOP_N]
    return ranked, None


def parse_parts(text):
    import visual_judge
    obj = visual_judge.parse_reply(text or "")
    rows = obj.get("parts") if isinstance(obj, dict) else None
    out = []
    for row in rows or []:
        if not isinstance(row, dict) or "box" not in row:
            continue
        box = row.get("box")
        try:
            box = [float(v) for v in box]
        except (TypeError, ValueError):
            continue
        if len(box) != 4 or box[2] <= box[0] or box[3] <= box[1]:
            continue
        if max(box) <= 1.5:
            box = [v * 100.0 for v in box]
        part = str(row.get("part") or "other").strip().lower()
        if part not in ("wall", "roof", "door", "window", "other"):
            part = "other"
        try:
            conf = float(row.get("confidence", 0.5))
        except (TypeError, ValueError):
            conf = 0.5
        if conf < 0.25:
            continue
        out.append({"part": part, "box": [round(v, 2) for v in box], "confidence": round(min(1.0, conf), 3)})
    return out


def rank_vlm(frame_rows):
    """frame_rows: {file: [{part, box, confidence}]} -> top 5 per part by confidence * area."""
    parts = {}
    for key, rows in (frame_rows or {}).items():
        counts = {}
        for row in rows or []:
            area = max(0.0, row["box"][2] - row["box"][0]) * max(0.0, row["box"][3] - row["box"][1]) / 10000.0
            score = round(row["confidence"] * max(area, 0.01), 4)
            counts[row["part"]] = counts.get(row["part"], 0) + 1
            parts.setdefault(row["part"], []).append({"frame": os.path.splitext(os.path.basename(key))[0],
                                                      "file": os.path.basename(key), "box": row["box"],
                                                      "score": score, "confidence": row["confidence"]})
    ranked = {}
    for part, rows in parts.items():
        rows.sort(key=lambda r: -r["score"])
        ranked[part] = rows[:TOP_N]
    return ranked


def write_result(building_dir, method, index_doc, ranked, note):
    bdir = Path(building_dir)
    index_path = bdir / "photo_index.json"
    best_path = bdir / "scripts" / "best_frames.json"
    tag_path = bdir / "scripts" / "photo_tag.json"
    for path in (index_path, best_path, tag_path):
        if "raw" in Path(path).resolve().parts:
            raise RuntimeError(f"refusing to write under raw/: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(json.dumps(index_doc or {}, indent=1) + "\n", encoding="utf-8")
    best = {"method": method, "n": TOP_N,
            "note": note, "parts": ranked or {}}
    best_path.write_text(json.dumps(best, indent=1) + "\n", encoding="utf-8")
    tag_path.write_text(json.dumps({"complete": True, "method": method}, indent=1) + "\n", encoding="utf-8")
    return best_path


def tag_geometric(building_dir, frames, model, params, prefix):
    out = Path(building_dir) / "photo_index.json"
    ok, tail = run_photo_index(frames, model, params, out, prefix)
    if not ok:
        return None, tail
    try:
        index_doc = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, str(exc)
    ranked, err = rank_geometric(frames, model, params, index_doc)
    if ranked is None:
        return None, err
    note = ("Top 5 original frames per part for a later median colour (sample_materials.py --frame-list). "
            "Ranking only: no pixel was averaged and nothing was baked.")
    return write_result(building_dir, "outline-model", index_doc, ranked, note), None


def tag_vlm_frame(url, model, image, timeout, slot_dir):
    import visual_judge
    import vlm_slot
    text = visual_judge.complete(url, model, image, SYSTEM, PROMPT, timeout, slot_dir=slot_dir,
                                 priority=vlm_slot.PHOTO, max_tokens=800)
    return parse_parts(text)


def listed_frames(path):
    """Frame names and file basenames named in a best_frames.json, for sample_materials --frame-list."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    names = set()
    for rows in (doc.get("parts") or {}).values():
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            if row.get("frame"):
                names.add(str(row["frame"]))
            if row.get("file"):
                names.add(os.path.basename(str(row["file"])))
                names.add(os.path.splitext(os.path.basename(str(row["file"])))[0])
    return names


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Tag original frames with the parts they show and rank the best-aligned ones.")
    ap.add_argument("--building-dir", required=True)
    ap.add_argument("--frames", required=True)
    ap.add_argument("--building", default="")
    ap.add_argument("--model")
    ap.add_argument("--params")
    ap.add_argument("--url", default="")
    ap.add_argument("--vlm-model", default="qa-judge")
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--slot-dir", default="")
    a = ap.parse_args(argv)
    model, params = (Path(a.model), Path(a.params) if a.params else None) if a.model else find_outline(a.building_dir)
    bid = a.building or Path(a.building_dir).name
    if model:
        path, err = tag_geometric(a.building_dir, a.frames, model, params, bid + "/")
        print(f"photo_tag: geometric -> {path}" if path else f"photo_tag: geometric failed: {err}")
        return 0 if path else 1
    print("photo_tag: no outline model; use the judge endpoint one frame at a time (judge_gpu.py does that)")
    return 2


if __name__ == "__main__":
    sys.exit(main())
