"""roof_kit.py - simple roofs WITH their walls from one set of numbers, so they cannot drift apart. Inside Blender.

    import sys; sys.path.insert(0, "<repo>/.claude/skills/360-staged-modelling/scripts")
    import roof_kit
    h = roof_kit.gable_house("B04", cx=12.0, cy=-3.5, yaw_deg=31.0, length=9.6, width=6.2, wall_h=3.1, pitch_deg=38)
    roof_kit.outshot("B04", h, side=+1, depth=2.4, pitch_deg=16)        # lean-to against the long wall, under the eave
    roof_kit.gutters("B04", h)                                          # eave gutters + downpipes to the ground

One call builds one volume: the wall shell (a closed solid, gable triangles included), the roof as one closed slab
(two planes for a gable, four for a hip) and, where asked, eave gutters with downpipes. Pitch, overhang and wall plate
are single numbers, so both sides of a ridge, both gables and both eaves are equal BY CONSTRUCTION, the gable apex is
under the ridge and the rakes meet the roof underside. Every result passes mesh_check's roof/volume rules
(roof_logic.py); tests/test_build_hygiene.py proves it for each type, rotated. Use it for every simple roof; model by
hand only what it cannot express, and give a deliberate exception a logic_exempt property with the photo reason.

Frame: (cx, cy) is the footprint centre, yaw_deg turns the building about z. Local x runs along the ridge (length),
local y across it (width). wall_h is the free plate height. The base and the eave come from support.py: the terrain
under the footprint when a terrain is passed, otherwise ground_z (the flat-site datum only). The roof underside meets
the plate at the wall line, so a gap cannot be typed in.
Not here (on purpose): L/T plans and valleys, and arbitrary footprints. For those, an external straight-skeleton
add-on (bpypolyskel, GPL-3.0: install it yourself, never copy it into this MIT repo) or hand modelling, then
mesh_check.
"""
import math

import bmesh
import bpy
from mathutils import Matrix, Vector

import support


class House:
    """the numbers of one built volume, for parts that attach to it (outshots, gutters)."""

    def __init__(self, **kw):
        self.__dict__.update(kw)

    def world(self, x, y, z):
        return self.matrix @ Vector((x, y, z))


def _frame(cx, cy, yaw_deg, ground_z):
    return Matrix.Translation((cx, cy, ground_z)) @ Matrix.Rotation(math.radians(yaw_deg), 4, "Z")


def _solid(name, verts, faces, matrix, material=None, collection=None):
    """one closed mesh object; normals made consistent and outward."""
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], [], faces)
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(me)
    bm.free()
    me.update()
    ob = bpy.data.objects.new(name, me)
    ob.matrix_world = matrix
    (collection or bpy.context.scene.collection).objects.link(ob)
    if material is not None:
        me.materials.append(material)
    return ob


def _prism(profile, x0, x1):
    """extrude a closed (y, z) profile along x: verts, faces."""
    n = len(profile)
    v = [(x, y, z) for x in (x0, x1) for y, z in profile]
    f = [tuple(range(n)), tuple(range(2 * n - 1, n - 1, -1))]
    f += [(i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n)]
    return v, f


def _box(x0, x1, y0, y1, z0, z1):
    return _prism([(y0, z0), (y1, z0), (y1, z1), (y0, z1)], x0, x1)


def _seat(cx, cy, yaw_deg, length, width, wall_h, ground_z, terrain, building_id):
    """(frame z, local plate, local corner heights or None).

    No terrain: the flat-site datum, and the plate is wall_h, so the old prism is unchanged.
    With terrain the plate is wall_h above the highest sample. A slope larger than the tolerance
    returns the four local base heights; a flatter site keeps the prism.
    """
    if terrain is None:
        return float(ground_z), float(wall_h), None
    bases = support.seat_bases(support.footprint_xy(cx, cy, length, width, yaw_deg), terrain, building_id)
    if not bases:
        raise ValueError("no terrain under wall")
    z0 = min(bases)
    local = [b - z0 for b in bases]
    plate = support.plate_z(bases, wall_h) - z0
    if max(local) - min(local) <= support.TOL_M:
        return z0, plate, None
    return z0, plate, local


def gable_house(bid, cx, cy, yaw_deg, length, width, wall_h, pitch_deg, ground_z=0.0, eave_over=0.35,
                gable_over=0.25, slab=0.15, hip=False, part="", wall_mat=None, roof_mat=None, collection=None,
                terrain=None, building_id=None):
    """walls + a gable (or, hip=True, a hip) roof. Names: <bid>_<part>walls, <bid>_<part>roof."""
    if hip and length <= width:
        raise ValueError("hip: length must exceed width (the ridge runs along the length)")
    z0, plate, corners = _seat(cx, cy, yaw_deg, length, width, wall_h, ground_z, terrain, building_id or bid)
    t = math.tan(math.radians(pitch_deg))
    th = slab / math.cos(math.radians(pitch_deg))                # vertical thickness of a sloped slab
    hw, hl = width / 2.0, length / 2.0
    wy = hw + eave_over
    zr = support.ridge_z(plate, hw, pitch_deg)                   # underside at the ridge
    ze = support.eave_z(plate, eave_over, pitch_deg)             # underside at the eave edge
    m = _frame(cx, cy, yaw_deg, z0)
    pre = f"{bid}_{part}"
    if hip:
        walls = support.seated_box(hl, hw, corners, plate) if corners is not None else _box(-hl, hl, -hw, hw, 0.0, plate)
        lx = hl + eave_over                                      # hip ends overhang like the eaves
        rx = lx - wy                                             # ridge half length for one pitch all round
        bot = [(-lx, -wy, ze), (lx, -wy, ze), (lx, wy, ze), (-lx, wy, ze), (-rx, 0.0, zr), (rx, 0.0, zr)]
        top = [(x, y, z + th) for x, y, z in bot]
        v = bot + top
        f = [(0, 1, 5, 4), (1, 2, 5), (2, 3, 4, 5), (3, 0, 4),                # underside
             (6, 10, 11, 7), (7, 11, 8), (8, 11, 10, 9), (9, 10, 6),            # top
             (0, 6, 7, 1), (1, 7, 8, 2), (2, 8, 9, 3), (3, 9, 6, 0)]            # eave edges
        roof = (v, f)
    else:
        if corners is not None:
            walls = support.seated_gable(hl, hw, corners, plate, zr)
        else:
            walls = _prism([(-hw, 0.0), (hw, 0.0), (hw, plate), (0.0, zr), (-hw, plate)], -hl, hl)
        x = hl + gable_over
        roof = _prism([(-wy, ze), (0.0, zr), (wy, ze), (wy, ze + th), (0.0, zr + th), (-wy, ze + th)], -x, x)
    w = _solid(pre + "walls", *walls, m, wall_mat, collection)
    r = _solid(pre + "roof", *roof, m, roof_mat, collection)
    return House(bid=bid, kind="hip" if hip else "gable", matrix=m, length=length, width=width, wall_h=plate,
                 tan=t, th=th, eave_over=eave_over, gable_over=0.0 if hip else gable_over, ridge_z=zr + th,
                 eave_z=ze, ground_z=z0, objects=[w, r], collection=collection, terrain=terrain,
                 building_id=building_id or bid)


def lean_to_house(bid, cx, cy, yaw_deg, length, width, wall_h, pitch_deg, ground_z=0.0, eave_over=0.35,
                  back_over=0.35, gable_over=0.25, slab=0.15, part="", wall_mat=None, roof_mat=None, collection=None,
                  terrain=None, building_id=None):
    """free-standing mono-pitch volume: low eave at local -y (wall plate), rising to +y."""
    z0, plate, corners = _seat(cx, cy, yaw_deg, length, width, wall_h, ground_z, terrain, building_id or bid)
    t = math.tan(math.radians(pitch_deg))
    th = slab / math.cos(math.radians(pitch_deg))
    hw, hl = width / 2.0, length / 2.0
    m = _frame(cx, cy, yaw_deg, z0)
    z = lambda y: plate + (y + hw) * t                          # noqa: E731  underside height
    if corners is not None:
        walls = support.seated_lean(hl, hw, corners, plate, pitch_deg)
    else:
        walls = _prism([(-hw, 0.0), (hw, 0.0), (hw, z(hw)), (-hw, plate)], -hl, hl)
    y0, y1 = -hw - eave_over, hw + back_over
    x = hl + gable_over
    roof = _prism([(y0, z(y0)), (y1, z(y1)), (y1, z(y1) + th), (y0, z(y0) + th)], -x, x)
    pre = f"{bid}_{part}"
    w = _solid(pre + "walls", *walls, m, wall_mat, collection)
    r = _solid(pre + "roof", *roof, m, roof_mat, collection)
    return House(bid=bid, kind="lean_to", matrix=m, length=length, width=width, wall_h=plate, tan=t, th=th,
                 eave_over=eave_over, gable_over=gable_over, ridge_z=z(y1) + th, eave_z=z(y0), ground_z=z0,
                 objects=[w, r], collection=collection, terrain=terrain, building_id=building_id or bid)


def outshot(bid, house, side=1, depth=2.5, pitch_deg=15.0, span=None, eave_over=0.3, gap=0.03, slab=0.12,
            part="annex_", wall_mat=None, roof_mat=None):
    """a lean-to against one long wall of a gable/hip house (side +1 = local +y), tucked under its eave.

    Its high edge sits on the main wall face, low enough that its roof stays under the main eave all the way out
    (gap metres clear), so the two volumes meet at a face and never pass through each other. span = (x0, x1) along
    the main wall, default the whole wall.
    """
    t2 = math.tan(math.radians(pitch_deg))
    th = slab / math.cos(math.radians(pitch_deg))
    hw = house.width / 2.0
    eo = house.eave_over
    hi_top = house.wall_h - gap - eo * max(0.0, house.tan - t2)  # top of the outshot roof at the main wall face
    hi = hi_top - th                                             # its underside there
    lo = hi - depth * t2
    if lo < 1.8:
        raise ValueError(f"outshot: low wall only {lo:.2f} m high; use less depth or pitch")
    x0, x1 = span or (-house.length / 2.0, house.length / 2.0)
    s = 1.0 if side > 0 else -1.0
    # walls: from the main wall face outwards, closed against it (shared face, no overlap)
    prof = [(hw, 0.0), (hw + depth, 0.0), (hw + depth, lo), (hw, hi)]
    yo = hw + depth + eave_over
    roof_prof = [(hw, hi), (yo, hi - (depth + eave_over) * t2), (yo, hi - (depth + eave_over) * t2 + th), (hw, hi + th)]
    flip = lambda pr: [(s * y, z) for y, z in pr] if s > 0 else [(s * y, z) for y, z in reversed(pr)]  # noqa: E731
    pre = f"{bid}_{part}"
    walls = None
    terrain = getattr(house, "terrain", None)
    if terrain is not None:
        y_a, y_b = s * hw, s * (hw + depth)
        world = []
        for px, py in ((x0, y_a), (x1, y_a), (x1, y_b), (x0, y_b)):
            p = house.world(px, py, 0.0)
            world.append((p.x, p.y))
        bases = support.seat_bases(world, terrain, getattr(house, "building_id", None) or bid)
        if not bases:
            raise ValueError("no terrain under wall")
        local = [b - house.ground_z for b in bases]
        if any(b > top + 1e-6 for b, top in zip(local, (hi, hi, lo, lo))):
            raise ValueError("terrain is above the roof")
        if max(local) - min(local) > support.TOL_M or max(abs(b) for b in local) > support.TOL_M:
            walls = support.seated_strip(x0, x1, y_a, y_b, local, hi, lo)
    if walls is None:
        walls = _prism(flip(prof), x0, x1)
    w = _solid(pre + "walls", *walls, house.matrix, wall_mat, house.collection)
    r = _solid(pre + "roof", *_prism(flip(roof_prof), x0 - eave_over, x1 + eave_over), house.matrix, roof_mat,
               house.collection)
    return House(bid=bid, kind="outshot", matrix=house.matrix, objects=[w, r], wall_h=lo,
                 eave_z=hi - (depth + eave_over) * t2, terrain=terrain,
                 building_id=getattr(house, "building_id", None), ground_z=house.ground_z)


def flat_house(bid, cx, cy, yaw_deg, length, width, wall_h, ground_z=0.0, slab=0.25, parapet_h=0.6, parapet_t=0.25,
               coping_over=0.04, coping_h=0.06, eave_over=0.0, part="", wall_mat=None, roof_mat=None, collection=None,
               terrain=None, building_id=None):
    """box walls, a flat roof slab and (parapet_h > 0) a parapet with a LEVEL coping on all four sides."""
    origin, plate, corners = _seat(cx, cy, yaw_deg, length, width, wall_h, ground_z, terrain, building_id or bid)
    hw, hl = width / 2.0, length / 2.0
    m = _frame(cx, cy, yaw_deg, origin)
    pre = f"{bid}_{part}"
    if corners is not None:
        wall_mesh = support.seated_box(hl, hw, corners, plate)
    else:
        wall_mesh = _box(-hl, hl, -hw, hw, 0.0, plate)
    objs = [_solid(pre + "walls", *wall_mesh, m, wall_mat, collection)]
    e = 0.0 if parapet_h > 0 else eave_over
    objs.append(_solid(pre + "roof", *_box(-hl - e, hl + e, -hw - e, hw + e, plate, plate + slab), m, roof_mat, collection))
    if parapet_h > 0:
        z0, z1 = plate + slab, plate + slab + parapet_h
        rings = [(-hl, hl, -hw, -hw + parapet_t), (-hl, hl, hw - parapet_t, hw),
                 (-hl, -hl + parapet_t, -hw + parapet_t, hw - parapet_t), (hl - parapet_t, hl, -hw + parapet_t, hw - parapet_t)]
        for i, (a, b, c, d) in enumerate(rings):
            objs.append(_solid(f"{pre}parapet_{i}", *_box(a, b, c, d, z0, z1), m, wall_mat, collection))
        co = coping_over
        caps = [(-hl - co, hl + co, -hw - co, -hw + parapet_t + co), (-hl - co, hl + co, hw - parapet_t - co, hw + co),
                (-hl - co, -hl + parapet_t + co, -hw + parapet_t + co, hw - parapet_t - co),
                (hl - parapet_t - co, hl + co, -hw + parapet_t + co, hw - parapet_t - co)]
        for i, (a, b, c, d) in enumerate(caps):
            objs.append(_solid(f"{pre}coping_{i}", *_box(a, b, c, d, z1, z1 + coping_h), m, None, collection))
    return House(bid=bid, kind="flat", matrix=m, length=length, width=width, wall_h=plate, objects=objs,
                 ground_z=origin, collection=collection, terrain=terrain, building_id=building_id or bid)




def _apex_part(kind, bid, cx, cy, yaw_deg, size, v, ground_z, part, wall_mat, roof_mat, collection, terrain,
               building_id):
    """walls + roof of a pyramid / cone / dome part from kit_shapes (the outline model uses the same lists)."""
    import kit_shapes
    z0, plate, _corners = _seat(cx, cy, yaw_deg, size[0], size[1], v["wall_h"], ground_z, terrain, building_id or bid)
    v = dict(v, wall_h=plate)                    # on a slope: seated on the lowest base, plate above the highest
    sh = kit_shapes.shapes(kind, v)
    m = _frame(cx, cy, yaw_deg, z0)
    pre = f"{bid}_{part}"
    w = _solid(pre + "walls", *sh["walls"], m, wall_mat, collection)
    r = _solid(pre + "roof", *sh["roof"], m, roof_mat, collection)
    return House(bid=bid, kind=kind, matrix=m, wall_h=plate, ridge_z=sh["top"], eave_z=sh.get("eave_z", plate),
                 ground_z=z0, objects=[w, r], collection=collection, terrain=terrain, building_id=building_id or bid,
                 shapes=sh, **{k: v[k] for k in v if k not in ("wall_h",)})


def pyramid_house(bid, cx, cy, yaw_deg, length, width, wall_h, roof_h, ground_z=0.0, eave_over=0.35, slab=0.15,
                  part="", wall_mat=None, roof_mat=None, collection=None, terrain=None, building_id=None):
    """box walls + a pyramid roof: four facets meet at one apex roof_h above the plate (no ridge). The eave outline
    is the wall outline scaled about the apex (eave_over on the long sides), so facets stay planar and the eave level.
    A square tower with a pyramid cap is this with a tall wall_h."""
    v = dict(length=length, width=width, wall_h=wall_h, roof_h=roof_h, eave_over=eave_over, slab=slab)
    return _apex_part("pyramid", bid, cx, cy, yaw_deg, (length, width), v, ground_z, part, wall_mat, roof_mat,
                      collection, terrain, building_id)


def cone_house(bid, cx, cy, yaw_deg, radius, wall_h, roof_h, ground_z=0.0, sides=0, arc_deg=360.0, eave_over=0.35,
               slab=0.15, part="", wall_mat=None, roof_mat=None, collection=None, terrain=None, building_id=None):
    """N-gon (sides >= 3) or round (sides 0) walls + a roof whose facets meet at one apex above the axis. radius is
    the axis-to-wall distance. arc_deg < 360 builds part of the polygon (an apse or bay against its parent): the back
    faces are vertical and the back wall rises to the apex like a gable. yaw_deg points at the middle of the arc."""
    v = dict(radius=radius, sides=sides, arc_deg=arc_deg, wall_h=wall_h, roof_h=roof_h, eave_over=eave_over, slab=slab)
    d = 2.0 * (radius + eave_over)
    return _apex_part("cone", bid, cx, cy, yaw_deg, (d, d), v, ground_z, part, wall_mat, roof_mat, collection,
                      terrain, building_id)


def dome_house(bid, cx, cy, yaw_deg, radius, wall_h, cap_h, ground_z=0.0, sides=0, bulge=1.0, eave_over=0.0, part="",
               wall_mat=None, roof_mat=None, collection=None, terrain=None, building_id=None):
    """N-gon or round shaft + a closed cap of revolution from the plate up: bulge 1 = dome (a hemisphere stretched to
    cap_h), bulge > 1 = onion (swells above a neck of radius + eave_over). A tower is a tall wall_h."""
    v = dict(radius=radius, sides=sides, wall_h=wall_h, cap_h=cap_h, bulge=bulge, eave_over=eave_over)
    d = 2.0 * radius
    return _apex_part("dome", bid, cx, cy, yaw_deg, (d, d), v, ground_z, part, wall_mat, roof_mat, collection,
                      terrain, building_id)


def gutters(bid, house, sides=(-1, 1), size=0.12, pipe=0.08, mat=None):
    """a gutter under each eave edge of a gable/hip/lean-to house and a downpipe at both ends of it, to the ground."""
    if house.kind not in ("gable", "hip", "lean_to"):
        raise ValueError("gutters: gable, hip or lean_to houses only")
    out = []
    hl = house.length / 2.0 + (house.gable_over if house.kind != "hip" else house.eave_over)
    for s in sides:
        if house.kind == "lean_to" and s > 0:
            continue                                             # the high edge of a lean-to has no gutter
        y = house.width / 2.0 + house.eave_over
        ze = house.eave_z                                        # underside at the eave edge
        yi, yo = (y - size, y) if s > 0 else (-y, -y + size)
        tag = "p" if s > 0 else "n"
        out.append(_solid(f"{bid}_gutter_{tag}", *_box(-hl, hl, yi, yo, ze - size, ze), house.matrix, mat, house.collection))
        yc = (yi + yo) / 2.0
        for k, x in enumerate((-hl + 0.2, hl - 0.2 - pipe)):
            out.append(_solid(f"{bid}_downpipe_{tag}{k}", *_box(x, x + pipe, yc - pipe / 2, yc + pipe / 2, 0.0, ze - size),
                              house.matrix, mat, house.collection))
    return out


def from_planefit(bid, P, ground_z, kind="gable", **kw):
    """the Stage-1 shell straight from a locked outline fit, so its numbers are never typed again.

    P: pf_fit.py's params.json (path) or its "P" dict, with the standard names of a simple volume
    (360-outline-fit/references/model-format.md): yaw (deg), ox, oy (world centre), hu, hv (half length / width),
    ze (wall plate, world z), zr (roof underside at the ridge, world z), ov (eave overhang), og (verge overhang),
    rt (slab thickness). ground_z: the model's ground height. kind: "gable" or "hip". kw: other gable_house arguments.
    """
    if isinstance(P, str):
        import json
        with open(P, encoding="utf-8") as fh:
            P = json.load(fh)["P"]
    if kind not in ("gable", "hip"):
        raise ValueError("from_planefit: gable or hip")
    terrain = kw.pop("terrain", None)
    building_id = kw.pop("building_id", None)
    hv = P["hv"]
    pitch = math.degrees(math.atan2(P["zr"] - P["ze"], hv))
    return gable_house(bid, P["ox"], P["oy"], P.get("yaw", 0.0), 2 * P["hu"], 2 * hv, P["ze"] - ground_z, pitch,
                       ground_z=ground_z, eave_over=P.get("ov", 0.35), gable_over=P.get("og", 0.25),
                       slab=P.get("rt", 0.15), hip=kind == "hip", terrain=terrain, building_id=building_id, **kw)


KITS = ("building.gable", "building.hip", "building.shed", "building.outshot", "building.flat", "building.pyramid",
        "building.cone", "building.dome")
FLAT_SLAB = 0.15        # structure_card DEFAULTS["slab"]: the card measures the flat roof top as plate + this


def from_card(card, collection=None, wall_mat=None, roof_mat=None, terrain=None, building_id=None):
    """build every kit part of a structure card (360-outline-fit/scripts/structure_card.py, structure.json) with the
    card's own numbers: {part id: House}. Parts with kit null (needs-review) are not built; their ids are returned
    in the second value so the builder models them by hand after review. An outshot is built as a mono-pitch volume
    at its measured place (joint contact with its parent), so its numbers are never retyped either."""
    if isinstance(card, str):
        import json
        with open(card, encoding="utf-8") as fh:
            card = json.load(fh)
    bid = building_id or card.get("id") or "b"
    built, skipped = {}, []
    order = sorted(card.get("parts") or [], key=lambda p: p.get("parent") is not None)
    for p in order:
        kit, pr = p.get("kit"), dict(p.get("params") or {})
        tag = p["id"][len(bid) + 1:] + "_" if p["id"].startswith(bid + "_") else p["id"] + "_"
        common = dict(part=tag, wall_mat=wall_mat, roof_mat=roof_mat, collection=collection,
                      terrain=terrain, building_id=bid)
        gz = pr.get("ground_z", card.get("ground_z", 0.0))
        if kit in ("building.gable", "building.hip"):
            kw = {k: pr[k] for k in ("eave_over", "gable_over", "slab") if k in pr}
            length, width = pr["length"], pr["width"]
            yaw = pr["yaw_deg"]
            if kit == "building.hip" and length <= width:
                length, width, yaw = width, length, yaw + 90.0
            built[p["id"]] = gable_house(bid, pr["cx"], pr["cy"], yaw, length, width, pr["wall_h"],
                                         pr["pitch_deg"], ground_z=gz, hip=kit == "building.hip", **kw, **common)
        elif kit in ("building.shed", "building.outshot"):
            kw = {k: pr[k] for k in ("eave_over", "slab") if k in pr}
            built[p["id"]] = lean_to_house(bid, pr["cx"], pr["cy"], pr["yaw_deg"], pr["length"], pr["width"],
                                           pr["wall_h"], pr["pitch_deg"], ground_z=gz, **kw, **common)
        elif kit == "building.flat":
            # the card's own slab and parapet (structure_card: roof top = plate + slab, no parapet unless reviewed);
            # flat_house's 0.25 m slab + 0.6 m parapet defaults stood 0.76 m above the card (roof-kit-primitives R3)
            built[p["id"]] = flat_house(bid, pr["cx"], pr["cy"], pr["yaw_deg"], pr["length"], pr["width"],
                                        pr["wall_h"], ground_z=gz, slab=pr.get("slab", FLAT_SLAB),
                                        parapet_h=pr.get("parapet_h", 0.0), **common)
        elif kit == "building.pyramid":
            kw = {k: pr[k] for k in ("eave_over", "slab") if k in pr}
            built[p["id"]] = pyramid_house(bid, pr["cx"], pr["cy"], pr.get("yaw_deg", 0.0), pr["length"], pr["width"],
                                           pr["wall_h"], pr["roof_h"], ground_z=gz, **kw, **common)
        elif kit == "building.cone":
            kw = {k: pr[k] for k in ("eave_over", "slab", "sides", "arc_deg") if k in pr}
            built[p["id"]] = cone_house(bid, pr["cx"], pr["cy"], pr.get("yaw_deg", 0.0), pr["radius"], pr["wall_h"],
                                        pr["roof_h"], ground_z=gz, **kw, **common)
        elif kit == "building.dome":
            kw = {k: pr[k] for k in ("eave_over", "sides", "bulge") if k in pr}
            built[p["id"]] = dome_house(bid, pr["cx"], pr["cy"], pr.get("yaw_deg", 0.0), pr["radius"], pr["wall_h"],
                                        pr["cap_h"], ground_z=gz, **kw, **common)
        else:
            skipped.append(p["id"])
    return built, skipped
