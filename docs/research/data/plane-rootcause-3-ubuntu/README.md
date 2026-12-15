# plane-rootcause-3-ubuntu — report-only data run

The four structure-card tests that failed in CI run 49539261877, reproduced and traced on Ubuntu.
No code fix, no threshold or rule change, no tuning, no merge. Every script here wraps or calls the
existing code; nothing under test was edited.

- Head at run time: `05fab104290d2600a0a98f4c353c285d00157bdc` (branch `plane-rootcause-3-data`, from `origin/card-shell-impl`).
- Date: 2026-12-15. Ubuntu. Python 3.12 with open3d 0.20.0 (the `rwqa` venv).
- `suite.txt` shows the full card suite on this machine fails exactly these 4 tests and nothing else.

## Commands

`PY` is the rwqa venv python (3.12, open3d 0.20.0). Run from the repo root.

```bash
$PY docs/research/data/plane-rootcause-3-ubuntu/run_failures.py > docs/research/data/plane-rootcause-3-ubuntu/failures.txt
$PY tests/test_structure_card.py > docs/research/data/plane-rootcause-3-ubuntu/suite.txt
$PY docs/research/data/plane-rootcause-3-ubuntu/trace_case.py chimney            # + small_patches, noise_outshot010, shapes_outshot_s2
$PY docs/research/data/plane-rootcause-3-ubuntu/sweep_outshot.py
```

`trace_case.py` monkey-patches logging wrappers onto the existing functions in its own process
(`planes_o3d.detect/_assign_nearest/_refit_assigned`, `structure_card.roof_planes/drop_under/
absorb_on_larger/merge_coplanar/edge_type/ridge_ok/volume_part`), calls the originals, and writes
`case_<name>.txt` (round-by-round trace) plus `case_<name>.json` (final card). Cases are the exact
clouds of the failing assertions: chimney seed 0 (rng 9000/9100/9200), small_patches (rng 83/84/85),
noise_sweep outshot sigma 0.10 (rng 1034/2034), shapes outshot seed 2 sigma 0.07 (rng 2302/3321).

## Reproduction status: 4 of 4 reproduced, messages identical to CI

| test | CI run 49539261877 | this machine |
|---|---|---|
| `test_known_bad_chimney_is_not_a_part` | kits `['building.flat','building.gable']` | same, seed 0 (`failures.txt`) |
| `test_small_patches_are_not_parts` | same two kits | same (`failures.txt`) |
| `test_noise_sweep` | outshot 0.1 needs-review "valley: L/T plan or crossing roofs" | same (`failures.txt`) |
| `test_shapes_on_five_seeds` | outshot seed 2 sigma 0.07, gable width 7.06 | same: width 7.062 (`failures.txt`) |

## Case findings (numbers from `case_*.txt`)

### chimney (seed 0) — the lid becomes `building.flat`

- 3 planes; the level lid hypothesis (plane 2, tilt 1.3°) holds 133 points in round 0, 162 by round 7,
  130 final; band 0.0553, offset d −4.6489.
- Labels never settle: changed points per round 1–9 = 18, 20, 18, 12, 6, 10, 7, 8, 6 → cap 10 hit →
  `needs_review: ["plane labels did not settle"]`.
- The 1.2×1.2 m lid plane picks up a contour strip of the roof slopes at the same height (z≈4.65):
  the part measures 9.51 × 1.65 m of roof extent (uncovered 0.596), cell area 7.00 m² ≥
  `min_part_m2` 6.0 → its own component (step edge to both slopes: median |za−zb| 0.809 >
  `step_m` 0.35) → `building.flat` part, no minor patch. The gable part is unaffected (width 6.039).

### small_patches — same mechanism, area exactly on the limit

- Lid plane: 119 points, tilt 0.5°, d −4.6155, band 0.0649; labels settle at round 8 (0 changed).
- Component cell area exactly 6.00 m² vs `min_part_m2` 6.0 → `area < min_part_m2` is false → not a
  minor patch → `building.flat` part (roof extent 1.43 × 7.24 m, uncovered 0.393). Step edge gap
  0.814 > 0.35 keeps it a separate component. The test's kits assertion fires first.

### noise_outshot010 — the shed boundary reads valley

- 3 planes (slopes 39.95/40.07°, shed 14.59°); labels settle at round 7.
- Shed↔far-slope boundary: median |za−zb| 0.176 ≤ `step_m` 0.35 → not a step; intersection level
  0.02° < `level_deg` 10; convexity na·d −1.553 < nb·d +0.169 → **valley** (26.5 m edge).
- The valley edge joins all 3 planes into one component → `valley: L/T plan or crossing roofs
  (not a kit shape)` → kits `['needs-review']`. `ridge_ok(0,1)` also fails: top-edge gaps
  [2.638, 6.66] > tol 0.4.
- Contrast with shapes_outshot_s2 (sigma 0.07): the same boundary has gap 0.680 > 0.35 → step →
  separate components. Between sigma 0.07 and 0.10 the boundary gap median falls below `step_m`
  (0.176 at 0.10) and the step flips to valley.

### shapes_outshot_s2 — kits right, gable width inflated by shed points

- 3 planes; shed↔far-slope gap 0.680 > 0.35 → step → separate components; kits
  `['building.gable','building.outshot']` with parent/joint correct; labels settle at round 6.
- Failure is the gable width: 7.062 vs 6.0 ± 0.4. The gable volume's roof extent is 7.93 m wide
  (expected 6.8 = 6 + 2×0.4) and centred at cy −0.529; the far-slope plane holds 3018 points where
  its own area (~48 m² at 60 pts/m²) accounts for ~2.9k.
- Mechanism: the shed plane (15.08°) and the far-slope plane (40.03°) extensions intersect at
  y≈−4.69, z≈2.58 (computed from the traced normals/offsets), inside the shed roof (y −6.1..−3.1).
  Shed points near that line lie within both planes' bands (~0.19–0.20 m) and the slope extension
  wins the |r|/band ratio on the shed side → they join the gable plane → its extent and stored
  width grow past the tolerance.

## Outshot noise sweep (`sweep_outshot.txt` / `.json`)

Seeds follow `tests/plane_finder_sweep.py` (house rng 10300+s, scene rng 50300+10·si+s), so the
0.05/0.07/0.10 rows are directly comparable with the round-2 sweep
(`../plane-rootcause-2-ubuntu/sweep-sp.txt`). Two pass rules, both from the repo's own tests, neither
tuned here: **kit** = kits == `['building.gable','building.outshot']` (round-2 rule);
**shape** = `T._check_shape` with the test's eave ladder (0.1 m below sigma 0.07, else 0.25 m).

| noise | kit pass | shape pass | failing seeds |
|---|---|---|---|
| 0.03 | 20/20 | 18/20 | shape: 11, 17 (eave_over 0.300, 0.296 vs 0.4±0.1) |
| 0.05 | 20/20 | 6/20 | shape: 0, 2, 3, 4, 5, 8, 9, 10, 11, 15, 16, 17, 18, 19 (eave_over 0.272–0.299 vs 0.4±0.1) |
| 0.07 | 18/20 | 5/20 | kit: 3, 8 (valley needs-review); shape also: 0, 1, 2, 5, 6, 7, 11, 12, 13, 14, 15, 18, 19 (gable width 6.81–7.36 vs 6.0±0.25) |
| 0.10 | 1/20 | 0/20 | kit: all but seed 18 (valley needs-review; seeds 1, 5, 7, 11, 13, 15 also "plane labels did not settle"); shape: all 20 (19 valley + seed 18 width 7.302) |

Round-2 comparison at the same seeds: outshot 0.07 kit 13/20 → 18/20 now; 0.10 kit 1/20 → 1/20
(unchanged); the 0.05 eave misses are the same 14 seeds as round 2. The 0.03 row is new (round 2
measured 0.02, kit 20/20). Every kit failure at 0.07/0.10 is the valley needs-review of
`noise_outshot010`; every shape failure at 0.07/0.10 with correct kits is the width inflation of
`shapes_outshot_s2`.

## Decisions taken unattended (recorded, no action taken)

- Sweep pass rule: both the kit rule (round-2 comparability) and the shape rule (the CI failure at
  seed 2 was a shape failure, invisible to the kit rule) are recorded; neither replaces the other.
- The 0.03 row replaces round 2's 0.02 row per the task spec; overlapping sigmas keep round-2 seeds.
- `eave_over` 0.27–0.30 at sigma ≤ 0.05 (outside 0.1 of the fixture 0.4) is recorded, not tuned.
- Open items for whoever picks this up next, all measured above and none fixed here: the level-lid
  hypothesis growing past `min_part_m2` (chimney, small_patches); the shed/slope boundary flipping
  step→valley between sigma 0.07 and 0.10 (noise sweep); shed points joining the far-slope plane at
  the plane intersection (width inflation); label oscillation at the 10-round cap (chimney seed 0,
  7 sweep seeds at 0.10).

## Files

- `README.md` — this file.
- `run_failures.py`, `failures.txt` — the 4 tests run individually; exact assertion output.
- `suite.txt` — full `tests/test_structure_card.py` run (FAILED: 4, the same tests).
- `trace_case.py` — the wrapper tracer; `case_chimney.txt/.json`, `case_small_patches.txt/.json`,
  `case_noise_outshot010.txt/.json`, `case_shapes_outshot_s2.txt/.json`.
- `sweep_outshot.py` — the sweep; `sweep_outshot.txt`, `sweep_outshot.json`.