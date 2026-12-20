# Feature Specification: Downstream support for the panorama rig georeference

**Feature Branch**: `pano-downstream`

**Created**: 2026-12-20

**Status**: Draft

**Input**: User description: "Audit and design downstream support for the 360 panorama rig georef output produced by georef_sparse.py --mode rig (sparse/ with 12 virtual perspective views per panorama under pano_cameraN/, sparse_equirectangular/, and sparse_points.ply). Downstream steps accept both panorama-rig georef output (default) and single-frame output (secondary), with synthetic known-good and known-bad tests in CI."

Research note: [docs/research/pano-downstream.md](../../docs/research/pano-downstream.md). Builds on [002-georef-pano](../002-georef-pano/spec.md) and [003-georef-sync](../003-georef-sync/spec.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A georeferenced rig feeds every downstream skill (Priority: P1)

An operator has a passing `georef_sparse.py` run on a panorama rig. One command writes the scene's `raw/frames.json`, `raw/frames/` and `raw/reconstruction/points.ply`. Outline fit, photo picking, the metric grid, colour sampling and the judge can then use every view.

**Why this priority**: it is the default path. Today the georeferenced model reaches no skill.

**Independent Test**: a synthetic rig of 12 views per panorama, with tiny images, is converted. The skills' own loaders see every view under a unique name, and each view projects known points to the right pixels.

**Acceptance Scenarios**:

1. **Given** a passing rig georeference and its `images/pano_camera<k>/` folders, **When** the converter runs, **Then**:
   - it exits 0;
   - `frames.json` has 12 × panoramas records with unique names and unique file basenames;
   - each record carries `pano`, `view` and `rig_frame`.
2. **Given** that output, **Then** `pflib.load_frames` returns every view, `photo_index.py` writes one key per view, and `pflib.load_points` reads the cloud.
3. **Given** COLMAP 4.2.1, **When** `georef_sparse.py` and then the converter run on a synthetic rig, **Then** the converted panorama centres sit at the true ENU positions, at the georeference's accuracy.

### User Story 2 - Single cut frames still work (Priority: P2)

**Acceptance Scenarios**:

1. A passing single-frame georeference with a `PINHOLE` camera converts with one record per image.
2. A `SIMPLE_RADIAL` camera whose distortion moves no corner by more than 1 px converts too, and the displacement is reported.

### User Story 3 - Broken or unaligned input fails loudly (Priority: P1)

**Acceptance Scenarios**:

1. Refused: a model with no `georef_report.json`, or one whose report says `"pass": false`.
2. Refused: an `EQUIRECTANGULAR` model, or distortion above 1 px.
3. Refused, rig input:
   - `images.txt` poses that disagree with `frames.txt`/`rigs.txt`;
   - a view file missing on disk;
   - a view whose image size differs from its camera.
4. Refused, outputs:
   - `--link none` when file basenames collide;
   - an existing `raw/frames.json`.
5. A `frames.json` with a repeated frame name raises in `frame.load_frames`, instead of dropping frames.

## Requirements *(mandatory)*

- **FR-001**: `sparse_to_frames.py --georef <out> --images <dir> --scene <scene>`.
  - Reads the model through `georef_sparse.load_model`: text directly, binary through `colmap model_converter`.
  - The mode comes from the report; `--mode` overrides it.
- **FR-002**: Rig poses are composed from `rigs.txt` and `frames.txt` and checked against `images.txt`. The bounds are a centre within 1e-6 of the scene extent and a rotation within 1e-6 rad.
- **FR-003**: Camera models:
  - accepted: `SIMPLE_PINHOLE`, `PINHOLE`;
  - accepted when the corner displacement is ≤ 1 px: `SIMPLE_RADIAL`, `RADIAL`, `OPENCV`;
  - refused, with a message naming the cure: everything else.
- **FR-004**: Flat names: `<rel stem, "/"→"__">_c<kk><ext>` for `pano_camera<k>/<rel>`, otherwise `/` → `__`. Two images with the same flat name are refused.
- **FR-005**: Images are linked into `raw/frames/` (`--link hard|symlink|copy|none`, default `hard`). Each must exist, and its Pillow size must equal its camera's size.
- **FR-006**: Outputs:
  - `raw/frames.json` (toolkit format, OpenCV c2w);
  - `raw/reconstruction/points.ply`: a copy of `sparse_points.ply`, else written from `points3D.txt`;
  - `raw/frames_report.json`.
  An existing output is never overwritten.
- **FR-007**: `frame.load_frames` raises on a repeated frame name, and warns once when file basenames repeat.
- **FR-008**: Exit codes: 0 written, 1 refused (the message says why), 2 usage.

## Success Criteria *(mandatory)*

- **SC-001**: The known-good and known-bad cases in `tests/test_sparse_to_frames.py` pass in the main CI job, and the COLMAP 4.2.1 chain passes in `georef-colmap4`.
- **SC-002**: All existing CI jobs stay green. No downstream projection code changes.
- **SC-003**: The owner's conversion of the real rig run exits 0, with 12 × panoramas views.
