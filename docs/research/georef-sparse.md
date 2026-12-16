# Georeference the sparse model from the drone's own GPS telemetry

Status: implemented on branch `georef-sparse` (CI green at `712f983`); not yet run on a real model
Fix attempts: 0 (after 2 failed attempts, rewrite section 1 before trying again)

## 1. Root cause

**What is missing (measured by reading every tracked file).** The docs say the sparse cloud is "scaled from the drone's GPS", but no script in the repo reads GPS telemetry, maps a frame to a video time, or calls a georeferencing tool. A grep of all branches for `telemetry`, `.srt`, `latitude`, `ecef`, `model_aligner` and `ref_images` in `.py` files finds only `terrain_sun.py` on an unmerged branch, which takes one `LAT,LON,UTC` triple by hand for the sun position and never touches camera positions.

| File:line | What it says | Gap |
|---|---|---|
| `README.md:24` | COLMAP or GLOMAP "turn the flight into poses and a sparse point cloud, scaled from the drone's GPS" | Nothing does the scaling |
| `README.md:203` | "Nothing in this repo extracts 360 frames or calls COLMAP/GLOMAP." | The GPS step is left to the user, with no rule for checking it |
| `SCHEMA.md:10` | `raw/footage/` holds "original drone 360 video + telemetry (GPS/SRT/EXIF)" | No reader for that telemetry |
| `.claude/skills/360-outline-fit/SKILL.md:42` | "Scale and georeference come **only** from the drone's own GPS telemetry (SRT/EXIF/flight log)." | Rule with no tool and no pass bound |
| `docs/SETTINGS_AND_EXPERIMENTS_LOG.md:25` | Exterior scale source: **open conflict**, 8.51 m per unit from a road marking and a car | The GPS scale was never computed |
| `docs/SETTINGS_AND_EXPERIMENTS_LOG.md:119` | Row 58 proposes: read per-frame GPS, convert to local metres, match frames by time, fit a robust similarity, check height separately | Proposed, not built |

**Why plain COLMAP does not do it on this input (read from COLMAP source, `main`).** Cut frames from a 360 video carry no EXIF GPS, so `feature_extractor` stores no position prior and `--database_path` gives `model_aligner` nothing to align to. The positions exist only in the drone's telemetry track (a DJI `.SRT` sidecar on the video timeline: one cue per video frame with `latitude`, `longitude`, `rel_alt`/`abs_alt`). Something has to (a) parse that track, (b) give each cut frame its video time, and (c) write the `image_name X Y Z` file that `model_aligner --ref_images_path` reads (`ReadFileCameraLocations`, `src/colmap/exe/model.cc`). In addition, `model_aligner` logs only the mean and median distance over all reference images (`"=> Alignment error: %f (mean), %f (median)"`) and no inlier count, and its `--alignment_max_error` has no default (`RANSACOptions::max_error = 0.0`, and `Check()` fails at 0). So nobody decides today whether an alignment is good enough.

What was measured: the file list and greps above, and the COLMAP source lines quoted. What is inferred: that the 8.51 m/unit scale in use would differ from a GPS scale. This note does not claim that. The script reports the GPS scale, and the settings log compares the two.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| COLMAP `model_aligner` | https://github.com/colmap/colmap (`src/colmap/exe/model.cc`, `src/colmap/estimators/alignment.cc`, `doc/faq.rst` "Geo-registration") | "licensed under the new BSD license" (BSD-3-Clause; `LICENSE`, SPDX headers) | Robust (RANSAC) 3D similarity from registered camera centres to reference positions; `--alignment_type custom\|ecef\|enu\|enu-plane\|plane`, `--ref_is_gps`, `--min_common_images` (default and floor 3), `--alignment_max_error` (RANSAC inlier distance, required > 0). The FAQ example uses `--alignment_max_error 3.0`. | The tool itself: called as a program, no code copied. The 3.0 m inlier distance and the 3-image minimum. Its ENU frame is placed at the first reference line, so we write our own ENU with a recorded origin and use `custom`. |
| OpenSfM `align.py` | https://github.com/mapillary/OpenSfM/blob/main/opensfm/align.py | BSD 2-Clause form (`LICENSE`: "Copyright (c) 2014, mapillary", two conditions, no endorsement clause) | `detect_alignment_constraints`: the GPS/GCP positions are "aligned on a single-line" when the first-to-second covariance eigenvalue ratio exceeds `epsilon_ratio = 5e3` (or two eigenvalues are below 1e-10); then a naive 3D similarity is refused and an orientation prior is used instead | The collinearity test and its 5e3 ratio. We refuse instead of falling back to a prior, because a 360 cut frame carries no trusted orientation prior. Code copied: no. |
| OpenDroneMap (ODM) | https://github.com/OpenDroneMap/ODM (`opendm/config.py`) | GNU Affero General Public License, Version 3 (`LICENSE`) | Drone photogrammetry with geo-registration from image GPS. `--gps-accuracy` default 3 m: "Set a value in meters for the GPS Dilution of Precision (DOP) information for all images." | A second source for 3 m as the consumer-GNSS position tolerance. AGPL: idea only, nothing copied, not called. |
| pymap3d | https://github.com/geospace-code/pymap3d | BSD 2-Clause form (`LICENSE`: SciVision, Inc. and others, two conditions, no endorsement clause) | `geodetic2enu(lat, lon, h, lat0, lon0, h0, ell=None, deg=True)` on WGS84 | Used as a dependency for the WGS84 to local ENU conversion; no hand-written geodesy. |
| srt (Python SubRip parser) | https://github.com/cdown/srt | "The MIT License" (`LICENSE`) | Parses SubRip cue numbers, start/end times and text | Used as a dependency to read the telemetry cues; we only add the field regex. |
| DJI consumer drone specs (Avata 2 shown) | https://www.dji.com/avata-2/specs | Spec sheet, not code | "Hovering accuracy range ... Vertical: ±0.5 m (with GNSS positioning) ... Horizontal: ±1.5 m (with GNSS positioning)" | The default receiver accuracy, 1.5 m horizontal and 0.5 m vertical, used for the median bound and the collinearity noise floor. |

## 3. Method

One thin script, `360-outline-fit/scripts/georef_sparse.py`:

1. **Telemetry.** Parse the drone's `.SRT` with `srt`. Each cue gives a video time (cue start) and, from the cue text, `latitude`, `longitude` (DJI also writes `longtitude`), and an altitude: `rel_alt` (above take-off) by default, `abs_alt` with `--alt abs`. A cue with no position is skipped, and a track with fewer than 2 fixes is refused. The cue times are on the video timeline, so no clock sync is needed.
2. **Frame to time.** In priority order: a time map CSV (`name,seconds`, written by the cutter), or `--fps F` with the frame index taken from the file name (the longest digit run, or `--name-regex` with one group). Then `t = (index - first_index) / F + t0`, where `first_index` is the smallest index in the image folder, or `--first-index`. `--fps span` assumes that the frames cover the whole video evenly. The report labels this an assumption, and the error gate below checks it. A frame time outside the telemetry track is refused, never clamped.
3. **Positions.** Convert every fix to ENU around the mean fix of the used frames with `pymap3d.geodetic2enu`, then linearly interpolate E, N, U at each frame time. Write `refs_enu.txt` (`name E N U`) and `enu_origin.json` (lat0, lon0, h0, the altitude field, WGS84).
4. **Align.** `colmap model_aligner --input_path M --output_path O_raw --ref_images_path refs_enu.txt --ref_is_gps 0 --alignment_type custom --min_common_images 3 --alignment_max_error 3.0 --transform_path T`, then `colmap model_transformer --input_path M --output_path O --transform_path T`. The second call exists because COLMAP 3.9.1 does not apply the transform (section 4). The output model is in metres, in the recorded local ENU frame (x east, y north, z up).
5. **Report and gate.** `colmap model_converter --output_type TXT` on the input and the output model. Camera centres come from `images.txt` (C = -Rᵀt, world-to-camera pose, the same columns in COLMAP 3.x and 4.x). The scale is exact algebra on the two sets of centres, `sqrt(Σ|c'−m'|² / Σ|c−m|²)`, with no second fit. The residual of every reference image is computed, and an inlier has a residual ≤ the RANSAC distance. The report (`georef_report.json`) gives the scale, the inlier count and ratio, and the median and max residual (3D, horizontal and vertical separately, over the inliers and over all images). It exits 1 on any failed check:

| Check | Bound | Source of the number |
|---|---|---|
| reference images in the model | ≥ 3 | COLMAP `min_common_images` floor: a 3D similarity needs 3 non-collinear points (`doc/faq.rst`) |
| track not a line | eigenvalue ratio ≤ 5e3 **and** RMS distance of the track from its best-fit line ≥ the receiver's 3D accuracy radius (√(1.5² + 0.5²) = 1.58 m) | OpenSfM `epsilon_ratio`; DJI spec. When the track sits no further from a line than the receiver's own error, the rotation about that line is noise. |
| RANSAC inlier distance | 3.0 m (`--alignment-max-error`) | COLMAP FAQ example and ODM `--gps-accuracy` default, both 3 m |
| inlier ratio | ≥ 0.5 | Breakdown point: when most frames disagree with the fit, the fit does not describe this flight (a wrong time map or the wrong track) |
| median 3D residual of the inliers | ≤ 1.58 m | DJI stated GNSS accuracy (±1.5 m horizontal, ±0.5 m vertical). A correct fit has its median well inside the receiver's stated range. |
| scale precision | σ_s/s = σ / (RMS spread · √n_inliers) ≤ 1 %, with σ = max(RMS inlier residual, 1.58 m) | AGENTS.md target tolerance 1–2 % (strict end). The floor stops a fit on very few frames from claiming precision from a near-zero residual. |

`--gps-h-acc`, `--gps-v-acc` and `--alignment-max-error` can be changed for a drone whose spec sheet says otherwise. The changed value is recorded in the report, and the settings log names its source.

**Why this beats the alternatives.**
- `--ref_is_gps 1 --alignment_type enu` puts the ENU origin at the first reference line, which is not written anywhere. Our own ENU with `enu_origin.json` keeps the georeference recoverable, and lets the report split horizontal and vertical residuals.
- `ecef` gives metre-scale numbers in the millions, which every downstream tool would have to shift again.
- A home-made Umeyama fit would duplicate `model_aligner`.
- OpenSfM/ODM alignment would mean re-running the reconstruction in another tool.

**What it will not handle.**
- Telemetry other than the DJI SRT text. A flight log or GPX needs its own parser behind the same `(t, lat, lon, alt)` interface.
- Frames whose time cannot be derived: neither a time map nor a sequential name with a known rate.
- A time offset between the cutter's frame 0 and the video start, unless `--t0` or a time map gives it. The gate catches the resulting error; it does not fix it.
- GPS noise is correlated in time, so √n in the scale precision is optimistic. The bound is a floor, not a guarantee.
- The lever arm between the GNSS antenna and the camera (centimetres on small drones) is ignored.
- Barometric height drift over a long flight shows up as vertical residuals, which are reported separately but gated only through the 3D median.

## 4. Tests

`tests/test_georef_sparse.py`. The pure parts run in the main CI job. The `model_aligner` cases run in a CI job that installs COLMAP from the Ubuntu archive and passes `--colmap colmap`. Synthetic data only: a made-up SRT track at a made-up place, a text-format COLMAP model whose camera centres are the true ENU positions under a known similarity (scale, rotation, translation), and GPS noise plus the SRT's 1e-6° quantisation.

Known-good (must pass):
- An SRT in the DJI format, including the `longtitude` spelling, parses to the right times and positions. A cue without position is skipped.
- Frame names map to times with `--fps`, with `--fps span`, and with a time-map CSV. A frame outside the track is refused.
- ENU from `pymap3d` puts the origin at (0, 0, 0), and a fix 0.001° north lands about 111 m north.
- An orbit flight with varying height, noisy GPS and a model under a known similarity: after `model_aligner`, the scale is within 1 % of the truth, the camera centres are within the noise of the truth, and the gate passes.

Known-bad (must fail):
- Shuffled GPS: the same positions given to the wrong frames.
- A wrong extraction rate: the time map stretched by 25 %.
- Too few images: 2 reference images.
- A collinear track: a straight pass with GPS noise.

- **Real failure (CI, 2026-12-16): a model reported as aligned but left unaligned.** COLMAP 3.9.1 (the Ubuntu 24.04 archive build) logged `=> Alignment succeeded` with `=> Alignment error: 43.04 (mean), 43.26 (median)`, and the output model had scale 1.00000 m/unit, i.e. the input unchanged. The cause is in COLMAP 3.9.1 `src/colmap/exe/model.cc`, `RunModelAligner`: `AlignReconstructionToLocations(reconstruction, ...)` only estimates `tform` (its first parameter is `const Reconstruction& src_reconstruction`), and nothing calls `reconstruction.Transform(tform)` before `reconstruction.Write(output_path)`. In addition, `const bool alignment_success = ...` inside the `else` shadows the outer `bool alignment_success = true`, so the command always reports success. COLMAP `main` calls `reconstruction.Transform(tform)` and returns failure when the alignment fails. The gate failed this run, as it should (inlier ratio 0, median error 43 m). The script now applies the written transform with `model_transformer`, the same on every version. The rule "a model reported as aligned but whose centres are still in model units fails" is held by `tests/test_georef_sparse.py` (`test_line_and_gate`) and indexed in `tests/known_bad/README.md`.

The other known-bad cases are synthetic unit tests (the `tests/known_bad/README.md` rule: a case made up to exercise the code is a unit test).

CI note (measured 2026-12-16): the archive COLMAP on `ubuntu-latest` fails to start (`libPoseLib.so: cannot open shared object file`), so `model_aligner` never ran and the script failed with "model_aligner succeeded: False", which is the intended loud failure. The COLMAP job is pinned to `ubuntu-24.04` (archive COLMAP 3.9.1). The flags used are the same on COLMAP `main`.

Where the heavy runs go: the real model is aligned on Ubuntu with the command given to the owner. The pass rule is the script's own exit code 0, plus the scale and the inlier count recorded in a new settings-log row against row 58.
