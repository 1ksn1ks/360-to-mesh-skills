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
Standard library only (the judge call itself is visual_judge.py's).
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
from newest_blend import find as newest_blend  # noqa: E402,F401  (planted_defects.py reads it from here)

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
