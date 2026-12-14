# The roof-plane tolerances scale with the cloud's own point spacing

Status: method chosen
Fix attempts: 0

## 1. Root cause

The regress baseline reports "parts explain only 0% of the roof points" on about 29 of 53 cards,
including cards that otherwise pass (baseline run of 2026-12-14, table `regress_baseline.md` next
to the scene's factory logs). The message comes from:

```python
# .claude/skills/360-outline-fit/scripts/structure_card.py:690-692
card["fit"] = {"roof_points_in_planes": round(used / max(1, len(R)), 3)}
if card["fit"]["roof_points_in_planes"] < o["min_explained"]:
    card["needs_review"].append(f"parts explain only {card['fit']['roof_points_in_planes']:.0%} of the roof points:"
```

`regress.py` feeds the 3DGS splat cloud (model bbox ± pad) to `build_card`. The fit gates are
absolute metres tuned for a dense photogrammetric cloud:

```python
# .claude/skills/360-outline-fit/scripts/structure_card.py:50-51
DEFAULTS = dict(cell=0.5, pad=1.0, min_roof_h=2.0, top_band=0.6, ransac_thr=0.12, ransac_iter=400, min_plane_pts=40,
              ... normal_deg=12.0, normal_rms=0.05, ...
```

Measured on the reference scene (splat_full.ply at opacity 0.1, world_align.json, village_v8 boxes,
12 buildings): roof-point median nearest-neighbour spacing is 0.077–0.42 m — 1.3× to 7× the spacing
the 0.12 m band assumes. Two gates bite, in this order:

- the distance band (`structure_card.py:238`, `:246`): `np.abs((Q - tri[0]) @ n) < o["ransac_thr"]`
  keeps too few inliers on a sparse cloud;
- the cell-planarity vote (`structure_card.py:221`): `cell_normals(Q, o["cell"], o["normal_rms"])`
  with 0.05 m rejects most splat cells, and a hypothesis is scored only on cells with a normal.
  Diagnosed on S01: at 0.12 m the distance inliers number 1122, but only 29 of them carry a cell
  normal — 29 < `min_plane_pts` 40 — so zero planes are accepted and the card explains 0%.

Ruled out by measurement: wrong frame/units (the baseline command reproduces the baseline numbers
exactly), the box (tight, no-pad and z-capped boxes are inconsistent across buildings), opacity
(0.5 leaves 188k points), and `points.ply` (COLMAP output is unusable: 68 points in the E17 box).

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| Fischler & Bolles 1981, "Random sample consensus" | https://dl.acm.org/doi/10.1145/358669.358692 | ACM, © owner; paper cited for the algorithm, no code or text copied | RANSAC: the inlier band is set at the measurement-noise scale, not as a universal constant. | The rule that the band follows the data's own noise/spacing. |
| Schnabel, Wahl & Klein 2007, "Robust primitive extraction" | https://onlinelibrary.wiley.com/doi/10.1111/j.1467-8659.2007.01036.x | Elsevier/Eurographics, © owner; paper cited, no code copied (their code is research-only) | Sets the extraction tolerance relative to data resolution and noise. | Tolerances scale with the cloud, never fixed across sources. |
| Xu, Jiang, Shan, Zhang & Li 2016, Remote Sensing 8(1):5 | https://www.mdpi.com/2072-4292/8/1/5 | CC BY 4.0 (publisher, article licence) | Counts a point only when distance and normal angle both pass. | Keep the distance+normal joint test; scale its distance tolerance with the cloud. |
| Open3D | https://github.com/isl-org/Open3D | MIT (`LICENSE`, "The MIT License (MIT)") | `plane_segmentation` uses one fixed distance threshold for every cloud. | The contrast case: a fixed band is exactly what fails on a sparser source. No code copied. |

## 3. Method

- `build_card` measures the roof points' own spacing: median nearest-neighbour distance
  (cKDTree, k=6, subsample ≤ 20000 with the card seed). One factor
  `f = max(1, spacing / ref_spacing)` with `ref_spacing = 0.06 m` — the spacing the defaults assume
  (2 × 0.06 = 0.12 and 0.83 × 0.06 ≈ 0.05, so a dense cloud keeps f = 1 and its tuned behaviour).
- `ransac_thr` and `normal_rms` scale by f; everything else is unchanged. `merge_off` stays fixed:
  its two-sided median-residual gate (0.25 m) already exceeds the splats' local scatter
  (measured median local plane residual 0.035–0.13 m).
- `card["fit"]` records `spacing_m` and the effective `ransac_thr`, so a reviewer sees which band
  produced the percentage.
- Why both gates: the S01 diagnosis shows the vote gate, not only the distance band, caps the score
  (29 < 40). Scaling only the band (a k·spacing sweep, k = 1…4 on the 12 buildings) lifts S01 to
  0.10–0.66 but leaves the vote cap in place; scaling both gives the numbers below.
- Test-set result (12 buildings, same inputs as section 1), default → fixed explained share:
  C1 0.276→0.574, E08 0.251→0.827, E17 0.571→0.839, E19 0.0→0.605, N01 0→0, N02 0→0,
  S01 0→0.693, S04 0.388→0.545, SW3 0→0, SW8 0.576→0.847, W1 0.148→0.341, X01 0→0.
  The factor is 1 by construction at the reference spacing; no number was tuned to a flag — the
  values above are reported as they came out, including the ones that still fail.
- What it will not handle: roofs too sparse for any band (N01, N02, SW3, X01 stay 0 — honest
  needs-review, the cloud genuinely shows no roof plane); boxes that include courtyard walls or
  vegetation (W1 stays low — honest); it does not change `min_plane_pts`, the kit rules or the
  0.6 `min_explained` flag.

## 4. Tests

Written as general rules, never as one building, file or machine.

Known-good (must pass):
- the existing dense synthetic suite (houses at ~60 pts/m², 0.02 m noise) is unchanged: f ≈ 1,
  kits, pitches and footprints as before;
- a sparse, noisy roof (≈ 0.24 m spacing, ≈ 0.09 m scatter) is still a kit and explains ≥ 0.6.

Known-bad (real failures, must fail):
- a card on a sparse noisy roof must not report the "parts explain only …" flag that the fixed
  0.12 m band produced on nearly every regress card (measured 0.41 before the fix on the synthetic
  case, 0% on 29 of 53 real cards).

Heavy run (not in CI): `regress.py` over the reference scene with the baseline's exact arguments,
compared against `regress_baseline.md` (54 buildings, pass 11, fail 43; the 0%-explained cards must
become real percentages or honest needs-review rows).