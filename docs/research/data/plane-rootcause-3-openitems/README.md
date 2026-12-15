# plane-rootcause-3-openitems — the section-6 stop's open items, measured

Report-only. No code, threshold or rule change, no merge. Branch `plane-rootcause-3-openitems`, head
`9ce654d`, run 2026-12-15 with the machine's `rwqa` venv (Python 3.12.16, open3d 0.20.0, numpy 2.5.5,
scipy 1.18.1), CPU only; no Blender, no llama-server touched. The four items the verify run stopped on
(`plane-rootcause-3-verify`, `docs/research/plane-detection-rootcause-3.md` section 6) are each run
twice: once on the current finder, once with M1. M1 is applied only on a scratch copy of the scripts
(`cp -r` + append `m1_patch.py`, the verify run's own method); the repo scripts are untouched.
`m1_patch.py` here is the note's section-6 patch, verbatim.

## Commands

```bash
PY=~/.venvs/rwqa/bin/python
REPO=/home/iksniks/pr3o
OUT=$HOME/pr3-openitems-out
D=$REPO/docs/research/data/plane-rootcause-3-openitems
mkdir -p "$OUT"
cp -r "$REPO/.claude/skills/360-outline-fit/scripts" "$OUT/m1-scripts"
cp "$REPO/docs/research/data/plane-rootcause-3-verify/m1_patch.py" "$OUT/m1_patch.py"
cat "$OUT/m1_patch.py" >> "$OUT/m1-scripts/planes_o3d.py"
cd "$REPO"
$PY $D/pr3oi.py latent  .                 --out $D/latent-a-current.txt
$PY $D/pr3oi.py latent  . --scripts "$OUT/m1-scripts" --out $D/latent-a-m1.txt
$PY $D/pr3oi.py sweep4  .                 --out $D/sweep-current.csv
$PY $D/pr3oi.py sweep4  . --scripts "$OUT/m1-scripts" --out $D/sweep-m1.csv
$PY $D/pr3oi.py stepped .                 --out $D/stepped-current.csv
$PY $D/pr3oi.py stepped . --scripts "$OUT/m1-scripts" --out $D/stepped-m1.csv
$PY $D/pr3oi.py eave    .                 --out $D/eave-current.csv
$PY $D/pr3oi.py eave    . --scripts "$OUT/m1-scripts" --out $D/eave-m1.csv
```

Seed streams: sweep4 and eave use `tests/plane_finder_sweep.py` streams (vols `10000+100*fi+s`,
scene `50000+100*fi+10*si+s`) with sigma→si `{0.10:3, 0.12:5, 0.15:4, 0.20:6}` for sweep4 and
`{0.03:0, 0.05:1}` for eave, so the 0.10/0.15 sweep rows and the 0.05 eave rows sit on the verify
run's exact clouds (200 overlapping M1 rows compared with `sweep-m1.json`: 0 differences; the 14
eave seeds and seed 14 at 0.15 reproduce). stepped uses `test_shapes_on_five_seeds` streams
(vols `2400+s`, scene `3400+10*s+k`). latent uses the exact test clouds (1034/2034 and 2400/3400).

## Files

- `pr3oi.py` — the runner (latent / sweep4 / stepped / eave subcommands).
- `m1_patch.py` — the note's section-6 M1 patch, verbatim; appended to the scratch copy only.
- `latent-a-current.txt`, `latent-a-m1.txt` — item (a): full tracebacks, hypotheses, labels, rounds.
- `sweep-current.csv`, `sweep-m1.csv` — item (b): 400 rows each (5 fixtures × 4 σ × 20 seeds).
- `stepped-current.csv`, `stepped-m1.csv` — item (c): 40 rows each (20 seeds × 2 σ × 2 parts).
- `eave-current.csv`, `eave-m1.csv` — item (d): 120 rows each (3 fixtures × 2 σ × 20 seeds).
- `run-logs/` — the runs' stdout (hit tables, miss lists).

## (a) The two latent failures M1 exposed

### a1 — `test_noise_sweep ('outshot', 0.15)` (test rng 1034/2034)

The cloud: gable `house(0,0,0,10,6,4.0,40)` + shed `house(0,-4.6,0,8,3,2.2,15)` at σ 0.15.
The 0.15 branch asserts `kits == expected or reviewed`.

| | current | M1 |
|---|---|---|
| rounds (assign calls) | 10 (cap) | 8 |
| settled | False | True |
| card needs_review | `['plane labels did not settle']` | `[]` |
| card kits | `['building.gable']` | `['building.gable']` |
| branch verdict | reviewed True → assertion **passes** | reviewed False → assertion **fails**: `('outshot', 0.15, ['building.gable'], [])` |
| hypotheses | plane 0: 2705 pts, tilt 39.84°, band 0.4100, extent 4.671 m, centroid (−0.02, 1.79, 5.03); plane 1: 4336 pts, tilt 37.36°, band 0.6094, extent 7.998 m, centroid (0.03, −2.78, 4.25) | plane 0: 2736 pts, tilt 40.07°, band 0.4124, extent 4.612 m, centroid (−0.01, 1.78, 5.04); plane 1: 4303 pts, tilt 37.48°, band 0.6071, extent 7.856 m, centroid (0.03, −2.81, 4.24) |
| labels | [2705, 4336], 150 unassigned (round 10) | [2736, 4303], 152 unassigned (round 8) |

Full tracebacks in `latent-a-current.txt` / `latent-a-m1.txt` (the M1 one is the verify `r1-m1.txt`
line verbatim; the current one prints "assertion passed" because the review flag is present).

- The lean-to never gets a plane on either finder: at σ 0.15 its 15° normal is 25° from the 40° face
  and the per-axis normal error is about 8.7° (note 3.5), so most lean-to points fall inside the 15°
  cone (M1) or are distance-assigned to the grown face (current); the 40° hypothesis keeps the whole
  lean-to (extent 7.86–8.00 m, centroid pulled to y ≈ −2.8) and the card reads one confident gable.
  This is the note's 3.7 regime ("σ ≥ 0.15: distance-only, as today"), not the crossing strip.
- Refinement of the verify wording ("confident gable-only card is neither, on current code and on M1
  alike"): the card is the same confident gable on both, but only M1 fails the branch. M1 settles the
  labels (8 rounds), so the "plane labels did not settle" review flag is gone and the card is neither
  the expected kits nor needs-review. On current code the labels never settle (10-round cap), the flag
  is present, and the branch would accept the card — the suite never reaches this row on current code
  because `test_noise_sweep` aborts earlier at outshot σ 0.10 (`r0.txt`: `('outshot', 0.1,
  ['needs-review'], ['b01_v1: valley: …'])`).

### a2 — `test_shapes_on_five_seeds` stepped seed 0 σ 0.02 (test rng 2400/3400)

Identical on current and M1, to the digit:

```
AssertionError: stepped seed 0 sigma 0.02: {'cx': -3.998, 'cy': -0.019, 'yaw_deg': 87.0,
 'length': 8.251, 'width': 8.483, 'ground_z': 0.004, 'wall_h': 5.888}
```

raised at `tests/test_structure_card.py:489` (`assert near(p["length"], …) and near(p["width"], …), p`),
re-raised with the seed/sigma context; full chains in both txt files.

- Rounds: 4, settled True (both finders). Hypotheses: two parallel level planes — plane 0: 3850 pts,
  tilt 0.01°, band 0.0584, extent 8.021 m, centroid (−4.00, −0.01, 6.00); plane 1: 3871 pts,
  tilt 0.02°, band 0.0608, extent 7.993 m, centroid (4.49, 0.04, 3.00). Labels [3850, 3871],
  920 unassigned. Card: `['building.flat', 'building.flat']`, needs_review empty.
- The planes are right (extents ≈ 8.0); the width 8.483 comes from `volume_part` measuring the extent
  over member points — the facing walls are pulled into the footprint box (the root-cause 1.2(d)
  mechanism). The two flats are parallel planes with no crossing line, so M1 changes nothing: both
  point normals agree with both planes, and distance decides exactly as on current code. Both parts
  of seed 0 fail (8.483 at cx −4 and 8.248 at cx 4.5 — the verify run's "widths 8.483 and 8.248").

## (b) Noise sweep σ 0.10 / 0.12 / 0.15 / 0.20, 20 seeds, all five shapes

Kit hits per fixture and σ (σ order 0.10, 0.12, 0.15, 0.20), current → M1:

| fixture | current | M1 |
|---|---|---|
| gable | 20 / 20 / 20 / 20 | 20 / 20 / 20 / 20 |
| hip | 20 / 20 / 19 / 10 | 20 / 20 / 20 / 11 |
| flat | 20 / 20 / 20 / 20 | 20 / 20 / 20 / 20 |
| outshot | 1 / 0 / 0 / 1 | 20 / 17 / 3 / 0 |
| stepped | 19 / 20 / 20 / 20 | 19 / 20 / 20 / 20 |

The sweep's pass rule binds only at σ ≤ 0.07 (kits) and σ ≤ 0.05 (eave); at these σ a miss is allowed
unless the kit is wrong, so the wrong-kit rows are the violations:

- current (6): hip seed 15 @0.15 `[gable, outshot]`; hip seed 4 @0.20 `[flat, shed, shed]`;
  hip seed 9 @0.20 `[shed, needs-review]`; hip seed 17 @0.20 `[flat, gable]`;
  outshot seed 14 @0.15 `[shed, shed]`; outshot seed 16 @0.15 `[gable, shed]`.
- M1 (7): hip seed 0 @0.20 `[flat, gable]`; hip seed 4 @0.20 `[flat, shed]`; hip seed 5 @0.20
  `[flat, shed]`; hip seed 9 @0.20 `[shed, needs-review]`; hip seed 11 @0.20 `[shed, needs-review]`;
  hip seed 17 @0.20 `[shed, needs-review]`; outshot seed 14 @0.15 `[shed, shed]`.

Needs-review rows per fixture@σ (current / M1): flat 0.10 6/6, flat 0.12 1/1, gable 0.10 2/0,
gable 0.20 1/1, hip 0.10 2/0, hip 0.12 3/4, hip 0.15 19/18, hip 0.20 20/20, outshot 0.10 20/0,
outshot 0.12 20/8, outshot 0.15 15/9, outshot 0.20 11/5, stepped 0.10 6/6.

- Seed 14 at 0.15 is kept in the set (same streams as the verify sweep) and reproduces on both
  finders: outshot `[shed, shed]`, the verify run's one wrong kit.
- Outshot σ 0.10: current 1/20 — seed 18 only (kits correct, width 7.302, review flag "plane labels
  did not settle"); the other 19 are the valley mechanism (needs-review "valley: L/T plan or crossing
  roofs"). M1: 20/20, zero needs-review — B15's crossing-strip fix, reproducing the verify bullet and
  the Ubuntu 1/20.
- σ 0.12 (new rows, no verify counterpart): outshot current 0/20 (20 valley) vs M1 17/20 (8
  needs-review); everything else 20/20 except hip 0.12 (20/20 both, 3/4 needs-review).
- Hip degrades from 0.15 up on both finders (19→10 current, 20→11 M1 hits); "plane labels did not
  settle" dominates its needs-review rows (hip 0.15: 19/18 of 20; hip 0.20: 20/20). Wrong kits appear
  only at 0.15 (current seed 15) and 0.20 (both). M1 adds wrong-kit rows on hip @0.20 that current
  does not have (seeds 0, 5, 11) — the normal-cone assignment changes hip labels at very high σ. All
  of this sits outside the note's scope (σ ≤ 0.10) and is recorded, not acted on.
- Outshot σ 0.20: current 1/20 (seed 15), M1 0/20 (5 needs-review, no wrong kit).

## (c) Stepped-flat (parallel planes): measured width vs truth, 20 seeds

Truth: two 8 × 8 flats (cx −4 and 4.5), tolerance 0.4 m (`_check_shape`). Per-seed widths in the
CSVs; current and M1 are identical on every row (parallel planes: agreeing normals, distance
assignment unchanged by M1).

| σ | parts within 0.4 m | width range (m) |
|---|---|---|
| 0.02 | 1 / 40 (seed 7, cx −4, 8.023) | 8.023 – 8.576 |
| 0.07 | 0 / 40 | 8.086 – 8.613 |

Seed 0 @0.02 (the latent failure): 8.483 (cx −4) and 8.248 (cx 4.5), both over 8.0 + 0.4 — the verify
run's numbers, reproduced. The failure is not seed-specific: 39/40 and 40/40 parts fail, widths
inflated 0.02–0.61 m. The planes themselves measure ≈ 8.0 (item a2: extents 8.021/7.993); the
inflation is the `volume_part` extent over member points with the facing walls pulled into the
footprint box — the same mechanism as root-cause 1.2(d), on parallel planes with no crossing line.
M1 does not touch it; it is a kit-decision/extent item, not a membership item.

## (d) `eave_over` at σ 0.03 and 0.05: misses with seed, and what was found instead

Truth eave 0.4 m, tolerance 0.1 m (the sweep rule). Gable and hip fixtures: 0 misses at both σ on
both finders. Every miss is on the outshot fixture's gable part, and every miss keeps the correct
kits `[building.gable, building.outshot]` — what is found instead is a gable whose `eave_over`
measures 0.10–0.13 m short (pitch 39.98–40.09, width 6.168–6.223):

| σ | seed | eave current (Δ) | eave M1 (Δ) |
|---|---|---|---|
| 0.03 | 11 | 0.300 (−0.100, borderline) | 0.299 (−0.101) |
| 0.03 | 17 | 0.296 (−0.104) | 0.294 (−0.106) |
| 0.05 | 0 | 0.295 (−0.105) | 0.293 (−0.107) |
| 0.05 | 2 | 0.285 (−0.115) | 0.285 (−0.115) |
| 0.05 | 3 | 0.278 (−0.122) | 0.277 (−0.123) |
| 0.05 | 4 | 0.299 (−0.101) | 0.298 (−0.102) |
| 0.05 | 5 | 0.293 (−0.107) | 0.290 (−0.110) |
| 0.05 | 8 | 0.298 (−0.102) | 0.296 (−0.104) |
| 0.05 | 9 | 0.298 (−0.102) | 0.297 (−0.103) |
| 0.05 | 10 | 0.291 (−0.109) | 0.291 (−0.109) |
| 0.05 | 11 | 0.281 (−0.119) | 0.280 (−0.120) |
| 0.05 | 15 | 0.292 (−0.108) | 0.290 (−0.110) |
| 0.05 | 16 | 0.299 (−0.101) | 0.298 (−0.102) |
| 0.05 | 17 | 0.275 (−0.125) | 0.275 (−0.125) |
| 0.05 | 18 | 0.283 (−0.117) | 0.283 (−0.117) |
| 0.05 | 19 | 0.272 (−0.128) | 0.271 (−0.129) |

The 14 seeds at 0.05 are exactly the verify run's set {0, 2, 3, 4, 5, 8, 9, 10, 11, 15, 16, 17, 18,
19} (and the A2/Ubuntu set), on both finders; M1 shifts values by ≤ 0.004 m and changes no seed. The
σ 0.03 row is new (the verify sweep started at 0.02 and its A2 comparison quoted 0.03 misses at
0.272–0.299): seeds 11 and 17, values inside that quoted range (seed 11 current sits on the 0.1
borderline, Δ −0.100). This is the pre-existing eave item recorded by the verify run, not tuned here.

## Decisions taken unattended (recorded, no action taken)

- σ 0.12 and 0.20 have no verify counterpart; they were added as new rows (si 5 and 6) without
  touching the streams of the existing σ, so every overlapping row stays comparable.
- The a1 refinement (current code would pass the 0.15 branch via the unsettled flag; the suite aborts
  at σ 0.10 first) is measured, recorded, and left as the verify run recorded it: a latent
  current-code failure, a known-bad candidate for whoever codes B14–B16.
- The stepped-flat width is a separate mechanism (extent over member points on parallel planes),
  measured on 20 seeds: 79/80 parts fail across the two σ. Recorded, not tuned.
- The eave misses keep the verify run's disposition: pre-existing, recorded, not tuned.
- M1's extra wrong-kit rows on hip @0.20 (seeds 0, 5, 11) are recorded as a high-σ regression risk
  of normal-cone assignment, outside the note's scope. No third change.