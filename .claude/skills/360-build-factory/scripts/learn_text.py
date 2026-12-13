#!/usr/bin/env python3
"""learn_text.py - shared text, lock and PNG helpers for the factory's learning stores.

Stdlib only. Lessons, the parts library and the training log all scrub the same way, so a
building id, a path, a host or a coordinate cannot survive in one store and leak from another.
"""
import json
import os
import re
import socket
import struct
import time
import zlib
from contextlib import contextmanager
from pathlib import Path

PART_WORDS = (
    "downpipe", "gutter", "railing", "chimney", "opening", "window", "door", "roof", "wall",
    "floor", "ceiling", "porch", "stair", "fence", "hood", "sill", "lintel", "frame", "eave",
    "ridge", "tile", "vent", "board", "post", "trim", "shell", "arch", "gate", "attachment",
    "outline",
)
GENERIC_PARTS = {
    "section", "grid", "critic", "fit", "sbs", "walk", "closeup", "handoff", "blend", "gate",
    "qa", "invalid", "mesh", "alignment", "building", "photos", "colour", "color", "part",
    "lock", "outline",
}
GENERIC_NAMES = {
    "house", "barn", "shed", "building", "room", "wall", "roof", "door", "window", "gate",
    "porch", "tower", "school", "shop", "garage", "hut", "hall", "shell", "home", "arch",
}
_COLOURS = (
    "red", "blue", "green", "grey", "gray", "white", "black", "brown", "yellow", "orange",
    "beige", "tan", "pink",
)
_FILE_RE = re.compile(r"\b[\w./\\-]+\.(?:jpg|jpeg|png|webp|blend|py|json|md|txt|exr)\b", re.I)
_WIN_RE = re.compile(r"[A-Za-z]:\\[^\s\"']+")
_UNIX_RE = re.compile(r"(?:/~?|/)(?:[\w.+~@-]+/)+[\w.+~@-]*")
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_COORD_RE = re.compile(r"\b-?\d{1,3}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}\b")
_LAT_RE = re.compile(r"(?i)\b(?:lat|lon|latitude|longitude)\s*[:=]?\s*-?\d+(?:\.\d+)?")
_SUFFIX_RE = re.compile(r"_(left|right|front|back|north|south|east|west|n|s|e|w|a|b|c|\d+)$")


def tokens(text):
    return set(re.findall(r"[a-z]{3,}", (text or "").lower()))


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def approx_tokens(text):
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def clip(text, limit):
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit - 3].rstrip() + "..."


def runtime_forbid():
    """Host and account names from this process. Never written into a lesson or an export."""
    bad = []
    host = socket.gethostname()
    if host and host.lower() not in ("localhost", "localhost.localdomain"):
        bad.append(host)
    user = os.environ.get("USER") or os.environ.get("USERNAME") or ""
    if len(user) >= 3 and user.lower() not in ("user", "admin", "test", "root"):
        bad.append(user)
    return bad


def row_forbid(row, keep_id=False):
    bad = list(runtime_forbid())
    if not row:
        return bad
    ident = str(row.get("id") or "").strip()
    if ident and not keep_id:
        bad.append(ident)
    name = str(row.get("name") or "").strip()
    if name and name.lower() not in GENERIC_NAMES:
        bad.append(name)
        for piece in re.split(r"\s+", name):
            if len(piece) >= 4 and piece.lower() not in GENERIC_NAMES:
                bad.append(piece)
    return bad


def scrub(text, forbid=(), code=False):
    """Drop paths, coordinates, hosts and forbid-listed names. `code` replaces a path with quotes."""
    if text is None:
        return ""
    text = str(text)
    rep = '""' if code else ""
    text = _FILE_RE.sub(rep, text)
    text = _WIN_RE.sub(rep, text)
    text = _UNIX_RE.sub(rep, text)
    text = _EMAIL_RE.sub("", text)
    text = _IP_RE.sub("", text)
    text = _COORD_RE.sub("", text)
    text = _LAT_RE.sub("", text)
    for tok in forbid or ():
        if tok is None:
            continue
        word = str(tok).strip()
        if len(word) < 3:
            continue
        text = re.sub(r"(?i)(?<!\w)" + re.escape(word) + r"(?!\w)", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def scrub_obj(value, forbid=()):
    """Scrub every string in a JSON-like value. Numbers and bools stay."""
    if isinstance(value, str):
        return scrub(value, forbid)
    if isinstance(value, dict):
        return {str(k): scrub_obj(v, forbid) for k, v in value.items()
                if str(k).lower() not in ("path", "host", "user", "exif", "gps", "lat", "lon",
                                           "latitude", "longitude", "building", "building_id", "source_path")}
    if isinstance(value, list):
        return [scrub_obj(v, forbid) for v in value]
    return value


def part_type_of(part, saw=""):
    """A short generic type. The part field wins; the judge sentence fills in colour/alignment labels."""
    part_l = re.sub(r"^(b|r)\d+_", "", str(part or "").lower())
    for word in PART_WORDS:
        if word == "gate":
            continue
        if re.search(r"\b%s\b" % word, part_l):
            return word
    text = ("%s %s" % (part or "", saw or "")).lower()
    for word in PART_WORDS:
        if re.search(r"\b%ss?\b" % word, text):
            return word
    words = re.sub(r"[^a-z0-9]+", " ", part_l).split()
    if words and words[0] not in GENERIC_PARTS and len(words[0]) > 2:
        return words[0][:32]
    return "part"


def type_of_function(name):
    n = str(name or "").lower()
    n = re.sub(r"^(build|make|add|create)_", "", n)
    prev = None
    while prev != n:
        prev = n
        n = _SUFFIX_RE.sub("", n)
    for word in PART_WORDS:
        if word == n or word in n.split("_"):
            return word
    return n[:32] or "part"


def category_of(saw, part=""):
    """Coarse bucket. The stored defect is still the judge's own words."""
    t = ("%s %s" % (saw or "", part or "")).lower()
    if "misalign" in t or "not aligned" in t or re.search(r"\balign", t):
        return "alignment"
    if "float" in t:
        return "floating"
    if any(w in t for w in ("roughness", "metallic", "shiny", "matte")):
        return "material"
    if "colour" in t or "color" in t or any(re.search(r"\b%s\b" % c, t) for c in _COLOURS):
        return "colour"
    if any(w in t for w in ("scale", "too big", "too small", "proportion", "too wide", "too tall")):
        return "scale"
    if "missing" in t or "absent" in t or "gap" in t:
        return "missing"
    return "shape"


def relativize(text, root):
    if not text or not root:
        return text or ""
    return str(text).replace(str(root), ".")


@contextmanager
def file_lock(path):
    """Short exclusive lock next to `path`. A lock older than 15 s is stale and is removed."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    fd = None
    for _ in range(80):
        try:
            if lock.exists():
                try:
                    stale = time.time() - lock.stat().st_mtime > 15
                except OSError:
                    stale = False
                if stale:
                    try:
                        lock.unlink()
                    except OSError:
                        pass
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            time.sleep(0.025)
    else:
        raise TimeoutError("learn store is locked: %s" % lock.name)
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
        try:
            lock.unlink()
        except OSError:
            pass


def load_jsonl(path):
    path = Path(path)
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def save_jsonl(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in rows)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(data, encoding="utf-8")
    os.replace(str(tmp), str(path))


def _png_chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def write_png(path, width, height, rgb):
    """RGB PNG with IHDR, IDAT and IEND only. No text chunks and no EXIF."""
    if isinstance(rgb, tuple):
        pixel = bytes(int(max(0, min(255, c))) for c in rgb)
        raw_rows = b"".join(b"\x00" + pixel * width for _ in range(height))
    else:
        raw_rows = b"".join(b"\x00" + rgb[y * width * 3:(y + 1) * width * 3] for y in range(height))
    ihdr = struct.pack(">IIBBBBB", int(width), int(height), 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", zlib.compress(raw_rows)) + _png_chunk(b"IEND", b"")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(png)
    return png


def iter_png_chunks(blob):
    if not blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return
    i = 8
    while i + 12 <= len(blob):
        length = struct.unpack(">I", blob[i:i + 4])[0]
        tag = blob[i + 4:i + 8]
        data = blob[i + 8:i + 8 + length]
        i += 12 + length
        yield tag, data
        if tag == b"IEND":
            break


def strip_png(blob):
    """Keep the image. Drop tEXt, zTXt, iTXt, eXIf and every other ancillary chunk."""
    if not blob or not blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    keep = {b"IHDR", b"PLTE", b"IDAT", b"IEND"}
    out = [b"\x89PNG\r\n\x1a\n"]
    saw_idat = False
    for tag, data in iter_png_chunks(blob):
        if tag in keep:
            out.append(_png_chunk(tag, data))
            if tag == b"IDAT":
                saw_idat = True
    if not saw_idat:
        return None
    return b"".join(out)


def png_with_text(width, height, rgb, key, value):
    """Test helper: a PNG plus one tEXt chunk. Export and harvest must drop that chunk."""
    pixel = bytes(int(max(0, min(255, c))) for c in rgb)
    raw_rows = b"".join(b"\x00" + pixel * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", int(width), int(height), 8, 2, 0, 0, 0)
    text = key.encode("latin-1") + b"\x00" + value.encode("latin-1")
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", zlib.compress(raw_rows))
            + _png_chunk(b"tEXt", text) + _png_chunk(b"IEND", b""))


def clean_image(src, dest, swatch=(140, 140, 140)):
    """Write a small PNG at dest. EXIF and PNG text chunks do not survive. A JPEG is not copied."""
    dest = Path(dest)
    blob = b""
    if src:
        try:
            blob = Path(src).read_bytes()
        except OSError:
            blob = b""
    if blob.startswith(b"\x89PNG"):
        stripped = strip_png(blob)
        if stripped:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(stripped)
            return "png"
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(blob)).convert("RGB")
        im.thumbnail((128, 128))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        stripped = strip_png(buf.getvalue()) or buf.getvalue()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(stripped)
        return "png"
    except Exception:
        pass
    write_png(dest, 8, 8, swatch)
    return "swatch"
