# Feature Specification: one check of size and coverage, `support.py` out

**Feature Branch**: `023-universal-sil-coverage`

**Created**: 2026-12-23

**Status**: Implemented; the full suite on Ubuntu is open

**Input**: Close the gaps that spec 022 left, for any object: a model of the wrong size, evidence that is looked up by part name, a `not`
box that excuses a missing part. One place for it, `sil_ref.py`. Shrink first: no new script file, and scripts, tests and
docs each end below `94eb2a3`.

Research note: [docs/research/023-universal-sil-coverage.md](../../docs/research/023-universal-sil-coverage.md).

## Deletion list (written before the code)

Baseline `94eb2a3`: 62 scripts with 19,497 lines, 34 test files with 9,818 lines, 144 documents with 15,227 lines.

| Removed | Lines | Why |
|---|---|---|
| `support.py` | 272 | Asks for evidence by part name. The two proof frames of every PARTS.md row are the rule for any part |
| In `sil_ref.py`: the outline filled from points (`splat_silhouette`, `band_iou`, `make_cut`, `keep`, `ground_rise`) | about 105 | On a sparse cloud it cannot tell a right model from one that lacks a quarter |
| In `pf_fit.py` and `fit_diag.py`: its use, `--sil-z0`, `--sil-legacy`, `--point-radius` | about 80 | Same |
| In `mesh_check.py`, `artifact_gate.py`, `factory_runner.py`, `stage_sessions.py`: `--support`, `--evidence`, `--openings`, `--index`, `gate.support_evidence` | about 60 | No caller left |
| `test_support.py`, `test_shell_fit_rootcause.py` | 326 | Their subject is gone. What still holds moves to `test_contact_region.py` and `test_fit_diag.py` |
| `shell-fit-rootcause.md`, `shell-fit-and-infill-support.md`, specs 008 and 009 | 903 | They describe that outline and wall rules that went before. In git at `94eb2a3` |

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The model is as large as its photos show (Priority: P1)

1. **Given** a right model and boxes up to 3 % off, **Then** nothing fails.
2. **Given** a model that is 15 % too short, 15 % too long or 25 % too low, **Then** the check fails and names the end, the metres and a photo.
3. **Given** one badly drawn box among good ones, **Then** a right model still passes.
4. **Given** a side that something hides in every photo, or boxes that do not show the whole object, **Then** the line says what was not
   measured. It is never a pass.
5. **Given** an early stage, **Then** the line is a note.

### User Story 2 - `not` cannot hide a missing part (Priority: P1)

1. **Given** a `not` box over a missing end, **Then** the size check fails all the same.
2. **Given** points that a `not` box takes out, **Then** the gate shows the place, the size and a photo of the largest group.

### User Story 3 - No rule reads a part name (Priority: P1)

1. **Given** a window, a gate leaf or a mirror, **Then** each needs what every PARTS.md row needs: two proof frames, 30 degrees apart.
2. **Given** an old config with `gate.support_evidence`, **Then** it works and the key is ignored.
3. **Given** a skill text, a prompt, a config or a CI step, **Then** it names no removed script, flag or key.

### User Story 4 - The fit is not judged by an outline made from points (Priority: P2)

1. **Given** no masks, **Then** a frame passes on its edges, and the whole model must beat its displaced copies.
2. **Given** true masks (`--sil-dir`), **Then** the limit of 0.9 holds as before, and an empty mask is named.

## Requirements *(mandatory)*

- **FR-001**: No new script file. Scripts, test lines and document lines each end below the baseline.
- **FR-002**: Size and coverage live in `sil_ref.py`, in numpy, with one entry for `mesh_check.py` and `pf_fit.py`.
- **FR-003**: Every limit has its source in the research note. None is tuned to pass a scene.
- **FR-004**: A missing input is "not run", never PASS.
- **FR-005**: Every new check has known-good and known-bad cases on an object that is no building and on a building.

## Success Criteria

- **SC-001**: At most 61 scripts, fewer than 9,818 test lines, fewer than 15,227 document lines.
- **SC-002**: All known-good and known-bad cases of the research note, section 4, are tests.
- **SC-003**: The full suite passes once on Ubuntu before `main` moves.
