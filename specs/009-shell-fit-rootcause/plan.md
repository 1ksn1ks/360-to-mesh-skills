# Implementation Plan: Shell fit root cause

**Branch**: `shell-fit-rootcause` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/shell-fit-rootcause.md](../../docs/research/shell-fit-rootcause.md)

## Summary

Make the outline fit's photo-side silhouette unbiased and independent of the model, give the repair session a 3D direction, and start the outline from the card's own numbers.

## Technical Context

Python 3.8+, numpy, scipy, opencv-python-headless (all existing dependencies). No Blender for the new code. Windows: GitHub CI only.

## Changes

| File | Change |
|---|---|
| `360-outline-fit/scripts/sil_ref.py` (new) | `splat_silhouette` (new and legacy), `cut_mask`, `clip_plane`, `card_prisms`/`in_card`, `cloud_audit`, `find_card` |
| `360-outline-fit/scripts/pf_fit.py` | Uses `sil_ref`: card selection, slope cut, the audit in each record, `--card` and `--sil-legacy` |
| `360-outline-fit/scripts/fit_diag.py` | `sil_diag` passes `grow_px`/`bridge_px` through. `summary` adds the 3D and ground lines first |
| `360-outline-fit/scripts/card_outline.py` (new) | Kit geometry mirroring `roof_kit` (faces and edges), parameters and bounds from a card |
| `360-outline-fit/scripts/card_model.py` (new) | CLI that writes `model.py` from `structure.json` |
| `360-build-factory/scripts/stage_sessions.py` | The shell goal and the fit hint name `card_model.py` |
| Skills docs | `360-outline-fit/SKILL.md` §4 and `references/model-format.md` |
| `tests/test_shell_fit_rootcause.py` (new) | All the known-good and known-bad cases of the note |
| `examples/synthetic_scene/run_example.py` | Card round trip: true numbers → `card_model.py` → `pf_fit --init` passes every frame |
| CI | One new step. The known-bad index, settings log row 120 |

## Constitution Check

- Research note pushed first.
- Universal rules only; no per-building values.
- No new thresholds: 0.3 m and 0.5 m are the existing margins, and the bounds come from `structure_card.DEFAULTS`.
- No new dependency.
