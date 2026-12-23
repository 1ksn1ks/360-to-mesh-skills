"""support.py - one support rule for every building and, later, site objects.

Contact is by construction. The free numbers are the footprint (centre, yaw, length, width), the wall
height, the pitch and the overhang. Everything else is derived from what holds it up:

  * a wall base or a post bottom is the terrain height under that point (dem.npz, else bases.json)
  * the wall plate is that height plus the wall height, level, measured from the highest point
  * the roof underside meets the plate at the wall line, so a gap cannot be typed in

The LLM never chooses an absolute part position. ground_z is only the flat-site datum when no terrain
is loaded. The same functions seat a fence, a pole or a site wall.

The gate calls check_mesh as a backstop. A gap or an overlap larger than TOL_M between a part and its
support fails. So does roof or wall structure in the photos that the model silhouette does not cover,
and a detail part with evidence in fewer than two photos. No bpy here: mesh_check imports this inside
Blender, and the unit test imports it with numpy only.
"""
import json
import math
import os
import re
import sys

import numpy as np

TOL_M = 0.05
CELL_M = 0.5
NEAR_M = 0.5
COVER_FRAC = 0.04
COVER_MIN_PX = 8
MASK_LONG = 160
POINT_CAP = 6000
FRAME_CAP = 8
FRAME_CAP_OPEN = 12
MIN_COVER_POINTS = 30
COVER_NOT_RUN = "support: photo coverage not run"
OPEN_FILL = 0.85
OPEN_MIN_PX = 16

HEIGHT_KEYS = ("z", "ground_z", "eave_z", "ridge_z", "plate_z", "ze", "zr", "world_z", "location_z",
               "base_z", "top_z")
ANNEX_RX = re.compile(r"annex|wing|extension|lean|porch|garage|shed|carport|canopy", re.I)
BEARING_RX = re.compile(r"wall|gable|facade|shell|body|pier|pillar|column|post", re.I)
GROUND_RX = re.compile(r"wall|pier|pillar|column|post|fence|pole|plinth|facade|shell|body", re.I)
POST_RX = re.compile(r"post|pillar|column|pier", re.I)
SKIP_RX = re.compile(r"ground|terrain|floor|pavement|paving|lawn|grass", re.I)
ROOF_RX = re.compile(r"roof", re.I)
ROOF_SKIP_RX = re.compile(r"gutter|fascia|trim|flash|vent|chimney|downpipe|pipe|rib|seam|batten", re.I)
DETAIL_RX = re.compile(r"window|shutter|skylight|dormer|door|gate|opening", re.I)
EXEMPT_RX = re.compile(r"(?:^|;)\s*support\s*:\s*([^;]*)", re.I)


def absolute_keys(params, terrain=None):
    """Height keys the caller typed. ground_z alone is the flat-site datum when no terrain is loaded."""
    found = [k for k in HEIGHT_KEYS if k in (params or {})]
    if terrain is None:
        found = [k for k in found if k != "ground_z"]
    return found


def eave_z(plate, overhang, pitch_deg):
    """Underside of the roof at the eave edge. At the wall line (overhang 0) this is the plate."""
    return float(plate) - float(overhang) * math.tan(math.radians(float(pitch_deg)))


def ridge_z(plate, half_span, pitch_deg):
    """Underside of the roof at the ridge."""
    return float(plate) + float(half_span) * math.tan(math.radians(float(pitch_deg)))


def plate_z(bases, wall_h):
    """Level plate: wall_h above the highest terrain sample, so the uphill wall is wall_h and the rest is taller."""
    return max(float(b) for b in bases) + float(wall_h)


def footprint_xy(cx, cy, length, width, yaw_deg):
    """World (x, y) of the four footprint corners. Order: (-x,-y), (+x,-y), (+x,+y), (-x,+y) in the local frame.

    yaw matches Blender's Z rotation: x' = x cos - y sin, y' = x sin + y cos.
    """
    hl, hw = float(length) / 2.0, float(width) / 2.0
    yaw = math.radians(float(yaw_deg))
    c, s = math.cos(yaw), math.sin(yaw)
    out = []
    for x, y in ((-hl, -hw), (hl, -hw), (hl, hw), (-hl, hw)):
        out.append((float(cx) + x * c - y * s, float(cy) + x * s + y * c))
    return out


class Terrain(object):
    def __init__(self, dem, bases):
        self.dem = dem
        self.bases = list(bases or [])

    def height(self, x, y, building_id=None):
        z = sample_dem(self.dem, x, y) if self.dem is not None else None
        if z is None:
            z = base_height(self.bases, x, y, building_id)
        return z


def sample_dem(dem, x, y):
    """Bilinear height at (x, y). Cell centres are x0+(i+0.5)*G, y0+(j+0.5)*G. None on NaN or outside."""
    if dem is None:
        return None
    grid = dem["dem"]
    ny, nx = grid.shape
    g = float(dem["G"])
    if g <= 0:
        return None
    fx = (float(x) - float(dem["x0"])) / g - 0.5
    fy = (float(y) - float(dem["y0"])) / g - 0.5
    if fx < 0.0 or fy < 0.0 or fx > nx - 1 or fy > ny - 1:
        return None
    i0, j0 = int(math.floor(fx)), int(math.floor(fy))
    i1, j1 = min(i0 + 1, nx - 1), min(j0 + 1, ny - 1)
    tx, ty = fx - i0, fy - j0
    z00, z10 = float(grid[j0, i0]), float(grid[j0, i1])
    z01, z11 = float(grid[j1, i0]), float(grid[j1, i1])
    if not all(math.isfinite(z) for z in (z00, z10, z01, z11)):
        return None
    return ((1.0 - tx) * (1.0 - ty) * z00 + tx * (1.0 - ty) * z10
            + (1.0 - tx) * ty * z01 + tx * ty * z11)


def base_height(bases, x, y, building_id):
    """bases.json box that contains (x, y). With a building id, only that id; one box or none."""
    hit = []
    for b in bases or []:
        box = b.get("box") or []
        if len(box) != 4 or b.get("base_z") is None:
            continue
        x0, y0, x1, y1 = (float(v) for v in box)
        if x0 > x1:
            x0, x1 = x1, x0
        if y0 > y1:
            y0, y1 = y1, y0
        if x0 <= float(x) <= x1 and y0 <= float(y) <= y1:
            hit.append(b)
    if building_id:
        want = str(building_id).lower()
        hit = [b for b in hit if str(b.get("id", "")).lower() == want]
    if len(hit) != 1:
        return None
    return float(hit[0]["base_z"])


def footprint_box(terrain, building_id=None):
    """Union of bases.json boxes for this building, or None."""
    if terrain is None:
        return None
    boxes = []
    want = str(building_id).lower() if building_id else None
    for b in terrain.bases:
        if want and str(b.get("id", "")).lower() != want:
            continue
        box = b.get("box") or []
        if len(box) == 4:
            boxes.append([float(v) for v in box])
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def load_terrain(dem_path=None, bases_path=None):
    dem, bases = None, []
    if dem_path:
        z = np.load(dem_path, allow_pickle=True)
        dem = {"x0": float(np.asarray(z["x0"]).reshape(-1)[0]),
               "y0": float(np.asarray(z["y0"]).reshape(-1)[0]),
               "G": float(np.asarray(z["G"]).reshape(-1)[0]),
               "dem": np.asarray(z["dem"], float)}
    if bases_path:
        with open(bases_path, encoding="utf-8") as fh:
            doc = json.load(fh)
        bases = list(doc.get("bases") or [])
    if dem is None and not bases:
        return None
    return Terrain(dem, bases)


def seat_bases(xys, terrain, building_id=None):
    """Terrain height under each (x, y). None when any point has no height."""
    if terrain is None:
        return None
    out = []
    for x, y in xys:
        z = terrain.height(x, y, building_id)
        if z is None:
            return None
        out.append(float(z))
    return out


def post_span(x, y, terrain, top_z, building_id=None):
    """(bottom, top) of a post. bottom is the terrain; top is a derived plate or roof underside."""
    if terrain is None:
        raise ValueError("no terrain under post")
    z = terrain.height(x, y, building_id)
    if z is None:
        raise ValueError("no terrain under post")
    if float(top_z) < z - 1e-6:
        raise ValueError("post top is below the terrain")
    return float(z), float(top_z)


def _closed(bottom, top):
    """Closed solid from a 4-corner bottom ring to a 4-corner top ring. Winding is made outward by the caller."""
    v = list(bottom) + list(top)
    f = [(0, 1, 2), (0, 2, 3),
         (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0),
         (4, 7, 6, 5)]
    return v, f


def seated_box(hl, hw, bases, plate):
    """Wall box. bases are local heights at the four corners; plate is the local level top."""
    b, p = bases, float(plate)
    bot = [(-hl, -hw, b[0]), (hl, -hw, b[1]), (hl, hw, b[2]), (-hl, hw, b[3])]
    top = [(-hl, -hw, p), (hl, -hw, p), (hl, hw, p), (-hl, hw, p)]
    return _closed(bot, top)


def seated_lean(hl, hw, bases, plate, pitch_deg):
    """Mono-pitch walls: low eave at local -y is `plate`, high side rises with the pitch. bases are local."""
    hi = float(plate) + (2.0 * float(hw)) * math.tan(math.radians(float(pitch_deg)))
    b, p = bases, float(plate)
    bot = [(-hl, -hw, b[0]), (hl, -hw, b[1]), (hl, hw, b[2]), (-hl, hw, b[3])]
    top = [(-hl, -hw, p), (hl, -hw, p), (hl, hw, hi), (-hl, hw, hi)]
    return _closed(bot, top)


def seated_gable(hl, hw, bases, plate, ridge):
    """House-shaped wall solid: bottom on the four terrain corners, top follows the roof underside.

    The long-wall top is the level plate. The gable ends rise to `ridge`. All three are local heights
    (the caller adds the frame origin back). At y = ±hw the top is the plate, so the roof eave meets it.
    """
    b, p, r = bases, float(plate), float(ridge)
    v = [(-hl, -hw, b[0]), (hl, -hw, b[1]), (hl, hw, b[2]), (-hl, hw, b[3]),
         (-hl, -hw, p), (hl, -hw, p), (hl, hw, p), (-hl, hw, p),
         (-hl, 0.0, r), (hl, 0.0, r)]
    f = [(0, 1, 2), (0, 2, 3),
         (0, 4, 5, 1), (2, 6, 7, 3),
         (1, 5, 9), (1, 9, 6), (1, 6, 2),
         (0, 3, 7), (0, 7, 8), (0, 8, 4),
         (4, 8, 9, 5), (8, 7, 6, 9)]
    return v, f


def seated_strip(x0, x1, y0, y1, bases, z_y0, z_y1):
    """A four-sided volume. bases are local z at (x0,y0), (x1,y0), (x1,y1), (x0,y1). Tops are level along x."""
    b = bases
    bot = [(x0, y0, b[0]), (x1, y0, b[1]), (x1, y1, b[2]), (x0, y1, b[3])]
    top = [(x0, y0, z_y0), (x1, y0, z_y0), (x1, y1, z_y1), (x0, y1, z_y1)]
    return _closed(bot, top)


def box_mesh(x0, x1, y0, y1, z0, z1):
    bot = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)]
    top = [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    return _closed(bot, top)


def family_of(name):
    """'' is the main volume. An annex, lean-to, porch, shed or canopy is its own family."""
    return "annex" if ANNEX_RX.search(name or "") else ""


def exempt_reason(props):
    m = EXEMPT_RX.search(str((props or {}).get("logic_exempt") or ""))
    return m.group(1).strip() if m else None


def waiver_problem(name, props=None):
    """None when a 'support:' waiver can apply to this part, else why not.

    A waiver skips only the contact test, so it is valid only on a part that has one: a bearing part (wall,
    post, base) or a roof. A detail is checked by the two-photo evidence rule, which is never waived.
    """
    kind = detail_kind(name, props)
    if kind:
        return ("a {} has no contact test to waive, and the two-photo evidence rule cannot be waived: add a "
                "second photo (photo_index.py) or remove the part".format(kind))
    if not (is_base(name, props) or is_roof(name, props)):
        return "only a wall, post, base or roof has a contact test; this part has none to waive"
    return None


def _role(props):
    return str((props or {}).get("part_role") or "").lower()


def is_skipped(name, props=None):
    if _role(props) in ("roof", "wall", "post", "base", "window", "door", "opening", "detail"):
        return False
    return bool(SKIP_RX.search(name or ""))


def detail_kind(name, props=None):
    """window, door, opening, or detail. Gutters, fascia, ridges and trim are not details."""
    role = _role(props)
    if role in ("window", "door", "opening"):
        return role
    n = name or ""
    if ROOF_SKIP_RX.search(n) and role != "detail":
        return None
    if re.search(r"window|shutter|skylight|dormer", n, re.I):
        return "window"
    if re.search(r"(^|_)(doors?|gates?)(_|$|\d)", n, re.I):
        return "door"
    if re.search(r"opening", n, re.I):
        return "opening"
    if role == "detail":
        return "detail"
    return None


def is_roof(name, props=None):
    if _role(props) == "roof":
        return True
    if _role(props) in ("wall", "post", "base", "detail", "window", "door", "opening", "other"):
        return False
    if is_skipped(name, props) or ROOF_SKIP_RX.search(name or ""):
        return False
    return bool(ROOF_RX.search(name or ""))


def is_base(name, props=None):
    if is_roof(name, props) or is_skipped(name, props):
        return False
    role = _role(props)
    if role in ("wall", "post", "base"):
        return True
    if role in ("detail", "window", "door", "opening", "other"):
        return False
    if detail_kind(name, props):
        return False
    return bool(BEARING_RX.search(name or "") or GROUND_RX.search(name or ""))


def bears_on_roof(name, props=None):
    """A wall, gable or post the roof sits on. A fence or a pole does not hold a roof up."""
    if not is_base(name, props):
        return False
    role = _role(props)
    if role == "post":
        return True
    if role in ("wall", "base") and not POST_RX.search(name or ""):
        return bool(BEARING_RX.search(name or "")) or role == "wall"
    return bool(BEARING_RX.search(name or ""))


def sits_on_terrain(name, props=None):
    """A part whose bottom is the ground. A gable sits on the wall, not on the terrain."""
    if not is_base(name, props):
        return False
    role = _role(props)
    if role in ("wall", "post", "base"):
        return True
    return bool(GROUND_RX.search(name or ""))


def is_post(name, props=None):
    if _role(props) == "post":
        return True
    return bool(POST_RX.search(name or "")) and is_base(name, props)


def _as_verts(verts):
    return np.asarray(verts, float).reshape(-1, 3)


def iter_tris(verts, polys, roofs_only=False):
    v = _as_verts(verts)
    out = []
    for poly in polys or []:
        if len(poly) < 3:
            continue
        a = v[poly[0]]
        for k in range(1, len(poly) - 1):
            b, c = v[poly[k]], v[poly[k + 1]]
            n = np.cross(b - a, c - a)
            if float(np.dot(n, n)) < 1e-16:
                continue
            if roofs_only and abs(float(n[2])) < 1e-6:
                continue
            out.append((a, b, c))
    return out


def bary_z(a, b, c, x, y):
    """Height of triangle abc at (x, y), or None when the point is outside. Inside test is generous."""
    v0x, v0y = float(c[0] - a[0]), float(c[1] - a[1])
    v1x, v1y = float(b[0] - a[0]), float(b[1] - a[1])
    v2x, v2y = float(x) - float(a[0]), float(y) - float(a[1])
    dot00 = v0x * v0x + v0y * v0y
    dot01 = v0x * v1x + v0y * v1y
    dot02 = v0x * v2x + v0y * v2y
    dot11 = v1x * v1x + v1y * v1y
    dot12 = v1x * v2x + v1y * v2y
    den = dot00 * dot11 - dot01 * dot01
    if abs(den) < 1e-14:
        return None
    u = (dot11 * dot02 - dot01 * dot12) / den
    v = (dot00 * dot12 - dot01 * dot02) / den
    if u < -1e-4 or v < -1e-4 or u + v > 1.0 + 1e-4:
        return None
    return float(a[2]) + u * float(c[2] - a[2]) + v * float(b[2] - a[2])


def hit_zs(tris, x, y):
    hits = []
    for a, b, c in tris:
        z = bary_z(a, b, c, x, y)
        if z is not None:
            hits.append(z)
    return hits


def bearing_error(z, hits, tol):
    """None when this support top meets a covering roof. Else ('gap'|'overlap', metres).

    min(hits) is the underside. A support top inside the slab is an overlap. A roof that is entirely
    below the support is a gap (the two do not meet).
    """
    if not hits:
        return None
    lo, hi = min(hits), max(hits)
    if abs(lo - z) <= tol:
        return None
    if lo > z + tol:
        return ("gap", lo - z)
    if hi < z - tol:
        return ("gap", z - hi)
    return ("overlap", z - lo)


def envelope(verts, mode, cell=CELL_M):
    """One vertex per plan cell: the highest (mode max) or lowest (mode min), keeping that vertex's own xy."""
    best = {}
    for v in _as_verts(verts):
        key = (int(math.floor(float(v[0]) / cell)), int(math.floor(float(v[1]) / cell)))
        cur = best.get(key)
        z = float(v[2])
        if cur is None or (mode == "max" and z > cur[2]) or (mode == "min" and z < cur[2]):
            best[key] = (float(v[0]), float(v[1]), z)
    return list(best.values())


def bottom_samples(verts, polys):
    """Underside at each vertex xy: the lowest triangle a vertical line meets there.

    A ridge vertex sits in its own plan cell, metres above the base. The line through
    it also meets the base, and that lower hit is the sample. Vertices within 1 mm in
    plan are one sample. 1 mm names the same point; it is not a contact tolerance.
    Samples stay at their own xy. Folding them into a plan cell would hide a raised
    corner that shares a cell with a corner on the ground.
    """
    tris = iter_tris(verts, polys, False)
    best = {}
    for v in _as_verts(verts):
        x, y = float(v[0]), float(v[1])
        hits = hit_zs(tris, x, y)
        if not hits:
            continue
        z = min(hits)
        key = (int(round(x * 1000.0)), int(round(y * 1000.0)))
        cur = best.get(key)
        if cur is None or z < cur[2]:
            best[key] = (x, y, z)
    return list(best.values())


def top_samples(verts, polys):
    """Top surface at each vertex xy: the highest non-vertical triangle of the part's own surface there.

    It mirrors bottom_samples. A wall's top face is often one quad with vertices only at its ends; a recessed
    opening pocket or a through opening adds vertices at its head height, under that face. The highest vertex
    in a plan cell (the old envelope) was then the pocket head, and the roof above read as a gap of plate - head.
    A vertical line through the head vertex meets the top face, so the sample is the top. A wall whose top really
    is below the roof still samples that low top. Vertices within 1 mm in plan are one sample.
    Research: docs/research/shell-fit-and-infill-support.md (B3).
    """
    v = _as_verts(verts)
    tris = iter_tris(verts, polys, True)
    if tris:
        tri_arr = np.asarray(tris, float)
        lo = tri_arr[:, :, :2].min(axis=1) - 1e-6
        hi = tri_arr[:, :, :2].max(axis=1) + 1e-6
    best = {}
    for p in v:
        x, y = float(p[0]), float(p[1])
        key = (int(round(x * 1000.0)), int(round(y * 1000.0)))
        z = float(p[2])
        if tris:
            cand = np.flatnonzero((lo[:, 0] <= x) & (hi[:, 0] >= x) & (lo[:, 1] <= y) & (hi[:, 1] >= y))
            hits = hit_zs([tris[i] for i in cand], x, y)
            if hits:
                z = max(z, max(hits))
        cur = best.get(key)
        if cur is None or z > cur[2]:
            best[key] = (x, y, z)
    return list(best.values())


def _keep(record, kind, a, b, amount, x, y):
    key = (kind, a, b)
    prev = record.get(key)
    if prev is None or amount > prev[0]:
        record[key] = (amount, x, y)


def contact_failures(parts, terrain, building_id, tol):
    """Gap and overlap between a part and what holds it up. One worst value per pair.

    The base is the underside (bottom_samples). The roof meeting is the top surface at each vertex
    (top_samples), never a face centre: a face centre under a ridge sits in empty air.
    """
    roofs, bases = {}, []
    for part in parts:
        name, props = part["name"], part.get("props") or {}
        if is_roof(name, props):
            roofs.setdefault(family_of(name), []).append((name, iter_tris(part["verts"], part["polys"], True)))
        elif is_base(name, props):
            bases.append(part)
    record = {}
    for part in bases:
        name, props = part["name"], part.get("props") or {}
        fam = family_of(name)
        if sits_on_terrain(name, props):
            if terrain is None:
                pass
            else:
                for x, y, z in bottom_samples(part["verts"], part["polys"]):
                    ground = terrain.height(x, y, building_id)
                    if ground is None:
                        _keep(record, "missing", "terrain", name, 1.0, x, y)
                        continue
                    delta = z - ground
                    if delta > tol:
                        _keep(record, "gap", "terrain", name, delta, x, y)
                    elif delta < -tol:
                        _keep(record, "overlap", "terrain", name, -delta, x, y)
        if bears_on_roof(name, props) and fam in roofs:
            must_cover = is_post(name, props)
            for x, y, z in top_samples(part["verts"], part["polys"]):
                met, covered = False, False
                worst = None
                for roof_name, tris in roofs[fam]:
                    hits = hit_zs(tris, x, y)
                    if not hits:
                        continue
                    covered = True
                    err = bearing_error(z, hits, tol)
                    if err is None:
                        met = True
                        break
                    if worst is None or err[1] > worst[1][1]:
                        worst = (roof_name, err)
                if met:
                    continue
                if not covered:
                    if must_cover:
                        _keep(record, "nocover", fam or "roof", name, 1.0, x, y)
                    continue
                roof_name, (kind, amount) = worst
                _keep(record, kind, roof_name, name, amount, x, y)
    failures = []
    for (kind, a, b), (amount, x, y) in sorted(record.items(), key=lambda kv: (kv[0][2], kv[0][0], kv[0][1])):
        where = "({:.2f}, {:.2f})".format(x, y)
        if kind == "missing":
            failures.append("support: no terrain under {} at {}".format(b, where))
        elif kind == "nocover":
            failures.append("support: roof does not cover {} at {} (max {:.2f} m)".format(b, where, tol))
        else:
            failures.append("support: {} {:.2f} m between {} and {} at {} (max {:.2f} m)".format(
                kind, amount, a, b, where, tol))
    return failures


def dist_points_seg(points, a, b):
    ab = b - a
    den = float(np.dot(ab, ab))
    if den < 1e-16:
        return np.linalg.norm(points - a, axis=1)
    t = np.clip(((points - a) @ ab) / den, 0.0, 1.0)
    return np.linalg.norm(points - (a + t[:, None] * ab), axis=1)


def dist_points_tri(points, a, b, c):
    """Distance from each point to the triangle. Plane distance when the projection lands inside, else the edges."""
    ab, ac = b - a, c - a
    n = np.cross(ab, ac)
    nn = float(np.dot(n, n))
    edge = np.minimum(np.minimum(dist_points_seg(points, a, b), dist_points_seg(points, b, c)),
                      dist_points_seg(points, c, a))
    if nn < 1e-16:
        return edge
    ap = points - a
    d00, d01 = float(np.dot(ab, ab)), float(np.dot(ab, ac))
    d11 = float(np.dot(ac, ac))
    d20, d21 = ap @ ab, ap @ ac
    den = d00 * d11 - d01 * d01
    if abs(den) < 1e-16:
        return edge
    v = (d11 * d20 - d01 * d21) / den
    w = (d00 * d21 - d01 * d20) / den
    inside = (1.0 - v - w >= -1e-6) & (v >= -1e-6) & (w >= -1e-6)
    plane = np.abs(ap @ n) / math.sqrt(nn)
    return np.where(inside, plane, edge)


def near_mask(points, tris, tol):
    near = np.zeros(len(points), dtype=bool)
    if len(points) == 0 or not tris:
        return near
    pts = np.asarray(points, float)
    for a, b, c in tris:
        todo = ~near
        if not todo.any():
            break
        lo = np.minimum(np.minimum(a, b), c) - tol
        hi = np.maximum(np.maximum(a, b), c) + tol
        box = todo & np.all((pts >= lo) & (pts <= hi), axis=1)
        if not box.any():
            continue
        idx = np.flatnonzero(box)
        dist = dist_points_tri(pts[idx], a, b, c)
        near[idx[dist <= tol]] = True
    return near


def project(frame, xyz):
    """World points -> pixels and depth. OpenCV pinhole, the same convention as pflib.proj (not imported)."""
    x = np.asarray(xyz, float)
    single = x.ndim == 1
    if single:
        x = x.reshape(1, 3)
    w2c = np.asarray(frame["w2c"], float)
    pc = x @ w2c[:3, :3].T + w2c[:3, 3]
    z = pc[:, 2]
    zs = np.maximum(z, 1e-6)
    pix = np.stack((float(frame["fx"]) * pc[:, 0] / zs + float(frame["cx"]),
                    float(frame["fy"]) * pc[:, 1] / zs + float(frame["cy"])), 1)
    if single:
        return pix[0], float(z[0])
    return pix, z


def _frame_scale(frame):
    w, h = int(frame["W"]), int(frame["H"])
    scale = MASK_LONG / float(max(w, h, 1))
    return scale, max(1, int(round(h * scale))), max(1, int(round(w * scale)))


def _fill_tri(mask, scale, pix, depth):
    if np.any(np.asarray(depth, float) <= 0.0):
        return
    p = np.asarray(pix, float) * scale
    h, w = mask.shape
    x0 = max(0, int(math.floor(p[:, 0].min())))
    x1 = min(w - 1, int(math.ceil(p[:, 0].max())))
    y0 = max(0, int(math.floor(p[:, 1].min())))
    y1 = min(h - 1, int(math.ceil(p[:, 1].max())))
    if x1 < x0 or y1 < y0:
        return
    xs = np.arange(x0, x1 + 1)
    ys = np.arange(y0, y1 + 1)
    uu, vv = np.meshgrid(xs, ys)
    a, b, c = p
    den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    if abs(den) < 1e-8:
        return
    u = ((b[1] - c[1]) * (uu - c[0]) + (c[0] - b[0]) * (vv - c[1])) / den
    v = ((c[1] - a[1]) * (uu - c[0]) + (a[0] - c[0]) * (vv - c[1])) / den
    inside = (u >= -1e-4) & (v >= -1e-4) & (u + v <= 1.0 + 1e-4)
    mask[y0:y1 + 1, x0:x1 + 1] |= inside


def _dilate(mask, radius):
    r = int(math.ceil(radius))
    if r < 1 or not mask.any():
        return mask
    h, w = mask.shape
    out = mask.copy()
    ys, xs = np.where(mask)
    # A 0.5 m fringe is a few pixels on the reduced mask. Step so a large silhouette stays cheap.
    step = max(1, len(xs) // 4000)
    for y, x in zip(ys[::step], xs[::step]):
        out[max(0, y - r):min(h, y + r + 1), max(0, x - r):min(w, x + r + 1)] = True
    return out


def _raster_points(frame, pts):
    scale, mh, mw = _frame_scale(frame)
    mask = np.zeros((mh, mw), dtype=bool)
    if len(pts) == 0:
        return mask, scale
    pix, depth = project(frame, pts)
    ui = np.floor(pix[:, 0] * scale).astype(int)
    vi = np.floor(pix[:, 1] * scale).astype(int)
    ok = (depth > 0.0) & (ui >= 0) & (vi >= 0) & (ui < mw) & (vi < mh)
    mask[vi[ok], ui[ok]] = True
    return mask, scale


def _raster_model(frame, tris):
    scale, mh, mw = _frame_scale(frame)
    mask = np.zeros((mh, mw), dtype=bool)
    for a, b, c in tris:
        pix, depth = project(frame, np.stack((a, b, c)))
        _fill_tri(mask, scale, pix, depth)
    return mask, scale


def mask_miss(photo, model, frac=COVER_FRAC, min_px=COVER_MIN_PX):
    """True when the photo mask has a real area the model mask does not cover."""
    if photo is None or model is None or photo.shape != model.shape:
        return False, 0, 0.0
    miss = photo & ~model
    n, d = int(miss.sum()), int(photo.sum())
    if d <= 0:
        return False, 0, 0.0
    share = n / float(d)
    return (n >= min_px and share >= frac), n, share


def _crop_box(parts, footprint):
    if footprint is not None:
        x0, y0, x1, y1 = footprint
        return (x0 - 1.0, y0 - 1.0, x1 + 1.0, y1 + 1.0)
    xs, ys, zs = [], [], []
    for part in parts:
        if is_skipped(part["name"], part.get("props")):
            continue
        v = _as_verts(part["verts"])
        if len(v) == 0:
            continue
        xs.append(v[:, 0])
        ys.append(v[:, 1])
        zs.append(v[:, 2])
    if not xs:
        return None
    x = np.concatenate(xs)
    y = np.concatenate(ys)
    return (float(x.min()) - 2.0, float(y.min()) - 2.0, float(x.max()) + 2.0, float(y.max()) + 2.0)


def _min_base_z(parts):
    zs = []
    for part in parts:
        name, props = part["name"], part.get("props")
        if sits_on_terrain(name, props) or (is_base(name, props) and not is_skipped(name, props)):
            v = _as_verts(part["verts"])
            if len(v):
                zs.append(float(v[:, 2].min()))
    if not zs:
        for part in parts:
            if is_skipped(part["name"], part.get("props")):
                continue
            v = _as_verts(part["verts"])
            if len(v):
                zs.append(float(v[:, 2].min()))
    return min(zs) if zs else None


def _pick_frames(frames, openings):
    chosen, seen = [], set()
    for fr in frames or []:
        if len(chosen) >= FRAME_CAP:
            break
        chosen.append(fr)
        seen.add(id(fr))
    if openings:
        for key in openings:
            if len(chosen) >= FRAME_CAP_OPEN:
                break
            fr = frame_by_key(frames, key)
            if fr is not None and id(fr) not in seen:
                chosen.append(fr)
                seen.add(id(fr))
    return chosen


def cover_failures(parts, frames, points, footprint, near_parts=None, region=None):
    """Photo structure the model does not cover. Empty when every kept point is within NEAR_M of a triangle,
    or the unexplained pixels are under the fraction and the count.

    near_parts, when set, is what the distance test uses (ground included). The silhouette is `parts` only,
    so a ground plane cannot hide a missing roof. region(points) -> bool per point: which points are the object's
    (card_region); without it the footprint box, else the model's own box, decides.
    """
    if not frames or points is None:
        return [], []
    box = _crop_box(parts, footprint)
    z0 = _min_base_z(parts)
    if box is None or z0 is None:
        return [], ["support: no parts to compare with the photos"]
    pts = np.asarray(points, float).reshape(-1, 3)
    if region is None:
        x0, y0, x1, y1 = box
        keep = (pts[:, 0] >= x0) & (pts[:, 0] <= x1) & (pts[:, 1] >= y0) & (pts[:, 1] <= y1)
    else:
        keep = region(pts)
    kept = pts[keep & (pts[:, 2] > z0 + NEAR_M)]
    if len(kept) > POINT_CAP:                # after the crop: a cap on the whole scene leaves few points on the object
        kept = kept[::int(math.ceil(len(kept) / float(POINT_CAP)))]
    if len(kept) < MIN_COVER_POINTS:
        return [], ["{}: only {} photo points on the object".format(COVER_NOT_RUN, len(kept))]
    tris_near = []
    for part in (parts if near_parts is None else near_parts):
        tris_near.extend(iter_tris(part["verts"], part["polys"], False))
    far = kept[~near_mask(kept, tris_near, NEAR_M)]
    if len(far) == 0:
        return [], []
    tris = []
    for part in parts:
        if is_skipped(part["name"], part.get("props")):
            continue
        tris.extend(iter_tris(part["verts"], part["polys"], False))
    worst = None
    for fr in _pick_frames(frames, None):
        photo, _scale = _raster_points(fr, kept)
        model, scale = _raster_model(fr, tris)
        depth = float(np.median(project(fr, kept)[1]))
        if depth > 0:
            radius = NEAR_M * float(fr["fx"]) / depth * scale
            model = _dilate(model, radius)
        hit, n, share = mask_miss(photo, model)
        if hit and (worst is None or share > worst[0]):
            worst = (share, n)
    if worst is None:
        return [], []
    return ["support: photo structure not covered ({:.0%}, {} px)".format(worst[0], worst[1])], []


def load_frames(path):
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    rows = doc.get("frames") if isinstance(doc, dict) else doc
    out = []
    for f in rows or []:
        if not isinstance(f, dict) or "c2w" not in f:
            continue
        c2w = np.asarray(f["c2w"], float)
        item = dict(f)
        item["w2c"] = np.linalg.inv(c2w)
        item["W"] = int(f.get("width") or f.get("w") or 0)
        item["H"] = int(f.get("height") or f.get("h") or 0)
        out.append(item)
    return out


def _outline_fit():
    """The 360-outline-fit scripts on sys.path (numpy only: this runs inside Blender too)."""
    path = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "360-outline-fit",
                                         "scripts"))
    if path not in sys.path:
        sys.path.append(path)


def load_points(path):
    """N x 3 points of a .ply, .npz, .npy or text cloud: pf_fit's own reader."""
    _outline_fit()
    import pflib
    return pflib.load_points(path)


def card_region(path):
    """region(points) from the volumes of structure.json, or None when the card has none."""
    _outline_fit()
    import sil_ref
    try:
        with open(path, encoding="utf-8") as fh:
            prisms, _why, _skipped = sil_ref.card_prisms(json.load(fh))
    except (OSError, ValueError):
        return None
    return (lambda pts: sil_ref.in_card(prisms, pts)) if prisms else None


def load_openings(path):
    """opening_dets.json (frames -> openings) or a photo-index-shaped opening_index.json."""
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    if not isinstance(doc, dict):
        return {}
    frames = doc.get("frames")
    if isinstance(frames, dict):
        out = {}
        for key, rec in frames.items():
            if isinstance(rec, dict):
                out[str(key)] = list(rec.get("openings") or [])
        return out
    out = {}
    for key, parts in doc.items():
        if not isinstance(parts, dict):
            continue
        dets = []
        for name, box in parts.items():
            kind = str(name).split("_", 1)[0]
            if isinstance(box, (list, tuple)) and len(box) >= 4:
                dets.append({"type": kind, "box": list(box)[:4]})
        if dets:
            out[str(key)] = dets
    return out


def load_index(path):
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    return doc if isinstance(doc, dict) else {}


def frame_by_key(frames, key):
    base = os.path.basename(str(key)).lower()
    stem = os.path.splitext(base)[0]
    for f in frames or []:
        name = str(f.get("name") or "").lower()
        file_ = os.path.basename(str(f.get("file") or "")).lower()
        if base in (name, file_) or stem in (name, os.path.splitext(name)[0], os.path.splitext(file_)[0]):
            return f
    return None


def _percent_box(frame, box):
    left, top, right, bot = (float(v) for v in box[:4])
    return (left / 100.0 * frame["W"], top / 100.0 * frame["H"],
            right / 100.0 * frame["W"], bot / 100.0 * frame["H"])


def _overlap(a, b):
    if a is None or b is None:
        return False
    il, it = max(a[0], b[0]), max(a[1], b[1])
    ir, ib = min(a[2], b[2]), min(a[3], b[3])
    return ir - il > 1.0 and ib - it > 1.0


def _part_box(frame, verts):
    pix, depth = project(frame, verts)
    ok = depth > 0.0
    if not np.any(ok):
        return None
    p = pix[ok]
    return (float(p[:, 0].min()), float(p[:, 1].min()), float(p[:, 0].max()), float(p[:, 1].max()))


def _compatible(kind, det_type):
    det = str(det_type or "").lower()
    if kind == "detail":
        return det in ("window", "door", "opening", "arch", "detail")
    if kind == "window":
        return det == "window"
    if kind == "door":
        return det == "door"
    if kind == "opening":
        return det in ("opening", "arch")
    return False


def _index_matches(name, key):
    a = re.sub(r"\.\d{3}$", "", str(name).lower())
    b = str(key).lower().split("/")[-1].replace("-", "_")
    return a == b or a.endswith("_" + b) or b.endswith("_" + a)


def _box_fraction(frame, tris, box):
    width, height = box[2] - box[0], box[3] - box[1]
    if width < 1.0 or height < 1.0:
        return 0.0
    n = 24
    xs = np.linspace(box[0] + 0.5 * width / n, box[2] - 0.5 * width / n, n)
    ys = np.linspace(box[1] + 0.5 * height / n, box[3] - 0.5 * height / n, n)
    uu, vv = np.meshgrid(xs, ys)
    mask = np.zeros(uu.shape, dtype=bool)
    for a, b, c in tris:
        pix, depth = project(frame, np.stack((a, b, c)))
        if np.any(depth <= 0.0):
            continue
        den = ((pix[1, 1] - pix[2, 1]) * (pix[0, 0] - pix[2, 0])
               + (pix[2, 0] - pix[1, 0]) * (pix[0, 1] - pix[2, 1]))
        if abs(float(den)) < 1e-6:
            continue
        u = ((pix[1, 1] - pix[2, 1]) * (uu - pix[2, 0]) + (pix[2, 0] - pix[1, 0]) * (vv - pix[2, 1])) / den
        v = ((pix[2, 1] - pix[0, 1]) * (uu - pix[2, 0]) + (pix[0, 0] - pix[2, 0]) * (vv - pix[2, 1])) / den
        mask |= (u >= -1e-4) & (v >= -1e-4) & (u + v <= 1.0 + 1e-4)
    return float(mask.mean()) if mask.size else 0.0


def evidence_failures(parts, frames, openings, photo_index):
    """A detail needs two photos. An 'opening' the model fills in two photos is a closed front.

    A door or a gate is modelled closed, so a door detection that overlaps the door is evidence, not a failure.
    """
    failures = []
    model_tris = []
    for part in parts:
        if not is_skipped(part["name"], part.get("props")):
            model_tris.extend(iter_tris(part["verts"], part["polys"], False))
    for part in parts:
        kind = detail_kind(part["name"], part.get("props"))
        if not kind:
            continue
        hits = set()
        for key, dets in (openings or {}).items():
            fr = frame_by_key(frames, key)
            if fr is None:
                continue
            pbox = _part_box(fr, part["verts"])
            for det in dets or []:
                box = det.get("box")
                if not box or not _compatible(kind, det.get("type")):
                    continue
                if _overlap(pbox, _percent_box(fr, box)):
                    hits.add(key)
                    break
        for key, named in (photo_index or {}).items():
            if key in hits or not isinstance(named, dict):
                continue
            if any(_index_matches(part["name"], nk) for nk in named):
                hits.add(key)
        if len(hits) < 2:
            failures.append("support: {} has evidence in {} photo(s); need 2".format(part["name"], len(hits)))
    filled = 0
    for key, dets in (openings or {}).items():
        fr = frame_by_key(frames, key)
        if fr is None:
            continue
        for det in dets or []:
            if str(det.get("type") or "").lower() != "opening" or not det.get("box"):
                continue
            box = _percent_box(fr, det["box"])
            if (box[2] - box[0]) * (box[3] - box[1]) < OPEN_MIN_PX:
                continue
            if _box_fraction(fr, model_tris, box) >= OPEN_FILL:
                filled += 1
                break
    if filled >= 2:
        failures.append("support: open front filled by the model in {} photos".format(filled))
    return failures


def check_mesh(parts, terrain=None, frames=None, points=None, openings=None, photo_index=None,
               building_id=None, tol=TOL_M, evidence=False, footprint=None, region=None, cover_note=None):
    """(failures, exempted, notes). failures are 'support: ...' lines. exempted is [{name, reason}].

    Roof contact always runs. Base contact runs only when terrain is loaded; otherwise a note.
    Cover runs when frames and points are passed; without them a note says it did not run. region: see cover_failures.
    cover_note (a reason) turns a coverage failure into a note: the model is unfinished, or nothing says which points
    are the object's (docs/research/honest-checks.md B1). Detail evidence runs only when evidence is true.
    A 'support:' waiver skips only that part's contact test. The part stays in the cover silhouette and in the
    evidence rule. A waiver on a part with no contact test (a detail, or neither a bearing part nor a roof) is a
    failure (waiver_problem). Research: docs/research/shell-fit-and-infill-support.md (B2).
    """
    use, near, exempted, invalid, waived = [], [], [], [], set()
    for part in parts or []:
        name, props = part["name"], part.get("props")
        reason = exempt_reason(props)
        if reason:
            bad = waiver_problem(name, props)
            if bad:
                invalid.append("support: waiver on {} is not allowed: {}; remove its 'support:' logic_exempt entry "
                               "and fix the part".format(name, bad))
            else:
                exempted.append({"name": name, "reason": reason})
                waived.add(name)
        near.append(part)
        if not is_skipped(name, props):
            use.append(part)
    notes = []
    if terrain is None:
        notes.append("support: base contact not run: no terrain file")
    failures = list(invalid)
    failures.extend(contact_failures([p for p in use if p["name"] not in waived], terrain, building_id, float(tol)))
    if frames and points is not None:
        extra, more = cover_failures(use, frames, points, footprint, near, region)
        (notes if cover_note else failures).extend("{} ({})".format(e, cover_note) if cover_note else e for e in extra)
        notes.extend(more)
    else:
        notes.append("{}: no {}".format(COVER_NOT_RUN, "solved photos" if not frames else "point cloud"))
    if evidence:
        if not openings and not photo_index:
            for part in use:
                if detail_kind(part["name"], part.get("props")):
                    failures.append("support: {} has evidence in 0 photo(s); need 2".format(part["name"]))
        else:
            failures.extend(evidence_failures(use, frames or [], openings or {}, photo_index or {}))
    return failures, exempted, notes
