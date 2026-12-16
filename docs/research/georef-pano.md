# Georeference a 360 panorama rig model from the drone's GPS telemetry

Status: implemented in `f0656c0` (CI green, COLMAP 3.9.1 and 4.2.1); not yet run on a real model
Fix attempts: 0 (after 2 failed attempts, rewrite section 1 before trying again)

Extends [georef-sparse.md](georef-sparse.md). The bounds, the telemetry reader and the `model_aligner` + `model_transformer` route stay as they are. This note covers what changes when the model is a panorama rig.

## 1. Root cause

**The primary workflow.** One equirectangular 360 video is cut at about 1 frame per second. The frames are aligned with COLMAP's own panorama example (`python/examples/panorama_sfm.py` → `pycolmap.panorama.reconstruct`, COLMAP 4.2.1). Each panorama becomes a rig of 12 virtual perspective views. Then come the sequential matcher and the incremental mapper. The result is `sparse/0` with one frame per panorama and 12 images per frame. A stray second model can appear in `sparse/1`, and an `sparse_equirectangular/<n>` export holds one image per panorama.

**What `pycolmap.panorama` writes (read from `python/pycolmap/panorama.py`, COLMAP `main`):**
- Views: `get_virtual_rotations(num_steps_yaw=4, pitches_deg=(-35, 0, 35))` gives 12 rotations. `create_pano_rig_config` makes camera 0 the reference sensor (`ref_sensor=idx == ref_idx`, `ref_idx = 0`). Every other camera gets a `cam_from_rig` with `zero_translation`, so all 12 views share one centre.
- Names: `image_prefix=f"pano_camera{idx}/"`, and `image_name = prefix + pano_name`. `pano_name` is the equirect file's path relative to the input folder. A view is `pano_camera7/<frame file>`.
- `convert_to_equirectangular` writes the same poses as one image per panorama (`name=pano_name`), in the same world frame (`pano_from_world = pano_from_ref * rig_from_world`).

**Where the current script assumes one image per position** (`.claude/skills/360-outline-fit/scripts/georef_sparse.py` at `24a9857`):

| Line | Code | Effect on a rig model |
|---|---|---|
| 376 | `names = sorted(centres)` | Every one of the 12 views becomes a reference, so each panorama position enters 12 times |
| 212 | `def read_centres_txt(images_txt)` | Reads only `images.txt` and ignores `rigs.txt` and `frames.txt`, so it cannot tell views of one panorama apart from separate positions |
| 310 | `rel = sigma / (spread * math.sqrt(n_in))` | `n_in` counts views, so the scale precision is overstated by √12 ≈ 3.5 |
| 341–342 | `def list_frames` … `Path(images_dir).iterdir()` | Lists one folder, but the views sit in `pano_camera<k>/` subfolders |
| 154 | `if fps == "span":` | The only rate modes are a number or "frames cover the whole track". There is no rate from the frame count and the video length, which is what the 360 workflow has |
| 347 | `ap.add_argument("--model", required=True, ...)` | One model only. A `sparse/1` next to it is never looked at |
| — | (no video input) | Nothing checks that the telemetry track belongs to this video and covers the same time span |

**Why 12 references per panorama is wrong, not just wasteful (read from `src/colmap/estimators/alignment.cc`, `AlignReconstructionToLocations`).** The function looks each reference up by image name and drops only a repeated *image* (`common_image_ids.insert(src_image->ImageId())`). Twelve views of one panorama are 12 different images with the same centre and the same GPS. So:
- RANSAC can draw 3 views of one panorama as its minimal sample. That sample is degenerate (three identical points), so the trial is wasted.
- Every inlier and outlier count is multiplied by 12.
- The script's √n precision treats 12 copies of one GPS fix as 12 independent measurements.

What was measured: the source lines above. What is inferred: that the real model's frames carry 12 images each. The owner reports 366 panoramas = 4392 views, which is 12 × 366.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| COLMAP `panorama_sfm.py` / `pycolmap.panorama` | https://github.com/colmap/colmap/blob/main/python/pycolmap/panorama.py | "licensed under the new BSD license" (BSD-3-Clause, `LICENSE`) | Renders 12 virtual views per panorama as a rig with a fixed reference sensor and zero baselines, then maps. Exports `sparse_equirectangular` in the same world frame. | The view names, the reference sensor and the zero baseline, read from the source. Nothing copied. |
| COLMAP `model_aligner` / `model_transformer`, rigs and frames (4.x text format) | `src/colmap/estimators/alignment.cc`, `src/colmap/scene/reconstruction_io_text.cc` (tag `4.2.1`) | BSD-3-Clause | Aligns by image name. `rigs.txt` is `RIG_ID NUM_SENSORS REF_SENSOR_TYPE REF_SENSOR_ID SENSORS[]`; `frames.txt` is `FRAME_ID RIG_ID RIG_FROM_WORLD[7] NUM_DATA_IDS DATA_IDS[] (SENSOR_TYPE SENSOR_ID DATA_ID)`. `Reconstruction::Transform` moves frames, and rig baselines scale with it. | Reference only the reference-sensor image of each frame. Read the frame grouping from `frames.txt`/`rigs.txt`. The tools are called as programs. |
| OpenSfM `align.py` | https://github.com/mapillary/OpenSfM/blob/main/opensfm/align.py | BSD 2-Clause form (`LICENSE`, "Copyright (c) 2014, mapillary") | In `alignment_constraints`: `for rig_instance in reconstruction.rig_instances.values()`, `X.append(rig_instance.pose.get_origin())`, `Xp.append(np.average(gpses, axis=0))`. One constraint per rig instance. Spherical cameras are a projection type (`spherical`/`equirectangular`, `doc/source/geometry.rst`). | Question 1: one reference per rig instance, at the rig origin. We take the rig's reference sensor (the origin, by COLMAP's definition), and one GPS fix per panorama instead of an average, because every view of a panorama has the same time. |
| OpenDroneMap `opendm/video/srtparser.py`, `video2dataset.py`, `--camera-lens`, `--geo` | https://github.com/OpenDroneMap/ODM | GNU Affero General Public License, Version 3 (`LICENSE`) | Reads DJI SRT by time (`get_entry(timestamp)`: `start <= t <= end`, linear interpolation in `get_gps`). Handles `latitude`, `longitude`/`longtitude`, `GPS(...)`, `abs_alt`, and drops zero coordinates ("reported as zero until the GPS acquires a fix"). The frame time is `frame_index / video_info.frame_rate`. The SRT is found by the video's basename (`name + ".srt"`, `name + ".SRT"`). `--camera-lens` offers `spherical` and `equirectangular`. `--geo` is a geolocation file, `image_name geo_x geo_y geo_z ...`. | It confirms the existing SRT method (time match, interpolation, the misspelling, zero fixes). The basename rule informs the telemetry search order. Idea only: AGPL, nothing copied, not called. |
| ExifTool | https://exiftool.org/TagNames/DJI.html | "free software; you can redistribute it and/or modify it under the same terms as Perl itself" (exiftool.org; read from a page summary, not a LICENSE file) | Reads DJI `djmd` protobuf timed metadata, including GPSLatitude/GPSLongitude and Absolute/RelativeAltitude, for listed models including Osmo 360 and Avata 2 | Question 3: the fallback when a clip has no SRT sidecar. Not wired in yet (see limits). |
| telemetry-parser (Gyroflow) | https://github.com/AdrianEddy/telemetry-parser | MIT (`LICENSE-MIT`) or Apache-2.0, at the user's option | Parses camera telemetry for DJI Avata/Avata 2/Action/Neo; Python package `telemetry-parser` | Noted as a second embedded-metadata reader. Its README does not say that it extracts GPS, so it is not used. |
| FFmpeg `fps` filter and image2 muxer `-frame_pts` | https://ffmpeg.org/ffmpeg-filters.html#fps, https://ffmpeg.org/ffmpeg-formats.html#image2-2 | LGPL-2.1+ (called as a program) | `fps=R` outputs frame k at time k/R. The frame count for a clip of length D is D·R, rounded. `-frame_pts 1` names each output file by its pts. | The rate-from-count rule and its error bound. The recommended extraction that records the time in the file name. |

## 3. Answers and method

**Q1. Align by frame, or by every view?** By frame. One reference per panorama, on the image of the rig's reference sensor (`pano_camera0/<pano>`). By COLMAP's definition the reference sensor sits at the rig origin, so its centre is the panorama centre. All 12 views share that centre (zero baseline), so referencing all 12 adds no information. It adds degenerate RANSAC samples and inflates every count 12 times (section 1). `model_transformer` then applies the similarity to the whole reconstruction (frames, rigs, points), so every view moves with its frame.

**Q2. Per-panorama video time.** `panorama_sfm` names a view `pano_camera<k>/<pano file>`, and the pano file name is whatever the extractor wrote. The time is not stored. When the extraction rate R is known, `t = (index − first) / R`. When it is not known, the new mode `--fps count` takes `R = n / D`:
- n = last index − first index + 1 of the extracted frames, read from the frame folder (recursive) or from the COLMAP `database.db` (it lists every image, registered or not).
- D = the video duration from `ffprobe`.

Error bound: `fps=R` makes D·R ± 1 frames, so the relative error of R is at most 1/n. That is a uniform time stretch of at most 1/n, which moves the positions by at most one frame interval at the end of the clip. This mode is allowed only when 1/n ≤ 1 %, i.e. n ≥ 100, the AGENTS.md scale tolerance. Fewer frames are refused, with a request for the real rate.

Going forward, extraction records the time in the file name: `ffmpeg -i <video> -vf fps=R -frame_pts 1 <frames>/%06d.jpg`. Each file number is then its time in units of 1/R, and `--fps R` is exact. Write R into `raw/input_profile.json`.

**Q3. DJI 360 telemetry.** The drone writes an `.SRT` sidecar (one cue per video frame, cue times on the video timeline, `latitude`, `longitude`, `rel_alt`/`abs_alt`). This repo's parser (`georef_sparse.read_srt`, `srt` library) already reads it. A re-exported or re-encoded video (for example a colour-graded mp4) is a new file and has no sidecar. Its telemetry is the original clip's SRT, which is valid only when the export has the same length.

Telemetry check: the video duration must match the telemetry span within one extraction interval, |D_video − D_track| ≤ 1/R. Otherwise the export was trimmed, or the SRT belongs to another clip, and the run is refused. With several SRT candidates (`--srt a.SRT b.SRT ...`), the script takes the one whose span matches the video and lists the others.

Embedded DJI `djmd` GPS (ExifTool) is the documented fallback for a clip with no SRT. It is not implemented here.

**Q4. OpenSfM and ODM.** Both treat a 360 camera as a projection type (`spherical`/`equirectangular`) and georeference from per-image GPS. ODM's video importer writes the SRT position into each extracted frame's EXIF, matched by `frame_index / frame_rate`. OpenSfM's alignment uses one constraint per rig instance. Our route differs in three ways:
- It keeps COLMAP's panorama rig and needs no EXIF rewrite, because the time comes from the frame index.
- It uses `model_aligner`'s RANSAC instead of OpenSfM's plain least squares, so a bad fix cannot pull the fit.
- It refuses a line-shaped track instead of falling back to an orientation prior.

**Q5. Several models.** `--model` may name a model or its parent `sparse/`. Given the parent, the script takes the model with the most registered frames. Given a model, it reads its numbered siblings. Every model's frame count is reported. The check "the model is the largest of its siblings" fails if a sibling has more frames: the largest model is the one that carries the flight, and aligning a smaller one would georeference only part of it. A stray 2-panorama model next to a 366-panorama one passes and is listed.

**Mode.** `--mode auto` (default) reads `rigs.txt`/`frames.txt`. If any frame holds 2 or more images of a rig with 2 or more sensors, the mode is `rig`; otherwise `single`, which is the cut-frame path of georef-sparse.md, unchanged. `--mode rig|single` overrides.

**Also transformed.** When the model is `<run>/sparse/<n>` and `<run>/sparse_equirectangular/<n>` exists, the same similarity file is applied to it with `model_transformer`. Both models share one world frame. The aligned rig model is also written as `sparse_points.ply` (`model_converter --output_type PLY`).

**Bounds.** Unchanged from georef-sparse.md: ≥ 3 references, not a line, 3.0 m RANSAC distance, inlier ratio ≥ 0.5, median 3D inlier error ≤ 1.58 m, scale precision ≤ 1 %. In rig mode every count is in panoramas, not views. New:

| Check | Bound | Source |
|---|---|---|
| `--fps count` allowed | n ≥ 100 extracted frames | AGENTS.md 1 % scale tolerance; the rate error from counting is at most 1/n |
| video and telemetry belong together | \|D_video − D_track\| ≤ 1/R | One extraction interval: a larger gap means a trimmed export or another clip's SRT |
| model is the largest | no sibling model has more frames | The largest model is the one that carries the flight |

**What it will not handle.**
- Embedded `djmd` GPS without an SRT (ExifTool fallback, not built).
- A trimmed export whose offset is unknown. It is refused; give `--t0` and the right duration.
- Rigs whose reference sensor is not at the GNSS antenna (centimetres on small drones; ignored).
- Panoramas whose names carry no frame number. A time map is needed.
- Merging the sibling models. They are reported, never joined.

## 4. Tests

`tests/test_georef_sparse.py`. The pure parts (rig/frame readers, mode detection, one reference per frame, rate from count, duration match, sibling choice, gate) run in the main CI job. The `model_aligner` cases run on two COLMAP builds:
- COLMAP 3.9.1 from the Ubuntu 24.04 archive: single frames.
- COLMAP 4.2.1 from conda-forge (the CPU build, the version of the real runs): single frames and the rig.

Synthetic data only. The rig model is a COLMAP 4 text model with 12 zero-baseline views per frame, named like `panorama_sfm` names them.

Known-good (must pass):
- Rig: an orbit flight at 1 frame per second, a known similarity, noisy GPS, `--fps count` with the video duration. The scale is within 1 % of the truth, centres and rotation come back, `refs_enu.txt` has exactly one line per panorama, and the report counts panoramas, not views.
- Single frames: unchanged from georef-sparse.md.
- Two SRT candidates: the one whose span matches the video is chosen.
- A parent `sparse/` with a 2-frame stray model: the large model is chosen, and the stray is reported.

Known-bad (must fail):
- Rig: shuffled GPS, 2 panoramas (24 views still means 2 references), a straight-line track, a wrong rate (`--fps` 25 % too high), and a video 25 % longer than the telemetry (refused by the duration check).
- `--fps count` with fewer than 100 frames is refused.
- A chosen model smaller than a sibling fails "model is the largest".
- Single frames: unchanged, plus the real COLMAP 3.9.1 case already indexed in `tests/known_bad/README.md`.

Where the heavy runs go: the real panorama model is aligned on Ubuntu with the command given to the owner. The pass rule is exit code 0. The scale, the inliers in panoramas and the median and max error go in the settings log against row 58.
