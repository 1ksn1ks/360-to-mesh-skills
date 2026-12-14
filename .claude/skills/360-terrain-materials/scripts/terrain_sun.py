#!/usr/bin/env python3
"""terrain_sun.py - sun direction, shadow mask and one scene-wide shadow ratio for the ground grid.

    terrain_sun.py --obs obs.npz --dem terrain/dem.npz [--telemetry LAT,LON,UTC_ISO --north-yaw DEG]
                   [--min-corr 0.15] [--edge-m 2.0] --out sun.npz

Shadows are geometry, not material (owner decision 2026-12-14: sun from telemetry when there, fitted from
shadows otherwise, both logged when both exist).

Fit: for a candidate sun (azimuth in the world XY plane, counter-clockwise from +X; elevation above the
horizon) the shadow of the occluder DSM (obs.npz `dsm`, trees/roofs/cars included) is swept over the DTM
grid: a cell is shadowed when some DSM cell toward the sun rises above the sun ray through the cell. The
score is the correlation between "shadowed" and dark ground (-log luminance of the observed ground cells).
Coarse grid (10 deg az x 5 deg el), then a 2 deg / 1 deg refinement. A best correlation under --min-corr
means no hard shadows (overcast): no mask, ratio 1, logged.

Telemetry (optional): the solar position for LAT,LON at UTC (NOAA general solar position equations),
turned into the world frame with --north-yaw (the world +Y axis' bearing from true north, degrees,
clockwise; e.g. from the GPS similarity fit of log #58). Without --north-yaw the telemetry sun cannot be
placed in the world and is only logged. When both exist the json logs both and their angle difference;
the telemetry sun is used, the fit is the cross-check.

Shadow ratio: lit / shadowed colour per channel, the median over shadowed cells within --edge-m of the
shadow edge of (mean colour of the lit ground in a window) / (cell colour). One number per channel for
the whole scene; skylight is bluer than sunlight, so the ratio is normally largest in red.
White balance: first-order gray-edge (van de Weijer et al. 2007) over the lit ground gives the light's
colour; its inverse (luminance-preserving) is stored as `wb`, so classes and albedos are judged under white
light, not under a golden-hour or overcast tint.
Checks: correlation, IoU between predicted shadow and dark cells, the luminance step across predicted
shadow edges after correction (should be ~1), ratio plausibility.
Out: sun.npz {shadow (sub-cell bool, observed ground cells only meaningful), az_deg, el_deg, ratio(3), wb(3)} +
sun.json. numpy + scipy.
"""
import argparse
import datetime as _dt
import json
import math
import os
import sys

import numpy as np
from scipy import ndimage

_LUM = np.array([0.2126, 0.7152, 0.0722])


def shadow_sweep(dsm, ground_z, G, az_deg, el_deg, max_len=150.0):
    """bool grid: cell shadowed by the DSM for a sun at (az, el). Integer-offset sweep toward the sun."""
    ny, nx = dsm.shape
    az, el = math.radians(az_deg), math.radians(el_deg)
    dx, dy = math.cos(az), math.sin(az)
    tan_el = math.tan(el)
    top = np.nanmax(dsm)
    base = np.where(np.isfinite(ground_z), ground_z, np.inf)
    rise = np.full(dsm.shape, -np.inf)
    d = np.where(np.isfinite(dsm), dsm, -np.inf)
    n = int(min(max_len, (top - np.nanmin(ground_z)) / max(tan_el, 1e-3)) / G * 1.0) + 1
    seen = set()
    for k in range(1, n + 1):
        ox, oy = int(round(k * dx)), int(round(k * dy))
        if (ox, oy) in seen or (ox == 0 and oy == 0):
            continue
        seen.add((ox, oy))
        dist = math.hypot(ox, oy) * G
        ys0, ys1 = max(0, -oy), min(ny, ny - oy)
        xs0, xs1 = max(0, -ox), min(nx, nx - ox)
        if ys1 <= ys0 or xs1 <= xs0:
            break
        src = d[ys0 + oy:ys1 + oy, xs0 + ox:xs1 + ox] - dist * tan_el
        np.maximum(rise[ys0:ys1, xs0:xs1], src, out=rise[ys0:ys1, xs0:xs1])
    return rise > base + 0.15


def gray_edge(rgb, mask, p=6.0):
    """illuminant colour by first-order gray-edge (van de Weijer, Gevers & Gijsenij 2007, IEEE TIP 16(9)):
    the Minkowski-p mean of colour derivatives between neighbouring cells in mask is achromatic under white
    light. -> per-channel gains (mean 1 in luminance) that make it neutral."""
    acc = np.zeros(3)
    n = 0
    for dy, dx in ((0, 1), (1, 0)):
        H, W = mask.shape
        a = (slice(0, H - dy), slice(0, W - dx))
        b = (slice(dy, H), slice(dx, W))
        both = mask[a] & mask[b]
        g = np.abs(rgb[a][both] - rgb[b][both])
        acc += (g ** p).sum(0)
        n += len(g)
    if n < 100:
        return np.ones(3), None
    e = (acc / n) ** (1.0 / p)
    e = e / np.linalg.norm(e) * math.sqrt(3)
    gains = 1.0 / e
    gains /= float(gains @ _LUM)
    return gains, e


def solar_position(lat, lon, when):
    """(azimuth deg clockwise from true north, elevation deg). NOAA general solar position equations."""
    doy = when.timetuple().tm_yday
    hour = when.hour + when.minute / 60.0 + when.second / 3600.0
    g = 2 * math.pi / 365.0 * (doy - 1 + (hour - 12) / 24.0)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    tst = hour * 60.0 + eqt + 4.0 * lon
    ha = math.radians(tst / 4.0 - 180.0)
    la = math.radians(lat)
    cz = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    zen = math.acos(max(-1.0, min(1.0, cz)))
    az = math.degrees(math.atan2(math.sin(ha), math.cos(ha) * math.sin(la) - math.tan(decl) * math.cos(la))) + 180.0
    return az % 360.0, 90.0 - math.degrees(zen)


def bearing_to_world_az(bearing_deg, north_yaw_deg):
    """compass bearing (clockwise from north) -> world azimuth (counter-clockwise from +X)."""
    world_bearing = bearing_deg - north_yaw_deg          # bearing measured from world +Y, clockwise
    return (90.0 - world_bearing) % 360.0


def angle_between(az1, el1, az2, el2):
    def v(az, el):
        a, e = math.radians(az), math.radians(el)
        return np.array([math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)])
    return math.degrees(math.acos(float(np.clip(v(az1, el1) @ v(az2, el2), -1, 1))))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--obs", required=True)
    ap.add_argument("--dem", required=True)
    ap.add_argument("--telemetry", default="", help="LAT,LON,UTC_ISO of the flight (from the drone's own telemetry)")
    ap.add_argument("--north-yaw", type=float, default=None,
                    help="bearing of world +Y from true north (deg, clockwise); needed to use the telemetry sun")
    ap.add_argument("--min-corr", type=float, default=0.15)
    ap.add_argument("--edge-m", type=float, default=2.0)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)

    o = np.load(a.obs)
    d = np.load(a.dem)
    G, sub = float(o["G_dem"]), int(o["sub"])
    dem = np.where(d["covered"], d["dem"], np.nan).astype(np.float64)
    dsm = o["dsm"].astype(np.float64)
    rgb = o["rgb_lin"].astype(np.float64)
    seen_sub = np.isfinite(rgb).all(-1) & (rgb.sum(-1) > 0)
    ny, nx = dem.shape
    # DTM-cell luminance: median over the cell's observed sub-cells
    Ls = np.where(seen_sub, rgb @ _LUM, np.nan).reshape(ny, sub, nx, sub)
    import warnings
    warnings.filterwarnings("ignore", "All-NaN slice")
    Lc = np.nanmedian(Ls.transpose(0, 2, 1, 3).reshape(ny, nx, sub * sub), -1)
    blocker = o["blocker"].astype(bool)

    def make_score(f):
        """score(az, el) on the grid pooled f x f (DSM max, DTM mean, luminance median)."""
        if f == 1:
            ds, de, L, blk = dsm, dem, Lc, blocker
        else:
            my, mx = (ny // f) * f, (nx // f) * f
            pool = lambda g: g[:my, :mx].reshape(my // f, f, mx // f, f).transpose(0, 2, 1, 3).reshape(my // f, mx // f, f * f)
            ds = np.nanmax(pool(dsm), -1)
            de = np.nanmean(pool(dem), -1)
            L = np.nanmedian(pool(Lc), -1)
            blk = pool(blocker).any(-1)
        cells = np.isfinite(L) & (L > 1e-4) & ~blk & np.isfinite(de)
        lg = np.log(L[cells])
        lg = lg - lg.mean()

        def score(az, el, max_len=150.0):
            sh = shadow_sweep(ds, de, G * f, az, el, max_len)[cells]
            if sh.all() or not sh.any():
                return -1.0, sh
            s = sh.astype(float) - sh.mean()
            return float(-(s @ lg) / (np.linalg.norm(s) * np.linalg.norm(lg) + 1e-12)), sh
        return score

    with np.errstate(all="ignore"):
        score2 = make_score(2)
        score = make_score(1)
    best = (-2.0, None, None)
    for az in range(0, 360, 10):
        for el in range(5, 80, 5):
            c, _ = score2(az, el, 80.0)
            if c > best[0]:
                best = (c, az, el)
    c0, az0, el0 = best
    best = (score(az0, el0)[0], az0, el0)
    for az in np.arange(az0 - 10, az0 + 10.1, 2.0):
        for el in np.arange(max(2, el0 - 5), min(85, el0 + 5) + 0.1, 1.0):
            c, _ = score(az % 360, el)
            if c > best[0]:
                best = (c, az % 360, el)
    corr, az_fit, el_fit = best
    fit = {"az_deg": round(float(az_fit), 1), "el_deg": round(float(el_fit), 1), "corr": round(corr, 3)}
    print(f"terrain_sun: fitted sun az {az_fit:.1f} el {el_fit:.1f} (corr {corr:.3f})")

    tele = None
    if a.telemetry:
        lat, lon, when = a.telemetry.split(",", 2)
        t = _dt.datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone(_dt.timezone.utc)
        bearing, el_t = solar_position(float(lat), float(lon), t)
        tele = {"bearing_deg": round(bearing, 2), "el_deg": round(el_t, 2), "utc": t.isoformat()}
        if a.north_yaw is not None:
            tele["az_deg"] = round(bearing_to_world_az(bearing, a.north_yaw), 2)
            tele["corr"] = round(score(tele["az_deg"], el_t)[0], 3)
            tele["angle_to_fit_deg"] = round(angle_between(tele["az_deg"], el_t, az_fit, el_fit), 2)
            print(f"terrain_sun: telemetry sun az {tele['az_deg']} el {el_t:.1f}, "
                  f"{tele['angle_to_fit_deg']} deg from the fit")
        else:
            print("terrain_sun: telemetry sun logged only (no --north-yaw to place it in the world)")

    if tele and "az_deg" in tele:
        src, az_u, el_u = "telemetry", tele["az_deg"], tele["el_deg"]
    else:
        src, az_u, el_u = "fit", az_fit, el_fit
    hard = (corr >= a.min_corr) or src == "telemetry"

    shadow_sub = np.zeros(rgb.shape[:2], bool)
    ratio = np.ones(3)
    checks = {}
    if hard:
        # sub-cell sweep for a crisp mask
        dsm_s = np.repeat(np.repeat(dsm, sub, 0), sub, 1)
        dem_s = ndimage.zoom(np.nan_to_num(dem, nan=-1e3), sub, order=1)
        dem_s = np.where(np.repeat(np.repeat(np.isfinite(dem), sub, 0), sub, 1), dem_s, np.nan)
        shadow_sub = shadow_sweep(dsm_s, dem_s, G / sub, az_u, el_u) & seen_sub
        lit = seen_sub & ~shadow_sub
        # interiors only: the 1 m DSM smears the predicted edge, so cells within --edge-m/2 of it are mixed
        er = max(1, int(round(0.5 * a.edge_m / (G / sub))))
        core_sh = ndimage.binary_erosion(shadow_sub, iterations=er) & seen_sub
        core_lit = ndimage.binary_erosion(lit, iterations=er) & seen_sub
        w = max(3, int(round(2.5 * a.edge_m / (G / sub))) * 2 + 1)      # ~5 m window: near, same ground
        litf = ndimage.uniform_filter(core_lit.astype(float), w)
        lit_rgb = np.stack([ndimage.uniform_filter(np.where(core_lit, rgb[..., c], 0.0), w) for c in range(3)], -1)
        lit_mean = lit_rgb / np.maximum(litf[..., None], 1e-9)
        edge = core_sh & (litf >= 0.15)
        if edge.sum() >= 50:
            r = lit_mean[edge] / np.maximum(rgb[edge], 1e-4)
            ratio = np.median(r, 0)
        # independent checks: IoU with dark cells; scene-wide lit/shadow median luminance (no pairing)
        Ls_all = np.where(seen_sub, rgb @ _LUM, np.nan)
        dark = seen_sub & (Ls_all < np.nanmedian(Ls_all[lit]) / 2.0)
        iou = float((dark & shadow_sub).sum() / max((dark | shadow_sub).sum(), 1))
        global_ratio = float(np.nanmedian(Ls_all[core_lit]) / max(np.nanmedian(Ls_all[core_sh]), 1e-6)) \
            if core_sh.any() and core_lit.any() else None
        checks = {"iou_shadow_dark": round(iou, 3), "paired_cells": int(edge.sum()),
                  "global_lit_shadow_lum_ratio": None if global_ratio is None else round(global_ratio, 3),
                  "ratio_red_ge_blue": bool(ratio[0] >= ratio[2]),
                  "shadow_share_of_observed": round(float(shadow_sub.sum() / max(seen_sub.sum(), 1)), 3)}
    # illuminant (white balance) from the lit ground, shadows already mapped to the lit illuminant
    rgb_c = np.where(shadow_sub[..., None], rgb * ratio[None, None, :], rgb)
    wb, illum = gray_edge(np.nan_to_num(rgb_c), seen_sub & ~shadow_sub if hard else seen_sub)
    checks["illuminant_rgb"] = None if illum is None else [round(float(v), 3) for v in illum]
    out = {"source": src, "white_balance": [round(float(v), 4) for v in wb], "hard_shadows": bool(hard), "az_deg": round(float(az_u), 2), "el_deg": round(float(el_u), 2),
           "fit": fit, "telemetry": tele, "ratio": [round(float(v), 3) for v in ratio], "checks": checks,
           "meta": {"obs": a.obs, "dem": a.dem, "min_corr": a.min_corr, "edge_m": a.edge_m}}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    np.savez_compressed(a.out, shadow=shadow_sub, az_deg=az_u, el_deg=el_u, ratio=ratio, wb=wb)
    with open(os.path.splitext(a.out)[0] + ".json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    print(f"terrain_sun: {json.dumps({k: out[k] for k in ('source', 'az_deg', 'el_deg', 'ratio', 'checks')})}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
