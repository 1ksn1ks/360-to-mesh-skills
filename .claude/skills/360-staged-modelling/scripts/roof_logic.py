"""roof_logic.py - "would a builder build it like this?" rules for ONE building, run INSIDE Blender.

Imported by mesh_check.py (which feeds it the evaluated, world-space meshes). Every rule is geometric and
deterministic, so a FAIL always names the parts and the measured numbers. Prior art for the idea: CityGML / LoD2
plausibility checks (CityDoctor, Alam et al. 2013) and val3dity (geometry only); none of them reads a .blend.

Which part is what (by object name, then material name; a custom property overrides):
  roof surface   name contains "roof", or its material does, and it is not a roof detail
                 (rib, seam, batten, cap, ridge, verge, fascia, gutter, trim, flashing, chimney, vent, pipe, ...)
  roof cover     name contains "tile(s)" (tile courses on top of a roof slab): used as the roof surface only
                 when the building has no roof surface, because stepped tile rows are not the roof plane
  wall           name contains wall, gable, facade, shell, body, pier, pillar, column or post
  annex volume   name contains annex, wing, extension, lean(-to), porch, garage, shed, carport, canopy
  custom property "part_role" = roof | cover | detail | wall | other  forces the role.

Rules (key: what makes it FAIL; tolerances are mesh_check options)
  ridge     two opposite roof planes that are meant to meet (top edges within 1 m) do not both end ON their common
            ridge line (the intersection of the two planes): gap, step or overshoot > --ridge-m (0.02 m)
  pitch     the two planes of such a ridge differ in pitch by more than --pitch-deg (1.5 deg)
  level     a ridge is not horizontal, a wall face leans, or the top of a cap / coping / parapet / sill is not
            level, by more than --level-deg (1.0 deg). Low-slope and flat roofs are NOT failed for their fall
            (mono-pitch and drainage falls are real); a tipped building shows in its walls, ridges and copings.
  eave      the eave overhang beyond the outermost support (wall or post reaching up to the eave) differs between
            the two sides of one ridge by more than --overhang-m (0.05 m), or one side has no overhang at all.
            Equal eave HEIGHT is not required: a barn outshot runs one side lower.
  gable     a gable wall's apex is more than --peak-m (0.05 m) from the ridge above it, its rakes leave a gap
            under the roof larger than --gap-m (0.05 m), or the wall pokes out through the roof surface
  stretch   a roof or roof detail reaches more than --stretch-m (1.5 m) beyond the footprint of everything that is
            not roof (walls, posts, annexes, decks; site ground excluded), or any part is longer in plan than 1.5x
            the footprint diagonal (a part dragged out of the building)
  overlap   an annex volume reaches more than --overlap-m (0.05 m) INTO the main volume (walls through walls)
  mirror    handed pairs (<name>_L/_R, _left/_right, or custom property "mirror_of" = other object) or the two gable
            walls under one ridge differ in size or height by more than --mirror-m (0.05 m). Compass names
            (_N/_S, _E/_W) say where a part is, not that it is symmetric, so they are not paired.
  downpipe  a downpipe ends more than --pipe-m (0.15 m) above the ground/base next to it, or more than 0.5 m (a
            swan neck under the eave) from any gutter, or the building has downpipes and no gutter

Deliberate exceptions: give the object a custom property "logic_exempt" = "pitch: saltbox in photo 00123; eave: ..."
(rule key, colon, the reason). An exempt object never fails that rule, and every exemption is printed in the report.
"""
import math
import re

from mathutils import Vector
from mathutils.bvhtree import BVHTree

ROOF_RX = re.compile(r"roof", re.I)
COVER_RX = re.compile(r"(^|_)tiles?(_|$|\.)", re.I)
CAP_RX = re.compile(r"(^|_)(caps?|coping|parapet|attic|sill)(_|$|\d|\.)", re.I)
DETAIL_RX = re.compile(r"rib|seam|batten|cap(_|$|\.)|ridge|verge|fascia|gutter|trim|flash|snow|vent|chimney|pipe|"
                       r"dormer|window|skylight|solar|antenna|cross|bulk|rail|board|cable|ladder", re.I)
WALL_RX = re.compile(r"wall|gable|facade|shell|body|pier|pillar|column|post", re.I)
ANNEX_RX = re.compile(r"annex|wing|extension|lean|porch|garage|shed|carport|canopy", re.I)
GROUND_RX = re.compile(r"floor|ground|terrain|plinth|deck|pavement|paving|base|step", re.I)
SITE_RX = re.compile(r"ground|terrain|site|lawn|grass", re.I)
PIPE_RX = re.compile(r"down_?pipe|rain_?pipe|(^|_)pipe(_|\d|$)", re.I)
GUTTER_RX = re.compile(r"gutter", re.I)
SIDE_RX = re.compile(r"^(.*?)(?:_)(l|r|left|right)(\d*)$", re.I)
PARTNER = {"l": "r", "r": "l", "left": "right", "right": "left"}
RULES = ("ridge", "pitch", "level", "eave", "gable", "stretch", "overlap", "mirror", "downpipe")
DEFAULTS = {"ridge_m": 0.02, "pitch_deg": 1.5, "level_deg": 1.0, "overhang_m": 0.05, "peak_m": 0.05, "gap_m": 0.05,
            "stretch_m": 1.5, "overlap_m": 0.05, "mirror_m": 0.05, "pipe_m": 0.15}


def base_name(name):
    return re.sub(r"\.\d{3}$", "", name)


def parse_exempt(text):
    """'pitch: saltbox; eave: reason' -> {'pitch': 'saltbox', 'eave': 'reason'} (unknown keys kept, reported)."""
    out = {}
    for chunk in re.split(r"[;\n]", str(text or "")):
        if ":" in chunk:
            k, v = chunk.split(":", 1)
            if k.strip():
                out[k.strip().lower()] = v.strip()
    return out


class Part:
    """one renderable mesh object of the building, in world space."""

    def __init__(self, name, verts, polys, mats=(), props=None):
        props = props or {}
        self.name, self.verts, self.polys = name, [Vector(v) for v in verts], [tuple(p) for p in polys]
        self.mats = " ".join(mats).lower()
        self.exempt = parse_exempt(props.get("logic_exempt"))
        self.mirror_of = str(props.get("mirror_of") or "")
        role = str(props.get("part_role") or "").lower()
        low = base_name(name).lower()
        if role:
            self.role = role
        elif DETAIL_RX.search(low):
            self.role = "detail"
        elif ROOF_RX.search(low) or (ROOF_RX.search(self.mats) and not WALL_RX.search(low) and not COVER_RX.search(low)):
            self.role = "roof"
        elif COVER_RX.search(low):
            self.role = "cover"
        elif WALL_RX.search(low):
            self.role = "wall"
        else:
            self.role = "other"
        self.annex = bool(ANNEX_RX.search(low))
        self.lo = Vector([min(v[k] for v in self.verts) for k in range(3)]) if self.verts else Vector((0, 0, 0))
        self.hi = Vector([max(v[k] for v in self.verts) for k in range(3)]) if self.verts else Vector((0, 0, 0))
        self._tree = None

    @property
    def tree(self):
        if self._tree is None:
            self._tree = BVHTree.FromPolygons(self.verts, self.polys, epsilon=0.0)
        return self._tree

    def is_exempt(self, rule):
        return rule in self.exempt


# ----------------------------------------------------------------------------- planes
def poly_plane(verts, poly):
    """Newell normal (unit), area and centre of one polygon."""
    n = Vector((0.0, 0.0, 0.0))
    c = Vector((0.0, 0.0, 0.0))
    for i, a in enumerate(poly):
        p, q = verts[a], verts[poly[(i + 1) % len(poly)]]
        n.x += (p.y - q.y) * (p.z + q.z)
        n.y += (p.z - q.z) * (p.x + q.x)
        n.z += (p.x - q.x) * (p.y + q.y)
        c += p
    area = n.length / 2.0
    return (n.normalized() if area > 1e-12 else n), area, c / max(1, len(poly))


class Plane:
    """coplanar polygons of one part (a roof face, a wall face): normal, area, vertices."""

    def __init__(self, part, normal, d):
        self.part, self.n, self.d, self.area, self.idx = part, normal, d, 0.0, set()

    def finish(self):
        self.pts = [self.part.verts[i] for i in self.idx]
        self.zmin = min(p.z for p in self.pts)
        self.zmax = max(p.z for p in self.pts)
        h = Vector((-self.n.x, -self.n.y, 0.0))               # horizontal direction in which the plane RISES
        self.h = h.normalized() if h.length > 1e-9 else Vector((1.0, 0.0, 0.0))
        self.ax = Vector((-self.h.y, self.h.x, 0.0))          # strike (ridge) direction
        self.pitch = math.degrees(math.acos(max(-1.0, min(1.0, abs(self.n.z)))))
        self.top = [p for p in self.pts if p.z >= self.zmax - 0.03]
        self.eave = [p for p in self.pts if p.z <= self.zmin + 0.03]
        return self

    def span(self, pts, ax=None):
        ax = ax or self.ax
        t = [p.dot(ax) for p in pts]
        return min(t), max(t)


def upper_surface(part, c):
    """True if the polygon at c faces up: a ray straight up from just above it crosses the part's own surface an even
    number of times (it leaves no solid). Face winding is not trusted: an inside-out slab still reads right."""
    n, p = 0, c + Vector((0, 0, 1e-4))
    for _ in range(64):
        hit = part.tree.ray_cast(p, Vector((0, 0, 1)), 1e4)
        if hit[0] is None:
            break
        n += 1
        p = hit[0] + Vector((0, 0, 1e-4))
    return n % 2 == 0


def planes_of(part, min_area=0.5):
    """cluster the part's polygons by plane equation (tile rows split into many faces still form one plane).
    Normals of non-vertical polygons are turned to point out of the solid (up for a top face, down for a soffit)."""
    if part.__dict__.get("_planes", {}).get(min_area) is not None:
        return part._planes[min_area]
    out = []
    for poly in part.polys:
        if len(poly) < 3:
            continue
        n, area, c = poly_plane(part.verts, poly)
        if area < 1e-6:
            continue
        if abs(n.z) > 0.05 and (n.z > 0) != upper_surface(part, c):
            n = -n
        d = n.dot(c)
        for pl in out:
            if pl.n.dot(n) > 0.9962 and abs(pl.d - d) < 0.03:      # within 5 deg and 3 cm
                break
        else:
            pl = Plane(part, n.copy(), d)
            out.append(pl)
        pl.area += area
        pl.idx.update(poly)
    res = [pl.finish() for pl in out if pl.area >= min_area]
    part.__dict__.setdefault("_planes", {})[min_area] = res
    return res


def sloped(pl):
    """a roof plane: faces up at 5..75 deg AND runs at least 0.6 m down the slope (not a slab's end face)."""
    if not 0.26 < pl.n.z < 0.9962:
        return False
    s = [p.dot(pl.h) for p in pl.pts]
    return math.hypot(max(s) - min(s), pl.zmax - pl.zmin) >= 0.6


# ----------------------------------------------------------------------------- ridges
def ridge_line(A, B):
    """point and unit direction of the intersection line of planes A and B (None if parallel)."""
    u = A.n.cross(B.n)
    if u.length < 1e-6:
        return None
    u.normalize()
    # point: solve A.n.p = A.d, B.n.p = B.d, u.p = u.(centre)
    c = (sum(A.pts, Vector()) / len(A.pts) + sum(B.pts, Vector()) / len(B.pts)) / 2
    m = [A.n, B.n, u]
    rhs = [A.d, B.d, u.dot(c)]
    det = m[0].dot(m[1].cross(m[2]))
    if abs(det) < 1e-9:
        return None
    p = (rhs[0] * m[1].cross(m[2]) + rhs[1] * m[2].cross(m[0]) + rhs[2] * m[0].cross(m[1])) / det
    return p, u


def dist_to_line(p, o, u):
    w = p - o
    return (w - u * w.dot(u)).length


def ridge_pairs(roof_planes):
    """opposite sloped roof planes whose top edges are meant to meet (within 1 m), best partner each."""
    cands = []
    for i, A in enumerate(roof_planes):
        for B in roof_planes[i + 1:]:
            if A.h.dot(B.h) > -0.97:
                continue
            ta, tb = A.span(A.top, A.ax), B.span(B.top, A.ax)
            la, lb = ta[1] - ta[0], tb[1] - tb[0]
            if min(la, lb) < 0.5:                                    # hip triangles: apex points, no ridge edge
                continue
            ov = min(ta[1], tb[1]) - max(ta[0], tb[0])
            if ov < 0.5 * min(la, lb):
                continue
            sa = sum(p.dot(A.h) for p in A.top) / len(A.top)
            sb = sum(p.dot(A.h) for p in B.top) / len(B.top)
            gap_h, gap_z = abs(sa - sb), abs(A.zmax - B.zmax)
            if gap_h > 1.0 or gap_z > 1.0:
                continue
            cands.append((gap_h + gap_z, A, B, (max(ta[0], tb[0]), min(ta[1], tb[1]))))
    cands.sort(key=lambda c: c[0])
    used, out = set(), []
    for _s, A, B, ov in cands:
        if id(A) in used or id(B) in used:
            continue
        used.update((id(A), id(B)))
        out.append((A, B, ov))
    return out


# ----------------------------------------------------------------------------- the checks
class Checker:
    def __init__(self, parts, opts=None):
        self.o = dict(DEFAULTS)
        self.o.update({k: v for k, v in (opts or {}).items() if v is not None})
        self.parts = [p for p in parts if p.verts and p.polys]
        self.fails, self.exempted, self.info = [], [], {"ridges": [], "gables": [], "flat_roofs": []}

    def fail(self, rule, parts, msg):
        ex = [p for p in parts if p.is_exempt(rule)]
        if ex:
            self.exempted.append({"rule": rule, "parts": [p.name for p in parts], "reason": ex[0].exempt[rule],
                                  "would_fail": msg})
            return
        self.fails.append({"rule": rule, "parts": [p.name for p in parts], "msg": msg})

    # -- footprint
    def footprint(self):
        bear = [p for p in self.parts if p.role in ("wall", "other") and not SITE_RX.search(base_name(p.name))]
        if not bear:
            return None
        lo = Vector([min(p.lo[k] for p in bear) for k in range(3)])
        hi = Vector([max(p.hi[k] for p in bear) for k in range(3)])
        return lo, hi

    def run(self):
        roofs = [p for p in self.parts if p.role == "roof"] or [p for p in self.parts if p.role == "cover"]
        walls = [p for p in self.parts if p.role == "wall"]
        roof_planes = [pl for r in roofs for pl in planes_of(r, 1.0) if sloped(pl)]
        pairs = ridge_pairs(roof_planes)
        self.check_ridges(pairs, walls)
        self.check_level(roofs, walls)
        self.check_gables(pairs, roofs, walls)
        self.check_gable_pairs()
        self.check_stretch()
        self.check_overlap()
        self.check_mirror()
        self.check_downpipes()
        return self.fails

    def check_ridges(self, pairs, walls):
        o = self.o
        for A, B, ov in pairs:
            rl = ridge_line(A, B)
            if rl is None:
                continue
            p0, u = rl
            sr = p0.dot(A.h)
            worst = 0.0
            for P in (A, B):
                for v in P.top:
                    if ov[0] - 0.05 <= v.dot(A.ax) <= ov[1] + 0.05:
                        worst = max(worst, dist_to_line(v, p0, u))
            slope = math.degrees(math.asin(min(1.0, abs(u.z))))
            rec = {"planes": [A.part.name, B.part.name], "pitch": [round(A.pitch, 2), round(B.pitch, 2)],
                   "ridge_mismatch_m": round(worst, 3), "ridge_slope_deg": round(slope, 2),
                   "eave_z": [round(A.zmin, 3), round(B.zmin, 3)]}
            self.info["ridges"].append(rec)
            parts = sorted({A.part, B.part}, key=lambda p: p.name)
            if worst > o["ridge_m"]:
                self.fail("ridge", parts, f"roof planes of {A.part.name} / {B.part.name} do not meet on one ridge: "
                          f"a top edge is {worst * 100:.1f} cm off the common ridge line (gap, step or overshoot; "
                          f"max {o['ridge_m'] * 100:.0f} cm)")
            if abs(A.pitch - B.pitch) > o["pitch_deg"]:
                self.fail("pitch", parts, f"the two sides of one ridge have pitches {A.pitch:.1f} and {B.pitch:.1f} "
                          f"deg (max difference {o['pitch_deg']:g}); a symmetric gable has one pitch")
            if slope > o["level_deg"]:
                self.fail("level", parts, f"ridge of {A.part.name} / {B.part.name} slopes {slope:.2f} deg; ridges are "
                          f"built level (max {o['level_deg']:g})")
            rec["sr"], rec["p0"], rec["u"] = sr, p0, u
            rec["A"], rec["B"], rec["ov"] = A, B, ov
            self.check_overhang(A, B, ov, parts, rec)

    def supports(self):
        """walls, posts, pillars and columns: what carries the roof (doors, sills, frames and decks do not)."""
        if not hasattr(self, "_sup"):
            self._sup = [p for p in self.parts if p.role == "wall" and not SITE_RX.search(base_name(p.name))
                         and not GROUND_RX.search(base_name(p.name))]
        return self._sup

    def check_overhang(self, A, B, ov, parts, rec):
        """overhang of each eave beyond the outermost support under it, both sides of one ridge."""
        o = self.o
        if not A.eave or not B.eave:
            return
        res = []
        for P, sign in ((A, 1.0), (B, -1.0)):                       # A rises along +A.h, so its eave is at low s
            e = [p.dot(A.h) for p in P.eave]
            eave_s = min(e) if sign > 0 else max(e)
            zlim = P.zmin + 0.05
            ea = P.span(P.eave, A.ax)                              # the whole eave edge (a hip eave outruns its ridge)
            best = None
            for sp in self.supports():
                for v in sp.verts:
                    if v.z > zlim or v.z < P.zmin - 6.0:
                        continue
                    t = v.dot(A.ax)
                    if not (ea[0] - 0.3 <= t <= ea[1] + 0.3):
                        continue
                    s_ = v.dot(A.h)
                    if (s_ - eave_s) * sign < -0.05:                  # outside the eave line: not under this roof
                        continue
                    if best is None or (s_ - best) * sign < 0:
                        best = s_
            if best is None:
                return
            res.append((best - eave_s) * sign)
        rec["overhang_m"] = [round(r, 3) for r in res]
        if abs(res[0] - res[1]) > o["overhang_m"] or min(res) < 0.02:
            self.fail("eave", parts, f"eave overhang beyond the outermost wall/post: {res[0] * 100:.0f} cm on one side, "
                      f"{res[1] * 100:.0f} cm on the other (max difference {o['overhang_m'] * 100:.0f} cm, and every eave "
                      f"overhangs its wall)")

    def check_level(self, roofs, walls):
        o = self.o
        lim = math.sin(math.radians(o["level_deg"]))
        for w in walls:
            for pl in planes_of(w, 1.0):
                if abs(pl.n.z) < 0.26 and abs(pl.n.z) > lim:
                    self.fail("level", [w], f"wall face of {w.name} leans {math.degrees(math.asin(abs(pl.n.z))):.1f} deg "
                              f"(max {o['level_deg']:g}); walls are vertical")
                    break
        for r in roofs:                                              # reported, never failed (falls are real)
            for pl in planes_of(r, 2.0):
                if pl.n.z >= 0.9962:
                    tilt = math.degrees(math.acos(min(1.0, pl.n.z)))
                    self.info["flat_roofs"].append({"part": r.name, "slope_deg": round(tilt, 2), "area": round(pl.area, 1)})
        for c in self.parts:                                         # copings, caps, parapets, sills are laid level
            if not CAP_RX.search(base_name(c.name)) or c.role == "roof":
                continue
            for pl in planes_of(c, 0.05):
                if pl.n.z > 0.95:
                    tilt = math.degrees(math.acos(min(1.0, pl.n.z)))
                    if tilt > o["level_deg"]:
                        self.fail("level", [c], f"top of {c.name} slopes {tilt:.2f} deg (max {o['level_deg']:g}); caps, "
                                  f"copings, parapets and sills are laid level")
                        break

    def gable_faces(self, walls):
        """vertical wall faces whose top is an apex: (part, plane, apex, left end top, right end top)."""
        out = []
        for w in walls:
            for pl in planes_of(w, 0.5):
                if abs(pl.n.z) > 0.05:
                    continue
                ax = Vector((-pl.n.y, pl.n.x, 0.0)).normalized()
                ts = [p.dot(ax) for p in pl.pts]
                t0, t1 = min(ts), max(ts)
                if t1 - t0 < 1.0:
                    continue
                apex = max(pl.pts, key=lambda p: p.z)
                ta = apex.dot(ax)
                if ta - t0 < 0.3 or t1 - ta < 0.3:
                    continue
                endl = max((p for p in pl.pts if p.dot(ax) <= t0 + 0.02), key=lambda p: p.z)
                endr = max((p for p in pl.pts if p.dot(ax) >= t1 - 0.02), key=lambda p: p.z)
                if apex.z - max(endl.z, endr.z) < 0.4:
                    continue
                out.append((w, pl, apex, endl, endr, ax))
        return out

    def check_gables(self, pairs, roofs, walls):
        o = self.o
        if not roofs:
            return
        rverts = [v for r in roofs for v in r.verts]
        rpolys, base = [], 0
        for r in roofs:
            rpolys += [tuple(i + base for i in p) for p in r.polys]
            base += len(r.verts)
        rtree = BVHTree.FromPolygons(rverts, rpolys, epsilon=0.0)
        recs = [r for r in self.info["ridges"] if "p0" in r]
        seen = set()
        for w, pl, apex, endl, endr, ax in self.gable_faces(walls):
            key = (w.name, round(apex.x, 2), round(apex.y, 2))
            if key in seen:
                continue
            seen.add(key)
            # the ridge above this gable: its line passes over the apex (within 1 m) and its span reaches it
            best = None
            for r in recs:
                d = dist_to_line(Vector((apex.x, apex.y, 0)), Vector((r["p0"].x, r["p0"].y, 0)),
                                 Vector((r["u"].x, r["u"].y, 0)).normalized())
                t = apex.dot(r["A"].ax)
                if d < 1.0 and r["ov"][0] - 1.5 <= t <= r["ov"][1] + 1.5 and (best is None or d < best[0]):
                    best = (d, r)
            if best is not None:
                d, r = best
                parts = [w, r["A"].part] if r["A"].part is r["B"].part else [w, r["A"].part, r["B"].part]
                self.info["gables"].append({"wall": w.name, "apex_off_m": round(d, 3), "apex_z": round(apex.z, 3),
                                            "width": round(abs((endr - endl).dot(ax)), 3)})
                r.setdefault("gable_walls", []).append((w, apex.z, abs((endr - endl).dot(ax))))
                if d > o["peak_m"]:
                    self.fail("gable", parts, f"gable apex of {w.name} is {d * 100:.0f} cm beside the ridge "
                              f"(max {o['peak_m'] * 100:.0f} cm); the gable peak sits under the ridge")
            # rakes: points along the two sloped top edges must sit just under (or inside) the roof. The rake is the
            # boundary of the wall's top: a flush verge (roof edge in the wall's face plane, as at the back of a part-
            # cone apse) puts every probe on the roof's own edge, where a vertical ray grazes it. Each point is probed
            # inset 1 cm to both sides of the face (the same 1 cm the poke test allows) and the side under the roof
            # counts: the wall's top lies on one side of its face, and vertical faces carry no reliable inside/outside
            # orientation here. A roof that stops short of the face by more than 1 cm still leaves both probes bare.
            worst_gap, poke = 0.0, 0.0
            side = Vector((pl.n.x, pl.n.y, 0.0))
            side = side.normalized() * 0.01 if side.length > 1e-9 else Vector((0, 0, 0))
            for a, b in ((endl, apex), (apex, endr)):
                for k in range(1, 10):
                    pc = a.lerp(b, k / 10.0)
                    pk, g = min(self._rake_probe(rtree, pc + side), self._rake_probe(rtree, pc - side))
                    poke = max(poke, pk)
                    worst_gap = max(worst_gap, g)
            if worst_gap > o["gap_m"]:
                self.fail("gable", [w] + roofs, f"gap of {worst_gap * 100:.0f} cm between the top of gable {w.name} "
                          f"and the roof underside (max {o['gap_m'] * 100:.0f} cm)")
            if poke > 0.01:
                msg = ("part of its top has no roof above it" if poke >= 1.0 else
                       f"it pokes {poke * 100:.0f} cm out through the roof surface")
                self.fail("gable", [w] + roofs, f"gable {w.name} does not sit under the roof: {msg}")

    @staticmethod
    def _rake_probe(rtree, p):
        """(how far p pokes out through the roof top (1.0 = no roof above p at all), air gap from p up to the roof
        underside (0 inside a closed roof solid))."""
        hits, q = [], p + Vector((0, 0, 0.001))
        for _ in range(16):                                  # all roof surfaces straight above this point
            h = rtree.ray_cast(q, Vector((0, 0, 1)), 3.0)
            if h[0] is None:
                break
            hits.append(h[0].z - p.z)
            q = h[0] + Vector((0, 0, 1e-4))
        if not hits:
            return 1.0, 0.0
        down, q = 0, p + Vector((0, 0, 0.001))
        for _ in range(16):
            h = rtree.ray_cast(q, Vector((0, 0, -1)), 3.0)
            if h[0] is None:
                break
            down += 1
            q = h[0] - Vector((0, 0, 1e-4))
        gap = 0.0
        if len(hits) % 2 == 0 or down % 2 == 0:              # not inside a closed roof solid: an air gap
            gap = hits[0]                                    # (parity both ways: winding and open sheets ok)
        poke = 0.0
        top = rtree.ray_cast(p + Vector((0, 0, 20.0)), Vector((0, 0, -1)), 40.0)
        if top[0] is not None and top[0].z < p.z - 0.01:
            poke = p.z - top[0].z
        return poke, gap

    def check_gable_pairs(self):
        o = self.o
        for r in self.info["ridges"]:
            g = {}
            for w, z, width in r.get("gable_walls", []):
                g.setdefault(w.name, (w, z, width))
            if len(g) == 2:
                (wa, za, ba), (wb, zb, bb) = g.values()
                worst = max(abs(za - zb), abs(ba - bb))
                if worst > o["mirror_m"]:
                    self.fail("mirror", [wa, wb], f"the two gables under one ridge, {wa.name} and {wb.name}, differ by "
                              f"{worst * 100:.0f} cm in apex height or width (max {o['mirror_m'] * 100:.0f} cm)")

    def check_stretch(self):
        o = self.o
        fp = self.footprint()
        if fp is None:
            return
        lo, hi = fp
        diag = math.hypot(hi.x - lo.x, hi.y - lo.y)
        for p in self.parts:
            if SITE_RX.search(base_name(p.name)):
                continue
            size = math.hypot(p.hi.x - p.lo.x, p.hi.y - p.lo.y)
            if size > 1.5 * diag + 0.5:
                self.fail("stretch", [p], f"{p.name} is {size:.1f} m long in plan, the building footprint only "
                          f"{diag:.1f} m across: a part dragged out of the building")
                continue
            if p.role in ("roof", "detail") and ROOF_RX.search(base_name(p.name) + " " + p.mats):
                out = max(lo.x - p.lo.x, lo.y - p.lo.y, p.hi.x - hi.x, p.hi.y - hi.y)
                if out > o["stretch_m"]:
                    self.fail("stretch", [p], f"{p.name} reaches {out:.2f} m beyond the walls and posts "
                              f"(max {o['stretch_m']:g} m): stretched or misplaced")

    def check_overlap(self):
        o = self.o
        main = [p for p in self.parts if p.role in ("wall", "roof") and not p.annex]
        ann = [p for p in self.parts if p.role in ("wall", "roof") and p.annex]
        for a in ann:
            for m in main:
                if any(a.lo[k] > m.hi[k] or m.lo[k] > a.hi[k] for k in range(3)):
                    continue
                depth = 0.0
                for v in a.verts:
                    hit = m.tree.find_nearest(v)
                    if hit[0] is None:
                        continue
                    q, n = hit[0], hit[1]
                    if (v - q).dot(n) < 0 and self.inside(m, v):
                        depth = max(depth, (v - q).length)
                if depth > o["overlap_m"]:
                    self.fail("overlap", [a, m], f"{a.name} reaches {depth * 100:.0f} cm into {m.name} "
                              f"(max {o['overlap_m'] * 100:.0f} cm): volumes meet at a face, they do not pass "
                              f"through each other")

    @staticmethod
    def inside(part, v):
        """parity of +z ray hits: odd = inside a closed mesh."""
        n, p = 0, v + Vector((0, 0, 1e-4))
        for _ in range(64):
            hit = part.tree.ray_cast(p, Vector((0, 0, 1)), 1e4)
            if hit[0] is None:
                break
            n += 1
            p = hit[0] + Vector((0, 0, 1e-4))
        return n % 2 == 1

    def check_mirror(self):
        o = self.o
        by = {base_name(p.name).lower(): p for p in self.parts}
        done = set()
        for key, p in by.items():
            m = SIDE_RX.match(key)
            if p.mirror_of:
                other = by.get(base_name(p.mirror_of).lower())
            elif m:
                other = by.get(f"{m.group(1)}_{PARTNER[m.group(2).lower()]}{m.group(3)}")
            else:
                continue
            if other is None or other is p or (other.name, p.name) in done:
                continue
            done.add((p.name, other.name))
            da = sorted([p.hi.x - p.lo.x, p.hi.y - p.lo.y])
            db = sorted([other.hi.x - other.lo.x, other.hi.y - other.lo.y])
            dz = abs((p.hi.z - p.lo.z) - (other.hi.z - other.lo.z))
            top = abs(p.hi.z - other.hi.z)
            worst = max(abs(da[0] - db[0]), abs(da[1] - db[1]), dz, top)
            if worst > o["mirror_m"]:
                self.fail("mirror", [p, other], f"paired parts {p.name} / {other.name} differ by {worst * 100:.0f} cm "
                          f"in size or height (max {o['mirror_m'] * 100:.0f} cm); mirror one from the other")

    def check_downpipes(self):
        o = self.o
        pipes = [p for p in self.parts if PIPE_RX.search(base_name(p.name))
                 and (p.hi.z - p.lo.z) > 3 * max(p.hi.x - p.lo.x, p.hi.y - p.lo.y)]
        if not pipes:
            return
        gutters = [p for p in self.parts if GUTTER_RX.search(base_name(p.name))]
        bases = [p for p in self.parts if GROUND_RX.search(base_name(p.name))] or \
                [p for p in self.parts if p.role == "wall"]
        for pp in pipes:
            c = Vector(((pp.lo.x + pp.hi.x) / 2, (pp.lo.y + pp.hi.y) / 2, pp.lo.z))
            near = [v.z for b in bases for v in b.verts if math.hypot(v.x - c.x, v.y - c.y) < 1.5]
            if near:
                ground = max(near) if any(GROUND_RX.search(base_name(b.name)) for b in bases) else min(near)
                if pp.lo.z > ground + o["pipe_m"]:
                    self.fail("downpipe", [pp], f"downpipe {pp.name} ends {pp.lo.z - ground:.2f} m above the ground "
                              f"next to it (max {o['pipe_m']:g} m)")
            if not gutters:
                self.fail("downpipe", [pp], f"downpipe {pp.name} but the building has no gutter")
                continue
            gap = min(max(0.0, g.lo.x - pp.hi.x, pp.lo.x - g.hi.x) ** 2 + max(0.0, g.lo.y - pp.hi.y, pp.lo.y - g.hi.y) ** 2
                      + max(0.0, g.lo.z - pp.hi.z, pp.hi.z - g.hi.z - 0.05) ** 2 for g in gutters) ** 0.5
            if gap > 0.5:
                self.fail("downpipe", [pp], f"downpipe {pp.name} top is {gap:.2f} m from the nearest gutter "
                          f"(max 0.5 m, a swan neck under the eave)")


def check(parts, opts=None):
    """-> (failures [{rule, parts, msg}], exempted [...], info {...}) for one building."""
    c = Checker(parts, opts)
    c.run()
    for r in c.info["ridges"]:
        for k in ("sr", "p0", "u", "A", "B", "ov", "gable_walls"):
            r.pop(k, None)
    return c.fails, c.exempted, c.info
