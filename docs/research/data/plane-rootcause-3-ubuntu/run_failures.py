#!/usr/bin/env python3
"""Run the four structure-card tests that failed in CI run 49539261877, one at a time.

Report-only: imports the repo test module unchanged and calls each test function,
printing the exact exception output. No code under test is modified.

    python docs/research/data/plane-rootcause-3-ubuntu/run_failures.py
"""
import sys
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / ".claude" / "skills" / "360-outline-fit" / "scripts"))

import test_structure_card as T  # noqa: E402

TESTS = (
    "test_known_bad_chimney_is_not_a_part",
    "test_small_patches_are_not_parts",
    "test_noise_sweep",
    "test_shapes_on_five_seeds",
)


def main():
    bad = 0
    for name in TESTS:
        fn = getattr(T, name)
        print(f"== {name}")
        try:
            fn()
            print("   PASS (no exception)")
        except Exception:
            bad += 1
            traceback.print_exc(file=sys.stdout)
    print(f"RESULT: {bad} of {len(TESTS)} failed")
    return 0


if __name__ == "__main__":
    sys.exit(main())