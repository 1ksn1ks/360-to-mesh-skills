# Route: bridge — agent notes (report-only test, 2026-12-16)

Route = our Blender bridge client (`blender_client.py --port 9876`). Three buildings from
`~/blt-runs/plan.json` routes.bridge: X03, X06, X08, in that order. Cards used unchanged from
`~/blt-runs/bridge/<id>/structure.json` (all three `review: pending`, copied as-is, not edited).

Route-level observations (all buildings):

- `--ping` answered `{"pong": true}`. The traceback of the one failed call (below) shows the
  listener on 127.0.0.1:9876 is the **blender-mcp add-on** (`~/.config/blender/5.3/scripts/addons/blender_mcp.py`,
  Blender 5.3.1), not `blender_bridge_startup.py`. Both speak the documented JSON protocol, so
  `blender_client.py` worked unchanged on every later call. Recorded because the task brief says
  "our own bridge"; the port was already running when the session started and was not touched.
- Every `--reset` printed `RESET_OK objects=0 file=''`; a follow-up `--code` check confirmed
  `objects=0 filepath=''` before each claim. No `--quit` sent. No Blender/bridge/MCP process started or stopped.
- `session_guard.install(<id>, <dir>)` succeeded on this route for all three buildings
  (`CLAIM_OK ...` each time); the ops proxy passed `render.render` and the guarded
  `wm.save_as_mainfile` through as expected. No save refusal occurred.
- `roof_kit.from_card(<card path>)` built every part; no part had `kit: null`, so nothing was skipped.
- `render_cams.py` ran through the bridge (workbench engine, 960x600) on all three; it parses argv
  itself and tolerates the wrapper's injected `--`.
- This session has no image vision (`read_file` on png is not supported by the model), so "look at the
  result" was done numerically: per-object world bounding boxes and ridge/eave heights compared with
  the card. The `agent_view.png` images are left for human review. No card was edited.

## X03

- Built part ids: `X03_v1`, `X03_v2` (objects `X03_v1_roof`, `X03_v1_walls`, `X03_v2_roof`, `X03_v2_walls`).
- Skipped part ids: none.
- Saved path: `/home/iksniks/blt-runs/bridge/x03/X03_v1.blend` (no refusal).
- Numeric check: v1 walls z[-0.36, 7.00] (base = card ground_z -0.356), v1 roof z[5.56, 7.25] —
  built roof top 7.25 vs card fit `ridge_z` 7.265 (Δ 0.02 m, agrees). v2 walls z[-0.36, 6.16],
  v2 roof z[4.68, 6.55] vs card fit `ridge_z` 6.779 (Δ 0.23 m, built ridge slightly lower than the
  card's own fit block). Roof sits above walls on both volumes; walls reach the ground plane; no
  wall-through-wall or floating geometry in the numbers.
- Card-level note (reported, not changed): the card's own `needs_review` says the parts explain only
  44% of the roof points; the fit block and the params do not fully agree (see Δ above).
- agent_view.png: `/home/iksniks/blt-runs/bridge/x03/agent_view.png` (copy of
  `renders/closeup_X03_v1.png`, camera at ground_z+1.6 = 1.244, 6 m south of v1 centre). Not visually
  inspected — no image vision in this session; numerical findings above stand in its place.
- Failed/repeated Blender calls: one — see "Missing operations" item 1 (views.py through the bridge).
  No other call was repeated; every other step succeeded on the first attempt.

## X06

- Built part id: `X06_v1` (objects `X06_v1_roof`, `X06_v1_walls`).
- Skipped part ids: none.
- Saved path: `/home/iksniks/blt-runs/bridge/x06/X06_v1.blend` (no refusal).
- Numeric check: walls z[-0.23, 4.99] (base = card ground_z -0.231), roof z[4.38, 5.17] vs card fit
  `ridge_z` 5.445 (Δ 0.28 m, built ridge lower than the card's fit block); roof above walls, walls on
  the ground plane, nothing floating in the numbers.
- Card-level note (reported, not changed): `needs_review` — parts explain only 35% of the roof points.
- agent_view.png: `/home/iksniks/blt-runs/bridge/x06/agent_view.png` (camera z = ground_z+1.6 = 1.369,
  7 m south of the centre). Not visually inspected — no image vision; numbers above stand in its place.
- Failed/repeated Blender calls: none. Every step succeeded on the first attempt.

## X08

- Built part id: `X08_v1` (objects `X08_v1_roof`, `X08_v1_walls`).
- Skipped part ids: none.
- Saved path: `/home/iksniks/blt-runs/bridge/x08/X08_v1.blend` (no refusal).
- Numeric check: walls z[0.11, 9.65] (base = card ground_z 0.11), roof z[6.00, 10.05] vs card fit
  `ridge_z` 10.183 (Δ 0.13 m, agrees); steep 33° mono-pitch, roof above walls, walls on the ground.
- Card-level note (reported, not changed): `needs_review` — parts explain only 16% of the roof points;
  this card is the most incomplete of the three.
- agent_view.png: `/home/iksniks/blt-runs/bridge/x08/agent_view.png` (camera z = ground_z+1.6 = 1.71,
  7 m south of the centre). Not visually inspected — no image vision; numbers above stand in its place.
- Failed/repeated Blender calls: none. Every step succeeded on the first attempt.

## Missing operations

1. **views.py could not run through the bridge wrapper.** `blender_client.py views.py -- --mode closeup ...`
   failed once with `SystemExit: 2` from argparse ("unrecognized arguments"): the client's WRAP sets
   `sys.argv = ["blender", "--", ...]`, and argparse treats the leading `--` as end-of-options, so all
   `--mode/--part/--dist/--out` flags became unrecognized positionals. `render_cams.py` is unaffected
   (it parses argv itself). Workaround used: ran the repo's `views.py` unmodified with the host python3
   (it is stdlib-only and needs no Blender) — same script, same output, only the interpreter changed.
   No repo code was edited; our own code was not needed beyond the client itself.
2. **Eye-level z is not expressible in views.py closeup mode.** `closeup()` hardcodes camera z = 1.6;
   the task requires z = card `ground_z` + 1.6 (1.244 / 1.369 / 1.71 for X03 / X06 / X08). Workaround:
   after views.py wrote the rig, the rig JSON in the route folder (`rig_x03.json`, `rig_x06.json`,
   `rig_x08.json`) was post-edited to set each camera's location z. A data-file tweak outside the repo
   tools; no repo script was changed.
3. **Visual inspection not possible in this session.** "Look at the result" could not be done by eye
   (no image vision); replaced with numeric bbox/ridge checks and the rendered PNGs left in
   `<dir>/agent_view.png` and `<dir>/renders/` for the human reviewer. Not a route limitation per se —
   it applies to any route on this machine.
4. Everything else the task needed — `--reset`, empty-scene verification, `session_guard.install`,
   `roof_kit.from_card`, `render_cams.py` via the bridge, `save_new.save` — worked directly on this
   route with no workaround and no repo-side change. No save was refused; no Blender call was repeated
   more than the single views.py failure in item 1.
