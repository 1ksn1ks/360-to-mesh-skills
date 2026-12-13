# HANDOFF — judge-card facade scout

## 1. Current version
`judge_gpu.py` loop on the factory runner, same vision endpoint as the gate. Scripts: `vlm_slot.py`, `facade_scout.py`, `facade_grid.py`, `photo_tag.py`, `reaudit.py`.

## 2. Script order
1. `vlm_slot.py` — priority 0 judge, 1 scout, 2 photo, 3 reaudit. A lower tier closes its socket when a judge ticket appears.
2. `facade_scout.py` — one original frame per request; `opening_dets.json` + `opening_index.json`.
3. `facade_grid.py` — rays through `frame.py` cameras onto wall planes, then a row/column median. Writes `openings.json` and `facade.json` only when they are absent.
4. `photo_tag.py` — `photo_index.py` when an outline model exists, otherwise the same model with a part prompt. `best_frames.json` is the top 5 for `sample_materials.py --frame-list`.
5. `reaudit.py` — gate sheets under the current fail ratio, plus a 24-view walk the factory renders into `factory_logs/reaudit/<id>/`.

## 3. Locked choices
- Worker order for scout and photo: in progress / recovered RUNNING, then todo, queue order inside each group. Never a later building while an earlier one still needs that tier.
- Re-audit: oldest `.blend` first, then the oldest audit stamp, so the pass rolls.
- `raw/` is not written. No second model. Gate fail ratio, seed and frame counts are not changed.
- Grid regularisation is our own 1D clustering. Müller et al. 2007 and Xia et al. 2025 are the references; their code was not copied (no licence on YitongXia/LOD3-Model; eesd-epfl/LOD3_buildings is GPL-3.0).

## 4. Exact next step
Local tests are green (`test_judge_gpu.py`, visual judge, claims, detail levels, gate-owned, repair, scene classify). Open issue: a server that ignores a closed connection can still finish the current lower-tier image before the judge's request is accepted; the client has already released the slot.

## 5. QA
- `tests/test_judge_gpu.py` — synthetic cameras, queue order, preemption, no raw writes.
- Existing `tests/test_visual_judge.py` must stay green (no slot, same verdicts).
