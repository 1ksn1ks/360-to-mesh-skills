# Implementation Plan: udecomp per-part views, recess repair, missing volumes and wrap completion

**Branch**: `015-udecomp-views-repair` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md) (section 17)

## Summary

- **Render**: a z-buffer with part ids, from real poses, at a working resolution of ≤ 1024 px.
- **Evidence**: free space from a hit mask plus a sky mixture; edges from Y/u/v gradients at a noise threshold;
  each sample attributed to the nearest visible part within 10h.
- **MDL**: occluder depth and contour-explained edges in `view_bits`; a two-pass pipeline.
- **Repair**: signed distances, a difference model, a recess action through the relative-gain stop.
- **Volumes**: carving by free space, support from outlines, ≥ 3 views ≥ 30°, MDL acceptance.
- **Wrap**: crop minus locked neighbours, σ̄ decimation, optional QuadriFlow over files.

## Technical Context

Python 3.8+ syntax, numpy 1.x and 2.x, scipy ≥ 1.8. Optional: manifold3d (builder), Pillow (non-PNG images),
Blender 4.2 LTS (external). Plain test scripts. On Windows, only light local scripts run; GitHub CI runs the suite.

## Changes

| File | Change |
|---|---|
| `udecomp/render.py` (new) | Cameras, subset, per-part render, photograph evidence, attribution, synthetic photographs |
| `udecomp/imgio.py` (new) | PNG read and write (zlib); Pillow lazily for other formats |
| `udecomp/volumes.py` (new) | Missing-volume proposals from views |
| `udecomp/models.py` | `signed_distance`, `sdf` for prism and extrusion, `Difference` |
| `udecomp/views.py` | `project` uses fx / fy when present |
| `udecomp/mdl.py` | `view_bits`: occluder depth, contour-explained edges |
| `udecomp/repair.py` | Recess action |
| `udecomp/pipeline.py` | Pass 2 with attributed evidence; cutters and volumes written into the card |
| `udecomp/build.py` | `wrap_part`, QuadriFlow check |
| `udecomp/cli.py` | `--images`, summary fields |
| `udecomp/cases.py` | Recess wall, two-box occlusion, unpointed box |
| `scripts/udecomp_quadriflow.py` (new) | Blender 4.2 LTS QuadriFlow over files |
| `tests/test_udecomp_render.py`, `test_udecomp_recess.py`, `test_udecomp_volumes.py` (new) | Acceptance scenarios |
| `tests/test_udecomp_build.py`, `test_udecomp_cli.py`, `test_udecomp_blender.py`, `test_udecomp_licences.py` | Added rows |
| `.github/workflows/ci.yml` | New tests in the matrix, builder and Blender jobs |
| Docs | Research note revision 7 (§17), this spec, settings log row 126 |

## Constitution Check

- **Research note first.** Section 17 is written and committed before any implementation code.
- **Universal.** No place, person or building names; every case is a parametric primitive.
- **Commercial-safe.** Ideas only from BSD-3 / MIT sources; Pillow optional (MIT-CMU); QuadriFlow through Blender
  over files; no SAM, AGPL, NC code or weights, nvdiffrast, 2DGS, SuperPoint or GlueStick.
- **No invented geometry.** Recesses need data or free space behind; volumes need outlines in ≥ 3 views ≥ 30°
  apart and MDL acceptance.
- **Thresholds from noise or geometry**, derived in §17.3. After two failed fix attempts the root cause is redone.
