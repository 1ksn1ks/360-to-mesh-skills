# Strata scene test vs baseline b070e57

Date: 2026-12-16. Worktree branch `strata-scene-test` at b070e57. Report-only job: no code,
config, threshold or prompt changes; no rerun; nothing committed or pushed by this job.
Baseline: `docs/research/baseline-scene-b070e57-report.md` (commit bfcd125), re-read from git.

## Method

The factory reran the same 9-building test scene under the same runner (`factory_runner.py` +
`stage_sessions.py`, per-stage flow `card -> shell -> infill -> roof -> ends -> attachments ->
final`, stage cap 2400 s from `sessions.stage_timeout_sec: 0 -> repair_timeout_sec: 2400`,
max_attempts 3, visual judge off, `judge_gpu.enabled: false`, `edge_gate_mode: warn`,
`structure.review_pause: true`, detail level low, one worker, Blender bridge already listening
on :9877, same repo code at b070e57). The only intended difference is the worker's model
server: the baseline used llama-server on 127.0.0.1:8082 (model alias `ora_8082`, one slot);
this run pointed the worker at Strata 0.2.31 on 127.0.0.1:8090 serving Swift
Qwen4-35B-A3B GSQ-RCO IQ3_S with DFlash2 drafting (the 380bc15 launch line: GPU 0, context
262144, kv k8v4, spec 6, draft-conf 0.35, prefill 4096), with the worker CLI gaining
`--auth-type openai` and `OPENAI_BASE_URL`/`OPENAI_API_KEY` env (config diff of
`factory.baseline_scene.json` vs `factory.strata_scene.json`; everything else identical).
Mechanical note: the run scene is a separate copy at `~/scene_strata` (config `scene_root: "."`),
while the baseline scene directory (its `scene_root`, recorded in the baseline config) still
exists with the baseline's own artifacts intact, so this run overwrote nothing of the baseline.
The runner health-checked the endpoint at start (`[W0] LLM endpoint healthy:
http://127.0.0.1:8090`). Run wall time 23:44:38 to 00:35:49 local; the dry run again listed
exactly the same 9 eligible `todo` rows (S17, S18, X03, X06, X08, X10, X11, X13, X18).

## Per-building results

Stage reached is the card stage for every building in both runs (the review pause holds
unapproved cards before shell; no building ever reached a build stage). Baseline times from
the baseline report; Strata times from `factory_logs/strata_scene/runner_stdout.log`
("finished <id> -> CARD REVIEW at stage card in N.N min"). Queue rows verified in
`QUEUE.md` (rows 72-73, 78-84, all `NEEDS_REVIEW card (W0)`); per-building `stage_state.json`
and `structure.json` verified in each building folder.

| Building | Baseline result | Baseline min | Strata result | Strata min | Stage reached | Why |
|---|---|---|---|---|---|---|
| S17 | TIMEOUT stage-card | 40.0 | PASS then HELD | 5.3 | card | Baseline: 2400 s cap, no `structure.json` ever written. Strata: card passed attempt 1 (1 part; flag "parts explain only 15% of the roof points"); agent left it pending — no vision in session to verify it (`s17/structure.json`, worker log) |
| S18 | TIMEOUT stage-card | 40.0 | PASS then HELD | 4.3 | card | Baseline: cap. Strata: card passed attempt 1 (1 shed, pitch 37.2 deg; flag 23% roof coverage); pending, same no-vision reason (`s18/structure.json`, worker log) |
| X03 | PASS then HELD | 23.0 | PASS then HELD | 5.5 | card | Baseline: 2 parts, flag 44% coverage, agent declined self-approve (shed fragments contradict a measured gable). Strata: 4 parts, flag 43% coverage, pending — no vision (`x03/structure.json`, worker log) |
| X06 | PASS then HELD | 15.3 | PASS then HELD | 5.7 | card | Baseline: 1 part, flag 35% coverage. Strata: 4 parts, 0 needs_review flags, 71% coverage from 6 trials; pending — v2 ridge_z contradicts measurements, flagged in HANDOFF for human review (`x06/structure.json`, worker log) |
| X08 | PASS then HELD | 9.8 | PASS then HELD | 7.8 | card | Baseline: 1 part, flag 16% coverage. Strata: 2 sheds, 0 flags, 61.7% coverage from 10 trials; pending — no vision (`x08/structure.json`, worker log) |
| X10 | PASS then HELD | 15.8 | PASS then HELD | 6.3 | card | Baseline: 1 part, flag 30% coverage. Strata: 2 sheds, 0 flags, 70.2% coverage from 11 trials; pending — no vision (`x10/structure.json`, worker log) |
| X11 | PASS then HELD | 13.8 | PASS then HELD | 4.5 | card | Baseline: 1 part, flag 46% coverage. Strata: 1 shed, 0 flags, 85.2% coverage from 5 trials; pending — no vision (`x11/structure.json`, worker log) |
| X13 | PASS then HELD | 12.3 | PASS then HELD | 6.4 | card | Baseline: 0 parts, flag 0% coverage. Strata: 1 shed, 1 flag (40% coverage, thin cloud) from 7 trials; pending — no vision (`x13/structure.json`, worker log) |
| X18 | PASS then HELD | 16.5 | PASS then HELD | 5.4 | card | Baseline: 0 parts, flag 0% coverage, variants kept as evidence. Strata: flat + outshot, 0 flags, 81.3% coverage from 6 trials; pending — no vision (`x18/structure.json`, worker log) |

## Totals

| | Baseline | Strata |
|---|---|---|
| Buildings touched | 9 of 84 queue rows | 9 of 84 queue rows (same ids) |
| Wall time | 3 h 06 m 36 s (13:25:33-16:32:09) | 51 m 11 s (23:44:38-00:35:49) |
| Sum of per-building minutes | 186.5 min | 51.2 min |
| Stage sessions | 9 (card only) | 9 (card only) |
| Card checks | 7 pass, 2 timeout | 9 pass, attempt 1 each |
| Repair sessions | 0 | 0 |
| infra_errors | 0 (`infra_errors.jsonl` never created) | 0 (no `infra_errors.jsonl` in the log dir) |
| Gate runs / `.blend` files | 0 / 0 | 0 / 0 (`find` over the 9 folders: 0 `.blend`) |
| Queue end state | 2 `NEEDS_REVIEW timeout stage-card`, 7 `NEEDS_REVIEW card` | 9 `NEEDS_REVIEW card` |

## Do S17 and S18 still time out at the card stage?

No. Under Strata both passed the card check on attempt 1 — S17 in 5.3 min, S18 in 4.3 min —
far inside the 2400 s cap, and both were then held by the review pause like the other seven
(`runner_stdout.log`: "S17 stage card attempt 1: PASS", "finished S17 -> CARD REVIEW at stage
card in 5.3 min"; same lines for S18; `stage_state.json` card `passed: true, attempts: 1`;
queue rows 72-73 `NEEDS_REVIEW card (W0)`). The baseline's timeouts were the cap firing before
any `structure.json` existed, not a model verdict; with Strata the card session completes in
under 6 min per building. Caveat: one run each, and the two runs differ in more than the server
in practice (the scene ran from a copy, and the agents' card outputs differ), so this is an
end-to-end comparison, not a controlled per-factor measurement.

## What changed, with file evidence

1. **S17 and S18: timeout -> pass + held.** Baseline rows: TIMEOUT 40.0 min each, no
   `structure.json`. Strata: `s17/structure.json` (1 part, flag 15% roof coverage) and
   `s18/structure.json` (1 part, flag 23%), both `review.status: pending`; queue rows 72-73.
2. **Five cards now carry zero review flags** (X06, X08, X10, X11, X18: empty `needs_review`
   arrays in `structure.json`; coverages 71 / 61.7 / 70.2 / 85.2 / 81.3% per worker logs),
   versus the baseline where all 7 held cards carried coverage flags of 16-46%. The Strata
   cards are also multi-part where the baseline was 0-1 part (X06 4 parts, X08 2, X10 2,
   X13 1 shed at 40%, X18 flat + outshot at 81.3%).
3. **The stated reason for not self-approving changed.** Baseline agents declined on geometric
   contradiction (e.g. X03's shed fragments vs a measured gable). Strata agents all declined on
   "no vision in this session" — the served model cannot read the photos — citing each other's
   precedent (X06/X08/X10/X11/X13 chain in the worker logs). All 9 cards are `pending`, none
   approved; the review pause held every building exactly as designed.
4. **Wall time collapsed** from 3 h 06 m 36 s to 51 m 11 s (table above); the two 40-minute
   timeouts were the bulk of the baseline's per-building sum.
5. **Baseline evidence files are not in the run scene.** The run scene's `s17/scripts/` holds
   only Strata-era files (`analyze.py`, `ground.json`, `mk_splat_crop.py`, `s17_splat.npy`);
   the baseline's `extract_crop.py` / `s17_cloud.ply` exist only in the untouched baseline scene
   directory. Baseline numbers therefore rest on the report (commit bfcd125), not on re-read
   files.

## What I could not find

- `infra_errors.jsonl` in `factory_logs/strata_scene/` — absent, as expected: no check hit a
  model that does not load, so the row-98 policy had nothing to do. Nothing to report beyond
  "none".
- Any Strata server-side metrics for this run (tokens/s, slot state): the runner only logged the
  start health check; no server log or metrics file was collected into the scene.
- Worker logs contain only the headless warning plus the agent's final summary — no per-tool
  timing, same limitation as the baseline (open problem 4 there).
- A byte-level diff of the run scene copy against the baseline scene: the queue's 84 rows, the
  9 ids and their photo counts match the baseline dry run, but I did not diff raw photo data.
- The runner line "detail level low (... timeout 90 min)" is the worker `timeout_sec` (5400 s),
  not the 2400 s stage cap; no session in this run approached either, so no cap-vs-timeout
  discrepancy could be observed.

HANDOFF: Wrote docs/research/strata-scene-test-report.md (method, per-building table, totals, S17/S18 answer, changed results with evidence, gaps); missing: Strata server-side throughput metrics for the run and a raw-data diff of the run scene copy vs the baseline scene.