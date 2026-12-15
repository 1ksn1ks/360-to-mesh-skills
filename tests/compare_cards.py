#!/usr/bin/env python3
"""Compare two structure-card dumps with the G5 tolerances.

    python tests/compare_cards.py cards-a.json cards-b.json

Same kits on every fixture. Pitch within 0.5 deg, yaw within 1 deg, lengths
within 0.05 m. Bytes are not compared: segment_plane's sampler is not the
same on Linux and Windows (plane-detection-rootcause.md, sections 1.2 and 4).
Exits 1 on any difference. Stdlib only.
"""
import json
import sys

PITCH_TOL = 0.5
YAW_TOL = 1.0
LENGTH_TOL = 0.05
YAW_KEYS = {"yaw_deg"}
PITCH_KEYS = {"pitch_deg"}


def yaw_delta(a, b, period=180.0):
    d = (a - b) % period
    return min(d, period - d)


def ordered(entry):
    parts = list(zip(entry.get("kits", []), entry.get("params", [])))
    parts.sort(key=lambda kp: (kp[0] or "", round(float(kp[1].get("cx", 0)), 1), round(float(kp[1].get("cy", 0)), 1)))
    return parts


def compare(a, b):
    """List of difference lines. Empty means the dumps agree within G5."""
    bad = []
    names = sorted(set(a) | set(b))
    for name in names:
        if name not in a or name not in b:
            bad.append(f"{name}: missing from one dump")
            continue
        left, right = ordered(a[name]), ordered(b[name])
        if [k for k, _p in left] != [k for k, _p in right]:
            bad.append(f"{name}: kits {[k for k, _p in left]} vs {[k for k, _p in right]}")
            continue
        for i, ((kit, lp), (_kit, rp)) in enumerate(zip(left, right)):
            keys = sorted(set(lp) | set(rp))
            for key in keys:
                if key not in lp or key not in rp:
                    bad.append(f"{name} {kit}[{i}] {key}: missing on one side")
                    continue
                lv, rv = lp[key], rp[key]
                if isinstance(lv, (int, float)) and isinstance(rv, (int, float)):
                    if key in PITCH_KEYS:
                        tol = PITCH_TOL
                        err = abs(lv - rv)
                    elif key in YAW_KEYS:
                        tol = YAW_TOL
                        err = yaw_delta(lv, rv)
                    else:
                        tol = LENGTH_TOL
                        err = abs(lv - rv)
                    if err > tol:
                        bad.append(f"{name} {kit}[{i}] {key}: {lv} vs {rv} (tol {tol})")
                elif lv != rv:
                    bad.append(f"{name} {kit}[{i}] {key}: {lv} vs {rv}")
    return bad


def main(argv):
    if len(argv) != 3:
        print("usage: compare_cards.py A.json B.json", file=sys.stderr)
        return 2
    a = json.loads(open(argv[1], encoding="utf-8").read())
    b = json.loads(open(argv[2], encoding="utf-8").read())
    bad = compare(a, b)
    if bad:
        print("\n".join(bad))
        print(f"FAILED: {len(bad)}")
        return 1
    print("compare_cards: kits and numbers agree")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
