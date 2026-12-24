#!/usr/bin/env python3
"""grid.py - project a numbered 1 m x 1 m metric grid for a wall plane onto an ORIGINAL photo.

Usage:
  grid.py --frames frames.json --frame f0042 --wall wall_south.json --out qa/grid_south_f0042.jpg
          [--step 1.0] [--image PATH]

wall.json: {"origin":[x,y,z], "u":[..], "v":[..], "width":m, "height":m}
Numbers along the left and bottom edges are metres from the wall origin (u horizontal, v up).
The source photo is never modified; the overlay is written to --out. Requires numpy, Pillow.
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from frame import load_frames, project  # noqa: E402


def draw_grid(img, f, wall, step=1.0):
    o = np.array(wall["origin"], float)
    u = np.array(wall["u"], float)
    v = np.array(wall["v"], float)
    u /= np.linalg.norm(u)
    v /= np.linalg.norm(v)
    W, H = float(wall["width"]), float(wall["height"])
    d = ImageDraw.Draw(img, "RGBA")
    lw = max(2, img.width // 900)
    fs = None

    def P(a, b):
        px, z = project(f, [o + u * a + v * b])
        return (float(px[0][0]), float(px[0][1])), float(z[0])

    def line(p, q, col):
        (a, za), (b, zb) = p, q
        if za > 0.05 and zb > 0.05:
            d.line([a, b], fill=col, width=lw)

    n_u = int(round(W / step))
    n_v = int(round(H / step))
    for i in range(n_u + 1):
        line(P(i * step, 0), P(i * step, H), (255, 255, 0, 200))
    for j in range(n_v + 1):
        line(P(0, j * step), P(W, j * step), (0, 255, 255, 200))
    # outline of the wall in red
    for a, b in (((0, 0), (W, 0)), ((W, 0), (W, H)), ((W, H), (0, H)), ((0, H), (0, 0))):
        line(P(*a), P(*b), (255, 0, 0, 255))
    # labels: u along the bottom, v along the left
    for i in range(n_u + 1):
        (x, y), z = P(i * step, 0)
        if z > 0.05:
            d.text((x + 3, y + 3), f"u{i * step:g}", fill=(255, 255, 0, 255), font=fs)
    for j in range(n_v + 1):
        (x, y), z = P(0, j * step)
        if z > 0.05:
            d.text((x + 3, y - 12), f"v{j * step:g}", fill=(0, 255, 255, 255), font=fs)
    return img


def _grid_main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frames", required=True)
    ap.add_argument("--frame", required=True, help="frame name in frames.json")
    ap.add_argument("--wall", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--step", type=float, default=1.0, help="grid pitch in metres (default 1.0)")
    ap.add_argument("--image", help="override the photo path")
    a = ap.parse_args(argv)
    frames = load_frames(a.frames)
    f = frames[a.frame]
    with open(a.wall, "r", encoding="utf-8") as fh:
        wall = json.load(fh)
    img = Image.open(a.image or f["file"]).convert("RGB")
    out = draw_grid(img, f, wall, a.step)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    out.save(a.out, quality=92)
    print("wrote", a.out)
    return 0




# --- curved parents (was curved_grid.py). numpy and Pillow only.
import math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from frame import camera_center
DOME_PIECES = 64
OFF_SURFACE_M = 0.1
GRAZING_COS = math.cos(math.radians(80))
MAX_PX = 4000

class SurfaceError(ValueError):
    """a surface, a point or a reading this tool refuses."""

def _vec(v, what):
    v = np.asarray(v, float)
    if v.shape != (3,) or not np.isfinite(v).all():
        raise SurfaceError('{}: give three numbers'.format(what))
    return v

class Surface:
    """a surface of revolution made of frusta: points (r_i, z_i) along an axis."""

    def __init__(self, d):
        kind = d.get('type')
        self.c = _vec(d.get('center'), 'center')
        a = _vec(d.get('axis', (0, 0, 1)), 'axis')
        if np.linalg.norm(a) < 1e-09:
            raise SurfaceError('axis: length 0')
        self.a = a / np.linalg.norm(a)
        if kind in ('cylinder', 'dome'):
            r = float(d.get('radius', 0))
            if not (math.isfinite(r) and r > 0):
                raise SurfaceError('radius must be > 0, got {}'.format(d.get('radius')))
        if kind == 'cylinder':
            z0, z1 = (float(v) for v in d.get('z_range', (0, 0)))
            p = [[r, z0], [r, z1]]
        elif kind == 'dome':
            h = float(d.get('height', r))
            if not (math.isfinite(h) and h > 0):
                raise SurfaceError('height must be > 0')
            t = np.linspace(0, math.pi / 2, DOME_PIECES + 1)
            p = np.stack([r * np.cos(t), h * np.sin(t)], 1)
            p[-1, 0] = 0.0
        elif kind == 'revolve':
            p = d.get('profile', [])
        else:
            raise SurfaceError('type must be cylinder, dome or revolve, got {!r}'.format(kind))
        p = np.asarray(p, float)
        if p.ndim != 2 or p.shape[1] != 2 or len(p) < 2 or (not np.isfinite(p).all()):
            raise SurfaceError('the profile needs at least two [r, z] rows')
        if (p[:, 0] < 0).any() or p[:, 0].max() <= 0:
            raise SurfaceError('radii must be >= 0 and not all 0')
        L = np.linalg.norm(np.diff(p, axis=0), axis=1)
        if (L < 1e-09).any() or (kind == 'cylinder' and p[1, 1] <= p[0, 1]):
            raise SurfaceError('an empty height range or a repeated profile row')
        self.p, self.L, self.S = (p, L, np.r_[0.0, np.cumsum(L)])
        x = np.asarray(d.get('zero_dir') or ((1.0, 0, 0) if abs(self.a[0]) < 0.9 else (0, 1.0, 0)), float)
        x = x - x @ self.a * self.a
        if np.linalg.norm(x) < 1e-06:
            raise SurfaceError('zero_dir is along the axis')
        self.x = x / np.linalg.norm(x)
        self.y = np.cross(self.a, self.x)
        self.arc = None
        if d.get('arc_deg') is not None:
            lo, hi = (float(v) for v in d['arc_deg'])
            if not 0 < hi - lo <= 360:
                raise SurfaceError('arc_deg: give [from, to] with 0 < to - from <= 360')
            self.arc = (lo, hi)
        if d.get('side', 'outside') not in ('outside', 'inside'):
            raise SurfaceError('side must be outside or inside')
        self.sgn = 1.0 if d.get('side', 'outside') == 'outside' else -1.0

    def in_arc(self, deg):
        if self.arc is None:
            return np.ones(np.shape(deg), bool)
        return (np.asarray(deg) - self.arc[0]) % 360.0 <= self.arc[1] - self.arc[0] + 1e-06

    def _profile(self, s):
        s = np.asarray(s, float)
        i = np.clip(np.searchsorted(self.S, s, side='right') - 1, 0, len(self.L) - 1)
        t = ((s - self.S[i]) / self.L[i])[..., None]
        return (self.p[i] * (1 - t) + self.p[i + 1] * t, i)

    def point(self, deg, s):
        """(3D points, outward-from-the-material normals) at angle deg and meridian length s."""
        rz, i = self._profile(s)
        t = np.radians(np.asarray(deg, float))
        e = np.cos(t)[..., None] * self.x + np.sin(t)[..., None] * self.y
        d = (self.p[i + 1] - self.p[i]) / self.L[i][..., None]
        up = np.sign(self.p[-1, 1] - self.p[0, 1]) or 1.0
        n = up * self.sgn * (d[..., 1:2] * e - d[..., 0:1] * self.a)
        return (self.c + rz[..., 0:1] * e + rz[..., 1:2] * self.a, n)

    def from_chart(self, x, s, a0):
        """chart metres -> (deg, 3D, normal); SurfaceError outside the surface."""
        if not -1e-09 <= s <= self.S[-1] + 1e-09:
            raise SurfaceError('s = {:.3f} m is off the surface (0..{:.3f})'.format(s, self.S[-1]))
        s = min(max(s, 0.0), self.S[-1])
        r = float(self._profile(s)[0][0])
        if abs(x) > math.pi * r + 1e-06:
            raise SurfaceError('x = {:.3f} m is more than half way round (radius {:.3f} m at s = {:.3f})'.format(x, r, s))
        deg = a0 + (self.sgn * math.degrees(x / r) if r > 1e-09 else 0.0)
        if not self.in_arc(deg):
            raise SurfaceError('angle {:.1f} deg is outside arc_deg {}'.format(deg, list(self.arc)))
        X, n = self.point(deg, s)
        return (deg, X, n)

    def to_chart(self, X, a0, tol=OFF_SURFACE_M):
        """3D point -> (x, s, deg, distance to the surface); SurfaceError when farther than tol."""
        q = _vec(X, 'point') - self.c
        r, z = (math.hypot(q @ self.x, q @ self.y), float(q @ self.a))
        d = np.diff(self.p, axis=0)
        t = np.clip((((r, z) - self.p[:-1]) * d).sum(1) / self.L ** 2, 0, 1)
        near = self.p[:-1] + t[:, None] * d
        dist = np.hypot(near[:, 0] - r, near[:, 1] - z)
        i = int(dist.argmin())
        deg = math.degrees(math.atan2(q @ self.y, q @ self.x))
        if dist[i] > tol or not self.in_arc(deg):
            raise SurfaceError('the point is {:.2f} m off the surface'.format(dist[i]) if dist[i] > tol else 'angle {:.1f} deg is outside arc_deg {}'.format(deg, list(self.arc)))
        s = float(self.S[i] + t[i] * self.L[i])
        off = (deg - a0 + 180.0) % 360.0 - 180.0
        return (self.sgn * math.radians(off) * float(near[i, 0]), s, deg, float(dist[i]))

    def first_hit(self, C, D):
        """nearest hit along rays C + t D (N x 3): (t, s, deg), inf where the ray misses. Exact per frustum."""
        D = np.asarray(D, float)
        o = np.asarray(C, float) - self.c
        dz, dx, dy = (D @ self.a, D @ self.x, D @ self.y)
        oz, ox, oy = (o @ self.a, o @ self.x, o @ self.y)
        best, bs, bd = (np.full(len(D), np.inf), np.zeros(len(D)), np.zeros(len(D)))
        for i in range(len(self.L)):
            (r0, z0), (r1, z1) = (self.p[i], self.p[i + 1])
            if abs(z1 - z0) < 1e-09:
                with np.errstate(divide='ignore', invalid='ignore'):
                    roots = [np.where(np.abs(dz) > 1e-12, (z0 - oz) / dz, np.inf)]
            else:
                k = (r1 - r0) / (z1 - z0)
                q = r0 + k * (oz - z0)
                A, B, Q = (dx * dx + dy * dy - (k * dz) ** 2, ox * dx + oy * dy - q * k * dz, ox * ox + oy * oy - q * q)
                disc = B * B - A * Q
                sq = np.sqrt(np.maximum(disc, 0))
                with np.errstate(divide='ignore', invalid='ignore'):
                    lin = np.where(np.abs(B) > 1e-15, -Q / (2 * B), np.inf)
                    roots = [np.where(disc < 0, np.inf, np.where(np.abs(A) > 1e-12, (-B + g * sq) / A, lin)) for g in (-1, 1)]
            for t in roots:
                t = np.where(np.isfinite(t), t, -1.0)
                z = oz + t * dz
                hx, hy = (ox + t * dx, oy + t * dy)
                r = np.hypot(hx, hy)
                w = ((r - r0) * (r1 - r0) + (z - z0) * (z1 - z0)) / self.L[i] ** 2
                on = np.abs((r - r0) * (z1 - z0) - (z - z0) * (r1 - r0)) / self.L[i] < 1e-06 * (1 + t)
                deg = np.degrees(np.arctan2(hy, hx))
                ok = (t > 1e-06) & (t < best) & (w >= -1e-09) & (w <= 1 + 1e-09) & on & self.in_arc(deg)
                best[ok], bs[ok], bd[ok] = (t[ok], self.S[i] + np.clip(w[ok], 0, 1) * self.L[i], deg[ok])
        return (best, bs, bd)

    def seen(self, f, X, n):
        """(pixels, mask): in the picture, facing the camera, not grazing, and the first thing its own ray meets."""
        C = camera_center(f)
        uv, z = project(f, X)
        v = C - X
        d = np.linalg.norm(v, axis=1)
        ok = (z > 0.05) & (uv[:, 0] >= 0) & (uv[:, 0] <= f['width'] - 1) & (uv[:, 1] >= 0) & (uv[:, 1] <= f['height'] - 1) & ((n * v).sum(1) / np.maximum(d, 1e-09) > GRAZING_COS)
        i = np.flatnonzero(ok)
        if len(i):
            t, _, _ = self.first_hit(C, -v[i] / d[i, None])
            ok[i] = t >= d[i] - np.maximum(0.01, 0.002 * d[i])
        return (uv, ok)

def view_angle(srf, f):
    """angle of the camera around the axis, rounded to 15 deg (inside: the wall straight ahead of the camera)."""
    q = camera_center(f) - srf.c
    if srf.sgn < 0:
        q = f['c2w'][:3, 2]
    a = 15.0 * round(math.degrees(math.atan2(q @ srf.y, q @ srf.x)) / 15.0)
    if srf.arc is not None and (not srf.in_arc(a)):
        a = 15.0 * round((srf.arc[0] + srf.arc[1]) / 2 / 15.0)
    return (a + 180.0) % 360.0 - 180.0

def ticks(lo, hi, step):
    return [round(k * step, 6) for k in range(math.ceil(lo / step - 1e-09), math.floor(hi / step + 1e-09) + 1)]

def cg_draw_grid(img, f, srf, a0, step=1.0):
    """numbered grid on the photo: yellow x lines (constant arc metres), cyan s lines, red edges of the surface."""
    d = ImageDraw.Draw(img, 'RGBA')
    lw = max(2, img.width // 900)
    top = srf.S[-1]
    half = math.pi * srf.p[:, 0].max()
    drawn = 0

    def curve(x, s, col, label=None):
        nonlocal drawn
        r = srf._profile(s)[0][:, 0]
        on = np.abs(x) <= math.pi * r + 1e-09
        deg = a0 + srf.sgn * np.degrees(x / np.maximum(r, 1e-09))
        X, n = srf.point(deg, s)
        uv, ok = srf.seen(f, X, n)
        ok &= on & srf.in_arc(deg)
        drawn += int(ok.sum())
        for i in np.flatnonzero(ok[:-1] & ok[1:]):
            d.line([tuple(uv[i]), tuple(uv[i + 1])], fill=col, width=lw)
        if label and ok.any():
            u, v = uv[np.flatnonzero(ok)[0]]
            d.text((u + 3, v + 3), label, fill=col[:3] + (255,))
    N = 240
    for x in ticks(-half, half, step):
        s = np.linspace(0, top, N)
        curve(np.full(N, x), s, (255, 255, 0, 200), 'x{:g}'.format(x))
    for s0 in ticks(0, top, step):
        r = float(srf._profile(s0)[0][0])
        if r > 1e-06:
            x = np.linspace(-math.pi * r, math.pi * r, 2 * N + 1)
            curve(x, np.full(len(x), s0), (0, 255, 255, 200), 's{:g}'.format(s0))
    for s0 in (0.0, top):
        r = float(srf._profile(s0)[0][0])
        if r > 1e-06:
            x = np.linspace(-math.pi * r, math.pi * r, 2 * N + 1)
            curve(x, np.full(len(x), s0), (255, 0, 0, 255))
    return (img, drawn)

def unroll(src, f, srf, a0, ppm=None):
    """(H x W x 3 picture, valid mask, px per metre, x of the left column). Row 0 = top edge of the surface."""
    half, top = (math.pi * srf.p[:, 0].max(), srf.S[-1])
    if ppm is None:
        s = np.linspace(0, top, 60)
        X, _ = srf.point(np.full(60, a0), s)
        near = float(np.linalg.norm(X - camera_center(f), axis=1).min())
        ppm = f['fx'] / max(near, 0.1)
    ppm = min(ppm, MAX_PX / (2 * half), MAX_PX / top)
    W, H = (max(2, int(math.ceil(2 * half * ppm))), max(2, int(math.ceil(top * ppm))))
    out, valid = (np.full((H, W, 3), 32, np.uint8), np.zeros((H, W), bool))
    a = np.asarray(src, float)
    xs = -half + (np.arange(W) + 0.5) / ppm
    for r0 in range(0, H, 128):
        rows = np.arange(r0, min(H, r0 + 128))
        xx, ss = np.meshgrid(xs, top - (rows + 0.5) / ppm)
        x, s = (xx.ravel(), np.clip(ss.ravel(), 0, top))
        r = srf._profile(s)[0][:, 0]
        on = np.abs(x) <= math.pi * r
        deg = a0 + srf.sgn * np.degrees(x / np.maximum(r, 1e-09))
        idx = np.flatnonzero(on & srf.in_arc(deg))
        if not len(idx):
            continue
        X, n = srf.point(deg[idx], s[idx])
        uv, ok = srf.seen(f, X, n)
        idx, uv = (idx[ok], uv[ok])
        u, v = (np.minimum(uv[:, 0], a.shape[1] - 1.001), np.minimum(uv[:, 1], a.shape[0] - 1.001))
        ui, vi = (u.astype(int), v.astype(int))
        fu, fv = ((u - ui)[:, None], (v - vi)[:, None])
        val = a[vi, ui] * (1 - fu) * (1 - fv) + a[vi, ui + 1] * fu * (1 - fv) + a[vi + 1, ui] * (1 - fu) * fv + a[vi + 1, ui + 1] * fu * fv
        out.reshape(-1, 3)[r0 * W + idx] = np.clip(np.round(val), 0, 255).astype(np.uint8)
        valid.ravel()[r0 * W + idx] = True
    return (out, valid, ppm, -half)

def ruled(pic, valid, ppm, x0, top, step, sub, title):
    """the unrolled picture cut to what was seen, with metre rulers and grid lines."""
    cols, rows = (np.flatnonzero(valid.any(0)), np.flatnonzero(valid.any(1)))
    c0, c1, r0, r1 = (cols[0], cols[-1] + 1, rows[0], rows[-1] + 1)
    k = max(1, int(math.ceil(600.0 / max(c1 - c0, r1 - r0))))
    m = 46
    im = Image.fromarray(pic[r0:r1, c0:c1]).resize(((c1 - c0) * k, (r1 - r0) * k), Image.BICUBIC)
    page = Image.new('RGB', (im.width + m, im.height + m + 16), (0, 0, 0))
    page.paste(im, (m, 16))
    d = ImageDraw.Draw(page, 'RGBA')
    X = lambda x: m + ((x - x0) * ppm - c0) * k
    Y = lambda s: 16 + ((top - s) * ppm - r0) * k
    xa, xb = (x0 + c0 / ppm, x0 + c1 / ppm)
    sa, sb = (top - r1 / ppm, top - r0 / ppm)
    for st, a in ((sub, 60), (step, 200)):
        if not st:
            continue
        for x in ticks(xa, xb, st):
            d.line([(X(x), 16), (X(x), 16 + im.height)], fill=(255, 255, 0, a), width=1)
            if st == step:
                d.text((X(x) + 2, 20 + im.height), 'x{:g}'.format(x), fill=(255, 255, 0))
        for s in ticks(sa, sb, st):
            d.line([(m, Y(s)), (m + im.width, Y(s))], fill=(0, 255, 255, a), width=1)
            if st == step:
                d.text((4, Y(s) - 5), 's{:g}'.format(s), fill=(0, 255, 255))
    d.text((4, 2), title, fill=(255, 255, 255))
    return page

def reduce_readings(srf, readings):
    """readings of one feature in several frames -> median position (3D, normal) and size, with the spread in metres."""
    by = {}
    for r in readings:
        for k in ('name', 'frame', 'a0', 'x', 's'):
            if k not in r:
                raise SurfaceError("a reading without '{}': {}".format(k, r))
        by.setdefault(r['name'], []).append(r)
    out = []
    for name, rs in by.items():
        if len({r['frame'] for r in rs}) < 2:
            raise SurfaceError('{}: read in one frame only; read it in 2-3 frames'.format(name))
        at = [srf.from_chart(float(r['x']), float(r['s']), float(r['a0'])) for r in rs]
        t = np.radians([q[0] for q in at])
        mean = math.atan2(np.sin(t).sum(), np.cos(t).sum())
        deg = math.degrees(mean + float(np.median((t - mean + math.pi) % (2 * math.pi) - math.pi)))
        s = float(np.median([r['s'] for r in rs]))
        X, n = srf.point(deg, min(max(s, 0.0), srf.S[-1]))
        rec = {'name': name, 'frames': [r['frame'] for r in rs], 'angle_deg': round((deg + 180) % 360 - 180, 3), 's': round(s, 4), 'position': np.round(X, 4).tolist(), 'normal': np.round(n, 5).tolist(), 'spread_m': round(float(max((np.linalg.norm(q[1] - X) for q in at))), 4)}
        for k in ('w', 'h'):
            v = [float(r[k]) for r in rs if r.get(k) is not None]
            if v:
                rec[k] = round(float(np.median(v)), 4)
        out.append(rec)
    return out

def numbers(text, n):
    v = [float(q) for q in text.split(',')]
    if len(v) != n:
        raise SurfaceError('expected {} numbers, got {!r}'.format(n, text))
    return v

def save(im, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    im.save(path, quality=92)
    print('wrote', path)

def run(a):
    with open(a.surface, 'r', encoding='utf-8') as fh:
        srf = Surface(json.load(fh))
    f = None
    if a.frame:
        if not a.frames:
            raise SurfaceError('--frame needs --frames')
        frames = load_frames(a.frames)
        if a.frame not in frames:
            raise SurfaceError('unknown frame ' + a.frame)
        f = frames[a.frame]
    a0 = a.a0 if a.a0 is not None else view_angle(srf, f) if f else None
    if a.readings:
        with open(a.readings, 'r', encoding='utf-8') as fh:
            doc = reduce_readings(srf, json.load(fh))
        text = json.dumps(doc, indent=1)
        if a.out:
            os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
            with open(a.out, 'w', encoding='utf-8') as fh:
                fh.write(text + '\n')
        print(text)
        return 0
    if a0 is None:
        raise SurfaceError('give --a0 (the angle printed with the grid) or --frame')
    if a.at or a.point or a.pixel:
        if a.at:
            x, s = numbers(a.at, 2)
        elif a.point:
            x, s, _, _ = srf.to_chart(numbers(a.point, 3), a0)
        else:
            if f is None:
                raise SurfaceError('--pixel needs --frames and --frame')
            u, v = numbers(a.pixel, 2)
            D = f['c2w'][:3, :3] @ np.array([(u - f['cx']) / f['fx'], (v - f['cy']) / f['fy'], 1.0])
            t, s, deg = (q[0] for q in srf.first_hit(camera_center(f), (D / np.linalg.norm(D))[None]))
            if not np.isfinite(t):
                raise SurfaceError('the ray through pixel {} misses the surface'.format(a.pixel))
            r = float(srf._profile(s)[0][0])
            x = srf.sgn * math.radians((deg - a0 + 180) % 360 - 180) * r
        deg, X, n = srf.from_chart(x, float(s), a0)
        print(json.dumps({'a0': a0, 'x': round(float(x), 4), 's': round(float(s), 4), 'angle_deg': round(deg, 3), 'position': np.round(X, 4).tolist(), 'normal': np.round(n, 5).tolist()}))
        return 0
    if f is None or not a.out:
        raise SurfaceError('a grid needs --frames, --frame and --out')
    src = Image.open(a.image or f['file']).convert('RGB')
    if src.size != (f['width'], f['height']):
        raise SurfaceError('the photo is {}x{}, the camera {}x{}: use the original, uncropped frame'.format(*src.size, f['width'], f['height']))
    im, drawn = cg_draw_grid(src.copy(), f, srf, a0, a.step)
    if not drawn:
        raise SurfaceError('frame {} does not see this surface'.format(a.frame))
    save(im, a.out)
    if a.unrolled:
        pic, valid, ppm, x0 = unroll(src, f, srf, a0, a.px_per_m)
        if not valid.any():
            raise SurfaceError('frame {} does not see this surface'.format(a.frame))
        save(ruled(pic, valid, ppm, x0, srf.S[-1], a.step, a.sub, '{}  a0 = {:g} deg'.format(a.frame, a0)), a.unrolled)
    print('a0 = {:g} deg (write it next to every reading); surface {:.2f} m along the profile, up to {:.2f} m round'.format(a0, srf.S[-1], 2 * math.pi * srf.p[:, 0].max()))
    return 0

def cg_main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--surface', required=True)
    ap.add_argument('--frames')
    ap.add_argument('--frame')
    ap.add_argument('--image', help='override the photo path')
    ap.add_argument('--out')
    ap.add_argument('--unrolled', help='also write the unrolled picture here')
    ap.add_argument('--step', type=float, default=1.0, help='grid pitch in metres (default 1.0)')
    ap.add_argument('--sub', type=float, default=0.25, help='fine lines on the unrolled picture (0 = none)')
    ap.add_argument('--px-per-m', type=float)
    ap.add_argument('--a0', type=float, help='centre angle of the chart (default: towards the camera, 15 deg steps)')
    ap.add_argument('--at', metavar='X,S')
    ap.add_argument('--pixel', metavar='U,V')
    ap.add_argument('--point', metavar='x,y,z')
    ap.add_argument('--readings')
    a = ap.parse_args(argv)
    if not a.step > 0 or a.sub < 0 or (a.px_per_m is not None and (not a.px_per_m > 0)):
        ap.error('--step and --px-per-m must be > 0, --sub >= 0')
    try:
        return run(a)
    except (SurfaceError, OSError, json.JSONDecodeError) as exc:
        print('curved_grid:', exc)
        return 2

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--surface" in argv:
        return cg_main(argv)
    return _grid_main(argv)


if __name__ == "__main__":
    sys.exit(main())
