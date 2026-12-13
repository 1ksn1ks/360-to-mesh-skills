#!/usr/bin/env python3
"""classify_scene.py - tag each original frame interior / exterior / mixed.

    classify_scene.py --scene <scene_dir>
    classify_scene.py --frames raw/frames.json --out wiki/frame_scene.json
    classify_scene.py --images raw/frames --out wiki/frame_scene.json --backend vlm --vlm-url URL

Writes wiki/frame_scene.json (a frames.json superset: the same records plus scene_type, confidence,
label, needs_review, guess, method, reason). raw/ is never written. With --queue (default
<scene>/wiki/index.md when --scene is set) and a photo_index, each building's scene_type cell is set
from the frames that show it.

Backends
  vlm    OpenAI-compatible POST {url}  (the same /v1/chat/completions shape as visual_judge.py).
         One image per request. Env SCENE_CLASSIFY_API_KEY is sent as a Bearer token and never printed.
         An unreachable endpoint is an error: this mode does not silently switch to cues.
  clip   OpenCLIP zero-shot (open_clip.create_model_and_transforms, the README snippet). Optional.
         Not used by CI. Downloads weights on first use. 'siglip' in the model name uses the sigmoid
         scores from the SigLIP model card; other models use the README's softmax.
  cues   Default local fallback. Sky-blue band vs bright neutral ceiling vs a sky opening under a
         ceiling. Strong cues only; anything else is mixed/needs-review. This is not Places365 and
         not CLIP.
  auto   --vlm-url -> vlm; else cues. Clip runs only when you ask for --backend clip.

A frame whose confidence is below --min-confidence (0.70), or whose label is not one of the three,
is stored as scene_type mixed, label mixed/needs-review. The model's preference is kept on `guess`.
The cue backend never routes interior by itself (an overcast sky looks like a white ceiling): it
abstains with guess interior. Each frame also gets sharpness, luma and quality flags (blurry relative
to the batch median, dark below a mean luma). Flags do not change the label.
numpy + Pillow. Exit 0 ok, 1 endpoint/classification error, 2 usage.
"""
import argparse
import base64
import io
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scene_route  # noqa: E402

MIN_CONFIDENCE = 0.70
CUE_INTERIOR_CAP = 0.65   # cues alone never route a frame interior (overcast sky looks like a ceiling)
CANON = {
    "interior": "interior", "indoor": "interior", "inside": "interior",
    "exterior": "exterior", "outdoor": "exterior", "outside": "exterior",
    "mixed": "mixed", "doorway": "mixed", "threshold": "mixed",
}
CLIP_PROMPTS = (
    ("interior", "a photograph taken inside a room"),
    ("exterior", "a photograph of a building exterior outdoors"),
    ("mixed", "a photograph of a doorway between indoors and outdoors"),
)
VLM_SYSTEM = ("You classify ONE photograph. interior = inside a room. exterior = outdoors, a building "
              "seen from outside. mixed = a doorway, open gate or window where both inside and outside "
              "are clearly visible. You know nothing else about the scene.")
VLM_PROMPT = """Reply with ONLY this JSON object and nothing else:
{"scene_type": "interior", "confidence": 0.0, "reason": "..."}
scene_type is interior, exterior or mixed. confidence is how sure you are, from 0 to 1.
If the frame is blurry, dark, occluded or you cannot tell, set confidence below 0.5 and scene_type to mixed.
Do not guess a confident label."""


class Unreachable(Exception):
    pass


def canon(value):
    v = str(value or "").strip().lower()
    return CANON.get(v)


def decide(scene_type, confidence, min_confidence, reason, method, guess=None):
    """Apply the abstain rule. Low confidence or an unknown label -> mixed/needs-review."""
    kind = canon(scene_type)
    try:
        conf = float(confidence)
    except (TypeError, ValueError):
        conf = 0.0
    if conf > 1.0 and conf <= 100.0:
        conf = conf / 100.0
    conf = 0.0 if conf < 0.0 else (1.0 if conf > 1.0 else conf)
    guess = kind if guess is None else guess
    if kind is None or conf < min_confidence:
        why = reason if kind is None else "confidence %.2f is below %.2f (%s)" % (conf, min_confidence, reason)
        return {"scene_type": "mixed", "confidence": round(conf, 4), "label": "mixed/needs-review",
                "needs_review": True, "method": method, "reason": why, "guess": guess}
    return {"scene_type": kind, "confidence": round(conf, 4), "label": kind, "needs_review": False,
            "method": method, "reason": reason, "guess": kind if guess is None else guess}


def decide_from_scores(names, probs, min_confidence, margin=0.12, method="clip"):
    """names aligned with probs. Top score wins; a small gap abstains."""
    pairs = sorted(zip(names, [float(p) for p in probs]), key=lambda t: -t[1])
    top, second = pairs[0][1], pairs[1][1] if len(pairs) > 1 else 0.0
    gap = top - second
    conf = top if gap >= margin else gap
    reason = "top %s %.3f, next %.3f (gap %.3f)" % (pairs[0][0], top, second, gap)
    return decide(pairs[0][0], conf, min_confidence, reason, method, guess=pairs[0][0])


def cue_scores(image):
    """Sky fraction, ceiling fraction, sky below the top band, ceiling-minus-floor luminance."""
    im = image.convert("RGB")
    w, h = im.size
    if w < 8 or h < 8:
        return None
    px = np.frombuffer(im.tobytes(), np.uint8).reshape(h, w, 3).astype(np.int16)
    r, g, b = px[:, :, 0], px[:, :, 1], px[:, :, 2]
    lum = (r.astype(np.int32) + g + b) / 3.0
    sat = px.max(axis=2) - px.min(axis=2)
    sky = (b > r + 25) & (b > g + 8) & (b > 140)
    bright = (sat < 30) & (lum > 175) & ~sky
    top_n = max(1, int(round(h * 0.35)))
    ceil_n = max(1, int(round(h * 0.22)))
    bot = slice(int(h * 0.75), h)
    return {
        "sky_top": float(sky[:top_n].mean()),
        "ceil_top": float(bright[:ceil_n].mean()),
        "sky_all": float(sky.mean()),
        "sky_lower": float(sky[int(h * 0.28):].mean()) if h > 4 else 0.0,
        "floor_drop": float(lum[:ceil_n].mean() - lum[bot].mean()) if bot.start < h else 0.0,
    }


def classify_cues(image, min_confidence):
    """Strong sky -> exterior. Ceiling and floor, almost no sky -> interior.
    Ceiling plus a sky opening -> mixed. Otherwise abstain."""
    s = cue_scores(image)
    if not s:
        return decide(None, 0.0, min_confidence, "image too small", "local-cues")
    sky_top, ceil_top = s["sky_top"], s["ceil_top"]
    if sky_top >= 0.45 and ceil_top < 0.15:
        conf = min(0.97, 0.62 + 0.35 * sky_top)
        return decide("exterior", conf, min_confidence,
                      "sky covers %.0f%% of the top band" % (100 * sky_top), "local-cues")
    if ceil_top >= 0.35 and s["sky_lower"] >= 0.02 and s["sky_all"] < 0.45 and s["floor_drop"] > 15:
        conf = min(0.90, 0.72 + s["sky_lower"])
        return decide("mixed", conf, min_confidence,
                      "ceiling plus a sky opening (door or window)", "local-cues")
    if ceil_top >= 0.45 and s["sky_all"] < 0.05 and s["floor_drop"] > 25:
        # A bright neutral top over darker ground is also an overcast sky over a yard. Pixels alone
        # cannot tell the two apart, so this cue never routes interior by itself: it abstains with
        # guess interior. Use --backend vlm (or clip) to confirm. A false interior would drop the
        # GPS exterior path; a review only costs a look.
        return decide("interior", min(CUE_INTERIOR_CAP, min_confidence - 0.01), min_confidence,
                      "bright neutral top over a darker floor: a white ceiling or an overcast sky "
                      "(cues cannot tell; confirm with --backend vlm)", "local-cues", guess="interior")
    return decide(None, 0.35, min_confidence,
                  "cues not decisive (sky_top %.2f, ceil_top %.2f, sky_all %.2f)" % (sky_top, ceil_top, s["sky_all"]),
                  "local-cues")


def frame_quality(image):
    """Sharpness (variance of a 4-neighbour Laplacian on grey, long side <= 512 px) and mean luma 0..255."""
    im = image.convert("L")
    w, h = im.size
    k = max(w, h) / 512.0
    if k > 1:
        im = im.resize((max(8, int(w / k)), max(8, int(h / k))))
    g = np.asarray(im, np.float32)
    if g.shape[0] < 3 or g.shape[1] < 3:
        return {"sharpness": 0.0, "luma": float(g.mean()) if g.size else 0.0}
    lap = 4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    return {"sharpness": round(float(lap.var()), 3), "luma": round(float(g.mean()), 2)}


def flag_quality(records, blur_ratio=0.35, dark_luma=40.0):
    """Blur is judged against this batch's median sharpness (scores only compare within one clip).
    Dark is an absolute mean luma. Flags do not change the label; flagged frames are not evidence for
    colours, grids or overlays."""
    vals = [r["sharpness"] for r in records if isinstance(r.get("sharpness"), (int, float))]
    med = float(np.median(vals)) if vals else 0.0
    for r in records:
        q = []
        if med > 0 and isinstance(r.get("sharpness"), (int, float)) and r["sharpness"] < blur_ratio * med:
            q.append("blurry")
        if isinstance(r.get("luma"), (int, float)) and r["luma"] < dark_luma:
            q.append("dark")
        r["quality"] = q
    return records


def _data_url(image):
    buf = io.BytesIO()
    image.convert("RGB").save(buf, "JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def parse_reply(text):
    import re
    t = re.sub(r"(?s)<think>.*?</think>", "", text or "")
    fence = re.search(r"(?s)```(?:json|JSON)?\s*(\{.*?\})\s*```", t)
    cands = [fence.group(1)] if fence else []
    i, j = t.find("{"), t.rfind("}")
    if i != -1 and j > i:
        cands.append(t[i:j + 1])
    for c in cands:
        try:
            obj = json.loads(c)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def ask_vlm(url, model, image, timeout):
    body = {"model": model, "temperature": 0, "max_tokens": 300,
            "messages": [{"role": "system", "content": VLM_SYSTEM},
                         {"role": "user", "content": [
                             {"type": "text", "text": VLM_PROMPT},
                             {"type": "image_url", "image_url": {"url": _data_url(image)}}]}]}
    headers = {"Content-Type": "application/json"}
    key = os.environ.get("SCENE_CLASSIFY_API_KEY")
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError("HTTP %s from the classifier" % exc.code)
    except urllib.error.URLError as exc:
        raise Unreachable(str(exc.reason))
    except (TimeoutError, OSError) as exc:
        raise Unreachable(str(exc))
    except ValueError as exc:
        raise RuntimeError("classifier reply is not JSON (%s)" % exc)
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("no choices[0].message.content in the reply")
    if isinstance(content, list):
        content = "".join(c.get("text", "") for c in content if isinstance(c, dict))
    return content or ""


def classify_vlm(image, url, model, timeout, min_confidence):
    try:
        reply = ask_vlm(url, model, image, timeout)
    except RuntimeError as exc:
        return decide(None, 0.0, min_confidence, str(exc), "vlm")
    obj = parse_reply(reply)
    if not obj:
        return decide(None, 0.0, min_confidence, "reply was not the JSON object asked for", "vlm")
    return decide(obj.get("scene_type"), obj.get("confidence", 0), min_confidence,
                  str(obj.get("reason") or ""), "vlm")


def classify_clip(image, model_id, pretrained, min_confidence):
    """Zero-shot with OpenCLIP. Raises ImportError if open_clip/torch is not installed."""
    import open_clip
    import torch
    model, _, preprocess = open_clip.create_model_and_transforms(model_id, pretrained=pretrained)
    model.eval()
    tokenizer = open_clip.get_tokenizer(model_id)
    names = [n for n, _ in CLIP_PROMPTS]
    text = tokenizer([p for _, p in CLIP_PROMPTS])
    batch = preprocess(image.convert("RGB")).unsqueeze(0)
    with torch.no_grad():
        image_features = model.encode_image(batch)
        text_features = model.encode_text(text)
        image_features = image_features / image_features.norm(dim=-1, keepdim=True)
        text_features = text_features / text_features.norm(dim=-1, keepdim=True)
        if "siglip" in model_id.lower():
            # SigLIP model card: independent sigmoid scores, not a softmax (Apache-2.0 weights).
            logits = image_features @ text_features.T * model.logit_scale.exp() + model.logit_bias
            probs = torch.sigmoid(logits)[0].tolist()
        else:
            # open_clip README usage: softmax over the scaled similarities.
            probs = (100.0 * image_features @ text_features.T).softmax(dim=-1)[0].tolist()
    return decide_from_scores(names, probs, min_confidence, method="clip")


def _under_raw(path):
    p = Path(path)
    return "raw" in p.parts or "raw" in p.resolve().parts


def load_frames_doc(path):
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    base = os.path.dirname(os.path.abspath(path))
    frames = []
    for fr in data.get("frames") or []:
        rec = dict(fr)
        rel = fr.get("file") or fr.get("file_path") or ""
        rec["_abs"] = rel if os.path.isabs(rel) else os.path.normpath(os.path.join(base, rel)) if rel else ""
        rec["_base"] = os.path.basename(rel) or (rec.get("name", "") + ".jpg")
        frames.append(rec)
    return frames


def load_dir_images(directory):
    exts = (".jpg", ".jpeg", ".png", ".webp")
    frames = []
    for p in sorted(Path(directory).iterdir()):
        if p.suffix.lower() in exts and p.is_file():
            frames.append({"name": p.stem, "file": p.name, "_abs": str(p), "_base": p.name})
    return frames


def open_frame(rec):
    if Image is None:
        raise RuntimeError("Pillow is required (pip install -r requirements.txt)")
    path = rec.get("_abs") or ""
    if not path or not os.path.isfile(path):
        return None
    with Image.open(path) as im:
        return im.convert("RGB")


def classify_frame(rec, backend, min_confidence, vlm_url, vlm_model, timeout, clip_model, clip_pretrained):
    image = open_frame(rec)
    if image is None:
        out = decide(None, 0.0, min_confidence, "image file missing", backend)
    elif backend == "vlm":
        out = classify_vlm(image, vlm_url, vlm_model, timeout, min_confidence)
    elif backend == "clip":
        out = classify_clip(image, clip_model, clip_pretrained, min_confidence)
    else:
        out = classify_cues(image, min_confidence)
    keep = {k: rec[k] for k in rec if not k.startswith("_")}
    keep.update(out)
    if image is not None:
        keep.update(frame_quality(image))
    if "name" not in keep:
        keep["name"] = os.path.splitext(rec.get("_base") or "frame")[0]
    if "file" not in keep:
        keep["file"] = rec.get("_base") or ""
    return keep


def buildings_from_index(photo_index, by_base):
    """{building_id: [frame records]} using photo_index part prefixes ('b01/roof')."""
    found = {}
    for key, parts in (photo_index or {}).items():
        if not isinstance(parts, dict):
            continue
        rec = by_base.get(os.path.basename(key))
        if rec is None:
            continue
        ids = set()
        for part in parts:
            if not isinstance(part, str) or part.startswith("_"):
                continue
            ids.add(part.split("/", 1)[0] if "/" in part else part)
        for bid in ids:
            found.setdefault(bid, [])
            if rec not in found[bid]:
                found[bid].append(rec)
    return found


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scene", help="scene directory (raw/ + wiki/). Sets the default input and output paths")
    ap.add_argument("--frames", help="frames.json (camera index). Ignored when --images is set")
    ap.add_argument("--images", help="directory of original frames, used instead of --frames")
    ap.add_argument("--photo-index", help="photo_index.json, to assign frames to buildings")
    ap.add_argument("--queue", help="wiki/index.md to update. Default: <scene>/wiki/index.md")
    ap.add_argument("--out", help="output frame_scene.json. Default: <scene>/wiki/frame_scene.json")
    ap.add_argument("--backend", choices=("auto", "vlm", "clip", "cues"), default="auto")
    ap.add_argument("--vlm-url", default="", help="OpenAI-compatible /v1/chat/completions URL")
    ap.add_argument("--vlm-model", default="scene-classifier")
    ap.add_argument("--clip-model", default="ViT-B-32")
    ap.add_argument("--clip-pretrained", default="laion2b_s34b_b79k")
    ap.add_argument("--min-confidence", type=float, default=MIN_CONFIDENCE)
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--no-queue", action="store_true", help="do not edit the queue")
    ap.add_argument("--blur-ratio", type=float, default=0.35,
                    help="flag a frame blurry below this fraction of the batch median sharpness")
    ap.add_argument("--dark-luma", type=float, default=40.0, help="flag a frame dark below this mean luma (0-255)")
    a = ap.parse_args(argv)

    scene = Path(a.scene).expanduser() if a.scene else None
    frames_path = a.frames or (str(scene / "raw" / "frames.json") if scene else None)
    images = a.images
    photo_path = a.photo_index or (str(scene / "raw" / "photo_index.json") if scene else None)
    out = a.out or (str(scene / "wiki" / "frame_scene.json") if scene else None)
    queue = None if a.no_queue else (a.queue or (str(scene / "wiki" / "index.md") if scene else None))
    if not out:
        print("classify_scene: give --scene or --out", file=sys.stderr)
        return 2
    if _under_raw(out) or (queue and _under_raw(queue)):
        print("classify_scene: refusing to write under raw/ (immutable). Write wiki/frame_scene.json", file=sys.stderr)
        return 2
    backend = a.backend
    if backend == "auto":
        backend = "vlm" if a.vlm_url else "cues"
    if backend == "vlm" and not a.vlm_url:
        print("classify_scene: --backend vlm needs --vlm-url", file=sys.stderr)
        return 2
    if backend == "cues":
        print("classify_scene: backend=cues (no --vlm-url; clip only if you pass --backend clip). "
              "Frames without a strong sky or ceiling cue become mixed/needs-review.", file=sys.stderr)
    if images:
        frames = load_dir_images(images)
    elif frames_path and os.path.isfile(frames_path):
        frames = load_frames_doc(frames_path)
    else:
        print("classify_scene: no frames. Give --frames, --images or --scene with raw/frames.json", file=sys.stderr)
        return 2
    if not frames:
        print("classify_scene: no images found", file=sys.stderr)
        return 2

    done = []
    try:
        for rec in frames:
            done.append(classify_frame(rec, backend, a.min_confidence, a.vlm_url, a.vlm_model, a.timeout,
                                       a.clip_model, a.clip_pretrained))
    except ImportError as exc:
        print("classify_scene: --backend clip needs open_clip and torch (pip install open_clip_torch). %s" % exc,
              file=sys.stderr)
        return 2
    except Unreachable as exc:
        print("classify_scene: VLM endpoint unreachable (%s). Not falling back to cues." % exc, file=sys.stderr)
        return 1

    flag_quality(done, a.blur_ratio, a.dark_luma)
    by_base = {}
    for rec in done:
        by_base[os.path.basename(rec.get("file") or "")] = rec
        by_base.setdefault(rec.get("name", ""), rec)
    photo = {}
    if photo_path and os.path.isfile(photo_path):
        with open(photo_path, "r", encoding="utf-8") as fh:
            photo = json.load(fh)
    grouped = buildings_from_index(photo, by_base)
    buildings = {bid: scene_route.aggregate(recs) for bid, recs in sorted(grouped.items())}

    payload = {"min_confidence": a.min_confidence, "method": backend,
               "note": "Derived from the original frames. raw/ is unchanged. Low confidence is mixed/needs-review.",
               "frames": done, "buildings": buildings}
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    n_review = sum(1 for r in done if r["needs_review"])
    n_blur = sum(1 for r in done if "blurry" in r.get("quality", []))
    n_dark = sum(1 for r in done if "dark" in r.get("quality", []))
    print("classify_scene: %d frames, %d mixed/needs-review, %d blurry, %d dark, backend %s -> %s"
          % (len(done), n_review, n_blur, n_dark, backend, out_path))
    for bid, info in buildings.items():
        print("  %s -> %s (%s)" % (bid, info["label"], info["reason"]))

    if queue and os.path.isfile(queue) and buildings:
        missing = scene_route.update_queue(queue, {bid: info["label"] for bid, info in buildings.items()})
        if missing:
            print("classify_scene: no queue row for %s" % ", ".join(missing), file=sys.stderr)
    elif queue and not os.path.isfile(queue):
        print("classify_scene: queue not found (%s); frame file written, queue not updated" % queue, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
