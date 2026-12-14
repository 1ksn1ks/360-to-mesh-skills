# Report version: the "latest" .blend must be the highest version on disk

Status: spec only (another agent implements). Fix attempts: 0.

## 1. Root cause

Seen: the factory report card for a building said `latest s13_v9.blend` while `s13_v10.blend`, `s13_v11.blend` and `s13_v12.blend` existed.

Line numbers are at main c0e2a21.

**A. The report sorts file names as text.**

```python
# .claude/skills/360-build-factory/scripts/factory_runner.py:1247
blends = sorted(bdir.glob("*.blend"))
# factory_runner.py:1267
latest = blends[-1].name if blends else "none yet"
```

`sorted()` on paths compares strings character by character. `s13_v1…` sorts before `s13_v9…` because `"1" < "9"`, so for `v9, v10, v11, v12` the order is `v10, v11, v12, v9`, and `blends[-1]` is `v9`. This alone reproduces the report line exactly (measured on the names: `sorted(["s13_v9.blend","s13_v10.blend","s13_v11.blend","s13_v12.blend"])[-1] == "s13_v9.blend"`). The report has been wrong for every building with more than 9 versions.

**B. The report looks in one folder only.** `bdir.glob("*.blend")` skips `blends/*.blend`, which the gate (`artifact_gate.py:312`), the repair loop (`repair_loop.py:485`), the stage sessions (`stage_sessions.py:302`), the merge (`merge_scene.py:94`) and `exempt.py:45` all count. A building whose newer versions sit in `blends/` shows an old top-level file.

**C. Invalid files can be named "latest".** The report does not drop a truncated or non-Blender file, though the gate does (`artifact_gate.py:315-320`, `blend_problem`).

**D. Eight places decide "latest" in four different ways**, so the report, the gate, the judge and the merge can each name a different file for the same building:

| Where | Rule |
|---|---|
| `factory_runner.py:1247,1267` (report) | text sort of top-level names |
| `artifact_gate.py:328`, `judge_evidence.py:246-250`, `repair_loop.py:533`, `stage_sessions.py:302-303`, `exempt.py:45-46`, `judge_gpu.py:650-693` | newest mtime |
| `merge_scene.py:93-111` | highest `<id>_v<N>` as an integer, then HANDOFF.md field 1, then mtime |
| `save_new.py:29-31` (the writer) | next number = highest `<id>_v<N>` + 1 |

mtime is not a version. `git checkout`, `cp` without `-p`, a restore from backup or a sync folder all set mtime to the copy time. The repair loop's revert of a locked part writes an older model again with a new mtime. Only `save_new.py`'s number says which version came last, because it is the one rule every save goes through (AGENTS.md: "Save only through save_new.py").

**E. Staleness between writes.** `write_report()` (`factory_runner.py:1228`) runs only on runner events (calls at 1353 to 1536). A version saved by the agent mid-build appears only at the next event, and the page's 60 s `meta refresh` reloads the same file. This is secondary: A explains the reported line on its own.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| natsort | https://github.com/SethMMorton/natsort | MIT (`LICENSE`, "Copyright (c) 2012-2023 Seth M. Morton") | "Natural" sort: digit runs compare as integers, so `v9 < v10`. | The ordering rule. No dependency: one regex on our own fixed pattern is enough. |
| packaging (PEP 440 versions) | https://github.com/pypa/packaging | Apache-2.0 or BSD-2-Clause, dual (`LICENSE`: "either of the licenses found in LICENSE.APACHE or LICENSE.BSD") | Parses a version string and compares its release segments as integers. A string that does not parse is not a version (`InvalidVersion`). It is never sorted among versions. | A name that does not match the pattern is not a version. It is listed, never picked as latest. No code copied. |
| GNU coreutils `sort -V` / `ls -v` | https://github.com/coreutils/coreutils | GPL-3.0 (`COPYING`) | Version sort of file names (`filevercmp`): digit runs compare numerically. | Confirms the expected order for names like `s13_v9`, `s13_v10`. Nothing copied (GPL). |
| Blender "Save Versions" and the save dialog's `+`/`-` increment | https://github.com/blender/blender | GPL-2.0-or-later (`COPYING` points to `doc/license/GPL-license.txt`) | Backups are `.blend1`, `.blend2`, and the increment button numbers a file by its trailing digits. | `.blend1`/`.blend2` backups are not versions (the glob `*.blend` already excludes them). The number in the name is the version. |
| git, on file times | https://git-scm.com/book/en/v2/Git-Internals-Git-Objects (git: GPL-2.0, `COPYING`) | | git stores no mtime, so a checkout gives every file the checkout time. | mtime cannot order versions. |

## 3. Method (spec)

One function, used by every caller. Suggested home `.claude/skills/360-build-factory/scripts/blend_versions.py`, stdlib only (factory_runner stays stdlib-only):

```
versions(bdir, building_id) -> {
  "latest": Path | None,          # highest valid version
  "number": int | None,
  "count": int,                   # valid, distinct versions
  "unversioned": [Path],          # *.blend that do not match the pattern (never latest)
  "invalid": [(Path, why)],       # empty, truncated or not a .blend (blend_problem); never latest
  "conflicts": [(N, [Path, Path])],  # the same N twice with different bytes
  "handoff_lags": str | None,     # HANDOFF.md field 1 names a lower N than latest
}
```

Rules:
1. Candidates are `<bdir>/*.blend` and `<bdir>/blends/*.blend`. Backups (`.blend1`, `.blend2`) are not candidates.
2. A version is a name matching `^<id>_v(\d+)\.blend$`, case-insensitive, with `<id>` the building id escaped. `N` is the integer (`v012` is 12). This is exactly the name `save_new.py:29-31` writes. `s130_v20.blend` in `s13`'s folder does not match `s13`.
3. Invalid files (`blend_problem`: empty, no `BLENDER` header, truncated) are dropped before ranking and listed.
4. `latest` is the valid version with the highest `N`. mtime never ranks versions. It only breaks a tie between two copies of the same `N` with identical bytes. Two copies of the same `N` with different bytes are a conflict, and the report shows both.
5. When no file matches the pattern but valid `.blend` files exist, `latest` is None and the report says `no versioned .blend (N unversioned)`. It never guesses from mtime.
6. HANDOFF.md field 1 (`current_blend`) naming a lower `N` than `latest` is reported as `handoff_lags`, the same rule and wording as `merge_scene.py:104-106`.
7. The report line shows `latest <name> (v<N>, <count> versions, scanned <HH:MM:SS>)`. Then a lag is visible, and so is a scan time older than the last save.
8. Callers that pick a model to check, judge, revert or merge (`artifact_gate.py:328`, `judge_evidence.newest_blend`, `repair_loop.py:533`, `stage_sessions.py:302`, `exempt.py:45`, `judge_gpu.py:650-693`, `merge_scene.py:93-111`) switch to `versions()`. `artifact_gate.py` belongs to the agent on `support-contact`: change it only after that branch lands, in one commit, with its own entry in this note.
9. Staleness: the runner rewrites the report when the highest `N` of a running building changes. It checks every poll it already makes, with no new timer. Until then, rule 7's scan time shows the age.

What it will not handle:
- Files saved outside `save_new.py` under other names are listed as unversioned, not ranked. That is the intended pressure to save through `save_new.py`.
- Two workers writing the same building at once is prevented by `.claim.json`, not here.
- A version number reused after deleting a higher one (v12 deleted, then a new v12) cannot be told apart from the old v12 by name. `save_new.py` never does this.

## 4. Tests

Known-good (must pass):
- A single version: it is latest.
- No `.blend`: latest None, the report says "none yet".
- Versions in `blends/` and at the top level together: the highest `N` across both wins.
- `<id>_v012.blend` counts as 12.

Known-bad (real failures, must fail on the old code and pass on the new):
- **Text order** (the s13 report): `v9, v10, v11, v12` gives latest v12. The old report said v9.
- **Copy-time mtime**: `v12` with an older mtime than `v9` (a checkout or a restore) still gives v12.
- **Hidden folder**: higher versions only in `blends/` are found.
- **Broken newest file**: an empty or truncated `v13` is listed as invalid, and latest is v12.
- **Lookalike names**: `s130_v20.blend` and `s13_final.blend` in `s13`'s folder are not latest. The second is listed as unversioned.
- **Lagging HANDOFF**: field 1 names v11 while v12 exists, so latest is v12 and `handoff_lags` is set.
- **Same number twice**: `s13_v12.blend` and `blends/s13_v12.blend` with different bytes are a conflict, shown in the report.
- **Every caller agrees**: for each fixture above, the report, the gate, `newest_blend`, the repair loop, the stage sessions and the merge name the same file.

All of these are folder fixtures built by the test, with tiny fake `.blend` files carrying the `BLENDER` header, and no Blender needed. They run in the existing no-Blender CI job.
