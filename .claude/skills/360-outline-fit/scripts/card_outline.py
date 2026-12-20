#!/usr/bin/env python3
"""card_outline.py - outline-model geometry and parameters from a structure card (numpy, no Blender).

The Blender shell is built from the approved card by roof_kit.from_card. This module builds the SAME volumes as
pf_fit faces and edges, from the same numbers, so the outline fit scores what the shell will be instead of a
hand-typed model (docs/research/shell-fit-rootcause.md, R4). card_model.py writes a model.py that calls it.

    part_values(part, card) -> the numbers roof_kit.from_card uses for one part (kit defaults filled, hip turned)
    part_top(v), overhangs(v), plan_outline(v)
    model_spec(card)        -> (PARTS, PARAMS): parameters named <tag>_cx, _cy, _yaw, _len, _wid, _rad, _wall,
                               _pitch, _rise, _cap, _eave, _verge; initial value = the card, bounds = its resolution
    build_parts(PARTS, P)   -> faces [(name, N x 3 world)], edges [(name, group, A, B)]
    view_edges(PARTS, P, C) -> camera-dependent outline edges of round parts (pf_fit's model.view_edges)
    view_prefixes(PARTS)    -> their name prefixes (model.VIEW_PREFIXES)
    part_of(name)           -> "<tag>_walls" | "<tag>_roof"

Kit defaults mirror roof_kit as from_card calls them: gable/hip pass eave_over, gable_over, slab from the card;
shed/outshot pass eave_over, slab; flat passes slab and parapet_h (default 0.15 m and none: the roof top the card
measured, docs/research/roof-kit-primitives.md R3). Pyramid, cone and dome come from kit_shapes.py
(360-staged-modelling/scripts), the same vertex lists roof_kit builds. Frame: (cx, cy) footprint centre (the axis),
yaw about z, local x along the length, z from the part's ground_z; the plate is wall_h above it (the flat-site datum,
as from_card without terrain).

Bounds = the card's measurement resolution (structure_card.DEFAULTS: cell 0.5 m, inlier distance 0.12 m): centre
+-1 cell, length and width +-2 cells (each side within one cell), radius +-1 cell (a half-extent), yaw
+-atan(2 cells / length) (N-gon: +-atan(cell / corner radius)), plate and roof rise +-(inlier + cell x tan pitch),
cap height +-(inlier + cell), pitch +-atan(2 x inlier / run), overhangs +-1 cell (>= 0). A fit that ends on a bound
disagrees with the card beyond what the card can measure: the card goes back to review.
"""
import math
import os
import re
import sys

import numpy as np

_STAGED = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..",
                                        "360-staged-modelling", "scripts"))
if _STAGED not in sys.path:
    sys.path.append(_STAGED)                     # appended: this folder's own modules keep priority
import kit_shapes  # noqa: E402

try:
    from structure_card import DEFAULTS as _CARD_DEFAULTS
except Exception:  # noqa: BLE001  the card module needs only numpy/scipy, but never block the outline on it
    _CARD_DEFAULTS = {"cell": 0.5, "ransac_thr": 0.12}

CELL = float(_CARD_DEFAULTS["cell"])
INLIER = float(_CARD_DEFAULTS["ransac_thr"])
KIND = {"building.gable": "gable", "building.hip": "hip", "building.shed": "shed", "building.outshot": "shed",
        "building.flat": "flat", "building.pyramid": "pyramid", "building.cone": "cone", "building.dome": "dome"}
APEX = kit_shapes.KINDS                          # pyramid, cone, dome: geometry from kit_shapes
DEFAULTS = {"gable": {"eave_over": 0.35, "gable_over": 0.25, "slab": 0.15},
            "hip": {"eave_over": 0.35, "gable_over": 0.25, "slab": 0.15},
            "shed": {"eave_over": 0.35, "back_over": 0.35, "gable_over": 0.25, "slab": 0.15},
            "flat": {"slab": 0.15, "parapet_h": 0.0, "coping_over": 0.04, "coping_h": 0.06}}
DEFAULTS.update({k: dict(d) for k, d in kit_shapes.KIT_DEFAULTS.items()})
PASSED = {"gable": ("eave_over", "gable_over", "slab"), "hip": ("eave_over", "gable_over", "slab"),
          "shed": ("eave_over", "slab"), "flat": ("slab", "parapet_h")}
PASSED.update({k: tuple(d) for k, d in kit_shapes.KIT_DEFAULTS.items()})
CORE = ("cx", "cy", "yaw_deg", "length", "width", "wall_h")
CORE_KIND = {"pyramid": CORE + ("roof_h",), "cone": ("cx", "cy", "radius", "wall_h", "roof_h"),
             "dome": ("cx", "cy", "radius", "wall_h", "cap_h")}
FREE = {"cx": "cx", "cy": "cy", "yaw_deg": "yaw", "length": "len", "width": "wid", "wall_h": "wall",
        "pitch_deg": "pitch", "eave_over": "eave", "gable_over": "verge", "radius": "rad", "roof_h": "rise",
        "cap_h": "cap"}


def part_values(part, card=None):
    """The numbers roof_kit.from_card builds this part with. Raises KeyError/ValueError for a part it cannot build."""
    kind = KIND.get(part.get("kit"))
    if kind is None:
        raise ValueError("kit {!r} is not built by roof_kit.from_card".format(part.get("kit")))
    pr = part.get("params") or {}
    v = dict(DEFAULTS[kind])
    v.update({k: float(pr[k]) for k in PASSED[kind] if pr.get(k) is not None})
    v.update({k: float(pr[k]) for k in CORE_KIND.get(kind, CORE)})
    if kind in ("cone", "dome"):
        v["yaw_deg"] = float(pr.get("yaw_deg", 0.0) or 0.0)
    if kind in ("gable", "hip", "shed"):
        v["pitch_deg"] = float(pr["pitch_deg"])
    v["ground_z"] = float(pr.get("ground_z", (card or {}).get("ground_z", 0.0)))
    if kind == "hip" and v["length"] <= v["width"]:          # from_card turns a hip so the ridge runs along length
        v["length"], v["width"], v["yaw_deg"] = v["width"], v["length"], v["yaw_deg"] + 90.0
    v["kind"] = kind
    v["contact"] = part.get("joint") == "contact"
    if kind in APEX:
        kit_shapes.shapes(kind, v)                            # raises ValueError for numbers no solid can have
    return v


def _t_th(v):
    p = math.radians(v.get("pitch_deg", 0.0))
    return math.tan(p), v["slab"] / math.cos(p)


def _pitch(v):
    """the roof pitch the bounds use: the card's pitch, or for an apex roof the pitch over the nearest wall."""
    if v["kind"] in ("pyramid", "cone"):
        rin = min(v["length"], v["width"]) / 2 if v["kind"] == "pyramid" else v["radius"]
        return math.degrees(math.atan2(v["roof_h"], rin))
    return v.get("pitch_deg", 0.0)


def part_top(v):
    """World z of the part's highest point."""
    kind, pl = v["kind"], v["ground_z"] + v["wall_h"]
    if kind in APEX:
        return v["ground_z"] + kit_shapes.shapes(kind, v)["top"]
    if kind == "flat":
        return pl + v["slab"] + (v["parapet_h"] + v["coping_h"] if v["parapet_h"] > 0 else 0.0)
    t, th = _t_th(v)
    if kind == "shed":
        return pl + (v["width"] + v["back_over"]) * t + th
    return pl + v["width"] / 2 * t + th


def overhangs(v):
    """(along the length, across it) reach of the roof beyond the walls (rectangular kits)."""
    kind = v["kind"]
    if kind == "flat":
        return (v["coping_over"],) * 2 if v["parapet_h"] > 0 else (0.0, 0.0)
    if kind in ("hip", "pyramid"):
        return v["eave_over"], v["eave_over"]
    if kind == "shed":
        return v["gable_over"], max(v["eave_over"], v["back_over"])
    return v["gable_over"], v["eave_over"]


def _rot(v):
    y = math.radians(v["yaw_deg"])
    return np.array([[math.cos(y), -math.sin(y), 0.0], [math.sin(y), math.cos(y), 0.0], [0.0, 0.0, 1.0]])


def plan_outline(v):
    """World (x, y) corners of the part's roof outline in plan, CCW (the eave outline; rectangles with overhangs)."""
    if v["kind"] in APEX:
        loc = list(kit_shapes.shapes(v["kind"], v)["outline"])
    else:
        ox, oy = overhangs(v)
        a, b = v["length"] / 2 + ox, v["width"] / 2 + oy
        loc = [(-a, -b), (a, -b), (a, b), (-a, b)]
    R = _rot(v)[:2, :2]
    return np.asarray(loc, float) @ R.T + np.array([v["cx"], v["cy"]])


# ----------------------------------------------------------------------------- parameters
def _tag(part, card, i, used):
    pid, cid = str(part.get("id") or ""), str((card or {}).get("id") or "")
    t = pid[len(cid) + 1:] if cid and pid.startswith(cid + "_") else pid
    t = re.sub(r"[^A-Za-z0-9]", "", t)
    if not t or not t[0].isalpha() or t in used:
        t = "v{}".format(i + 1)
    used.add(t)
    return t


def _bounds(name, val, v):
    kind = v["kind"]
    if name == "cx" or name == "cy":
        return val - CELL, val + CELL
    if name == "yaw_deg":
        if kind in ("cone", "dome"):                          # N-gon: a corner moves one cell
            n = int(v.get("sides") or 0)
            span = 2 * v["radius"] / math.cos(math.pi / n) if n >= 3 else 2 * v["radius"]
        else:
            span = v["length"]
        d = math.degrees(math.atan(2 * CELL / max(span, 1.0)))
        return val - d, val + d
    if name in ("length", "width"):
        return max(1.0, val - 2 * CELL), val + 2 * CELL
    if name == "radius":
        return max(0.5, val - CELL), val + CELL
    if name in ("wall_h", "roof_h"):
        d = INLIER + CELL * math.tan(math.radians(_pitch(v)))
        return max(0.5 if name == "wall_h" else 0.2, val - d), val + d
    if name == "cap_h":
        return max(0.2, val - INLIER - CELL), val + INLIER + CELL
    if name == "pitch_deg":
        run = v["width"] if kind == "shed" else v["width"] / 2
        d = math.degrees(math.atan(2 * INLIER / max(run, 0.5)))
        return max(1.0, val - d), min(75.0, val + d)
    return max(0.0, val - CELL), val + CELL                   # overhangs


def _free(v):
    """the card numbers the outline fit may move. sides, arc_deg and bulge are shape choices, not measurements: kept.
    A whole round volume has no yaw."""
    kind = v["kind"]
    if kind in ("gable", "hip", "shed"):
        return list(CORE) + ["pitch_deg"]
    if kind == "flat":
        return list(CORE)
    if kind == "pyramid":
        return list(CORE) + ["roof_h"]
    polygon = int(v.get("sides") or 0) >= 3 or (kind == "cone" and v.get("arc_deg", 360.0) < 360.0 - 1e-6)
    return ["cx", "cy"] + (["yaw_deg"] if polygon else []) + ["radius", "wall_h",
                                                               "roof_h" if kind == "cone" else "cap_h"]


def model_spec(card):
    """(PARTS, PARAMS) for model.py. PARAMS = [(name, card value, lo, hi)]. Parts in one card symmetry group share
    one pitch parameter (the first part's), at the group's mean pitch, bounds covering every member's."""
    parts = card.get("parts") or []
    bad = [(p.get("id"), (p.get("fit") or {}).get("needs_review") or "kit {!r}".format(p.get("kit")))
           for p in parts if KIND.get(p.get("kit")) is None]
    if not parts or bad:
        raise ValueError("card parts without a kit (a person models them after review): "
                         + ("; ".join("{}: {}".format(i, w) for i, w in bad) or "no parts"))
    used, specs, params = set(), [], {}
    for i, p in enumerate(parts):
        v = part_values(p, card)
        tag = _tag(p, card, i, used)
        free = _free(v)
        free += [k for k in ("eave_over", "gable_over") if k in PASSED[v["kind"]] and k in (p.get("params") or {})
                 and not (v["kind"] == "dome")]
        mp = {}
        for k in free:
            nm = "{}_{}".format(tag, FREE[k])
            lo, hi = _bounds(k, v[k], v)
            params[nm] = [v[k], lo, hi]
            mp[k] = nm
        const = {k: val for k, val in v.items() if k not in mp}
        specs.append({"id": p.get("id"), "tag": tag, "kind": v["kind"], "contact": v["contact"], "map": mp,
                      "const": const})
    by_id = {s["id"]: s for s in specs}
    for p in parts:
        for grp in p.get("symmetry") or []:
            if grp.get("param") != "pitch_deg":
                continue
            members = [by_id[i] for i in [p.get("id")] + list(grp.get("with") or []) if i in by_id]
            members = [s for s in members if "pitch_deg" in s["map"]]
            if len(members) < 2:
                continue
            owner = members[0]["map"]["pitch_deg"]
            vals = [params[s["map"]["pitch_deg"]] for s in members]
            params[owner] = [float(np.mean([q[0] for q in vals])), min(q[1] for q in vals), max(q[2] for q in vals)]
            for s in members[1:]:
                old = s["map"]["pitch_deg"]
                if old != owner:
                    params.pop(old, None)
                    s["map"]["pitch_deg"] = owner
    PARAMS = [(n, round(q[0], 4), round(q[1], 4), round(q[2], 4)) for n, q in params.items()]
    return specs, PARAMS


# ----------------------------------------------------------------------------- geometry
def _values(spec, P):
    v = dict(spec["const"])
    v.update({k: float(P[n]) for k, n in spec["map"].items()})
    v["kind"], v["contact"] = spec["kind"], spec.get("contact", False)
    return v


def part_geometry(v, tag):
    """faces, edges of one part in world coordinates."""
    y = math.radians(v["yaw_deg"])
    R = np.array([[math.cos(y), -math.sin(y), 0.0], [math.sin(y), math.cos(y), 0.0], [0.0, 0.0, 1.0]])
    T = np.array([v["cx"], v["cy"], v["ground_z"]])
    F, E = [], []

    def face(nm, pts, part="walls"):
        F.append(("{}_{}_{}".format(tag, part, nm), np.asarray(pts, float) @ R.T + T))

    def edge(nm, g, A, B, part="walls"):
        E.append(("{}_{}_{}".format(tag, part, nm), g, np.asarray(A, float) @ R.T + T, np.asarray(B, float) @ R.T + T))

    if v["kind"] in APEX:                                     # pyramid / cone / dome: roof_kit's own vertex lists
        sh = kit_shapes.shapes(v["kind"], v)
        for part in ("walls", "roof"):
            verts, faces = sh[part]
            for i, f in enumerate(faces):
                face("f{}".format(i), [verts[k] for k in f], part)
        for nm, g, A, B in sh["edges"]:
            edge(nm, g, A, B, "walls" if g in ("ground", "wall_corner", "roof_wall") else "roof")
        return F, E

    hl, hw, pl, kind = v["length"] / 2, v["width"] / 2, v["wall_h"], v["kind"]
    c4 = [(-hl, -hw), (hl, -hw), (hl, hw), (-hl, hw)]

    def walls(tops, skip_corners=()):
        """four wall faces from z 0 to the top at each corner; corners and ground edges."""
        for i, nm in enumerate(("S", "E", "N", "W")):
            (u0, w0), (u1, w1) = c4[i], c4[(i + 1) % 4]
            face(nm, [(u0, w0, 0.0), (u1, w1, 0.0), (u1, w1, tops[(i + 1) % 4]), (u0, w0, tops[i])])
            edge("ground_{}".format(nm), "ground", (u0, w0, 0.0), (u1, w1, 0.0))
            if i not in skip_corners and tops[i] - 0.05 > CUT_H_LOCAL + 0.1:
                edge("corner_{}".format(i), "wall_corner", (u0, w0, CUT_H_LOCAL), (u0, w0, tops[i] - 0.05))

    if kind == "flat" and v["parapet_h"] <= 0:               # roof_kit.flat_house without a parapet: a flush slab
        z1 = pl + v["slab"]
        walls([z1] * 4)
        face("slab_top", [(x, y_, z1) for x, y_ in c4], "roof")
        for i, nm in enumerate(("S", "E", "N", "W")):
            (u0, w0), (u1, w1) = c4[i], c4[(i + 1) % 4]
            edge("slab_top_" + nm, "eave", (u0, w0, z1), (u1, w1, z1), "roof")
        return F, E
    if kind == "flat":
        z1 = pl + v["slab"] + v["parapet_h"]
        zc, co = z1 + v["coping_h"], v["coping_over"]
        walls([z1] * 4)
        a, b = hl + co, hw + co
        q = [(-a, -b), (a, -b), (a, b), (-a, b)]
        face("cap_top", [(x, y_, zc) for x, y_ in q], "roof")
        face("cap_bottom", [(x, y_, z1) for x, y_ in q], "roof")
        for i, nm in enumerate(("S", "E", "N", "W")):
            (u0, w0), (u1, w1) = q[i], q[(i + 1) % 4]
            face("cap_" + nm, [(u0, w0, z1), (u1, w1, z1), (u1, w1, zc), (u0, w0, zc)], "roof")
            edge("cap_top_" + nm, "cap", (u0, w0, zc), (u1, w1, zc), "roof")
            edge("cap_bot_" + nm, "cap", (u0, w0, z1), (u1, w1, z1), "roof")
            edge("wall_top_" + nm, "roof_wall", (c4[i][0], c4[i][1], z1), (c4[(i + 1) % 4][0], c4[(i + 1) % 4][1], z1))
        return F, E

    t, th = _t_th(v)
    eo = v["eave_over"]
    if kind == "shed":
        zf = lambda w: pl + (w + hw) * t                       # noqa: E731  underside height across the width
        zh = zf(hw)
        walls([pl, pl, zh, zh], skip_corners=(2, 3) if v["contact"] else ())
        y0, y1, X = -hw - eo, hw + v["back_over"], hl + v["gable_over"]
        for s, z_ in (("top", th), ("under", 0.0)):
            face("slab_" + s, [(-X, y0, zf(y0) + z_), (X, y0, zf(y0) + z_), (X, y1, zf(y1) + z_), (-X, y1, zf(y1) + z_)],
                 "roof")
        face("fascia_low", [(-X, y0, zf(y0)), (X, y0, zf(y0)), (X, y0, zf(y0) + th), (-X, y0, zf(y0) + th)], "roof")
        face("fascia_high", [(-X, y1, zf(y1)), (X, y1, zf(y1)), (X, y1, zf(y1) + th), (-X, y1, zf(y1) + th)], "roof")
        hi_g = "roof_wall" if v["contact"] else "eave"
        for s, z_ in (("top", th), ("bot", 0.0)):
            edge("eave_low_" + s, "eave", (-X, y0, zf(y0) + z_), (X, y0, zf(y0) + z_), "roof")
            edge("eave_high_" + s, hi_g, (-X, y1, zf(y1) + z_), (X, y1, zf(y1) + z_), "roof")
        for e, u in (("E", X), ("W", -X)):
            face("verge_" + e, [(u, y0, zf(y0)), (u, y1, zf(y1)), (u, y1, zf(y1) + th), (u, y0, zf(y0) + th)], "roof")
            for s, z_ in (("top", th), ("bot", 0.0)):
                edge("verge_{}_{}".format(s, e), "verge", (u, y0, zf(y0) + z_), (u, y1, zf(y1) + z_), "roof")
        edge("wall_top_low", "roof_wall", (-hl, -hw, pl), (hl, -hw, pl))
        return F, E

    wy, zr, ze = hw + eo, pl + hw * t, pl - eo * t
    if kind == "hip":
        walls([pl] * 4)
        lx = hl + eo
        rx = max(lx - wy, 0.0)
        bot = [(-lx, -wy, ze), (lx, -wy, ze), (lx, wy, ze), (-lx, wy, ze), (-rx, 0.0, zr), (rx, 0.0, zr)]
        top = [(x, y_, z + th) for x, y_, z in bot]
        for s, ring in (("top", top), ("under", bot)):
            for nm, idx in (("S", (0, 1, 5, 4)), ("E", (1, 2, 5)), ("N", (2, 3, 4, 5)), ("W", (3, 0, 4))):
                face("{}_{}".format(s, nm), [ring[i] for i in idx], "roof")
        for i, nm in enumerate(("S", "E", "N", "W")):
            j = (i + 1) % 4
            face("fascia_" + nm, [bot[i], bot[j], top[j], top[i]], "roof")
            edge("eave_top_" + nm, "eave", top[i], top[j], "roof")
            edge("eave_bot_" + nm, "eave", bot[i], bot[j], "roof")
            edge("wall_top_" + nm, "roof_wall", (c4[i][0], c4[i][1], pl), (c4[j][0], c4[j][1], pl))
        for i, r in ((0, 4), (1, 5), (2, 5), (3, 4)):
            edge("hip_{}".format(i), "hip", top[i], top[r], "roof")
        if rx > 0.05:
            edge("ridge", "ridge", top[4], top[5], "roof")
        return F, E

    # gable
    walls([pl] * 4)
    X = hl + v["gable_over"]
    for s, u in (("E", hl), ("W", -hl)):
        face("gable_" + s, [(u, -hw, pl), (u, hw, pl), (u, 0.0, zr)])
    for s, sg in (("S", -1), ("N", 1)):
        face("top_" + s, [(-X, sg * wy, ze + th), (X, sg * wy, ze + th), (X, 0, zr + th), (-X, 0, zr + th)], "roof")
        face("under_" + s, [(-X, sg * wy, ze), (X, sg * wy, ze), (X, 0, zr), (-X, 0, zr)], "roof")
        face("fascia_" + s, [(-X, sg * wy, ze), (X, sg * wy, ze), (X, sg * wy, ze + th), (-X, sg * wy, ze + th)], "roof")
        edge("eave_top_" + s, "eave", (-X, sg * wy, ze + th), (X, sg * wy, ze + th), "roof")
        edge("eave_bot_" + s, "eave", (-X, sg * wy, ze), (X, sg * wy, ze), "roof")
        edge("wall_top_" + s, "roof_wall", (-hl, sg * hw, pl), (hl, sg * hw, pl))
        for e, u in (("E", X), ("W", -X)):
            edge("verge_top_{}{}".format(e, s), "verge", (u, sg * wy, ze + th), (u, 0, zr + th), "roof")
            edge("verge_bot_{}{}".format(e, s), "verge", (u, sg * wy, ze), (u, 0, zr), "roof")
    for e, u in (("E", X), ("W", -X)):
        face("verge_" + e, [(u, -wy, ze), (u, 0, zr), (u, wy, ze), (u, wy, ze + th), (u, 0, zr + th), (u, -wy, ze + th)],
             "roof")
    edge("ridge", "ridge", (-X, 0, zr + th), (X, 0, zr + th), "roof")
    return F, E


CUT_H_LOCAL = 0.3        # wall-corner edges start at the silhouette cut height above the part's ground


def build_parts(PARTS, P):
    F, E = [], []
    for spec in PARTS:
        f, e = part_geometry(_values(spec, P), spec["tag"])
        F += f
        E += e
    return F, E


def part_of(name):
    bits = name.split("_")
    return "_".join(bits[:2]) if len(bits) > 1 else name


def view_edges(PARTS, P, C):
    """camera-dependent outline edges of the round parts seen from camera centre C (world; the card model's pose is
    the identity): shaft tangent lines and round-cone generators (kit_shapes.view_edges), in world coordinates."""
    out = []
    C = np.asarray(C, float)
    for spec in PARTS:
        if spec["kind"] not in ("cone", "dome"):
            continue
        v = _values(spec, P)
        R = _rot(v)
        T = np.array([v["cx"], v["cy"], v["ground_z"]])
        c_loc = (C - T) @ R                                    # world -> part frame
        for nm, g, A, B in kit_shapes.view_edges(v["kind"], v, c_loc, CUT_H_LOCAL):
            part = "walls" if g == "wall_corner" else "roof"
            out.append(("{}_{}_{}".format(spec["tag"], part, nm), g, np.asarray(A, float) @ R.T + T,
                        np.asarray(B, float) @ R.T + T))
    return out


def view_prefixes(PARTS):
    """name prefixes of the edges view_edges can return (pf_fit re-evaluates them per frame)."""
    out = []
    for spec in PARTS:
        if spec["kind"] in ("cone", "dome") and int(spec["const"].get("sides") or 0) < 3:
            out += ["{}_walls_vsil".format(spec["tag"])]
            if spec["kind"] == "cone":
                out += ["{}_roof_vgen".format(spec["tag"])]
    return tuple(out)
