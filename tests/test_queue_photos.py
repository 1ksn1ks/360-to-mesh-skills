#!/usr/bin/env python3
"""Queue photo-count column: any header that starts with "photos" ("photos", "photos <25 m", ...) is read.

    python tests/test_queue_photos.py      # exit 0 = pass
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"))
import factory_runner as fr  # noqa: E402

CASES = {
    # header of the photo column -> expected counts for the cells "12", "0", "-"
    "photos <25 m": [12, 0, 0],
    "photos": [12, 0, 0],
    "Photos (<25 m)": [12, 0, 0],
    "notes": [1, 1, 1],        # no photos column: the runner assumes one photo
}


def main():
    fails = 0
    with tempfile.TemporaryDirectory() as td:
        for head, want in CASES.items():
            q = Path(td) / "index.md"
            q.write_text(f"| id | name | {head} | status |\n|---|---|---|---|\n"
                         "| B01 | a | 12 | todo |\n| B02 | b | 0 | todo |\n| B03 | c | - | todo |\n", encoding="utf-8")
            got = [r["photos_n"] for r in fr.Queue(q).rows()]
            ok = got == want
            fails += not ok
            print(f"  {'ok  ' if ok else 'FAIL'}  header '{head}': runner {got} (want {want})")
    print("ALL PASSED" if not fails else f"FAILED: {fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
