# Baseline of the test scene at main b070e57

Date: 2026-12-15. Branch `baseline-scene-b070e57` (main b070e57, tree clean at start).
Report-only job: no code fixes, no threshold or rule changes, no tuning, no merge.

## Method

**What the documented per-stage build is.** The per-stage sessions of `360-build-factory`
(SKILL.md, "Per-stage sessions"; settings log row 75), driven by `factory_runner.py` +
`stage_sessions.py`, template default `sessions.per_stage: true`. Stage list and checks
(`stage_sessions.DEFAULT_STAGES`):

`card[card] -> shell[fit,mesh,card:shell,edges] -> infill[mesh,edges] -> roof[fit,mesh,card:roof,edges] -> ends[mesh,edges] -> attachments[mesh,edges] -> final[gate]`

After each stage session the factory runs that stage's checks itself and refuses the next
stage until they all pass: `card` = `structure.json` exists with the structure-card schema;
`fit` = the newest `pf_fit.py` `metrics.json` written during this stage with every frame PASS;
`mesh` = `mesh_check.py` + `roof_logic.py` on the newest `.blend`; `card:shell` / `card:roof` =
`card_check.py`; `edges` = the `line_edges.py` overlay audit in `warn` mode; `gate` = the
artifact gate. A failed stage gets a fresh repair session with the failure lines;
`max_attempts` 3 counts per stage; results go to `stage_state.json` in the building folder.
`structure.review_pause` (default true) holds a building after the card stage while its card
is not approved (queue `NEEDS_REVIEW card`). A check that returns infra (a model did not load)
stops the stage with no repair session and no attempt counted: the infra_error policy of
settings log row 98 — logged with the reason, status unchanged, retried next run.

**What was run.**

- Repo: this worktree, branch `baseline-scene-b070e57` at b070e57.
- Scene: the test scene directory, `$SCENE` (outside this repo). Queue `$SCENE/QUEUE.md`,
  84 rows; building folders `$SCENE/<id lowercased>` (runner rule `bdir = wiki_dir/<id lower>`).
- Run config `$SCENE/factory.baseline_scene.json`: generated from the repo template
  `.claude/skills/360-build-factory/templates/factory.config.json` with every default intact
  except the fields the environment forces:
  - `scene_root` / `wiki_dir: "."` / `queue_path: QUEUE.md` — the scene layout keeps building
    folders at the scene root and its queue at the root, not under `wiki/`.
  - `log_dir` / `report_path` under `$SCENE/factory_logs/baseline_scene/` — a new directory,
    so the previous run's logs are not touched.
  - `qualities: ["soft","fringe"]` (top level and worker): all 14 `todo` rows are soft/fringe;
    the template default `["sharp"]` leaves zero eligible rows. The only deviation from
    defaults; a documented runner override, not tuning.
  - One worker, on the only resources this job may use: `llm_endpoint` 127.0.0.1:8082
    (model alias `ora_8082`), `blender_port` 9877 (bridge already listening; `reset_blender`
    true resets and claims it per building), `render_gpu` 1 (used only if the runner had to
    start the bridge — it did not), `tmp_dir` /tmp/baseline_scene_w0.
  - Everything else is template default: `gate.mesh_check` true, `gate.colour_check` true,
    `gate.card_check` auto, `gate.require_fit_pass` true, `edge_gate_mode` warn, visual judge
    off, `learn` on, `max_attempts` 3, timeouts 5400 / 2400 s, detail level low,
    `structure.review_pause` true, bundled toolkit (`.claude/skills/360-metric-grid/scripts`,
    5 files OK).
- Exact commands:

```bash
# dry run (plan only; nothing launched)
python3 .claude/skills/360-build-factory/scripts/factory_runner.py \
  --config $SCENE/factory.baseline_scene.json --dry-run

# the run itself, detached (started 13:25:33 local time)
mkdir -p $SCENE/factory_logs/baseline_scene
setsid nohup python3 .claude/skills/360-build-factory/scripts/factory_runner.py \
  --config $SCENE/factory.baseline_scene.json \
  > $SCENE/factory_logs/baseline_scene/runner_stdout.log 2>&1 < /dev/null &
disown
```

- Dry-run result: 9 eligible rows (S17, S18, X03, X06, X08, X10, X11, X13, X18), 6 `todo`
  rows skipped for 0 photos (S08, S19, S20, S21, S22 — S08 soft, rest fringe), the 13
  `NEEDS_REVIEW` rows "not claimable in normal mode", the 57 DONE / DONE-gated rows untouched.
  The stage plan printed above. The documented `--yolo` sandbox warning printed (expected for
  an unattended run on this dedicated box).
- Not in the run by design: `NEEDS_REVIEW splat-check` and `NEEDS_REVIEW needs-human` rows are
  human states and are not claimable in normal mode; 0-photo rows can never be claimed.
- The blind judge (port 8084) is not running on this machine; the template default
  `visual_judge_mode: off` means no judge calls either way, so the run matches defaults.
- Blender on this machine is 5.3.1 (the README pins 4.2.0 for CI). Environment fact, noted,
  not changed. The worker builds through the running bridge on port 9877; the gate's
  `mesh_check` / `card_check` run `blender -b` in background mode.

## Per-building per-stage results

Stage order and checks: `card[card] -> shell[fit,mesh,card:shell,edges] -> infill[mesh,edges] ->
roof[fit,mesh,card:roof,edges] -> ends[mesh,edges] -> attachments[mesh,edges] -> final[gate]`.
A stage that times out at the cap (`sessions.stage_timeout_sec` 0 -> `repair_timeout_sec` 2400 s,
template default) ends the building there: `NEEDS_REVIEW timeout stage-<name>`, one attempt, no
repair session.

| Building | Stage | Result | Attempts | Why / evidence |
|---|---|---|---|---|
| S17 | card | TIMEOUT (40.0 min) | 1 | stage cap 2400 s reached; queue `NEEDS_REVIEW timeout stage-card (W0, 40m)`; `stage_state.json`: `card: passed false, result timeout`. Agent progress existed (`s17/scripts/extract_crop.py`, `s17/scripts/s17_cloud.ply` written) but no `structure.json`; worker log holds only the headless warning (final text not captured on timeout) |
| S18 | card | TIMEOUT (40.0 min) | 1 | same cap; queue `NEEDS_REVIEW timeout stage-card (W0, 40m)`; `stage_state.json`: `card: passed false, result timeout`; started 14:05:33, finished 14:45:34 local |
| X03 | card | PASS then HELD (23.0 min) | 1 | card check passed (`stage_state`: card True); `structure.json` review `pending`, 2 parts, flag "parts explain only 44% of the roof points: the card is incomplete"; `structure.review_pause` (default true) holds while unapproved: queue `NEEDS_REVIEW card (W0)`. Agent declined to self-approve (its final text: the card's shed fragments contradict a steep pitched roof with ridge N-S read from the sections; approving would lock a wrong shell into `roof_kit.from_card`/`card_check`). Evidence: `qa/section_x03_yaw0.jpg`, `qa/section_x03_ridge96.jpg`, `scripts/ground.json`, `scripts/cloud_x03_world.npz` / `cloud_x03_roof.npz`, `HANDOFF.md` (5 fields; rebuild order incl. why the card defaults find nothing: 0.5 m cells hold 1-2 splats, splat noise 0.2-0.4 m fails normal-rms 0.05) |
| X06 | card | PASS then HELD (15.3 min) | 1 | card check passed; review `pending`, 1 part, flag 35% of roof points explained; held: queue `NEEDS_REVIEW card (W0)` |
| X08 | card | PASS then HELD (9.8 min) | 1 | card check passed; review `pending`, 1 part, flag 16% of roof points explained; held: queue `NEEDS_REVIEW card (W0)` |
| X10 | card | PASS then HELD (15.8 min) | 1 | card check passed; review `pending`, 1 part, flag 30% of roof points explained; held: queue `NEEDS_REVIEW card (W0)` |
| X11 | card | PASS then HELD (13.8 min) | 1 | card check passed; review `pending`, 1 part, flag 46% of roof points explained; held: queue `NEEDS_REVIEW card (W0)` |
| X13 | card | PASS then HELD (12.3 min) | 1 | card check passed; review `pending`, 0 parts, flag 0% of roof points explained; held: queue `NEEDS_REVIEW card (W0)` |
| X18 | card | PASS then HELD (16.5 min) | 1 | card check passed; review `pending`, 0 parts, flag 0% of roof points explained; held: queue `NEEDS_REVIEW card (W0)`. Agent kept looser variants as evidence (`scripts/card_variant_*.json`, shed fragments 39%/18%, pitches 5.6-45.5 deg contradicting a hip) and declined to approve per the X13/X03 precedent (its final text) |

Stages shell, infill, roof, ends, attachments and final ran on **no** building: 9 stage sessions
(one per building, card), 0 beyond it. No gate, mesh, card:shell/card:roof or edges check ever
ran in this run, because none was reached.

## Totals

- Buildings touched: 9 of the 84 queue rows (the `todo` rows with photos > 0 in soft/fringe).
  6 `todo` rows skipped for 0 photos (S08, S19-S22); 13 `NEEDS_REVIEW` rows not claimable in
  normal mode; 57 DONE / DONE-gated rows untouched.
- Wall time: 13:25:33 to 16:32:09 local = 3 h 06 m 36 s, one worker, buildings in queue order.
- Stage sessions: 9 (card only). Card-file checks: 7 pass, 2 not run (timeout). Repair sessions:
  0. infra_errors: 0. Gate runs: 0. `.blend` files produced: 0 (the card stage builds nothing).
- Queue end state: 2 rows `NEEDS_REVIEW timeout stage-card (W0, 40m)` (S17, S18), 7 rows
  `NEEDS_REVIEW card (W0)` (X03, X06, X08, X10, X11, X13, X18).
- Per-building wall time: timeouts 40.0 min each; held cards 9.8, 12.3, 13.8, 15.3, 15.8, 16.5,
  23.0 min.

## infra_errors (settings log row 98 policy)

None. `factory_logs/baseline_scene/infra_errors.jsonl` was never created: no check in this run
hit a model that does not load. The judge is off by default and no building reached a stage whose
checks load the outline-fit model, so the row-98 path (`stage_sessions` ok None -> stop with no
repair and no attempt counted, `infra_back`, status unchanged, reason logged) had nothing to do.
Its behaviour is covered by `tests/test_stage_sessions.py`
`test_model_load_failure_stops_the_stage_without_repair` and the known-bad index.

## Open problems

1. **The default stage cap decides two rows.** 2400 s (`sessions.stage_timeout_sec` 0 ->
   `repair_timeout_sec`) ended the card sessions of S17 and S18 before any `structure.json`
   existed; the cap, not the model's verdict, stopped them (`NEEDS_REVIEW timeout stage-card`).
   Held-card sessions took 9.8-23.0 min, so the cap is inside the observed spread for this scene.
2. **The review pause stops the whole per-stage build at the card.** 7 of 9 completed cards are
   held unapproved (default `structure.review_pause`), and the agents correctly refused to
   self-approve: every card carries the "parts explain only 0-46% of the roof points" flag
   (threshold 0.6 in the structure-card note), i.e. the dense cloud over these roofs is too thin
   or cluttered for the plane fit. Stages shell..final - the actual build - are therefore
   unmeasured on this scene under default settings; this baseline covers the card stage only.
3. **No photo %-box evidence exists in this run.** Photo indexing is the judge-card `photo_tag`
   tier (judge_gpu off by default) and the edge-overlay stage was never reached, so the only
   per-building evidence is cloud-derived (section JPGs, `ground.json`, cloud crops) plus the
   agents' HANDOFF field 4 readings. A baseline with photo %-boxes needs those tiers on.
4. **Worker logs keep only the agent's final text**; the two timeout sessions left no agent-side
   record at all (their evidence is files only: `s17/scripts/extract_crop.py`, `s17_cloud.ply`).
5. **Environment facts, unmeasured as factors here:** the builder server runs one slot
   (`-np 1`) shared with the orchestrating session; the machine's Blender is 5.3.1 while the
   README pins 4.2.0 - no Blender-dependent check ran, so neither was tested by this run.
6. **Eligibility needed the documented quality override** `soft,fringe`: every `todo` row is
   soft/fringe, so the template default `["sharp"]` would have made the run empty. Not a tuning
   change; recorded here because it is the one deviation from defaults.