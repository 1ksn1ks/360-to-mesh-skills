"""Synthetic photographs for the spec 021 tests: solved pinhole cameras and an analytic ray caster (numpy only).

Nothing here uses the code under test: every surface is intersected in closed form, so a tool that recovers a size from
these pictures did not get it from its own geometry. Scenes are generic solids, never a named object.
Grey levels: every scene picks its own; the picture is supersampled 2 x 2 and box-averaged (a sensor pixel), then
blurred by `blur` px and given `noise` grey levels of Gaussian noise with a fixed seed.
"""
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from scipy import ndimage

W, H, F = 640, 480, 560.0
SS = 2


def look_at(C, target, up=(0.0, 0.0, 1.0)):
    """OpenCV camera-to-world (x right, y down, z forward)."""
    C, target = np.asarray(C, float), np.asarray(target, float)
    z = (target - C) / np.linalg.norm(target - C)
    x = np.cross(z, np.asarray(up, float))
    x /= np.linalg.norm(x)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = x, np.cross(z, x), z, C
    return m


def ring(n, r, h, target, start=10.0, arc=360.0):
    """n cameras on an arc of radius r, h above the target; a full circle does not repeat its first camera."""
    step = arc / n if arc >= 360.0 else arc / max(n - 1, 1)
    out = {}
    for i in range(n):
        a = math.radians(start + i * step)
        C = [target[0] + r * math.cos(a), target[1] + r * math.sin(a), target[2] + h]
        out["cam{:02d}".format(i)] = look_at(C, target)
    return out


def rays(c2w):
    """camera centre and unit ray directions (H*SS, W*SS, 3), one random ray per sub-pixel cell (fixed seed). A regular
    lattice would draw every upright bar of 4.48 px exactly 4.0 px wide.
    Pixel (u, v) integer = pixel centre, as proj() has it."""
    rng = np.random.default_rng(12345)
    uu, vv = np.meshgrid(np.arange(W * SS, dtype=float), np.arange(H * SS, dtype=float))
    uu = (uu + rng.random(uu.shape)) / SS - 0.5
    vv = (vv + rng.random(vv.shape)) / SS - 0.5
    d = np.stack([(uu - W / 2) / F, (vv - H / 2) / F, np.ones_like(uu)], -1) @ c2w[:3, :3].T
    return c2w[:3, 3], d / np.linalg.norm(d, axis=-1, keepdims=True)


class Shot:
    """a z-buffered picture: hit(t, mask, grey) keeps the nearest surface."""

    def __init__(self, c2w, sky=235.0):
        self.C, self.D = rays(c2w)
        self.t = np.full(self.D.shape[:2], np.inf)
        self.g = np.full(self.D.shape[:2], float(sky))
        self.obj = np.zeros(self.D.shape[:2], bool)

    def hit(self, t, ok, grey, obj=True):
        win = ok & (t > 1e-3) & (t < self.t)
        self.t[win] = t[win]
        self.g[win] = grey[win] if np.ndim(grey) else grey
        self.obj[win] = obj

    def at(self, t):
        return self.C + t[..., None] * self.D

    def plane(self, p0, n, inside, grey, obj=True):
        """inside(X) -> bool mask of the plane's points; grey a number or grey(X)."""
        n = np.asarray(n, float)
        den = self.D @ n
        t = np.where(np.abs(den) > 1e-9, ((np.asarray(p0, float) - self.C) @ n) / np.where(np.abs(den) > 1e-9, den, 1), -1)
        X = self.at(t)
        self.hit(t, inside(X), grey(X) if callable(grey) else grey, obj)

    def cylinder(self, c, axis, r, lo, hi, grey):
        """side surface of a finite cylinder: axis point c, metres lo..hi along the axis. grey(X, normal) or number."""
        c, a = np.asarray(c, float), np.asarray(axis, float) / np.linalg.norm(axis)
        o = self.C - c
        dp = self.D - (self.D @ a)[..., None] * a
        op = o - (o @ a) * a
        A, B, Q = (dp ** 2).sum(-1), dp @ op, op @ op - r * r
        disc = B * B - A * Q
        ok = (disc > 0) & (A > 1e-12)
        sq = np.sqrt(np.where(ok, disc, 0))
        for s in (-1.0, 1.0):
            t = np.where(ok, (-B + s * sq) / np.where(ok, A, 1), -1)
            X = self.at(t)
            z = (X - c) @ a
            n = (X - c - z[..., None] * a) / r
            self.hit(t, ok & (z >= lo) & (z <= hi), grey(X, n) if callable(grey) else grey)

    def ellipsoid(self, c, r, h, grey, zmin=0.0):
        """upper cap (z - cz >= zmin) of the ellipsoid of radius r and height h centred at c, vertical axis."""
        S = np.array([1.0 / r, 1.0 / r, 1.0 / h])
        o, d = (self.C - np.asarray(c, float)) * S, self.D * S
        A, B, Q = (d ** 2).sum(-1), d @ o, o @ o - 1.0
        disc = B * B - A * Q
        ok = disc > 0
        sq = np.sqrt(np.where(ok, disc, 0))
        for s in (-1.0, 1.0):
            t = np.where(ok, (-B + s * sq) / A, -1)
            X = self.at(t)
            n = (X - np.asarray(c, float)) * S * S
            n = n / np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-12)
            self.hit(t, ok & (X[..., 2] - c[2] >= zmin), grey(X, n) if callable(grey) else grey)

    def picture(self, blur=0.7, noise=1.5, seed=0):
        im = self.g.reshape(H, SS, W, SS).mean((1, 3))
        im = ndimage.gaussian_filter(im, blur)
        im = im + np.random.default_rng(seed).normal(0, noise, im.shape)
        return np.clip(np.round(im), 0, 255).astype(np.uint8)

    def mask(self):
        return self.obj.reshape(H, SS, W, SS).mean((1, 3)) >= 0.5


def lambert(base, gain=25.0, light=(0.5, -0.4, 0.77)):
    L = np.asarray(light, float) / np.linalg.norm(light)
    return lambda X, n: base + gain * (n @ L)


def frames_doc(cams):
    return {"frames": [{"name": n, "file": "frames/{}.png".format(n), "width": W, "height": H, "fx": F, "fy": F,
                        "cx": W / 2.0, "cy": H / 2.0, "c2w": np.asarray(m).tolist()} for n, m in sorted(cams.items())]}


def write_scene(d, cams, shoot, blur=0.7, noise=1.5):
    """frames.json, frames/<name>.png and masks/<name>.png. shoot(shot) draws the scene."""
    from PIL import Image
    d = Path(d)
    (d / "frames").mkdir(parents=True, exist_ok=True)
    (d / "masks").mkdir(exist_ok=True)

    def one(job):
        i, (n, m) = job
        s = Shot(m)
        shoot(s)
        Image.fromarray(s.picture(blur, noise, i)).save(d / "frames" / (n + ".png"))
        Image.fromarray((s.mask() * 255).astype(np.uint8)).save(d / "masks" / (n + ".png"))
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(one, enumerate(sorted(cams.items()))))
    (d / "frames.json").write_text(json.dumps(frames_doc(cams)), encoding="utf-8")
    return d / "frames.json"
