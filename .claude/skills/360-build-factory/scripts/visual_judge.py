#!/usr/bin/env python3
"""visual_judge.py - optional, BLIND, cross-model visual QA judge for artifact_gate.py.

    artifact_gate.py wiki/b01 --visual-judge-url http://127.0.0.1:8084/v1/chat/completions \
                     [--visual-judge-model qa-judge] [--visual-judge-max-fail-ratio 0.5] [--visual-judge-timeout 120]
    python3 visual_judge.py wiki/b01 --url http://127.0.0.1:8084/v1/chat/completions      # the judge alone

Pattern (why it is built like this)
  * cross-model: run the judge on a DIFFERENT model family than the builder, so it does not share the builder's
    blind spots (any OpenAI-compatible /v1/chat/completions server: llama.cpp, vLLM, Ollama, LM Studio, a cloud API);
  * blind: the judge sees ONLY the qa/sbs_*.jpg overlays (photo | model | blend). HANDOFF.md, verdicts, notes and any
    other builder text are never sent, so a builder's explanation cannot talk the judge into a PASS;
  * one image per request: several images in one call make vision models mix them up or collapse;
  * describe first: the reply must state the photo's and the model's roof and wall colours and an alignment note
    BEFORE colors_match / aligned / verdict, and the prompt spells out that a grey, blue or beige model roof against
    red, orange or brown photo tiles is a colour mismatch.
A frame FAILs when the verdict is FAIL or colors_match / aligned is false (or the reply is not the JSON asked for).
The gate fails when failing frames / all frames >= --visual-judge-max-fail-ratio (0.5); every failing frame is
printed with its reason, e.g. "sbs_00205.jpg: photo roof red != model roof blue", plus a deterministic colour check:
mean RGB and R-B (warm/cool) of the MIDDLE model panel's non-background pixels against the same pixels of the LEFT
photo panel (needs Pillow; a debugging aid, it never decides on its own).
An unreachable endpoint fails the gate with a clear message (the check was asked for and could not run).
Optional env VISUAL_JUDGE_API_KEY is sent as a Bearer token (never printed). Python 3.8+, stdlib (+ Pillow optional).
"""
import argparse
import base64
import io
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path

try:
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None

SBS_EXT = (".jpg", ".jpeg", ".png", ".webp")
MAX_SIDE = 1600             # sheets are downscaled to this long side before sending (Pillow only)
SYSTEM = ("You are a strict, blind visual QA judge for 3D building models. You see ONE image made of three panels "
          "side by side: LEFT = the real photo, MIDDLE = the 3D model rendered from the same camera on a flat "
          "background, RIGHT = a 50% blend of the two. You know nothing else about the model or who built it.")
PROMPT = """Describe first, then judge. Reply with ONLY this JSON object and nothing else:
{"photo_roof_color": "...", "model_roof_color": "...", "photo_wall_color": "...", "model_wall_color": "...",
 "alignment_note": "...", "colors_match": true, "aligned": true, "verdict": "PASS", "reason": "..."}
Rules:
1. Fill the five description fields FIRST, from what you see, in plain colour words (e.g. "red-orange tiles",
   "light grey", "white plaster"); write "not visible" if a part is not in the image.
2. colors_match = false when the model's roof or wall colour family differs from the photo's. A grey, blue or beige
   model roof against red, orange or brown roof tiles in the photo MUST set colors_match to false.
3. aligned = false when the model's outline, roof line, eaves, corners or openings are visibly offset from the
   building in the photo (use the blend panel: doubled edges mean misalignment).
4. verdict = "FAIL" if colors_match or aligned is false, otherwise "PASS". reason = one short sentence.
5. Ignore light, shadow and exposure differences, sky, ground, vegetation and neighbouring buildings."""


# ----------------------------------------------------------------------------- frames + deterministic colour check
def sbs_frames(bdir):
    qa = Path(bdir) / "qa"
    if not qa.is_dir():
        return []
    return sorted((p for p in qa.rglob("*") if p.is_file() and p.name.lower().startswith("sbs")
                   and p.suffix.lower() in SBS_EXT), key=lambda p: str(p).lower())


def colour_delta(path, width=160, tol=24):
    """mean RGB of the middle (model) panel's non-background pixels vs the same pixels in the left (photo) panel.
    Background = the model panel's border colour (median); -> dict or None (no Pillow / empty model panel)."""
    if Image is None:
        return None
    try:
        with Image.open(path) as im:
            im = im.convert("RGB")
            W, H = im.size
            pw = W // 3
            inset = max(2, pw // 50)                         # stay clear of the gaps between panels
            if pw - 2 * inset < 8 or H < 8:
                return None
            h = max(8, int(round(H * width / (pw - 2 * inset))))
            photo = im.crop((inset, 0, pw - inset, H)).resize((width, h))
            model = im.crop((pw + inset, 0, 2 * pw - inset, H)).resize((width, h))
    except Exception:
        return None
    def px(im):                                              # works on every Pillow (getdata is deprecated)
        raw = im.tobytes()
        return list(zip(raw[0::3], raw[1::3], raw[2::3]))
    mp, pp = px(model), px(photo)
    border = [mp[i] for i in range(width)] + [mp[(h - 1) * width + i] for i in range(width)] + \
             [mp[r * width] for r in range(h)] + [mp[r * width + width - 1] for r in range(h)]
    bg = [sorted(c[k] for c in border)[len(border) // 2] for k in range(3)]
    idx = [i for i, c in enumerate(mp) if max(abs(c[k] - bg[k]) for k in range(3)) > tol]
    if len(idx) < 0.01 * len(mp):
        return None
    m = [sum(mp[i][k] for i in idx) / len(idx) for k in range(3)]
    p = [sum(pp[i][k] for i in idx) / len(idx) for k in range(3)]
    return {"photo_rgb": [round(x) for x in p], "model_rgb": [round(x) for x in m],
            "delta_rgb": [round(m[k] - p[k]) for k in range(3)], "rb_photo": round(p[0] - p[2]),
            "rb_model": round(m[0] - m[2]), "rb_delta": round((m[0] - m[2]) - (p[0] - p[2])),
            "mask_pct": round(100.0 * len(idx) / len(mp), 1)}


def delta_text(d):
    if not d:
        return "colour delta: n/a"
    dr, dg, db = d["delta_rgb"]
    return (f"colour delta (model - photo, {d['mask_pct']}% model px): dRGB=({dr:+d},{dg:+d},{db:+d}) "
            f"R-B photo {d['rb_photo']:+d} model {d['rb_model']:+d} (delta {d['rb_delta']:+d})")


# ----------------------------------------------------------------------------- request + reply
class Unreachable(Exception):
    pass


def image_data_url(path):
    raw = Path(path).read_bytes()
    mime = "image/png" if path.suffix.lower() == ".png" else "image/webp" if path.suffix.lower() == ".webp" else "image/jpeg"
    if Image is not None:
        try:
            with Image.open(path) as im:
                if max(im.size) > MAX_SIDE:
                    im = im.convert("RGB")
                    s = MAX_SIDE / max(im.size)
                    im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))))
                    buf = io.BytesIO()
                    im.save(buf, "JPEG", quality=90)
                    raw, mime = buf.getvalue(), "image/jpeg"
        except Exception:
            pass
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def ask(url, model, path, timeout):
    """one sbs image -> the model's reply text. Raises Unreachable (no server) or RuntimeError (bad answer)."""
    body = {"model": model, "temperature": 0, "max_tokens": 600,
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": [{"type": "text", "text": PROMPT},
                                                      {"type": "image_url", "image_url": {"url": image_data_url(path)}}]}]}
    headers = {"Content-Type": "application/json"}
    key = os.environ.get("VISUAL_JUDGE_API_KEY")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} from the judge: {exc.read()[:200].decode('utf-8', errors='replace')}")
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (socket.timeout, TimeoutError)):
            raise RuntimeError(f"no answer within {timeout} s")
        raise Unreachable(str(exc.reason))
    except (socket.timeout, TimeoutError):
        raise RuntimeError(f"no answer within {timeout} s")
    except (ConnectionError, OSError) as exc:
        raise Unreachable(str(exc))
    except ValueError as exc:
        raise RuntimeError(f"judge reply is not JSON ({exc})")
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise RuntimeError(f"no choices[0].message.content in the reply: {str(data)[:200]}")
    if isinstance(content, list):                            # some servers return content parts
        content = "".join(c.get("text", "") for c in content if isinstance(c, dict))
    return content or ""


def parse_reply(text):
    """the JSON object in a reply: tolerates markdown fences, <think> blocks and prose around it. -> dict or None."""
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


def _false(v):
    return v is False or (isinstance(v, str) and v.strip().lower() in ("false", "no", "0"))


def frame_verdict(obj):
    """-> (ok, reason) from the parsed reply; the booleans win over a contradicting verdict."""
    if obj is None:
        return False, "judge reply is not the JSON object asked for"
    verdict = str(obj.get("verdict", "")).strip().upper()
    bad_col, bad_al = _false(obj.get("colors_match")), _false(obj.get("aligned"))
    reasons = []
    if bad_col:
        for part in ("roof", "wall"):
            ph, mo = str(obj.get(f"photo_{part}_color", "?")).strip(), str(obj.get(f"model_{part}_color", "?")).strip()
            if ph.lower() != mo.lower():
                reasons.append(f"photo {part} {ph} != model {part} {mo}")
        if not reasons:
            reasons.append("colours do not match")
    if bad_al:
        reasons.append(f"misaligned: {str(obj.get('alignment_note', '')).strip() or 'model offset from the photo'}")
    if verdict not in ("PASS", "FAIL") and not reasons:
        return False, f"no PASS/FAIL verdict in the reply ({str(obj)[:120]})"
    if verdict == "FAIL" and not reasons:
        reasons.append(str(obj.get("reason", "")).strip() or "judge verdict FAIL")
    return not reasons, "; ".join(reasons)


# ----------------------------------------------------------------------------- building
def judge_building(bdir, url, model="qa-judge", max_fail_ratio=0.5, timeout=120, log=None):
    """-> {"ok", "frames": [{frame, ok, reason, delta}], "fails", "total", "ratio", "error", "summary"}."""
    frames = sbs_frames(bdir)
    res = {"url": url, "model": model, "max_fail_ratio": max_fail_ratio, "frames": [], "fails": 0,
           "total": len(frames), "ratio": 0.0, "error": None}
    if not frames:
        res.update(ok=False, error="no qa/sbs_*.jpg to judge", summary="visual judge: no qa/sbs_*.jpg overlays to judge")
        return res
    for p in frames:
        rel = p.relative_to(Path(bdir) / "qa").as_posix()
        try:
            ok, why = frame_verdict(parse_reply(ask(url, model, p, timeout)))
        except Unreachable as exc:
            res.update(ok=False, error=f"unreachable: {exc}",
                       summary=f"visual judge unreachable at {url} ({exc}): start the judge server, fix "
                               f"--visual-judge-url, or leave the flag out to skip the visual judge")
            return res
        except RuntimeError as exc:
            ok, why = False, f"judge error: {exc}"
        d = None if ok else colour_delta(p)
        res["frames"].append({"frame": rel, "ok": ok, "reason": why, "delta": d})
        if log:
            log(f"  judge {rel}: {'PASS' if ok else 'FAIL ' + why}")
    res["fails"] = sum(1 for f in res["frames"] if not f["ok"])
    res["ratio"] = round(res["fails"] / res["total"], 3)
    res["ok"] = res["ratio"] < max_fail_ratio
    bad = "; ".join(f"{f['frame']}: {f['reason']}" for f in res["frames"] if not f["ok"])
    res["summary"] = (f"visual judge ({model}): {res['fails']}/{res['total']} sbs frame(s) FAIL "
                      f"({'>=' if not res['ok'] else '<'} {max_fail_ratio:g})" + (f": {bad}" if bad else ""))
    return res


def apply_to_report(rep, bdir, url, model="qa-judge", max_fail_ratio=0.5, timeout=120):
    """run the judge and fold it into an artifact_gate report (in place): a FAIL adds one 'missing' line with every
    failing frame's reason; failing frames below the ratio become a warning."""
    res = judge_building(bdir, url, model, max_fail_ratio, timeout)
    rep["visual_judge"] = res
    rep.setdefault("checks", {})["visual_judge"] = res["ok"]
    if not res["ok"]:
        rep["ok"] = False
        rep.setdefault("missing", []).append(res["summary"])
    elif res["fails"]:
        rep.setdefault("warnings", []).append(res["summary"])
    return rep


def report_lines(res):
    """printable lines for a judged building (per failing frame: reason + deterministic colour delta)."""
    if not res:
        return []
    head = (f"  [{'x' if res['ok'] else ' '}] visual_judge  {res['fails']}/{res['total']} frame(s) FAIL "
            f"(max ratio {res['max_fail_ratio']:g}, model {res['model']})")
    out = [head]
    if res.get("error"):
        out.append(f"  JUDGE ERROR: {res['error']}")
    for f in res["frames"]:
        if not f["ok"]:
            out.append(f"  JUDGE FAIL {f['frame']}: {f['reason']}")
            out.append(f"      {delta_text(f['delta'])}")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Blind VLM judge of a building's qa/sbs_*.jpg overlays (one per request).")
    ap.add_argument("building_dir")
    ap.add_argument("--url", required=True, help="OpenAI-compatible /v1/chat/completions URL")
    ap.add_argument("--model", default="qa-judge")
    ap.add_argument("--max-fail-ratio", type=float, default=0.5)
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = judge_building(a.building_dir, a.url, a.model, a.max_fail_ratio, a.timeout)
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        print("\n".join(report_lines(res)))
        print(res["summary"])
        print("result:", "PASS" if res["ok"] else "FAIL")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
