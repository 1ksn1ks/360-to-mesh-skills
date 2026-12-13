#!/usr/bin/env python3
"""facade_scout.py - ask the judge model for facade openings on original frames. Same model, other prompt.

The card that runs the blind gate (llama.cpp, or any OpenAI-compatible /v1/chat/completions server)
is idle between gate calls. This sends ONE original cut frame at a time and asks for opening boxes
in percent of that frame: type, box [left, top, right, bottom], confidence. It writes

    wiki/<id>/scripts/opening_dets.json     full reply, per frame
    wiki/<id>/opening_index.json            photo_index.json shape (part -> % box)

and, when the building's frames are done and wall planes exist, facade_grid.py writes
openings.json and facade.json if they are not already there. raw/ is never written.
Crops, re-renders and qa/ images are never sent.

    facade_scout.py --frames raw/frames.json --building b01 --building-dir wiki/b01 \
                    --url http://127.0.0.1:8084/v1/chat/completions [--model qa-judge]
                    [--photo-index raw/photo_index.json] [--walls wiki/b01/scripts/walls]
                    [--slot-dir factory_logs/vlm_slot]
Python 3.8+.
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import visual_judge  # noqa: E402
import vlm_slot  # noqa: E402


def _grid():
    """facade_grid needs numpy. Import it on first use so factory_runner (stdlib only) can load
    judge_gpu without numpy when the judge card loop is off."""
    import facade_grid
    return facade_grid

SYSTEM = ("You mark facade openings on ONE original photograph. You do not measure metres and you do not "
          "describe who built the building. Reply with JSON only.")
PROMPT = """Reply with ONLY this JSON object and nothing else:
{"openings": [{"type": "window", "box": [left, top, right, bottom], "confidence": 0.0}]}
Rules:
1. box is percentages of this full original frame: left, top, right, bottom, each from 0 to 100.
   The box touches the opening, not the whole wall.
2. type is one of: window, door, arch, opening. Use opening for a hole that is not a window, door or arch.
3. confidence is from 0 to 1. Omit anything you are not at least 0.25 sure of.
4. Do not invent openings hidden by blur, vegetation or another building. No prose and no markdown."""


def parse_openings(text):
    """The openings list from a model reply. Boxes are percent. Unknown types become 'opening'."""
    obj = visual_judge.parse_reply(text or "")
    rows = None
    if isinstance(obj, dict):
        rows = obj.get("openings")
    elif isinstance(obj, list):
        rows = obj
    if not isinstance(rows, list):
        # parse_reply only returns a dict; a bare list is handled here
        raw = text or ""
        i, j = raw.find("["), raw.rfind("]")
        if i != -1 and j > i:
            try:
                rows = json.loads(raw[i:j + 1])
            except ValueError:
                rows = None
    out = []
    for row in rows or []:
        if not isinstance(row, dict) or "box" not in row:
            continue
        box = _grid()._percent_box(row.get("box"))
        if box is None:
            continue
        try:
            conf = float(row.get("confidence", 0.5))
        except (TypeError, ValueError):
            conf = 0.5
        if conf < 0.25:
            continue
        out.append({"type": _grid().normalise_type(row.get("type")), "box": [round(v, 2) for v in box],
                    "confidence": round(max(0.0, min(1.0, conf)), 3)})
    return out


def frames_for_building(building_id, frames_path, photo_index_path=None):
    """Original frames for this building, in frames.json order.

    When photo_index.json tags parts as '<id>/...', only those frames are used. When the index
    has no building prefix at all, every indexed frame is used. With no index, every frame is used
    and the caller should treat that as one building (or accept that each pending building sees
    the same list). Returns [{name, file, key}] with key = the photo_index file name.
    """
    frames = _grid().load_frames(frames_path)
    order = list(frames.values())
    index = {}
    if photo_index_path and Path(photo_index_path).is_file():
        try:
            index = json.loads(Path(photo_index_path).read_text(encoding="utf-8"))
        except ValueError:
            index = {}
    prefix = building_id + "/"
    any_prefix = False
    wanted = set()
    plain = set()
    for key, parts in (index or {}).items():
        if not isinstance(parts, dict):
            continue
        hit = False
        for part in parts:
            if not isinstance(part, str):
                continue
            if "/" in part:
                any_prefix = True
            if part.startswith(prefix):
                hit = True
        if hit:
            wanted.add(os.path.basename(str(key)))
        elif not any(isinstance(p, str) and "/" in p for p in parts):
            plain.add(os.path.basename(str(key)))
    if index:
        chosen = wanted if any_prefix else (wanted or plain)
    else:
        chosen = None                                   # no index: every original frame
    out = []
    for frame in order:
        key = os.path.basename(frame.get("file") or "") or frame["name"]
        if chosen is not None and key not in chosen and frame["name"] not in chosen:
            continue
        path = frame.get("file") or ""
        if not path or not os.path.isfile(path):
            continue
        low = path.replace("\\", "/").lower()
        if "/qa/" in low or "/gate_judge/" in low:
            continue
        out.append({"name": frame["name"], "file": path, "key": key, "frame": frame})
    return out


def _load_dets(path):
    if not path.is_file():
        return {"complete": False, "frames": {}}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {"complete": False, "frames": {}}
    if not isinstance(doc, dict):
        return {"complete": False, "frames": {}}
    doc.setdefault("frames", {})
    return doc


def _index_doc(dets):
    out = {}
    for key, rec in (dets.get("frames") or {}).items():
        boxes, counts = {}, {}
        for op in (rec or {}).get("openings") or []:
            kind = op.get("type") or "opening"
            counts[kind] = counts.get(kind, 0) + 1
            boxes[f"{kind}_{counts[kind]}"] = op.get("box")
        if boxes:
            out[key] = boxes
    return out


def _refuse_raw(path):
    parts = Path(path).resolve().parts
    if "raw" in parts:
        raise RuntimeError(f"refusing to write under raw/: {path}")


def scout_frame(url, model, image, timeout, slot_dir=""):
    """One original frame -> (openings, error). Preempted is raised, not stored."""
    text = visual_judge.complete(url, model, image, SYSTEM, PROMPT, timeout, slot_dir=slot_dir,
                                 priority=vlm_slot.SCOUT, max_tokens=800)
    return parse_openings(text)


def record_frame(dets_path, building_id, key, openings, error=None):
    _refuse_raw(dets_path)
    doc = _load_dets(Path(dets_path))
    doc["building"] = building_id
    doc["frames"][key] = {"openings": openings, "error": error}
    doc["complete"] = False
    Path(dets_path).parent.mkdir(parents=True, exist_ok=True)
    Path(dets_path).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    return doc


def finish_building(dets_path, index_path, frames_path, walls_path, force_grid=False):
    """Mark the detection file complete, write the photo-index-shaped file, grid if walls exist."""
    _refuse_raw(dets_path)
    _refuse_raw(index_path)
    doc = _load_dets(Path(dets_path))
    doc["complete"] = True
    Path(dets_path).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    Path(index_path).parent.mkdir(parents=True, exist_ok=True)
    Path(index_path).write_text(json.dumps(_index_doc(doc), indent=1) + "\n", encoding="utf-8")
    written = []
    if walls_path and Path(walls_path).exists() and frames_path and Path(frames_path).is_file():
        openings, facade = _grid().build(_grid().detections_from_file(dets_path),
                                             _grid().load_frames(frames_path), _grid().load_walls(walls_path))
        written = _grid().write_pair(Path(dets_path).parent, openings, facade, force_grid)
    return written


def pending_frame(dets_path, frame_rows):
    """The first original frame not yet stored, or None when every frame has been asked."""
    doc = _load_dets(Path(dets_path))
    have = doc.get("frames") or {}
    for row in frame_rows:
        if row["key"] not in have:
            return row
    return None


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Tag facade openings on original frames with the judge model.")
    ap.add_argument("--frames", required=True)
    ap.add_argument("--building", required=True)
    ap.add_argument("--building-dir", required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--model", default="qa-judge")
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--photo-index", default="")
    ap.add_argument("--walls", default="")
    ap.add_argument("--slot-dir", default="")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    bdir = Path(a.building_dir)
    dets = bdir / "scripts" / "opening_dets.json"
    if a.force and dets.is_file():
        dets.unlink()
    rows = frames_for_building(a.building, a.frames, a.photo_index or None)
    if not rows:
        print(f"facade_scout: no original frames for {a.building}")
        return 0
    while True:
        row = pending_frame(dets, rows)
        if row is None:
            break
        try:
            openings = scout_frame(a.url, a.model, row["file"], a.timeout, a.slot_dir)
            err = None
        except vlm_slot.Preempted:
            print("facade_scout: yielded to the judge")
            return 0
        except (visual_judge.Unreachable, RuntimeError, OSError) as exc:
            openings, err = [], str(exc)
        record_frame(dets, a.building, row["key"], openings, err)
        print(f"facade_scout: {row['key']} {len(openings)} opening(s)" + (f" ERROR {err}" if err else ""))
    written = finish_building(dets, bdir / "opening_index.json", a.frames, a.walls or None, a.force)
    print(f"facade_scout: {a.building} complete; grid wrote {written or 'nothing'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
