# Implementation Plan: udecomp watertight builder, Blender bridge and real-cloud CLI

**Branch**: `014-udecomp-builder-cli` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md) (section 16)

## Summary

- **Builder**: card to models (the inverse of `params()`), then one manifold3d solid per family, tessellated at
  σ̄. Joins run in build order: weld by moving the child within the 3σ̄ contact rule, union, subtract. An
  offset-wrap fallback closes open and failed parts (the Alpha Wrapping idea, with manifold's level set).
- **Check and export**: an independent numpy watertight check, then OBJ / GLB / PLY with per-part groups and
  the median colour.
- **CLI**: own PLY reader, PCA + MST normals, σ and σ_n measured from the cloud, then `pipeline.run` → card →
  build → summary.
- **Blender**: a thin 4.2 LTS script over files. The existing `mesh_check.py` checks its `.blend`.

## Technical Context

Python 3.8+ syntax, numpy 1.x and 2.x, scipy ≥ 1.8, manifold3d ≥ 3 (optional, tested on 4.0.0), Blender 4.2 LTS
(external). Plain test scripts. On Windows, only light local scripts run; GitHub CI runs the suite.

## Changes

| File | Change |
|---|---|
| `udecomp/build.py` (new) | Models from the card, family solids, joins, wrap, check, exports (lazy manifold3d) |
| `udecomp/meshio.py` (new) | Watertight check, OBJ / MTL / GLB / PLY writers and readers (numpy) |
| `udecomp/cloudio.py` (new) | PLY reader, normals (PCA + MST), σ / σ_n estimates, frames and lines readers |
| `udecomp/cli.py` (new) | `python -m udecomp.cli` |
| `udecomp/card.py` | Optional part `material` validated |
| `udecomp/cases.py` | G10 half-dome shell; G8 / G10 owned by the build test |
| `scripts/udecomp_to_blend.py` (new) | Blender 4.2 LTS bridge |
| `tests/test_udecomp_build.py`, `tests/test_udecomp_cli.py`, `tests/test_udecomp_blender.py` (new) | Acceptance scenarios |
| `tests/test_udecomp_licences.py` | L1: manifold3d only lazily in `build.py`; imports with manifold3d blocked |
| `tests/test_udecomp_synth.py` | Stage 6 asserted |
| `.github/workflows/ci.yml` | Core import check and CLI `--core` in `udecomp`; new job `udecomp-build`; Blender round trip; compile `scripts` |
| Docs | Research note revision 6 (section 16), this spec, settings log row 125 |

## Constitution Check

- **Research note first.** Section 16 was written and committed before any implementation code.
- **Universal.** Every case is a parametric primitive, and the CLI takes any PLY.
- **No tuned thresholds.** See FR-004.
- **New optional dependency.** manifold3d (Apache-2.0), builder only.
