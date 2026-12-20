# Downstream support for the panorama rig georeference

Status: implemented in `cd016c8` (CI run 50620427490 green, all 6 jobs). On the real model it passed: 366 panoramas, 4392 views, 220615 points, max distortion 0 px, and the rig poses agree with `images.txt` to 2.4e-13 m and 8.1e-16 rad (settings-log row 112)
Fix attempts: 1 (after 2 failed attempts, rewrite section 1 before trying again)

Attempt 1 (CI run 50619812671, `34de19c`). Both new steps failed, for two reasons:
- `f"{p[0]!r}"` on a NumPy 2 float writes `np.float64(0.88...)`. The test's `points3D.txt` became unreadable, both for the converter and for COLMAP's `ReadPoints3DText`. The converter's own PLY writer had the same bug.
- The rig pose check measured the rotation as `acos((trace - 1) / 2)`. Near zero, that turns 1e-12 rounding into 2.4e-6 rad, over the 1e-6 bound. It now uses `atan2(|skew part|, (trace - 1) / 2)`, which is accurate near zero.
A review of the test found two more problems. The projection points were added to the camera centre along the wrong axis. The chain compared with the truth at a borrowed 0.5 m: it now checks that the converted centres equal the georeference's aligned centres (1e-6 m), and compares with the truth at the georeference gate's own 1.58 m median. The bounds are unchanged.

Builds on [georef-pano.md](georef-pano.md) and [georef-sync.md](georef-sync.md). Spec: [specs/004-pano-downstream](../../specs/004-pano-downstream/spec.md).

## 1. Root cause

**What the georeference writes** (`georef_sparse.py --mode rig`, `4944e87`):
- `<out>/sparse/`: the COLMAP 4 rig model, in metres (x east, y north, z up).
  - One frame per panorama, 12 views per frame.
  - Image names are `pano_camera<k>/<pano file>`.
  - Written by `model_transformer`, so it is binary unless converted.
- `<out>/sparse_equirectangular/`: one image per panorama, in the same world frame.
- `<out>/sparse_points.ply`: the points.
- `<out>/georef_report.json`: `pass`, `mode`, scale and errors.

The views come from COLMAP's `pycolmap/panorama.py` (BSD-3-Clause, read at `main`):
- `create_virtual_camera` makes `SIMPLE_PINHOLE` cameras. Width is `pano_width * hfov_deg / 360` with `hfov_deg = 90`.
- `PanoProcessor.process` saves each view to `<run>/images/pano_camera{idx}/<pano_name>`. The file name is the panorama's own name, with its extension.
- The equirectangular export uses `CameraModelId.EQUIRECTANGULAR`. Its only parameters are `w,h` (`src/colmap/sensor/models/spherical.h`).

**What the downstream skills read.** No skill reads a COLMAP model. Every camera consumer goes through the toolkit `frames.json` (or nerfstudio `transforms.json`), and every cloud consumer goes through `pflib.load_points`. Measured gaps, at `4944e87`:

| # | File:line | Code | Effect on the rig output |
|---|---|---|---|
| 1 | `README.md:85`, `:213`; `SCHEMA.md:14` | "This repo does not cut a 360 mp4 into frames, and it does not run the alignment" / "The skills expect `raw/frames/` and `raw/frames.json`" | No script turns `<out>/sparse` into `raw/frames.json`. The georeferenced model stops at the georeference step. |
| 2 | `360-metric-grid/scripts/frame.py:22` | `f = {"name": fr.get("name") or os.path.splitext(os.path.basename(fr.get("file") ...))[0]` | Without a `name`, the 12 views `pano_camera0..11/frame_00001.jpg` all get the name `frame_00001` |
| 3 | `frame.py:46` | `return {f["name"]: f for f in (...)}` | A repeated name silently replaces the earlier frame. 11 of 12 views disappear with no message. |
| 4 | `360-outline-fit/scripts/photo_index.py:108` | `key = os.path.basename(f["file"]) or name` | `photo_index.json` is keyed by file basename (`SCHEMA.md:37`). The 12 views of a panorama write one key, and the last view wins. |
| 5 | `360-build-factory/scripts/photo_tag.py:119`, `:125` | `by_file[os.path.basename(frame.get("file") or "") or name] = frame` | A photo-index key finds whichever view was stored last, so the box is projected through the wrong camera |
| 6 | `360-build-factory/scripts/facade_grid.py:244-245`, `:249` | `key = os.path.basename(frame.get("file") or "") or name` / `by_file.setdefault(key, frame)` | Same lookup, but the first view wins: detections are lifted through the wrong camera |
| 7 | `360-build-factory/scripts/facade_scout.py:127` | `key = os.path.basename(frame.get("file") or "") or frame["name"]` | One index key selects all 12 views of a panorama |
| 8 | `360-scene-classify/scripts/classify_scene.py:300`, `:351`, `:435` | `rec["_base"] = os.path.basename(rel)` … `by_base[os.path.basename(rec.get("file") or "")] = rec` | 12 views share one classification record |
| 9 | `360-staged-modelling/scripts/support.py:853-858` | `base = os.path.basename(str(key)).lower()` … `if base in (name, file_) ...: return f` | Evidence frames resolve to the first matching view |
| 10 | `360-visual-qa/scripts/sample_materials.py:328` | `os.path.basename(f.get("file") or "") not in allow` | A `--frame-list` basename admits all 12 views |
| 11 | `360-terrain/scripts/terrain_color.py:157` | `rows.append({"frame": os.path.basename(f["file"]), ...` | The report rows cannot be told apart |
| 12 | `360-scene-classify/scripts/classify_scene.py:308`; `360-build-factory/scripts/training_log.py:39` | `for p in sorted(Path(directory).iterdir())` | A flat listing finds no image inside `pano_camera<k>/` folders |
| 13 | `frame.py:29`, `:57-66`; `pflib.py:33-38`; `line_edges.py:267` | `f["fx"] = float(g("fx") or g("fl_x"))` / `"""... Pinhole, no distortion."""` | Every projection is pinhole without distortion. An `EQUIRECTANGULAR` camera has no focal, so `float(None)` raises. A `SIMPLE_RADIAL`/`OPENCV` single-frame model loses its distortion without warning. |

**Not broken.** These were measured by reading the code:
- `pflib.read_ply` (`pflib.py:42-75`) reads any binary or ASCII PLY whose vertex element has scalar properties. COLMAP's `model_converter --output_type PLY` writes x, y, z, normals and uchar colours, so `sparse_points.ply` loads as `raw/reconstruction/points.ply`.
- Every cloud consumer goes through `pflib.load_points` or its own `.ply` reader: `ground.py:82`, `bld_sections.py:72`, `pf_fit.py:195`, `structure_card.py:106`, `splat_check.py:229`, `terrain_ground.py:43`.
- The world frame matches: `pflib.py:4` says "world = Z up, metres", and the georeference writes ENU metres.

**COLMAP 4 poses.** COLMAP 4 stores the pose of a rig image in its frame. `ReadImagesText` keeps the pose from `images.txt` only for a legacy reconstruction (`AddImageWithTrivialFrame`). Otherwise it calls `AddImage`, and the pose comes from `frames.txt` (`rig_from_world`) composed with `rigs.txt` (`sensor_from_rig`). `WriteImagesText` writes `image.CamFromWorld()`. So a text model can hold an `images.txt` pose that COLMAP ignores. A converter that trusts `images.txt` alone would follow a pose COLMAP does not use.

Measured: every line above, read at `4944e87`, and the COLMAP sources named. Inferred, not yet seen on a real run: that the real model's views share basenames. It follows from the `panorama.py` naming rule, and the georeference test builds its rig the same way.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| COLMAP `pycolmap/panorama.py`, `panorama_sfm.py` | https://github.com/colmap/colmap/blob/main/python/pycolmap/panorama.py | "The COLMAP library is licensed under the new BSD license" (`LICENSE`); file header `SPDX-License-Identifier: BSD-3-Clause` | Renders 12 `SIMPLE_PINHOLE` views per panorama and saves them to `images/pano_camera{idx}/<pano>`. Maps them as a rig. Exports `EQUIRECTANGULAR` cameras in the same world. | The view images already exist on disk, with exact poses, so nothing has to be re-rendered. Camera models to expect. Nothing copied. |
| COLMAP text model I/O, camera models | `src/colmap/scene/reconstruction_io_text.cc`, `src/colmap/sensor/models/base.h`, `spherical.h` | BSD-3-Clause (same `LICENSE`) | `images.txt` holds `IMAGE_ID QW QX QY QZ TX TY TZ CAMERA_ID NAME`. Rig images take their pose from the frame. There are 18 perspective models and one spherical model, `EQUIRECTANGULAR` (`w,h`). | Compose `cam_from_world = sensor_from_rig · rig_from_world` and check it against `images.txt`. Refuse non-perspective models. COLMAP's `model_converter` is called as a program for binary models, through the repo's existing `georef_sparse.load_model`. |
| nerfstudio `process_data/colmap_utils.py` `colmap_to_json` | https://github.com/nerfstudio-project/nerfstudio/blob/main/nerfstudio/process_data/colmap_utils.py | Apache License 2.0 (`LICENSE`) | COLMAP to `transforms.json`: `c2w = inv(w2c)`, then the OpenCV-to-OpenGL flip. `file_path = ./images/<COLMAP name>`. Supported models are mapped to OPENCV or OPENCV_FISHEYE, and any other model raises `NotImplementedError`. No rig or frame handling. | The converter rule (invert w2c, one record per registered image, refuse unknown models). We keep OpenCV axes because `frames.json` is OpenCV (`frame.py:6`). Its lack of rig handling is the gap this note fills. Nothing copied. |
| OpenSfM `undistort.py` `perspective_views_of_a_panorama` | https://github.com/mapillary/OpenSfM/blob/main/opensfm/undistort.py | BSD 2-clause form, "Copyright (c) 2014, mapillary" (`LICENSE`) | For dense and downstream work, turns each spherical shot into 6 perspective subshots named `<shot>_perspective_view_<face>`, grouped as one rig instance | The rule: downstream tools get perspective views with flat, unique names, and the panorama is kept as the group key. Nothing copied. |
| OpenMVG `cameras/Camera_Spherical.hpp` | https://github.com/openMVG/openMVG/blob/develop/src/openMVG/cameras/Camera_Spherical.hpp | Mozilla Public License 2.0 (`LICENSE`) | `Intrinsic_Spherical`: a longitude/latitude camera with no intrinsic parameters | Confirms that a spherical camera has no focal, so a pinhole tool must refuse it rather than guess one. Idea only. |
| py360convert `e2p` | https://github.com/sunset1995/py360convert | MIT (`LICENSE`, "Copyright (c) 2019 sunset") | `e2p(e_img, fov_deg, u_deg, v_deg, out_hw, ...)`: renders a perspective view from an equirectangular image | Rejected as a route (section 3): the views COLMAP solved already exist. Re-rendering would make images that are not in the model. |

## 3. Method

One thin converter, `360-outline-fit/scripts/sparse_to_frames.py`, sits between the georeference and every downstream skill. It writes the files the skills already read. No downstream projection code changes.

1. **Input**:
   - `--georef <out>`: the georeference output folder. Its `georef_report.json` must say `"pass": true`. Its `mode` (`rig` default, `single` second) chooses the path.
   - `--images <dir>`: the folder COLMAP read the images from. In rig mode this is `<run>/images`, which holds `pano_camera<k>/`.
   - The model is read through `georef_sparse.load_model`: text directly, binary through `colmap model_converter`.
2. **Poses**:
   - Rig mode composes `sensor_from_rig · rig_from_world` from `rigs.txt` and `frames.txt`, then checks the result against `images.txt`. A disagreement is refused, because the files contradict each other and COLMAP would use the frame pose.
   - Single mode uses `images.txt`.
   - `c2w = inv([R|t])`, in OpenCV axes, the convention of `frame.py`.
3. **Cameras**:
   - Accepted: `SIMPLE_PINHOLE` and `PINHOLE`.
   - Accepted only when the distortion moves no image corner by more than 1 px: `SIMPLE_RADIAL`, `RADIAL` and `OPENCV`. The distortion is then dropped and the displacement is reported.
   - Refused: every other model, including `EQUIRECTANGULAR`, which is the `sparse_equirectangular/` export or COLMAP's spherical pipeline. The message names the cure: use the rig model, or run `colmap image_undistorter`.
4. **Names**:
   - A rig view `pano_camera<k>/<rel>` becomes `<rel without extension, "/" → "__">_c<kk><ext>`.
   - Any other name has `/` replaced by `__`.
   - Two images that map to one flat name are refused.
   - Each record also carries `pano`, `view` and `rig_frame`, so a tool can group the views of one panorama. Existing loaders ignore extra keys.
5. **Files**:
   - Each image is linked into `<scene>/raw/frames/<flat name>`, as a hard link by default. `--link symlink|copy` are the alternatives.
   - A link holds the same bytes; nothing is re-rendered or cropped.
   - Every image must exist, and its size (read with Pillow) must equal its camera's width and height.
   - `--link none` keeps the original paths, and is refused when two basenames collide, because rows 4–11 key by basename.
6. **Outputs**:
   - `raw/frames.json`.
   - `raw/reconstruction/points.ply`: a copy of `sparse_points.ply`, or written from `points3D.txt` when the PLY is missing.
   - `raw/frames_report.json`: counts, mode, camera models, maximum distortion, georef scale.
   - An existing `raw/frames.json` or `points.ply` is never overwritten, because `raw/` is immutable (`SCHEMA.md`). Use a new scene folder.
7. **Guard in the shared loader.** `frame.load_frames` raises on a repeated frame name (row 3, a silent loss today). It prints one warning when file basenames repeat (rows 4–11).

**Why this beats the alternatives:**
- Editing the 10 basename lookups (rows 4–12) would touch every skill. It would also change the documented `photo_index.json` key (`SCHEMA.md:37`). Unique link names keep every key and every script as it is.
- Re-rendering perspective views from the equirectangular frames (py360convert, OpenSfM's 6 faces) would make images with no solved camera. AGENTS.md also allows re-renders for viewing only.
- pycolmap would read binary models and compose rig poses itself. It would also add a large wheel to the main CI job, and its version would have to match the COLMAP 4 file format. The repo already reads COLMAP text and calls COLMAP as a program for binary models.

**Thresholds:**
- Distortion ≤ 1 px at the farthest image corner. This is a quarter of the 4 px outline-fit edge gate (AGENTS.md), so an ignored lens term cannot use up the gate.
- Rig pose agreement: centre within 1e-6 of the scene extent, rotation within 1e-6 rad. Text rounding at 9 or more significant digits stays far below this, and the synthetic writer keeps 12 digits. A larger gap means the files contradict each other.
- Image size: exact. COLMAP projects with the camera's own width and height.

**Owner decision (2026-12-20).** The 12 views per panorama that `panorama_sfm` rendered, saved and solved count as source photos. They are original frames under AGENTS.md, not re-renders: the cameras were solved on them, and the converter only links them. AGENTS.md, SCHEMA.md and the outline-fit and metric-grid skills say so. Any crop or re-render made after alignment is still for viewing only.

**What it will not handle:**
- Fisheye or other non-perspective models, unless undistorted first.
- Panoramas aligned with the spherical pipeline, which has no perspective views.
- The zenith and nadir caps. The 12 views reach about ±80° of elevation (pitch ±35° plus half of the 90° field), and the caps have no view.
- A georeference that failed: run `georef_sparse.py` again, or fix it, first.
- Merging sibling models. Only the georeferenced model is converted.

## 4. Tests

`tests/test_sparse_to_frames.py`. Synthetic data only. The main CI job runs it on text models with tiny PNG views. The COLMAP 4.2.1 job also runs the whole chain: `georef_sparse.py` on the synthetic rig, then this converter on its binary output.

Known-good (must pass):
- A rig of 12 zero-baseline views per panorama, written like `panorama_sfm`:
  - `frames.json` has one record per view, and all file basenames are unique.
  - Each view projects known world points to the pixels its true pose gives.
  - The views of one panorama share one centre.
  - `pflib.load_frames` returns every view.
  - `photo_index.py` writes one key per view.
  - `points.ply` loads through `pflib.load_points`.
- A single-frame model (`PINHOLE`), and `SIMPLE_RADIAL` with k = 0, are converted with flat names.
- The COLMAP 4.2.1 chain: the converted panorama centres lie at the true ENU positions, at the same accuracy as the georeference.

Known-bad (must fail):
- Views of one panorama keyed by basename collapse to one frame in the old loader. This is the real defect in rows 2–3. The guarded loader raises instead of dropping.
- Model input:
  - No `georef_report.json` (unaligned model): refused.
  - A report with `"pass": false`: refused.
  - An `EQUIRECTANGULAR` model: refused.
  - Distortion above 1 px: refused.
- Rig model:
  - `images.txt` disagrees with `frames.txt`/`rigs.txt`: refused.
  - A view file missing on disk: refused.
  - A view whose image size differs from its camera: refused.
- Output:
  - `--link none` with colliding basenames: refused.
  - An existing `raw/frames.json`: refused.

Where the heavy runs go: the real panorama run is converted on Ubuntu with the command in `HANDOFF.md`. The pass rule is exit code 0, the view count equal to 12 × panoramas, and `frames_report.json` showing `max_distortion_px` 0.
