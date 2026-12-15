# plane-rootcause-3-verify — the section-6 run of `plane-detection-rootcause-3.md`, verification only

Report-only. No code, threshold or rule change, no merge. The note's section-6 block was run unchanged
on branch `plane-rootcause-3-verify`, head `8b4318b5df4a0f3a987fd4d8b3542cd3efebb64c` (the tip of
`origin/plane-rootcause-3`; it differs from `05fab10` only by research docs), on 2026-12-15, with
Python 3.12 / open3d 0.20.0 — the machine's existing `rwqa` venv, in place of the note's fresh
`venv-pr3`. `$REPO` was this worktree; the block's fetch/checkout/pull line was not run here (the
worktree was already at the head; the reflog shows only a reset to HEAD). `$OUT` was a run directory
outside the repo; its outputs are copied into this folder except `m1-scripts/` (the scripts copy with
the patch appended — reproducible from `m1_patch.py` and the `cp`/`cat` lines below).

## Commands

`m1_patch.py`, `m1_tests.py` and `diag3.py` are the note's section-6 heredocs, unchanged, copied
verbatim. Run from `$REPO`, with `python` = the rwqa venv interpreter:

```bash
rm -rf "$OUT/m1-scripts" && cp -r "$REPO/.claude/skills/360-outline-fit/scripts" "$OUT/m1-scripts"
cat "$OUT/m1_patch.py" >> "$OUT/m1-scripts/planes_o3d.py"
python tests/test_structure_card.py --dump "$OUT/cards-linux.json" 2>&1 | tee "$OUT/r0.txt"
python "$OUT/diag3.py" "$REPO" "$OUT/m1_patch.py" 2>&1 | tee "$OUT/diag3.txt"
python "$OUT/m1_tests.py" "$REPO" "$OUT/m1_patch.py" 2>&1 | tee "$OUT/r1-m1.txt"
python tests/plane_finder_sweep.py --finder current --scripts "$OUT/m1-scripts" --seeds 20 --out "$OUT/sweep-m1.json" 2>&1 | tee "$OUT/sweep-m1.txt"
python tests/plane_finder_sweep.py --table "$OUT/sweep-m1.json" 2>&1 | tee "$OUT/sweep-m1-table.txt"
```

## Files

- `r0.txt` — card suite, current code: `FAILED: 4`, exactly the CI-run-49539261877 failures, messages identical to CI and to the Ubuntu `suite.txt`.
- `diag3.txt` — P1–P3 diagnostics on the current code (chimney, outshot strips, valley positions, raw ridge yaws, normal noise).
- `r1-m1.txt` — card suite with M1 patched in at run time: `FAILED: 2`.
- `sweep-m1.txt`, `sweep-m1-table.txt`, `sweep-m1.json` — the 20-seed sweep with the M1 scripts (json under 1 MB, copied).
- `cards-linux.json` — the r0 card dump.
- `m1_patch.py`, `diag3.py`, `m1_tests.py` — the section-6 scripts, unchanged.

## Predictions (fixed before the run, section 6)

### P1 — holds

Six clouds at σ 0.02 (B8 seeds 0–4 and the small-patch fixture). Level plane = the flat hypothesis;
"outside" = points of it outside the lid box; touched/won = the two area measures of 1.1.

| cloud | card has flat | level-plane points | outside | median \|y\| (dev from 0.715) | touched m² | won m² |
|---|---|---|---|---|---|---|
| B8 seed 0 | yes | 130 | 44 | 0.668 (0.047) | 7.0 | 1.25 |
| B8 seed 1 | no (minor 4.5) | 104 | 16 | 0.693 (0.022) | 4.5 | 1.5 |
| B8 seed 2 | no (minor 5.75) | 110 | 25 | 0.821 (0.106) | 5.75 | 1.75 |
| B8 seed 3 | yes | 133 | 43 | 0.716 (0.001) | 7.25 | 1.25 |
| B8 seed 4 | no (minor 4.0) | 103 | 13 | 0.701 (0.014) | 4.0 | 1.5 |
| small patch | yes | 119 | 32 | 0.672 (0.043) | 6.0 | 1.25 |

- Wherever the card has a flat (seeds 0, 3; small patch): median |y| within 0.15 m of 0.715 ✓;
  touched-cell area 7.0, 7.25, 6.0 ≥ `min_part_m2` 6 ✓; won-cell area 1.25 < 6 ✓.
- Won-cell area under 6 m² in every case (1.25–1.75) ✓ — M2 would reject all six.
- The outside points run the full roof length (x spans −5.41…5.25), the strip of 1.1.
- Labels unsettled: B8 seeds 0 and 1 True; seeds 2–4 and the small patch False.

### P2 — holds within the note's scope (σ ≤ 0.10); the σ 0.15 misses are recorded

- 39 rows at σ ≤ 0.10 have a wrong kit or a gable width off by more than 0.4 m (G2 seeds 2 and 4 at
  0.07; the noise sweep at 0.07 and 0.1; sweep seeds 3 and 8 plus 13 width rows at 0.07; all 20 sweep
  seeds at 0.10). In every one, the south 40° face holds points below y = −3.5 (125–260 points) and
  their median y is −4.63…−4.73 — all within 0.3 m of −4.70 (worst deviation 0.07) ✓.
- Every valley edge at σ ≤ 0.10 (22 rows: noise sweep 0.1; sweep seeds 3, 8 at 0.07; sweep seeds
  0–17 and 19 at 0.10) has boundary samples with median y −4.5 — within 0.5 m of −4.70 (0.2) ✓.
- Card yaw 180.0 occurs in 10 rows; every one has an unrounded ridge yaw ≥ 179.995
  (179.9953–179.9996) ✓ — the 1.4 rounding defect, measured.
- σ 0.15 is outside the note's scope: B15 is scoped at σ ≤ 0.10, section 6's comparison sweep ends
  at 0.10, and 3.7 excludes σ ≥ 0.15 ("distance-only, as today"). There, of 21 applicable rows, 6
  miss the 0.3 m median check (noise sweep −5.04; sweep seeds 3, 7, 11, 14, 15: −5.02…−5.73), seed 2
  sits exactly on 0.30 (−5.00), and one valley (seed 6, −4.12) misses the 0.5 m check. The wider band
  (0.45 m) moves the strip medians off the crossing line — the same mechanism with the noisier edge
  the 1.2 table already concedes ("within 0.5 m at 0.15, where the band itself is noisier"). Not a
  contradiction of section 1; recorded as out-of-scope numbers.

### P3 — holds

Outshot sweep clouds, seeds 0–4, two figures per σ (median angle to the true face normal; share of
lean-to points within 15° of the gable face normal, of 1244–1311 lean-to points):

| σ | south-face median angle | lean-to share within 15° |
|---|---|---|
| 0.02 | 2.8–3.0° (seed 3 prints 3.0 — the ≤ 3° bound holds as printed; prints round to 0.1°) | 0.2–1.2% |
| 0.05 | 3.2–3.4° | 0.0–0.2% |
| 0.07 | 4.5–4.8° | 0.5–1.2% |
| 0.10 | 6.4–6.8° (≤ 10° ✓) | 1.9–5.4% (≤ 10% ✓) |
| 0.15 | 9.8–10.4° | 7.3–11.1% (two seeds above 10%; outside the stated scope) |

### P4 — fails (bullets 1 and 4); bullets 2 and 3 hold

- Suite with M1 (`r1-m1.txt`): `FAILED: 2` — all four CI failures pass under M1 (chimney, small
  patches; the noise sweep no longer fails at 0.10; the shapes test no longer fails at outshot seed 2
  σ 0.07). The two remaining failures are latent current-code failures the suite's abort order hid in
  `r0.txt`, not M1 regressions:
  - `test_noise_sweep ('outshot', 0.15, ['building.gable'], [])`: the current code gives the same
    confident gable on the same cloud (`diag3.txt`, noise sweep σ 0.15 row; test rng 1034/2034). The
    test's 0.15 branch accepts the expected kits or needs-review; a confident gable-only card is
    neither, on current code and on M1 alike.
  - `test_shapes_on_five_seeds` stepped seed 0 σ 0.02 (width 8.483): a read-only re-check on the
    exact test cloud (rng 2400/3400) gives the identical card on current code and on M1 (widths
    8.483 and 8.248, both over 8.0 + 0.4). The two stepped flats are parallel planes — no crossing
    line — so this is a different mechanism, outside this note's root cause.
- Sweep (`sweep-m1.txt`): every fixture 20/20 at σ ≤ 0.07 (kit hits) — bullet 2 holds. Outshot at
  0.10: 20/20, no FAIL rows, no needs-review cards, hence no valley edges — bullet 3 holds.
- Bullet 4 fails: outshot seed 14 at σ 0.15 reads `['building.shed', 'building.shed']` — a wrong kit.
  The sweep's own pass verdict is `False`: that wrong kit, plus 14 `eave_over` misses at 0.05 (seeds
  0, 2, 3, 4, 5, 8, 9, 10, 11, 15, 16, 17, 18, 19 — the same 14 seeds as the A2 round-2 sweep and as
  the current code in the Ubuntu run; pre-existing, recorded there and not tuned).
- Every P4 failure lies at σ 0.15 (outside the method's scope) or on the stepped-flat mechanism.
  Inside the note's scope M1 fixes all four CI failures and every sweep row at σ ≤ 0.10.

## Stop-rule verdict (the note's own rules)

- P1 holds and P2 holds within the note's scope → the "root cause is wrong" case does not fire. The
  σ 0.15 misses sit exactly where the note itself puts the band-noise regime.
- P4 fails. P3's share is ≤ 5.4% at σ ≤ 0.10, not over 10% → the "normal noise, contingency 3.6"
  case does not fire on its stated scope.
- **The case that applies: "If P4 fails while P3 holds, M1 is incomplete. Stop."** Recorded with the
  measurements above: inside σ ≤ 0.10 nothing M1 had to fix stays broken; what is incomplete is the
  σ 0.15 regime (P3 share 7.3–11.1% — at the 10% line, consistent with 3.7's distance-only statement)
  and the stepped-flat width, which is not the crossing-strip mechanism. Per the note, this is a
  stop; no action is taken here.

## Comparison with the Ubuntu data (`plane-rootcause-3-data`, commit `37bdf8d`)

Same code under test (`05fab10` scripts; `8b4318b` adds only docs), same clouds (the Ubuntu traces
name the same rng streams), same open3d 0.20.0. The four items section 6 lists, then the sweep:

1. **Per-round label counts.** Ubuntu trace, chimney seed 0: the level plane holds 133 points in
   round 0, 162 by round 7, 130 final; changed points per round 18, 20, 18, 12, 6, 10, 7, 8, 6 — cap
   10 hit, never settles. This run's final count is 130 — identical. South face (G2 seed 2, σ 0.07):
   Ubuntu per-round 3017, 3025, 3021, 3018, 3018, 3018, 3018 (settles at round 6, changed 0), shed
   1615→1620; this run's final south-face count is 3018 — identical. `diag3.py` prints final counts
   only, so the per-round detail comes from the Ubuntu trace.
2. **Which check accepted the flat in (a), (b).** Ubuntu: the touched-cell area check
   (`structure_card.py:693-694`) — chimney 7.00 m² ≥ 6.0; small patches exactly 6.00, so
   `area < min_part_m2` is false and the patch is not minor. This run: touched 7.0 and 6.0 —
   identical — with won 1.25 < 6 in both (M2 would reject). The step edge separates the lid
   (median gap 0.809/0.814 > `step_m` 0.35); this run's edges are `['step', 'ridge']`. Confirmed as
   section 6 expected.
3. **Valley edge position in (c).** Ubuntu: a 26.5 m valley edge, boundary median gap 0.176 ≤
   `step_m` 0.35, convexity → valley; the shed and slope plane extensions intersect at y ≈ −4.69.
   This run: valley boundary samples median y −4.5, 0.2 m from −4.70. In both runs the valley sits on
   the crossing line.
4. **"plane labels did not settle".** Ubuntu: yes — chimney seed 0 (`needs_review`) and 7 sweep seeds
   at 0.10 (1, 5, 7, 11, 13, 15, 18). This run: the same set — B8 seed 0 True (chimney), sweep 0.10
   seeds 1, 5, 7, 11, 13, 15, 18 True. The small-patch cloud, the noise-sweep σ 0.1 cloud and G2 seed
   2 σ 0.07 all settle. So of the four CI failures only (a) hits the cap: the note's 1.5 inference
   ("no unsettled line in the four failures") is corrected for (a) by measurement on both runs.
5. **Outshot sweep (0.03–0.10, 20 seeds) vs the strip-edge table of 1.2.** Ubuntu kits: 20/20 at
   0.03, 20/20 at 0.05, 18/20 at 0.07 (valley: seeds 3, 8), 1/20 at 0.10 (19 valley; seed 18 width
   7.302). Shape rule 18/6/5/0 of 20: `eave_over` misses 0.272–0.299 at 0.03/0.05 (the 14 seeds
   above), width inflation 6.81–7.36 at 0.07 (13 seeds), 7.302 at 0.10 (seed 18). Against the table:
   σ 0.05 edge −5.04, gap 0.96 at `eps` → not joined, derived 4.44 — confirmed (widths pass at
   0.03/0.05; this run's unjoined smaller extents 4.41–4.48). σ 0.07 edge −5.18 → joined, derived
   6.76 — confirmed (widths 6.81–7.36; two valleys). σ 0.10 edge −5.38 → derived 7.03 — confirmed
   (seed 18 width 7.302, inside the A2-measured 6.96–7.36). This run reproduces the Ubuntu kit
   results exactly on the identical clouds (valley seeds 3, 8 at 0.07; 19 valleys plus seed 18 width
   7.302 at 0.10) — a cross-machine reproduction.
   One quantity note: the table's measured column is the A2 (`segment_plane`) code, where one face
   takes the whole strip. This run and the Ubuntu run are k-planes code, where 1.2 says the strip is
   shared — the per-plane smaller extents are correspondingly smaller (this run: 6.21–6.40 at 0.07,
   6.42–6.58 at 0.10, against A2's 6.72–6.83 and 6.96–7.36). The join boundary, the valley seeds and
   the width failures are unchanged; the derived edges still predict join vs no-join at every σ.

## Decisions taken unattended (recorded, no action taken)

- **P2 scope.** The median and valley checks are evaluated at σ ≤ 0.10 — B15's scope, section 6's
  0.03–0.10 comparison sweep, and 3.7's exclusion of σ ≥ 0.15. The σ 0.15 misses are recorded as
  out-of-scope numbers, not as a P2 failure. Under a strict reading that includes 0.15, P2 would fail
  and the stop case would be "root cause wrong"; that reading is rejected because the note's own 1.2
  table concedes 0.5 m band noise at 0.15, and the strip mechanism is confirmed at every σ where the
  note scopes it (medians within 0.07 of the crossing line).
- **Stop case.** "P4 fails while P3 holds → M1 is incomplete. Stop." The normal-noise case keys on
  P3's stated scope (σ ≤ 0.10), where the share is ≤ 5.4%.
- The two remaining M1 suite failures are latent current-code failures (measured identical on current
  code); recorded, not fixed. They are new known-bad candidates for whoever codes B14–B16: the
  noise sweep's σ 0.15 branch and the stepped-flat width.
- The `eave_over` misses at σ ≤ 0.05 (14 seeds, stable across A2, current code and M1) are a
  separate pre-existing item; recorded, not tuned, following the Ubuntu decisions.
- M1 stays a diagnostic patch. No code, threshold or rule change; no merge.

## Files

- `README.md` — this file.
- `r0.txt`, `diag3.txt`, `r1-m1.txt` — suite and diagnostic outputs (current code; P1–P3; M1 suite).
- `sweep-m1.txt`, `sweep-m1-table.txt`, `sweep-m1.json` — the M1 20-seed sweep.
- `cards-linux.json` — the r0 card dump.
- `m1_patch.py`, `m1_tests.py`, `diag3.py` — the note's section-6 scripts, unchanged.