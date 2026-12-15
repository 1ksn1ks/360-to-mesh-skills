#!/usr/bin/env python3
"""visual_judge.py - optional, BLIND, cross-model visual QA judge for artifact_gate.py.

    artifact_gate.py wiki/b01 --visual-judge-url http://127.0.0.1:8084/v1/chat/completions \
                     [--visual-judge-model qa-judge] [--visual-judge-max-fail-ratio 0.34] [--visual-judge-timeout 120]
    python3 visual_judge.py wiki/b01 --url http://127.0.0.1:8084/v1/chat/completions      # the judge alone

Pattern (why it is built like this)
  * cross-model: run the judge on a DIFFERENT model family than the builder, so it does not share the builder's
    blind spots (any OpenAI-compatible /v1/chat/completions server: llama.cpp, vLLM, Ollama, LM Studio, a cloud API);
  * harness-owned evidence: judge_evidence.py selects the N best-aligned fit frames and renders the sheets into
    gate_judge/. Files the agent put in qa/ (or moved to qa_dropped/, history/, archive/, hist_*) are not judged;
  * blind: the judge sees ONLY those gate-owned sheets (photo | model | blend). HANDOFF.md, verdicts, notes and any
    other builder text are never sent, so a builder's explanation cannot talk the judge into a PASS;
  * one image per request: several images in one call make vision models mix them up or collapse;
  * temperature 0 and a fixed seed (OpenAI Chat Completions `seed`; a server that rejects the field is retried once
    without it) so the same sheet is not a coin flip;
  * describe first: the reply must state the photo's and the model's roof and wall colours and an alignment note
    BEFORE colors_match / aligned / verdict, and the prompt spells out that a grey, blue or beige model roof against
    red, orange or brown photo tiles is a colour mismatch.
A frame FAILs when the sheet fails judge_evidence.sheet_problem (flat colour, mostly black, speck, camera inside
the mesh), or the verdict is FAIL, or colors_match / aligned is false (or the reply is not the JSON asked for).
Fewer than --min-judge-frames (3) aligned frames fails the gate before any request. The gate fails when failing
frames / all frames >= --visual-judge-max-fail-ratio (0.34, so 3/7 fails does not pass); every failing frame is
printed with its reason, plus a deterministic colour check: mean RGB and R-B (warm/cool) of the MIDDLE model
panel's non-background pixels against the same pixels of the LEFT photo panel (needs Pillow; a debugging aid, it
never decides on its own).
An unreachable endpoint, or one whose model is not loaded (HTTP 404, 502, 503, 504), is an infra_error
(docs/research/model-load-infra-error.md): the gate cannot pass, prints a clear message, and the factory keeps
the building's status and retries next run instead of sending it to repair.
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

MAX_SIDE = 1600             # sheets are downscaled to this long side before sending (Pillow only)
DEFAULT_FAIL_RATIO = 0.34  # 1/3 still passes; 3/7 (0.43) does not. The old 0.5 let 3/7 through.
DEFAULT_SEED = 0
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


# ----------------------------------------------------------------------------- deterministic colour check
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


class ModelUnavailable(Unreachable):
    """The endpoint answered, but its model is not loaded or not served (llama.cpp: 503 "Loading model";
    an OpenAI-compatible server: 404 for a model it does not serve; a proxy: 502/504). Infrastructure, not a
    verdict (docs/research/model-load-infra-error.md)."""


MODEL_UNAVAILABLE_HTTP = (404, 502, 503, 504)


def http_failure(code, body):
    """the exception for a non-2xx judge answer: ModelUnavailable for the codes above, else RuntimeError."""
    text = (body or b"")[:200]
    msg = f"HTTP {code} from the judge: {text.decode('utf-8', errors='replace') if isinstance(text, (bytes, bytearray)) else text}"
    return ModelUnavailable(msg) if int(code) in MODEL_UNAVAILABLE_HTTP else RuntimeError(msg)


def image_data_url(path):
    path = Path(path)
    raw = path.read_bytes()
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


def _content(data):
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise RuntimeError(f"no choices[0].message.content in the reply: {str(data)[:200]}")
    if isinstance(content, list):                            # some servers return content parts
        content = "".join(c.get("text", "") for c in content if isinstance(c, dict))
    return content or ""


def _ask_slotted(url, body, headers, timeout, seed, _retry_seed, slot_dir, priority, model, path):
    """Same reply parsing as ask(), but the HTTP call holds the shared slot and yields to a judge."""
    import vlm_slot
    try:
        raw = vlm_slot.post(slot_dir, priority, url, json.dumps(body).encode("utf-8"), headers, timeout)
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except vlm_slot.Preempted:
        raise
    except vlm_slot.HttpStatus as exc:
        if _retry_seed and seed is not None and exc.code in (400, 422) and b"seed" in exc.body.lower():
            body = dict(body)
            body.pop("seed", None)
            return _ask_slotted(url, body, headers, timeout, None, False, slot_dir, priority, model, path)
        raise http_failure(exc.code, exc.body)
    except vlm_slot.Gone as exc:
        raise Unreachable(str(exc))
    except TimeoutError:
        raise RuntimeError(f"no answer within {timeout} s")
    except ValueError as exc:
        raise RuntimeError(f"judge reply is not JSON ({exc})")
    return _content(data)


MODES = ("off", "advisory", "block")
NOTE_FILE = "JUDGE_NOTE.md"


def load_prompt(path):
    """replace the judge's system text and prompt from a file: JSON {"system": ..., "prompt": ...} (either key may
    be left out) or plain text (= the prompt). The reply must still be the JSON object frame_verdict reads."""
    global SYSTEM, PROMPT
    if not path:
        return
    text = Path(path).read_text(encoding="utf-8")
    try:
        obj = json.loads(text)
    except ValueError:
        obj = None
    if isinstance(obj, dict):
        SYSTEM = obj.get("system") or SYSTEM
        PROMPT = obj.get("prompt") or PROMPT
    elif text.strip():
        PROMPT = text


def write_note(bdir, res):
    """advisory mode: a short note next to HANDOFF.md. Never FAILURE.md, the queue or the locks."""
    lines = [f"# Visual judge (advisory, does not fail the gate) - {res.get('fails', 0)}/{res.get('total', 0)} "
             f"frame(s) flagged, model {res.get('model')}", ""]
    if res.get("error"):
        lines.append(f"- judge error: {res['error']}")
    for f in res.get("frames") or []:
        if not f.get("ok"):
            lines.append(f"- {f.get('frame')}: {f.get('reason')}")
    if len(lines) == 2:
        lines.append("- no frame flagged")
    Path(bdir, NOTE_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")


def ask(url, model, path, timeout, seed=DEFAULT_SEED, _retry_seed=True, slot_dir="", priority=0):
    """one sheet -> the model's reply text. Raises Unreachable (no server) or RuntimeError (bad answer).

    temperature is 0. `seed` is the OpenAI Chat Completions seed (also accepted by vLLM); a 400/422 that
    mentions the field is retried once without it, so an endpoint that has no seed still answers.
    slot_dir / priority only schedule the request against other users of the same endpoint (0 = the gate).
    With no slot_dir the HTTP call is unchanged.
    """
    body = {"model": model, "temperature": 0, "max_tokens": 600,
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": [{"type": "text", "text": PROMPT},
                                                      {"type": "image_url", "image_url": {"url": image_data_url(path)}}]}]}
    if seed is not None:
        body["seed"] = seed
    headers = {"Content-Type": "application/json"}
    key = os.environ.get("VISUAL_JUDGE_API_KEY")
    if key:
        headers["Authorization"] = "Bearer " + key
    if slot_dir:
        return _ask_slotted(url, body, headers, timeout, seed, _retry_seed, slot_dir, priority, model, path)
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read()
        if _retry_seed and seed is not None and exc.code in (400, 422) and b"seed" in detail.lower():
            return ask(url, model, path, timeout, seed=None, _retry_seed=False)
        raise http_failure(exc.code, detail)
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
    return _content(data)


def complete(url, model, path, system, prompt, timeout, slot_dir="", priority=1, max_tokens=800, seed=DEFAULT_SEED):
    """One original image, a different prompt, the same endpoint and the same slot. Used by the scout,
    the photo tagger and the walk-around re-audit. The gate's ask() does not call this."""
    body = {"model": model, "temperature": 0, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": [{"type": "text", "text": prompt},
                                                      {"type": "image_url", "image_url": {"url": image_data_url(path)}}]}]}
    if seed is not None:
        body["seed"] = seed
    headers = {"Content-Type": "application/json"}
    key = os.environ.get("VISUAL_JUDGE_API_KEY")
    if key:
        headers["Authorization"] = "Bearer " + key
    if slot_dir:
        return _ask_slotted(url, body, headers, timeout, seed, True, slot_dir, priority, model, path)
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read()
        if seed is not None and exc.code in (400, 422) and b"seed" in detail.lower():
            return complete(url, model, path, system, prompt, timeout, slot_dir="", priority=priority,
                            max_tokens=max_tokens, seed=None)
        raise http_failure(exc.code, detail)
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
    return _content(data)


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


NON_VERDICT_REASONS = ("judge error", "judge reply is not", "no pass/fail verdict")


def reply_kind(ok, reason):
    """'verdict' when the judge answered PASS/FAIL, 'error' when the call or the reply was broken.

    The gate fails both. Only a re-audit tells them apart: an error there must not demote a DONE building.
    """
    if ok:
        return "verdict"
    return "error" if str(reason or "").strip().lower().startswith(NON_VERDICT_REASONS) else "verdict"


# ----------------------------------------------------------------------------- building
def _finish(res, max_fail_ratio, model):
    res["fails"] = sum(1 for f in res["frames"] if not f["ok"])
    res["total"] = len(res["frames"])
    res["ratio"] = round(res["fails"] / res["total"], 3) if res["total"] else 1.0
    res["ok"] = res["error"] is None and res["total"] > 0 and res["ratio"] < max_fail_ratio
    bad = "; ".join(f"{f['frame']}: {f['reason']}" for f in res["frames"] if not f["ok"])
    if res.get("error") and not res["frames"]:
        res["summary"] = res["error"] if str(res["error"]).startswith("visual judge") else f"visual judge: {res['error']}"
    else:
        res["summary"] = (f"visual judge ({model}): {res['fails']}/{res['total']} sbs frame(s) FAIL "
                          f"({'>=' if not res['ok'] else '<'} {max_fail_ratio:g})" + (f": {bad}" if bad else ""))
    return res


def judge_sheets(url, sheets, model="qa-judge", max_fail_ratio=DEFAULT_FAIL_RATIO, timeout=120,
                 seed=DEFAULT_SEED, min_frames=3, log=None, slot_dir="", priority=0):
    """Judge gate-owned sheets only. `sheets` is judge_evidence.build_evidence()["sheets"].

    A sheet that fails the sanity check counts as FAIL and is not sent. qa/ is not read.
    """
    res = {"url": url, "model": model, "max_fail_ratio": max_fail_ratio, "seed": seed, "frames": [],
           "fails": 0, "total": len(sheets or []), "ratio": 0.0, "error": None}
    if len(sheets or []) < int(min_frames):
        res.update(ok=False, error=f"{len(sheets or [])} judged frame(s), need >= {int(min_frames)}",
                   summary=f"visual judge: {len(sheets or [])} judged frame(s), need >= {int(min_frames)}")
        return res
    import judge_evidence
    for sheet in sheets:
        rel = sheet["frame"]
        sane, why = judge_evidence.verify_sheet(sheet)
        if not sane:
            res["frames"].append({"frame": rel, "ok": False, "reason": why, "delta": None, "kind": "sanity"})
            if log:
                log(f"  judge {rel}: FAIL {why}")
            continue
        try:
            ok, why = frame_verdict(parse_reply(ask(url, model, sheet["path"], timeout, seed,
                                                          slot_dir=slot_dir, priority=priority)))
        except Unreachable as exc:
            res["fails"] = sum(1 for f in res["frames"] if not f["ok"])
            res["total"] = len(sheets)
            res.update(ok=False, error=f"unreachable: {exc}", infra_error=f"visual judge model not available at {url} ({exc})",
                       summary=f"visual judge unreachable at {url} ({exc}): start the judge server, fix "
                               f"--visual-judge-url, or leave the flag out to skip the visual judge")
            return res
        except RuntimeError as exc:
            ok, why = False, f"judge error: {exc}"
        d = None if ok else colour_delta(sheet["path"])
        res["frames"].append({"frame": rel, "ok": ok, "reason": why, "delta": d, "kind": reply_kind(ok, why)})
        if log:
            log(f"  judge {rel}: {'PASS' if ok else 'FAIL ' + why}")
    return _finish(res, max_fail_ratio, model)


def judge_building(bdir, url, model="qa-judge", max_fail_ratio=DEFAULT_FAIL_RATIO, timeout=120, log=None,
                   blender=None, n=None, min_frames=3, seed=DEFAULT_SEED, collection=None,
                   slot_dir="", priority=0, **sanity):
    """Build gate-owned sheets, then judge them. qa/sbs_* is not the judged set."""
    import judge_evidence
    ev = judge_evidence.build_evidence(bdir, n=n, min_frames=min_frames, blender=blender,
                                       collection=collection, **sanity)
    if not ev["ok"]:
        res = {"url": url, "model": model, "max_fail_ratio": max_fail_ratio, "seed": seed, "frames": [],
               "fails": 0, "total": 0, "ratio": 1.0, "error": ev["error"], "ok": False,
               "summary": f"visual judge: {ev['error']}", "evidence": ev.get("manifest")}
        return res
    res = judge_sheets(url, ev["sheets"], model, max_fail_ratio, timeout, seed, min_frames, log,
                       slot_dir=slot_dir, priority=priority)
    res["evidence"] = ev.get("manifest")
    return res


def apply_to_report(rep, bdir, url, model="qa-judge", max_fail_ratio=DEFAULT_FAIL_RATIO, timeout=120,
                    blender=None, n=None, min_frames=3, seed=DEFAULT_SEED, collection=None,
                    slot_dir="", priority=0, mode="block", **sanity):
    """run the judge and fold it into an artifact_gate report (in place).
    mode block: a FAIL adds one 'missing' line with every failing frame's reason; failing frames below the ratio
    become a warning. mode advisory: the result is recorded (rep['visual_judge'], mode 'advisory', listed in
    rep['advisory_checks']) and JUDGE_NOTE.md is written next to HANDOFF.md; ok, missing, FAILURE.md, the queue and
    the locks are untouched. mode off: nothing runs.
    slot_dir puts the request on the shared endpoint queue at `priority` (0 = ahead of scout / photo / reaudit)."""
    if mode not in MODES:
        raise ValueError(f"visual judge mode {mode!r} not in {MODES}")
    if mode == "off":
        return rep
    res = judge_building(bdir, url, model, max_fail_ratio, timeout, blender=blender, n=n,
                         min_frames=min_frames, seed=seed, collection=collection,
                         slot_dir=slot_dir, priority=priority, **sanity)
    res["mode"] = mode
    rep["visual_judge"] = res
    if res.get("evidence"):
        rep["judge_evidence"] = res["evidence"]
    if mode == "advisory":
        rep.setdefault("advisory_checks", []).append("visual_judge")
        rep.setdefault("checks", {})["visual_judge"] = None
        if res["fails"] or res.get("error"):
            rep.setdefault("warnings", []).append("advisory " + res["summary"] + f" (see {NOTE_FILE})")
        try:
            write_note(bdir, res)
        except OSError:
            pass
        return rep
    if res.get("infra_error"):
        # the judge model did not load: no verdict on the building; the gate cannot pass, the status stays
        rep["ok"] = False
        rep.setdefault("checks", {})["visual_judge"] = None
        rep.setdefault("infra_errors", []).append(res["infra_error"])
        rep.setdefault("missing", []).append("infra_error: " + res["summary"])
        return rep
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
            if f.get("delta"):
                out.append(f"      {delta_text(f['delta'])}")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Blind VLM judge of the gate-owned side-by-side sheets (one per request).")
    ap.add_argument("building_dir")
    ap.add_argument("--url", required=True, help="OpenAI-compatible /v1/chat/completions URL")
    ap.add_argument("--model", default="qa-judge")
    ap.add_argument("--max-fail-ratio", type=float, default=DEFAULT_FAIL_RATIO)
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--judge-frames", type=int, default=4, help="how many best-aligned frames to judge")
    ap.add_argument("--min-judge-frames", type=int, default=3)
    ap.add_argument("--blender", default=os.environ.get("BLENDER") or "blender")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = judge_building(a.building_dir, a.url, a.model, a.max_fail_ratio, a.timeout,
                         blender=a.blender, n=a.judge_frames, min_frames=a.min_judge_frames, seed=a.seed)
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        print("\n".join(report_lines(res)))
        print(res["summary"])
        print("result:", "PASS" if res["ok"] else "FAIL")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
