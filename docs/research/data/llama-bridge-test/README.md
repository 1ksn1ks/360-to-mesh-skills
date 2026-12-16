# llama-server vs Strata on the bridge route — report-only test

Report of a comparison run performed 2026-12-16. This README reports facts only; no numbers here
were changed after the job measured them. Raw data: `results.json`, `plan.json`, `env.txt`,
`prompt_bridge.txt`, `agent_notes_bridge.md`, `checks/bridge/<building>/*.log`,
`gate_negatives_start.log`, `gate_negatives_after_bridge.log`, `dirty_bridge.txt`,
`route_bridge.meta`, `route_bridge.jsonl.gz` (raw session log), `testb_strata_results.json`
(Test B's results, identical to `docs/research/data/blender-mcp-test/results.json` on
`origin/blender-mcp-test`). The eye-level close-ups and sheets stay outside the repo, in the job's
run folder, and are not committed.

## 1. What was compared and why

The same bridge route — build the shed-roof buildings from pending structure cards and save a
.blend per building — was run once with the model served by **llama-server** (this run, branch
`llama-bridge-test`) and once with the model served by **Strata** (Test B's bridge route, branch
`blender-mcp-test`). Same 3 buildings (X03, X06, X08) and the same cards (copied unchanged), the
same build prompt (`prompt_bridge.txt`; only the worktree, run folder, bridge port and branch names
differ), the same checks (`card_check.py` shell and roof, `mesh_check.py`, a cross-card negative,
the saved .blend), and the same model files (Swift Qwen4-35B-A3B GSQ-RCO IQ3_S). The only intended
difference is the server: **llama-server on :8080 (GPU0)** here, **Strata on :8090 (GPU2)** in
Test B. The bridge port differs too: 9876 here, 9877 in Test B. Question: does swapping the serving
server change the outcome of the bridge route?

## 2. The server

From `env.txt`:

- Server: `llama-server` on `127.0.0.1:8080` (GPU0). Recorded server model name `ora_8080`; the
  model id reported on :8080 is `qwen4` (`--alias qwen4`).
- Model files: `Swift-Qwen4-35B-A3B-GSQ-RCO-IQ3_S-00001-of-00002.gguf` plus
  `mmproj-Qwen4-35B-A3B-BF16.gguf` (from the job's model folder), binary from a local llama.cpp
  build.
- Restart line flags (from the job's factory-stack script):
  `-c 262144 -np 1 -ngl 99 -fa on -ctk q8_0 -ctv q8_0 --cache-reuse 256 --cache-ram 0
  --spec-type draft-mtp,ngram-map-k --spec-draft-n-max 2 --reasoning on --reasoning-effort xhigh
  --host 127.0.0.1 --port 8080 --alias qwen4 --jinja --metrics --slots --log-timestamps`
- Versions: Blender 5.3.1, qwen 0.29.7, repo base
  `fd49921a56d8486e086c0e2d471e2e4de244cb97`.

## 3. Test set and selection rule

From `plan.json`: source set `S17 S18 X03 X06 X08 X10 X11 X13 X18`. Rule: **first 3 of the
baseline-scene buildings (bfcd125), in queue order, whose structure.json has at least one part with
a kit**; cards copied unchanged. Result: **X03** (2 parts, both `building.shed`), **X06** (1 part),
**X08** (1 part). All three cards were still **pending review**, so `card_check` ran with
`--allow-pending` — the same flags as in Test B.

## 4. Results

### bridge route on llama-server (:8080)

Checks per building (`results.json`; logs under `checks/bridge/<building>/`):

| building | card_check shell | card_check roof | mesh_check | cross-card negative | saved file |
|---|---|---|---|---|---|
| X03 | PASS | PASS | PASS (4 meshes, 48 triangles) | FAIL as expected (vs X06 card) | `X03_v1.blend` |
| X06 | PASS | PASS | PASS (2 meshes, 24 triangles) | FAIL as expected (vs X08 card) | `X06_v1.blend` |
| X08 | PASS | PASS | PASS (2 meshes, 24 triangles) | FAIL as expected (vs X03 card) | `X08_v1.blend` |

### route comparison (bridge route, both servers)

| metric | llama-server :8080 (this run) | Strata :8090 (Test B bridge) |
|---|---|---|
| session rc | 0 | 0 |
| wall time (s) | 283 | 106 |
| total tool calls | 34 | 33 |
| Blender calls | 14 | 13 |
| failed calls | 2 | 1 |
| repeated calls (exact / after fail) | 0 / 1 | 0 / 0 |
| tracebacks | 1 | 0 |
| route violations | 0 | 1 |
| files changed in the worktree | 0 (`dirty_bridge.txt` empty) | 0 (`dirty_bridge.txt` empty) |

Notes from `results.json`: `failed_calls` = tool results flagged `is_error` in the stream-json log;
a shell command that exits non-zero may not be flagged, so tracebacks are counted separately.
`repeated_after_fail` = the next call to a tool that just failed (this run: 1).

## 5. Gate negatives

`run_example.py --negative` ran at start and after the bridge route
(`gate_negatives_start.log`, `gate_negatives_after_bridge.log`). Both runs: 5/5 known-bad copies
rejected (zero-byte blend, text as jpg, no walk sheet, stale QA, HANDOFF missing), each copy
`gate exit 1` as expected, both runs `rc=0`. These do **not** go through the route; they show the
gate still rejects the known-bad copies at both points.

## 6. Missing operations (from `agent_notes_bridge.md`)

| # | what was missing | what was used instead | our own code still needed? |
|---|---|---|---|
| 1 | `views.py` through the bridge wrapper — the client's WRAP injects a leading `--`, argparse reads it as end-of-options and exits 2 ("unrecognized arguments") | ran the repo's `views.py` unmodified with the host python3 (stdlib-only script, needs no Blender) — same script, same output, only the interpreter changed | the gap is our client's WRAP; the workaround itself needed no new code |
| 2 | eye-level camera z in `views.py` closeup mode — `closeup()` hardcodes z = 1.6, the task needs ground_z + 1.6 | post-edited the rig JSON written in the route folder to set each camera's z — a data-file tweak outside the repo tools; no repo script changed | no new code; the gap is `views.py`'s hardcoded z |
| 3 | visual inspection — this session's model has no image input | numeric checks instead: per-object world bounding boxes and ridge/eave heights compared with the card; rendered PNGs left for the human reviewer | no — a model limitation, not a route gap |

Per the notes, everything else the task needed — `--reset`, empty-scene verification,
`session_guard.install`, `roof_kit.from_card`, `render_cams.py` through the bridge,
`save_new.save` — ran directly with no workaround, no refusal and no repo-side change. No card was
edited.

## 7. Eye-level close-ups

Counts from `results.json` (all renders rc 0). The agent notes state the session could not inspect
images, so nothing was checked by eye; the one sentence per building is what the numeric checks
said instead. Images are not linked (they stay outside the repo).

| building | close-up images | what the notes say |
|---|---|---|
| X03 | 8 | Not visually inspected; numerically the v1 ridge agrees with the card fit (Δ 0.02 m) but the v2 ridge sits 0.23 m below the card's own fit block, and the card's `needs_review` says parts explain only 44% of the roof points. |
| X06 | 4 | Not visually inspected; numerically the roof sits above the walls on the ground plane but the ridge is 0.28 m below the card's fit block, and parts explain only 35% of the roof points. |
| X08 | 4 | Not visually inspected; numerically the ridge agrees (Δ 0.13 m) on a steep 33° mono-pitch, though parts explain only 16% of the roof points — the most incomplete card of the three. |

## 8. Caveats

- **Different GPU**: llama-server ran on GPU0, Strata (Test B) on GPU2; throughput was not measured
  in this run (`cli_stats` is null in `results.json`).
- **Different bridge port and possibly a different bridge Blender session**: 9876 here vs 9877 in
  Test B. The agent notes record that the listener on 9876 was the blender-mcp add-on (Blender 5.3.1),
  not `blender_bridge_startup.py`; both speak the documented JSON protocol, so `blender_client.py`
  worked unchanged. The port was already running when the session started and was not touched.
- **Different speculative decoding**: llama-server used `--spec-type draft-mtp,ngram-map-k` with
  `--spec-draft-n-max 2`; Strata uses DFlash2.
- **`results.json` as recorded**: nothing is marked failed; all check fields PASS;
  `dirty_bridge.txt` empty; this run has 2 failed calls (1 traceback, 1 repeat-after-fail) and
  0 route violations, Test B's bridge route has 1 failed call and 1 route violation.
- One run per server, no reruns; wall time (283 s vs 106 s) is a single observation each. Test B's
  MCP route is not part of this comparison — only its bridge route.

## Summary

- bridge on llama-server :8080 (this run, port 9876): 12/12 checks pass (card shell 3/3, card roof 3/3, mesh 3/3, cross-card negatives 3/3), wall 283 s, 34 tool calls, 2 failed calls, 3 missing operations.
- bridge on Strata :8090 (Test B, port 9877): 12/12 checks pass (card shell 3/3, card roof 3/3, mesh 3/3, cross-card negatives 3/3), wall 106 s, 33 tool calls, 1 failed call, 1 missing operation.
- Branch `llama-bridge-test`, report commit `c278944`.