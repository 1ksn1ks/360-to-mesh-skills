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

Frame: (cx, cy) is the footprint centre, yaw_deg turns the building about z, ground_z is its base. Local x runs along
the ridge (length), local y across it (width). wall_h is the wall plate: where the roof underside meets the wall face.
Not here (on purpose): L/T plans and valleys, and arbitrary footprints. For those, an external straight-skeleton
add-on (bpypolyskel, GPL-3.0: install it yourself, never copy it into this MIT repo) or hand modelling, then
mesh_check.
"""
import math

import bmesh
import bpy
from mathutils import Matrix, Vector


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


def gable_house(bid, cx, cy, yaw_deg, length, width, wall_h, pitch_deg, ground_z=0.0, eave_over=0.35,
                gable_over=0.25, slab=0.15, hip=False, part="", wall_mat=None, roof_mat=None, collection=None):
    """walls + a gable (or, hip=True, a hip) roof. Names: <bid>_<part>walls, <bid>_<part>roof."""
    if hip and length <= width:
        raise ValueError("hip: length must exceed width (the ridge runs along the length)")
    t = math.tan(math.radians(pitch_deg))
    th = slab / math.cos(math.radians(pitch_deg))                # vertical thickness of a sloped slab
    hw, hl = width / 2.0, length / 2.0
    wy = hw + eave_over
    zr = wall_h + hw * t                                         # underside at the ridge
    ze = wall_h - eave_over * t                                  # underside at the eave edge
    m = _frame(cx, cy, yaw_deg, ground_z)
    pre = f"{bid}_{part}"
    if hip:
        walls = _box(-hl, hl, -hw, hw, 0.0, wall_h)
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
        walls = _prism([(-hw, 0.0), (hw, 0.0), (hw, wall_h), (0.0, zr), (-hw, wall_h)], -hl, hl)
        x = hl + gable_over
        roof = _prism([(-wy, ze), (0.0, zr), (wy, ze), (wy, ze + th), (0.0, zr + th), (-wy, ze + th)], -x, x)
    w = _solid(pre + "walls", *walls, m, wall_mat, collection)
    r = _solid(pre + "roof", *roof, m, roof_mat, collection)
    return House(bid=bid, kind="hip" if hip else "gable", matrix=m, length=length, width=width, wall_h=wall_h,
                 tan=t, th=th, eave_over=eave_over, gable_over=0.0 if hip else gable_over, ridge_z=zr + th,
                 eave_z=ze, ground_z=ground_z, objects=[w, r], collection=collection)


def lean_to_house(bid, cx, cy, yaw_deg, length, width, wall_h, pitch_deg, ground_z=0.0, eave_over=0.35,
                  back_over=0.35, gable_over=0.25, slab=0.15, part="", wall_mat=None, roof_mat=None, collection=None):
    """free-standing mono-pitch volume: low eave at local -y (wall plate wall_h), rising to +y."""
    t = math.tan(math.radians(pitch_deg))
    th = slab / math.cos(math.radians(pitch_deg))
    hw, hl = width / 2.0, length / 2.0
    m = _frame(cx, cy, yaw_deg, ground_z)
    z = lambda y: wall_h + (y + hw) * t                          # noqa: E731  underside height
    walls = _prism([(-hw, 0.0), (hw, 0.0), (hw, z(hw)), (-hw, wall_h)], -hl, hl)
    y0, y1 = -hw - eave_over, hw + back_over
    x = hl + gable_over
    roof = _prism([(y0, z(y0)), (y1, z(y1)), (y1, z(y1) + th), (y0, z(y0) + th)], -x, x)
    pre = f"{bid}_{part}"
    w = _solid(pre + "walls", *walls, m, wall_mat, collection)
    r = _solid(pre + "roof", *roof, m, roof_mat, collection)
    return House(bid=bid, kind="lean_to", matrix=m, length=length, width=width, wall_h=wall_h, tan=t, th=th,
                 eave_over=eave_over, gable_over=gable_over, ridge_z=z(y1) + th, eave_z=z(y0), ground_z=ground_z,
                 objects=[w, r], collection=collection)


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
    w = _solid(pre + "walls", *_prism(flip(prof), x0, x1), house.matrix, wall_mat, house.collection)
    r = _solid(pre + "roof", *_prism(flip(roof_prof), x0 - eave_over, x1 + eave_over), house.matrix, roof_mat,
               house.collection)
    return House(bid=bid, kind="outshot", matrix=house.matrix, objects=[w, r], wall_h=lo, eave_z=hi - (depth + eave_over) * t2)


def flat_house(bid, cx, cy, yaw_deg, length, width, wall_h, ground_z=0.0, slab=0.25, parapet_h=0.6, parapet_t=0.25,
               coping_over=0.04, coping_h=0.06, eave_over=0.0, part="", wall_mat=None, roof_mat=None, collection=None):
    """box walls, a flat roof slab and (parapet_h > 0) a parapet with a LEVEL coping on all four sides."""
    hw, hl = width / 2.0, length / 2.0
    m = _frame(cx, cy, yaw_deg, ground_z)
    pre = f"{bid}_{part}"
    objs = [_solid(pre + "walls", *_box(-hl, hl, -hw, hw, 0.0, wall_h), m, wall_mat, collection)]
    e = 0.0 if parapet_h > 0 else eave_over
    objs.append(_solid(pre + "roof", *_box(-hl - e, hl + e, -hw - e, hw + e, wall_h, wall_h + slab), m, roof_mat, collection))
    if parapet_h > 0:
        z0, z1 = wall_h + slab, wall_h + slab + parapet_h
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
    return House(bid=bid, kind="flat", matrix=m, length=length, width=width, wall_h=wall_h, objects=objs,
                 ground_z=ground_z, collection=collection)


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
    hv = P["hv"]
    pitch = math.degrees(math.atan2(P["zr"] - P["ze"], hv))
    return gable_house(bid, P["ox"], P["oy"], P.get("yaw", 0.0), 2 * P["hu"], 2 * hv, P["ze"] - ground_z, pitch,
                       ground_z=ground_z, eave_over=P.get("ov", 0.35), gable_over=P.get("og", 0.25),
                       slab=P.get("rt", 0.15), hip=kind == "hip", **kw)


KITS = ("building.gable", "building.hip", "building.shed", "building.outshot", "building.flat")


def from_card(card, collection=None, wall_mat=None, roof_mat=None):
    """build every kit part of a structure card (360-outline-fit/scripts/structure_card.py, structure.json) with the
    card's own numbers: {part id: House}. Parts with kit null (needs-review) are not built; their ids are returned
    in the second value so the builder models them by hand after review. An outshot is built as a mono-pitch volume
    at its measured place (joint contact with its parent), so its numbers are never retyped either."""
    if isinstance(card, str):
        import json
        with open(card, encoding="utf-8") as fh:
            card = json.load(fh)
    bid = card.get("id") or "b"
    built, skipped = {}, []
    order = sorted(card.get("parts") or [], key=lambda p: p.get("parent") is not None)
    for p in order:
        kit, pr = p.get("kit"), dict(p.get("params") or {})
        tag = p["id"][len(bid) + 1:] + "_" if p["id"].startswith(bid + "_") else p["id"] + "_"
        common = dict(part=tag, wall_mat=wall_mat, roof_mat=roof_mat, collection=collection)
        if kit in ("building.gable", "building.hip"):
            kw = {k: pr[k] for k in ("eave_over", "gable_over", "slab") if k in pr}
            length, width = pr["length"], pr["width"]
            yaw = pr["yaw_deg"]
            if kit == "building.hip" and length <= width:
                length, width, yaw = width, length, yaw + 90.0
            built[p["id"]] = gable_house(bid, pr["cx"], pr["cy"], yaw, length, width, pr["wall_h"],
                                         pr["pitch_deg"], ground_z=pr.get("ground_z", card.get("ground_z", 0.0)),
                                         hip=kit == "building.hip", **kw, **common)
        elif kit in ("building.shed", "building.outshot"):
            kw = {k: pr[k] for k in ("eave_over", "slab") if k in pr}
            built[p["id"]] = lean_to_house(bid, pr["cx"], pr["cy"], pr["yaw_deg"], pr["length"], pr["width"],
                                           pr["wall_h"], pr["pitch_deg"],
                                           ground_z=pr.get("ground_z", card.get("ground_z", 0.0)), **kw, **common)
        elif kit == "building.flat":
            built[p["id"]] = flat_house(bid, pr["cx"], pr["cy"], pr["yaw_deg"], pr["length"], pr["width"],
                                        pr["wall_h"], ground_z=pr.get("ground_z", card.get("ground_z", 0.0)),
                                        **common)
        else:
            skipped.append(p["id"])
    return built, skipped
