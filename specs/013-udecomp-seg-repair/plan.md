# Implementation Plan: udecomp segmentation, parent-plane locking and repair tree

**Branch**: `013-udecomp-seg-repair` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md) (section 15)

## Summary

Each module and its sources:

- **Segmentation**, as odds on the k-NN graph (Rabbani 2006, rewritten so that soft boundaries only halve the
  odds), plus peeling of linear structures (Demantké 2011) and convexity grouping into parts (LCCP, Stein 2014).
- **Parent-plane lock**, from an array's pooled support plane (GlobFit, Pauly 2008), kept by MDL.
- **Repair tree** of section 8, with a family action that refits all top-k families.
- **Pipeline**, which joins every stage up to a validated card.

## Technical Context

Python 3.8+ syntax, numpy 1.x and 2.x, scipy ≥ 1.8. Plain test scripts. On Windows, only light local scripts run;
GitHub CI and the Ubuntu box run the suite.

## Changes

| File | Change |
|---|---|
| `udecomp/segment.py` (new) | k-NN graph, edge log-odds, surface patches, tube peeling, adjacency and convexity |
| `udecomp/group.py` | `assemble`: patches to parts (convexity, coaxial, same-N N-gons) |
| `udecomp/coplanar.py` (new) | Support plane of an array, prism face lock, axis lock, MDL test |
| `udecomp/repair.py` (new) | Diagnosis, child / split / family / mesh actions, stop rules, cycle hash |
| `udecomp/pipeline.py` (new) | Raw cloud → card |
| `udecomp/cases.py` | B11 wall (with fold and step controls), wall with frames (good, fence, tilted) |
| `tests/test_segment.py`, `tests/test_parent_lock.py`, `tests/test_repair_e2e.py` (new) | Acceptance scenarios |
| `tests/test_udecomp_synth.py` | Asserted stages up to 8 |
| `.github/workflows/ci.yml` | Three steps in job `udecomp` |
| Docs | Research note revision 5 (section 15), this spec, settings log row 124 |

## Constitution Check

- **Research note first.** Section 15 was written and committed before any implementation code.
- **Universal.** Every case is a parametric primitive.
- **No tuned thresholds.** See FR-002.
- **No new dependency.**
