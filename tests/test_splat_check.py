#!/usr/bin/env python3
"""splat_check: a mesh where the cloud says passes; an offset, a stretched part or missing geometry is flagged, and a
flagged row is held back from the re-audit restore. Synthetic data only (numpy + scipy, no Blender).

    python tests/test_splat_check.py
"""
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-scene-merge" / "scripts"))
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"))
import factory_runner as fr  # noqa: E402
import reaudit  # noqa: E402
import splat_check as sc  # noqa: E402

FAILS = []
RNG = np.random.default_rng(0)


def check(cond, msg):
    print(f"  {'ok  ' if cond else 'FAIL'}  {msg}", flush=True)
    if not cond:
        FAILS.append(msg)


def box_surface(x0, x1, y0, y1, h, n):
    """Points on the 4 walls and the flat roof of a box."""
    pts = []
    for _ in range(n):
        side = RNG.integers(5)
        u, z = RNG.random(), RNG.random() * h
        if side == 0:
            pts.append([x0 + u * (x1 - x0), y0, z])
        elif side == 1:
            pts.append([x0 + u * (x1 - x0), y1, z])
        elif side == 2:
            pts.append([x0, y0 + u * (y1 - y0), z])
        elif side == 3:
            pts.append([x1, y0 + u * (y1 - y0), z])
        else:
            pts.append([x0 + u * (x1 - x0), y0 + RNG.random() * (y1 - y0), h])
    return np.array(pts)


def ground(x0, x1, y0, y1, n):
    return np.column_stack([x0 + RNG.random(n) * (x1 - x0), y0 + RNG.random(n) * (y1 - y0), np.zeros(n)])


def run(pts, cloud, parts=None):
    lo, hi = pts.min(0) - 3, pts.max(0) + 3
    local = cloud[np.all((cloud >= lo) & (cloud <= hi), axis=1)]
    return sc.check_building(cKDTree(local), local, pts, parts=parts)


def main():
    house = box_surface(0, 10, 0, 8, 6, 6000)
    cloud = np.vstack([house + RNG.normal(0, 0.05, house.shape), ground(-20, 60, -20, 30, 40000)])
    mesh = box_surface(0, 10, 0, 8, 6, 3000)
    print("1. mesh on the cloud passes")
    r = run(mesh, cloud)
    check(r["ok"] and r["median_m"] < 0.2, r)
    print("2. the same mesh moved 0.8 m is a consistent offset, and the fit finds it")
    r = run(mesh + [0.8, 0, 0], cloud)
    check(not r["ok"] and any("consistent offset" in f for f in r["flags"]), r["flags"])
    check(abs(r["offset_m"][0] + 0.8) < 0.2, f"fitted offset {r['offset_m']}")
    print("3. a roof that runs 35 m on over open ground is a stretched part")
    roof = np.column_stack([RNG.random(3000) * 45, RNG.random(3000) * 8, np.full(3000, 6.0)])
    neighbour = box_surface(25, 40, -2, 10, 9, 12000)        # the next building under the stretched roof
    cloud = np.vstack([cloud, neighbour + RNG.normal(0, 0.05, neighbour.shape)])
    pts = np.vstack([mesh, roof])
    owner = np.r_[np.zeros(len(mesh), np.int32), np.ones(len(roof), np.int32)]
    r = run(pts, cloud, parts=(owner, ["b01_walls", "b01_roof"], [200.0, 360.0]))
    check(not r["ok"] and any("part b01_roof" in f for f in r["flags"]), r["flags"])

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        print("4. check CLI: samples + a missing building -> report with both")
        cloud_path = tmp / "cloud.npy"
        np.save(cloud_path, cloud)
        meta = {"names": {"B01": ["B01_walls"]}, "area_m2": {"B01": [200.0]},
                "missing": {"B02": "no B02_* mesh in the active scene of b02_v1.blend"}}
        np.savez_compressed(tmp / "s.npz", B01=mesh.astype(np.float32), B01__part=np.zeros(len(mesh), np.int32),
                            __parts__=np.array(json.dumps(meta)))
        logs = tmp / "factory_logs"
        logs.mkdir()
        code = sc.main(["check", "--samples", str(tmp / "s.npz"), "--cloud", str(cloud_path),
                        "--out", str(logs / "splat_check.json")])
        rep = json.loads((logs / "splat_check.json").read_text(encoding="utf-8"))
        check(code == 0 and rep["flagged"] == ["B02"] and rep["buildings"]["B01"]["ok"], rep["flagged"])
        print("5. a reaudit row the splat check flags is held back from the restore and resent by --pass2")
        wiki = tmp / "wiki"
        (wiki / "b01").mkdir(parents=True)
        (wiki / "b02").mkdir()
        q = wiki / "index.md"
        q.write_text("| id | quality | photos | status |\n|---|---|---|---|\n"
                     "| B01 | sharp | 5 | NEEDS_REVIEW reaudit |\n| B02 | sharp | 5 | NEEDS_REVIEW reaudit |\n",
                     encoding="utf-8")
        queue = fr.Queue(q)
        done = reaudit.restore_unverdicted(queue, logs / "reaudit_report.json", 0.34,
                                           splat_report=logs / "splat_check.json")
        st = {r["id"]: r["status"] for r in queue.rows()}
        check(st == {"B01": "DONE", "B02": reaudit.SPLAT_MARK}, st)
        check(any(b == "B02" and "splat check" in why for b, why in done), done)
        cfg = {"_wiki": wiki, "_logs": logs, "locked_ids": []}
        orig = fr.gate_check
        fr.gate_check = lambda cfg, bdir: {"ok": True, "missing": []}
        try:
            cands = fr.order_candidates(queue.rows(), cfg, {"sharp"}, set(), True, None)
        finally:
            fr.gate_check = orig
        check([c["id"] for c in cands] == ["B02"] and "missing geometry" in cands[0]["gate_before"]["missing"][0],
              [(c["id"], c.get("gate_before")) for c in cands])
    print(f"\n{'FAILED: ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
