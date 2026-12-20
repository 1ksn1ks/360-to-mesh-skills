# Implementation Plan: Sparse-cloud structure card

**Branch**: `sparse-card-density` | **Date**: 2026-12-20 | **Spec**: [spec.md](./spec.md)

## Summary

The structure card's plane vote only scores points that have a normal, and a normal exists only for a 0.5 m cell with at least 6 points. At 0.35 points per square metre a cell holds one point, so the vote is empty and the 40-point floor can never pass. The card also rejects a box whose text starts with `-`, because argparse reads that token as a flag.

The dense path stays. A roof whose median occupied cell holds fewer than 6 points uses 6-neighbour normals, a support floor scaled from the existing 6 and 40, a spacing-wide connection, a convex-hull area, and a ridge tolerance that accounts for one missed sample. The inlier band stays 0.12 m. The method, the licences and the limits are in [docs/research/sparse-card-density.md](../../docs/research/sparse-card-density.md), pushed as `305f277` before this code.

## Technical Context

**Language/Version**: Python 3.8+ (CI 3.12)

**Primary Dependencies**:
- numpy and scipy, already in `requirements.txt`. `cKDTree.query` and `ConvexHull` are called. No SciPy source is copied. SciPy's licence is BSD-3-Clause (`LICENSE.txt`).
- argparse's `=` form for a value that starts with `-` (CPython, PSF-2.0). No CPython source is copied.

**Testing**: `python tests/test_structure_card.py` in the existing CI step. No workflow edit. Not run on the Windows authoring machine.

**Constraints**: no new geometry library, no photo lines, no dense step, no change to `roof_kit.py`, `kit_checkers.py`, `artifact_gate.py` or `mesh_check.py`. Thresholds are not tuned.

## Constitution Check

- I. Prior art: SciPy BSD-3-Clause (used as a call), Open3D MIT and PCL BSD-3-Clause (the kNN-normal and metric-band idea; not imported; Open3D's patch detector already failed this card), CGAL Shape Detection (header SPDX `LGPL-3.0-or-later OR LicenseRef-Commercial`, warning text says GPLv3+; not called), LIMAP BSD-3-Clause (the right tool when a face has fewer than 6 points; not this bug). PASS
- II. Research note pushed first (`305f277`). This change edits that note in the same commit as the code, which is what `research-first` requires. PASS
- III. Bounds, none tuned:
  - 6 neighbours: the existing cell minimum.
  - 0.05 m RMS and 0.12 m band: unchanged.
  - Floor `min(40, max(6, ceil(40 × λ / 24)))`: 24 pts/m² is 6 points in one 0.5 m cell, and 40 is the existing floor.
  - Ridge tolerance `max(0.4, tan(pitch) × spacing + 0.12)`: one sample step off the ridge, plus the existing band. Dense cards leave the spacing unset, so the tolerance stays 0.4 m.
  PASS
- IV. One rule for every cloud. No place names, no cameras, no GIS. PASS
- V. CI is the only runner here. The owner gets an Ubuntu block for the real cloud. PASS

## Design

All of this is in `.claude/skills/360-outline-fit/scripts/structure_card.py`. `build_card` copies `o` before it writes the sparse flags, so `DEFAULTS` is not mutated.

- `median_cell_count(Q, cell)`: median occupancy of the occupied plan cells.
- `median_spacing(Q)`: median plan distance to the nearest other point (`cKDTree`, k = 2).
- `hull_area(xy)`: `ConvexHull.volume` in 2D, else 0.
- `support_floor(Q, o)`: the scaled floor above. A hull with no area keeps 40.
- `knn_normals(Q, k, planar_rms)`: one upward normal per point from k = 6 neighbours. A short neighbourhood, a line (`sv[1] < 0.05`) or an RMS over `planar_rms` leaves a missing normal.
- `link_components(Q, radius)`: union-find on `query_pairs`. The radius is `max(cell, spacing) × √2`, the same 8-connected diagonal the dense grid uses.
- `ransac_planes`: the sparse flag selects `knn_normals` and `link_components`. The vote, the 0.12 m keep, and the largest-component cut stay.
- `roof_graph`: the grid cell widens to the spacing so two samples one step apart still share an edge.
- `ridge_ok`: the tolerance above, only when `link_spacing` is set.
- `build_card`: sets `sparse`, `link_spacing` and `min_plane_pts` when `len(R) >= 6` and the median cell count is under 6. Part area on that path is `hull_area`.
- `bind_numeric_values(argv)`: joins `--opt` with a following negative number or comma list into `--opt=value`. Positive values stay two tokens.
- `main`: parses the joined argv.

`references/structure-card.md` states the same rule in the plane step and points the defaults line at entry 117.

## Tests

`tests/test_structure_card.py` adds a private generator (it does not draw from the module RNG the dense houses share):

- `test_sparse_flat_is_a_roof`
- `test_sparse_gable_is_a_roof`
- `test_sparse_wave_is_not_a_roof` (known-bad)
- `test_negative_box_is_a_value` (known-bad: the old exit 2)

`tests/known_bad/README.md` indexes the wave and the negative box. Settings row 117 is the next row after main's 116.
