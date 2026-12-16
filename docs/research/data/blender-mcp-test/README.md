# Official Blender MCP vs our bridge — report-only test

Report of a comparison run performed 2026-12-16. This README reports facts only; no numbers here
were changed after the job measured them. Raw data: `results.json`, `plan.json`, `env.txt`,
`agent_notes_bridge.md`, `agent_notes_mcp.md`, `checks/<route>/<building>/*.log`,
`closeups/<route>/<building>/*.png`, `sheets/*.jpg`, `gate_negatives_*.log`, `dirty_*.txt`,
`route_*.jsonl.gz` (raw session logs), `route_*.meta`.

## 1. What was compared and why

The same task — build the shed-roof buildings from pending structure cards and save a .blend per
building — was run twice by a Qwen Code agent session:

- **bridge route**: all Blender work through our own bridge, `blender_client.py --port 9877`.
- **mcp route**: all Blender work through the official Blender Lab MCP server (add-on on
  127.0.0.1:9878, background Blender).

Both routes used the **same model** (Strata on GPU2, model id `qwen4-35b-a3b-ukisai-gsq-rco-iq3_s`),
the **same task prompt** (only the ROUTE paragraph differs), and the **same checks**
(`card_check.py` shell and roof, `mesh_check.py`, a cross-card negative, the saved .blend).
The question: does the official MCP server replace our bridge for this workflow?

## 2. Sources

From their own pages and the local install (`env.txt`):

- Blender Lab MCP server page: https://www.blender.org/lab/mcp-server/
- Project: https://projects.blender.org/lab/blender_mcp — read its `readme.md`,
  `readme_tools.rst`, `readme_local_llm.rst`; its `LICENSE` is **GPL-3.0** (so it stays outside
  this MIT repo — cited, never copied); add-on manifest `blender_manifest.toml` has
  `blender_version_min = "5.1.0"` (confirmed in the local copy).
- Qwen Code MCP docs: https://qwenlm.github.io/qwen-code-docs/en/users/features/mcp/

Exact versions and commits (`env.txt`):

| item | value |
|---|---|
| Blender | 5.3.1 |
| blender_mcp | v1.0.3, commit `2cea8d566dde07fbac28a61d698909d69724e853` |
| add-on zip | `mcp-1.0.3.zip` |
| blender-mcp pip package | 1.0.3 |
| qwen | 0.29.7 |
| strata | 0.2.31 (build 0.1.80) |
| repo base | `fd49921a56d8486e086c0e2d471e2e4de244cb97` |

**How it was installed and connected** (`qwen_mcp_settings.json`, `mcp_list.txt`): the MCP server
was installed outside the repo at `~/tools/prior-art/blender_mcp` (its own `.venv`). Qwen Code was
connected over **stdio** via the project `.qwen/settings.json`, server name `blender`,
command `/home/iksniks/tools/prior-art/blender_mcp/.venv/bin/blender-mcp`, with env
`BLENDER_MCP_PORT=9878` and `BLENDER_PATH=/home/iksniks/.local/bin/blender`, timeout 600000 ms.
`mcp_list.txt` shows the server status as "Pending approval".

## 3. Test set and selection rule

From `plan.json`: scene `/home/iksniks/church_test/brezovica`, source set
`S17 S18 X03 X06 X08 X10 X11 X13 X18`. Rule: **first 3 of the baseline-scene buildings (bfcd125),
in queue order, whose structure.json has at least one part with a kit**; cards copied unchanged.
Result: **X03** (2 parts, both `building.shed`), **X06** (1 part), **X08** (1 part). All three
cards were still **pending review**, so `card_check` ran with `--allow-pending` for both routes
(the same flags for both, per `results.json` notes).

## 4. Results per route

Checks per building (`results.json`; logs under `checks/<route>/<building>/`):

### bridge route

| building | card_check shell | card_check roof | mesh_check | cross-card negative | saved file |
|---|---|---|---|---|---|
| X03 | PASS | PASS | PASS (4 meshes, 48 triangles) | FAIL as expected (vs X06 card) | `X03_v1.blend` |
| X06 | PASS | PASS | PASS (2 meshes, 24 triangles) | FAIL as expected (vs X08 card) | `X06_v1.blend` |
| X08 | PASS | PASS | PASS (2 meshes, 24 triangles) | FAIL as expected (vs X03 card) | `X08_v1.blend` |

### mcp route

| building | card_check shell | card_check roof | mesh_check | cross-card negative | saved file |
|---|---|---|---|---|---|
| X03 | FAIL (no saved .blend) | FAIL (no saved .blend) | FAIL (no saved .blend) | n/a | none |
| X06 | FAIL (no saved .blend) | FAIL (no saved .blend) | FAIL (no saved .blend) | n/a | none |
| X08 | FAIL (no saved .blend) | FAIL (no saved .blend) | FAIL (no saved .blend) | n/a | none |

The MCP route built nothing: X03's reset and claim succeeded, but the first build call after
`session_guard.install()` failed inside the add-on sandbox (`AttributeError: '_OpsProxy' object
has no attribute '_op_create_function' and no __dict__ for setting new attributes`, at
`weak_sandbox.py ops_blocked_store`), and after that no MCP request can succeed again — including
the add-on's own `get_objects_summary`. X06 and X08 were not started, because their step-1 reset is
itself an MCP call that hits the same deterministic failure. The Blender instance ended with an
empty scene (agent notes, `agent_notes_mcp.md`).

### route comparison

| metric | bridge | mcp |
|---|---|---|
| session rc | 0 | 0 |
| wall time (s) | 106 | 191 |
| total tool calls | 33 | 40 |
| Blender calls | 13 | 0 |
| failed calls | 1 | 1 |
| repeated calls (exact / after fail) | 0 / 0 | 0 / 0 |
| tracebacks | 0 | 3 |
| route violations | 1 | 2 |
| files changed in the worktree | 0 (`dirty_bridge.txt` empty) | 0 (`dirty_mcp.txt` empty) |

Notes from `results.json`: `failed_calls` = tool results flagged `is_error` in the stream-json log;
a shell command that exits non-zero may not be flagged, so tracebacks are counted separately.
The MCP route's `blender_calls` field is 0 as recorded (its 5 MCP calls appear under `by_tool` as
`tool_call`).

## 5. Gate negatives

`run_example.py --negative` ran three times: at start, after the bridge route, after the MCP route
(`gate_negatives_start.log`, `gate_negatives_after_bridge.log`, `gate_negatives_after_mcp.log`).
All three runs: 5/5 known-bad copies rejected (zero-byte blend, text as jpg, no walk sheet, stale
QA, HANDOFF missing), each `rc=0`. These do **not** go through either route; they show the gate
still rejects the known-bad copies at every point.

## 6. Missing operations (merged from both agents' notes)

| # | route | what was missing | what was used instead | our own code still needed? |
|---|---|---|---|---|
| 1 | bridge | The agent could not *look* at `agent_view.png` — this session's model has no image input | Numeric bounding-box checks (roof seat, poke-through, ground contact); renders left for the human reviewer | No — a model limitation, not a bridge gap |
| 2 | mcp | All Blender code execution after `session_guard.install()` — add-on sandbox writes `bpy.ops._op_create_function` every request; our `_OpsProxy` (`__slots__`, no `__setattr__`) raises before any code runs | Nothing — no workaround exists inside the route's rules | Yes — the block is caused by our code (`session_guard`); the bridge route has no sandbox layer and is unaffected |
| 3 | mcp | Rendering to an arbitrary output path — `render_viewport_to_path` / `render_thumbnail_to_path` resolve output to `bpy.app.tempdir/blender_mcp/<basename>` only | Nothing for this route (the one-call alternative, `execute_blender_code` with `scene.render.filepath`, was blocked by item 2) | No workaround was needed or possible in this run |
| 4 | mcp | `sys.exit` / `SystemExit` — sandbox replaces `sys.exit` with a RuntimeError, so RESET_CODE's `raise SystemExit(1)` would surface as an error | The agent's reset returned a dict instead (worked) | No |
| 5 | mcp | `wm.read_factory_settings` / `read_factory_userpref` / `read_userpref` — blocked ops; repo scripts using them (`merge_scene.py`, `terrain_mesh.py`, `regress.py`, `splat_check.py`) would fail through this route | `read_homefile(use_empty=True)` is allowed and worked | No |
| 6 | mcp | Deferred tool responses — background Blender rejects them (`use_deferred = not bpy.app.background`) | Everything ran synchronously; long renders block Blender until done | No |

Per the bridge agent's notes: everything the task needs on the bridge route — `--reset`,
`session_guard.install`, `roof_kit.from_card`, `views.py` rigs, `render_cams.py` renders,
`save_new.save` — ran directly through the bridge with no failures, no repeats and no substitutes.

## 7. Eye-level close-ups

Renders made by the job with the repo's `views.py` + `render_cams.py`, the same way for both routes.
Only the bridge route produced any (the MCP route saved nothing, so no close-ups exist for it).
This session cannot view images, so no visual claims are made; per building there is nothing to
compare, because the MCP side has no sheet.

| building | bridge sheet | mcp sheet | difference |
|---|---|---|---|
| X03 | [sheets/X03_bridge.jpg](sheets/X03_bridge.jpg) | none | Nothing to compare: the MCP route saved no .blend, so no MCP sheet exists. |
| X06 | [sheets/X06_bridge.jpg](sheets/X06_bridge.jpg) | none | Nothing to compare: the MCP route saved no .blend, so no MCP sheet exists. |
| X08 | [sheets/X08_bridge.jpg](sheets/X08_bridge.jpg) | none | Nothing to compare: the MCP route saved no .blend, so no MCP sheet exists. |

Per-building raw close-ups are under `closeups/bridge/<building>/` (X03: 8 renders + agent view,
X06: 4 + agent view, X08: 4 + agent view, per `results.json`).

## 8. Caveats

- The **bridge route ran first** and the **MCP route second**, on the same Strata server
  (GPU2, model `qwen4-35b-a3b-ukisai-gsq-rco-iq3_s`); no reordering or reruns were done.
- Our bridge Blender **may be a GUI session** while the MCP Blender ran in **background mode**
  (confirmed `background=True` in the MCP agent's notes); rendering-related behavior could differ
  for this reason alone.
- Missing/failed entries in `results.json`, as recorded: MCP `blender_calls` = 0 (its MCP calls are
  counted under `by_tool.tool_call` = 5); MCP `cross_card_negative` and `closeups` are `n/a` for
  all three buildings; all MCP check fields are FAIL (no saved .blend); both routes have 1 failed
  call; MCP has 3 tracebacks and 2 route violations, bridge has 0 tracebacks and 1 route
  violation. Both `dirty_*.txt` files are empty (no route changed the worktree).

## Summary

- bridge (port 9877): 12/12 checks pass (card shell 3/3, card roof 3/3, mesh 3/3, cross-card negatives 3/3), wall 106 s, 33 tool calls, 1 failed call, 1 missing operation.
- mcp (official Blender Lab server): 0/9 checks pass (all three buildings FAIL, no saved .blend; cross-card n/a), wall 191 s, 40 tool calls, 1 failed call, 5 missing operations.
- Branch `blender-mcp-test`, report commit `c95797d`.