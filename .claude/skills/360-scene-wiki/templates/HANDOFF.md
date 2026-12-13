# HANDOFF — <id> <name>

<!-- Exactly these 5 fields. Keep every field non-empty and replace every <placeholder>. Update after every part. Stage 5 scripts use the shared parts_lib.py. -->

## 1. Current .blend
<path to the newest versioned .blend, e.g. wiki/b01/b01_v3.blend>

## 2. Script rebuild order
1. <scripts/01_shell.py>
2. <scripts/02_infill.py>
3. <scripts/03_roof.py>
4. <scripts/04_ends.py>
5. <scripts/05_attachments.py>

## 3. Locked parameters and why
- <param = value> — <why it was locked, e.g. measured from point-cloud section; fitter hit its bound>

## 4. Exact next step
<one concrete action, e.g. "Stage 5: add the two downpipes via parts_lib.downpipe(); then close-ups of the east door">
Status: <in progress | DONE geometry>

## 5. QA images
- qa/section_01.jpg — point-cloud cross-section
- qa/grid_south.jpg — 1 m wall grid
- qa/fit_critic_1.jpg — outline-fit critic montage
- qa/sbs_south_v3.jpg — photo | model | 50 % blend
- qa/closeup_door_a.jpg — straight-on eye-level close-up
- qa/walk_01.jpg — walk-around sheet
