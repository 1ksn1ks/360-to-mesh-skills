"""Image files for the view evidence (research note section 17.3).

    img = read_image(path)          # float array (H, W, 3) in [0, 1], sRGB as stored
    write_png(path, img)            # 8-bit RGB (or grey for a 2D array)
    small = downscale(img, k)       # integer block mean

PNG is read and written with the standard library (zlib): 8- and 16-bit grey, grey + alpha, RGB, RGBA and
palette images, non-interlaced. `.npy` arrays are read with numpy. Any other format (JPEG, TIFF, ...) goes
through Pillow (MIT-CMU), which is optional and imported only inside `_read_pillow`. numpy only otherwise.
"""
import struct
import zlib

import numpy as np

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


class ImageError(ValueError):
    """An image that cannot be read."""


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def _unfilter(raw, h, stride, bpp):
    """Undo the five PNG scanline filters. Filters 0-3 are vectorised per row; Paeth runs per byte."""
    out = np.zeros((h, stride), np.uint8)
    prev = np.zeros(stride, np.int32)
    pos = 0
    for y in range(h):
        if pos + 1 + stride > len(raw):
            raise ImageError("PNG data is truncated")
        ft = raw[pos]
        line = np.frombuffer(raw, np.uint8, stride, pos + 1).astype(np.int32)
        pos += 1 + stride
        if ft == 0:
            cur = line
        elif ft == 1:
            cur = line.copy()
            for i in range(bpp, stride, bpp):
                cur[i:i + bpp] = (cur[i:i + bpp] + cur[i - bpp:i]) & 255
        elif ft == 2:
            cur = (line + prev) & 255
        elif ft == 3:
            cur = line.copy()
            cur[:bpp] = (line[:bpp] + (prev[:bpp] >> 1)) & 255
            for i in range(bpp, stride, bpp):
                cur[i:i + bpp] = (line[i:i + bpp] + ((cur[i - bpp:i] + prev[i:i + bpp]) >> 1)) & 255
        elif ft == 4:
            cur = line.copy()
            pl = prev.tolist()
            cl = cur.tolist()
            for i in range(stride):
                a = cl[i - bpp] if i >= bpp else 0
                c = pl[i - bpp] if i >= bpp else 0
                cl[i] = (cl[i] + _paeth(a, pl[i], c)) & 255
            cur = np.asarray(cl, np.int32)
        else:
            raise ImageError(f"PNG filter type {ft} is invalid")
        out[y] = cur
        prev = cur
    return out


def read_png(path):
    """PNG -> float (H, W, 3) in [0, 1]. Alpha is dropped (composited on nothing: the colour is kept)."""
    try:
        data = open(path, "rb").read()
    except OSError as e:
        raise ImageError(f"cannot read {path}: {e}") from None
    if not data.startswith(PNG_MAGIC):
        raise ImageError(f"{path}: not a PNG file")
    pos, ihdr, idat, plte = 8, None, [], None
    while pos + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if len(body) < n:
            raise ImageError(f"{path}: chunk {kind!r} is truncated")
        if kind == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"PLTE":
            plte = np.frombuffer(body, np.uint8).reshape(-1, 3)
        elif kind == b"IEND":
            break
        pos += 12 + n
    if ihdr is None or not idat:
        raise ImageError(f"{path}: no IHDR or IDAT chunk")
    w, h, depth, ctype, _, _, interlace = ihdr
    if w == 0 or h == 0:
        raise ImageError(f"{path}: empty image")
    if ctype not in _CHANNELS or depth not in (8, 16) or (ctype == 3 and depth != 8):
        raise ImageError(f"{path}: colour type {ctype} at {depth} bits is not supported (use 8 or 16 bits)")
    if interlace:
        raise ImageError(f"{path}: interlaced PNG is not supported")
    try:
        raw = zlib.decompress(b"".join(idat))
    except zlib.error as e:
        raise ImageError(f"{path}: broken PNG data ({e})") from None
    ch = _CHANNELS[ctype]
    bpp = ch * depth // 8
    px = _unfilter(raw, h, w * bpp, bpp)
    if depth == 16:
        a = px.reshape(h, w * ch, 2).astype(np.uint32)
        a = ((a[..., 0] << 8) | a[..., 1]).reshape(h, w, ch) / 65535.0
    else:
        a = px.reshape(h, w, ch) / 255.0
    if ctype == 3:
        if plte is None:
            raise ImageError(f"{path}: palette image without PLTE")
        idx = px.reshape(h, w).astype(int)
        if idx.max() >= len(plte):
            raise ImageError(f"{path}: palette index out of range")
        return plte[idx] / 255.0
    if ch in (1, 2):
        return np.repeat(a[..., :1], 3, axis=2)
    return a[..., :3]


def _chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def write_png(path, img):
    """float [0, 1] (H, W) or (H, W, 3) -> 8-bit PNG (filter 0, zlib level 6)."""
    a = np.asarray(img, float)
    grey = a.ndim == 2
    a = np.clip(np.round(a * 255.0), 0, 255).astype(np.uint8)
    h, w = a.shape[:2]
    rows = a.reshape(h, -1)
    raw = np.concatenate([np.zeros((h, 1), np.uint8), rows], axis=1).tobytes()
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 0 if grey else 2, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(PNG_MAGIC + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 6)) + _chunk(b"IEND", b""))


def _read_pillow(path):
    try:
        from PIL import Image                                  # optional (MIT-CMU), only for non-PNG formats
    except ImportError:
        raise ImageError(f"{path}: this format needs Pillow (pip install pillow); PNG and .npy need nothing") \
            from None
    try:
        with Image.open(path) as im:
            return np.asarray(im.convert("RGB"), float) / 255.0
    except (OSError, ValueError) as e:
        raise ImageError(f"cannot read {path}: {e}") from None


def read_image(path):
    """Any image as float (H, W, 3) in [0, 1]."""
    p = str(path)
    low = p.lower()
    if low.endswith(".png"):
        img = read_png(p)
    elif low.endswith(".npy"):
        try:
            img = np.load(p, allow_pickle=False).astype(float)
        except (OSError, ValueError) as e:
            raise ImageError(f"cannot read {p}: {e}") from None
        if img.ndim == 2:
            img = np.repeat(img[..., None], 3, axis=2)
        if img.max(initial=0.0) > 1.0:
            img = img / 255.0
    else:
        img = _read_pillow(p)
    if img.ndim != 3 or img.shape[2] < 3 or img.shape[0] < 2 or img.shape[1] < 2:
        raise ImageError(f"{p}: not an (H, W, 3) image")
    img = img[..., :3]
    if not np.all(np.isfinite(img)):
        raise ImageError(f"{p}: non-finite pixel values")
    return img


def downscale(img, k):
    """Integer block mean by k (the image is cropped to a multiple of k first)."""
    k = int(k)
    if k <= 1:
        return img
    h, w = (img.shape[0] // k) * k, (img.shape[1] // k) * k
    a = img[:h, :w]
    return a.reshape(h // k, k, w // k, k, -1).mean(axis=(1, 3))
