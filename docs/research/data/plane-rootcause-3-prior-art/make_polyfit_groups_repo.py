#!/usr/bin/env python3
"""Second PolyFit configuration: groups from this repository's own plane finder.

Run with ~/.venvs/rwqa/bin/python. The finder is structure_card.ground_level /
top_points / roof_planes / merge_coplanar with DEFAULTS (the pipeline that produces
the structure card), so this measures whether PolyFit's plane refinement, face
hypotheses and face selection repair the failing cases when given the repository's
planes. Writes work/<case>/<case>_repo_groups.vg.
"""
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / ".claude" / "skills" / "360-outline-fit" / "scripts"))
sys.path.insert(0, str(HERE))
import structure_card as sc  # noqa: E402
from make_polyfit_groups import read_ply, write_vg  # noqa: E402

WORK = Path.home() / "tools" / "prior-art" / "work"


def main():
    o = dict(sc.DEFAULTS)
    for case in ("chimney", "patch", "outshot07", "outshot10", "gable", "hip"):
        P = read_ply(HERE / f"{case}.ply")
        ground = sc.ground_level(P)
        R = sc.top_points(P, ground, o)
        planes = sc.merge_coplanar(R, sc.roof_planes(R, o), o)
        groups = [(np.concatenate([np.asarray(p[0], float), [float(p[1])]]),
                   np.asarray(p[2], np.int64)) for p in planes]
        write_vg(WORK / case / f"{case}_repo_groups.vg", R, groups)
        tilts = sorted(round(float(np.degrees(np.arccos(min(1.0, abs(g[0][2]))))), 1) for g in groups)
        print(f"{case}: {len(R)} top points, {len(groups)} planes, tilts {tilts}")


if __name__ == "__main__":
    sys.exit(main())