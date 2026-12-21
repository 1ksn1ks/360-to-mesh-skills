# Implementation Plan: Universal decomposition, steps 4–5

**Branch**: `feat/universal-decomp-step2` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md) (section 14)

## Summary

Steps 4–5 of section 11 on top of Spec 011. Families become models that can be priced. MDL scores every family with the 3D, silhouette, free-space and crease terms, plus the hard free-space reject and the 30-bit tie rule. Grouping merges coaxial revolves, codirectional planes and N-gon facets, and finds translational and rotational arrays with masks. A card emitter writes the result with locked welded seams for stage 6.

## Technical Context

Python 3.8+ syntax, numpy 1.x and 2.x, scipy ≥ 1.8. Plain test scripts, no pytest. Windows: research, design and code only; GitHub CI and the Ubuntu box run the tests.

## Changes

| File | Change |
|---|---|
| `udecomp/models.py` (new) | Prism, Extrusion, Revolve, Sweep, Loft, Array, Mesh (same-surface copy and octree proxy) |
| `udecomp/fit.py` (new) | Per-family least-squares fits for one part; robust to outliers and unseen faces |
| `udecomp/views.py` (new) | Ring cameras, view subsample, splat rendering, observed evidence |
| `udecomp/mdl.py` (new) | Thinning, the six DL terms, hard reject, tie rule, λ calibration, candidate scoring |
| `udecomp/group.py` (new) | Coaxial, codirectional and N-gon merges; family-free array search with a pooled base |
| `udecomp/card.py` (new) | `card.json` emitter, join inference, build order, validator |
| `udecomp/profile.py` | `segment_profile(z, rho)` split out of `revolve_profile` |
| `udecomp/cases.py` | Ring of pillars (G6r), B13; registry owners moved to the new tests |
| `tests/test_mdl.py`, `tests/test_arrays.py` (new); `tests/test_udecomp_synth.py` | Acceptance scenarios; asserted stages now up to 5 |
| `.github/workflows/ci.yml` | Two steps in job `udecomp` |
| Docs | Research note revision 4 (section 14), this spec, settings log row 123 |

## Constitution Check

- Research note first: section 14 is the design, plus the seven method changes testing forced.
- Universal rules only: every case is a parametric primitive; no building, place or path.
- No tuned thresholds: see FR-002.
- No new dependency: manifold3d is named in the card for stage 6, not imported.
