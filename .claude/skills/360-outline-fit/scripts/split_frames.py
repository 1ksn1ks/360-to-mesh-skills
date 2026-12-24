#!/usr/bin/env python3
"""split_frames.py - proof frames (the fit) and held-out frames (the score) for one part.

docs/research/held-out-frames.md has the derivation. The frames that see a part are split into:
  proof     3-5 frames the fit may use, two of them >= MIN_SPREAD_DEG apart;
  held_out  every other frame that sees the part; the fit never uses them, pf_fit scores them afterwards;
  set_aside the other views of a proof frame's camera position (same centre within 1 mm): dependent on a proof frame,
            so neither fitted nor counted as held out (a group is never split, as in scikit-learn's GroupKFold).

Angle = the 3D angle between the viewing rays (camera centre - part centre) of two frames: COLMAP's triangulation
angle, taken at the part. It fixes depth and size for cameras around, above or inside the object alike; a horizontal
azimuth calls two near-nadir views 180 deg apart and a low and a high view of one face 0 deg apart.

Candidates, best first:
  --frames-used <out-dir>/frames_used.json   pf_fit's own selection for the part's model (in view, unoccluded, sharp;
                                             exactly the frames --only-frames can pick). The part centre comes from
                                             its az/el/dist (pf_fit measures them from the model's vertex mean).
  --visible f1,f2,... --center x,y,z         a visibility list in rank order and the part centre.
  --box x0,y0,z0,x1,y1,z1                    frames whose image holds the box (pf_fit's in-view rule: every corner
                                             >= 1.5 m in front, >= 75 % of the 8 corners inside); no occlusion test.

Writes <out-dir>/split.json and prints the pf_fit fit and held-out score lines. Exit 0 = ok or few, 1 = narrow,
2 = bad input. Standard library only; no randomness: the same input gives the same file.
"""
import argparse
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
### view budget (was view_budget.py): 12 sectors of 30 deg, 2 each, 24 views, 1 mm
SECTOR_DEG = 30.0
N_SECTORS = int(round(360.0 / SECTOR_DEG))
PER_SECTOR = 2
VIEW_BUDGET = N_SECTORS * PER_SECTOR
SAME_CENTRE_M = 0.001

def sector_of(az_deg):
    return int(math.floor(float(az_deg) % 360.0 / SECTOR_DEG)) % N_SECTORS

def _same_place(a, b, tol=SAME_CENTRE_M):
    if a is None or b is None:
        return False
    return math.sqrt(sum(((float(x) - float(y)) ** 2 for x, y in zip(a, b)))) < tol

def select(items, budget=VIEW_BUDGET, name=lambda it: it['name'], az=lambda it: it['az'], score=lambda it: it['score'], centre=lambda it: it.get('centre')):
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
    chosen, centres = ([], [])
    while len(chosen) < budget:
        progressed = False
        for s in sorted(sectors):
            if len(chosen) >= budget:
                break
            pool = sectors[s]
            if not pool:
                continue
            pick = next((i for i in pool if not any((_same_place(centre(items[i]), c) for c in centres))), pool[0])
            pool.remove(pick)
            chosen.append(pick)
            centres.append(centre(items[pick]))
            progressed = True
        if not progressed:
            break
    keep = set(chosen)
    return [it for i, it in enumerate(items) if i in keep]

SCHEMA = "frame-split/1"
SPLIT_FILE = "split.json"
HELDOUT_TAG = "heldout"                 # pf_fit --tag heldout -> metrics_heldout.json; metrics.json stays the proof fit
MIN_SPREAD_DEG = SECTOR_DEG             # the method's "two proof frames >= 30 deg apart" = one view_budget sector
PROOF_MIN, PROOF_MAX = 3, 5             # the method's "top 3-5" proof frames
IN_VIEW, MIN_DEPTH_M, BORDER_PX = 0.75, 1.5, 3   # pf_fit.select_frames in-view rule
AXES_COND = 1e-3                        # optical-axis centre: refuse nearly parallel axes (numerical, not a tuning)


# ----------------------------------------------------------------------------- small vector helpers
def _sub(a, b):
    return [float(x) - float(y) for x, y in zip(a, b)]


def _dot(a, b):
    return sum(float(x) * float(y) for x, y in zip(a, b))


def _norm(a):
    return math.sqrt(_dot(a, a))


def ray_angle_deg(centre, a, b):
    """3D angle (deg) at `centre` between the rays to camera centres a and b; 0 when either coincides with it."""
    u, v = _sub(a, centre), _sub(b, centre)
    nu, nv = _norm(u), _norm(v)
    if nu < 1e-12 or nv < 1e-12:
        return 0.0
    c = max(-1.0, min(1.0, _dot(u, v) / (nu * nv)))
    return math.degrees(math.acos(c))


def same_place(a, b, tol=SAME_CENTRE_M):
    return a is not None and b is not None and _norm(_sub(a, b)) < tol


def max_spread(centre, cams):
    """largest pairwise ray angle among camera centres `cams` (list), 0.0 for fewer than two."""
    best = 0.0
    for i in range(len(cams)):
        for j in range(i + 1, len(cams)):
            best = max(best, ray_angle_deg(centre, cams[i], cams[j]))
    return best


# ----------------------------------------------------------------------------- cameras
def read_cameras(path):
    """{name: camera} from raw/frames.json ({"frames": [{name, file, width, height, fx, fy, cx, cy, c2w}]}, OpenCV
    c2w) or a nerfstudio transforms.json (OpenGL transform_matrix, flipped as frame.py does). camera: C (centre),
    R (c2w rotation rows), fx, fy, cx, cy, W, H."""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    out = {}
    for fr in data.get("frames") or []:
        name = fr.get("name") or os.path.splitext(os.path.basename(fr.get("file") or fr.get("file_path") or ""))[0]
        g = lambda k: fr.get(k, data.get(k))  # noqa: E731
        if "c2w" in fr:
            m = [[float(x) for x in row] for row in fr["c2w"]]
        elif "transform_matrix" in fr:
            m = [[float(x) for x in row] for row in fr["transform_matrix"]]
            for row in m[:3]:
                row[1], row[2] = -row[1], -row[2]
        else:
            continue
        w = int(g("width") or g("w") or 0)
        h = int(g("height") or g("h") or 0)
        fx = float(g("fx") or g("fl_x") or 0.0)
        out[str(name)] = {
            "C": [m[0][3], m[1][3], m[2][3]], "R": [row[:3] for row in m[:3]],
            "fx": fx, "fy": float(g("fy") or g("fl_y") or fx),
            "cx": float(g("cx") if g("cx") is not None else w / 2.0),
            "cy": float(g("cy") if g("cy") is not None else h / 2.0), "W": w, "H": h}
    return out


def project(cam, X):
    """(u, v, depth) of world point X in an OpenCV pinhole camera."""
    d = _sub(X, cam["C"])
    R = cam["R"]
    xc = [R[0][k] * d[0] + R[1][k] * d[1] + R[2][k] * d[2] for k in range(3)]     # R^T d
    z = xc[2]
    zs = max(z, 1e-6)
    return cam["fx"] * xc[0] / zs + cam["cx"], cam["fy"] * xc[1] / zs + cam["cy"], z


def lookup(cams, name):
    """the camera of `name`, matched without regard to letter case (PARTS.md cells are read lower case)."""
    if name in cams:
        return cams[name]
    low = {k.lower(): v for k, v in cams.items()}
    return low.get(str(name).lower())


# ----------------------------------------------------------------------------- part centres
def _median(vals):
    s = sorted(vals)
    n = len(s)
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def centre_from_frames_used(entries, cams):
    """pf_fit writes az, el, dist of (camera - model vertex mean) per frame: centre = C - dist * dir, median per axis.
    None when no entry has a camera."""
    pts = []
    for o in entries or []:
        cam = lookup(cams, o.get("frame", "")) if isinstance(o, dict) else None
        try:
            az, el, dist = math.radians(float(o["az"])), math.radians(float(o["el"])), float(o["dist"])
        except (KeyError, TypeError, ValueError):
            continue
        if cam is None:
            continue
        dv = (dist * math.cos(el) * math.cos(az), dist * math.cos(el) * math.sin(az), dist * math.sin(el))
        pts.append([cam["C"][k] - dv[k] for k in range(3)])
    if not pts:
        return None
    return [_median([p[k] for p in pts]) for k in range(3)]


def _sym_eig_ratio(A):
    """smallest / largest eigenvalue of a symmetric positive semi-definite 3x3 (closed form)."""
    p1 = A[0][1] ** 2 + A[0][2] ** 2 + A[1][2] ** 2
    q = (A[0][0] + A[1][1] + A[2][2]) / 3.0
    if p1 < 1e-18:
        ev = sorted([A[0][0], A[1][1], A[2][2]])
    else:
        p2 = sum((A[i][i] - q) ** 2 for i in range(3)) + 2 * p1
        p = math.sqrt(p2 / 6.0)
        B = [[(A[i][j] - (q if i == j else 0.0)) / p for j in range(3)] for i in range(3)]
        r = _det3(B) / 2.0
        phi = math.acos(max(-1.0, min(1.0, r))) / 3.0
        e1 = q + 2 * p * math.cos(phi)
        e3 = q + 2 * p * math.cos(phi + 2 * math.pi / 3)
        ev = sorted([e1, 3 * q - e1 - e3, e3])
    return 0.0 if ev[2] <= 0 else max(ev[0], 0.0) / ev[2]


def _det3(m):
    return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))


def axes_centre(cams_list):
    """least-squares point closest to the optical axes (midpoint method, Hartley & Zisserman ch. 12); None when there
    are fewer than two cameras or the axes are nearly parallel."""
    if len(cams_list) < 2:
        return None
    A = [[0.0] * 3 for _ in range(3)]
    b = [0.0] * 3
    for cam in cams_list:
        d = [cam["R"][k][2] for k in range(3)]         # look direction = third column of c2w
        n = _norm(d) or 1.0
        d = [x / n for x in d]
        P = [[(1.0 if i == j else 0.0) - d[i] * d[j] for j in range(3)] for i in range(3)]
        for i in range(3):
            for j in range(3):
                A[i][j] += P[i][j]
            b[i] += sum(P[i][j] * cam["C"][j] for j in range(3))
    if _sym_eig_ratio(A) < AXES_COND:
        return None
    D = _det3(A)
    out = []
    for k in range(3):
        M = [[(b[i] if j == k else A[i][j]) for j in range(3)] for i in range(3)]
        out.append(_det3(M) / D)
    return out


# ----------------------------------------------------------------------------- candidates
def box_candidates(cams, box):
    """frame names whose image holds the box (pf_fit's in-view rule), best (largest projection) first."""
    x0, y0, z0, x1, y1, z1 = [float(v) for v in box]
    corners = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    out = []
    for name in sorted(cams):
        cam = cams[name]
        if cam["W"] <= 0 or cam["H"] <= 0:
            continue
        uvz = [project(cam, c) for c in corners]
        if any(z < MIN_DEPTH_M for _u, _v, z in uvz):
            continue
        inside = sum(1 for u, v, _z in uvz if BORDER_PX < u < cam["W"] - BORDER_PX and BORDER_PX < v < cam["H"] - BORDER_PX)
        if inside / 8.0 < IN_VIEW:
            continue
        us, vs = [u for u, _v, _z in uvz], [v for _u, v, _z in uvz]
        out.append((-math.hypot(max(us) - min(us), max(vs) - min(vs)), name))
    return [n for _s, n in sorted(out)]


def groups_of(order, cams):
    """frames in rank order -> groups of one camera position (centres within SAME_CENTRE_M), in rank order."""
    groups = []
    for name in order:
        C = cams[name]["C"]
        for g in groups:
            if same_place(cams[g[0]]["C"], C):
                g.append(name)
                break
        else:
            groups.append([name])
    return groups


def proof_size(n_groups):
    """3-5 proof positions (the method), at least one held-out position whenever a third exists, at least 2."""
    if n_groups <= 2:
        return n_groups
    return max(2, min(PROOF_MAX, max(PROOF_MIN, n_groups // 2), n_groups - 1))


# ----------------------------------------------------------------------------- the split
def split(order, cams, centre, part="", min_spread=MIN_SPREAD_DEG):
    """-> split dict. order: candidate frame names best first (each must be in cams)."""
    order = [n for i, n in enumerate(order) if n not in order[:i]]
    groups = groups_of(order, cams)
    reps = [g[0] for g in groups]
    C = [cams[r]["C"] for r in reps]
    n = len(groups)
    k = proof_size(n)
    ang = lambda i, j: ray_angle_deg(centre, C[i], C[j])  # noqa: E731
    chosen = []
    if n >= 2:
        pairs = [(i + j, i, j) for i in range(n) for j in range(i + 1, n)]
        good = sorted(p for p in pairs if ang(p[1], p[2]) >= min_spread)
        if good:
            chosen = [good[0][1], good[0][2]]
        else:                                           # narrow: the widest pair, so the row shows how narrow
            best = min(pairs, key=lambda p: (-round(ang(p[1], p[2]), 9), p[0], p[1]))
            chosen = [best[1], best[2]]
    elif n == 1:
        chosen = [0]
    while len(chosen) < k:
        rest = [i for i in range(n) if i not in chosen]
        nxt = min(rest, key=lambda i: (-round(min(ang(i, j) for j in chosen), 9), i))
        chosen.append(nxt)
    chosen.sort()
    proof = [reps[i] for i in chosen]
    set_aside = [m for i in chosen for m in groups[i][1:]]
    held = [m for i in range(n) if i not in chosen for m in groups[i]]
    spread = max_spread(centre, [C[i] for i in chosen])
    if n < 2 or spread < min_spread:
        status, reason = "narrow", (f"no two positions that see the part are >= {min_spread:g} deg apart (widest "
                                    f"{spread:.1f} deg): seen from a narrow arc only; needs more views or review")
    elif not held:
        status, reason = "few", f"only {n} camera position(s) see the part: no held-out frame can exist"
    else:
        status, reason = "ok", f"{len(proof)} proof, {len(held)} held-out frame(s), spread {spread:.1f} deg"
    return {"schema": SCHEMA, "part": part, "centre": [round(float(x), 4) for x in centre], "angle": "ray",
            "min_spread_deg": min_spread, "spread_deg": round(spread, 1), "status": status, "reason": reason,
            "proof": proof, "held_out": held, "set_aside": set_aside, "groups": n, "candidates": order}


def dumps(doc):
    return json.dumps(doc, indent=1) + "\n"


def write_split(out_dir, doc):
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, SPLIT_FILE)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(dumps(doc))
    os.replace(tmp, path)
    return path


def read_split(folder):
    """split.json of a fit folder, or None."""
    try:
        with open(os.path.join(folder, SPLIT_FILE), "r", encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and doc.get("schema") == SCHEMA else None


def _floats(text, n, flag):
    try:
        vals = [float(v) for v in str(text).split(",")]
    except ValueError:
        vals = []
    if len(vals) != n:
        raise SystemExit(f"split_frames: {flag} needs {n} comma-separated numbers")
    return vals


def _split_main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--frames", required=True, help="raw/frames.json (solved cameras)")
    ap.add_argument("--frames-used", help="the part's pf_fit frames_used.json (pf_fit --init on the part model)")
    ap.add_argument("--visible", help="comma-separated frame names that see the part, best first")
    ap.add_argument("--center", help="part centre x,y,z (with --visible)")
    ap.add_argument("--box", help="part box x0,y0,z0,x1,y1,z1")
    ap.add_argument("--part", default="", help="PARTS.md id")
    ap.add_argument("--out-dir", help="where split.json goes (default: the folder of --frames-used)")
    ap.add_argument("--min-spread", type=float, default=MIN_SPREAD_DEG, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    cams = read_cameras(a.frames)
    if a.frames_used:
        with open(a.frames_used, "r", encoding="utf-8") as fh:
            entries = json.load(fh)
        order = [o["frame"] for o in entries if isinstance(o, dict) and "frame" in o]
        centre = _floats(a.center, 3, "--center") if a.center else centre_from_frames_used(entries, cams)
        out_dir = a.out_dir or os.path.dirname(os.path.abspath(a.frames_used))
    elif a.box:
        box = _floats(a.box, 6, "--box")
        order = box_candidates(cams, box)
        centre = [(box[i] + box[i + 3]) / 2.0 for i in range(3)]
        out_dir = a.out_dir
    elif a.visible:
        order = [t.strip() for t in a.visible.split(",") if t.strip()]
        centre = _floats(a.center, 3, "--center") if a.center else None
        out_dir = a.out_dir
    else:
        ap.error("give --frames-used, --box, or --visible with --center")
    if not out_dir:
        ap.error("--out-dir is needed with --box or --visible")
    missing = [nm for nm in order if nm not in cams]
    if missing:
        print(f"split_frames: {len(missing)} frame(s) not in {a.frames}: {', '.join(missing[:6])}", file=sys.stderr)
        return 2
    if centre is None:
        print("split_frames: no part centre (give --center)", file=sys.stderr)
        return 2
    if not order:
        print("split_frames: no frame sees the part", file=sys.stderr)
        return 2
    doc = split(order, cams, centre, a.part, a.min_spread)
    path = write_split(out_dir, doc)
    print(f"split_frames: {doc['status']}: {doc['reason']} -> {path}")
    common = f"pf_fit.py --model <part>.py --frames {a.frames} --out-dir {out_dir} --parts {a.part or '<part>'}"
    print(f"fit:      {common} --only-frames {','.join(doc['proof'])} --active <part params> ...")
    if doc["held_out"]:
        print(f"held-out: {common} --eval-only --tag {HELDOUT_TAG} --only-frames {','.join(doc['held_out'])}")
    return 1 if doc["status"] == "narrow" else 0




# --- photo count (was photo_index.py). Thresholds unchanged: 0.10 m/px, 24 px.
ZS = 4

def sample_face(v, step):
    """points every ~step metres over a planar polygon (fan triangulation)."""
    import numpy as np
    out = [v]
    for i in range(1, len(v) - 1):
        a, b, c = (v[0], v[i], v[i + 1])
        n = int(np.ceil(max(np.linalg.norm(b - a), np.linalg.norm(c - a)) / step)) + 1
        for s in range(n + 1):
            for t in range(n + 1 - s):
                out.append((a + (b - a) * s / n + (c - a) * t / n)[None])
    return np.vstack(out)

def zbuffer(f, cloud):
    import numpy as np
    from pflib import proj
    W, H = (f['W'], f['H'])
    zb = np.full((H // ZS + 1, W // ZS + 1), np.inf, np.float32)
    if cloud is None or not len(cloud):
        return zb
    uv, z = proj(f, cloud)
    ok = (z > 0.3) & (uv[:, 0] >= 0) & (uv[:, 0] < W) & (uv[:, 1] >= 0) & (uv[:, 1] < H)
    np.minimum.at(zb, ((uv[ok, 1] // ZS).astype(int), (uv[ok, 0] // ZS).astype(int)), z[ok].astype(np.float32))
    return zb

def pi_main(argv=None):
    import numpy as np
    from pflib import load_frames, load_model, load_params, load_points, model_world, proj
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--frames', required=True)
    ap.add_argument('--model')
    ap.add_argument('--params')
    ap.add_argument('--parts', help='JSON {part: [[x,y,z], ...]} instead of a model')
    ap.add_argument('--points', help='point cloud for occlusion')
    ap.add_argument('--out', required=True)
    ap.add_argument('--merge', action='store_true')
    ap.add_argument('--prefix', default='')
    ap.add_argument('--max-gsd', type=float, default=0.1, help='largest ground sample distance in m/px (default 0.10)')
    ap.add_argument('--min-px', type=float, default=24.0, help='smallest part box side in px (default 24)')
    ap.add_argument('--max-dist', type=float, default=None, help='optional extra cap on camera distance (m)')
    ap.add_argument('--min-inside', type=float, default=0.6)
    ap.add_argument('--min-vis', type=float, default=0.4)
    ap.add_argument('--step', type=float, default=0.25)
    a = ap.parse_args(argv)
    if bool(a.model) == bool(a.parts):
        print('photo_index: give --model (with --params) or --parts')
        return 2
    if a.model:
        M = load_model(a.model)
        Fw, _, _, _ = model_world(M, load_params(M, a.params))
        parts = {}
        for nm, v in Fw:
            parts.setdefault(M.part_of(nm), []).append(sample_face(v, a.step))
        parts = {k: np.vstack(v) for k, v in parts.items()}
    else:
        with open(a.parts, 'r', encoding='utf-8') as fh:
            parts = {k: np.asarray(v, float).reshape(-1, 3) for k, v in json.load(fh).items()}
    allp = np.vstack(list(parts.values()))
    cen = allp.mean(0)
    FR = load_frames(a.frames)
    reach = a.max_gsd * max((max(f['fx'], f['fy']) for f in FR.values()))
    if a.max_dist is not None:
        reach = min(reach, a.max_dist)
    cloud = None
    if a.points:
        cloud = load_points(a.points)
        cloud = cloud[np.linalg.norm(cloud[:, :2] - cen[:2], axis=1) < reach + 30]
    index = {}
    if a.merge and os.path.exists(a.out):
        with open(a.out, 'r', encoding='utf-8') as fh:
            index = json.load(fh)
        for k in list(index):
            index[k] = {p: b for p, b in index[k].items() if not (a.prefix and p.startswith(a.prefix))}
    counts = {p: 0 for p in parts}
    photos = 0
    best = (np.inf, '')
    for name, f in FR.items():
        key = os.path.basename(f['file']) or name
        C = f['c2w'][:3, 3]
        zb = None
        shown = {}
        for part, X in parts.items():
            dist = float(np.linalg.norm(X.mean(0) - C))
            if a.max_dist is not None and dist > a.max_dist:
                continue
            gsd = dist / max(f['fx'], f['fy'])
            uv, z = proj(f, X)
            if (z <= 0.3).mean() > 0.5:
                continue
            W, H = (f['W'], f['H'])
            ins = (z > 0.3) & (uv[:, 0] >= 0) & (uv[:, 0] < W) & (uv[:, 1] >= 0) & (uv[:, 1] < H)
            if ins.mean() < a.min_inside:
                continue
            q = uv[ins]
            if max(np.ptp(q[:, 0]), np.ptp(q[:, 1])) < a.min_px:
                continue
            best = min(best, (gsd, key))
            if gsd > a.max_gsd:
                continue
            if cloud is not None:
                zb = zbuffer(f, cloud) if zb is None else zb
                ii, jj = ((uv[ins, 1] // ZS).astype(int), (uv[ins, 0] // ZS).astype(int))
                vis = zb[ii, jj] >= z[ins] - (0.3 + 0.01 * z[ins])
                if vis.mean() < a.min_vis:
                    continue
            box = [q[:, 0].min() / W, q[:, 1].min() / H, q[:, 0].max() / W, q[:, 1].max() / H]
            shown[a.prefix + part] = [round(float(np.clip(b, 0, 1)) * 100, 1) for b in box]
            counts[part] += 1
        if shown:
            photos += 1
            index.setdefault(key, {}).update(shown)
    index = {k: v for k, v in sorted(index.items()) if v}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, 'w', encoding='utf-8') as fh:
        json.dump(index, fh, indent=1)
    cap = f', <= {a.max_dist:g} m' if a.max_dist is not None else ''
    seen = f'best GSD {best[0]:.3f} m/px in {best[1]}' if best[1] else 'no frame shows any part'
    print(f'photo_index: photos={photos} (frames with GSD <= {a.max_gsd:g} m/px{cap} showing any part; {seen}) -> {a.out}')
    if photos == 0 and best[1]:
        print(f'photo_index: seen only from far away ({seen}): build as mass only (fringe) or raise --max-gsd')
    for p, n in sorted(counts.items()):
        print(f'   {a.prefix}{p:20s} {n} frame(s)')
    return 0

# --- wall ranking (was pick_sides.py). facing > 0.15, aim > 0.5, 3 m to 25 m.
def score_frames(frames, wall, min_dist=3.0, max_dist=25.0):
    import numpy as np
    sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '360-metric-grid', 'scripts')))
    from frame import camera_center, look_dir, project
    o = np.array(wall['origin'], float)
    u = np.array(wall['u'], float)
    v = np.array(wall['v'], float)
    n = np.array(wall['normal'], float) if 'normal' in wall else np.cross(u, v)
    n /= np.linalg.norm(n)
    centre = o + u * wall['width'] / 2.0 + v * wall['height'] / 2.0
    out = []
    for name, f in frames.items():
        c = camera_center(f)
        to_cam = c - centre
        dist = float(np.linalg.norm(to_cam))
        if dist < 1e-06 or not min_dist <= dist <= max_dist:
            continue
        facing = float(np.dot(to_cam / dist, n))
        if facing <= 0.15:
            continue
        aim = float(np.dot(look_dir(f), -to_cam / dist))
        if aim <= 0.5:
            continue
        px, z = project(f, [centre])
        inside = 0 <= px[0][0] < f['width'] and 0 <= px[0][1] < f['height'] and (z[0] > 0)
        if not inside:
            continue
        s = 0.5 * facing + 0.35 * aim + 0.15 * (1.0 - abs(dist - (min_dist + max_dist) / 3.0) / max_dist)
        out.append({'frame': name, 'score': round(s, 4), 'distance_m': round(dist, 2), 'facing': round(facing, 3), 'aim': round(aim, 3)})
    return sorted(out, key=lambda r: -r['score'])

def ps_main(argv=None):
    sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '360-metric-grid', 'scripts')))
    from frame import load_frames
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--frames', required=True)
    ap.add_argument('--wall', required=True)
    ap.add_argument('--top', type=int, default=5)
    ap.add_argument('--min-dist', type=float, default=3.0)
    ap.add_argument('--max-dist', type=float, default=25.0)
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args(argv)
    with open(a.wall, 'r', encoding='utf-8') as fh:
        wall = json.load(fh)
    ranked = score_frames(load_frames(a.frames), wall, a.min_dist, a.max_dist)[:a.top]
    if a.json:
        print(json.dumps(ranked, indent=2))
    else:
        for r in ranked:
            print(f"{r['frame']:<24} score={r['score']:.3f} dist={r['distance_m']}m facing={r['facing']} aim={r['aim']}")
        if not ranked:
            print('no camera qualifies; widen --min-dist/--max-dist or check the wall normal')
    return 0

def main(argv=None):
    """split_frames, the photo count, or --wall to rank cameras."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--wall" in argv:
        return ps_main(argv)
    flags = {a for a in argv if str(a).startswith("--")}
    photo_flags = {"--parts", "--max-gsd", "--prefix", "--merge", "--points", "--min-px",
                   "--max-dist", "--min-inside", "--min-vis", "--step"}
    split_flags = {"--frames-used", "--box", "--visible", "--center", "--part", "--min-spread", "--out-dir"}
    if flags & photo_flags or ("--model" in flags and not (flags & split_flags)):
        return pi_main(argv)
    return _split_main(argv)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        if exc.__class__.__name__ == "ModelError":
            raise SystemExit(str(exc))
        raise
