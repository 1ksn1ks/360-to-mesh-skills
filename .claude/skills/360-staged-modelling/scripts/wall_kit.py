"""wall_kit.py - a wall or a post seated on the terrain under it. Inside Blender.

The free numbers are the footprint and the wall height. The base is the terrain height under that
point (support.py). A fence, a pole or a site wall uses the same call; pass a name such as
"Yard_fence" or "Yard_pole" so it stays ground contact and does not have to meet a roof.

    import wall_kit
    wall_kit.wall("B04", cx=12, cy=-3, yaw_deg=0, length=9, width=6, wall_h=3, terrain=terrain)
    wall_kit.post("B04", x=8, y=-1, house=house, terrain=terrain)
    wall_kit.wall("site", 0, 0, 0, 12, 0.2, 1.2, terrain=terrain, name="Yard_fence")
"""
import re

from mathutils import Matrix

import roof_kit
import support


def _ground_only(name):
    """A fence or a pole sits on the terrain. part_role wall/post would make it hold a roof up."""
    if support.BEARING_RX.search(name or ""):
        return False
    return bool(re.search(r"fence|pole", name or "", re.I))


def wall(bid, cx, cy, yaw_deg, length, width, wall_h, ground_z=0.0, terrain=None, building_id=None,
         part="", name=None, wall_mat=None, collection=None):
    """Closed wall solid. The bottom is the terrain; the top is wall_h above the highest point, level."""
    z0, plate, corners = roof_kit._seat(cx, cy, yaw_deg, length, width, wall_h, ground_z, terrain,
                                        building_id or bid)
    hl, hw = float(length) / 2.0, float(width) / 2.0
    if corners is not None:
        verts, faces = support.seated_box(hl, hw, corners, plate)
    else:
        verts, faces = roof_kit._box(-hl, hl, -hw, hw, 0.0, plate)
    nm = name or "{}{}walls".format(bid, ("_" + part) if part else "_")
    ob = roof_kit._solid(nm, verts, faces, roof_kit._frame(cx, cy, yaw_deg, z0), wall_mat, collection)
    ob["part_role"] = "base" if _ground_only(nm) else "wall"
    ob["support"] = "terrain"
    return ob


def post(bid, x, y, top_z=None, ground_z=0.0, terrain=None, building_id=None, house=None, size=0.2,
         part="", name=None, mat=None, collection=None):
    """A post from the terrain up to a derived top (the house plate when top_z is omitted)."""
    if top_z is None:
        if house is None:
            raise ValueError("no height for post")
        top_z = house.ground_z + house.wall_h
    who = building_id or (getattr(house, "building_id", None) if house is not None else None) or bid
    bot, top = support.post_span(x, y, terrain, top_z, who)
    h = float(size) / 2.0
    verts, faces = support.box_mesh(x - h, x + h, y - h, y + h, bot, top)
    nm = name or "{}{}post".format(bid, ("_" + part) if part else "_")
    ob = roof_kit._solid(nm, verts, faces, Matrix.Identity(4), mat, collection or (house.collection if house else None))
    ob["part_role"] = "base" if _ground_only(nm) else "post"
    ob["support"] = "terrain"
    return ob
