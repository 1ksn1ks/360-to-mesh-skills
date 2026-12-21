# Implementation Plan: Universal decomposition, steps 1–3

**Branch**: `feat/universal-decomp-step1` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md)

## Summary

A standalone library for build steps 1–3 of the note's section 11: the synthetic suite, the noise model and the kinematic classifier with the faceted-revolve path. It needs only numpy and scipy, so CI can test the maths without Blender or a GPU.

## Technical Context

Python 3.8+ syntax, numpy ≥ 1.21 (works with 1.x and 2.x), scipy ≥ 1.8. Plain test scripts, no pytest. Windows: research, design and code only; GitHub CI and the Ubuntu box run the tests.

## Changes

| File | Change |
|---|---|
| `udecomp/synth.py` (new) | Surface samplers (box, extrusion, revolve / N-gon revolve, helix tube, ellipse cylinder, blob), the section 10 degradation, slice silhouette rays |
| `udecomp/cases.py` (new) | G1–G9, G5b, G5h, B1–B10, B12 with fixed seeds; registry with the owning test and stage |
| `udecomp/noise.py` (new) | RANSAC planes with normal agreement, κ and σ_n calibration, σ_i, crease weights, Poisson-disk thinning, PCA normals, inverse-depth bias model, per-source confidence, weighted-median fusion |
| `udecomp/kinematic.py` (new) | Plücker scatter matrix, k, class, top-k card families with a point-level check, low-confidence flag |
| `udecomp/profile.py` (new) | r(z) bins and line / arc / cubic segmentation by description length |
| `udecomp/ngon.py` (new) | Facet merge (rulings or a normal cone), axis point, coverage-aware harmonic spectrum, IRLS with piecewise-linear R(z) and one-sided ray loss, free-space violations |
| `tests/test_udecomp_synth.py`, `test_noise_model.py`, `test_kinematic.py`, `test_ngon_merge.py`, `test_udecomp_licences.py`, `udecomp_testlib.py` (new) | The acceptance scenarios |
| `.github/workflows/ci.yml` | Job `udecomp` (numpy + scipy only); `udecomp` in the compile step |
| `.github/scripts/research_first.py`, `AGENTS.md` | The rule covers `udecomp/` |
| Docs | Research note revision 3 (licences, section 13), this spec, settings log row 122 |

## Constitution Check

- Research note first: the note is the design; section 13 records what testing changed.
- Universal rules only: every case is a parametric primitive; no building, place or path.
- No tuned thresholds: see FR-002. Three method changes (section 13) come from failing tests and are argued there, not tuned.
- No new dependency: numpy and scipy are already in `requirements.txt`.
