# Implementation Plan: udecomp open items

**Branch**: `016-udecomp-open-items` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md) (section 18)

## Summary

- **Gain**: rule 3's 2 % margin on the recoded data (cutter band, child points); 30-bit floor kept.
- **Free space**: front-facing z-buffer, NCC visibility against a reference view, free depth up to the seen
  surface; read by the free-space term, the recess trigger and the volume carving.
- **Photographs**: texture, sky gradient and clouds, shadows, glass, foliage, exposure; textured outlines
  refused as volumes.
- **Remesh**: study of QuadriFlow settings and shrinkwrap against the unchanged gate.
- **Volumes**: box, cylinder, gable prisms; convex-hull silhouettes; MDL choice.
- **Speed**: identical-result changes (splat, memoised samples, difference caches); V′ applied.
- **Curved recess**: cutter from the outermost mouth sample to the floor along its axis.

## Technical Context

Python 3.8+ syntax, numpy 1.x and 2.x, scipy ≥ 1.8. Optional: manifold3d (builder), Pillow (non-PNG images),
Blender 4.2 LTS (external). Plain test scripts.

## Changes

| File | Change |
|---|---|
| `udecomp/repair.py` | Rule 3 on the recoded data; curved-face cutter span; see-through vs free in front |
| `udecomp/pipeline.py` | `_absorb_recesses` margin on the recoded data; V′ for the MDL view terms |
| `udecomp/render.py` | Free depth with NCC visibility; photograph effects; texture test |
| `udecomp/mdl.py` | Free-depth violations; sample memo use |
| `udecomp/views.py` | Faster `splat` with identical output |
| `udecomp/models.py` | Sample / crease memo with exact random-state restore |
| `udecomp/volumes.py` | Families, convex silhouettes, MDL choice, depth carving, textured-outline refusal |
| `udecomp/cases.py` | W3 (curved niche), W2 outliers variant, scenes without sky, V2 (unpointed cylinder) |
| `udecomp/cli.py` | Normals to the evidence; V′ |
| `scripts/udecomp_quadriflow.py` | `--shrinkwrap` |
| `scripts/udecomp_bench_views.py` (new) | Timings and card digest |
| `tests/test_udecomp_freespace.py`, `tests/test_udecomp_photo_effects.py` (new) | Acceptance scenarios |
| `tests/test_udecomp_recess.py`, `test_udecomp_volumes.py`, `test_udecomp_blender.py` | Added rows |
| `.github/workflows/ci.yml` | New tests in the matrix |
| Docs | Research note revision 8 (§18), this spec, settings log row 127 |

## Constitution Check

- **Research note first.** Section 18 is written and pushed before any implementation code.
- **Universal.** No place, person or building names; every case is a parametric primitive.
- **Commercial-safe.** Ideas only from BSD-3 / MIT sources; GPL tools only as separate programs; openMVS (AGPL)
  excluded; no SAM, no photo-projected textures, no VLM numbers.
- **No invented geometry.** Free space needs a point seen by photo-consistency or the sky; volumes need an
  untextured outline in ≥ 3 views ≥ 30° apart and MDL acceptance.
- **Thresholds from noise or geometry**, derived in §18.3. After two failed fix attempts the root cause is redone.
