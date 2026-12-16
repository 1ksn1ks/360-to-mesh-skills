#!/usr/bin/env python3
"""georef_sparse.py - georeference a sparse COLMAP model from the drone's own GPS telemetry.

Default path: a 360 panorama rig model (COLMAP panorama_sfm: one frame per panorama, 12 virtual views as a
rig). Second mode: single cut frames (one image per position). --mode auto picks from rigs.txt/frames.txt.

    georef_sparse.py --model <sparse/0 or sparse/> --srt <video.SRT> [more.SRT ...] --out <dir>
                     [--video <video> | --video-duration S] [--frames-from <frame dir | database.db>]
                     [--fps <F|count|span> | --time-map <name,seconds.csv>] [--mode auto|rig|single]
                     [--first-index N] [--t0 S] [--name-regex R] [--alt rel_alt|abs_alt|altitude]
                     [--sync auto|off] [--colmap colmap] [--no-extras]
                     [--alignment-max-error 3.0] [--gps-h-acc 1.5] [--gps-v-acc 0.5]

Method and every bound: docs/research/georef-sparse.md (single frames, bounds) and
docs/research/georef-pano.md (rig, frame count rate, video/telemetry match, several models),
docs/research/georef-sync.md (time offset and rate between the frames and the telemetry).
1. Model: read cameras, images, rigs and frames (colmap model_converter --output_type TXT). In rig mode
   the reference is the rig's reference-sensor image of every frame (one per panorama); in single mode
   every image. With a parent sparse/ folder the model with the most frames is used; siblings are reported.
2. Telemetry: DJI SRT sidecar (cue start = video time) via `srt`; latitude, longitude ("longtitude"),
   one altitude field. With several --srt files and a known video length, the one whose span matches.
3. Time of each reference: a time map CSV, --fps F, --fps count (F = extracted frames / video duration,
   only with >= 100 frames) or --fps span (assumption; the gate checks it). Without --fps and --time-map,
   count is used when the video length and the frame list are known. The video length must match the
   telemetry span within one extraction interval. A time outside the track is refused, never clamped.
   --sync auto (default) then estimates a time offset (within 2 frame intervals) and a rate factor (within
   2/(m-1), the count-versus-spread ambiguity of m extracted frames) jointly with a similarity between the
   model centres and the track, and uses the best times; the minimum must lie inside that window and be
   determined. A synced time outside the track drops that frame (counted), never clamps it.
4. Interpolate the fixes, convert to local ENU (WGS84, pymap3d.geodetic2enu) around the mean fix, write
   <out>/refs_enu.txt and <out>/enu_origin.json.
5. colmap model_aligner --ref_is_gps 0 --alignment_type custom --alignment_max_error 3.0 (robust) writes
   the similarity (--transform_path); colmap model_transformer applies it (COLMAP 3.9.1 model_aligner
   leaves its own output unaligned). <out>/sparse is in metres: x east, y north, z up. The same similarity
   goes to <run>/sparse_equirectangular/<n> when present, and <out>/sparse_points.ply is written.
6. Scale, inliers and residuals in metres -> <out>/georef_report.json; exit 1 if any check fails.

Exit codes: 0 pass, 1 a check failed or the input was refused, 2 usage.
Dependencies: numpy, scipy (BSD-3-Clause, --sync), srt (MIT), pymap3d (BSD-2-Clause); COLMAP (BSD-3-Clause) and optionally ffprobe
(FFmpeg) called as programs.
"""
import argparse
import csv
import json
import math
import re
import warnings
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import numpy as np

# --- Bounds (docs/research/georef-sparse.md, section 3; docs/research/georef-pano.md, section 3) --------
# RANSAC inlier distance: COLMAP doc/faq.rst geo-registration example (--alignment_max_error 3.0) and the
# OpenDroneMap --gps-accuracy default (3 m).
ALIGNMENT_MAX_ERROR_M = 3.0
# Consumer GNSS accuracy (DJI spec sheets, "Hovering accuracy range ... with GNSS positioning").
GPS_H_ACC_M = 1.5
GPS_V_ACC_M = 0.5
# COLMAP model_aligner --min_common_images floor: a 3D similarity needs 3 non-collinear points.
MIN_COMMON_IMAGES = 3
# OpenSfM align.py detect_alignment_constraints: epsilon_ratio = 5e3 (1st / 2nd covariance eigenvalue).
LINE_EIG_RATIO = 5e3
# Breakdown point: most frames must agree with the fit.
MIN_INLIER_RATIO = 0.5
# AGENTS.md target tolerance 1-2 %: the strict end.
MAX_SCALE_REL_SIGMA = 0.01
# --fps count: the rate error from counting is at most 1/n, which must stay inside the 1 % tolerance.
MIN_FRAMES_FOR_COUNT = 100
# --sync windows (docs/research/georef-sync.md, section 3): the offset reaches 2 frame intervals (an index
# off-by-one plus the trim the duration match admits); the rate factor reaches 2/(m-1), twice the fence-post
# ambiguity 1/(m-1) between "m frames at D/m" (ffmpeg fps) and "m frames spread over the video" (linspace),
# so that value lies inside with room to see an edge minimum.
SYNC_OFFSET_INTERVALS = 2
SYNC_RATE_FENCEPOSTS = 2
# Coarse steps move the end frames by a tenth of a frame interval; the fine pass steps one telemetry cue.
SYNC_COARSE_DIV = 10
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp")


class Refused(Exception):
    """The input cannot be georeferenced as given; the message says why."""


# --- 1. Telemetry -------------------------------------------------------------------------------------
_NUM = r"(-?\d+(?:\.\d+)?)"
_LAT = re.compile(r"\[\s*latitude\s*:\s*" + _NUM, re.I)
_LON = re.compile(r"\[\s*longt?itude\s*:\s*" + _NUM, re.I)


def _alt_re(field):
    return re.compile(r"\b" + re.escape(field) + r"\s*:\s*" + _NUM, re.I)


def read_srt(path, alt_field="rel_alt"):
    """DJI SRT -> dict of arrays t_start, t_end (s, video time), lat, lon, alt. Cues without a fix are
    skipped (no position, or 0,0 which DJI writes before a GNSS lock)."""
    import srt  # MIT, https://github.com/cdown/srt

    text = Path(path).read_text(encoding="utf-8", errors="replace")
    alt_re = _alt_re(alt_field)
    rows, no_alt = [], 0
    for cue in srt.parse(text):
        c = cue.content
        mla, mlo = _LAT.search(c), _LON.search(c)
        if not (mla and mlo):
            continue
        lat, lon = float(mla.group(1)), float(mlo.group(1))
        if lat == 0.0 and lon == 0.0:
            continue
        ma = alt_re.search(c)
        if not ma:
            no_alt += 1
            continue
        rows.append((cue.start.total_seconds(), cue.end.total_seconds(), lat, lon, float(ma.group(1))))
    if no_alt and not rows:
        raise Refused(f"telemetry has positions but no '{alt_field}' field; pick another with --alt")
    if len(rows) < 2:
        raise Refused(f"telemetry track has {len(rows)} position fix(es); need at least 2")
    rows.sort()
    a = np.array(rows, dtype=float)
    return {"t_start": a[:, 0], "t_end": a[:, 1], "lat": a[:, 2], "lon": a[:, 3], "alt": a[:, 4],
            "alt_field": alt_field, "n_fixes": len(rows)}


# --- 2. Frame name -> video time ----------------------------------------------------------------------
def frame_index(name, regex=None):
    """Frame index from a file name: the group of --name-regex, else the longest digit run of the stem
    (zero-padded frame numbers are longer than view numbers such as _v3)."""
    stem = Path(name).stem
    if regex:
        m = re.search(regex, stem)
        if not m:
            raise Refused(f"--name-regex does not match image name {name!r}")
        return int(m.group(1))
    runs = re.findall(r"\d+", stem)
    if not runs:
        raise Refused(f"image name {name!r} carries no frame number; give --time-map")
    return int(max(runs, key=len))


def read_time_map(path):
    out = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.reader(fh):
            if len(row) < 2:
                continue
            try:
                t = float(row[1])
            except ValueError:
                continue  # header
            out[row[0].strip()] = t
    if not out:
        raise Refused(f"time map {path} has no name,seconds rows")
    return out


def frame_times(names, track, fps=None, time_map=None, first_index=None, last_index=None, t0=None,
                name_regex=None):
    """-> (dict name -> t seconds, info dict). Refuses frames outside the track."""
    t_lo, t_hi = float(track["t_start"][0]), float(track["t_end"][-1])
    info = {}
    if time_map is not None:
        times = {}
        for n in names:
            key = n if n in time_map else Path(n).name
            if key not in time_map:
                raise Refused(f"time map has no row for image {n!r}")
            times[n] = time_map[key]
        info["time_source"] = "time_map"
    else:
        idx = {n: frame_index(n, name_regex) for n in names}
        first = min(idx.values()) if first_index is None else int(first_index)
        start = t_lo if t0 is None else float(t0)
        if fps == "span":
            last = max(idx.values()) if last_index is None else int(last_index)
            if last <= first:
                raise Refused("--fps span needs at least two distinct frame indices")
            rate = (last - first) / (t_hi - start)
            info["time_source"] = "span (assumption: frames cover the whole track evenly; checked by the gate)"
        else:
            rate = float(fps)
            if not rate > 0:
                raise Refused("--fps must be > 0")
            info["time_source"] = "fps"
        times = {n: (i - first) / rate + start for n, i in idx.items()}
        info.update({"fps": rate, "first_index": first, "t0": start})
    outside = sorted(n for n, t in times.items() if t < t_lo - 1e-9 or t > t_hi + 1e-9)
    if outside:
        raise Refused(f"{len(outside)} frame time(s) fall outside the telemetry track "
                      f"[{t_lo:.3f}, {t_hi:.3f}] s, e.g. {outside[0]!r} at {times[outside[0]]:.3f} s: "
                      "wrong --fps, --t0, --first-index or time map")
    return times, info


# --- 3. Positions -------------------------------------------------------------------------------------
def fixes_at(track, times):
    """Linear interpolation of lat, lon, alt at the given times (cue start times as samples; a time
    inside the last cue takes the last fix)."""
    t = np.asarray(times, dtype=float)
    ts = track["t_start"]
    return (np.interp(t, ts, track["lat"]), np.interp(t, ts, track["lon"]), np.interp(t, ts, track["alt"]))


def to_enu(lat, lon, alt, origin=None):
    import pymap3d  # BSD-2-Clause, https://github.com/geospace-code/pymap3d

    if origin is None:
        origin = (float(np.mean(lat)), float(np.mean(lon)), float(np.mean(alt)))
    e, n, u = pymap3d.geodetic2enu(lat, lon, alt, origin[0], origin[1], origin[2], deg=True)
    return np.column_stack([np.asarray(e, float), np.asarray(n, float), np.asarray(u, float)]), origin


# --- 3b. Time sync (docs/research/georef-sync.md) ----------------------------------------------------
def similarity_fit(src, dst):
    """Least-squares similarity dst ~ s R src + t. The rotation is SciPy's Kabsch (Rotation.align_vectors,
    BSD-3-Clause); scale and translation are the closed form of Umeyama (1991). -> (s, R, t)."""
    from scipy.spatial.transform import Rotation

    src, dst = np.asarray(src, float), np.asarray(dst, float)
    ms, md = src.mean(axis=0), dst.mean(axis=0)
    a, b = src - ms, dst - md
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # degenerate (collinear) trials: the score shows it
        rot = Rotation.align_vectors(b, a)[0]
    r = rot.as_matrix()
    den = float(np.sum(a * a))
    s = float(np.sum(b * (a @ r.T)) / den) if den > 0 else 0.0
    return s, r, md - s * r @ ms


def trial_score(src, dst):
    """Median 3D residual of a similarity fit after one concentration step (refit on the half with the
    smallest residuals; Rousseeuw and Van Driessen, FAST-LTS). -> (median residual, (s, R, t))."""
    s, r, t = similarity_fit(src, dst)
    res = np.linalg.norm(src @ (s * r).T + t - dst, axis=1)
    keep = res <= np.median(res)
    if keep.sum() >= MIN_COMMON_IMAGES:
        s, r, t = similarity_fit(src[keep], dst[keep])
        res = np.linalg.norm(src @ (s * r).T + t - dst, axis=1)
    return float(np.median(res)), (s, r, t)


def apply_sync(t, sync):
    return sync["t_mid"] + sync["offset_mid_s"] + sync["rate_factor"] * (np.asarray(t, float) - sync["t_mid"])


def sync_search(centres, t_nom, track, n_frames, acc3d):
    """Offset tau and rate factor rho of t' = t_mid + tau + rho (t - t_mid), found jointly with a similarity
    from the model centres to the track (grid, robust score). -> info dict; info["ok"] False when the
    search cannot run (too few frames inside the track)."""
    x, t_nom = np.asarray(centres, float), np.asarray(t_nom, float)
    u = np.unique(t_nom)
    if len(u) < 2 * MIN_COMMON_IMAGES:
        return {"ok": False, "reason": f"{len(u)} distinct frame times; the search needs >= {2 * MIN_COMMON_IMAGES}"}
    h = float(np.median(np.diff(u)))
    t_mid, half = 0.5 * float(u[0] + u[-1]), 0.5 * float(u[-1] - u[0])
    m = max(int(n_frames or 0), len(u))
    w_tau, w_rho = SYNC_OFFSET_INTERVALS * h, SYNC_RATE_FENCEPOSTS / (m - 1)
    d_tau = h / SYNC_COARSE_DIV
    d_rho = d_tau / half
    n_tau, n_rho = int(round(w_tau / d_tau)), int(math.floor(w_rho / d_rho + 1e-9))
    ts = track["t_start"]
    reach = w_tau + w_rho * half                 # the largest shift any frame can get inside the window
    use = (t_nom - reach >= ts[0]) & (t_nom + reach <= ts[-1])
    base = {"window": {"offset_s": round(w_tau, 6), "rate_factor": round(w_rho, 8), "frames_m": m},
            "frames_used": int(use.sum())}
    if use.sum() < 2 * MIN_COMMON_IMAGES:
        return dict(base, ok=False, reason=f"{int(use.sum())} frames lie {reach:.3f} s inside the track; "
                                           f"the search needs >= {2 * MIN_COMMON_IMAGES}")
    enu_tr, _ = to_enu(track["lat"], track["lon"], track["alt"])
    a, tn = x[use], t_nom[use]

    def at(t):
        return np.column_stack([np.interp(t, ts, enu_tr[:, k]) for k in range(3)])

    trials = {}

    def ev(i_tau, i_rho, tau, rho):
        sc, sim = trial_score(a, at(t_mid + tau + rho * (tn - t_mid)))
        trials[(round(tau, 9), round(rho, 12))] = (sc, tau, rho, i_tau, i_rho, sim)

    for i in range(-n_tau, n_tau + 1):
        for j in range(-n_rho, n_rho + 1):
            ev(i, j, i * d_tau, 1.0 + j * d_rho)
    coarse = min(trials.values(), key=lambda v: v[0])
    edge = abs(coarse[3]) == n_tau or (n_rho > 0 and abs(coarse[4]) == n_rho)
    d_t = float(np.median(np.diff(ts)))
    k = max(1, int(math.ceil(d_tau / d_t)))
    for i in range(-k, k + 1):
        for j in range(-k, k + 1):
            tau, rho = coarse[1] + i * d_t, coarse[2] + j * d_t / half
            if abs(tau) <= w_tau + 1e-12 and abs(rho - 1) <= w_rho + 1e-12 and (n_rho > 0 or j == 0):
                ev(None, None, tau, rho)
    best = min(trials.values(), key=lambda v: v[0])
    # Trials that fit as well as the best (within the standard error of a median, sqrt(pi/2) sigma / sqrt(k),
    # sigma = the GNSS radius) are equally plausible; the georeference must not depend on which is right.
    band = math.sqrt(math.pi / 2) * acc3d / math.sqrt(len(tn))
    near = [v for v in trials.values() if v[0] <= best[0] + band]
    s0, r0, t0 = best[5]
    y0 = a @ (s0 * r0).T + t0
    shift = max(float(np.median(np.linalg.norm(a @ (s * r).T + t - y0, axis=1))) for _, _, _, _, _, (s, r, t) in near)
    dscale = max(abs(v[5][0] / s0 - 1) for v in near)
    tau_rng = max(v[1] for v in near) - min(v[1] for v in near)
    rho_rng = max(v[2] for v in near) - min(v[2] for v in near)
    nominal = trials[(0.0, 1.0)][0]
    determined = shift <= acc3d and dscale <= MAX_SCALE_REL_SIGMA
    first = float(u[0])
    return dict(base, ok=True, t_mid=t_mid, offset_mid_s=round(best[1], 6), rate_factor=round(best[2], 9),
                offset_first_frame_s=round(best[1] + (best[2] - 1) * (first - t_mid), 6),
                rate_in_fenceposts=round((best[2] - 1) * (m - 1), 4),
                score_m=round(best[0], 4), score_nominal_m=round(nominal, 4), trials=len(trials),
                steps={"offset_s": round(d_tau, 6), "rate_factor": round(d_rho, 9), "fine_offset_s": round(d_t, 6)},
                uncertainty={"score_band_m": round(band, 4), "trials_in_band": len(near),
                             "offset_range_s": round(tau_rng, 4), "rate_range": round(rho_rng, 6),
                             "max_position_shift_m": round(shift, 4), "max_scale_change_rel": round(dscale, 6)},
                at_window_edge=bool(edge), determined=bool(determined))


def line_check(p, acc3d):
    """Collinearity of the reference positions: OpenSfM eigenvalue ratio and the RMS distance from the
    best-fit line, which must exceed the receiver's own error radius."""
    c = np.asarray(p, float) - np.mean(p, axis=0)
    ev = np.sort(np.linalg.eigvalsh(c.T @ c / max(len(c), 1)))[::-1]
    ratio = float(ev[0] / ev[1]) if ev[1] > 1e-12 else float("inf")
    off_line = float(math.sqrt(max(ev[1] + ev[2], 0.0)))
    ok = ratio <= LINE_EIG_RATIO and off_line >= acc3d
    return {"eig_ratio": ratio, "off_line_rms_m": off_line, "ok": bool(ok)}


# --- COLMAP I/O ---------------------------------------------------------------------------------------
def qvec_to_rot(qw, qx, qy, qz):
    return np.array([
        [1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qw * qz), 2 * (qx * qz + qw * qy)],
        [2 * (qx * qy + qw * qz), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qw * qx)],
        [2 * (qx * qz - qw * qy), 2 * (qy * qz + qw * qx), 1 - 2 * (qx * qx + qy * qy)]])


def _data_lines(path):
    for ln in Path(path).read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#"):
            yield ln.split()


def read_images_txt(images_txt):
    """COLMAP images.txt -> {image_id: {"name", "camera_id", "centre"}}. Two lines per image: IMAGE_ID QW QX
    QY QZ TX TY TZ CAMERA_ID NAME (world-to-camera), then POINTS2D (may be empty). Same columns in COLMAP
    3.x and 4.x (src/colmap/scene/reconstruction_io_text.cc)."""
    out = {}
    lines = Path(images_txt).read_text(encoding="utf-8").splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        i += 1
        if not ln or ln.startswith("#"):
            continue
        tok = ln.split()
        if len(tok) < 10:
            continue
        qw, qx, qy, qz, tx, ty, tz = map(float, tok[1:8])
        r = qvec_to_rot(qw, qx, qy, qz)
        out[int(tok[0])] = {"name": " ".join(tok[9:]), "camera_id": int(tok[8]),
                            "centre": -r.T @ np.array([tx, ty, tz])}
        i += 1  # POINTS2D line
    return out


def read_centres_txt(images_txt):
    """images.txt -> {name: camera centre}."""
    return {v["name"]: v["centre"] for v in read_images_txt(images_txt).values()}


def read_rigs_txt(path):
    """COLMAP 4 rigs.txt: RIG_ID NUM_SENSORS REF_SENSOR_TYPE REF_SENSOR_ID SENSORS[] ->
    {rig_id: {"n_sensors", "ref_camera"}} (ref_camera None unless the reference sensor is a camera)."""
    rigs = {}
    for tok in _data_lines(path):
        n = int(tok[1])
        ref = int(tok[3]) if n > 0 and tok[2].upper() == "CAMERA" else None
        rigs[int(tok[0])] = {"n_sensors": n, "ref_camera": ref}
    return rigs


def read_frames_txt(path):
    """COLMAP 4 frames.txt: FRAME_ID RIG_ID RIG_FROM_WORLD[7] NUM_DATA_IDS (SENSOR_TYPE SENSOR_ID DATA_ID)[]
    -> {frame_id: {"rig_id", "image_ids"}} (camera data ids are image ids)."""
    frames = {}
    for tok in _data_lines(path):
        num = int(tok[9])
        data = tok[10:10 + 3 * num]
        ids = [int(data[k + 2]) for k in range(0, len(data), 3) if data[k].upper() == "CAMERA"]
        frames[int(tok[0])] = {"rig_id": int(tok[1]), "image_ids": ids}
    return frames


def read_model_txt(folder):
    folder = Path(folder)
    model = {"images": read_images_txt(folder / "images.txt"), "rigs": {}, "frames": {}}
    if (folder / "rigs.txt").is_file():
        model["rigs"] = read_rigs_txt(folder / "rigs.txt")
    if (folder / "frames.txt").is_file():
        model["frames"] = read_frames_txt(folder / "frames.txt")
    return model


def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def is_model_dir(path):
    return Path(path).is_dir() and any((Path(path) / f"images.{x}").is_file() for x in ("bin", "txt"))


def load_model(colmap, model_dir, txt_dir):
    model_dir = Path(model_dir)
    if (model_dir / "images.txt").is_file():
        return read_model_txt(model_dir)
    Path(txt_dir).mkdir(parents=True, exist_ok=True)
    rc, log = run([colmap, "model_converter", "--input_path", str(model_dir), "--output_path", str(txt_dir),
                   "--output_type", "TXT"])
    if rc != 0 or not (Path(txt_dir) / "images.txt").is_file():
        raise Refused(f"colmap model_converter failed on {model_dir} (exit {rc}):\n{log[-1500:]}")
    return read_model_txt(txt_dir)


def model_centres(colmap, model_dir, txt_dir):
    return {v["name"]: v["centre"] for v in load_model(colmap, model_dir, txt_dir)["images"].values()}


# --- Mode: panorama rig (one reference per frame) or single images ------------------------------------
def detect_mode(model):
    """rig when a frame holds >= 2 images of a rig with >= 2 sensors (COLMAP panorama_sfm: 12 views)."""
    for f in model["frames"].values():
        rig = model["rigs"].get(f["rig_id"], {})
        if len(f["image_ids"]) >= 2 and rig.get("n_sensors", 0) >= 2:
            return "rig"
    return "single"


def references(model, mode):
    """-> ({name: centre}, info). rig: the reference-sensor image of every frame (docs/research/
    georef-pano.md, Q1); single: every image."""
    imgs = model["images"]
    if mode == "single":
        return {v["name"]: v["centre"] for v in imgs.values()}, {"n_frames": len(imgs), "n_views": len(imgs)}
    refs, no_ref, baseline = {}, 0, 0.0
    for f in model["frames"].values():
        members = [imgs[i] for i in f["image_ids"] if i in imgs]
        ref_cam = model["rigs"].get(f["rig_id"], {}).get("ref_camera")
        ref = next((m for m in members if m["camera_id"] == ref_cam), None)
        if ref is None:
            no_ref += 1
            continue
        refs[ref["name"]] = ref["centre"]
        for m in members:
            baseline = max(baseline, float(np.linalg.norm(m["centre"] - ref["centre"])))
    return refs, {"n_frames": len(model["frames"]), "n_views": len(imgs), "frames_without_reference_view": no_ref,
                  "max_view_offset_model_units": round(baseline, 9)}


def frame_count(model, mode):
    return len(model["frames"]) if mode == "rig" else len(model["images"])


# --- Extracted frames, video length, telemetry choice ------------------------------------------------
def list_frame_names(source):
    """All extracted frame names: a folder (searched recursively) or a COLMAP database.db (every image,
    registered or not)."""
    source = Path(source)
    if source.is_dir():
        return sorted(p.relative_to(source).as_posix() for p in source.rglob("*")
                      if p.is_file() and p.suffix.lower() in IMAGE_EXTS)
    if source.is_file():
        con = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
        try:
            return sorted(r[0] for r in con.execute("SELECT name FROM images"))
        finally:
            con.close()
    raise Refused(f"--frames-from {source} is neither a folder nor a database file")


def frame_span(names, name_regex=None):
    """-> (first index, last index, n = last - first + 1, distinct indices). Views of one panorama share
    an index, so 12 views count once."""
    idx = sorted({frame_index(n, name_regex) for n in names})
    if not idx:
        raise Refused("the frame list is empty")
    return idx[0], idx[-1], idx[-1] - idx[0] + 1, len(idx)


def video_duration(video):
    """Container duration in seconds from ffprobe (FFmpeg, called as a program)."""
    exe = shutil.which("ffprobe")
    if not exe:
        raise Refused("ffprobe not found; install FFmpeg or give --video-duration")
    rc, out = run([exe, "-v", "error", "-show_entries", "format=duration", "-of",
                   "default=noprint_wrappers=1:nokey=1", str(video)])
    try:
        return float(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise Refused(f"ffprobe could not read the duration of {video} (exit {rc}): {out.strip()[-300:]}")


def track_span(track):
    return float(track["t_end"][-1] - track["t_start"][0])


def choose_track(paths, alt_field, duration=None, tol=None):
    """Read every candidate; with a video length pick the one whose span matches it (docs/research/
    georef-pano.md, Q3). -> (track, used path, candidates info)."""
    cands, errors = [], []
    for p in paths:
        try:
            tr = read_srt(p, alt_field)
            cands.append({"path": str(p), "span_s": round(track_span(tr), 3), "fixes": tr["n_fixes"], "_tr": tr})
        except Refused as e:
            errors.append({"path": str(p), "refused": str(e)})
    info = [{k: v for k, v in c.items() if k != "_tr"} for c in cands] + errors
    if not cands:
        raise Refused("no usable telemetry: " + "; ".join(f"{e['path']}: {e['refused']}" for e in errors))
    if duration is None:
        if len(cands) > 1:
            raise Refused(f"{len(cands)} telemetry files and no video length to choose between them; "
                          "give --video or --video-duration")
        best = cands[0]
    else:
        best = min(cands, key=lambda c: abs(c["span_s"] - duration))
        if tol is not None and abs(best["span_s"] - duration) > tol:
            raise Refused(f"no telemetry span matches the video ({duration:.3f} s) within one extraction interval "
                          f"({tol:.3f} s): " + ", ".join(f"{c['path']} {c['span_s']} s" for c in cands)
                          + ". The video was trimmed or the telemetry belongs to another clip; give --t0 "
                          "and --video-duration of the matching part, or the right telemetry file")
    return best["_tr"], best["path"], info


def resolve_model(path, colmap, work):
    """-> (chosen model dir, chosen model, list of other models with frame counts). A parent folder of
    numbered models picks the one with the most frames (docs/research/georef-pano.md, Q5)."""
    path = Path(path)
    if is_model_dir(path):
        chosen, pool = path, [d for d in sorted(path.parent.iterdir()) if d != path and is_model_dir(d)]
    else:
        subs = [d for d in sorted(path.iterdir()) if is_model_dir(d)] if path.is_dir() else []
        if not subs:
            raise Refused(f"{path} is not a COLMAP model and holds none")
        chosen, pool = None, subs
    loaded = {}
    for d in pool + ([chosen] if chosen else []):
        m = load_model(colmap, d, Path(work) / "models_txt" / d.name)
        loaded[d] = (m, frame_count(m, detect_mode(m)))
    if chosen is None:
        chosen = max(pool, key=lambda d: (loaded[d][1], -int(d.name) if d.name.isdigit() else 0))
    others = [{"path": str(d), "frames": loaded[d][1], "views": len(loaded[d][0]["images"])}
              for d in pool if d != chosen]
    return chosen, loaded[chosen][0], others


# --- Report -------------------------------------------------------------------------------------------
def similarity_scale(src, dst):
    """Scale of the similarity that maps src onto dst (exact for a similarity; no fit)."""
    a = np.asarray(src, float) - np.mean(src, axis=0)
    b = np.asarray(dst, float) - np.mean(dst, axis=0)
    den = float(np.sum(a * a))
    return float(math.sqrt(float(np.sum(b * b)) / den)) if den > 0 else float("nan")


def _stats(v):
    v = np.asarray(v, float)
    if not len(v):
        return {"median": None, "max": None}
    return {"median": round(float(np.median(v)), 4), "max": round(float(np.max(v)), 4)}


def evaluate(ref_enu, aligned, scale, max_error=ALIGNMENT_MAX_ERROR_M, h_acc=GPS_H_ACC_M, v_acc=GPS_V_ACC_M,
             aligner_ok=True, extra_checks=()):
    """ref_enu, aligned: {reference name: xyz} (one per panorama in rig mode). -> report with checks."""
    acc3d = math.hypot(h_acc, v_acc)
    names = sorted(n for n in ref_enu if n in aligned)
    checks = []

    def check(name, ok, value, bound, source):
        checks.append({"check": name, "ok": bool(ok), "value": value, "bound": bound, "source": source})

    check("model_aligner succeeded", aligner_ok, aligner_ok, True, "COLMAP exit code and output model")
    check("reference images in the model", len(names) >= MIN_COMMON_IMAGES, len(names), f">= {MIN_COMMON_IMAGES}",
          "COLMAP min_common_images floor (3D similarity); one per panorama in rig mode")
    rep = {"n_reference_images": len(ref_enu), "n_in_model": len(names), "scale_m_per_unit": scale,
           "alignment_max_error_m": max_error, "gps_h_acc_m": h_acc, "gps_v_acc_m": v_acc}
    if len(names) >= 2:
        lc = line_check([ref_enu[n] for n in names], acc3d)
        check("track is not a line", lc["ok"], {k: round(v, 4) if math.isfinite(v) else v
                                                for k, v in lc.items() if k != "ok"},
              f"eig_ratio <= {LINE_EIG_RATIO:g} and off_line_rms_m >= {acc3d:.2f}",
              "OpenSfM align.py epsilon_ratio; DJI GNSS accuracy radius")
    if names and aligner_ok:
        p = np.array([ref_enu[n] for n in names])
        q = np.array([aligned[n] for n in names])
        d = q - p
        r3, rh, rv = np.linalg.norm(d, axis=1), np.linalg.norm(d[:, :2], axis=1), np.abs(d[:, 2])
        inl = r3 <= max_error
        n_in = int(inl.sum())
        ratio = n_in / len(names)
        rep.update({"n_inliers": n_in, "inlier_ratio": round(ratio, 4),
                    "error_3d_m": {"inliers": _stats(r3[inl]), "all": _stats(r3)},
                    "error_horizontal_m": {"inliers": _stats(rh[inl]), "all": _stats(rh)},
                    "error_vertical_m": {"inliers": _stats(rv[inl]), "all": _stats(rv)},
                    "outliers": [n for n, k in zip(names, inl) if not k][:50]})
        check("inlier ratio", ratio >= MIN_INLIER_RATIO, round(ratio, 4), f">= {MIN_INLIER_RATIO}",
              "breakdown point: most frames must agree with the fit")
        med = float(np.median(r3[inl])) if n_in else float("inf")
        check("median 3D error of the inliers (m)", med <= acc3d, round(med, 4), f"<= {acc3d:.2f}",
              "DJI GNSS accuracy (+-1.5 m horizontal, +-0.5 m vertical)")
        if n_in >= MIN_COMMON_IMAGES:
            pin = p[inl]
            spread = float(math.sqrt(np.mean(np.sum((pin - pin.mean(axis=0)) ** 2, axis=1))))
            rms = float(math.sqrt(np.mean(r3[inl] ** 2)))
            sigma = max(rms, acc3d)
            rel = sigma / (spread * math.sqrt(n_in)) if spread > 0 else float("inf")
        else:
            rel = float("inf")
        rep["scale_rel_sigma"] = round(rel, 5) if math.isfinite(rel) else None
        check("scale precision", rel <= MAX_SCALE_REL_SIGMA, round(rel, 5) if math.isfinite(rel) else None,
              f"<= {MAX_SCALE_REL_SIGMA}", "AGENTS.md 1-2 % tolerance; sigma floored at the GNSS accuracy")
    checks.extend(extra_checks)
    rep["checks"] = checks
    rep["pass"] = all(c["ok"] for c in checks)
    return rep


def write_json(path, obj):
    Path(path).write_text(json.dumps(obj, indent=2, default=lambda o: None) + "\n", encoding="utf-8")


def print_report(rep):
    s = rep.get("scale_m_per_unit")
    unit = "panoramas" if rep.get("mode") == "rig" else "images"
    print(f"georef_sparse: mode {rep.get('mode')}, model {rep.get('model')}")
    print(f"georef_sparse: scale {s:.6g} m/unit" if isinstance(s, float) and math.isfinite(s)
          else "georef_sparse: scale n/a")
    print(f"  references ({unit}) {rep['n_reference_images']}, in aligned model {rep['n_in_model']}, "
          f"inliers {rep.get('n_inliers', 'n/a')} (ratio {rep.get('inlier_ratio', 'n/a')})")
    sy = (rep.get("time") or {}).get("sync")
    if isinstance(sy, dict) and sy.get("ok"):
        print(f"  time sync: offset {sy['offset_first_frame_s']:+.3f} s at the first frame, rate factor "
              f"{sy['rate_factor']:.6f} ({sy['rate_in_fenceposts']:+.2f}/(m-1)), median residual "
              f"{sy['score_nominal_m']} -> {sy['score_m']} m" + (f"; nearest {sy['nearest_model']}"
                                                                if sy.get("nearest_model") else ""))
    for key in ("error_3d_m", "error_horizontal_m", "error_vertical_m"):
        if key in rep:
            e = rep[key]
            print(f"  {key}: inliers median {e['inliers']['median']} max {e['inliers']['max']}; "
                  f"all median {e['all']['median']} max {e['all']['max']}")
    for c in rep["checks"]:
        print(f"  [{'ok' if c['ok'] else 'FAIL'}] {c['check']}: {c['value']} (bound {c['bound']}; {c['source']})")
    print("georef_sparse: PASS" if rep["pass"] else "georef_sparse: FAIL")


def _strip_first(name):
    parts = name.split("/")
    return "/".join(parts[1:]) if len(parts) > 1 else name


def write_extras(colmap, chosen_dir, tform, out, aligned_dir, aligned_refs, mode):
    """Same similarity on <run>/sparse_equirectangular/<n> (same world frame as the rig model) and a PLY of
    the aligned points. -> (ok, info)."""
    info, ok = {}, True
    eq_src = chosen_dir.parent.parent / "sparse_equirectangular" / chosen_dir.name
    if chosen_dir.parent.name == "sparse" and is_model_dir(eq_src):
        eq_out = out / "sparse_equirectangular"
        eq_out.mkdir(parents=True, exist_ok=True)
        rc, log = run([colmap, "model_transformer", "--input_path", str(eq_src), "--output_path", str(eq_out),
                       "--transform_path", str(tform)])
        if rc == 0 and is_model_dir(eq_out):
            eqc = model_centres(colmap, eq_out, out / "equirect_txt")
            by_pano = {_strip_first(k) if mode == "rig" else k: v for k, v in aligned_refs.items()}
            diffs = [float(np.linalg.norm(eqc[n] - by_pano[n])) for n in eqc if n in by_pano]
            info["sparse_equirectangular"] = {
                "path": str(eq_out), "images": len(eqc), "matched": len(diffs),
                "median_offset_to_rig_m": round(float(np.median(diffs)), 6) if diffs else None}
        else:
            ok = False
            info["sparse_equirectangular"] = {"error": f"model_transformer exit {rc}: {log[-600:]}"}
    ply = out / "sparse_points.ply"
    rc, log = run([colmap, "model_converter", "--input_path", str(aligned_dir), "--output_path", str(ply),
                   "--output_type", "PLY"])
    if rc == 0 and ply.is_file():
        info["ply"] = str(ply)
    else:
        ok = False
        info["ply"] = {"error": f"model_converter exit {rc}: {log[-600:]}"}
    return ok, info


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", required=True, help="model folder (sparse/0) or a parent of numbered models")
    ap.add_argument("--srt", required=True, nargs="+", help="drone telemetry SRT file(s); several: chosen by span")
    ap.add_argument("--out", required=True, help="output folder")
    tm = ap.add_mutually_exclusive_group()
    tm.add_argument("--time-map", help="CSV name,seconds (video time of every frame, from the cutter)")
    tm.add_argument("--fps", help="extraction rate in frames per second of video, 'count' or 'span'")
    vd = ap.add_mutually_exclusive_group()
    vd.add_argument("--video", help="the video the frames were cut from (duration via ffprobe)")
    vd.add_argument("--video-duration", type=float, help="its duration in seconds")
    ap.add_argument("--frames-from", "--images", dest="frames_from",
                    help="extracted frames: a folder (recursive) or the COLMAP database.db")
    ap.add_argument("--mode", default="auto", choices=("auto", "rig", "single"))
    ap.add_argument("--first-index", type=int, help="index of the frame at time --t0 (default: smallest index)")
    ap.add_argument("--t0", type=float, help="video time of the first frame, s (default: track start)")
    ap.add_argument("--name-regex", help="regex with one group that captures the frame index")
    ap.add_argument("--alt", default="rel_alt", help="altitude field of the telemetry (default rel_alt)")
    ap.add_argument("--sync", default="auto", choices=("auto", "off"),
                    help="estimate a time offset and rate factor against the track (default auto)")
    ap.add_argument("--colmap", default="colmap", help="COLMAP executable")
    ap.add_argument("--no-extras", action="store_true", help="skip the equirectangular export and the PLY")
    ap.add_argument("--alignment-max-error", type=float, default=ALIGNMENT_MAX_ERROR_M)
    ap.add_argument("--gps-h-acc", type=float, default=GPS_H_ACC_M)
    ap.add_argument("--gps-v-acc", type=float, default=GPS_V_ACC_M)
    a = ap.parse_args(argv)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.fps not in (None, "count", "span"):
        try:
            float(a.fps)
        except ValueError:
            ap.error("--fps takes a number, 'count' or 'span'")
    colmap = shutil.which(a.colmap) or a.colmap
    inputs = dict(vars(a))
    rep = {}
    try:
        chosen_dir, model, others = resolve_model(a.model, colmap, out)
        mode = detect_mode(model) if a.mode == "auto" else a.mode
        if mode == "rig" and not model["frames"]:
            raise Refused("--mode rig, but the model has no frames (COLMAP 4 rigs/frames); use --mode single")
        refs_model, minfo = references(model, mode)
        if not refs_model:
            raise Refused(f"no reference images in {chosen_dir} ({mode} mode)")
        names = sorted(refs_model)
        rep.update({"mode": mode, "model": str(chosen_dir), "model_info": minfo, "other_models": others})

        fnames = list_frame_names(a.frames_from) if a.frames_from else None
        dur = a.video_duration if a.video_duration is not None else (video_duration(a.video) if a.video else None)
        fps = a.fps
        if fps is None and a.time_map is None:
            if dur is None or fnames is None:
                raise Refused("give --fps, --time-map, or --video (or --video-duration) with --frames-from "
                              "to take the rate from the frame count")
            fps = "count"
        first_index, last_index, textra, rate = a.first_index, None, {}, None
        if fnames is not None:
            f0, f1, n, nd = frame_span(fnames, a.name_regex)
            first_index = f0 if first_index is None else first_index
            last_index = f1
            textra = {"frames_from": str(a.frames_from), "extracted_first_index": f0,
                      "extracted_last_index": f1, "extracted_frames": n, "distinct_indices": nd}
        if fps == "count":
            if fnames is None or dur is None:
                raise Refused("--fps count needs --frames-from and --video or --video-duration")
            n = textra["extracted_frames"]
            if n < MIN_FRAMES_FOR_COUNT:
                raise Refused(f"--fps count with {n} frames: the rate error 1/n = {1 / n:.2%} exceeds the 1 % "
                              f"scale tolerance (needs >= {MIN_FRAMES_FOR_COUNT} frames); give the real --fps")
            rate = n / dur
            textra.update({"rate_from_count": round(rate, 6), "count_rate_error_bound_rel": round(1 / n, 6)})
        elif fps not in (None, "span"):
            rate = float(fps)
        if dur is not None:
            textra["video_duration_s"] = round(dur, 3)
        tol = 1.0 / rate if (rate and dur is not None) else None
        track, srt_used, srt_info = choose_track(a.srt, a.alt, dur, tol)
        rep["telemetry"] = {"used": srt_used, "candidates": srt_info, "span_s": round(track_span(track), 3),
                            "fixes": track["n_fixes"], "altitude_field": track["alt_field"]}
        if tol is not None:
            rep["telemetry"]["video_minus_track_s"] = round(dur - track_span(track), 3)
            rep["telemetry"]["match_bound_s"] = round(tol, 3)
        times, tinfo = frame_times(names, track, fps=None if a.time_map else (rate if rate else fps),
                                   time_map=read_time_map(a.time_map) if a.time_map else None,
                                   first_index=first_index, last_index=last_index, t0=a.t0,
                                   name_regex=a.name_regex)
        if fps == "count":
            tinfo["time_source"] = "count (extracted frames / video duration)"
        tinfo.update(textra)
        rep["time"] = tinfo
        acc3d = math.hypot(a.gps_h_acc, a.gps_v_acc)
        sync_checks = []
        if a.sync == "auto":
            sync = sync_search([refs_model[n] for n in names], [times[n] for n in names], track,
                               textra.get("extracted_frames"), acc3d)
            if sync["ok"]:
                t_lo, t_hi = float(track["t_start"][0]), float(track["t_end"][-1])
                times = {n: float(apply_sync(times[n], sync)) for n in names}
                inside = [n for n in names if t_lo <= times[n] <= t_hi]
                sync["dropped_outside_track"] = len(names) - len(inside)
                names = inside
                if fps == "count":
                    sync["nearest_model"] = ("span: frames spread from the first to the last video frame"
                                             if abs(sync["rate_in_fenceposts"] - 1) < abs(sync["rate_in_fenceposts"])
                                             else "count: one frame every D/n")
                w = sync["window"]
                sync_checks = [
                    {"check": "time sync minimum inside the search window", "ok": not sync["at_window_edge"],
                     "value": {"offset_mid_s": sync["offset_mid_s"], "rate_factor": sync["rate_factor"]},
                     "bound": f"|offset| < {w['offset_s']} s, |rate - 1| < {w['rate_factor']:.6f}",
                     "source": "docs/research/georef-sync.md section 3: 2 frame intervals, 2/(m-1)"},
                    {"check": "time sync determined", "ok": sync["determined"], "value": sync["uncertainty"],
                     "bound": f"max_position_shift_m <= {acc3d:.2f}, max_scale_change_rel <= {MAX_SCALE_REL_SIGMA}",
                     "source": "equally good time alignments (within the standard error of the median) must "
                               "move the georeference less than the GNSS radius and the scale tolerance"}]
            else:
                sync_checks = [{"check": "time sync", "ok": False, "value": sync.get("reason"), "bound": "search ran",
                                "source": "docs/research/georef-sync.md section 3"}]
            tinfo["sync"] = sync
        else:
            tinfo["sync"] = "off"

        lat, lon, alt = fixes_at(track, [times[n] for n in names])
        enu, origin = to_enu(lat, lon, alt)
        ref = {n: enu[i] for i, n in enumerate(names)}
        with open(out / "refs_enu.txt", "w", encoding="utf-8") as fh:
            for n in names:
                if " " in n:
                    raise Refused(f"image name {n!r} has a space; COLMAP's reference file cannot hold it")
                fh.write(f"{n} {ref[n][0]:.4f} {ref[n][1]:.4f} {ref[n][2]:.4f}\n")
        write_json(out / "enu_origin.json", {
            "frame": "local ENU (x east, y north, z up), metres, WGS84",
            "lat0": origin[0], "lon0": origin[1], "h0": origin[2], "altitude_field": track["alt_field"],
            "note": "h is the telemetry altitude field, not an ellipsoidal height; horizontal ENU is unaffected"})

        # model_aligner estimates the similarity and writes it (--transform_path); model_transformer applies
        # it to the input. COLMAP 3.9.1 model_aligner writes its output unaligned and always reports success
        # (docs/research/georef-sparse.md, section 4); main applies it. The gate checks the result.
        raw_dir, aligned_dir, tform = out / "aligner_raw", out / "sparse", out / "sim3_enu_from_model.txt"
        for d in (raw_dir, aligned_dir):
            d.mkdir(parents=True, exist_ok=True)
        if tform.exists():
            tform.unlink()
        rc, log = run([colmap, "model_aligner", "--input_path", str(chosen_dir), "--output_path", str(raw_dir),
                       "--ref_images_path", str(out / "refs_enu.txt"), "--ref_is_gps", "0",
                       "--alignment_type", "custom", "--min_common_images", str(MIN_COMMON_IMAGES),
                       "--alignment_max_error", str(a.alignment_max_error), "--transform_path", str(tform)])
        (out / "model_aligner.log").write_text(log, encoding="utf-8")
        aligned_refs, aligner_ok = {}, False
        if rc == 0 and tform.is_file():
            rc2, log2 = run([colmap, "model_transformer", "--input_path", str(chosen_dir),
                             "--output_path", str(aligned_dir), "--transform_path", str(tform)])
            (out / "model_transformer.log").write_text(log2, encoding="utf-8")
            if rc2 == 0 and is_model_dir(aligned_dir):
                aligned_model = load_model(colmap, aligned_dir, out / "aligned_txt")
                aligned_refs, _ = references(aligned_model, mode)
                aligner_ok = bool(aligned_refs)
        common = [n for n in names if n in aligned_refs]
        scale = similarity_scale([refs_model[n] for n in common], [aligned_refs[n] for n in common]) \
            if len(common) >= 2 else float("nan")
        n_chosen = frame_count(model, mode)
        bigger = [o for o in others if o["frames"] > n_chosen]
        extra = sync_checks + [{"check": "model is the largest of its siblings", "ok": not bigger,
                  "value": {"chosen_frames": n_chosen, "larger": bigger}, "bound": "no sibling with more frames",
                  "source": "docs/research/georef-pano.md Q5: the largest model carries the flight"}]
        if aligner_ok and not a.no_extras:
            ok_x, xinfo = write_extras(colmap, chosen_dir, tform, out, aligned_dir, aligned_refs, mode)
            rep["outputs"] = xinfo
            extra.append({"check": "extra outputs written", "ok": ok_x, "value": list(xinfo), "bound": True,
                          "source": "sparse_equirectangular (when present) and sparse_points.ply"})
        rep.update(evaluate(ref, aligned_refs, scale, a.alignment_max_error, a.gps_h_acc, a.gps_v_acc, aligner_ok,
                            extra))
        rep.update({"enu_origin": str(out / "enu_origin.json"),
                    "aligned_model": str(aligned_dir) if aligner_ok else None, "inputs": inputs})
    except Refused as e:
        rep.update({"pass": False, "refused": str(e), "inputs": inputs, "checks": []})
        write_json(out / "georef_report.json", rep)
        print(f"georef_sparse: REFUSED: {e}", file=sys.stderr)
        return 1
    write_json(out / "georef_report.json", rep)
    print_report(rep)
    print(f"  report: {out / 'georef_report.json'}")
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
