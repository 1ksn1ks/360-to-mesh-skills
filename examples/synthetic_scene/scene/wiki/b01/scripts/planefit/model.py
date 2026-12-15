"""b01 gable house: parametric outline model for pf_fit.py (format: 360-outline-fit/references/model-format.md).

Local frame: origin at the footprint centre (ox, oy), u along the ridge (yaw from world +x), v across, z = world z.
Truth parameters (from truth.json): origin (10, 5), half-size (4.0, 2.5), wall plate z = 3.0, ridge z = 4.6, overhang 0.3.
Initial values are deliberately off by ~0.1-0.2 m so that the fitter demonstrates refinement.
Ground: ground.json next to this file (ground.py, densest height per cell).
"""
import json
import os

import numpy as np

_G = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ground.json"), encoding="utf-8"))
ZG = _G["a"]                                     # flat site: one height (use pflib.ground_z for sloped ground)

PARAMS = [  # (name, init, lo, hi) - init deliberately off-truth, bounds = physically plausible
    ("yaw", 1.0, -8.0, 8.0), ("ox", 10.15, 9.0, 11.0), ("oy", 4.88, 4.0, 6.0),
    ("hu", 3.9, 3.0, 5.0), ("hv", 2.6, 2.0, 3.2),
    ("ze", 2.9, 2.2, 3.6), ("zr", 4.72, 4.0, 5.5),
    ("ov", 0.30, 0.29, 0.31),   # PINNED: section shows eave tips at v +-2.8, walls +-2.5
    ("og", 0.22, 0.05, 0.6),     # verge overhang: photos show it but barely
    ("rt", 0.15, 0.149, 0.151),  # slab thickness pinned (section shows uniform thickness)
]

GROUP_W = {"ground": 0.0, "roof_wall": 0.6}
NO_SCORE_GROUPS = {"ground", "roof_wall"}
SIL_Z0 = ZG + 0.3


def part_of(name):
    return "roof" if name.startswith(("roof", "eave", "ridge", "verge", "soffit", "fascia")) else "walls"


def pose(P):
    y = np.radians(P["yaw"])
    R = np.array([[np.cos(y), -np.sin(y), 0], [np.sin(y), np.cos(y), 0], [0, 0, 1.0]])
    return R, np.array([P["ox"], P["oy"], 0.0])


def build(P):
    F, E = [], []
    face = lambda nm, pts: F.append((nm, np.array(pts, float)))
    edge = lambda nm, g, A, B: E.append((nm, g, np.array(A, float), np.array(B, float)))

    hu, hv, ze, zr, ov, og, rt = (P[k] for k in ("hu", "hv", "ze", "zr", "ov", "og", "rt"))
    k = (zr - ze) / hv                            # pitch (rise per metre)
    tz = rt * np.sqrt(1 + k * k)                  # vertical thickness of the roof slab
    vo, uo = hv + ov, hu + og                     # eave line / verge line
    zo = ze - ov * k                              # slab underside at the eave line

    # walls (outer faces, CCW seen from outside) and gable triangles
    c = [(-hu, -hv), (hu, -hv), (hu, hv), (-hu, hv)]
    for i, nm in enumerate(("wall_S", "wall_E", "wall_N", "wall_W")):
        (u0, v0), (u1, v1) = c[i], c[(i + 1) % 4]
        face(nm, [(u0, v0, ZG), (u1, v1, ZG), (u1, v1, ze), (u0, v0, ze)])
        edge(f"wall_corner_{i}", "wall_corner", (u0, v0, ZG + 0.3), (u0, v0, ze - 0.05))
        edge(f"wall_ground_{i}", "ground", (u0, v0, ZG), (u1, v1, ZG))

    # gable triangles (roof ends)
    for s, u in (("E", hu), ("W", -hu)):
        pts = [(u, -hv, ze), (u, hv, ze), (u, 0, zr)]
        face(f"gable_{s}", pts if s == "E" else pts[::-1])

    # wall top edges (roof-wall junction)
    for s, v in (("S", -hv), ("N", hv)):
        edge(f"wall_top_{s}", "roof_wall", (-hu, v, ze), (hu, v, ze))

    # roof slab: top, underside, fascia (eave faces), verge end faces
    for s, sg in (("S", -1), ("N", 1)):
        face(f"roof_{s}", [(-uo, sg * vo, zo + tz), (uo, sg * vo, zo + tz), (uo, 0, zr + tz), (-uo, 0, zr + tz)])
        face(f"soffit_{s}", [(-uo, sg * vo, zo), (uo, sg * vo, zo), (uo, 0, zr), (-uo, 0, zr)])
        face(f"fascia_{s}", [(-uo, sg * vo, zo), (uo, sg * vo, zo), (uo, sg * vo, zo + tz), (-uo, sg * vo, zo + tz)])
        edge(f"eave_top_{s}", "eave", (-uo, sg * vo, zo + tz), (uo, sg * vo, zo + tz))
        edge(f"eave_bot_{s}", "eave", (-uo, sg * vo, zo), (uo, sg * vo, zo))
        for e, u in (("E", uo), ("W", -uo)):
            edge(f"verge_top_{e}{s}", "verge", (u, sg * vo, zo + tz), (u, 0, zr + tz))
            edge(f"verge_bot_{e}{s}", "verge", (u, sg * vo, zo), (u, 0, zr))

    # verge end faces (gable ends with slab thickness)
    for e, u in (("E", uo), ("W", -uo)):
        face(f"verge_{e}", [(u, -vo, zo), (u, 0, zr), (u, vo, zo), (u, vo, zo + tz), (u, 0, zr + tz), (u, -vo, zo + tz)])

    # ridge (top edge of roof)
    edge("ridge", "ridge", (-uo, 0, zr + tz), (uo, 0, zr + tz))

    return F, E
