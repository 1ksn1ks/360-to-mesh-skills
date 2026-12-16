# Route: bridge (port 9877) — report-only test "official Blender MCP vs our bridge"

All Blender work went through `blender_client.py --port 9877` only. No MCP tools, no port 9876/9878,
nothing started/stopped. Rig renders were made with the repo's own `views.py` (closeup mode, camera z 1.6,
target z = card ground_z + 1.6) and `render_cams.py` through the bridge.

## X03
- Built part ids: `X03_v1`, `X03_v2` (objects: `X03_v1_walls`, `X03_v1_roof`, `X03_v2_walls`, `X03_v2_roof`).
- Skipped part ids (kit null): none — both parts are `building.shed`.
- Saved path: `/home/iksniks/bmt-runs/bridge/x03/X03_v1.blend` (save accepted, no refusal).
- `agent_view.png`: copy of `renders_x03/closeup_side0.png` (eye level, 960x600).
  This session cannot view images (model has no image input), so "visibly wrong" is judged numerically:
  - `X03_v1_walls` z[-0.36, 7.00], `X03_v1_roof` z[5.56, 7.25] — roof slab seats over the wall tops, no gap, no poke-through.
  - `X03_v2_walls` z[-0.36, 6.16], `X03_v2_roof` z[4.68, 6.55] — same.
  - Both volumes stand on ground_z -0.356 as the card says. No object outside its own `<id>_<part>` naming.
  - Observation for the reviewer (card issue, not fixed): `X03_v1` and `X03_v2` footprints overlap ~1.1 m in x
    (v2 roof x[149.15,152.61] vs v1 roof x[151.51,158.88]); the card places both volumes adjacent at a 10 m
    "step" edge. Built exactly as the card numbers say. The card's own `needs_review` (44% roof coverage) stands.
- Failed/repeated Blender calls: none.

## X06
- Built part ids: `X06_v1` (objects: `X06_v1_walls`, `X06_v1_roof`).
- Skipped part ids (kit null): none — the single part is `building.shed`.
- Saved path: `/home/iksniks/bmt-runs/bridge/x06/X06_v1.blend` (save accepted, no refusal).
- `agent_view.png`: copy of `renders_x06/closeup_side0.png` (eye level, 960x600).
  Numeric checks (no vision in this session): `X06_v1_walls` z[-0.23, 4.99], `X06_v1_roof` z[4.38, 5.17] —
  the very shallow 5.07 deg lean-to slab covers the wall tops; footprint x[173.47,184.77] y[55.79,63.75]
  matches the card centre (179.124, 59.684). Nothing visibly misplaced per the numbers.
  Card's own `needs_review` (35% roof coverage) stands, untouched.
- Failed/repeated Blender calls: none.

## X08
- Built part ids: `X08_v1` (objects: `X08_v1_walls`, `X08_v1_roof`).
- Skipped part ids (kit null): none — the single part is `building.shed`.
- Saved path: `/home/iksniks/bmt-runs/bridge/x08/X08_v1.blend` (save accepted, no refusal).
- `agent_view.png`: copy of `renders_x08/closeup_side0.png` (eye level, 960x600).
  Numeric checks (no vision in this session): `X08_v1_walls` z[0.11, 9.65], `X08_v1_roof` z[6.00, 10.05] —
  the 33.02 deg lean-to roof spans eave 6.00 to ridge 10.05 (card: eave_z 6.182, ridge_z 10.183), wall tops
  under the slope, nothing through the roof. Footprint x[183.92,190.39] y[37.71,43.94] consistent with the
  small 2.54 x 5.43 m card at yaw -228.31 deg. Card's own `needs_review` (16% roof coverage) stands, untouched.
- Failed/repeated Blender calls: none.

## Missing operations
- **Step 4 visual inspection**: the route could not *look* at `agent_view.png` — this session's model has no
  image input, so the "note anything visibly wrong" part of step 4 could not be done directly. What was done
  instead: numeric bounding-box checks of walls vs roof (seat heights, poke-through, ground contact) printed
  above, and the renders left in `<dir>/agent_view.png` plus `~/bmt-runs/bridge/renders_x0*/` for the human
  reviewer. No workaround code and no repo code were needed; this is a model limitation, not a bridge gap.
- Everything else the task needs — `--reset`, `session_guard.install`, `roof_kit.from_card`, `views.py` rigs,
  `render_cams.py` renders and `save_new.save` — ran directly through the bridge with no failures, no repeats
  and no substitutes. No operation required our own code as a workaround.