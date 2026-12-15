#!/usr/bin/env python3
"""Export the six point clouds for the prior-art comparison (plane-rootcause-3).

The four failing cases of CI run 49539261877 (docs/research/plane-detection-rootcause-2.md,
"Ubuntu results") plus one clean gable and one clean hip, generated with the same fixture
code as tests/test_structure_card.py and the same seeds:

  chimney    test_known_bad_chimney_is_not_a_part, seed 0. The test loops s = 0..4 and stops
             at the first failure; the CI log does not name the seed, so seed 0 is exported.
             The geometry is identical for every seed up to the sample positions.
  patch      test_small_patches_are_not_parts, fixed rng 83/84/85 (the whole test is one case).
  outshot07  test_shapes_on_five_seeds, outshot fixture, seed 2, sigma 0.07 (rng 2302 / 3221).
  outshot10  test_noise_sweep, outshot fixture, sigma 0.10 (rng 1033 / 2033).
  gable      clean gable fixture, seed 0, sigma 0.02 (_kit_fixtures convention, rng 2000 / 3000).
  hip        clean hip fixture, seed 0, sigma 0.02 (_kit_fixtures convention, rng 2100 / 3100).

Run with the python that has open3d and numpy (e.g. ~/.venvs/rwqa/bin/python).
Writes one binary PLY (float32 xyz) per case next to this script, plus manifest.json.
Every PLY is a few hundred kB, under the 1 MB commit limit.
"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "tests"))
import test_structure_card as T  # noqa: E402  (imports structure_card, needs open3d)


def write_ply(name, P):
    path = HERE / f"{name}.ply"
    P = np.asarray(P, dtype=np.float32)
    header = (b"ply\nformat binary_little_endian 1.0\n"
              + f"element vertex {len(P)}\nproperty float x\nproperty float y\nproperty float z\nend_header\n".encode())
    with open(path, "wb") as fh:
        fh.write(header)
        fh.write(P.tobytes())
    return {"file": path.name, "points": int(len(P)), "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def main():
    cases = {}

    # test_known_bad_chimney_is_not_a_part, s = 0
    s = 0
    chim = T.sample_quad((1, 1, 4.6), (2.2, 1, 4.6), (1, 2.2, 4.6), 60, rng=T._rng(9000 + s))
    h = T.house(0, 0, 0, 10, 6, 3.0, 35, rng=T._rng(9100 + s))
    cases["chimney"] = dict(source="test_known_bad_chimney_is_not_a_part", seed=s, sigma=0.02,
                            cloud=T.scene(h, chim, rng=T._rng(9200 + s)))

    # test_small_patches_are_not_parts (single case, fixed rng)
    chim = T.sample_quad((1, 1, 4.6), (2.2, 1, 4.6), (1, 2.2, 4.6), 60, rng=T._rng(83))
    cases["patch"] = dict(source="test_small_patches_are_not_parts", seed=None, sigma=0.02,
                          cloud=T.scene(T.house(0, 0, 0, 10, 6, 3.0, 35, rng=T._rng(84)), chim, rng=T._rng(85)))

    # test_shapes_on_five_seeds: outshot (fixture index 3), seed 2, sigma 0.07 (k index 1)
    i, s, k = 3, 2, 1
    vols = T._kit_fixtures()[i][1](T._rng(2000 + 100 * i + s))
    cases["outshot07"] = dict(source="test_shapes_on_five_seeds", seed=s, sigma=0.07,
                              cloud=T.scene(*vols, rng=T._rng(3000 + 100 * i + 10 * s + k), sigma=0.07))

    # test_noise_sweep: outshot (fixture index 3), sigma 0.10 (j index 3)
    i, j = 3, 3
    vols = T._fixture_clouds()[i][1](np.random.default_rng(1000 + 10 * i + j))
    cases["outshot10"] = dict(source="test_noise_sweep", seed=None, sigma=0.10,
                              cloud=T.scene(*vols, rng=np.random.default_rng(2000 + 10 * i + j), sigma=0.10))

    # clean gable and clean hip: _kit_fixtures seed 0, sigma 0.02 (k index 0)
    for name, fi in (("gable", 0), ("hip", 1)):
        i, s, k = fi, 0, 0
        vols = T._kit_fixtures()[i][1](T._rng(2000 + 100 * i + s))
        cases[name] = dict(source=f"_kit_fixtures[{fi}] seed 0 sigma 0.02", seed=s, sigma=0.02,
                           cloud=T.scene(*vols, rng=T._rng(3000 + 100 * i + 10 * s + k), sigma=0.02))

    manifest = {name: {**meta, **write_ply(name, cloud)}
                for name, (meta, cloud) in ((n, (d, d.pop("cloud"))) for n, d in cases.items())}
    (HERE / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    for name, m in manifest.items():
        print(f"{name}: {m['points']} points, {m['bytes']} bytes")


if __name__ == "__main__":
    main()