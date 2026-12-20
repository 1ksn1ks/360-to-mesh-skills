# Pano sparse cloud vs structure_card.py — test results (2026-12-20)

Report-only test: run `.claude/skills/360-outline-fit/scripts/structure_card.py` (unmodified) directly on the
georeferenced panorama sparse cloud. Inputs: `~/pano_brezovica/georef/sparse_points.ply`,
`~/pano_brezovica/georef/georef_report.json`. Cards: `c01..c08_structure.json` next to this file.
Python: `~/360-to-mesh-skills/.venv-georef/bin/python` (3.12.16, numpy 2.5.5, scipy).

## 1. Cloud statistics

Georeference (report): pass, scale 25.2795 m/unit, inlier median 3D error 0.9244 m (horizontal 0.5036,
vertical 0.4049, max 2.8567), 366/366 frames inliers, scale rel. sigma 0.00079.

| quantity | value |
|---|---|
| points | 220,615 (binary_little_endian PLY, xyz float32 + rgb) |
| raw bbox | x −1351.79…5531.15, y −6249.62…1699.09, z −316.03…1183.73 (dominated by a few outliers) |
| core extent (0.5–99.5 pct) | x −447.46…440.72, y −357.32…334.39, z −15.82…13.15 → 888.17 × 691.71 m |
| core points / density | 216,866 pts, **0.353 pts/m²** |
| Z percentiles (all) | p1 −14.92, p25 −11.96, p50 −11.02, p75 −7.70, p95 −0.02, p99 +9.88 |
| height above local ground (pct) | p50 0.15, p75 1.50, p90 4.48, p95 7.21, p99 15.58 |
| elevated mask (≥ 2.5 m) | 39,780 pts (18.0%) |

Local ground: per-2 m-cell 15th-percentile z, nearest-cell fill, 5×5 smoothing. Detected ground levels inside
the tested boxes: −11.37…−12.56 (consistent with the cloud-wide p50 −11.02).

Density per 0.5 m cell in the core: 111,371 occupied cells, median **1.0 pt/cell**; only 4,376 cells (3.9%)
hold ≥ 6 pts and 209 hold ≥ 40 pts.

## 2. Cluster detection (height-based, no GIS/OSM, no names)

Elevated mask (≥ 2.5 m above local ground) → 1 m grid, 8-connectivity components → 32 clusters with ≥ 100 pts
→ top 8 by point count. Caveat: height alone cannot separate buildings from trees/towers; c01 carries 178 pts
above +25 m (tower/spike), c07 is 60.9 × 21.4 m at 0.83 pts/m² (row-like, likely vegetation). Reference
buildings in the same village (`~/church_test/brezovica` structure cards) are ≈ 10–14 × 5–7 m, so the 11.6–60.9 m
boxes are merged clusters, consistent with the 0.92 m georeference scale.

## 3. structure_card.py runs (defaults except `--scale-source gps --scale-residual 0.9244`)

All runs: `--cloud sparse_points.ply`, box from §2, `--id c0N`, card → `c0N_structure.json`.
Note: boxes with negative coordinates need the `--box=x0,y0,x1,y1` form; `--box -68.41,...` makes argparse
treat the value as an option → exit 2 (hit on c01–c06 on the first pass; rerun with `--box=`).

| id | box (x0,y0,x1,y1) | size m | cl. pts | pts/m² | exit | cropped | roof pts | planes/parts | kits | inlier_rms | uncovered | needs_review |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| c01 | −68.41,−11.52,−34.27,17.46 | 34.1×29.0 | 5,988 | 6.05 | 1 | 18,452 | 3,816 | 0/0 | — | — | — | parts explain only 0% |
| c02 | −18.26,1.69,17.83,26.61 | 36.1×24.9 | 5,653 | 6.29 | 1 | 10,941 | 3,182 | 0/0 | — | — | — | parts explain only 0% |
| c03 | −32.52,23.08,6.77,54.68 | 39.3×31.6 | 2,816 | 2.27 | 1 | 9,579 | 3,555 | 0/0 | — | — | — | parts explain only 0% |
| c04 | −13.57,−45.24,9.17,−26.81 | 22.7×18.4 | 2,294 | 5.47 | 1 | 6,346 | 1,447 | 0/0 | — | — | — | parts explain only 0% |
| c05 | −87.20,−29.41,−46.12,7.95 | 41.1×37.4 | 1,681 | 1.10 | 1 | 12,801 | 3,256 | 0/0 | — | — | — | parts explain only 0% |
| c06 | −15.48,−15.99,−0.50,−10.58 | 15.0×5.4 | 1,105 | 13.64 | 1 | 1,839 | 546 | 0/0 | — | — | — | parts explain only 0% |
| c07 | 56.42,178.91,117.32,200.30 | 60.9×21.4 | 1,076 | 0.83 | 1 | 2,524 | 1,370 | 0/0 | — | — | — | parts explain only 0% |
| c08 | 15.33,17.87,26.95,26.06 | 11.6×8.2 | 1,046 | 10.99 | 1 | 1,260 | 403 | 0/0 | — | — | — | parts explain only 0% |

Exit 1 = card written, no parts (no roof surface extracted). Every card: 0 parts, 0 minor patches,
`fit.roof_points_in_planes = 0.0`, same needs-review line. No kit, no inlier_rms, no uncovered anywhere.

## 4. Universal diagnosis

**structure_card.py does not work on the sparse panorama cloud as-is: 0/8 clusters yield any plane.**
The failure is upstream of the kit logic and is deterministic, with three linked bottlenecks:

1. **Grid constants assume a dense cloud.** Core density is 0.353 pts/m² → median 1.0 pt per 0.5 m cell;
   only 3.9% of occupied cells reach the 6-pt minimum of `cell_normals`. Per cluster, roof points sitting in
   valid-normal cells: 0.4% (c07) … 19.5% (c01). A cell without a normal does not vote, so RANSAC hypotheses
   are scored on almost nothing.
2. **`ransac_thr = 0.12 m` vs ~0.5–1 m point spacing.** 200 random 3-point hypotheses per cluster: median score
   0 everywhere; max 28 (c01), 6–7 (c02/c05/c06), 0–9 (others) — all below `min_plane_pts = 40`. Widening the
   band to 0.5 m only lifts the best cluster to 40 (borderline); all others stay ≤ 9. No plane is ever accepted.
3. **Top band thins the roof skin further.** Per-cell p90 − 0.6 m: c08 keeps 403 of its 1,069 points above
   ground+2 m (38%); the surviving skin is what stages 1–2 must work with.

What does work on this cloud: crop (1,260–18,452 pts/box), ground level (−11.4…−12.6, matches the scene),
box parsing (with the `--box=` caveat). The kit rules (gable/hip/shed/flat/outshot) are unreachable because
plane extraction returns nothing.

General rule this test establishes: any density-gated stage (pt/cell minimum, fixed RANSAC band, fixed point
floor) fails deterministically below ≈ 1 pt per 0.5 m cell. To handle sparse clouds the gates must scale with
local density (cell ≈ k/√density, band ≈ median point spacing, floor ∝ cell area × density) or segmentation
must use adaptive neighbourhoods; per-box tuning cannot fix it because the deficit is 10–100× everywhere here.

Also universal: height-above-local-ground clustering (this method) finds elevated clusters but cannot label
them building vs tree/tower without a shape test — all 8 candidates failed identically at the plane stage, so
kit classification is untestable on this cloud until bottleneck 1–3 are addressed.

## 5. Reproduction

Detection/diagnosis scratch scripts were run from /tmp (not committed). Cards regenerate with, e.g.:

```
~/360-to-mesh-skills/.venv-georef/bin/python .claude/skills/360-outline-fit/scripts/structure_card.py \
  --cloud ~/pano_brezovica/georef/sparse_points.ply --scale-source gps --scale-residual 0.9244 \
  --box=-68.41,-11.52,-34.27,17.46 --id c01 --out docs/research/data/pano-sparse-roof-test/c01_structure.json
```