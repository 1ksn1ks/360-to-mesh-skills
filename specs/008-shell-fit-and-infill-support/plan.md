# Implementation Plan: Shell fit diagnostics and infill support waivers

**Branch**: `fix/shell-fit-and-infill-support` | **Date**: 2026-12-20 | **Spec**: [spec.md](./spec.md)

## Summary

There are two separate fixes.

The first makes a failed outline fit actionable. pf_fit records why each frame failed and how the silhouettes differ. The stage line turns that into counts, a cause class and a direction. A re-score writes the file the factory reads.

The second gives support waivers a narrow scope. A waiver can never stand in front of the real failure. The roof contact test stops treating opening pockets as the wall top.

Derivations: [docs/research/shell-fit-and-infill-support.md](../../docs/research/shell-fit-and-infill-support.md).

## Technical Context

**Language/Version**: Python 3.8+ (CI 3.12)

**Primary Dependencies**: numpy (already required). `fit_diag.summary` uses only the standard library.

**Testing**:
- `tests/test_fit_diag.py` (new CI step)
- `tests/test_stage_sessions.py`
- `tests/test_support.py`

No Blender for the new cases. The Blender job still runs the example with mesh_check.

**Constraints**: no local test suite on this PC. Ubuntu verification goes in a paste-only block.

## Constitution Check

- I. Prior art: OpenCV (Apache-2.0), scikit-image (BSD-3), trimesh (MIT), Open3D (MIT), NetworkX (BSD-3), val3dity (GPL-3, idea only), Whiting et al. 2009 (paper). Licences read from their LICENSE files. No code copied. PASS
- II. The research note was pushed before the code (`09611a3`). PASS
- III. No new number. Offsets use the existing 4 px edge limit. "Systematic" is a strict majority, and counts are printed. Contact tolerances are unchanged. PASS
- IV. Generic names only. PASS
- V. CI only. PASS

## Design

- `360-outline-fit/scripts/fit_diag.py`:
  - `sil_diag(model_mask, ref_mask)` (numpy)
  - `frame_why(rec)`, `frame_cause(rec)`, `summary(frames)` (stdlib)
  - `TOO`: the direction words
- `pf_fit.py`:
  - `evaluate` stores `sil`, `limits` and `why`
  - `summary` logs the `fit_diag.summary` lines
  - `load_cloud` warns on an empty silhouette
  - `--eval-only` without a tag also writes `metrics.json`
- `stage_sessions.py`:
  - `_score_frames` uses `fit_diag.summary` and appends `FIT_SCOPE_NOTE`
  - `fit_metrics_files` ignores letter case in `work/planefit/<id>`
  - the no-verdict line names the searched places
  - the fit hint names `--out-dir`
- `support.py`:
  - `top_samples`, used for the roof meeting
  - `waiver_problem`
  - `check_mesh` applies waivers to contact only, and fails invalid waivers
- `artifact_gate.py`: `mesh_line(out_lines)`, with FAIL lines first.
- `mesh_check.py`:
  - `floating_parts(..., touch=touching)`
  - the EXEMPT support wording
- `exempt.py`: `support` in `RULES`, and the docstring states its scope.
- `360-staged-modelling/SKILL.md`: the scope of support waivers.
- Records: known-bad index rows, settings log row 119, CI step for `tests/test_fit_diag.py`.

## Not in this change

- The stage call cap (2400 s), the building budget, and `max_attempts`.
- Edge and IoU limits (4 px, 0.9), `TOL_M`, `--touch-m`, `--float-m`.
- The two-photo evidence rule itself.
