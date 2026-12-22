"""Mesh checks and file formats for the builder and the CLI (research note section 16.3). numpy only.

    rep = mesh_report(V, F)               # boundary / non-manifold edges, components, genus, volumes, ok
    ply = read_ply(path)                  # {"format", "comments", "elements": {name: {prop: array}}}
    write_obj(path, solids, part_names, materials)    # + .mtl, groups per part
    write_glb(path, solids, part_names, materials)    # one node per solid, one primitive per part
    write_ply(path, solids, part_names, materials)    # binary little-endian, part and colour per face
    read_obj(path), read_glb(path)        # read our own files back (tests, Blender bridge)

A solid is a dict {"name", "V" (n, 3) float64, "F" (m, 3) int, "face_part" (m,) int index into part_names}.
Watertight here means: every edge has exactly two faces that use it in opposite directions, and every connected
component encloses a positive volume (outward normals). The check never asks manifold3d (section 16.1, item 2).
The PLY parser follows the PLY format description; plyfile is GPL-3.0 and is not used.
"""
import json
import struct

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

PLY_TYPES = {"char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1", "short": "i2", "int16": "i2",
             "ushort": "u2", "uint16": "u2", "int": "i4", "int32": "i4", "uint": "u4", "uint32": "u4",
             "float": "f4", "float32": "f4", "double": "f8", "float64": "f8"}
PLY_FORMATS = {"ascii": None, "binary_little_endian": "<", "binary_big_endian": ">"}


class PlyError(ValueError):
    pass


# ----------------------------------------------------------------------------- watertight check

def mesh_report(V, F):
    """Edge, component and volume statistics of a triangle mesh; ok when closed, 2-manifold and outward."""
    V = np.asarray(V, float)
    F = np.asarray(F, np.int64).reshape(-1, 3)
    out = {"n_vertices": int(len(np.unique(F))) if len(F) else 0, "n_faces": int(len(F))}
    if len(F) == 0:
        out.update(boundary_edges=0, nonmanifold_edges=0, degenerate_faces=0, components=0, euler=[], genus=[],
                   volumes=[], volume=0.0, watertight=False, outward=False, ok=False)
        return out
    degen = int(np.sum((F[:, 0] == F[:, 1]) | (F[:, 1] == F[:, 2]) | (F[:, 2] == F[:, 0])))
    a = F.reshape(-1)
    b = F[:, [1, 2, 0]].reshape(-1)
    n_v = int(F.max()) + 1
    und = np.minimum(a, b) * n_v + np.maximum(a, b)
    directed = a * n_v + b
    ukeys, ucount = np.unique(und, return_counts=True)
    dkeys, dcount = np.unique(directed, return_counts=True)
    boundary = int(np.sum(ucount == 1))
    over = int(np.sum(ucount > 2))
    same_dir = int(np.sum(dcount > 1))                       # an edge used twice in one direction: flipped face
    adj = coo_matrix((np.ones(len(a)), (a, b)), shape=(n_v, n_v))
    n_comp, lab = connected_components(adj, directed=False)
    fcomp = lab[F[:, 0]]
    used = np.zeros(n_v, bool)
    used[F.reshape(-1)] = True
    comps = sorted(set(fcomp.tolist()))
    euler, genus, vols = [], [], []
    c0 = V[used].mean(0)
    X = V - c0                                               # volumes about the centroid: no cancellation at 1e5 m
    tri_vol = np.einsum("ij,ij->i", X[F[:, 0]], np.cross(X[F[:, 1]], X[F[:, 2]])) / 6.0
    for c in comps:
        sel = fcomp == c
        Fc = F[sel]
        nv = len(np.unique(Fc))
        ne = len(np.unique(np.minimum(Fc.reshape(-1), Fc[:, [1, 2, 0]].reshape(-1)) * n_v
                           + np.maximum(Fc.reshape(-1), Fc[:, [1, 2, 0]].reshape(-1))))
        chi = nv - ne + len(Fc)
        euler.append(int(chi))
        genus.append((2 - chi) / 2.0)
        vols.append(float(tri_vol[sel].sum()))
    watertight = boundary == 0 and over == 0 and same_dir == 0 and degen == 0
    outward = all(v > 0 for v in vols)
    out.update(boundary_edges=boundary, nonmanifold_edges=over + same_dir, degenerate_faces=degen,
               components=len(comps), euler=euler, genus=genus, volumes=vols, volume=float(sum(vols)),
               watertight=bool(watertight), outward=bool(outward), ok=bool(watertight and outward))
    return out


# ----------------------------------------------------------------------------- PLY

def _ply_header(raw):
    end = raw.find(b"end_header")
    if not raw.startswith(b"ply") or end < 0:
        raise PlyError("not a PLY file (no 'ply' magic or no end_header)")
    nl = raw.find(b"\n", end)
    body = nl + 1 if nl >= 0 else len(raw)
    lines = raw[:end].decode("ascii", "replace").splitlines()[1:]
    fmt, elements, comments = None, [], []
    for ln in lines:
        tok = ln.split()
        if not tok:
            continue
        if tok[0] == "format":
            if len(tok) < 2 or tok[1] not in PLY_FORMATS:
                raise PlyError(f"unknown PLY format {' '.join(tok[1:])!r}")
            fmt = tok[1]
        elif tok[0] in ("comment", "obj_info"):
            comments.append(ln.split(None, 1)[1] if len(tok) > 1 else "")
        elif tok[0] == "element":
            if len(tok) != 3 or not tok[2].isdigit():
                raise PlyError(f"bad element line {ln!r}")
            elements.append({"name": tok[1], "count": int(tok[2]), "props": []})
        elif tok[0] == "property":
            if not elements:
                raise PlyError("property before any element")
            if tok[1] == "list":
                if len(tok) != 5 or tok[2] not in PLY_TYPES or tok[3] not in PLY_TYPES:
                    raise PlyError(f"bad list property {ln!r}")
                elements[-1]["props"].append((tok[4], PLY_TYPES[tok[2]], PLY_TYPES[tok[3]]))
            else:
                if len(tok) != 3 or tok[1] not in PLY_TYPES:
                    raise PlyError(f"bad property {ln!r}")
                elements[-1]["props"].append((tok[2], PLY_TYPES[tok[1]], None))
        else:
            raise PlyError(f"unknown header line {ln!r}")
    if fmt is None:
        raise PlyError("PLY header has no format line")
    return fmt, elements, comments, body


def read_ply(path, only=None):
    """Parse a PLY file. only: element names to keep (others are skipped when possible)."""
    with open(path, "rb") as fh:
        raw = fh.read()
    fmt, elements, comments, body = _ply_header(raw)
    out = {"format": fmt, "comments": comments, "elements": {}}
    if fmt == "ascii":
        tok = raw[body:].split()
        pos = 0
        for el in elements:
            scal = all(p[2] is None for p in el["props"])
            k = len(el["props"])
            if scal:
                need = el["count"] * k
                if pos + need > len(tok):
                    raise PlyError(f"truncated ASCII body in element {el['name']!r}")
                try:
                    arr = np.array(tok[pos:pos + need], dtype=float).reshape(el["count"], k)
                except ValueError as e:
                    raise PlyError(f"non-numeric value in element {el['name']!r}") from e
                pos += need
                out["elements"][el["name"]] = {p[0]: arr[:, i].astype(p[1]) for i, p in enumerate(el["props"])}
                continue
            cols = {p[0]: [] for p in el["props"]}
            try:
                for _ in range(el["count"]):
                    for name, t, item in el["props"]:
                        if item is None:
                            cols[name].append(float(tok[pos]))
                            pos += 1
                        else:
                            n = int(tok[pos])
                            cols[name].append([float(x) for x in tok[pos + 1:pos + 1 + n]])
                            if len(cols[name][-1]) != n:
                                raise IndexError
                            pos += 1 + n
            except (IndexError, ValueError) as e:
                raise PlyError(f"truncated or malformed ASCII element {el['name']!r}") from e
            out["elements"][el["name"]] = cols
        return out
    endian = PLY_FORMATS[fmt]
    pos = body
    for el in elements:
        if all(p[2] is None for p in el["props"]):
            dt = np.dtype([(p[0], endian + p[1]) for p in el["props"]])
            need = dt.itemsize * el["count"]
            if pos + need > len(raw):
                raise PlyError(f"truncated binary body in element {el['name']!r} "
                               f"({len(raw) - pos} of {need} bytes)")
            arr = np.frombuffer(raw, dtype=dt, count=el["count"], offset=pos)
            pos += need
            if only is None or el["name"] in only:
                out["elements"][el["name"]] = {p[0]: arr[p[0]].astype(p[1]) for p in el["props"]}
            continue
        if only is not None and el["name"] not in only and all(e["name"] not in only for e in elements
                                                                if elements.index(e) > elements.index(el)):
            break
        cols = {p[0]: [] for p in el["props"]}
        try:
            for _ in range(el["count"]):
                for name, t, item in el["props"]:
                    if item is None:
                        v = np.frombuffer(raw, endian + t, 1, pos)[0]
                        pos += np.dtype(t).itemsize
                        cols[name].append(v.item())
                    else:
                        n = int(np.frombuffer(raw, endian + t, 1, pos)[0])
                        pos += np.dtype(t).itemsize
                        v = np.frombuffer(raw, endian + item, n, pos)
                        if len(v) != n:
                            raise ValueError
                        pos += np.dtype(item).itemsize * n
                        cols[name].append(v.tolist())
        except ValueError as e:
            raise PlyError(f"truncated binary element {el['name']!r}") from e
        out["elements"][el["name"]] = cols
    return out


def write_ply(path, solids, part_names, materials=None, comment="udecomp build"):
    """Binary little-endian PLY: double positions; per face its solid, its part and the part's sRGB colour."""
    materials = materials or {}
    Vs, Fs, S, Pt = [], [], [], []
    off = 0
    for k, s in enumerate(solids):
        Vs.append(np.asarray(s["V"], float))
        Fs.append(np.asarray(s["F"], np.int64) + off)
        S.append(np.full(len(s["F"]), k))
        Pt.append(np.asarray(s["face_part"], np.int64))
        off += len(s["V"])
    V = np.concatenate(Vs) if Vs else np.zeros((0, 3))
    F = np.concatenate(Fs) if Fs else np.zeros((0, 3), np.int64)
    S = np.concatenate(S) if S else np.zeros(0, np.int64)
    Pt = np.concatenate(Pt) if Pt else np.zeros(0, np.int64)
    rgb = np.array([_srgb8(materials.get(n)) for n in part_names], np.uint8).reshape(-1, 3)
    head = ["ply", "format binary_little_endian 1.0", f"comment {comment}"]
    head += [f"comment part {i} {n}" for i, n in enumerate(part_names)]
    head += [f"comment solid {i} {s['name']}" for i, s in enumerate(solids)]
    head += [f"element vertex {len(V)}", "property double x", "property double y", "property double z",
             f"element face {len(F)}", "property list uchar int vertex_indices", "property int solid",
             "property int part", "property uchar red", "property uchar green", "property uchar blue",
             "end_header"]
    fdt = np.dtype([("n", "u1"), ("v", "<i4", (3,)), ("solid", "<i4"), ("part", "<i4"), ("red", "u1"),
                    ("green", "u1"), ("blue", "u1")])
    fa = np.zeros(len(F), fdt)
    fa["n"] = 3
    fa["v"] = F
    fa["solid"] = S
    fa["part"] = Pt
    if len(F):
        fa["red"], fa["green"], fa["blue"] = rgb[Pt, 0], rgb[Pt, 1], rgb[Pt, 2]
    with open(path, "wb") as fh:
        fh.write(("\n".join(head) + "\n").encode("ascii"))
        fh.write(np.ascontiguousarray(V, "<f8").tobytes())
        fh.write(fa.tobytes())


# ----------------------------------------------------------------------------- colour

def srgb_to_linear(c):
    c = np.clip(np.asarray(c, float), 0.0, 1.0)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _srgb8(mat):
    c = (mat or {}).get("base_color_srgb", [0.8, 0.8, 0.8])
    return [int(round(255 * min(max(float(x), 0.0), 1.0))) for x in c[:3]]


# ----------------------------------------------------------------------------- OBJ

def write_obj(path, solids, part_names, materials=None):
    """OBJ + MTL: one object per solid, one group and material per part, float64 positions as text."""
    from pathlib import Path
    materials = materials or {}
    path = Path(path)
    mtl = path.with_suffix(".mtl")
    lines = ["# udecomp build: watertight solids, one group per part", f"mtllib {mtl.name}"]
    off = 1
    for s in solids:
        lines.append(f"o {s['name']}")
        lines += ["v %.6f %.6f %.6f" % tuple(v) for v in np.asarray(s["V"], float)]
        F = np.asarray(s["F"], np.int64) + off
        fp = np.asarray(s["face_part"], np.int64)
        for k in sorted(set(fp.tolist())):
            lines.append(f"g {part_names[k]}")
            lines.append(f"usemtl {part_names[k]}")
            lines += ["f %d %d %d" % tuple(f) for f in F[fp == k]]
        off += len(s["V"])
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    m = ["# udecomp materials: measured median sRGB (Kd), PBR roughness (Pr) and metallic (Pm)"]
    for n in part_names:
        mat = materials.get(n) or {}
        c = [min(max(float(x), 0.0), 1.0) for x in mat.get("base_color_srgb", [0.8, 0.8, 0.8])[:3]]
        m += [f"newmtl {n}", "Kd %.6f %.6f %.6f" % tuple(c), "Ka 0 0 0", "Ks 0 0 0", "d 1",
              "Pr %.4f" % float(mat.get("roughness", 0.5)), "Pm %.4f" % float(mat.get("metallic", 0.0)),
              f"# colour_source {mat.get('colour_source', 'none')}; pbr_source {mat.get('pbr_source', 'default')}"]
    mtl.write_text("\n".join(m) + "\n", encoding="ascii")
    return path, mtl


def read_obj(path):
    """Our own OBJ back: [{"name", "V", "F", "face_part"}], part names (in order of first use)."""
    solids, names, index = [], [], {}
    Vall = []
    cur, part = None, None
    with open(path, encoding="ascii") as fh:
        for ln in fh:
            tok = ln.split()
            if not tok:
                continue
            if tok[0] == "o":
                cur = {"name": tok[1], "F": [], "face_part": []}
                solids.append(cur)
            elif tok[0] == "v":
                Vall.append([float(x) for x in tok[1:4]])
            elif tok[0] == "g":
                part = tok[1]
                if part not in index:
                    index[part] = len(names)
                    names.append(part)
            elif tok[0] == "f":
                cur["F"].append([int(x.split("/")[0]) - 1 for x in tok[1:4]])
                cur["face_part"].append(index[part])
    Vall = np.asarray(Vall, float).reshape(-1, 3)
    for s in solids:
        F = np.asarray(s["F"], np.int64).reshape(-1, 3)
        used = np.unique(F)
        remap = np.full(len(Vall), -1, np.int64)
        remap[used] = np.arange(len(used))
        s["V"], s["F"], s["face_part"] = Vall[used], remap[F], np.asarray(s["face_part"], np.int64)
    return solids, names


# ----------------------------------------------------------------------------- GLB (glTF 2.0 binary)

GLB_MAGIC, CHUNK_JSON, CHUNK_BIN = 0x46546C67, 0x4E4F534A, 0x004E4942


def write_glb(path, solids, part_names, materials=None, extras=None):
    """One node per solid (translation = the solid's origin, float64 in JSON), one primitive per part sharing one
    POSITION accessor (float32 relative to the origin), uint32 indices, no NORMAL (implicit flat normals),
    pbrMetallicRoughness materials in linear colour."""
    materials = materials or {}
    blob = bytearray()
    views, accessors, meshes, nodes = [], [], [], []

    def add_view(data, target):
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
        blob.extend(data)
        return len(views) - 1

    mats = []
    for n in part_names:
        mat = materials.get(n) or {}
        lin = srgb_to_linear(mat.get("base_color_srgb", [0.8, 0.8, 0.8])[:3]).tolist()
        mats.append({"name": n, "pbrMetallicRoughness": {
            "baseColorFactor": [round(x, 6) for x in lin] + [1.0],
            "metallicFactor": float(mat.get("metallic", 0.0)), "roughnessFactor": float(mat.get("roughness", 0.5))},
            "extras": {"udecomp_part": n, "colour_source": mat.get("colour_source", "none"),
                       "pbr_source": mat.get("pbr_source", "default, not measured")}})
    for s in solids:
        V = np.asarray(s["V"], float)
        o = np.floor(V.min(0)) if len(V) else np.zeros(3)
        Vl = (V - o).astype("<f4")
        pv = add_view(Vl.tobytes(), 34962)
        accessors.append({"bufferView": pv, "componentType": 5126, "count": len(Vl), "type": "VEC3",
                          "min": Vl.min(0).tolist(), "max": Vl.max(0).tolist()})
        pacc = len(accessors) - 1
        prims = []
        F = np.asarray(s["F"], np.int64)
        fp = np.asarray(s["face_part"], np.int64)
        for k in sorted(set(fp.tolist())):
            idx = F[fp == k].astype("<u4").reshape(-1)
            iv = add_view(idx.tobytes(), 34963)
            accessors.append({"bufferView": iv, "componentType": 5125, "count": len(idx), "type": "SCALAR"})
            prims.append({"attributes": {"POSITION": pacc}, "indices": len(accessors) - 1, "material": k,
                          "mode": 4})
        meshes.append({"name": s["name"], "primitives": prims})
        nodes.append({"name": s["name"], "mesh": len(meshes) - 1, "translation": [float(x) for x in o]})
    while len(blob) % 4:
        blob.append(0)
    doc = {"asset": {"version": "2.0", "generator": "udecomp (MIT)"}, "scene": 0,
           "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes, "meshes": meshes, "materials": mats,
           "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}
    if extras:
        doc["extras"] = extras
    js = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8")
    js += b" " * ((4 - len(js) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(blob)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<III", GLB_MAGIC, 2, total))
        fh.write(struct.pack("<II", len(js), CHUNK_JSON) + js)
        fh.write(struct.pack("<II", len(blob), CHUNK_BIN) + bytes(blob))


def read_glb(path):
    """Our own GLB back: solids in world coordinates (node translation added), part names, materials."""
    raw = open(path, "rb").read()
    magic, version, total = struct.unpack_from("<III", raw, 0)
    if magic != GLB_MAGIC or version != 2 or total != len(raw):
        raise ValueError("not a glTF 2.0 binary")
    jl, jt = struct.unpack_from("<II", raw, 12)
    doc = json.loads(raw[20:20 + jl])
    bl, bt = struct.unpack_from("<II", raw, 20 + jl)
    if jt != CHUNK_JSON or bt != CHUNK_BIN:
        raise ValueError("bad GLB chunk order")
    bin0 = 28 + jl

    def acc(i):
        a = doc["accessors"][i]
        v = doc["bufferViews"][a["bufferView"]]
        dt = {5126: "<f4", 5125: "<u4"}[a["componentType"]]
        n = a["count"] * (3 if a["type"] == "VEC3" else 1)
        arr = np.frombuffer(raw, dt, n, bin0 + v["byteOffset"])
        return arr.reshape(-1, 3) if a["type"] == "VEC3" else arr
    names = [m["name"] for m in doc["materials"]]
    solids = []
    for nd in doc["nodes"]:
        mesh = doc["meshes"][nd["mesh"]]
        V = None
        F, fp = [], []
        for pr in mesh["primitives"]:
            V = acc(pr["attributes"]["POSITION"]).astype(float) + np.asarray(nd.get("translation", [0, 0, 0]))
            idx = acc(pr["indices"]).astype(np.int64).reshape(-1, 3)
            F.append(idx)
            fp.append(np.full(len(idx), pr["material"]))
        solids.append({"name": nd["name"], "V": V, "F": np.concatenate(F), "face_part": np.concatenate(fp)})
    return solids, names, doc
