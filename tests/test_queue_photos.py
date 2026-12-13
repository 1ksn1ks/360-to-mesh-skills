#!/usr/bin/env python3
"""Queue photo-count column: any header that starts with "photos" ("photos", "photos <25 m", ...) is read.

    python tests/test_queue_photos.py      # exit 0 = pass
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"))
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-scene-wiki" / "scripts"))
import factory_runner as fr  # noqa: E402
import wiki_lint  # noqa: E402

CASES = {
    # header of the photo column -> expected counts for the cells "12", "0", "-"
    "photos <25 m": ([12, 0, 0], [12, 0, None]),
    "photos": ([12, 0, 0], [12, 0, None]),
    "Photos (<25 m)": ([12, 0, 0], [12, 0, None]),
    "notes": ([1, 1, 1], [None, None, None]),        # no photos column: runner assumes photos, lint knows nothing
}


def main():
    fails = 0
    with tempfile.TemporaryDirectory() as td:
        for head, (want_runner, want_lint) in CASES.items():
            q = Path(td) / "index.md"
            q.write_text(f"| id | name | {head} | status |\n|---|---|---|---|\n"
                         "| B01 | a | 12 | todo |\n| B02 | b | 0 | todo |\n| B03 | c | - | todo |\n", encoding="utf-8")
            got_runner = [r["photos_n"] for r in fr.Queue(q).rows()]
            got_lint = [wiki_lint.photos_n(r) for r in wiki_lint.parse_queue(q)]
            ok = got_runner == want_runner and got_lint == want_lint
            fails += not ok
            print(f"  {'ok  ' if ok else 'FAIL'}  header '{head}': runner {got_runner} (want {want_runner}), "
                  f"lint {got_lint} (want {want_lint})")
    print("ALL PASSED" if not fails else f"FAILED: {fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
