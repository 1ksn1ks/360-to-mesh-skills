# Scene queue

One row per building. Photos = original frames that see the building at <= 0.10 m/px (`split_frames.py`; 0 = cannot be built, skipped by the factory). A 0 with a best GSD above that is a far-only building: build it as mass only (fringe).
`scene_type` is `exterior` (the default when the cell is empty), `interior`, `mixed`, or `mixed/needs-review`. Classify fills it; do not guess a low-confidence frame.
Status: `todo` · `IN PROGRESS` · `RUNNING (W<n> <time>)` · `PASS2 (W<n> <time>)` · `DONE` · `NEEDS_REVIEW <reason>` · `SKIP <reason>`

| # | id | name | kind | quality | photos | scene_type | status |
|---|----|------|------|---------|--------|------------|--------|
| 1 | b01 | Example house | house | sharp | 42 | exterior | todo |
| 2 | b02 | Example shed | shed | sharp | 17 | exterior | todo |
| 3 | b03 | Hidden outbuilding | shed | soft | 0 | exterior | SKIP no photos |
