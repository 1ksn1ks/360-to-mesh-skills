#!/usr/bin/env python3
"""view_budget.py - a deterministic, azimuth-spread cap on the views one building uses.

A dense capture (a 360 rig renders several views per panorama, hundreds of panoramas) sees one building in
hundreds of views. Most of them repeat a direction another view already covers. pf_fit.py and line_edges.py
keep at most VIEW_BUDGET of them:

  * SECTOR_DEG 30 = 2 x 15 deg. line_edges.py already treats two directions within 15 deg as the same
    (PARALLEL_DEG, _dir_ok), so every azimuth is within 15 deg of a sector centre. 360 / 30 = 12 sectors.
  * PER_SECTOR 2: two views are the minimum to triangulate a line.
  * VIEW_BUDGET 24 = 12 x 2. Each view keeps 23 partners (LIMAP pairs 20 neighbours), and a plane facade,
    visible over at most 180 deg (6 sectors), keeps 12 views (LIMAP needs 4).
  * SAME_CENTRE_M 1 mm: views rendered from one panorama share an exact centre (zero baseline).

docs/research/line-edges-view-budget.md has the derivation. A list of VIEW_BUDGET items or fewer is returned
unchanged, so small scenes see no difference. Standard library only.
"""
import math

SECTOR_DEG = 30.0
N_SECTORS = int(round(360.0 / SECTOR_DEG))          # 12
PER_SECTOR = 2
VIEW_BUDGET = N_SECTORS * PER_SECTOR                 # 24
SAME_CENTRE_M = 1e-3


def azimuth_deg(camera_xy, centre_xy):
    """Azimuth of the camera around the building centre, degrees in [0, 360)."""
    dx = float(camera_xy[0]) - float(centre_xy[0])
    dy = float(camera_xy[1]) - float(centre_xy[1])
    return math.degrees(math.atan2(dy, dx)) % 360.0


def sector_of(az_deg):
    return int(math.floor((float(az_deg) % 360.0) / SECTOR_DEG)) % N_SECTORS


def _same_place(a, b, tol=SAME_CENTRE_M):
    if a is None or b is None:
        return False
    return math.sqrt(sum((float(x) - float(y)) ** 2 for x, y in zip(a, b))) < tol


def select(items, budget=VIEW_BUDGET, name=lambda it: it["name"], az=lambda it: it["az"],
           score=lambda it: it["score"], centre=lambda it: it.get("centre")):
    """At most `budget` of `items`, in the caller's order.

    budget or fewer items -> the same list. Otherwise round-robin over azimuth sectors (fixed order, sector 0 first):
    each pass takes the best-scoring item left in every sector, preferring one whose centre is not already chosen.
    Ties break by name. No randomness.
    """
    items = list(items)
    budget = int(budget)
    if budget <= 0 or len(items) <= budget:
        return items
    sectors = {}
    for idx, it in enumerate(items):
        sectors.setdefault(sector_of(az(it)), []).append(idx)
    for s in sectors:
        sectors[s].sort(key=lambda i: (-float(score(items[i])), str(name(items[i]))))
    chosen, centres = [], []
    while len(chosen) < budget:
        progressed = False
        for s in sorted(sectors):
            if len(chosen) >= budget:
                break
            pool = sectors[s]
            if not pool:
                continue
            pick = next((i for i in pool if not any(_same_place(centre(items[i]), c) for c in centres)), pool[0])
            pool.remove(pick)
            chosen.append(pick)
            centres.append(centre(items[pick]))
            progressed = True
        if not progressed:
            break
    keep = set(chosen)
    return [it for i, it in enumerate(items) if i in keep]
