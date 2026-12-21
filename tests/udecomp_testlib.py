"""Shared runner for the universal decomposition tests (Spec 011). Plain scripts, no pytest needed:

    python tests/test_kinematic.py

Each test_* function raises AssertionError on failure. Failures print a GitHub annotation and the script exits 1.
Research note: docs/research/universal-decomposition.md (section 13).
"""
import math
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def deg(x):
    return math.degrees(x)


def angle_between(a, b):
    """Angle between two lines (sign-free), radians."""
    import numpy as np
    a = np.asarray(a, float) / np.linalg.norm(a)
    b = np.asarray(b, float) / np.linalg.norm(b)
    return math.acos(min(1.0, abs(float(a @ b))))


def run(namespace, title):
    tests = [(k, v) for k, v in namespace.items() if k.startswith("test_") and callable(v)]
    fails = 0
    t_all = time.time()
    print(f"== {title}: {len(tests)} tests")
    for name, fn in tests:
        t0 = time.time()
        try:
            fn()
            print(f"PASS {name} ({time.time() - t0:.1f}s)")
        except Exception as e:  # noqa: BLE001 - report every failure, keep going
            fails += 1
            kind = "FAIL" if isinstance(e, AssertionError) else "ERROR"
            print(f"{kind} {name}: {e}")
            if not isinstance(e, AssertionError):
                traceback.print_exc()
            print(f"::error title={title}::{name}: {e}")
    print(f"== {title}: {len(tests) - fails}/{len(tests)} passed in {time.time() - t_all:.1f}s")
    sys.exit(1 if fails else 0)
