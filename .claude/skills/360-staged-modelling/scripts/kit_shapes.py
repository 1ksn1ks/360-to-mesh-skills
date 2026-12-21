"""kit_shapes.py - walls and roof solids of the apex and cap kits as plain vertex/face lists (pure Python).

One source of truth for two consumers, so the Blender shell and the outline model are the same solid:
  roof_kit.py      (Blender) pyramid_house / cone_house / dome_house turn these lists into objects
  card_outline.py  (numpy)   turns them into pf_fit faces and named edges

    shapes(kind, v)                -> {"walls": (verts, faces), "roof": (verts, faces), "edges": [...],
                                       "round": bool, "top": z, "pitch_deg": [..], "outline": [(x, y)]}
    view_edges(kind, v, C, cut_h)  -> camera-dependent outline edges of round shafts and round cones
    wall_ring(kind, v)             -> (ring [(x, y)] CCW, back [bool per edge], inradius)

kind is "pyramid", "cone" or "dome"; v holds the card numbers (kit defaults filled):
  pyramid: length width wall_h roof_h eave_over slab
  cone:    radius sides arc_deg wall_h roof_h eave_over slab      (sides 0 = round, arc_deg < 360 = partial)
  dome:    radius sides wall_h cap_h bulge eave_over              (bulge 1 = dome, > 1 = onion)
Local frame: origin at the footprint centre (the axis) on the ground, x along yaw. z = 0 is the part's ground.
radius is the distance from the axis to the wall faces (apothem of an N-gon, radius of a circle).

Geometry (docs/research/roof-kit-primitives.md, section 3):
  apex roof  underside through the wall line at the plate and through the apex roof_h above it; eave outline = the
             wall outline scaled about the apex by lam = 1 + eave_over / inradius (facets stay planar, eave level);
             top = underside + slab / cos(pitch over the nearest wall), vertical
  partial    the arc's vertices plus the axis; the back faces are vertical and the back wall rises to the apex
  dome cap   closed solid from the plate up: r(s) = R sqrt(1 - s^2) (1 + (bulge - 1) sin(pi s)), R = radius + eave_over
Segments: ROUND_SEG 24 (chord sagitta 0.0086 r: under the card's 0.12 m inlier distance up to r = 14 m),
DOME_RINGS 8 (the sagitta of an 11.25 deg arc is 0.5 % of R).
"""
import math

ROUND_SEG = 24
DOME_RINGS = 8
KINDS = ("pyramid", "cone", "dome")
# kit defaults: the same as roof_kit.pyramid_house / cone_house / dome_house, which from_card calls with the card's
# own values where it has them. card_outline and card_check read them from here.
KIT_DEFAULTS = {"pyramid": {"eave_over": 0.35, "slab": 0.15},
                "cone": {"eave_over": 0.35, "slab": 0.15, "sides": 0, "arc_deg": 360.0},
                "dome": {"eave_over": 0.0, "sides": 0, "bulge": 1.0}}
REQUIRED = {"pyramid": ("length", "width", "wall_h", "roof_h"), "cone": ("radius", "wall_h", "roof_h"),
            "dome": ("radius", "wall_h", "cap_h")}


def kind_of(kit):
    """'building.cone' -> 'cone' (None for a kit this module does not build)."""
    k = str(kit or "").split(".", 1)[-1]
    return k if k in KINDS else None


def values(kind, params):
    """kit defaults filled from the card params (KeyError for a missing required number)."""
    v = dict(KIT_DEFAULTS[kind])
    v.update({k: float(params[k]) for k in KIT_DEFAULTS[kind] if params.get(k) is not None})
    v.update({k: float(params[k]) for k in REQUIRED[kind]})
    return v


def _sides(v):
    try:
        n = int(round(float(v.get("sides") or 0)))
    except (TypeError, ValueError):
        n = 0
    return n if n >= 3 else 0


def wall_ring(kind, v):
    """(ring [(x, y)] CCW, back [edge i -> i+1 is a back face], inradius) of the wall footprint."""
    if kind == "pyramid":
        hl, hw = float(v["length"]) / 2.0, float(v["width"]) / 2.0
        if hl <= 0 or hw <= 0:
            raise ValueError("pyramid: length and width must be positive")
        return [(-hl, -hw), (hl, -hw), (hl, hw), (-hl, hw)], [False] * 4, min(hl, hw)
    r = float(v["radius"])
    if r <= 0:
        raise ValueError("{}: radius must be positive".format(kind))
    n = _sides(v)
    arc = 360.0 if kind == "dome" else float(v.get("arc_deg", 360.0) or 360.0)
    if not 0.0 < arc <= 360.0 + 1e-6:
        raise ValueError("arc_deg must be in (0, 360]")
    if n:
        step = 360.0 / n
        k = int(round(arc / step))
        if k < 1 or abs(k * step - arc) > 1.0:
            raise ValueError("arc_deg {:g} is not a whole number of {}-gon sides ({:g} deg each)".format(arc, n, step))
        rc = r / math.cos(math.pi / n)
    else:
        k = max(1, int(math.ceil(arc / (360.0 / ROUND_SEG) - 1e-6)))
        step = arc / k
        rc = r
    if k * step >= 360.0 - 1e-6:
        ang = [-180.0 + i * step for i in range(k)]
        ring = [(rc * math.cos(math.radians(a)), rc * math.sin(math.radians(a))) for a in ang]
        return ring, [False] * len(ring), r
    a0 = -k * step / 2.0
    ang = [a0 + i * step for i in range(k + 1)]
    ring = [(rc * math.cos(math.radians(a)), rc * math.sin(math.radians(a))) for a in ang]
    back = [False] * k
    if abs(k * step - 180.0) > 1e-6:                  # the axis is a corner of the outline
        ring.append((0.0, 0.0))
        back += [True, True]
    else:                                             # the closing chord passes through the axis
        back.append(True)
    return ring, back, r


def _is_axis(p):
    return abs(p[0]) < 1e-9 and abs(p[1]) < 1e-9


def _loop(ring, back):
    """the ring walked with the axis point where the outline turns at the back: [(x, y) or None (= axis)]."""
    out, n = [], len(ring)
    for i, p in enumerate(ring):
        if _is_axis(p):
            out.append(None)
            continue
        out.append(p)
        if back[i] and not _is_axis(ring[(i + 1) % n]):
            out.append(None)
    return out


def _prism_walls(ring, z_of):
    """closed wall solid over the ring from z 0 to z_of(point) (the axis point rises to the apex)."""
    n = len(ring)
    verts = [(x, y, 0.0) for x, y in ring] + [(x, y, z_of((x, y))) for x, y in ring]
    faces = [tuple(range(n - 1, -1, -1))]
    faces += [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)]
    ax = [i for i, p in enumerate(ring) if _is_axis(p)]
    if not ax:
        faces.append(tuple(range(n, 2 * n)))
    else:                                             # top follows the roof underside: a fan from the raised axis
        c = ax[0]
        for i in range(n):
            j = (i + 1) % n
            if i != c and j != c:
                faces.append((n + c, n + i, n + j))
    return verts, faces


def _apex(kind, v):
    ring, back, rin = wall_ring(kind, v)
    rise = float(v["roof_h"])
    if rise <= 0:
        raise ValueError("{}: roof_h must be positive".format(kind))
    eo = max(0.0, float(v.get("eave_over", 0.0)))
    lam = 1.0 + eo / rin
    pitch = math.atan2(rise, rin)
    th = float(v.get("slab", 0.15)) / math.cos(pitch)
    return ring, back, rin, rise, lam, th


def shapes(kind, v):
    """walls, roof and named edges of one apex or cap part, local frame. See the module docstring."""
    if kind not in KINDS:
        raise ValueError("kit_shapes: unknown kind {!r}".format(kind))
    plate = float(v["wall_h"])
    rnd = kind != "pyramid" and not _sides(v)
    E = []

    def edge(name, group, a, b):
        E.append((name, group, tuple(a), tuple(b)))

    if kind == "dome":
        ring, back, rin = wall_ring(kind, v)
        walls = _prism_walls(ring, lambda p: plate)
        eo = max(0.0, float(v.get("eave_over", 0.0)))
        lam = 1.0 + eo / rin
        cap_h, b = float(v["cap_h"]), float(v.get("bulge", 1.0))
        if cap_h <= 0:
            raise ValueError("dome: cap_h must be positive")
        prof = [(math.sin(j / DOME_RINGS * math.pi / 2.0)) for j in range(DOME_RINGS)]
        verts = []
        for s in prof:
            f = lam * math.sqrt(max(0.0, 1.0 - s * s)) * (1.0 + (b - 1.0) * math.sin(math.pi * s))
            verts += [(f * x, f * y, plate + s * cap_h) for x, y in ring]
        n = len(ring)
        top = len(verts)
        verts.append((0.0, 0.0, plate + cap_h))
        faces = [tuple(range(n - 1, -1, -1))]
        for j in range(DOME_RINGS - 1):
            o0, o1 = j * n, (j + 1) * n
            faces += [(o0 + i, o0 + (i + 1) % n, o1 + (i + 1) % n, o1 + i) for i in range(n)]
        o = (DOME_RINGS - 1) * n
        faces += [(o + i, o + (i + 1) % n, top) for i in range(n)]
        roof = (verts, faces)
        for i in range(n):
            j = (i + 1) % n
            (x0, y0), (x1, y1) = ring[i], ring[j]
            edge("ground_{}".format(i), "ground", (x0, y0, 0.0), (x1, y1, 0.0))
            edge("wall_top_{}".format(i), "roof_wall", (x0, y0, plate), (x1, y1, plate))
            edge("cap_base_{}".format(i), "eave", (lam * x0, lam * y0, plate), (lam * x1, lam * y1, plate))
            if not rnd and plate > 0.45:
                edge("corner_{}".format(i), "wall_corner", (x0, y0, 0.3), (x0, y0, plate - 0.05))
        widest = max(math.sqrt(max(0.0, 1.0 - s * s)) * (1.0 + (b - 1.0) * math.sin(math.pi * s))
                     for s in [k / 50.0 for k in range(51)])
        outline = [(lam * widest * x, lam * widest * y) for x, y in ring]
        return {"walls": walls, "roof": roof, "edges": E, "round": rnd, "top": plate + cap_h, "pitch_deg": [],
                "outline": outline, "ring": ring, "back": back}

    ring, back, rin, rise, lam, th = _apex(kind, v)
    apex = (0.0, 0.0, plate + rise)
    walls = _prism_walls(_wall_ring_with_axis(ring, back), lambda p: apex[2] if _is_axis(p) else plate)
    loop = _loop(ring, back)
    ze = plate - (lam - 1.0) * rise
    pts = [apex if p is None else (lam * p[0], lam * p[1], ze) for p in loop]
    m = len(pts)
    verts = pts + [(x, y, z + th) for x, y, z in pts]
    # one apex vertex per loop entry None would duplicate it; merge them into the first
    ia = [i for i, p in enumerate(loop) if p is None]
    if ia:
        a0 = ia[0]
        remap = {i: (a0 if i in ia else i) for i in range(m)}
    else:
        verts += [apex, (apex[0], apex[1], apex[2] + th)]
        a0 = m * 2
        remap = {i: i for i in range(m)}
    A, At = (a0, a0 + m) if ia else (2 * m, 2 * m + 1)
    faces = []
    for i in range(m):
        j = (i + 1) % m
        if loop[i] is None or loop[j] is None:
            continue
        faces.append((remap[i], remap[j], A))                       # underside facet
        faces.append((At, remap[j] + m, remap[i] + m))              # top facet
        faces.append((remap[i], remap[i] + m, remap[j] + m, remap[j]))   # fascia
    for i in range(m):                                              # back faces (partial outline)
        j = (i + 1) % m
        if loop[j] is None and loop[i] is not None:
            faces.append((remap[i], A, At, remap[i] + m))
        elif loop[i] is None and loop[j] is not None:
            faces.append((A, remap[j], remap[j] + m, At))
    # the lists above wind every face inward (the underside's normal points up): turned over, so the solid's normals
    # point out as roof_kit's other solids do (outward winding is checked by signed volume in the tests)
    roof = _compact(verts, [tuple(reversed(f)) for f in faces])
    # edges
    wr = _wall_ring_with_axis(ring, back)
    nw = len(wr)
    for i in range(nw):
        j = (i + 1) % nw
        p, q = wr[i], wr[j]
        edge("ground_{}".format(i), "ground", (p[0], p[1], 0.0), (q[0], q[1], 0.0))
        if not _is_axis(p) and not _is_axis(q):
            edge("wall_top_{}".format(i), "roof_wall", (p[0], p[1], plate), (q[0], q[1], plate))
        if not rnd and not _is_axis(p) and plate > 0.45:
            edge("corner_{}".format(i), "wall_corner", (p[0], p[1], 0.3), (p[0], p[1], plate - 0.05))
    top_apex = (apex[0], apex[1], apex[2] + th)
    for i in range(m):
        j = (i + 1) % m
        if loop[i] is None or loop[j] is None:
            continue
        a, b = pts[i], pts[j]
        edge("eave_top_{}".format(i), "eave", (a[0], a[1], a[2] + th), (b[0], b[1], b[2] + th))
        edge("eave_bot_{}".format(i), "eave", a, b)
    for i in range(m):
        if loop[i] is None:
            continue
        a = pts[i]
        at_back = loop[(i + 1) % m] is None or loop[(i - 1) % m] is None
        if at_back:
            edge("verge_top_{}".format(i), "verge", (a[0], a[1], a[2] + th), top_apex)
            edge("verge_bot_{}".format(i), "verge", a, apex)
        elif not rnd:
            edge("hip_{}".format(i), "hip", (a[0], a[1], a[2] + th), top_apex)
    pitches = []
    for i in range(len(ring)):
        p, q = ring[i], ring[(i + 1) % len(ring)]
        if back[i]:
            continue
        mx, my = (p[0] + q[0]) / 2.0, (p[1] + q[1]) / 2.0
        ex, ey = q[0] - p[0], q[1] - p[1]
        d = abs(mx * ey - my * ex) / max(math.hypot(ex, ey), 1e-12)   # axis to this wall line
        pitches.append(math.degrees(math.atan2(rise, d)))
    outline = [(lam * x, lam * y) for x, y in ring if not _is_axis((x, y))]
    if any(back):
        outline.append((0.0, 0.0))
    return {"walls": walls, "roof": roof, "edges": E, "round": rnd, "top": top_apex[2], "pitch_deg": pitches,
            "outline": outline, "ring": ring, "back": back, "eave_z": ze, "lam": lam, "th": th, "apex_z": apex[2]}


def _wall_ring_with_axis(ring, back):
    """the wall outline: the axis point inserted where a back chord passes under the apex."""
    return [(0.0, 0.0) if p is None else p for p in _loop(ring, back)]


def _compact(verts, faces):
    used = sorted({i for f in faces for i in f})
    idx = {o: k for k, o in enumerate(used)}
    return [verts[i] for i in used], [tuple(idx[i] for i in f) for f in faces]


def _tangents(qx, qy, rho):
    """tangent points on the circle |p| = rho seen from (qx, qy): [(angle_deg, x, y)] (empty when inside)."""
    d = math.hypot(qx, qy)
    if d <= rho * 1.001:
        return []
    al = math.acos(rho / d)
    ph = math.atan2(qy, qx)
    return [(math.degrees(a), rho * math.cos(a), rho * math.sin(a)) for a in (ph + al, ph - al)]


def _in_arc(deg, v):
    arc = float(v.get("arc_deg", 360.0) or 360.0)
    if arc >= 360.0 - 1e-6:
        return True
    d = (deg + 180.0) % 360.0 - 180.0
    return abs(d) <= arc / 2.0 + 1e-6


def view_edges(kind, v, C, cut_h=0.3):
    """outline edges of a round part as seen from camera centre C (local frame): the shaft's vertical tangent
    lines and, for a round cone, the tangent generators from the apex (the line through C and the apex meets the
    eave plane at Q; the generators end at the tangent points from Q to the eave circle). Polygon parts and dome
    caps return none (their outline is fixed edges or scored by IoU)."""
    if kind == "pyramid" or _sides(v):
        return []
    plate = float(v["wall_h"])
    r = float(v["radius"])
    out = []
    for nm, (deg, x, y) in zip(("L", "R"), _tangents(C[0], C[1], r)):
        if _in_arc(deg, v) and plate - 0.05 > cut_h + 0.1:
            out.append(("vsil_" + nm, "wall_corner", (x, y, cut_h), (x, y, plate - 0.05)))
    if kind != "cone":
        return out
    _ring, _back, rin, rise, lam, th = _apex(kind, v)
    az = plate + rise + th
    ze = plate - (lam - 1.0) * rise + th
    rho = lam * r
    dz = C[2] - az
    if abs(dz) < 1e-6:
        h = math.hypot(C[0], C[1])
        if h < 1e-9:
            return out
        ux, uy = C[0] / h, C[1] / h
        tp = [(math.degrees(math.atan2(s * ux, -s * uy)), -s * uy * rho, s * ux * rho) for s in (1.0, -1.0)]
    else:
        t = (ze - az) / dz
        tp = _tangents(t * C[0], t * C[1], rho)
    for nm, (deg, x, y) in zip(("L", "R"), tp):
        if _in_arc(deg, v):
            out.append(("vgen_" + nm, "hip", (0.0, 0.0, az), (x, y, ze)))
    return out


def signed_volume(verts, faces):
    """volume of a closed face list: positive when every face winds outward (counter-clockwise seen from outside)."""
    s = 0.0
    for f in faces:
        a = verts[f[0]]
        for i in range(1, len(f) - 1):
            b, c = verts[f[i]], verts[f[i + 1]]
            s += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                  + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
    return s


def closed(faces):
    """True when every edge is used by exactly two faces (a closed solid)."""
    cnt = {}
    for f in faces:
        for i in range(len(f)):
            e = tuple(sorted((f[i], f[(i + 1) % len(f)])))
            cnt[e] = cnt.get(e, 0) + 1
    return bool(cnt) and all(c == 2 for c in cnt.values())
