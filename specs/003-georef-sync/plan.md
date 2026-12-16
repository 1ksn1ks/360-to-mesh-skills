# Implementation Plan: Time sync between the extracted frames and the drone's GPS track

**Branch**: `georef-sync` | **Date**: 2026-12-16 | **Spec**: [spec.md](./spec.md)

## Summary

The frame-time model (count: one frame every D/n) was assumed, never checked. An extractor that spreads n frames from the first to the last video frame differs by 1/(n−1) in rate: up to 0.97 s at the end of a 368 s flight. At 8.6 m/s that reproduces the real failure.

Add a grid search over the offset and rate factor, each trial scored by a robust similarity fit against the track. Use the best times, and gate on window edges and on how well the sync is determined. The method is in [docs/research/georef-sync.md](../../docs/research/georef-sync.md).

## Technical Context

**Language/Version**: Python 3.8+ (CI 3.12)

**Primary Dependencies**: numpy, scipy (BSD-3, `Rotation.align_vectors`; already in requirements), srt (MIT), pymap3d (BSD-2), COLMAP CLI (BSD-3)

**Testing**: `tests/test_georef_sparse.py`: pure sync cases in the main job; rig sync cases on COLMAP 4.2.1

**Constraints**: drone GPS only; no heavy runs; the real check is the owner's Ubuntu run

## Constitution Check

- I. Prior art: Kalibr (BSD, four clauses), evo (GPL-3, idea), Gyroflow (GPL-3, idea), ODM srtparser (AGPL-3, idea), mapillary_tools (BSD-2), telemetry-parser (MIT/Apache), SciPy (BSD-3), FAST-LTS (paper). PASS
- II. Research note pushed first (`3d3e925`). PASS
- III. Windows and bounds come from mechanisms and specs (fence-post 1/(m−1), frame interval, u-blox CEP, DJI accuracy), not from this run. PASS
- IV. Drone GPS only, generic names. PASS
- V. CI only; read-only diagnostic and rerun for the owner. PASS

## Design

- `similarity_fit(src, dst)`: SciPy Kabsch, plus the closed-form scale and translation.
- `trial_score(src, dst)`: fit, keep the half with the smallest residuals, refit, take the median residual.
- `sync_search(centres, t_nom, track, m, acc3d)`:
  - windows; the common frame subset;
  - a coarse grid (end frames move h/10 per step), then a fine grid (one cue per step);
  - the edge flag; the band of equally good trials; the determination.
- `apply_sync(t, sync)`.
- `main`: after the nominal times, run the sync, drop frames outside the track, and add the checks. `--sync off` keeps the old path.
