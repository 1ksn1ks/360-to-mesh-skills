---
name: 360-staged-modelling
description: Build a building live in Blender (MCP or script) in the exact 6-stage order Shell, Infill, Roof, Ends and attached structures, Attachments, Walk-around, with game-ready geometry rules (<=15k tris, nm 0 closed solids, shared parts_lib, safe versioned saves). Use after the outline fit and metric grid, whenever you model or repair geometry.
---

# 360-staged-modelling

Prerequisites: a fitted shell ([`360-outline-fit`](../360-outline-fit/SKILL.md)) and wall-grid coordinates for openings ([`360-metric-grid`](../360-metric-grid/SKILL.md)). **The photos win over the brief** — never model what no photo shows.

## Build live, one piece at a time
Work in the open Blender scene (via Blender MCP or a scripted session). Add **one piece**, take a small viewport screenshot, check it, continue.
No MCP in your agent? Start Blender with [scripts/blender_bridge_startup.py](scripts/blender_bridge_startup.py) (GUI or headless, one port per worker) and run scripts in it with [scripts/blender_client.py](scripts/blender_client.py) (`blender_client.py stage1_shell.py -- --args`). The same client also talks to the blender-mcp add-on. Setup, ports and security: [references/blender-bridge.md](references/blender-bridge.md). Each stage is a script in `scripts/` so the model can be rebuilt from scratch in order (record the order in HANDOFF field 2).

## The 6 stages (strict order)
1. **Shell** — walls on the local ground plane from the locked outline parameters.
2. **Infill** — recessed doors, windows, frames, sills, lintels, boards, vents, gates. Coordinates from the wall grid. **Doors and gates are CLOSED**, in their real closed position, even if the photo shows them open (a security gate covers its door, not hangs 1 m beside it).
3. **Roof** — proper overhangs, ridge/hip caps, sheet ribs or tiles, gable trim. Symmetrical roofs are built by one function.
4. **Ends & attached structures** — lean-tos, extensions, porches, fences, steps. Check `neighbors.md` so a neighbour isn't merged in by mistake.
5. **Attachments** — gutters, downpipes, hoods, railings, curbs, ridge crosses, via **shared `parts_lib`** functions.
6. **Walk-around & final QA** — see [`360-visual-qa`](../360-visual-qa/SKILL.md).

After each stage: render, compare to photos (`sbs.py`), save a new version, update HANDOFF.

## Symmetry and shared parts
- Repeated parts of one type (downpipes, hoods, roofs, ridge crosses, windows of one kind) come from **one** `parts_lib.py` function; tie symmetric overhangs/ridges in code so siblings cannot drift. One instance differing from its siblings = defect.
- Builder logic: every part must attach to something, water must run off it, a gate must hinge to something, small roofs are tiled like their siblings. Ask "would anyone build it like this?"
- Ignore shadows, stains and lighting — they never become geometry or asymmetry.
- Never paste hard-coded OS paths into scripts; take paths as CLI arguments.

```python
# parts_lib.py — pattern
def downpipe(x, y, z_top, z_bottom, radius=0.045): ...   # every downpipe on the site calls this
def hood(x, y, z, width, depth, tile_mat): ...            # every small roof is tiled the same way
```

## Game-ready geometry (hard limits)
| rule | limit |
|---|---|
| Triangles per building | **≤ 15,000** (foliage: leaf cards/clusters, never tens of thousands of 3D leaves) |
| Solid structural meshes | **non-manifold edges = 0 (`nm 0`)** and closed solid |
| Exception | intentional **open card/plane** geometry (foliage/leaf cards, decals, single-plane tiles, thin boards): boundary edges allowed, but **zero stray or duplicate edges** |
| Coplanar overlap | inset floors **~2 cm** to avoid Z-fighting |
| Walls under slopes | trim wall tops under the roof slope — nothing taller than the eave pokes through |
| Posts | cut post tops cleanly at the roof underside |
| Cutters/helpers | `hide_render = True` on every cutter/helper (hidden objects do **not** stay hidden when .blend files are merged) |
| Materials | never leave clay grey; colours per `360-visual-qa` |

Check with [scripts/mesh_check.py](scripts/mesh_check.py):
```bash
blender -b wiki/b01/b01_v3.blend --python .claude/skills/360-staged-modelling/scripts/mesh_check.py -- --max-tris 15000 [--collection B01] [--json out.json]
```
It counts meshes **after modifiers** (booleans, arrays, mirrors count as rendered) and, with `--collection`, checks only that building's collection (and its children) in a merged scene. `artifact_gate.py --mesh-check` runs it for you.

## Safe versioned saves
- Before saving, verify the open file and scene really hold **this** building (right objects present, right file name prefix).
- Never overwrite: save through [scripts/save_new.py](scripts/save_new.py), which writes `<id>_v<N+1>.blend`. Keep **at least 3 versions** (the artifact gate requires ≥ 3 `.blend`).
- In Blender: `import save_new; save_new.save("wiki/b01", "b01", expect_objects=["Shell"])`. Standalone: `python3 save_new.py --dir wiki/b01 --prefix b01` prints the next path.

## Done when
All 6 stages exist, `mesh_check.py` passes, QA images saved, HANDOFF has its 5 fields, and `artifact_gate.py` exits 0.
