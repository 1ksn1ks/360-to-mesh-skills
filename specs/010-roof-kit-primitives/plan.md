# Implementation Plan: Roof kit primitives

**Branch**: `roof-kit-primitives` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/roof-kit-primitives.md](../../docs/research/roof-kit-primitives.md)

## Summary

Give the card, the builder and the outline fit the volume types they could not name (apex roofs, N-gon and round roofs, caps on shafts). Keep the card's selection when one part is null. Score each card volume on its own. Make the flat kit match the card.

## Technical Context

Python 3.8+, numpy, scipy, opencv-python-headless (existing dependencies). `kit_shapes.py` is pure Python, so Blender and numpy share it. Windows: GitHub CI only (a local venv and Blender 5.3 reproduce the checks).

## Changes

| File | Change |
|---|---|
| `360-staged-modelling/scripts/kit_shapes.py` (new) | Walls, roof and named edges of the pyramid, cone and dome kits; outward winding; `signed_volume`, `closed` |
| `360-staged-modelling/scripts/roof_kit.py` | `pyramid_house`, `cone_house`, `dome_house`; `from_card` builds them; flat from the card's slab / parapet |
| `360-staged-modelling/scripts/kit_checkers.py`, `card_check.py` | Registry; footprint, facet count, pitch and apex checks |
| `360-staged-modelling/scripts/roof_logic.py` | Rake probes 1 cm to both sides of the gable face (flush verge) |
| `360-outline-fit/scripts/structure_card.py` | `apex_test`, `apex_part`, `revolution_fit` (shaft + cap profile, ring tests), `under_roof`, `cap_parts`, flat slab, `plan_region` for null parts |
| `360-outline-fit/scripts/card_outline.py`, `card_model.py` | New kinds from `kit_shapes`, plan outlines, view edges |
| `360-outline-fit/scripts/sil_ref.py`, `pf_fit.py`, `fit_diag.py` | Regions per part, `skipped`, `volumes_bad`, volume and skipped lines |
| Tests | `tests/test_roof_kit_primitives.py` (new) and its CI step; `test_build_hygiene.py` (kit builds, flush / short gables); `test_structure_card.py`; `test_shell_fit_rootcause.py` |
| Docs | Research note, this spec, known-bad index, settings log row 121, skill docs |

## Constitution Check

- Research note pushed first, CI-round-1 causes added before the fix.
- Universal rules only; no per-building values.
- No tuned thresholds. Every number in the code is either an existing card value (`ransac_thr`, cell, `min_explained`, `wall_ok`, `default_overhang`, 4 px) or comes from geometry (the (ℓ/4)·sin(pitch) hip miss, the 24-segment sagitta, the 270° cover, 3 of 4 quarters, the 1 cm poke band).
- No new dependency.
