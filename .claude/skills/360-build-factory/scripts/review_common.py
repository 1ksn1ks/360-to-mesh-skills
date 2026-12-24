#!/usr/bin/env python3
"""review_common.py - shared pieces of the self-review audits (docs/research/planted-defects-blind-naming.md).

  strip_metadata(src, dst)  copy a PNG or JPEG without text, time or EXIF data: PNG keeps only the chunks needed to
                            show the pixels (IHDR PLTE IDAT IEND tRNS gAMA cHRM sRGB pHYs), JPEG drops APP1-APP15 and
                            COM segments (and an APP0 that is not JFIF). A render can carry the .blend or scene name as
                            text; nothing that names the object leaves the gate.
  ask_image(...)            one image + a prompt to the judge endpoint (visual_judge.complete: temperature 0, fixed
                            seed, one image per request) or to an injected function (tests).
  ask_text(...)             a text-only question to the same endpoint (the synonym step of blind naming).
  load_record / write_record  the JSON records in <object>/qa/, keys sorted, written atomically.
  review_dirs(bdir)         <scene>/work/review/<id>/ (packages for a review session) and <scene>/work/review_keys/<id>/
                            (the keys, outside the object folder the reviewer works in).
Standard library only (the judge call lives in this file).
"""
import hashlib
import json
import os
import secrets
import struct
import sys
import urllib.error
import urllib.request
from pathlib import Path

_STAGED = Path(__file__).resolve().parents[2] / "360-staged-modelling" / "scripts"
if str(_STAGED) not in sys.path:
    sys.path.insert(0, str(_STAGED))
from newest_blend import find as newest_blend  # noqa: E402,F401  (the planted audit reads it from here)

PNG_SIG = b"\x89PNG\r\n\x1a\n"
PNG_KEEP = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"pHYs"}
IMAGE_EXT = (".png", ".jpg", ".jpeg")


class Unreachable(Exception):
    """the judge did not answer (no server, model not loaded): infrastructure, never a verdict."""


# ----------------------------------------------------------------------------- images
def png_chunks(data):
    """[(type, body)] of a PNG datastream. ValueError when it is not one."""
    if not data.startswith(PNG_SIG):
        raise ValueError("not a PNG")
    out, i = [], len(PNG_SIG)
    while i + 8 <= len(data):
        n, = struct.unpack(">I", data[i:i + 4])
        kind = data[i + 4:i + 8]
        body = data[i + 8:i + 8 + n]
        if len(body) != n or i + 12 + n > len(data):
            raise ValueError("truncated PNG chunk")
        out.append((kind, body, data[i + 8 + n:i + 12 + n]))
        i += 12 + n
        if kind == b"IEND":
            break
    return out


def _strip_png(data):
    parts = [PNG_SIG]
    for kind, body, crc in png_chunks(data):
        if kind in PNG_KEEP:
            parts.append(struct.pack(">I", len(body)) + kind + body + crc)
    return b"".join(parts)


def _strip_jpeg(data):
    if not data.startswith(b"\xff\xd8"):
        raise ValueError("not a JPEG")
    out, i = [b"\xff\xd8"], 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            raise ValueError("bad JPEG marker")
        marker = data[i + 1]
        if marker == 0xD9:
            out.append(data[i:i + 2])
            break
        n, = struct.unpack(">H", data[i + 2:i + 4])
        seg = data[i:i + 2 + n]
        if marker == 0xDA:                                   # start of scan: the rest is image data
            out.append(data[i:])
            break
        app = 0xE0 <= marker <= 0xEF
        keep = not (marker == 0xFE or (app and marker != 0xE0) or (marker == 0xE0 and not seg[4:9] == b"JFIF\x00"))
        if keep:
            out.append(seg)
        i += 2 + n
    return b"".join(out)


def strip_metadata(src, dst):
    """copy src to dst without text/time/EXIF data. -> dst. ValueError for another format."""
    data = Path(src).read_bytes()
    if data.startswith(PNG_SIG):
        clean = _strip_png(data)
    elif data.startswith(b"\xff\xd8"):
        clean = _strip_jpeg(data)
    else:
        raise ValueError(f"{src}: only PNG and JPEG images are sent to a reviewer")
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    Path(dst).write_bytes(clean)
    return Path(dst)


def text_chunks(path):
    """the PNG text/time chunk types left in a file (empty for a clean one, or a JPEG)."""
    data = Path(path).read_bytes()
    if not data.startswith(PNG_SIG):
        return []
    return [k.decode("ascii", "replace") for k, _b, _c in png_chunks(data) if k not in PNG_KEEP]


def sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def token():
    """an opaque name: 12 hex characters from the OS random source, unrelated to the part or the run."""
    return secrets.token_hex(6)


# ----------------------------------------------------------------------------- judge calls
def ask_image(path, system, prompt, url="", model="qa-judge", timeout=120, slot_dir="", ask_fn=None, seed=0):
    """one image -> reply text. ask_fn(path, system, prompt) replaces the endpoint (tests)."""
    if ask_fn is not None:
        return ask_fn(str(path), system, prompt)
    if not url:
        raise Unreachable("no judge URL")
    import visual_judge
    try:
        return visual_judge.complete(url, model, str(path), system, prompt, timeout, slot_dir=slot_dir, priority=0,
                                     max_tokens=300, seed=seed)
    except visual_judge.Unreachable as exc:
        raise Unreachable(str(exc))


def ask_text(system, prompt, url="", model="qa-judge", timeout=120, text_fn=None, seed=0):
    """a text-only question -> reply text. text_fn(system, prompt) replaces the endpoint (tests)."""
    if text_fn is not None:
        return text_fn(system, prompt)
    if not url:
        raise Unreachable("no judge URL")
    import visual_judge
    body = {"model": model, "temperature": 0, "max_tokens": 100, "seed": seed,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
    headers = {"Content-Type": "application/json"}
    key = os.environ.get("VISUAL_JUDGE_API_KEY")
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        err = visual_judge.http_failure(exc.code, exc.read())
        if isinstance(err, visual_judge.Unreachable):
            raise Unreachable(str(err))
        raise err
    except (urllib.error.URLError, ConnectionError, OSError) as exc:
        raise Unreachable(str(exc))
    except ValueError as exc:
        raise RuntimeError(f"judge reply is not JSON ({exc})")
    return visual_judge._content(data)


def parse_reply(text):
    import visual_judge
    return visual_judge.parse_reply(text)


# ----------------------------------------------------------------------------- records and folders
def load_record(path, schema):
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and doc.get("schema") == schema else None


def write_record(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def scene_root(bdir):
    return Path(bdir).resolve().parent.parent


def review_dirs(bdir):
    """(package dir, key dir) for an object, both outside its own folder."""
    root, bid = scene_root(bdir), Path(bdir).name
    return root / "work" / "review" / bid, root / "work" / "review_keys" / bid

# --- folded from visual_judge.py
import argparse
import base64
import io
import re
import socket
try:
    from PIL import Image
except Exception:
    Image = None
MAX_SIDE = 1600
DEFAULT_FAIL_RATIO = 0.34
DEFAULT_SEED = 0
SYSTEM = 'You are a strict, blind visual QA judge for 3D building models. You see ONE image made of three panels side by side: LEFT = the real photo, MIDDLE = the 3D model rendered from the same camera on a flat background, RIGHT = a 50% blend of the two. You know nothing else about the model or who built it.'
PROMPT = 'Describe first, then judge. Reply with ONLY this JSON object and nothing else:\n{"photo_roof_color": "...", "model_roof_color": "...", "photo_wall_color": "...", "model_wall_color": "...",\n "alignment_note": "...", "colors_match": true, "aligned": true, "verdict": "PASS", "reason": "..."}\nRules:\n1. Fill the five description fields FIRST, from what you see, in plain colour words (e.g. "red-orange tiles",\n   "light grey", "white plaster"); write "not visible" if a part is not in the image.\n2. colors_match = false when the model\'s roof or wall colour family differs from the photo\'s. A grey, blue or beige\n   model roof against red, orange or brown roof tiles in the photo MUST set colors_match to false.\n3. aligned = false when the model\'s outline, roof line, eaves, corners or openings are visibly offset from the\n   building in the photo (use the blend panel: doubled edges mean misalignment).\n4. verdict = "FAIL" if colors_match or aligned is false, otherwise "PASS". reason = one short sentence.\n5. Ignore light, shadow and exposure differences, sky, ground, vegetation and neighbouring buildings.'

def colour_delta(path, width=160, tol=24):
    """mean RGB of the middle (model) panel's non-background pixels vs the same pixels in the left (photo) panel.
    Background = the model panel's border colour (median); -> dict or None (no Pillow / empty model panel)."""
    if Image is None:
        return None
    try:
        with Image.open(path) as im:
            im = im.convert('RGB')
            W, H = im.size
            pw = W // 3
            inset = max(2, pw // 50)
            if pw - 2 * inset < 8 or H < 8:
                return None
            h = max(8, int(round(H * width / (pw - 2 * inset))))
            photo = im.crop((inset, 0, pw - inset, H)).resize((width, h))
            model = im.crop((pw + inset, 0, 2 * pw - inset, H)).resize((width, h))
    except Exception:
        return None

    def px(im):
        raw = im.tobytes()
        return list(zip(raw[0::3], raw[1::3], raw[2::3]))
    mp, pp = (px(model), px(photo))
    border = [mp[i] for i in range(width)] + [mp[(h - 1) * width + i] for i in range(width)] + [mp[r * width] for r in range(h)] + [mp[r * width + width - 1] for r in range(h)]
    bg = [sorted((c[k] for c in border))[len(border) // 2] for k in range(3)]
    idx = [i for i, c in enumerate(mp) if max((abs(c[k] - bg[k]) for k in range(3))) > tol]
    if len(idx) < 0.01 * len(mp):
        return None
    m = [sum((mp[i][k] for i in idx)) / len(idx) for k in range(3)]
    p = [sum((pp[i][k] for i in idx)) / len(idx) for k in range(3)]
    return {'photo_rgb': [round(x) for x in p], 'model_rgb': [round(x) for x in m], 'delta_rgb': [round(m[k] - p[k]) for k in range(3)], 'rb_photo': round(p[0] - p[2]), 'rb_model': round(m[0] - m[2]), 'rb_delta': round(m[0] - m[2] - (p[0] - p[2])), 'mask_pct': round(100.0 * len(idx) / len(mp), 1)}

def delta_text(d):
    if not d:
        return 'colour delta: n/a'
    dr, dg, db = d['delta_rgb']
    return f"colour delta (model - photo, {d['mask_pct']}% model px): dRGB=({dr:+d},{dg:+d},{db:+d}) R-B photo {d['rb_photo']:+d} model {d['rb_model']:+d} (delta {d['rb_delta']:+d})"

class vj_Unreachable(Exception):
    pass

class ModelUnavailable(vj_Unreachable):
    """The endpoint answered, but its model is not loaded or not served (llama.cpp: 503 "Loading model";
    an OpenAI-compatible server: 404 for a model it does not serve; a proxy: 502/504). Infrastructure, not a
    verdict (docs/research/model-load-infra-error.md)."""
MODEL_UNAVAILABLE_HTTP = (404, 502, 503, 504)

def http_failure(code, body):
    """the exception for a non-2xx judge answer: ModelUnavailable for the codes above, else RuntimeError."""
    text = (body or b'')[:200]
    msg = f"HTTP {code} from the judge: {(text.decode('utf-8', errors='replace') if isinstance(text, (bytes, bytearray)) else text)}"
    return ModelUnavailable(msg) if int(code) in MODEL_UNAVAILABLE_HTTP else RuntimeError(msg)

def image_data_url(path):
    path = Path(path)
    raw = path.read_bytes()
    mime = 'image/png' if path.suffix.lower() == '.png' else 'image/webp' if path.suffix.lower() == '.webp' else 'image/jpeg'
    if Image is not None:
        try:
            with Image.open(path) as im:
                if max(im.size) > MAX_SIDE:
                    im = im.convert('RGB')
                    s = MAX_SIDE / max(im.size)
                    im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))))
                    buf = io.BytesIO()
                    im.save(buf, 'JPEG', quality=90)
                    raw, mime = (buf.getvalue(), 'image/jpeg')
        except Exception:
            pass
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"

def _content(data):
    try:
        content = data['choices'][0]['message']['content']
    except (KeyError, IndexError, TypeError):
        raise RuntimeError(f'no choices[0].message.content in the reply: {str(data)[:200]}')
    if isinstance(content, list):
        content = ''.join((c.get('text', '') for c in content if isinstance(c, dict)))
    return content or ''
MODES = ('off', 'advisory', 'block')
NOTE_FILE = 'JUDGE_NOTE.md'

def load_prompt(path):
    """replace the judge's system text and prompt from a file: JSON {"system": ..., "prompt": ...} (either key may
    be left out) or plain text (= the prompt). The reply must still be the JSON object frame_verdict reads."""
    global SYSTEM, PROMPT
    if not path:
        return
    text = Path(path).read_text(encoding='utf-8')
    try:
        obj = json.loads(text)
    except ValueError:
        obj = None
    if isinstance(obj, dict):
        SYSTEM = obj.get('system') or SYSTEM
        PROMPT = obj.get('prompt') or PROMPT
    elif text.strip():
        PROMPT = text

def write_note(bdir, res):
    """advisory mode: a short note next to HANDOFF.md. Never FAILURE.md, the queue or the locks."""
    lines = [f"# Visual judge (advisory, does not fail the gate) - {res.get('fails', 0)}/{res.get('total', 0)} frame(s) flagged, model {res.get('model')}", '']
    if res.get('error'):
        lines.append(f"- judge error: {res['error']}")
    for f in res.get('frames') or []:
        if not f.get('ok'):
            lines.append(f"- {f.get('frame')}: {f.get('reason')}")
    if len(lines) == 2:
        lines.append('- no frame flagged')
    Path(bdir, NOTE_FILE).write_text('\n'.join(lines) + '\n', encoding='utf-8')

def ask(url, model, path, timeout, seed=DEFAULT_SEED, _retry_seed=True, slot_dir='', priority=0):
    """one sheet -> the model's reply text. Raises Unreachable (no server) or RuntimeError (bad answer).

    temperature is 0. `seed` is the OpenAI Chat Completions seed (also accepted by vLLM); a 400/422 that
    mentions the field is retried once without it, so an endpoint that has no seed still answers.
    slot_dir and priority are ignored: the call is one HTTP POST.
    """
    body = {'model': model, 'temperature': 0, 'max_tokens': 600, 'messages': [{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': [{'type': 'text', 'text': PROMPT}, {'type': 'image_url', 'image_url': {'url': image_data_url(path)}}]}]}
    if seed is not None:
        body['seed'] = seed
    headers = {'Content-Type': 'application/json'}
    key = os.environ.get('VISUAL_JUDGE_API_KEY')
    if key:
        headers['Authorization'] = 'Bearer ' + key
    req = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'), headers=headers, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode('utf-8', errors='replace'))
    except urllib.error.HTTPError as exc:
        detail = exc.read()
        if _retry_seed and seed is not None and (exc.code in (400, 422)) and (b'seed' in detail.lower()):
            return ask(url, model, path, timeout, seed=None, _retry_seed=False)
        raise http_failure(exc.code, detail)
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (socket.timeout, TimeoutError)):
            raise RuntimeError(f'no answer within {timeout} s')
        raise vj_Unreachable(str(exc.reason))
    except (socket.timeout, TimeoutError):
        raise RuntimeError(f'no answer within {timeout} s')
    except (ConnectionError, OSError) as exc:
        raise vj_Unreachable(str(exc))
    except ValueError as exc:
        raise RuntimeError(f'judge reply is not JSON ({exc})')
    return _content(data)

def complete(url, model, path, system, prompt, timeout, slot_dir='', priority=1, max_tokens=800, seed=DEFAULT_SEED):
    """One image and a prompt of the caller's own, on the same endpoint. Used by the two reviewers
    (review_common.py). The gate's ask() does not call this. slot_dir and priority are ignored."""
    body = {'model': model, 'temperature': 0, 'max_tokens': max_tokens, 'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': [{'type': 'text', 'text': prompt}, {'type': 'image_url', 'image_url': {'url': image_data_url(path)}}]}]}
    if seed is not None:
        body['seed'] = seed
    headers = {'Content-Type': 'application/json'}
    key = os.environ.get('VISUAL_JUDGE_API_KEY')
    if key:
        headers['Authorization'] = 'Bearer ' + key
    req = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'), headers=headers, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode('utf-8', errors='replace'))
    except urllib.error.HTTPError as exc:
        detail = exc.read()
        if seed is not None and exc.code in (400, 422) and (b'seed' in detail.lower()):
            return complete(url, model, path, system, prompt, timeout, slot_dir='', priority=priority, max_tokens=max_tokens, seed=None)
        raise http_failure(exc.code, detail)
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (socket.timeout, TimeoutError)):
            raise RuntimeError(f'no answer within {timeout} s')
        raise vj_Unreachable(str(exc.reason))
    except (socket.timeout, TimeoutError):
        raise RuntimeError(f'no answer within {timeout} s')
    except (ConnectionError, OSError) as exc:
        raise vj_Unreachable(str(exc))
    except ValueError as exc:
        raise RuntimeError(f'judge reply is not JSON ({exc})')
    return _content(data)

def vj_parse_reply(text):
    """the JSON object in a reply: tolerates markdown fences, <think> blocks and prose around it. -> dict or None."""
    t = re.sub('(?s)<think>.*?</think>', '', text or '')
    fence = re.search('(?s)```(?:json|JSON)?\\s*(\\{.*?\\})\\s*```', t)
    cands = [fence.group(1)] if fence else []
    i, j = (t.find('{'), t.rfind('}'))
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
    return v is False or (isinstance(v, str) and v.strip().lower() in ('false', 'no', '0'))

def frame_verdict(obj):
    """-> (ok, reason) from the parsed reply; the booleans win over a contradicting verdict."""
    if obj is None:
        return (False, 'judge reply is not the JSON object asked for')
    verdict = str(obj.get('verdict', '')).strip().upper()
    bad_col, bad_al = (_false(obj.get('colors_match')), _false(obj.get('aligned')))
    reasons = []
    if bad_col:
        for part in ('roof', 'wall'):
            ph, mo = (str(obj.get(f'photo_{part}_color', '?')).strip(), str(obj.get(f'model_{part}_color', '?')).strip())
            if ph.lower() != mo.lower():
                reasons.append(f'photo {part} {ph} != model {part} {mo}')
        if not reasons:
            reasons.append('colours do not match')
    if bad_al:
        reasons.append(f"misaligned: {str(obj.get('alignment_note', '')).strip() or 'model offset from the photo'}")
    if verdict not in ('PASS', 'FAIL') and (not reasons):
        return (False, f'no PASS/FAIL verdict in the reply ({str(obj)[:120]})')
    if verdict == 'FAIL' and (not reasons):
        reasons.append(str(obj.get('reason', '')).strip() or 'judge verdict FAIL')
    return (not reasons, '; '.join(reasons))

def _finish(res, max_fail_ratio, model):
    res['fails'] = sum((1 for f in res['frames'] if not f['ok']))
    res['total'] = len(res['frames'])
    res['ratio'] = round(res['fails'] / res['total'], 3) if res['total'] else 1.0
    res['ok'] = res['error'] is None and res['total'] > 0 and (res['ratio'] < max_fail_ratio)
    bad = '; '.join((f"{f['frame']}: {f['reason']}" for f in res['frames'] if not f['ok']))
    if res.get('error') and (not res['frames']):
        res['summary'] = res['error'] if str(res['error']).startswith('visual judge') else f"visual judge: {res['error']}"
    else:
        res['summary'] = f"visual judge ({model}): {res['fails']}/{res['total']} sbs frame(s) FAIL ({('>=' if not res['ok'] else '<')} {max_fail_ratio:g})" + (f': {bad}' if bad else '')
    return res

def judge_sheets(url, sheets, model='qa-judge', max_fail_ratio=DEFAULT_FAIL_RATIO, timeout=120, seed=DEFAULT_SEED, min_frames=3, log=None, slot_dir='', priority=0):
    """Judge gate-owned sheets only. `sheets` is judge_evidence.build_evidence()["sheets"].

    A sheet that fails the sanity check counts as FAIL and is not sent. qa/ is not read.
    """
    res = {'url': url, 'model': model, 'max_fail_ratio': max_fail_ratio, 'seed': seed, 'frames': [], 'fails': 0, 'total': len(sheets or []), 'ratio': 0.0, 'error': None}
    if len(sheets or []) < int(min_frames):
        res.update(ok=False, error=f'{len(sheets or [])} judged frame(s), need >= {int(min_frames)}', summary=f'visual judge: {len(sheets or [])} judged frame(s), need >= {int(min_frames)}')
        return res
    import judge_evidence
    for sheet in sheets:
        rel = sheet['frame']
        sane, why = judge_evidence.verify_sheet(sheet)
        if not sane:
            res['frames'].append({'frame': rel, 'ok': False, 'reason': why, 'delta': None})
            if log:
                log(f'  judge {rel}: FAIL {why}')
            continue
        try:
            ok, why = frame_verdict(vj_parse_reply(ask(url, model, sheet['path'], timeout, seed, slot_dir=slot_dir, priority=priority)))
        except vj_Unreachable as exc:
            res['fails'] = sum((1 for f in res['frames'] if not f['ok']))
            res['total'] = len(sheets)
            res.update(ok=False, error=f'unreachable: {exc}', infra_error=f'visual judge model not available at {url} ({exc})', summary=f'visual judge unreachable at {url} ({exc}): start the judge server, fix --visual-judge-url, or leave the flag out to skip the visual judge')
            return res
        except RuntimeError as exc:
            ok, why = (False, f'judge error: {exc}')
        d = None if ok else colour_delta(sheet['path'])
        res['frames'].append({'frame': rel, 'ok': ok, 'reason': why, 'delta': d})
        if log:
            log(f"  judge {rel}: {('PASS' if ok else 'FAIL ' + why)}")
    return _finish(res, max_fail_ratio, model)

def judge_building(bdir, url, model='qa-judge', max_fail_ratio=DEFAULT_FAIL_RATIO, timeout=120, log=None, blender=None, n=None, min_frames=3, seed=DEFAULT_SEED, collection=None, slot_dir='', priority=0, **sanity):
    """Build gate-owned sheets, then judge them. qa/sbs_* is not the judged set."""
    import judge_evidence
    ev = judge_evidence.build_evidence(bdir, n=n, min_frames=min_frames, blender=blender, collection=collection, **sanity)
    if not ev['ok']:
        res = {'url': url, 'model': model, 'max_fail_ratio': max_fail_ratio, 'seed': seed, 'frames': [], 'fails': 0, 'total': 0, 'ratio': 1.0, 'error': ev['error'], 'ok': False, 'summary': f"visual judge: {ev['error']}", 'evidence': ev.get('manifest')}
        return res
    res = judge_sheets(url, ev['sheets'], model, max_fail_ratio, timeout, seed, min_frames, log, slot_dir=slot_dir, priority=priority)
    res['evidence'] = ev.get('manifest')
    return res

def apply_to_report(rep, bdir, url, model='qa-judge', max_fail_ratio=DEFAULT_FAIL_RATIO, timeout=120, blender=None, n=None, min_frames=3, seed=DEFAULT_SEED, collection=None, slot_dir='', priority=0, mode='block', **sanity):
    """run the judge and fold it into an artifact_gate report (in place).
    mode block: a FAIL adds one 'missing' line with every failing frame's reason; failing frames below the ratio
    become a warning. mode advisory: the result is recorded (rep['visual_judge'], mode 'advisory', listed in
    rep['advisory_checks']) and JUDGE_NOTE.md is written next to HANDOFF.md; ok, missing, FAILURE.md, the queue and
    the locks are untouched. mode off: nothing runs.
    slot_dir and priority are ignored."""
    if mode not in MODES:
        raise ValueError(f'visual judge mode {mode!r} not in {MODES}')
    if mode == 'off':
        return rep
    res = judge_building(bdir, url, model, max_fail_ratio, timeout, blender=blender, n=n, min_frames=min_frames, seed=seed, collection=collection, slot_dir=slot_dir, priority=priority, **sanity)
    res['mode'] = mode
    rep['visual_judge'] = res
    if res.get('evidence'):
        rep['judge_evidence'] = res['evidence']
    if mode == 'advisory':
        rep.setdefault('advisory_checks', []).append('visual_judge')
        rep.setdefault('checks', {})['visual_judge'] = None
        if res['fails'] or res.get('error'):
            rep.setdefault('warnings', []).append('advisory ' + res['summary'] + f' (see {NOTE_FILE})')
        try:
            write_note(bdir, res)
        except OSError:
            pass
        return rep
    if res.get('infra_error'):
        rep['ok'] = False
        rep.setdefault('checks', {})['visual_judge'] = None
        rep.setdefault('infra_errors', []).append(res['infra_error'])
        rep.setdefault('missing', []).append('infra_error: ' + res['summary'])
        return rep
    rep.setdefault('checks', {})['visual_judge'] = res['ok']
    if not res['ok']:
        rep['ok'] = False
        rep.setdefault('missing', []).append(res['summary'])
    elif res['fails']:
        rep.setdefault('warnings', []).append(res['summary'])
    return rep

def report_lines(res):
    """printable lines for a judged building (per failing frame: reason + deterministic colour delta)."""
    if not res:
        return []
    head = f"  [{('x' if res['ok'] else ' ')}] visual_judge  {res['fails']}/{res['total']} frame(s) FAIL (max ratio {res['max_fail_ratio']:g}, model {res['model']})"
    out = [head]
    if res.get('error'):
        out.append(f"  JUDGE ERROR: {res['error']}")
    for f in res['frames']:
        if not f['ok']:
            out.append(f"  JUDGE FAIL {f['frame']}: {f['reason']}")
            if f.get('delta'):
                out.append(f"      {delta_text(f['delta'])}")
    return out

def vj_main(argv=None):
    ap = argparse.ArgumentParser(description='Blind VLM judge of the gate-owned side-by-side sheets (one per request).')
    ap.add_argument('building_dir')
    ap.add_argument('--url', required=True, help='OpenAI-compatible /v1/chat/completions URL')
    ap.add_argument('--model', default='qa-judge')
    ap.add_argument('--max-fail-ratio', type=float, default=DEFAULT_FAIL_RATIO)
    ap.add_argument('--timeout', type=float, default=120)
    ap.add_argument('--seed', type=int, default=DEFAULT_SEED)
    ap.add_argument('--judge-frames', type=int, default=4, help='how many best-aligned frames to judge')
    ap.add_argument('--min-judge-frames', type=int, default=3)
    ap.add_argument('--blender', default=os.environ.get('BLENDER') or 'blender')
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args(argv)
    res = judge_building(a.building_dir, a.url, a.model, a.max_fail_ratio, a.timeout, blender=a.blender, n=a.judge_frames, min_frames=a.min_judge_frames, seed=a.seed)
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        print('\n'.join(report_lines(res)))
        print(res['summary'])
        print('result:', 'PASS' if res['ok'] else 'FAIL')
    return 0 if res['ok'] else 1


# --- folded from judge_evidence.py
import shutil
import subprocess
je__STAGED = Path(__file__).resolve().parents[2] / '360-staged-modelling' / 'scripts'
if str(je__STAGED) not in sys.path:
    sys.path.insert(0, str(je__STAGED))
HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]
SBS_DIR = SKILLS / '360-metric-grid' / 'scripts'
RENDER_CAMS = SKILLS / '360-visual-qa' / 'scripts' / 'render_cams.py'
OWNED = 'gate_judge'
EXCLUDE_NAME = 'judge_exclude.json'
REASONS = ('occluded', 'blur', 'motion', 'clipped', 'no_building')
DEFAULTS = {'n': 4, 'min_frames': 3, 'uniform_frac': 0.9, 'flat_frac': 0.98, 'black_frac': 0.85, 'black_level': 18, 'min_cover': 0.0, 'min_px': 64, 'max_cover': 0.85, 'sheet_height': 640}
GAP = 4

def je_scene_root(bdir):
    bdir = Path(bdir).resolve()
    if bdir.parent.name.lower() == 'wiki':
        return bdir.parent.parent
    return bdir.parent

def alignment_badness(rec):
    """Lower is a better-aligned frame. The edge/IoU form is pf_critic.pick's score, reversed
    there to take the worst frames for the critic montage; here the lowest scores are judged."""
    if 'edge_med' in rec or 'iou' in rec:
        edge = rec.get('edge_med')
        iou = rec.get('iou')
        edge = 99.0 if edge is None else float(edge)
        return edge / 4.0 + (0.0 if iou is None else (1.0 - float(iou)) * 10.0)
    sharp = float(rec.get('sharp') or 0)
    vis = float(rec.get('vis') or 0)
    size = float(rec.get('size') or 0)
    return -(sharp * vis * min(size / 900.0, 1.0))

def load_metrics(path):
    """{frame: record} from pf_fit metrics.json, or from a list of {frame, edge_med, iou}."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if isinstance(data, dict) and isinstance(data.get('frames'), list):
        data = data['frames']
    out = {}
    if isinstance(data, dict):
        items = data.items()
        for key, rec in items:
            if isinstance(rec, dict) and ('edge_med' in rec or 'iou' in rec or 'sharp' in rec):
                out[str(key)] = rec
    elif isinstance(data, list):
        for rec in data:
            if isinstance(rec, dict) and rec.get('frame') and ('edge_med' in rec or 'iou' in rec or 'sharp' in rec):
                out[str(rec['frame'])] = rec
    return out

def find_alignment(bdir):
    """(path, records) of the outline-fit metrics. The file with the most frames wins, and a
    file outside the building folder beats one the agent can rewrite inside it. qa/ is never read.
    """
    bdir = Path(bdir).resolve()
    bid = bdir.name
    root = je_scene_root(bdir)
    cands = []
    for path in (root / 'work' / 'planefit' / bid / 'metrics.json', root / 'work' / bid / 'metrics.json', bdir / 'fit' / 'metrics.json'):
        if path.is_file():
            cands.append(path)
    work = root / 'work'
    if work.is_dir():
        for path in work.rglob('metrics.json'):
            if path not in cands and bid in path.parts:
                cands.append(path)
    for path in (root / 'work' / 'planefit' / bid / 'frames_used.json', root / 'work' / bid / 'frames_used.json', bdir / 'fit' / 'frames_used.json'):
        if path.is_file():
            cands.append(path)
    parsed = []
    for path in cands:
        if any((part in ('qa', OWNED, 'history', 'archive', 'qa_dropped') for part in path.parts)):
            continue
        rec = load_metrics(path)
        if not rec:
            continue
        inside = bdir in path.parents or path.parent == bdir
        kind = 1 if path.name == 'metrics.json' else 0
        parsed.append((len(rec), kind, 0 if not inside else -1, path.stat().st_mtime, path, rec))
    if not parsed:
        return (None, {})
    parsed.sort()
    best = parsed[-1]
    return (best[4], best[5])

def _exclusion_problem(ex):
    if not isinstance(ex, dict):
        return 'not an object'
    if not str(ex.get('frame') or '').strip():
        return 'missing frame'
    reason = str(ex.get('reason') or '').strip().lower()
    if reason not in REASONS:
        return 'reason must be one of ' + ', '.join(REASONS)
    detail = str(ex.get('detail') or '').strip()
    letters = [c for c in detail if c.isalpha()]
    if len(detail) < 12 or len(letters) < 8:
        return 'detail must be a short sentence saying why this frame cannot be judged'
    return None

def load_exclusions(bdir):
    path = Path(bdir) / EXCLUDE_NAME
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return [{'frame': '', 'reason': '', 'detail': '', '_problem': f'{EXCLUDE_NAME} is not JSON'}]
    rows = data.get('frames') if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return [{'frame': '', 'reason': '', 'detail': '', '_problem': f'{EXCLUDE_NAME} needs a frames list'}]
    return rows

def choose_frames(records, n=4, min_frames=3, exclusions=None):
    """Pick the best-aligned frames. An exclusion is kept only when the pool stays >= min_frames.

    -> {selected: [{frame, edge_med, iou, badness}], excluded, rejected, error}
    """
    n = max(int(n), int(min_frames))
    ranked = sorted(records, key=lambda k: (alignment_badness(records[k]), str(k).lower()))
    pool = list(ranked)
    excluded, rejected = ([], [])
    for ex in exclusions or []:
        problem = ex.get('_problem') if isinstance(ex, dict) else None
        problem = problem or _exclusion_problem(ex)
        frame = str((ex or {}).get('frame') or '').strip() if isinstance(ex, dict) else ''
        row = {'frame': frame, 'reason': str((ex or {}).get('reason') or '').strip().lower() if isinstance(ex, dict) else '', 'detail': str((ex or {}).get('detail') or '').strip() if isinstance(ex, dict) else ''}
        if problem:
            row.update(accepted=False, why=problem)
            rejected.append(row)
            continue
        if frame not in pool:
            row.update(accepted=False, why='frame is not in the alignment set')
            rejected.append(row)
            continue
        if len(pool) - 1 < int(min_frames):
            row.update(accepted=False, why=f'would leave fewer than {int(min_frames)} judged frames')
            rejected.append(row)
            continue
        pool.remove(frame)
        row.update(accepted=True, why='')
        excluded.append(row)
    if len(pool) < int(min_frames):
        return {'selected': [], 'excluded': excluded, 'rejected': rejected, 'error': f'{len(pool)} aligned frame(s) in the fit data, need >= {int(min_frames)}. The judged set is the fit metrics, not the files in qa/.'}
    selected = []
    for frame in pool[:n]:
        rec = records[frame]
        selected.append({'frame': frame, 'edge_med': rec.get('edge_med'), 'iou': rec.get('iou'), 'badness': round(alignment_badness(rec), 4)})
    return {'selected': selected, 'excluded': excluded, 'rejected': rejected, 'error': None}

def find_frames_json(bdir):
    root = je_scene_root(bdir)
    for path in (root / 'raw' / 'frames.json', root / 'frames.json', Path(bdir) / 'frames.json'):
        if path.is_file():
            return path
    return None

def photo_index(frames_json):
    """{frame name: absolute photo path} from a toolkit frames.json or a nerfstudio transforms.json."""
    data = json.loads(Path(frames_json).read_text(encoding='utf-8'))
    base = Path(frames_json).resolve().parent
    out = {}
    for fr in data.get('frames') or []:
        rel = fr.get('file') or fr.get('file_path') or ''
        name = fr.get('name') or (Path(rel).stem if rel else '')
        if not name or not rel:
            continue
        photo = Path(rel)
        if not photo.is_absolute():
            photo = base / photo
        out[name] = photo
    return out

def _safe(name):
    return ''.join((ch if ch.isalnum() or ch in '-_.' else '_' for ch in str(name))) or 'frame'

def render_with_blender(blender, blend, frames_json, names, out_dir, collection=None, timeout=900):
    """Photo-camera renders via render_cams.py. Returns {frame: png path}."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [str(blender), '-b', str(blend), '--python-exit-code', '1', '--python', str(RENDER_CAMS), '--', '--frames', str(frames_json), '--out-dir', str(out_dir), '--prefix', 'model_']
    for name in names:
        cmd += ['--frame', name]
    if collection:
        cmd += ['--collection', collection]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise RuntimeError(f'Blender not found ({blender}); pass --blender or set BLENDER')
    except subprocess.TimeoutExpired:
        raise RuntimeError(f'judged-frame render timed out after {timeout} s')
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or '').strip().splitlines()
        raise RuntimeError('judged-frame render failed: ' + (tail[-1] if tail else f'exit {proc.returncode}'))
    out = {}
    missing = []
    for name in names:
        path = out_dir / f'model_{name}.png'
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
        im = im.convert('RGBA')
        raw = im.tobytes()
        w, h = im.size
    n = w * h
    if n == 0:
        return (0.0, 0)
    alpha = [raw[i * 4 + 3] > 8 for i in range(n)]
    if sum(alpha) < n:
        mask = alpha
    else:
        corner = raw[0:3]
        mask = [max((abs(raw[i * 4 + k] - corner[k]) for k in range(3))) > 12 for i in range(n)]
        if not any(mask):
            return (1.0, max(w, h))
    hit = sum(mask)
    if hit == 0:
        return (0.0, 0)
    rows = [y for y in range(h) if any(mask[y * w:(y + 1) * w])]
    cols = [x for x in range(w) if any((mask[y * w + x] for y in rows))]
    return (hit / n, max(rows[-1] - rows[0] + 1, cols[-1] - cols[0] + 1))

def model_panel_box(width, height):
    """Pixel box of the middle panel. compose_sheet uses 3 panels and 4 px gaps (width = 3*pw+8)."""
    if width > 8 and (width - 8) % 3 == 0:
        pw = (width - 8) // 3
        return (pw + GAP, 0, 2 * pw + GAP, height)
    pw = width // 3
    return (pw, 0, 2 * pw, height)

def _panel_stats(panel, black_level):
    raw = panel.tobytes()
    w, h = panel.size
    n = w * h
    bins, nonbg_bins = ({}, {})
    black = nonbg = 0
    corners = []
    for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        o = (y * w + x) * 3
        corners.append(raw[o:o + 3])
    bg = bytes((sorted((c[k] for c in corners))[len(corners) // 2] for k in range(3)))
    for i in range(n):
        o = i * 3
        c = raw[o:o + 3]
        if max(c) <= black_level:
            black += 1
        q = (c[0] // 16, c[1] // 16, c[2] // 16)
        bins[q] = bins.get(q, 0) + 1
        if max((abs(c[k] - bg[k]) for k in range(3))) > 24:
            nonbg += 1
            nonbg_bins[q] = nonbg_bins.get(q, 0) + 1
    return (n, black, bins, nonbg, nonbg_bins)

def sheet_problem(path, uniform_frac=0.9, flat_frac=0.98, black_frac=0.85, black_level=18, cover=None, min_cover=0.0, max_cover=0.85, side_px=None, min_px=0):
    """None if the sheet can be judged, else the reason. `cover` is the uncropped silhouette share,
    `side_px` the longest side of the building's box in the uncropped render."""
    from PIL import Image
    reasons = []
    if side_px is not None and side_px < min_px:
        reasons.append(f'building spans {side_px} px in the frame (< {min_px:g} px: speck; the judge cannot read it, pick a closer fit frame)')
    if cover is not None:
        if cover < min_cover:
            reasons.append(f'building covers {100.0 * cover:.1f}% of the frame (< {100.0 * min_cover:.0f}%: speck or empty render)')
        elif cover > max_cover:
            reasons.append(f'building covers {100.0 * cover:.1f}% of the frame (> {100.0 * max_cover:.0f}%: camera inside the mesh or no background)')
    with Image.open(path) as im:
        im = im.convert('RGB')
        box = model_panel_box(*im.size)
        panel = im.crop(box)
    n, black, bins, nonbg, nonbg_bins = _panel_stats(panel, black_level)
    if n == 0:
        return 'model panel is empty'
    if black / n >= black_frac:
        reasons.append(f'model panel is mostly black ({100.0 * black / n:.0f}%)')
    dominant = max(bins.values()) / n
    if dominant >= uniform_frac:
        reasons.append(f'model panel is near-uniform colour ({100.0 * dominant:.0f}% one colour)')
    elif nonbg >= 0.02 * n and max(nonbg_bins.values()) / nonbg >= flat_frac:
        reasons.append(f'model silhouette is a single flat colour ({100.0 * max(nonbg_bins.values()) / nonbg:.0f}% of the building)')
    return '; '.join(reasons) or None

def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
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

def build_evidence(bdir, n=None, min_frames=None, blender=None, collection=None, uniform_frac=None, flat_frac=None, black_frac=None, black_level=None, min_cover=None, max_cover=None, render_fn=None, sheet_height=None, min_px=None):
    """Select, render and write gate_judge/. The agent cannot add or drop sheets here: the
    directory is wiped at the start and only this function writes the manifest.

    render_fn(frame, dest_png, photo_path) writes an RGBA render. The CLI does not pass one;
    it shells out to Blender. Tests pass one so a flat or speck render can be planted.
    -> {ok, error, manifest, manifest_path, sheets}
    """
    opt = dict(DEFAULTS)
    local = dict(n=n, min_frames=min_frames, uniform_frac=uniform_frac, flat_frac=flat_frac, black_frac=black_frac, black_level=black_level, min_cover=min_cover, max_cover=max_cover, sheet_height=sheet_height, min_px=min_px)
    for key, val in local.items():
        if val is not None:
            opt[key] = val
    bdir = Path(bdir)
    owned = bdir / OWNED
    if owned.exists():
        shutil.rmtree(owned)
    owned.mkdir(parents=True)
    empty = {'ok': False, 'error': None, 'manifest': None, 'manifest_path': None, 'sheets': []}
    source, records = find_alignment(bdir)
    if not records:
        empty['error'] = f"no outline-fit metrics for {bdir.name} (looked under {je_scene_root(bdir) / 'work'} and {bdir / 'fit'}). The judge does not read qa/sbs_*."
        return empty
    choice = choose_frames(records, opt['n'], opt['min_frames'], load_exclusions(bdir))
    if choice['error']:
        empty['error'] = choice['error']
        empty['manifest'] = {'source': str(source), 'building': bdir.name, **choice}
        return empty
    frames_json = find_frames_json(bdir)
    if frames_json is None:
        empty['error'] = 'no raw/frames.json; judged frames are rendered from the original photos'
        return empty
    try:
        photos = photo_index(frames_json)
    except (OSError, ValueError) as exc:
        empty['error'] = f'cannot read {frames_json}: {exc}'
        return empty
    missing_photos = [s['frame'] for s in choice['selected'] if not photos.get(s['frame']) or not photos[s['frame']].is_file()]
    if missing_photos:
        empty['error'] = f"original photo missing for {', '.join(missing_photos)}"
        return empty
    render_dir = owned / 'renders'
    names = [s['frame'] for s in choice['selected']]
    try:
        if render_fn is not None:
            render_dir.mkdir(parents=True, exist_ok=True)
            renders = {}
            for name in names:
                dest = render_dir / f'model_{_safe(name)}.png'
                render_fn(name, dest, photos[name])
                if not dest.is_file():
                    raise RuntimeError(f'render_fn wrote no image for {name}')
                renders[name] = dest
        else:
            blend = newest_blend(bdir)
            if blend is None:
                raise RuntimeError(f'no .blend in {bdir} to render judged frames from')
            exe = blender or os.environ.get('BLENDER') or 'blender'
            renders = render_with_blender(exe, blend, frames_json, names, render_dir, collection)
    except RuntimeError as exc:
        empty['error'] = str(exc)
        return empty
    stats = {}
    for name in names:
        try:
            stats[name] = silhouette_stats(renders[name])
        except Exception as exc:
            empty['error'] = f'could not read the judged render for {name}: {exc}'
            return empty
    blank = [name for name in names if stats[name][1] == 0]
    if blank:
        empty['error'] = f"evidence error: the render shows no building in {', '.join(blank)} (0% cover). The camera or the frame does not match the fit; fix the frames or the pose, not the model."
        empty['manifest'] = {'source': str(source), 'building': bdir.name, 'blank': blank, 'selected': names}
        return empty
    manifest_sheets = []
    sheets = []
    for sel in choice['selected']:
        name = sel['frame']
        try:
            cover, side_px = stats[name]
            dest = owned / f'sbs_{_safe(name)}.jpg'
            _compose(photos[name], renders[name], dest, opt['sheet_height'])
        except Exception as exc:
            empty['error'] = f'could not compose the judged sheet for {name}: {exc}'
            return empty
        why = sheet_problem(dest, opt['uniform_frac'], opt['flat_frac'], opt['black_frac'], opt['black_level'], cover, opt['min_cover'], opt['max_cover'], side_px=side_px, min_px=opt['min_px'])
        rel = f'{OWNED}/{dest.name}'
        digest = _sha256(dest)
        row = dict(sel, file=rel, cover=round(cover, 4), side_px=side_px, sha256=digest, sanity_ok=not why, sanity=why or '')
        manifest_sheets.append(row)
        sheets.append({'frame': rel, 'path': dest, 'sanity_ok': not why, 'sanity': why or '', 'sha256': digest})
    manifest = {'building': bdir.name, 'source': str(source), 'n': opt['n'], 'min_frames': opt['min_frames'], 'selected': [s['frame'] for s in choice['selected']], 'excluded': choice['excluded'], 'rejected': choice['rejected'], 'sheets': manifest_sheets}
    manifest_path = owned / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest, indent=1), encoding='utf-8')
    return {'ok': True, 'error': None, 'manifest': manifest, 'manifest_path': str(manifest_path), 'sheets': sheets}

def verify_sheet(sheet):
    """Re-read a sheet the gate just wrote. A mismatch means the file changed before the judge saw it."""
    path = Path(sheet['path'])
    if not path.is_file():
        return (False, 'judged sheet disappeared before the judge read it')
    digest = _sha256(path)
    if digest != sheet.get('sha256'):
        return (False, 'judged sheet changed after the gate wrote it')
    if not sheet.get('sanity_ok'):
        return (False, sheet.get('sanity') or 'sheet failed the sanity check')
    return (True, '')


# --- folded from blind_naming.py
import tempfile
import time
sys.path.insert(0, str(Path(__file__).resolve().parent))
import parts_gate
import review_common as rc
SCHEMA = 'blind-naming/1'
RECORD = 'blind_naming.json'
MAX_ALTERNATIVES = 3
GENERIC = {'thing', 'object', 'item', 'part', 'piece', 'structure', 'shape', 'model', 'element', 'component', 'stuff', 'render', 'image', 'picture', 'scene', '3d', 'mesh', 'geometry', 'unknown', 'none'}
ARTICLES = {'a', 'an', 'the', 'some'}
FIGURE_FAILS = 2
bn_SYSTEM = 'You see ONE close-up image of a part of a 3D model. You know nothing else about it: not what the whole model is, not where it is, not what anyone calls it.'
bn_PROMPT = 'Name the main thing this image shows with one common English noun (at most two words) that a stranger would use. Reply with ONLY this JSON object: {"noun": "..."}'
SYN_SYSTEM = 'You compare two English nouns. You see no image.'
SYN_PROMPT = 'Do these two nouns name the same kind of thing (synonyms, or one is a specific kind of the other)? A: "{a}"  B: "{b}". Reply with ONLY this JSON object: {{"same": true}} or {{"same": false}}'

def singular(word):
    w = word
    if len(w) > 4 and w.endswith('ies'):
        return w[:-3] + 'y'
    for end in ('sses', 'xes', 'ches', 'shes'):
        if w.endswith(end):
            return w[:-2]
    if len(w) > 3 and w.endswith('s') and (w[-2] not in 'sui'):
        return w[:-1]
    return w

def normalise(text):
    """lower case, letters and spaces, no leading article, each word singular -> phrase ('' when nothing left)."""
    words = re.findall('[a-z0-9]+', str(text or '').lower().replace('-', ' '))
    while words and words[0] in ARTICLES:
        words = words[1:]
    return ' '.join((singular(w) for w in words))

def head(phrase):
    return phrase.split()[-1] if phrase else ''

def alternatives(cell):
    """the expected names of a PARTS.md noun cell: split on / ; , (text in parentheses is a note), at most 3."""
    text = re.sub('\\([^)]*\\)', ' ', str(cell or ''))
    out = []
    for part in re.split('[/;,]', text):
        n = normalise(part)
        if n and n not in out:
            out.append(n)
    return out

def noun_match(said, cell, synonym_fn=None):
    """-> (match, rule). rule: exact | synonym | generic | too-many-alternatives | no-noun | mismatch."""
    exp = alternatives(cell)
    if not exp:
        return (False, 'no-noun')
    if len(exp) > MAX_ALTERNATIVES:
        return (False, 'too-many-alternatives')
    s = normalise(said)
    if not s or head(s) in GENERIC or s in GENERIC:
        return (False, 'generic')
    for e in exp:
        if s == e or head(s) == head(e):
            return (True, 'exact')
    if synonym_fn is not None:
        for e in exp:
            if synonym_fn(s, e):
                return (True, 'synonym')
    return (False, 'mismatch')

def judge_synonym(url='', model='qa-judge', timeout=60, text_fn=None):
    """a synonym_fn that asks the judge, text only."""

    def same(a, b):
        reply = rc.parse_reply(rc.ask_text(SYN_SYSTEM, SYN_PROMPT.format(a=a, b=b), url, model, timeout, text_fn))
        v = (reply or {}).get('same')
        return v is True or (isinstance(v, str) and v.strip().lower() in ('true', 'yes'))
    return same

def closeup_path(bdir, part):
    qa = Path(bdir) / 'qa'
    if not qa.is_dir():
        return None
    want = f'closeup_{part}'.lower()
    hits = sorted((p for p in qa.iterdir() if p.is_file() and p.stem.lower() == want and (p.suffix.lower() in rc.IMAGE_EXT)))
    return hits[0] if hits else None

def blind_copy(src, folder):
    """the close-up under an opaque name, metadata stripped -> (path, token)."""
    tok = rc.token()
    ext = '.png' if Path(src).suffix.lower() == '.png' else '.jpg'
    return (rc.strip_metadata(src, Path(folder) / f'{tok}{ext}'), tok)

def naming_request():
    """(system, prompt) sent with the image: the same text for every part."""
    return (bn_SYSTEM, bn_PROMPT)

def said_noun(reply_text):
    obj = rc.parse_reply(reply_text)
    if isinstance(obj, dict) and isinstance(obj.get('noun'), str):
        return obj['noun'].strip()
    m = re.search('[A-Za-z][A-Za-z -]{0,40}', str(reply_text or ''))
    return m.group(0).strip() if m else ''

def load(bdir):
    return rc.load_record(Path(bdir) / 'qa' / RECORD, SCHEMA) or {'schema': SCHEMA, 'parts': {}}

def add_attempt(bdir, part, attempt):
    doc = load(bdir)
    doc.setdefault('parts', {}).setdefault(part, []).append(attempt)
    rc.write_record(Path(bdir) / 'qa' / RECORD, doc)
    return doc

def attempt_for(bdir, row, said, closeup, reviewer, synonym_fn=None, now=None):
    ok, rule = noun_match(said, row.get('noun', ''), synonym_fn)
    return {'when': round(now if now is not None else time.time(), 3), 'closeup': f'qa/{Path(closeup).name}', 'closeup_sha1': rc.sha1(closeup), 'said': said, 'expected': row.get('noun', ''), 'match': ok, 'rule': rule, 'reviewer': reviewer}

def consecutive_fails(attempts):
    n = 0
    for a in reversed(attempts or []):
        if a.get('match'):
            break
        n += 1
    return n

def gate_lines(bdir, rows, mode='auto'):
    """(failures, warnings) of qa/blind_naming.json for every PASS row. mode off | auto | require."""
    if mode == 'off':
        return ([], [])
    parts = (rc.load_record(Path(bdir) / 'qa' / RECORD, SCHEMA) or {}).get('parts') or {}
    fails, missing = ([], [])
    for r in rows:
        if not parts_gate.row_pass(r):
            continue
        atts = [a for a in parts.get(r['id']) or [] if isinstance(a, dict)]
        if not atts:
            missing.append(r['id'])
            continue
        last = atts[-1]
        run = consecutive_fails(atts)
        if 'organic' in str(r.get('family', '')).lower() and run >= FIGURE_FAILS:
            fails.append(f"naming: organic part '{r['id']}' failed blind naming {run} times in a row (last said '{last.get('said')}', expected '{last.get('expected')}'): set the row to NEEDS_REVIEW")
        elif not last.get('match'):
            fails.append(f"naming: PASS part '{r['id']}' blind-named '{last.get('said')}', PARTS.md says '{last.get('expected')}' ({last.get('rule')}): a stranger would not call it that")
        else:
            src = closeup_path(bdir, r['id'])
            if src is None or rc.sha1(src) != last.get('closeup_sha1'):
                fails.append(f"naming: part '{r['id']}' blind naming is of an older close-up: name the current qa/closeup_{r['id']} again (review_common.py blind-naming)")
    if missing:
        msg = f"naming: {len(missing)} PASS part(s) not blind-named ({', '.join(missing[:8])}; qa/{RECORD}, 360-visual-qa check 3, review_common.py blind-naming)"
        if mode == 'require':
            fails.append(msg)
        else:
            return (fails, [msg])
    return (fails, [])

def name_part(bdir, row, url='', model='qa-judge', timeout=120, ask_fn=None, text_fn=None, slot_dir='', now=None):
    """send one close-up, record the attempt -> attempt dict. Raises rc.Unreachable (nothing recorded)."""
    bdir = Path(bdir)
    src = closeup_path(bdir, row['id'])
    if src is None:
        raise FileNotFoundError(f"no qa/closeup_{row['id']}.png|jpg to name")
    tmp = Path(tempfile.mkdtemp(prefix='bn_'))
    try:
        img, _tok = blind_copy(src, tmp)
        system, prompt = naming_request()
        said = said_noun(rc.ask_image(img, system, prompt, url, model, timeout, slot_dir, ask_fn))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    syn = judge_synonym(url, model, timeout, text_fn) if url or text_fn else None
    att = attempt_for(bdir, row, said, src, f'judge:{model}' if url or ask_fn else 'session', syn, now)
    add_attempt(bdir, row['id'], att)
    return att

def needs_naming(bdir, row, doc=None):
    """True when the row's newest attempt is missing or names an older close-up."""
    src = closeup_path(bdir, row['id'])
    atts = ((doc or load(bdir)).get('parts') or {}).get(row['id']) or []
    if not atts:
        return True
    return src is None or atts[-1].get('closeup_sha1') != rc.sha1(src)

def run(bdir, parts=None, only_needed=False, **kw):
    """name every PASS row (or `parts`) -> {part: attempt or error string}."""
    rows, _p = parts_gate.load(bdir)
    out = {}
    doc = load(bdir)
    for r in rows or []:
        if parts is not None and r['id'] not in parts:
            continue
        if parts is None and (not parts_gate.row_pass(r)):
            continue
        if only_needed and (not needs_naming(bdir, r, doc)):
            continue
        try:
            out[r['id']] = name_part(bdir, r, **kw)
        except FileNotFoundError as exc:
            out[r['id']] = str(exc)
    return out

def prepare(bdir, parts=None):
    """blind copies for a review session in <scene>/work/review/<id>/naming/, key outside -> package dir."""
    rows, _p = parts_gate.load(bdir)
    pkg, keys = rc.review_dirs(bdir)
    pkg = pkg / 'naming'
    if pkg.exists():
        shutil.rmtree(pkg)
    pkg.mkdir(parents=True)
    key = {}
    for r in rows or []:
        if parts is not None and r['id'] not in parts or (parts is None and (not parts_gate.row_pass(r))):
            continue
        src = closeup_path(bdir, r['id'])
        if src is None:
            continue
        _img, tok = blind_copy(src, pkg)
        key[tok] = {'part': r['id'], 'closeup': str(src)}
    (pkg / 'REVIEW.md').write_text('# Blind naming\n\nFor each image in this folder, write one common English noun (at most two words) a stranger would use for the main thing it shows. Write answers.json as {"<file name without extension>": "<noun>"}. Do not open any other file.\n', encoding='utf-8')
    rc.write_record(keys / 'naming_key.json', {'schema': 'blind-naming-key/1', 'key': key})
    return pkg

def score(bdir, answers_path, now=None):
    rows, _p = parts_gate.load(bdir)
    by = {r['id']: r for r in rows or []}
    _pkg, keys = rc.review_dirs(bdir)
    key = (rc.load_record(keys / 'naming_key.json', 'blind-naming-key/1') or {}).get('key') or {}
    answers = json.loads(Path(answers_path).read_text(encoding='utf-8'))
    out = {}
    for tok, k in sorted(key.items()):
        row = by.get(k['part'])
        if row is None or not Path(k['closeup']).is_file():
            continue
        att = attempt_for(bdir, row, str(answers.get(tok, '')), k['closeup'], 'session', None, now)
        add_attempt(bdir, row['id'], att)
        out[row['id']] = att
    return out

def bn_main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('building_dir')
    ap.add_argument('--url', default='')
    ap.add_argument('--model', default='qa-judge')
    ap.add_argument('--timeout', type=float, default=120)
    ap.add_argument('--part', action='append', help='row id (default: every PASS row)')
    ap.add_argument('--prepare', action='store_true', help='write blind copies for a review session')
    ap.add_argument('--score', help='answers.json from that session')
    a = ap.parse_args(argv)
    if a.prepare:
        print(f'blind_naming: package {prepare(a.building_dir, a.part)}')
        return 0
    if a.score:
        res = score(a.building_dir, a.score)
    elif a.url:
        try:
            res = run(a.building_dir, a.part, url=a.url, model=a.model, timeout=a.timeout)
        except rc.Unreachable as exc:
            print(f'blind_naming: judge unreachable ({exc}); nothing recorded')
            return 2
    else:
        ap.error('give --url, --prepare or --score')
    bad = 0
    for part, att in sorted(res.items()):
        if isinstance(att, str):
            print(f'  {part}: {att}')
            bad += 1
        else:
            print(f"  {part}: said '{att['said']}', expected '{att['expected']}': {('MATCH' if att['match'] else 'MISMATCH')} ({att['rule']})")
            bad += 0 if att['match'] else 1
    return 1 if bad else 0


# --- folded from planted_defects.py
import random
sys.path.insert(0, str(Path(__file__).resolve().parent))
pd_SCHEMA = 'planted-audit/1'
KEY_SCHEMA = 'planted-key/1'
pd_RECORD = 'planted_audit.json'
SCALE = 1.2
EVERY = 5
KINDS = ('removed', 'scaled', 'moved', 'array_missing')
ACCEPT = {'removed': ('missing_part',), 'scaled': ('wrong_size',), 'moved': ('moved_part',), 'array_missing': ('missing_repeat', 'missing_part')}
pd_REASONS = ('none', 'missing_part', 'missing_repeat', 'wrong_size', 'moved_part', 'other')
PLANT = Path(__file__).resolve().parents[2] / '360-visual-qa' / 'scripts' / 'plant_defects.py'
pd_SYSTEM = 'You are a strict, blind reviewer of 3D models. You see ONE image of two panels: LEFT = a real photo, RIGHT = a 3D model rendered from the same camera. You know nothing else about the model or who built it.'
pd_PROMPT = 'Compare the model with the photo, part by part. Reply with ONLY this JSON object:\n{"verdict": "PASS", "defect": "none", "note": "..."}\ndefect is exactly one of:\n  none           - every part in the photo is in the model, in the right place and size\n  missing_part   - a part seen in the photo is absent from the model\n  missing_repeat - one of a set of identical repeated parts is missing\n  wrong_size     - a part is visibly larger or smaller than in the photo\n  moved_part     - a part is in the wrong place\n  other          - any other mismatch of shape\nverdict is "PASS" only when defect is "none", otherwise "FAIL". note = one short sentence.\nIgnore colour, texture, light, shadow, sky, ground, vegetation and anything around the model.'

def _box(objs, names):
    lo = [min((objs[n]['min'][k] for n in names)) for k in range(3)]
    hi = [max((objs[n]['max'][k] for n in names)) for k in range(3)]
    return (lo, hi)

def _parent(row, ids, bid):
    p = re.sub('[^a-z0-9_.-]', '', str(row.get('parent', '')).lower())
    return parts_gate.part_of(p, ids, bid) if p and p not in ('-', 'none') else None

def plan(rows, inventory, bid='', seed=0):
    """-> {"defects": [...], "skipped": [{"kind", "reason"}]}. One defect per kind that applies; seeded choices."""
    rng = random.Random(seed)
    objs = (inventory or {}).get('objects') or {}
    by, _invented = parts_gate.map_objects({n: {} for n in objs}, rows, bid)
    by = {rid: sorted((n for n, _i in lst)) for rid, lst in by.items() if lst}
    with_obj = sorted(by)
    passed = sorted((r['id'] for r in rows if parts_gate.row_pass(r) and r['id'] in by))

    def prefer(cands, key=lambda c: c):
        own = [c for c in cands if key(c) in passed]
        return sorted(own or cands)
    defects, skipped = ([], [])
    pool = passed or with_obj
    if not pool:
        return {'defects': [], 'skipped': [{'kind': k, 'reason': 'no PARTS.md row has an object'} for k in KINDS]}
    t = rng.choice(pool)
    defects.append({'kind': 'removed', 'target': t, 'delete': list(by[t])})
    t2 = rng.choice([r for r in pool if r != t] or pool)
    lo, hi = _box(objs, by[t2])
    defects.append({'kind': 'scaled', 'target': t2, 'scale': {'objects': list(by[t2]), 'factor': SCALE, 'centre': [round((a + b) / 2, 5) for a, b in zip(lo, hi)]}})
    ids = [r['id'] for r in rows]
    sib = {(rid, n) for rid in with_obj if len(by[rid]) >= 2 for n in by[rid]}
    groups = {}
    for r in rows:
        p = _parent(r, ids, bid)
        if p and r['id'] in by:
            groups.setdefault(p, []).append(r['id'])
    for rids in groups.values():
        if len(rids) >= 2:
            sib |= {(rid, by[rid][0]) for rid in rids}
    if sib:
        rid, name = rng.choice(prefer(list(sib), key=lambda c: c[0]))
        lo, hi = _box(objs, [name])
        d = [hi[k] - lo[k] for k in range(3)]
        axis = 0 if d[0] >= d[1] else 1
        off = [0.0, 0.0, 0.0]
        off[axis] = round(max(d), 5)
        defects.append({'kind': 'moved', 'target': rid, 'move': {'object': name, 'offset': off}})
    else:
        skipped.append({'kind': 'moved', 'reason': 'no sibling: no row with two objects and no two rows under one parent'})
    arr = [(rid, n, m['modifier'], int(m['count'])) for rid in with_obj for n in by[rid] for m in objs[n].get('arrays') or [] if int(m.get('count', 0)) >= 2]
    multi = [rid for rid in with_obj if len(by[rid]) >= 2]
    if arr:
        rid, n, mod, count = rng.choice(prefer(arr, key=lambda c: c[0]))
        defects.append({'kind': 'array_missing', 'target': rid, 'array': {'object': n, 'modifier': mod, 'count': count - 1}})
    elif multi:
        rid = rng.choice(prefer(multi))
        defects.append({'kind': 'array_missing', 'target': rid, 'delete': [by[rid][-1]]})
    else:
        skipped.append({'kind': 'array_missing', 'reason': 'no repeated part (no fixed-count array, no row with two members)'})
    return {'defects': defects, 'skipped': skipped}

def proof_order(cell):
    """proof frame ids of a PARTS.md cell in written order, case kept (parentheses are notes)."""
    out = []
    for t in re.split('[,;\\s]+', re.sub('\\([^)]*\\)', ' ', str(cell or ''))):
        if re.search('[A-Za-z0-9]', t) and t not in out:
            out.append(t)
    return out

def frames_for(rows, defects, names, per_row=2):
    """the photo cameras every candidate is rendered from: the first `per_row` proof frames of each targeted row
    that exist in frames.json, sorted (the set does not tell which row was targeted)."""
    low = {n.lower(): n for n in names}
    by = {r['id']: r for r in rows}
    out = set()
    for d in defects:
        got = [low[f.lower()] for f in proof_order(by.get(d['target'], {}).get('proof', '')) if f.lower() in low]
        out.update(got[:per_row])
    return sorted(out)

def _blender(exe, blend, args, timeout=900):
    cmd = [str(exe), '-b', str(blend), '--python-exit-code', '1', '--python', str(PLANT), '--'] + [str(a) for a in args]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise RuntimeError(f'Blender not found ({exe}); pass --blender or set BLENDER')
    if p.returncode != 0:
        tail = (p.stderr or p.stdout or '').strip().splitlines()
        raise RuntimeError('plant_defects.py failed: ' + (tail[-1] if tail else f'exit {p.returncode}'))

def blender_inventory(exe):

    def run(blend, work):
        out = Path(work) / 'inventory.json'
        _blender(exe, blend, ['--inventory', out])
        return json.loads(out.read_text(encoding='utf-8'))
    return run

def blender_plant(exe):

    def run(blend, specs, work):
        spec = Path(work) / 'defects.json'
        spec.write_text(json.dumps(specs, indent=1), encoding='utf-8')
        _blender(exe, blend, ['--apply', spec])
        missing = [s['out'] for s in specs if not Path(s['out']).is_file()]
        if missing:
            raise RuntimeError(f'plant_defects.py wrote no copy for {len(missing)} defect(s)')
    return run

def evidence_render(exe, frames_json):
    import judge_evidence

    def run(blend, names, out_dir):
        return judge_evidence.render_with_blender(exe, blend, frames_json, names, out_dir)
    return run

def evidence_compose(photo, render, dest):
    import judge_evidence
    return judge_evidence._compose(Path(photo), Path(render), Path(dest), judge_evidence.DEFAULTS['sheet_height'])

def build(bdir, sheet_dir, work, seed, blender=None, inventory_fn=None, plant_fn=None, render_fn=None, compose_fn=None, frames_json=None):
    """plan, plant, render and write the blinded sheets -> dict (candidates in the shuffled order)."""
    import judge_evidence
    bdir, work, sheet_dir = (Path(bdir), Path(work), Path(sheet_dir))
    rows, probs = parts_gate.load(bdir)
    if rows is None:
        raise RuntimeError('; '.join(probs))
    blend = rc.newest_blend(bdir)
    if blend is None:
        raise RuntimeError(f'no .blend in {bdir} to plant defects in')
    frames_json = frames_json or judge_evidence.find_frames_json(bdir)
    if frames_json is None:
        raise RuntimeError('no raw/frames.json: planted copies are rendered from the photo cameras')
    photos = judge_evidence.photo_index(frames_json)
    exe = blender or os.environ.get('BLENDER') or 'blender'
    inv = (inventory_fn or blender_inventory(exe))(blend, work)
    pl = plan(rows, inv, bdir.name, seed)
    if not pl['defects']:
        raise RuntimeError('no defect can be planted: no PARTS.md row has an object in the .blend')
    frames = frames_for(rows, pl['defects'], list(photos))
    if not frames:
        raise RuntimeError('no proof frame of a targeted row is in raw/frames.json')
    cands = [{'token': rc.token(), 'kind': 'none', 'target': '', 'blend': str(blend)}]
    specs = []
    for d in pl['defects']:
        tok = rc.token()
        out = work / f'{tok}.blend'
        specs.append(dict(d, out=str(out)))
        cands.append({'token': tok, 'kind': d['kind'], 'target': d['target'], 'blend': str(out)})
    (plant_fn or blender_plant(exe))(blend, specs, work)
    random.Random(seed).shuffle(cands)
    render = render_fn or evidence_render(exe, frames_json)
    compose = compose_fn or evidence_compose
    sheet_dir.mkdir(parents=True, exist_ok=True)
    for c in cands:
        renders = render(c['blend'], frames, work / 'renders' / c['token'])
        c['sheets'] = []
        for k, f in enumerate(frames):
            tmp = work / 'sheets' / f"{c['token']}_{k}.jpg"
            tmp.parent.mkdir(parents=True, exist_ok=True)
            compose(photos[f], renders[f], tmp)
            dest = rc.strip_metadata(tmp, sheet_dir / f"{c['token']}_{k}.jpg")
            c['sheets'].append(str(dest))
    return {'blend': blend, 'rows': rows, 'plan': pl, 'frames': frames, 'candidates': cands, 'seed': seed}

def sheet_reply(obj_or_text):
    """-> (verdict, defect) of one sheet. An unreadable reply is a FAIL for the reason 'unreadable'."""
    obj = obj_or_text if isinstance(obj_or_text, dict) else rc.parse_reply(obj_or_text)
    if not isinstance(obj, dict):
        return ('FAIL', 'unreadable')
    v = str(obj.get('verdict', '')).strip().upper()
    d = re.sub('[\\s-]+', '_', str(obj.get('defect', '')).strip().lower())
    if v not in ('PASS', 'FAIL'):
        return ('FAIL', 'unreadable')
    if d not in pd_REASONS:
        d = 'other' if d else 'none' if v == 'PASS' else 'other'
    if v == 'FAIL' or d != 'none':
        return ('FAIL', 'other' if d == 'none' else d)
    return ('PASS', 'none')

def candidate_verdict(results):
    """sheets [(verdict, defect)] -> (verdict, reason): FAIL when any sheet fails; the most named reason wins,
    ties to the earlier sheet."""
    fails = [d for v, d in results if v == 'FAIL']
    if not fails:
        return ('PASS', 'none')
    best = max(fails, key=lambda d: (fails.count(d), -fails.index(d)))
    return ('FAIL', best)

def pd_score(cands):
    """-> (result, reasons, candidate records)."""
    out, reasons = ([], [])
    for c in cands:
        kind, verdict, said = (c['kind'], c.get('verdict'), c.get('said'))
        if kind == 'none':
            ok = verdict == 'PASS'
            if not ok:
                reasons.append(f"the real copy was failed ('{said}'): the reviewer does not tell the real model from planted ones, or the model has a defect")
        else:
            ok = verdict == 'FAIL' and said in ACCEPT[kind]
            if verdict != 'FAIL':
                reasons.append(f"planted '{kind}' on part '{c['target']}' was passed")
            elif not ok:
                reasons.append(f"planted '{kind}' on part '{c['target']}' was failed for '{said}', not {' or '.join(ACCEPT[kind])}")
        out.append({'token': c['token'], 'kind': kind, 'target': c.get('target', ''), 'accepted': list(ACCEPT.get(kind, ('none',))), 'verdict': verdict, 'said': said, 'ok': ok})
    if not any((c['kind'] == 'none' for c in cands)) or not any((c['kind'] != 'none' for c in cands)):
        reasons.append('not an audit: it needs the real copy and at least one planted copy')
    return ('PASSED' if not reasons else 'FAILED', reasons, out)

def pd_load(bdir):
    return rc.load_record(Path(bdir) / 'qa' / pd_RECORD, pd_SCHEMA)

def record_run(bdir, built, cands, reviewer, now=None):
    result, reasons, recs = pd_score(cands)
    blend = Path(built['blend'])
    rows = built['rows']
    run = {'when': round(now if now is not None else time.time(), 3), 'blend': blend.name, 'blend_sha1': rc.sha1(blend), 'blend_mtime': round(blend.stat().st_mtime, 3), 'pass_rows': sum((1 for r in rows if parts_gate.row_pass(r))), 'rows': len(rows), 'reviewer': reviewer, 'seed': built['seed'], 'frames': built['frames'], 'candidates': recs, 'skipped': built['plan']['skipped'], 'result': result, 'reasons': reasons}
    doc = pd_load(bdir) or {'schema': pd_SCHEMA, 'runs': []}
    doc['runs'].append(run)
    rc.write_record(Path(bdir) / 'qa' / pd_RECORD, doc)
    return run

def run_audit(bdir, url='', model='qa-judge', ask_fn=None, seed=None, timeout=120, slot_dir='', now=None, **build_kw):
    """the whole audit with the judge -> run record. rc.Unreachable propagates and nothing is recorded."""
    seed = secrets.randbits(32) if seed is None else int(seed)
    work = Path(tempfile.mkdtemp(prefix='pd_'))
    try:
        built = build(bdir, work / 'blind', work, seed, **build_kw)
        for c in built['candidates']:
            res = [sheet_reply(rc.ask_image(s, pd_SYSTEM, pd_PROMPT, url, model, timeout, slot_dir, ask_fn)) for s in c['sheets']]
            c['verdict'], c['said'] = candidate_verdict(res)
        return record_run(bdir, built, built['candidates'], f'judge:{model}', now)
    finally:
        shutil.rmtree(work, ignore_errors=True)

def pd_prepare(bdir, seed=None, **build_kw):
    """blinded sheets for a review session in <scene>/work/review/<id>/planted/; the key outside -> package dir."""
    seed = secrets.randbits(32) if seed is None else int(seed)
    pkg, keys = rc.review_dirs(bdir)
    pkg = pkg / 'planted'
    if pkg.exists():
        shutil.rmtree(pkg)
    work = keys / 'planted_work'
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    built = build(bdir, pkg, work, seed, **build_kw)
    (pkg / 'REVIEW.md').write_text('# Model review\n\nEach image is LEFT = a real photo, RIGHT = a 3D model from the same camera. Images that share a name before \'_\' are views of one model. Judge each model as PROMPT below says and write verdicts.json as {"<name before _>": {"verdict": "PASS|FAIL", "defect": "..."}}. Do not open any other file.\n\n' + pd_PROMPT + '\n', encoding='utf-8')
    key = {'schema': KEY_SCHEMA, 'blend': str(built['blend']), 'blend_sha1': rc.sha1(built['blend']), 'seed': seed, 'frames': built['frames'], 'plan': built['plan'], 'candidates': [{k: c[k] for k in ('token', 'kind', 'target')} for c in built['candidates']]}
    rc.write_record(keys / 'planted_key.json', key)
    for f in work.glob('*.blend'):
        f.unlink()
    return pkg

def score_session(bdir, verdicts_path, now=None):
    """a review session's verdicts.json against the key -> run record."""
    _pkg, keys = rc.review_dirs(bdir)
    key = rc.load_record(keys / 'planted_key.json', KEY_SCHEMA)
    if key is None:
        raise RuntimeError('no planted_key.json: run --prepare first')
    blend = rc.newest_blend(bdir)
    if blend is None or rc.sha1(blend) != key['blend_sha1']:
        raise RuntimeError('the .blend changed since --prepare: prepare and review again')
    verdicts = json.loads(Path(verdicts_path).read_text(encoding='utf-8'))
    cands = []
    for c in key['candidates']:
        v, d = sheet_reply(verdicts.get(c['token']) if isinstance(verdicts.get(c['token']), dict) else None)
        cands.append(dict(c, verdict=v, said=d))
    rows, _p = parts_gate.load(bdir)
    built = {'blend': blend, 'rows': rows or [], 'plan': key['plan'], 'frames': key['frames'], 'seed': key['seed']}
    return record_run(bdir, built, cands, 'session', now)

def required_pass_rows(n):
    """an audit at 0 PASS rows covers PASS 1-5, one at >= 5 covers 6-10, ..."""
    return EVERY * ((int(n) - 1) // EVERY) if n > 0 else 0

def pd_gate_lines(bdir, rows, mode='auto', fresh_slack=5.0):
    """(failures, warnings) of qa/planted_audit.json for the current PASS rows. mode off | auto | require."""
    if mode == 'off':
        return ([], [])
    passed = [r['id'] for r in rows if parts_gate.row_pass(r)]
    n = len(passed)
    if n == 0:
        return ([], [])
    doc = pd_load(bdir)
    runs = [r for r in (doc or {}).get('runs') or [] if isinstance(r, dict)]
    if not runs:
        msg = f'planted: {n} PASS part(s) and no planted-defect audit (qa/{pd_RECORD}; 360-visual-qa check 4, review_common.py planted)'
        return ([msg], []) if mode == 'require' else ([], [msg])
    last = max(runs, key=lambda r: float(r.get('when') or 0))
    kinds = [c.get('kind') for c in last.get('candidates') or []]
    if 'none' not in kinds or not any((k in KINDS for k in kinds)):
        return ([f'planted: the newest audit in qa/{pd_RECORD} is not an audit (it needs the real copy and a planted copy)'], [])
    if last.get('result') != 'PASSED':
        why = '; '.join((last.get('reasons') or ['result not PASSED'])[:3])
        return ([f"planted: reviewer audit FAILED ({why}): the PASS verdicts of {n} part(s) are void until the reviewer catches every planted defect ({', '.join(passed[:8])}{(', ...' if n > 8 else '')})"], [])
    fails = []
    blend = rc.newest_blend(bdir)
    if blend is not None:
        if last.get('blend_sha1') and last['blend_sha1'] != rc.sha1(blend):
            fails.append(f"planted: the newest audit is of {last.get('blend')}, not the newest .blend {blend.name}: audit the current version")
        elif float(last.get('when') or 0) < blend.stat().st_mtime - fresh_slack:
            fails.append(f'planted: the newest audit is older than {blend.name}: audit the current version')
    need = required_pass_rows(n)
    if int(last.get('pass_rows') or 0) < need:
        fails.append(f"planted: {n} PASS part(s) and the newest audit was run at {last.get('pass_rows')} PASS row(s); every {EVERY} parts need a new audit (run at >= {need} PASS rows)")
    return (fails, [])

def needed(bdir, rows, fresh_slack=5.0):
    """True when the gate would fail or warn on the audit (the gate then runs one, with a judge)."""
    f, w = pd_gate_lines(bdir, rows, 'require', fresh_slack)
    return bool(f or w)

def pd_main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('building_dir')
    ap.add_argument('--url', default='')
    ap.add_argument('--model', default='qa-judge')
    ap.add_argument('--timeout', type=float, default=120)
    ap.add_argument('--blender', default=os.environ.get('BLENDER') or 'blender')
    ap.add_argument('--seed', type=int)
    ap.add_argument('--prepare', action='store_true', help='write blinded sheets for a review session')
    ap.add_argument('--score', help='verdicts.json from that session')
    a = ap.parse_args(argv)
    try:
        if a.prepare:
            print(f'planted_defects: package {pd_prepare(a.building_dir, a.seed, blender=a.blender)}')
            return 0
        if a.score:
            run = score_session(a.building_dir, a.score)
        elif a.url:
            run = run_audit(a.building_dir, a.url, a.model, seed=a.seed, timeout=a.timeout, blender=a.blender)
        else:
            ap.error('give --url, --prepare or --score')
    except rc.Unreachable as exc:
        print(f'planted_defects: judge unreachable ({exc}); nothing recorded')
        return 2
    except RuntimeError as exc:
        print(f'planted_defects: {exc}')
        return 2
    print(f"planted_defects: {run['result']} ({len(run['candidates'])} copies, skipped {[s['kind'] for s in run['skipped']]})")
    for r in run['reasons']:
        print('  ' + r)
    return 0 if run['result'] == 'PASSED' else 1


import types as _fold_types

_VIEWS = {'visual_judge': {'DEFAULT_FAIL_RATIO': 'DEFAULT_FAIL_RATIO', 'DEFAULT_SEED': 'DEFAULT_SEED', 'Image': 'Image', 'MAX_SIDE': 'MAX_SIDE', 'MODEL_UNAVAILABLE_HTTP': 'MODEL_UNAVAILABLE_HTTP', 'MODES': 'MODES', 'ModelUnavailable': 'ModelUnavailable', 'NOTE_FILE': 'NOTE_FILE', 'PROMPT': 'PROMPT', 'Path': 'Path', 'SYSTEM': 'SYSTEM', 'Unreachable': 'vj_Unreachable', '_content': '_content', '_false': '_false', '_finish': '_finish', 'apply_to_report': 'apply_to_report', 'argparse': 'argparse', 'ask': 'ask', 'base64': 'base64', 'colour_delta': 'colour_delta', 'complete': 'complete', 'delta_text': 'delta_text', 'frame_verdict': 'frame_verdict', 'http_failure': 'http_failure', 'image_data_url': 'image_data_url', 'io': 'io', 'json': 'json', 'judge_building': 'judge_building', 'judge_sheets': 'judge_sheets', 'load_prompt': 'load_prompt', 'main': 'vj_main', 'os': 'os', 'parse_reply': 'vj_parse_reply', 're': 're', 'report_lines': 'report_lines', 'socket': 'socket', 'sys': 'sys', 'urllib': 'urllib', 'write_note': 'write_note'}, 'judge_evidence': {'DEFAULTS': 'DEFAULTS', 'EXCLUDE_NAME': 'EXCLUDE_NAME', 'GAP': 'GAP', 'HERE': 'HERE', 'OWNED': 'OWNED', 'Path': 'Path', 'REASONS': 'REASONS', 'RENDER_CAMS': 'RENDER_CAMS', 'SBS_DIR': 'SBS_DIR', 'SKILLS': 'SKILLS', '_STAGED': 'je__STAGED', '_compose': '_compose', '_exclusion_problem': '_exclusion_problem', '_panel_stats': '_panel_stats', '_safe': '_safe', '_sha256': '_sha256', 'alignment_badness': 'alignment_badness', 'build_evidence': 'build_evidence', 'choose_frames': 'choose_frames', 'find_alignment': 'find_alignment', 'find_frames_json': 'find_frames_json', 'hashlib': 'hashlib', 'json': 'json', 'load_exclusions': 'load_exclusions', 'load_metrics': 'load_metrics', 'model_panel_box': 'model_panel_box', 'newest_blend': 'newest_blend', 'os': 'os', 'photo_index': 'photo_index', 'render_with_blender': 'render_with_blender', 'scene_root': 'je_scene_root', 'sheet_problem': 'sheet_problem', 'shutil': 'shutil', 'silhouette_cover': 'silhouette_cover', 'silhouette_stats': 'silhouette_stats', 'subprocess': 'subprocess', 'sys': 'sys', 'verify_sheet': 'verify_sheet'}, 'blind_naming': {'ARTICLES': 'ARTICLES', 'FIGURE_FAILS': 'FIGURE_FAILS', 'GENERIC': 'GENERIC', 'MAX_ALTERNATIVES': 'MAX_ALTERNATIVES', 'PROMPT': 'bn_PROMPT', 'Path': 'Path', 'RECORD': 'RECORD', 'SCHEMA': 'SCHEMA', 'SYN_PROMPT': 'SYN_PROMPT', 'SYN_SYSTEM': 'SYN_SYSTEM', 'SYSTEM': 'bn_SYSTEM', 'add_attempt': 'add_attempt', 'alternatives': 'alternatives', 'argparse': 'argparse', 'attempt_for': 'attempt_for', 'blind_copy': 'blind_copy', 'closeup_path': 'closeup_path', 'consecutive_fails': 'consecutive_fails', 'gate_lines': 'gate_lines', 'head': 'head', 'json': 'json', 'judge_synonym': 'judge_synonym', 'load': 'load', 'main': 'bn_main', 'name_part': 'name_part', 'naming_request': 'naming_request', 'needs_naming': 'needs_naming', 'normalise': 'normalise', 'noun_match': 'noun_match', 'parts_gate': 'parts_gate', 'prepare': 'prepare', 'rc': 'rc', 're': 're', 'run': 'run', 'said_noun': 'said_noun', 'score': 'score', 'shutil': 'shutil', 'singular': 'singular', 'sys': 'sys', 'tempfile': 'tempfile', 'time': 'time'}, 'planted_defects': {'ACCEPT': 'ACCEPT', 'EVERY': 'EVERY', 'KEY_SCHEMA': 'KEY_SCHEMA', 'KINDS': 'KINDS', 'PLANT': 'PLANT', 'PROMPT': 'pd_PROMPT', 'Path': 'Path', 'REASONS': 'pd_REASONS', 'RECORD': 'pd_RECORD', 'SCALE': 'SCALE', 'SCHEMA': 'pd_SCHEMA', 'SYSTEM': 'pd_SYSTEM', '_blender': '_blender', '_box': '_box', '_parent': '_parent', 'argparse': 'argparse', 'blender_inventory': 'blender_inventory', 'blender_plant': 'blender_plant', 'build': 'build', 'candidate_verdict': 'candidate_verdict', 'evidence_compose': 'evidence_compose', 'evidence_render': 'evidence_render', 'frames_for': 'frames_for', 'gate_lines': 'pd_gate_lines', 'json': 'json', 'load': 'pd_load', 'main': 'pd_main', 'needed': 'needed', 'os': 'os', 'parts_gate': 'parts_gate', 'plan': 'plan', 'prepare': 'pd_prepare', 'proof_order': 'proof_order', 'random': 'random', 'rc': 'rc', 're': 're', 'record_run': 'record_run', 'required_pass_rows': 'required_pass_rows', 'run_audit': 'run_audit', 'score': 'pd_score', 'score_session': 'score_session', 'secrets': 'secrets', 'sheet_reply': 'sheet_reply', 'shutil': 'shutil', 'subprocess': 'subprocess', 'sys': 'sys', 'tempfile': 'tempfile', 'time': 'time'}}

class _FoldView(_fold_types.ModuleType):
    def __getattribute__(self, name):
        if name == "_map" or name.startswith("__"):
            return _fold_types.ModuleType.__getattribute__(self, name)
        mapping = _fold_types.ModuleType.__getattribute__(self, "_map")
        if name in mapping:
            return globals()[mapping[name]]
        raise AttributeError(name)

    def __setattr__(self, name, value):
        if name == "_map" or name.startswith("__"):
            _fold_types.ModuleType.__setattr__(self, name, value)
            return
        mapping = _fold_types.ModuleType.__getattribute__(self, "_map")
        if name in mapping:
            globals()[mapping[name]] = value
            return
        raise AttributeError(name)

    def __dir__(self):
        return sorted(_fold_types.ModuleType.__getattribute__(self, "_map"))

def _publish_folded(name, mapping):
    mod = _FoldView(name)
    mod._map = mapping
    mod.__file__ = __file__
    sys.modules[name] = mod

for _folded_name, _folded_map in _VIEWS.items():
    _publish_folded(_folded_name, _folded_map)

def main(argv=None):
    """judge, blind-naming, or planted. The checks themselves are unchanged."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print("usage: review_common.py judge | blind-naming | planted [args]")
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "judge":
        return vj_main(rest)
    if cmd == "blind-naming":
        return bn_main(rest)
    if cmd == "planted":
        return pd_main(rest)
    print("review_common: first argument is judge, blind-naming or planted")
    return 2

if __name__ == "__main__":
    sys.exit(main())
