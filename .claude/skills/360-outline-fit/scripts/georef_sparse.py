#!/usr/bin/env python3
"""georef_sparse.py - georeference a sparse COLMAP/GLOMAP model from the drone's own GPS telemetry.

    georef_sparse.py --model <sparse/0> --srt <video.SRT> --out <dir>
                     (--time-map <name,seconds.csv> | --fps <F|span>)
                     [--images <frame dir>] [--first-index N] [--t0 S] [--name-regex R]
                     [--alt rel_alt|abs_alt|altitude] [--colmap colmap]
                     [--alignment-max-error 3.0] [--gps-h-acc 1.5] [--gps-v-acc 0.5]

Method and every bound: docs/research/georef-sparse.md.
1. Read the telemetry track (DJI SRT sidecar: one cue per video frame, cue start = video time) with the
   `srt` parser; take latitude, longitude (DJI also writes "longtitude") and one altitude field.
2. Give every model image a video time: a time map CSV (name,seconds), or --fps F with the frame index
   from the file name, t = (index - first_index) / F + t0. --fps span assumes the frames cover the whole
   track evenly (labelled an assumption in the report; the error gate checks it). A frame outside the
   track is refused, never clamped.
3. Interpolate the fix at each frame time, convert to a local ENU frame (WGS84, pymap3d.geodetic2enu)
   around the mean fix, write <out>/refs_enu.txt ("name E N U") and <out>/enu_origin.json.
4. colmap model_aligner --ref_is_gps 0 --alignment_type custom --alignment_max_error 3.0 (robust,
   RANSAC) writes the similarity to --transform_path; colmap model_transformer applies it to the input
   (COLMAP 3.9.1 model_aligner leaves its own output unaligned). The aligned model <out>/sparse is in
   metres: x east, y north, z up, origin in enu_origin.json.
5. Read camera centres back (colmap model_converter --output_type TXT), compute the scale, inliers and
   residuals in metres, write <out>/georef_report.json and exit 1 if any check fails.

Exit codes: 0 pass, 1 a check failed or the input was refused, 2 usage.
Dependencies: numpy, srt (MIT), pymap3d (BSD-2-Clause), COLMAP on PATH (BSD-3-Clause, called as a program).
"""
import argparse
import csv
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

# --- Bounds (docs/research/georef-sparse.md, section 3) -------------------------------------------------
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


def read_centres_txt(images_txt):
    """COLMAP images.txt -> {name: camera centre}. Two lines per image: IMAGE_ID QW QX QY QZ TX TY TZ
    CAMERA_ID NAME (world-to-camera), then POINTS2D (may be empty). Same columns in COLMAP 3.x and 4.x."""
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
        out[" ".join(tok[9:])] = -r.T @ np.array([tx, ty, tz])
        i += 1  # POINTS2D line
    return out


def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def model_centres(colmap, model_dir, txt_dir):
    model_dir = Path(model_dir)
    if (model_dir / "images.txt").is_file():
        return read_centres_txt(model_dir / "images.txt")
    Path(txt_dir).mkdir(parents=True, exist_ok=True)
    rc, log = run([colmap, "model_converter", "--input_path", str(model_dir), "--output_path", str(txt_dir),
                   "--output_type", "TXT"])
    if rc != 0 or not (Path(txt_dir) / "images.txt").is_file():
        raise Refused(f"colmap model_converter failed on {model_dir} (exit {rc}):\n{log[-1500:]}")
    return read_centres_txt(Path(txt_dir) / "images.txt")


# --- 5. Report ----------------------------------------------------------------------------------------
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
             aligner_ok=True):
    """ref_enu, aligned: {name: xyz}. -> report dict with per-check results and an overall pass."""
    acc3d = math.hypot(h_acc, v_acc)
    names = sorted(n for n in ref_enu if n in aligned)
    checks = []

    def check(name, ok, value, bound, source):
        checks.append({"check": name, "ok": bool(ok), "value": value, "bound": bound, "source": source})

    check("model_aligner succeeded", aligner_ok, aligner_ok, True, "COLMAP exit code and output model")
    check("reference images in the model", len(names) >= MIN_COMMON_IMAGES, len(names), f">= {MIN_COMMON_IMAGES}",
          "COLMAP min_common_images floor (3D similarity)")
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
    rep["checks"] = checks
    rep["pass"] = all(c["ok"] for c in checks)
    return rep


def write_json(path, obj):
    Path(path).write_text(json.dumps(obj, indent=2, default=lambda o: None) + "\n", encoding="utf-8")


def print_report(rep):
    s = rep.get("scale_m_per_unit")
    print(f"georef_sparse: scale {s:.6g} m/unit" if isinstance(s, float) and math.isfinite(s)
          else "georef_sparse: scale n/a")
    print(f"  reference images {rep['n_reference_images']}, in model {rep['n_in_model']}, "
          f"inliers {rep.get('n_inliers', 'n/a')} (ratio {rep.get('inlier_ratio', 'n/a')})")
    for key in ("error_3d_m", "error_horizontal_m", "error_vertical_m"):
        if key in rep:
            e = rep[key]
            print(f"  {key}: inliers median {e['inliers']['median']} max {e['inliers']['max']}; "
                  f"all median {e['all']['median']} max {e['all']['max']}")
    for c in rep["checks"]:
        print(f"  [{'ok' if c['ok'] else 'FAIL'}] {c['check']}: {c['value']} (bound {c['bound']}; {c['source']})")
    print("georef_sparse: PASS" if rep["pass"] else "georef_sparse: FAIL")


def list_frames(images_dir):
    return sorted(p.name for p in Path(images_dir).iterdir() if p.suffix.lower() in IMAGE_EXTS)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", required=True, help="sparse model folder (cameras/images/points3D .bin or .txt)")
    ap.add_argument("--srt", required=True, help="drone telemetry SRT (DJI sidecar of the video)")
    ap.add_argument("--out", required=True, help="output folder")
    tm = ap.add_mutually_exclusive_group(required=True)
    tm.add_argument("--time-map", help="CSV name,seconds (video time of every frame, from the cutter)")
    tm.add_argument("--fps", help="frame extraction rate (frames per second of video), or 'span'")
    ap.add_argument("--images", help="frame folder: its smallest/largest index give the first/last frame")
    ap.add_argument("--first-index", type=int, help="index of the frame at time --t0 (default: smallest index)")
    ap.add_argument("--t0", type=float, help="video time of the first frame, s (default: track start)")
    ap.add_argument("--name-regex", help="regex with one group that captures the frame index")
    ap.add_argument("--alt", default="rel_alt", help="altitude field of the telemetry (default rel_alt)")
    ap.add_argument("--colmap", default="colmap", help="COLMAP executable")
    ap.add_argument("--alignment-max-error", type=float, default=ALIGNMENT_MAX_ERROR_M)
    ap.add_argument("--gps-h-acc", type=float, default=GPS_H_ACC_M)
    ap.add_argument("--gps-v-acc", type=float, default=GPS_V_ACC_M)
    a = ap.parse_args(argv)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.fps is not None and a.fps != "span":
        try:
            float(a.fps)
        except ValueError:
            ap.error("--fps takes a number or 'span'")
    colmap = shutil.which(a.colmap) or a.colmap
    inputs = {k: v for k, v in vars(a).items()}
    try:
        track = read_srt(a.srt, a.alt)
        centres = model_centres(colmap, a.model, out / "input_txt")
        names = sorted(centres)
        last_index = None
        first_index = a.first_index
        if a.images and a.time_map is None:
            idx = [frame_index(n, a.name_regex) for n in list_frames(a.images)]
            if idx:
                first_index = min(idx) if first_index is None else first_index
                last_index = max(idx)
        times, tinfo = frame_times(names, track,
                                   fps=None if a.time_map else (a.fps if a.fps == "span" else float(a.fps)),
                                   time_map=read_time_map(a.time_map) if a.time_map else None,
                                   first_index=first_index, last_index=last_index, t0=a.t0,
                                   name_regex=a.name_regex)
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
        # model_aligner estimates the similarity and writes it to --transform_path; model_transformer applies
        # it to the input model. COLMAP 3.9.1 model_aligner writes its output model without applying the
        # transform and always reports success (research note, section 4); main applies it. Applying the
        # written transform ourselves gives the same model on both, and the gate below checks the result.
        raw_dir, aligned_dir, tform = out / "aligner_raw", out / "sparse", out / "sim3_enu_from_model.txt"
        for d in (raw_dir, aligned_dir):
            d.mkdir(parents=True, exist_ok=True)
        if tform.exists():
            tform.unlink()
        rc, log = run([colmap, "model_aligner", "--input_path", str(a.model), "--output_path", str(raw_dir),
                       "--ref_images_path", str(out / "refs_enu.txt"), "--ref_is_gps", "0",
                       "--alignment_type", "custom", "--min_common_images", str(MIN_COMMON_IMAGES),
                       "--alignment_max_error", str(a.alignment_max_error), "--transform_path", str(tform)])
        (out / "model_aligner.log").write_text(log, encoding="utf-8")
        aligned, aligner_ok = {}, False
        if rc == 0 and tform.is_file():
            rc2, log2 = run([colmap, "model_transformer", "--input_path", str(a.model),
                             "--output_path", str(aligned_dir), "--transform_path", str(tform)])
            (out / "model_transformer.log").write_text(log2, encoding="utf-8")
            if rc2 == 0 and any(aligned_dir.glob("images.*")):
                aligned = model_centres(colmap, aligned_dir, out / "aligned_txt")
                aligner_ok = bool(aligned)
        common = [n for n in names if n in aligned]
        scale = similarity_scale([centres[n] for n in common], [aligned[n] for n in common]) \
            if len(common) >= 2 else float("nan")
        rep = evaluate(ref, aligned, scale, a.alignment_max_error, a.gps_h_acc, a.gps_v_acc, aligner_ok)
        rep.update({"telemetry_fixes": track["n_fixes"], "time": tinfo, "enu_origin": str(out / "enu_origin.json"),
                    "aligned_model": str(aligned_dir) if aligner_ok else None, "inputs": inputs})
    except Refused as e:
        rep = {"pass": False, "refused": str(e), "inputs": inputs, "checks": []}
        write_json(out / "georef_report.json", rep)
        print(f"georef_sparse: REFUSED: {e}", file=sys.stderr)
        return 1
    write_json(out / "georef_report.json", rep)
    print_report(rep)
    print(f"  report: {out / 'georef_report.json'}")
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
