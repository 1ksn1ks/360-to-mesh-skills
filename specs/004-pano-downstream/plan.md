# Implementation Plan: Downstream support for the panorama rig georeference

**Branch**: `pano-downstream` | **Date**: 2026-12-20 | **Spec**: [spec.md](./spec.md)

## Summary

Every downstream skill reads the toolkit `frames.json` and a `.ply` cloud. None reads a COLMAP model, and none can tell the 12 views of one panorama apart: they share a file basename, and 10 lookups key by basename. One converter writes `frames.json` with flat, unique names and links the view images under those names. The skills then work unchanged. A guard in the shared loader turns the silent drop of a repeated name into an error. The audit is in [docs/research/pano-downstream.md](../../docs/research/pano-downstream.md).

## Technical Context

**Language/Version**: Python 3.8+ (CI 3.12)

**Primary Dependencies**:
- numpy, Pillow (image size); both already in requirements.
- The repo's `georef_sparse` readers.
- COLMAP CLI (BSD-3), only for binary models.

**Testing**:
- `tests/test_sparse_to_frames.py`: text models in the main job.
- `--colmap`: the georef-then-convert chain on COLMAP 4.2.1.

**Constraints**: no re-rendering, no dense step, no heavy local runs; generic names only

## Constitution Check

- I. Prior art: COLMAP panorama.py and text I/O (BSD-3), nerfstudio colmap_utils (Apache-2.0), OpenSfM undistort (BSD-2 form), OpenMVG spherical camera (MPL-2.0), py360convert (MIT, rejected route). PASS
- II. Research note pushed first (`70d65a7`). PASS
- III. Bounds:
  - 1 px distortion: a quarter of the 4 px edge gate in AGENTS.md.
  - 1e-6 pose agreement: text rounding.
  - Exact image size: COLMAP projects with the camera's size.
  None was tuned. PASS
- IV. Drone data only, no GIS, generic names. PASS
- V. CI is the only runner; the owner gets an Ubuntu block for the real run. PASS

## Design

- `read_cameras_txt(path)` reads `{id: {model, width, height, params}}`.
- `read_rig_sensors(path)` reads `{rig_id: {camera_id: sensor_from_rig 4x4 or None}}`. Rows are `TYPE ID HAS_POSE [QW QX QY QZ TX TY TZ]`, and the reference sensor is the identity.
- `read_frame_poses(path)` reads `{frame_id: (rig_id, rig_from_world 4x4, [(camera_id, image_id)])}`.
- `image_poses(folder)` reads `{image_id: (name, camera_id, cam_from_world 4x4)}`. It reads `images.txt` again, because `georef_sparse.read_images_txt` keeps only the centre.
- `compose_and_check(model)` returns per-image `cam_from_world` and the maximum disagreement, and raises `Refused` above the bounds.
- `pinhole(camera)` returns `(fx, fy, cx, cy, distortion_px)`, and raises `Refused` for other models.
- `flat_name(name)` returns the flat file name, plus `pano` and `view`.
- `convert(georef, images, scene, link, mode, colmap)` writes the outputs and returns the report.
- `frame.load_frames` gets the repeated-name guard and the basename warning.
