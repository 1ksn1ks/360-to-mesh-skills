# HANDOFF — edge-line critic gate

## 1. Current version
Critic overlays draw red model edges, cyan photo lines and magenta unexplained lines on every photo-matched view. `gate.edge_gate_mode` is `warn` (block fails the gate). A missing camera, photo or image is always `no edge overlay`.

## 2. Script rebuild order
1. `360-outline-fit/scripts/line_edges.py` — OpenCV LSD (FLD if ximgproc exists), LIMAP file or two-view triangulation, optional `survey/dem.npz`.
2. `pf_critic.py` paints the three colours and logs each view.
3. `artifact_gate.py --edge-gate-mode` and `factory_runner.py` apply warn or block.
4. `judge_gpu.py` records `no edge overlay` as verdict `judge_fail` (the queue cell becomes NEEDS_REVIEW). A skip or an infra result does not change the cell.

## 3. Locked parameters and why
- Crease 25°. A line fails only if length ≥ max(1 m, 10% of the longest side), distance ≥ max(0.3 m, 2·GSD), and it is not parallel to an edge within 0.3 m. 4 px is not a miss.
- On a face, on the ground, or outside the building: not counted (tiles, siding, shadows, gutters, wires).
- DeepLSD is MIT and is not bundled. No photo-projected textures.

## 4. Exact next step
Open the PR, wait for CI, squash-merge. Keep `warn` until finished buildings have been read; two of three example frames triangulate few photo lines because a third camera must agree.

## 5. QA images
None checked in. `tests/test_line_edges.py` renders its own frames.
