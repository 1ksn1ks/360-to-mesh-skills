# Scene queue

One row per building. Photos = original frames taken < 25 m from the building (0 = cannot be built, skipped by the factory).
Status: `todo` · `IN PROGRESS` · `RUNNING (W<n> <time>)` · `PASS2 (W<n> <time>)` · `DONE` · `NEEDS_REVIEW <reason>` · `SKIP <reason>`

| # | id | name | kind | quality | photos | status |
|---|----|------|------|---------|--------|--------|
| 1 | b01 | Example house | house | sharp | 42 | todo |
| 2 | b02 | Example shed | shed | sharp | 17 | todo |
| 3 | b03 | Hidden outbuilding | shed | soft | 0 | SKIP no photos |
