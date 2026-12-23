#!/usr/bin/env python3
"""pf_fit.py - fit a parametric outline model jointly to the photo edges of ALL frames, then score every frame
(edge error px + silhouette IoU). Site-agnostic: every path is an argument.

    pf_fit.py --model wiki/b01/scripts/planefit/model.py --frames raw/frames.json --points raw/reconstruction/points.ply
              --out-dir work/planefit/b01 [--overlay-dir wiki/b01/qa] [--ground ground.json]
              [--init | --eval-only | --resume] [--max-frames 24] [--active yaw,u,v] [--radii 24,16,10,7,5,4,4]

Model: a Python file with bounded PARAMS and build(P) -> faces + edges (format: references/model-format.md).
Method (per round, coarse to fine): model edges are sampled every ~4 px in every frame; hidden samples are dropped
(self-occlusion by ray casting against the model faces, scene occlusion by a z-buffer of the point cloud with this
building's own points removed). Each sample searches along its projected normal for an image-gradient peak with the
edge's orientation and one polarity per edge; the matches of one edge in one frame must lie on one straight photo line
(RANSAC, 1.5 px). Robust least squares (soft L1) over all active parameters on the point-to-line residuals of all
frames at once; re-match with the next, smaller search radius.
A curved edge (name, group, N x 3 points; curves.py) is sampled along its whole projected length. Its matches must
follow one affine motion of the curve instead of one straight line, with the same 1.5 px.
A thin part's width comes from thin_width.py through the model's THIN_WIDTHS; under 2.5 px radius it stays pinned.
Score per frame: edge = median distance of the visible model edge samples to the nearest photo Canny edge of the same
orientation (+-34 deg); IoU = model silhouette vs the building's silhouette from the point cloud, or from your own
masks (--sil-dir DIR/<frame>.png, white = building).
PASS per frame: edge <= 4 px AND IoU >= 0.9 (--edge-ok, --iou-ok); a model from the card (FROM_CARD) also needs every
card volume with >= 10 visible samples at <= 4 px on its own (`volumes_bad`; docs/research/roof-kit-primitives.md).
Whole model: the photo edges must also prefer it over copies moved 8-24 px aside (displaced.py, `_displaced` in the
metrics, p <= 0.05); a part they do not tell from its copies is named in the log (docs/research/honest-checks.md).
Photo-side silhouette (sil_ref.py, docs/research/shell-fit-rootcause.md): the building's points come from the
structure card's volumes (--card, the model's CARD, or structure.json in the building folder; else the model's hull
+ 0.3 m, with the reason logged). They are cut 0.3 m above the sloped ground.json plane (a flat SIL_Z0 / --sil-z0
stays flat, with a warning when the ground rises more than that across the footprint), splatted with a closing of
the old reach and half a sample spacing of growth (`sil.grow_px`); IoU is scored outside a band of +-half a spacing
around that outline (`sil.band_px`, plain IoU in `sil.iou_plain`). With a card every record also holds `cloud`: the
3D audit of the building's points against the model (share outside / above, world offset).
--sil-legacy --tag X --eval-only: re-score with the pre-009 silhouette, a diagnostic; never metrics.json.

Outputs in --out-dir: frames_used.json, params.json ({"P": {...}}), corners.json, faces.json, metrics[_TAG].json,
fit.log; overlays <overlay-dir>/<prefix><frame>_<tag>.jpg (green <= 2 px, yellow <= 4, red > 4; yellow outline =
model silhouette, magenta = cloud silhouette). Exit 0 = every frame and the whole model PASS (or --init/--no-eval),
1 = not, 2 = usage / data error.
Options worth knowing:
  --init            select frames + score the initial parameters only (no fit)
  --resume          start from <out-dir>/params.json          --eval-only  score params.json, no fit
                    (--eval-only without --tag also writes metrics.json: the verdict on params.json)
Every frame record also holds `why` (the limit that failed), `limits` and `sil` (model vs photo-side silhouette:
side offsets in px, + = the model reaches past it); fit.log ends with fit_diag's summary (direction, mask suspect).
  --active a,b      fit only these parameters (name or prefix); --parts p,q: match only edges of these parts
  --only-frames f1,f2   restrict to these frames;  --reselect: redo the frame selection
  --sil-z0 Z        silhouette cut-off (world z; default model SIL_Z0, else local ground + 0.3 m)
  --branch-mask     drop samples where tree branches cross the edge (dense, incoherent gradients)
  --push-blender [--port N]  after every round, show the model in an open Blender (blender_bridge / blender-mcp)
  --min-sharp, --min-size, --max-dist, --min-vis   frame selection thresholds
Bound hits: a parameter that ends on its bound is reported (BOUND); measure it from the cloud, pin it, refit.
Requires numpy, scipy, opencv-python(-headless).
"""
import argparse
import json
import os
import subprocess
import sys
import time

import cv2
import numpy as np
from scipy import ndimage
from scipy.optimize import least_squares

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from pflib import (convex_hull_2d, CURVE_SEP, curve_of, ground_z, in_convex, load_frames, load_ground,  # noqa: E402
                   load_model, model_lint, load_points, ModelError, PIN, proj)
from metrics_file import displaced_ok, DISPLACED, write_metrics  # noqa: E402
import displaced  # noqa: E402
import view_budget  # noqa: E402
import fit_diag  # noqa: E402
import sil_ref  # noqa: E402

CLIENT = os.path.normpath(os.path.join(HERE, "..", "..", "360-staged-modelling", "scripts", "blender_client.py"))
PUSH = os.path.join(HERE, "pf_push_blender.py")
ZS = 4                                   # occlusion z-buffer cell (px)
PART_MIN_SAMPLES = 10                    # visible edge samples (2 px apart) before a part or card volume is scored alone
GROUPS = ["verge", "eave", "fascia", "ridge", "hip", "valley", "wall_corner", "wall_top", "roof_wall", "ground", "chimney",
          "plinth_top", "flashing", "gutter", "downpipe", "window", "cornice", "cap", "skylight", "post", "step", "railing"]
BR_WIN, BR_DENS, BR_COH, BR_FRAC, BR_OVL, BR_MIS = 15, 0.22, 0.32, 0.03, 9, 0.30


def frame_score(o):
    """The old sort key: sharp x unoccluded share x size (saturating at 900 px)."""
    return float(o["sharp"]) * float(o["vis"]) * min(float(o["size"]) / 900, 1)


def budget_frames(frames, FR, max_frames):
    """frames sorted best first -> at most max_frames, spread over azimuth (view_budget.select).
    max_frames or fewer -> unchanged. Frames missing from FR keep no centre."""
    def centre(o):
        f = FR.get(o["frame"])
        return None if f is None else [float(v) for v in np.asarray(f["c2w"], float)[:3, 3]]
    return view_budget.select(frames, max_frames, name=lambda o: o["frame"], az=lambda o: o.get("az") or 0.0,
                              score=frame_score, centre=centre)


def model_id(path):
    """building id from the model path: wiki/b01/scripts/planefit/model.py -> b01"""
    d = os.path.dirname(os.path.abspath(path))
    while os.path.basename(d) in ("planefit", "scripts", "fit", "outline") and os.path.dirname(d) != d:
        d = os.path.dirname(d)
    return os.path.basename(d) or "bld"


def parse(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--frames", required=True, help="toolkit frames.json or nerfstudio transforms.json")
    ap.add_argument("--points", help="point cloud (.ply/.npz/.npy/.xyz): occlusion + silhouettes")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--overlay-dir")
    ap.add_argument("--overlay-prefix", default="fit_")
    ap.add_argument("--ground", help="ground.json from ground.py")
    ap.add_argument("--id", help="building id for labels (default: the model's folder name)")
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--eval-only", action="store_true")
    ap.add_argument("--no-eval", action="store_true")
    ap.add_argument("--reselect", action="store_true")
    ap.add_argument("--tag", default=None)
    ap.add_argument("--max-frames", type=int, default=view_budget.VIEW_BUDGET,
                    help="view budget: above it, frames are picked across 30 deg azimuth sectors (view_budget.py)")
    ap.add_argument("--min-size", type=float, default=380, help="min projected building diagonal (px)")
    ap.add_argument("--max-dist", type=float, default=75, help="max camera distance from the building (m, horizontal)")
    ap.add_argument("--min-vis", type=float, default=0.5, help="min unoccluded share of edge samples")
    ap.add_argument("--min-sharp", type=float, default=60, help="min Laplacian variance of the building crop")
    ap.add_argument("--active")
    ap.add_argument("--parts")
    ap.add_argument("--radii")
    ap.add_argument("--only-frames")
    ap.add_argument("--sil-z0", type=float)
    ap.add_argument("--sil-dir")
    ap.add_argument("--card", help="structure.json whose volumes select the building's points (default: the model's "
                                   "CARD or structure.json in the building folder)")
    ap.add_argument("--no-card", action="store_true", help="select silhouette points by the model's hull (pre-009)")
    ap.add_argument("--sil-legacy", action="store_true",
                    help="diagnostic: the pre-009 photo-side silhouette (model hull, flat cut, full splat growth); "
                         "needs --tag and --eval-only")
    ap.add_argument("--point-radius", type=float, default=0.06, help="splat radius of a cloud point for silhouettes (m)")
    ap.add_argument("--branch-mask", action="store_true")
    ap.add_argument("--edge-ok", type=float, default=4.0)
    ap.add_argument("--iou-ok", type=float, default=0.9)
    ap.add_argument("--push-blender", action="store_true")
    ap.add_argument("--port", type=int, default=int(os.environ.get("BL_PORT", "9876")))
    return ap.parse_args(argv)


class Fit:
    def __init__(self, a):
        self.a = a
        self.M = load_model(a.model)
        bad = model_lint(self.M)
        if bad:
            raise SystemExit(f"{a.model}: not fitted, the model would build what no builder builds:\n  - "
                             + "\n  - ".join(bad))
        self.bid = a.id or model_id(a.model)
        self.wd = os.path.abspath(a.out_dir)
        os.makedirs(self.wd, exist_ok=True)
        self.od = os.path.abspath(a.overlay_dir or os.path.join(self.wd, "overlays"))
        os.makedirs(self.od, exist_ok=True)
        self.FR = load_frames(a.frames)
        self.G = load_ground(a.ground)
        self.log(f"== {self.bid} {time.strftime('%Y-%m-%d %H:%M:%S')} model {a.model}")

    # ------------------------------------------------------------------ helpers
    def log(self, *x):
        print(*x, flush=True)
        with open(os.path.join(self.wd, "fit.log"), "a", encoding="utf-8") as fh:
            print(*x, file=fh)

    def geom(self, x):
        M = self.M
        P = M.todict(x)
        F, E = M.build(P)
        R, T = M.pose(P)
        Fw = [(nm, np.asarray(v, float) @ R.T + T) for nm, v in F]
        Ew = {nm: (g, np.asarray(A, float) @ R.T + T, np.asarray(B, float) @ R.T + T) for nm, g, A, B in E}
        return Fw, Ew

    def vedges(self, x, fd):
        """camera-dependent edges (e.g. cylinder silhouettes) from an optional model.view_edges(P, C_local, f)."""
        M = self.M
        if not hasattr(M, "view_edges"):
            return {}
        P = M.todict(x)
        R, T = M.pose(P)
        C = (fd["c2w"][:3, 3] - T) @ R
        return {nm: (g, np.asarray(A) @ R.T + T, np.asarray(B) @ R.T + T) for nm, g, A, B in M.view_edges(P, C, fd["fx"])}

    @staticmethod
    def tris(Fw):
        out = [(v[0], v[i], v[i + 1]) for _, v in Fw for i in range(1, len(v) - 1)]
        return np.array(out, float).reshape(-1, 3, 3)

    @staticmethod
    def self_occluded(C, S, Tr):
        """ray C -> S hits a model triangle closer than |S - C| - 0.05 m (Moller-Trumbore, chunked)."""
        d = S - C
        Ld = np.linalg.norm(d, axis=1)
        d = d / np.maximum(Ld[:, None], 1e-9)
        occ = np.zeros(len(S), bool)
        if not len(Tr):
            return occ
        v0, e1, e2 = Tr[:, 0], Tr[:, 1] - Tr[:, 0], Tr[:, 2] - Tr[:, 0]
        tv = C - v0
        qv = np.cross(tv, e1)
        for s0 in range(0, len(S), 1500):
            dd = d[s0:s0 + 1500, None, :]
            pv = np.cross(dd, e2[None])
            det = np.einsum("mtk,tk->mt", pv, e1)
            ok = np.abs(det) > 1e-9
            inv = np.where(ok, 1 / np.where(ok, det, 1), 0)
            uu = np.einsum("mtk,tk->mt", pv, tv) * inv
            vv = np.einsum("mk,tk->mt", d[s0:s0 + 1500], qv) * inv
            tt = (qv * e2).sum(1)[None] * inv
            hit = ok & (uu >= 0) & (vv >= 0) & (uu + vv <= 1) & (tt > 0.05) & (tt < Ld[s0:s0 + 1500, None] - 0.05)
            occ[s0:s0 + 1500] = hit.any(1)
        return occ

    # ------------------------------------------------------------------ data
    def load_cloud(self, x0):
        M, a = self.M, self.a
        Fw0, _ = self.geom(x0)
        allv = np.vstack([v for _, v in Fw0])
        self.allv0, self.Fw0 = allv, Fw0
        self.CEN = allv.mean(0)
        R0, T0 = M.pose(M.todict(x0))
        self.zmin0 = float(allv[:, 2].min())
        explicit = a.sil_z0 if a.sil_z0 is not None else getattr(M, "SIL_Z0", None)
        if a.sil_legacy and explicit is None:       # pre-009: flat at the centre's ground + 0.3 m
            explicit = (float(ground_z(self.G, self.CEN[0], self.CEN[1])) + sil_ref.CUT_H if self.G is not None
                        else self.zmin0 + sil_ref.CUT_H)
        self.cut = sil_ref.make_cut(self.G, explicit, self.zmin0)
        self.silz = self.cut.z_centre
        self.rise = sil_ref.ground_rise(self.G, allv[:, :2])
        self.ref = {"ref": "hull", "cut": self.cut.kind, "rise_m": round(self.rise, 2)}
        if self.cut.kind == "flat" and self.G is not None and self.rise > sil_ref.CUT_H:
            self.ref["ground_warn"] = True
            self.log(f"WARNING: the silhouette cut-off is a flat z {self.silz:.2f} (SIL_Z0 / --sil-z0) but the local "
                     f"ground rises {self.rise:.2f} m across the footprint (more than the {sil_ref.CUT_H} m cut "
                     "height): uphill ground points join the photo-side silhouette. Drop SIL_Z0 so the cut follows "
                     "ground.json (docs/research/shell-fit-rootcause.md)")
        self.prisms, self.card_skipped = [], []
        card_path = None if (a.no_card or a.sil_legacy) else sil_ref.find_card(a.model, M, a.card)
        if a.card and not card_path:
            raise SystemExit(f"pf_fit: --card {a.card} not found")
        if card_path:
            try:
                card = json.load(open(card_path, encoding="utf-8"))
                self.prisms, why, self.card_skipped = sil_ref.card_prisms(card)
            except (OSError, ValueError) as exc:
                why = f"unreadable ({exc})"
            if self.prisms:
                # parts the card cannot describe (kit null, no recorded outline) add the model's hull for their
                # points; every other part keeps the card's region and the 3D audit (roof-kit-primitives R2)
                self.ref.update(ref="card+hull" if self.card_skipped else "card", card=os.path.basename(card_path))
                if self.card_skipped:
                    self.ref["skipped"] = list(self.card_skipped)
            else:
                self.ref["why"] = f"{card_path}: {why}"
            if not getattr(M, "FROM_CARD", False):
                self.log(f"hint: {card_path} exists but model.py was not written from it: card_model.py --card "
                         f"{card_path} --out <model.py> writes the outline from the card's own numbers and bounds")
        else:
            self.ref["why"] = ("--no-card" if a.no_card else "--sil-legacy" if a.sil_legacy
                               else "no structure.json for this model")
        self.CL = np.zeros((0, 3))
        self.SIL = np.zeros((0, 3))
        self.sil_s = a.point_radius
        if not a.points:
            self.log("no --points: no scene occlusion, IoU needs --sil-dir")
            return
        A = load_points(a.points)
        A = A[(np.abs(A[:, 0] - self.CEN[0]) < 90) & (np.abs(A[:, 1] - self.CEN[1]) < 90)]
        hgt = A[:, 2] - (ground_z(self.G, A[:, 0], A[:, 1]) if self.G is not None else self.zmin0)
        loc = (A - T0) @ R0
        lv = (allv - T0) @ R0
        if hasattr(M, "OWN_BOXES"):
            own = np.zeros(len(loc), bool)
            for u0, u1, v0, v1, z0, z1 in M.OWN_BOXES:
                own |= (loc[:, 0] > u0) & (loc[:, 0] < u1) & (loc[:, 1] > v0) & (loc[:, 1] < v1) & (loc[:, 2] > z0) & (loc[:, 2] < z1)
        else:                                    # default: the model's local box + 0.5 m, above ground + 0.3 m
            lo, hi = lv.min(0) - 0.5, lv.max(0) + 0.5
            own = (loc[:, 0] > lo[0]) & (loc[:, 0] < hi[0]) & (loc[:, 1] > lo[1]) & (loc[:, 1] < hi[1]) & (hgt > 0.3) & (loc[:, 2] < hi[2])
        if hasattr(M, "exclude_points"):         # model hook: True = not this building (ivy, trees, a neighbour)
            self.excl = M.exclude_points(loc)
        else:
            self.excl = np.zeros(len(loc), bool)
        CL = A[(~own) & (hgt > 0.3)]
        for u_, v_, r_, z0_, z1_ in getattr(M, "OCCLUDERS", []):     # thin occluders the cloud misses (poles)
            zz, aa = np.meshgrid(np.arange(z0_, z1_, 0.04), np.linspace(0, 2 * np.pi, 16, endpoint=False))
            cyl = np.stack([u_ + r_ * np.cos(aa).ravel(), v_ + r_ * np.sin(aa).ravel(), zz.ravel()], 1)
            CL = np.vstack([CL, cyl @ R0.T + T0])
        self.CL = CL
        hull = convex_hull_2d(allv[:, :2])
        cut_ok = sil_ref.keep(self.cut, A) & ~self.excl
        if self.prisms:                              # the card's volumes: independent of the model (R2)
            ins = cut_ok & sil_ref.in_card(self.prisms, A)
            src = f"the card's {len(self.prisms)} volume(s) ({self.ref['card']})"
            if self.card_skipped:                    # parts with no card region: the model's hull for those only
                zmax = allv[:, 2].max() + sil_ref.TOP_MARGIN
                ins |= cut_ok & in_convex(hull, A[:, :2], sil_ref.MARGIN) & (A[:, 2] <= zmax)
                src += f" + the model's hull for {', '.join(self.card_skipped)} (no kit numbers, no recorded outline)"
        else:                                        # the model's own hull: cannot show a model too small (R2)
            zmax = allv[:, 2].max() + sil_ref.TOP_MARGIN
            ins = cut_ok & in_convex(hull, A[:, :2], sil_ref.MARGIN) & (A[:, 2] <= zmax)
            src = f"the model's hull + {sil_ref.MARGIN} m ({self.ref['why']})"
        self.SIL = A[ins]
        self.sil_r = a.point_radius                  # splat radius: at least ~0.8 x the cloud's point spacing
        if len(self.SIL) > 10:
            from scipy.spatial import cKDTree
            sub = self.SIL[np.random.default_rng(0).choice(len(self.SIL), min(len(self.SIL), 5000), replace=False)]
            dnn = cKDTree(self.SIL).query(sub, k=2)[0][:, 1]
            self.sil_s = float(np.median(dnn))
            self.sil_r = max(a.point_radius, 0.8 * self.sil_s)
        self.EXW = A[self.excl & in_convex(hull, A[:, :2], 0.5)]
        cut = (f"z >= {self.silz:.2f}" if self.cut.kind == "flat" else
               f"{sil_ref.CUT_H} m above the ground plane (rises {self.rise:.2f} m across the footprint)")
        self.log(f"cloud: {len(A)} near, occluders {len(CL)} (own removed {int(own.sum())}), silhouette points {len(self.SIL)} "
                 f"from {src}, {cut}, spacing {self.sil_s:.3f} m, splat radius {self.sil_r:.3f} m"
                 + (" [LEGACY pre-009 silhouette]" if a.sil_legacy else ""))
        if not len(self.SIL) and not a.sil_dir:
            self.log("WARNING: 0 silhouette points inside the model footprint: IoU is 0 on every frame. The model is "
                     "not over the cloud (another coordinate frame, wrong box) or --sil-z0 is above the building; "
                     "fix that before editing model.py (docs/research/shell-fit-and-infill-support.md)")

    def occ_zbuf(self, fd):
        W, H = fd["W"], fd["H"]
        zb = np.full((H // ZS + 1, W // ZS + 1), np.inf, np.float32)
        if len(self.CL):
            uv, z = proj(fd, self.CL)
            ok = (z > 0.5) & (uv[:, 0] >= 0) & (uv[:, 0] < W) & (uv[:, 1] >= 0) & (uv[:, 1] < H)
            d = np.linalg.norm(self.CL[ok] - fd["c2w"][:3, 3], axis=1)
            np.minimum.at(zb, ((uv[ok, 1] // ZS).astype(int), (uv[ok, 0] // ZS).astype(int)), d.astype(np.float32))
        return ndimage.minimum_filter(zb, size=3)

    def read_gray(self, f):
        im = cv2.imread(f["file"], cv2.IMREAD_COLOR)
        if im is None:
            raise SystemExit(f"pf_fit: cannot read image {f['file']}")
        return im

    def select_frames(self, x0):
        a = self.a
        _, Ew0 = self.geom(x0)
        allv = self.allv0
        cands = []
        for nm, f in self.FR.items():
            C = f["c2w"][:3, 3]
            if np.linalg.norm(C[:2] - self.CEN[:2]) > a.max_dist:
                continue
            uv, z = proj(f, allv)
            if (z < 1.5).any():
                continue
            W, H = f["W"], f["H"]
            ins = (uv[:, 0] > 3) & (uv[:, 0] < W - 3) & (uv[:, 1] > 3) & (uv[:, 1] < H - 3)
            if ins.mean() < 0.75:
                continue
            size = float(np.linalg.norm(uv.max(0) - uv.min(0)))
            if size >= a.min_size:
                cands.append((size, nm))
        self.log(f"candidate frames (in view, size >= {a.min_size:g} px, <= {a.max_dist:g} m): {len(cands)}")
        out = []
        S = np.array([A + t * (B - A) for g, A, B in Ew0.values() for t in np.linspace(0.05, 0.95, 6)])
        Tr = self.tris(self.Fw0)
        for size, nm in cands:
            f = self.FR[nm]
            zb = self.occ_zbuf(f)
            uv, z = proj(f, S)
            d = np.linalg.norm(S - f["c2w"][:3, 3], axis=1)
            ii = np.clip((uv[:, 1] // ZS).astype(int), 0, zb.shape[0] - 1)
            jj = np.clip((uv[:, 0] // ZS).astype(int), 0, zb.shape[1] - 1)
            selfv = ~self.self_occluded(f["c2w"][:3, 3], S, Tr)
            vis = (zb[ii, jj] >= d - (0.3 + 0.01 * d))[selfv]
            im = cv2.cvtColor(self.read_gray(f), cv2.COLOR_BGR2GRAY)
            pu = proj(f, allv)[0]
            u0, v0 = np.maximum(pu.min(0).astype(int), 0)
            u1, v1 = np.minimum(pu.max(0).astype(int), [f["W"], f["H"]])
            g = im[v0:v1, u0:u1]
            sc = 500.0 / max(g.shape)
            g = cv2.resize(g, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
            sharp = float(cv2.Laplacian(g, cv2.CV_64F).var())
            dv = f["c2w"][:3, 3] - self.CEN
            out.append(dict(frame=nm, size=round(size), vis=round(float(vis.mean()) if len(vis) else 0.0, 3), sharp=round(sharp, 1),
                            az=round(float(np.degrees(np.arctan2(dv[1], dv[0]))), 1),
                            el=round(float(np.degrees(np.arctan2(dv[2], np.linalg.norm(dv[:2])))), 1),
                            dist=round(float(np.linalg.norm(dv)), 1)))
        ok = [o for o in out if o["vis"] >= a.min_vis and o["sharp"] >= a.min_sharp]
        for o in out:
            if o not in ok:
                self.log("   drop", o)
        self.log(f"unoccluded >= {a.min_vis} and sharp >= {a.min_sharp}: {len(ok)} of {len(out)}")
        ok.sort(key=lambda o: -frame_score(o))
        picked = budget_frames(ok, self.FR, a.max_frames)
        if len(picked) < len(ok):
            self.log(f"view budget: {len(picked)} of {len(ok)} frames, spread over "
                     f"{view_budget.SECTOR_DEG:g} deg azimuth sectors")
        return picked

    def load_frame_data(self):
        M = self.M
        self.FD = []
        for o in self.FRAMES:
            f = self.FR[o["frame"]]
            uv, z = proj(f, self.allv0)
            u0, v0 = np.maximum(uv.min(0).astype(int) - 80, 0)
            u1, v1 = np.minimum(uv.max(0).astype(int) + 80, [f["W"], f["H"]])
            im = self.read_gray(f)
            g = cv2.GaussianBlur(cv2.cvtColor(im[v0:v1, u0:u1], cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), 1.0)
            gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3) / 8
            gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3) / 8
            fd = dict(f, nm=o["frame"], off=np.array([u0, v0]), gx=gx, gy=gy, zb=self.occ_zbuf(f), img=im)
            if hasattr(M, "pixel_mask"):         # model hook: pixels that are neither matched nor scored (ivy...)
                fd["pm"] = np.asarray(M.pixel_mask(im[v0:v1, u0:u1]), bool)
            if len(getattr(self, "EXW", ())):     # excluded cloud points (model.exclude_points) join the pixel mask
                uvx, zx = proj(f, self.EXW)
                okx = zx > 0.5
                pm2 = np.zeros((v1 - v0, u1 - u0), np.uint8)
                for (xx, yy), rr in zip(uvx[okx] - [u0, v0], np.clip(0.2 * f["fx"] / zx[okx], 2, 30)):
                    if -30 < xx < pm2.shape[1] + 30 and -30 < yy < pm2.shape[0] + 30:
                        cv2.circle(pm2, (int(xx), int(yy)), int(rr), 1, -1)
                fd["pm"] = fd.get("pm", np.zeros_like(pm2, bool)) | (pm2 > 0)
            self.FD.append(fd)

    # ------------------------------------------------------------------ matching
    @staticmethod
    def bilin(a, x, y):
        h, w = a.shape
        x = np.clip(x, 0, w - 1.001)
        y = np.clip(y, 0, h - 1.001)
        x0, y0 = x.astype(int), y.astype(int)
        fx, fy = x - x0, y - y0
        return (a[y0, x0] * (1 - fx) * (1 - fy) + a[y0, x0 + 1] * fx * (1 - fy) + a[y0 + 1, x0] * (1 - fx) * fy
                + a[y0 + 1, x0 + 1] * fx * fy)

    @staticmethod
    def curve_samples(fd, pieces, step):
        """samples along the projected polyline of one curved edge [(piece name, A, B)]: names, t, S, normals, or
        None. Lengths are measured on the whole curve, so a piece may be shorter than a pixel."""
        X = np.array([pieces[0][1]] + [B for _, _, B in pieces])
        uv, z = proj(fd, X)
        if (z < 0.5).any():
            return None
        d = np.diff(uv, axis=0)
        L = np.linalg.norm(d, axis=1)
        s = np.r_[0.0, np.cumsum(L)]
        if s[-1] < 6:
            return None
        n = max(2, int(s[-1] / step))
        if np.linalg.norm(X[0] - X[-1]) < 1e-9:      # closed: no ends to keep clear of
            q = (np.arange(n) + 0.5) / n
        else:
            q = np.linspace(0.03, 0.97, n) if s[-1] > 30 else np.linspace(0.15, 0.85, n)
        q = q * s[-1]
        k = np.clip(np.searchsorted(s, q, side="right") - 1, 0, len(L) - 1)
        t = np.clip((q - s[k]) / np.maximum(L[k], 1e-9), 0, 1)
        # direction: blended between neighbouring pieces of a smooth curve; a corner of 30 deg or more stays a corner
        u = d / np.maximum(L[:, None], 1e-9)
        smooth = (u[:-1] * u[1:]).sum(1) > np.cos(np.radians(30))
        a, b = u.copy(), u.copy()
        a[1:][smooth] = b[:-1][smooth] = (u[:-1] + u[1:])[smooth] / 2
        dd = a[k] * (1 - t[:, None]) + b[k] * t[:, None]
        dd /= np.maximum(np.linalg.norm(dd, axis=1, keepdims=True), 1e-9)
        A, B = X[:-1][k], X[1:][k]
        return [pieces[i][0] for i in k], t, A + t[:, None] * (B - A), np.stack([-dd[:, 1], dd[:, 0]], 1)

    def samples(self, fd, Ew, Tr, step=4.0):
        C = fd["c2w"][:3, 3]
        names, ts, Ss, nrms = [], [], [], []
        curves = {}
        for nm, (g, Aw, Bw) in Ew.items():
            if CURVE_SEP in nm:
                curves.setdefault(curve_of(nm), []).append((nm, Aw, Bw))
        for pieces in curves.values():
            got = self.curve_samples(fd, pieces, step)
            if got is not None:
                names += got[0]
                ts.append(got[1])
                Ss.append(got[2])
                nrms.append(got[3])
        for nm, (g, Aw, Bw) in Ew.items():
            if CURVE_SEP in nm:
                continue
            uv, z = proj(fd, np.array([Aw, Bw]))
            if (z < 0.5).any():
                continue
            Lp = np.linalg.norm(uv[1] - uv[0])
            if Lp < 6:
                continue
            n = max(2, int(Lp / step))
            t = np.linspace(0.03, 0.97, n) if Lp > 30 else np.linspace(0.15, 0.85, n)
            dd = (uv[1] - uv[0]) / Lp
            nr = np.array([-dd[1], dd[0]])
            names += [nm] * n
            ts.append(t)
            Ss.append(Aw[None] + t[:, None] * (Bw - Aw)[None])
            nrms.append(np.repeat(nr[None], n, 0))
        if not names:
            return None
        t = np.concatenate(ts)
        S = np.vstack(Ss)
        nr = np.vstack(nrms)
        names = np.array(names)
        cid = np.array([curve_of(n) for n in names])
        uv, z = proj(fd, S)
        d = np.linalg.norm(S - C, axis=1)
        W, H = fd["W"], fd["H"]
        ins = (uv[:, 0] > 2) & (uv[:, 0] < W - 2) & (uv[:, 1] > 2) & (uv[:, 1] < H - 2)
        zb = fd["zb"]
        ii = np.clip((uv[:, 1] // ZS).astype(int), 0, zb.shape[0] - 1)
        jj = np.clip((uv[:, 0] // ZS).astype(int), 0, zb.shape[1] - 1)
        vis_scene = zb[ii, jj] >= d - (0.3 + 0.01 * d)
        vis_self = ~self.self_occluded(C, S, Tr)
        if "pm" in fd:
            q = np.round(uv - fd["off"]).astype(int)
            ph, pw = fd["pm"].shape
            okq = (q[:, 0] >= 0) & (q[:, 0] < pw) & (q[:, 1] >= 0) & (q[:, 1] < ph)
            hitm = np.zeros(len(q), bool)
            hitm[okq] = fd["pm"][q[okq, 1], q[okq, 0]]
            vis_scene &= ~hitm
        return dict(names=names, cid=cid, t=t, S=S, uv=uv, nr=nr, ins=ins, vis=ins & vis_scene & vis_self)

    @staticmethod
    def curve_agree(uv, nr, off, tol=1.5):
        """the matches of one curved edge that follow one affine motion of the curve: off = n . (t + M p), off = signed
        shift along the sample's normal. RANSAC on shift + turn + scale, then the affine fit on the agreeing samples.
        For a straight edge this is the straight-line rule. None when fewer than 40 % (and 10) agree."""
        need = max(PART_MIN_SAMPLES, 0.4 * len(uv))
        if len(uv) < need:
            return None
        p = uv - uv.mean(0)
        p = p / max(float(np.abs(p).max()), 1.0)
        nx, ny, x, y = nr[:, 0], nr[:, 1], p[:, 0], p[:, 1]
        S4 = np.stack([nx, ny, nx * x + ny * y, ny * x - nx * y], 1)
        A6 = np.stack([nx, ny, nx * x, nx * y, ny * x, ny * y], 1)
        rng = np.random.default_rng(len(uv))
        best = None
        for _ in range(100):
            i = rng.choice(len(uv), 4, replace=False)
            c = np.linalg.lstsq(S4[i], off[i], rcond=1e-3)[0]
            inl = np.abs(S4 @ c - off) < tol
            if best is None or inl.sum() > best.sum():
                best = inl
        for _ in range(10):
            if best.sum() < 6:
                return None
            c = np.linalg.lstsq(A6[best], off[best], rcond=1e-3)[0]
            inl = np.abs(A6 @ c - off) < tol
            if (inl == best).all():
                break
            best = inl
        return best if best.sum() >= need else None

    def match(self, fd, sm, R):
        """gradient peak along the normal; one polarity per edge; matches of an edge on one straight line (a curved
        edge: one affine motion of the curve)."""
        m = sm["vis"]
        uv, nr, names = sm["uv"][m], sm["nr"][m], sm["cid"][m]
        bent = np.array([CURVE_SEP in n for n in sm["names"][m]], bool)
        out = np.full((len(sm["uv"]), 2), np.nan)
        if not len(uv):
            return out
        s = np.arange(-R, R + 0.01, 0.5)
        P = uv[:, None, :] + s[None, :, None] * nr[:, None, :] - fd["off"]
        gx = self.bilin(fd["gx"], P[..., 0], P[..., 1])
        gy = self.bilin(fd["gy"], P[..., 0], P[..., 1])
        gn = gx * nr[:, None, 0] + gy * nr[:, None, 1]
        mag = np.hypot(gx, gy) + 1e-6
        e = np.abs(gn) * (np.abs(gn) / mag > np.cos(np.radians(25)))
        thr = max(4.0, 0.15 * np.percentile(e.max(1), 90))
        pk = np.zeros_like(e, bool)
        pk[:, 1:-1] = (e[:, 1:-1] >= e[:, :-2]) & (e[:, 1:-1] > e[:, 2:]) & (e[:, 1:-1] > thr)
        score = np.where(pk, e * np.exp(-0.5 * (s[None] / (R / 2.0)) ** 2), 0)
        tgt = np.full((len(uv), 2), np.nan)
        sign = np.zeros(len(uv))
        best = score.argmax(1)
        has = score[np.arange(len(uv)), best] > 0
        sign[has] = np.sign(gn[np.arange(len(uv)), best][has])
        for nm in np.unique(names):
            k = np.flatnonzero((names == nm) & has)
            if not len(k):
                continue
            sg = 1 if (sign[k] > 0).sum() >= (sign[k] < 0).sum() else -1
            kk = np.flatnonzero(names == nm)
            sc2 = np.where(np.sign(gn[kk]) == sg, score[kk], 0)
            b2 = sc2.argmax(1)
            best[kk] = b2
            has[kk] = sc2[np.arange(len(kk)), b2] > 0
        i = np.arange(len(uv))
        b = np.clip(best, 1, len(s) - 2)
        y0, y1, y2 = e[i, b - 1], e[i, b], e[i, b + 1]
        den = y0 - 2 * y1 + y2
        off = np.where(np.abs(den) > 1e-9, 0.5 * (y0 - y2) / np.where(np.abs(den) > 1e-9, den, 1), 0) * 0.5
        sb = s[b] + np.clip(off, -0.5, 0.5)
        tgt[has] = uv[has] + sb[has, None] * nr[has]
        for nm in np.unique(names):
            kk = np.flatnonzero((names == nm) & has)
            if len(kk) < 3:
                tgt[kk] = np.nan
                continue
            if bent[kk[0]]:
                agree = self.curve_agree(uv[kk], nr[kk], sb[kk])
                tgt[kk if agree is None else kk[~agree]] = np.nan
                continue
            p = tgt[kk]
            best_in = None
            rng = np.random.default_rng(len(kk))
            for _ in range(40):
                ia, ic = rng.choice(len(kk), 2, replace=False)
                dv = p[ic] - p[ia]
                Ln = np.linalg.norm(dv)
                if Ln < 4:
                    continue
                inl = np.abs((p - p[ia]) @ (np.array([-dv[1], dv[0]]) / Ln)) < 1.5
                if best_in is None or inl.sum() > best_in.sum():
                    best_in = inl
            if best_in is None or best_in.sum() < max(3, 0.4 * len(kk)):
                tgt[kk] = np.nan
                continue
            tgt[kk[~best_in]] = np.nan
        out[np.flatnonzero(m)] = tgt
        return out

    def build_matches(self, x, R):
        M = self.M
        Fw, Ew = self.geom(x)
        Tr = self.tris(Fw)
        rows = []
        keep = set(self.a.parts.split(",")) if self.a.parts else None
        for fi, fd in enumerate(self.FD):
            Ewf = {**Ew, **self.vedges(x, fd)}
            sm = self.samples(fd, Ewf, Tr)
            if sm is None:
                continue
            use = np.array([M.GROUP_W.get(Ewf[n][0], 1.0) > 0 and (keep is None or M.part_of(n) in keep) for n in sm["names"]])
            sm["vis"] = sm["vis"] & use
            tg = self.match(fd, sm, R)
            ok = np.isfinite(tg[:, 0])
            for nm, t, tt, nr in zip(sm["names"][ok], sm["t"][ok], tg[ok], sm["nr"][ok]):
                rows.append((fi, nm, t, tt[0], tt[1], nr[0], nr[1], Ewf[nm][0]))
        return rows

    def residual_fn(self, rows):
        M, FD = self.M, self.FD
        fi = np.array([r[0] for r in rows])
        en = [r[1] for r in rows]
        t = np.array([r[2] for r in rows])
        tg = np.array([[r[3], r[4]] for r in rows])
        nr = np.array([[r[5], r[6]] for r in rows])
        w = np.array([M.GROUP_W.get(r[7], 1.0) for r in rows])
        Rm = np.array([fd["w2c"][:3, :3] for fd in FD])[fi]
        tm = np.array([fd["w2c"][:3, 3] for fd in FD])[fi]
        K = np.array([[fd["fx"], fd["fy"], fd["cx"], fd["cy"]] for fd in FD])[fi]
        names = sorted(set(en))
        idx = {n: i for i, n in enumerate(names)}
        ei = np.array([idx[n] for n in en])
        VP = tuple(M.VIEW_PREFIXES)
        isv = np.array([n.startswith(VP) for n in en]) if VP else np.zeros(len(en), bool)
        vfr = {f_: np.flatnonzero(isv & (fi == f_)) for f_ in np.unique(fi[isv])}

        def f(x):
            P = M.todict(x)
            F, E = M.build(P)
            R, T = M.pose(P)
            d = {nm: (A, B) for nm, g, A, B in E}
            AB = np.array([[d[n][0], d[n][1]] if n in d else [[np.nan] * 3] * 2 for n in names], float)
            Ar, Br = AB[ei, 0].copy(), AB[ei, 1].copy()
            for f_, rr in vfr.items():
                C = (FD[f_]["c2w"][:3, 3] - T) @ R
                ve = {nm: (A, B) for nm, g, A, B in M.view_edges(P, C, FD[f_]["fx"])}
                for r_ in rr:
                    ab = ve.get(en[r_])
                    Ar[r_], Br[r_] = ab if ab is not None else (np.full(3, np.nan), np.full(3, np.nan))
            Aw, Bw = Ar @ R.T + T, Br @ R.T + T
            X = Aw + t[:, None] * (Bw - Aw)
            pc = np.einsum("mij,mj->mi", Rm, X) + tm
            z = pc[:, 2]
            uv = np.stack([K[:, 0] * pc[:, 0] / z + K[:, 2], K[:, 1] * pc[:, 1] / z + K[:, 3]], 1)
            r = np.nan_to_num(((uv - tg) * nr).sum(1) * w, nan=0.0)
            pr = [(fn(P) - tv) / sg * 2.0 for fn, tv, sg in M.PRIORS]
            return np.concatenate([r, pr])
        return f

    # ------------------------------------------------------------------ scoring
    def canny_dt(self, fd):
        u0, v0 = fd["off"]
        h, w = fd["gx"].shape
        g = cv2.cvtColor(fd["img"][v0:v0 + h, u0:u0 + w], cv2.COLOR_BGR2GRAY)
        ce = cv2.Canny(cv2.GaussianBlur(g, (0, 0), 1.2), 30, 80) > 0
        ang = (np.degrees(np.arctan2(fd["gy"], fd["gx"])) + 180) % 180
        b = (ang // 22.5).astype(int) % 8
        dts = [ndimage.distance_transform_edt(~(ce & ((b == k) | (b == (k + 1) % 8) | (b == (k - 1) % 8)))).astype(np.float32)
               for k in range(8)]
        return np.array(dts), ndimage.distance_transform_edt(~ce).astype(np.float32)

    def branch_mask(self, fd, Fw):
        gx, gy = fd["gx"], fd["gy"]
        mag = np.hypot(gx, gy)
        dens = cv2.boxFilter((mag > 6).astype(np.float32), -1, (BR_WIN, BR_WIN))
        jxx = cv2.boxFilter(gx * gx, -1, (BR_WIN, BR_WIN))
        jyy = cv2.boxFilter(gy * gy, -1, (BR_WIN, BR_WIN))
        jxy = cv2.boxFilter(gx * gy, -1, (BR_WIN, BR_WIN))
        coh = np.sqrt((jxx - jyy) ** 2 + 4 * jxy ** 2) / (jxx + jyy + 1e-6)
        bm = (dens > BR_DENS) & (coh < BR_COH)
        roof = np.zeros((fd["H"], fd["W"]), np.uint8)
        for nm, v in Fw:
            pn = self.M.part_of(nm)
            if pn.startswith("roof") or pn.endswith("_roof") or nm.startswith(("roof", "gable")):
                uv, z = proj(fd, v)
                if (z > 0.3).all():
                    cv2.fillPoly(roof, [np.round(uv).astype(np.int32)], 1)
        h, w = gx.shape
        u0, v0 = fd["off"]
        bm &= ~roof[v0:v0 + h, u0:u0 + w].astype(bool)
        strong = mag > 6
        pb = (((np.degrees(np.arctan2(gy, gx)) + 180) % 180) // 22.5).astype(int) % 8
        mis = np.zeros((8, h, w), np.float32)
        for k in range(8):
            dk = np.minimum((pb - k) % 8, (k - pb) % 8)
            mis[k] = cv2.boxFilter((strong & (dk >= 2)).astype(np.float32), -1, (BR_OVL, BR_OVL))
        return bm, mis

    def cloud_sil(self, fd):
        W, H = fd["W"], fd["H"]
        if self.a.sil_dir:
            p = os.path.join(self.a.sil_dir, f"{fd['nm']}.png")
            m = cv2.imread(p, cv2.IMREAD_GRAYSCALE)
            if m is None:
                raise SystemExit(f"pf_fit: missing silhouette mask {p}")
            return m > 127
        if not len(self.SIL):
            return np.zeros((H, W), bool)
        uv, z = proj(fd, self.SIL)
        mk, bridge, grow = sil_ref.splat_silhouette(uv, z, W, H, self.sil_s, getattr(self, "sil_r", self.a.point_radius),
                                                    fd["fx"], legacy=self.a.sil_legacy)
        fd["sil_px"] = (bridge, grow)
        return mk

    def model_sil(self, fd, Fw):
        mk = np.zeros((fd["H"], fd["W"]), np.uint8)
        for nm, v in Fw:
            vv = sil_ref.clip_plane(v, self.cut.n, self.cut.c)
            if len(vv) < 3:
                continue
            uv, z = proj(fd, vv)
            if (z < 0.3).any():
                continue
            cv2.fillPoly(mk, [np.round(uv * 16).astype(np.int32)], 1, shift=4)
        return mk > 0

    def evaluate(self, x, tag, overlays=True):
        M, a = self.M, self.a
        Fw, Ew = self.geom(x)
        Tr = self.tris(Fw)
        res = {}
        views = [{**Ew, **self.vedges(x, fd)} for fd in self.FD]
        test = displaced.Test([(curve_of(n), M.part_of(n), A, B) for E in views for n, (g, A, B) in E.items()
                               if g not in M.NO_SCORE_GROUPS])
        cloud = dict(self.ref)
        if self.prisms and not a.sil_dir:            # 3D audit: the card's building points vs this model (R5)
            cloud.update(sil_ref.cloud_audit(Fw, self.SIL))
        for fd, Ewf in zip(self.FD, views):
            sm = self.samples(fd, Ewf, Tr, step=2.0)
            if sm is None:
                continue
            dts, dtu = self.canny_dt(fd)
            m = sm["vis"].copy()
            uvl = sm["uv"] - fd["off"]
            h, w = dtu.shape
            xi = np.clip(np.round(uvl[:, 0]).astype(int), 0, w - 1)
            yi = np.clip(np.round(uvl[:, 1]).astype(int), 0, h - 1)
            ang = (np.degrees(np.arctan2(sm["nr"][:, 1], sm["nr"][:, 0])) + 180) % 180
            b = (ang // 22.5).astype(int) % 8
            dor, dun = dts[b, yi, xi], dtu[yi, xi]
            inside = (uvl[:, 0] >= 0) & (uvl[:, 0] < w) & (uvl[:, 1] >= 0) & (uvl[:, 1] < h)
            m &= inside
            groups = np.array([Ewf[n][0] for n in sm["names"]])
            m &= ~np.isin(groups, list(M.NO_SCORE_GROUPS))
            if M.EVIDENCE_ONLY:                  # scored only where the photo shows a consistent line along them
                ev = np.array([n.startswith(M.EVIDENCE_ONLY) for n in sm["names"]])
                if ev.any():
                    tg = self.match(fd, dict(sm, vis=sm["vis"] & ev), 4.0)
                    for n in np.unique(sm["cid"][ev & m]):
                        k = sm["cid"] == n
                        if np.isfinite(tg[k, 0]).mean() < 0.5:
                            m &= ~k
            r_br = None
            if a.branch_mask:
                bm, mis = self.branch_mask(fd, Fw)
                hit = bm[yi, xi] & (mis[b, yi, xi] > BR_MIS) & m
                r_br = round(float(hit.sum() / max(m.sum(), 1)), 3)
                if r_br >= BR_FRAC:
                    m &= ~hit
            msil, ssil = self.model_sil(fd, Fw), self.cloud_sil(fd)
            if "pm" in fd:
                ex = np.zeros((fd["H"], fd["W"]), bool)
                ph, pw = fd["pm"].shape
                ox, oy = fd["off"]
                ex[oy:oy + ph, ox:ox + pw] = fd["pm"]
                msil, ssil = msil & ~ex, ssil & ~ex
            iou_plain = float((msil & ssil).sum() / max((msil | ssil).sum(), 1))
            # cloud silhouette: the outline is known to +-half a spacing; that band is scored neither way (sil_ref)
            band = 0 if (a.sil_dir or a.sil_legacy) else int(fd.get("sil_px", (0, 0))[1])
            iou = sil_ref.band_iou(msil, ssil, band)[0] if band else iou_plain
            r = dict(edge_med=round(float(np.median(dor[m])), 2) if m.any() else None,
                     edge_med_unoriented=round(float(np.median(dun[m])), 2) if m.any() else None,
                     support4=round(float((dor[m] <= 4).mean()), 3) if m.any() else None, n_vis=int(m.sum()),
                     n_all=int(len(m)), iou=round(iou, 3), groups={}, parts={}, branch_frac=r_br,
                     sil=fit_diag.sil_diag(msil, ssil), limits=[float(a.edge_ok), float(a.iou_ok)], cloud=cloud)
            if "sil_px" in fd and not a.sil_dir:
                r["sil"]["bridge_px"], r["sil"]["grow_px"] = (int(v) for v in fd["sil_px"])
                r["sil"]["band_px"] = band
                r["sil"]["iou_plain"] = round(iou_plain, 3)
            for gname in sorted(set(GROUPS) | set(groups.tolist())):
                k = m & (groups == gname)
                if k.sum() >= 10:
                    r["groups"][gname] = [round(float(np.median(dor[k])), 2), int(k.sum())]
            parts = np.array([M.part_of(n) for n in sm["names"]])
            test.add(fd, dts, b[m], sm["S"][m], sm["nr"][m], parts[m])
            for pn in np.unique(parts[m]):
                k = m & (parts == pn)
                if k.sum() >= PART_MIN_SAMPLES:
                    r["parts"][pn] = [round(float(np.median(dor[k])), 2), int(k.sum()), round(float((dor[k] <= 4).mean()), 3)]
            # spec 010: a model from the card is one measured solid per card volume, so each volume meets the edge
            # limit on its own visible edges (the same 4 px; a volume needs the 10 samples a part needs above to be
            # reported). Without this a wrong small volume passes on the other volumes' median
            # (docs/research/roof-kit-primitives.md R4).
            r["volumes_bad"] = []
            if getattr(M, "FROM_CARD", False):
                vols = np.array([n.split("_", 1)[0] for n in sm["names"]])
                for vn in np.unique(vols[m]):
                    k = m & (vols == vn)
                    if k.sum() >= PART_MIN_SAMPLES and float(np.median(dor[k])) > a.edge_ok:
                        r["volumes_bad"].append([str(vn), round(float(np.median(dor[k])), 2), int(k.sum())])
            r["pass"] = bool(r["edge_med"] is not None and r["edge_med"] <= a.edge_ok and iou >= a.iou_ok
                             and not r["volumes_bad"])
            r["why"] = fit_diag.frame_why(r)
            r["edges"] = {nm: round(float(np.median(dor[m & (sm["cid"] == nm)])), 2)
                          for nm in np.unique(sm["cid"][m]) if (m & (sm["cid"] == nm)).sum() >= 5}
            r["cam"] = [round(float(v), 3) for v in fd["c2w"][:3, 3]]    # which photos see an edge from another side
            res[fd["nm"]] = r
            if overlays:
                self.overlay(fd, r, tag, uvl, inside, m, dor, msil, ssil)
        self.displaced = test.table()
        return res

    def overlay(self, fd, r, tag, uvl, inside, m, dor, msil, ssil):
        u0, v0 = fd["off"]
        h, w = fd["gx"].shape
        ov = (fd["img"][v0:v0 + h, u0:u0 + w] * 0.75).astype(np.uint8)
        for sil, col in ((ssil, (255, 0, 255)), (msil, (0, 255, 255))):
            cs, _ = cv2.findContours(sil[v0:v0 + h, u0:u0 + w].astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            cv2.drawContours(ov, cs, -1, col, 1)
        for i in np.flatnonzero(inside):
            p = (min(int(round(uvl[i, 0])), w - 1), min(int(round(uvl[i, 1])), h - 1))
            if m[i]:
                d = dor[i]
                cv2.circle(ov, p, 1, (0, 220, 0) if d <= 2 else (0, 220, 255) if d <= 4 else (0, 0, 255), -1)
            else:
                ov[p[1], p[0]] = (150, 150, 150)
        if ov.shape[0] < 240:                    # keep overlays readable (and >= the gate's minimum size)
            k = 240.0 / ov.shape[0]
            ov = cv2.resize(ov, None, fx=k, fy=k, interpolation=cv2.INTER_NEAREST)
        hdr = (f"{self.bid} {fd['nm']} edge {r['edge_med']} px  IoU {r['iou']}  {'PASS' if r['pass'] else 'FAIL'} [{tag}]")
        cv2.rectangle(ov, (0, 0), (ov.shape[1], 22), (0, 0, 0), -1)
        cv2.putText(ov, hdr, (4, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
        cv2.imwrite(os.path.join(self.od, f"{self.a.overlay_prefix}{fd['nm']}_{tag}.jpg"), ov, [cv2.IMWRITE_JPEG_QUALITY, 90])

    def summary(self, res, tag):
        em = [r["edge_med"] for r in res.values() if r["edge_med"] is not None]
        io = [r["iou"] for r in res.values()]
        npass = sum(r["pass"] for r in res.values())
        if not em:
            self.log(f"[{tag}] no scorable frames")
            return 0
        self.log(f"[{tag}] frames {len(res)} PASS {npass} | edge med-of-med {np.median(em):.2f} max {max(em):.2f} | "
                 f"IoU min {min(io):.3f} med {np.median(io):.3f}")
        for nm, r in res.items():
            bad = "".join(" | volume {} edge {} px ({} samples)".format(*q) for q in r.get("volumes_bad") or [])
            self.log(f"   {nm:24s} edge {r['edge_med']} px  IoU {r['iou']}  {'PASS' if r['pass'] else 'FAIL'}{bad}")
        for pn in sorted({p for r in res.values() for p in r["parts"]}):
            v = [r["parts"][pn] for r in res.values() if pn in r["parts"]]
            med = [q[0] for q in v]
            self.log(f"   part {pn:16s} frames {len(v):2d} | median {np.median(med):.2f} px | worst {max(med):.2f} | "
                     f"<= 4 px in {sum(q <= 4 for q in med)}/{len(v)}")
        for ln in fit_diag.summary(res):
            self.log("   why: " + ln)
        table = getattr(self, "displaced", None) or {}
        weak = [k for k in table if k != "all" and displaced_ok({DISPLACED: table}, k)[0] is not True]
        self.log(f"   displaced copies: whole model {displaced_ok({DISPLACED: table})[1]}")
        for k in weak:
            self.log(f"   displaced copies: part {k}: {displaced_ok({DISPLACED: table}, k)[1]}")
        return npass

    def save(self, x, tag):
        M = self.M
        P = M.todict(x)
        js = lambda name, obj: json.dump(obj, open(os.path.join(self.wd, name), "w", encoding="utf-8"), indent=1)
        js("params.json", {"x": list(map(float, x)), "P": {k: round(float(v), 4) for k, v in P.items()}, "tag": tag,
                           "model": os.path.abspath(self.a.model)})
        self.save_geometry(x)

    def save_geometry(self, x):
        """corners.json (every fitted edge and its part) and faces.json: the gate compares the .blend with those that the
        photos show (fit_distance.py)."""
        part = self.M.part_of
        Fw, Ew = self.geom(x)
        docs = {"corners.json": {nm: {"group": g, "part": part(nm), "a": np.round(A, 3).tolist(), "b": np.round(B, 3).tolist()}
                                 for nm, (g, A, B) in Ew.items()},
                "faces.json": {"id": self.bid, "faces": [[nm, part(nm), np.round(v, 4).tolist()] for nm, v in Fw]}}
        for name, doc in docs.items():
            with open(os.path.join(self.wd, name), "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=1)

    def bound_hits(self, x):
        M = self.M
        span = M.HI - M.LO
        pinned = span <= 0.02 * np.maximum(np.maximum(np.abs(M.LO), np.abs(M.HI)), 1e-3)    # e.g. (0.15, 0.149, 0.151)
        hits = [n for n, v, lo, hi, sp, pn in zip(M.NAMES, x, M.LO, M.HI, span, pinned)
                if not pn and min(v - lo, hi - v) < 0.01 * sp]
        if hits:
            self.log("   BOUND: " + ", ".join(f"{n}={M.todict(x)[n]:.3f}" for n in hits)
                     + "  -> measure from the cloud, pin (narrow lo/hi), refit")
        return hits

    def push_blender(self):
        if not self.a.push_blender:
            return
        try:
            r = subprocess.run([sys.executable, CLIENT, PUSH, "--port", str(self.a.port), "--timeout", "60", "--",
                                "--faces", os.path.join(self.wd, "faces.json")], capture_output=True, text=True, timeout=90)
            self.log("   blender:", (r.stdout.strip().splitlines() or [r.stderr.strip()[:120] or "?"])[-1])
        except Exception as exc:                 # never fatal
            self.log("   blender push failed:", exc)

    # ------------------------------------------------------------------ run
    def run(self):
        a, M = self.a, self.M
        if a.sil_legacy and not (a.tag and a.eval_only):
            print("pf_fit: --sil-legacy is a diagnostic re-score: give --tag and --eval-only, so "
                  "metrics.json is never written with the pre-009 silhouette")
            return 2
        x0 = M.X0.copy()
        pj = os.path.join(self.wd, "params.json")
        if a.resume or a.eval_only:
            if not os.path.exists(pj):
                print(f"pf_fit: {pj} not found (run a fit first)"); return 2
            pp = json.load(open(pj, encoding="utf-8"))["P"]
            x0 = np.array([pp.get(n, v) for n, v in zip(M.NAMES, M.X0)], float)
            for n, v in M.PINNED.items():
                i = list(M.NAMES).index(n)
                if a.eval_only and abs(x0[i] - v) > 2 * PIN * v + 5e-5:       # params.json keeps 4 decimals
                    print(f"pf_fit: params.json has {n} = {x0[i]:.4f} but the measured, pinned width gives {v:.4f}: "
                          "fit again before scoring")
                    return 2
                if a.resume and not a.eval_only:
                    x0[i] = v
        if M.PINNED:
            self.log("pinned to the measured width (thin_width.py): "
                     + ", ".join(f"{n}={v:.4f}" for n, v in M.PINNED.items()))
        self.load_cloud(x0)
        fj = os.path.join(self.wd, "frames_used.json")
        if os.path.exists(fj) and not a.reselect and not a.init:
            self.FRAMES = json.load(open(fj, encoding="utf-8"))
            if len(self.FRAMES) > a.max_frames:            # a cache written under the old 90-frame default
                n0 = len(self.FRAMES)
                self.FRAMES = budget_frames(self.FRAMES, self.FR, a.max_frames)
                json.dump(self.FRAMES, open(fj, "w", encoding="utf-8"), indent=1)
                self.log(f"view budget: cached frames_used.json {n0} -> {len(self.FRAMES)}")
        else:
            self.FRAMES = self.select_frames(x0)
            json.dump(self.FRAMES, open(fj, "w", encoding="utf-8"), indent=1)
        if a.only_frames:
            keep = a.only_frames.split(",")
            self.FRAMES = [o for o in self.FRAMES if o["frame"] in keep]
        if not self.FRAMES:
            self.log("no usable frames: lower --min-size/--min-sharp/--min-vis or raise --max-dist")
            return 2
        self.log("frames used:", len(self.FRAMES))
        for o in self.FRAMES:
            self.log(f"  {o['frame']} size {o['size']} vis {o['vis']} sharp {o['sharp']} az {o['az']} el {o['el']} dist {o['dist']}")
        self.load_frame_data()

        if a.init or a.eval_only:
            tag = a.tag or ("init" if a.init else "eval")
            res = self.evaluate(x0, tag)
            npass = self.summary(res, tag)
            write_metrics(os.path.join(self.wd, f"metrics_{tag}.json"), res, self.displaced)
            if a.eval_only and not a.tag:      # the verdict on params.json, read by the factory and the gate
                write_metrics(os.path.join(self.wd, "metrics.json"), res, self.displaced)
            if a.init:
                self.save(x0, "init")
                return 0
            self.save_geometry(x0)
            return 0 if npass == len(res) and displaced_ok({DISPLACED: self.displaced})[0] else 1

        x = x0.copy()
        self.save(x, "start")
        self.push_blender()
        radii = [float(r) for r in a.radii.split(",")] if a.radii else ([8, 6, 4, 4] if a.resume else [24, 16, 10, 7, 5, 4, 4])
        act = (np.ones(len(x0), bool) if not a.active else
               np.array([any(n == t or n.startswith(t) for t in a.active.split(",")) for n in M.NAMES]))
        self.log("active params:", [n for n, k in zip(M.NAMES, act) if k])
        for it, R in enumerate(radii):
            t0 = time.time()
            rows = self.build_matches(x, R)
            if len(rows) < act.sum() + 3:
                self.log(f"it {it} R {R}: only {len(rows)} matches - stopping (check frames, edges, initial pose)")
                break
            f_full = self.residual_fn(rows)
            xf = x.copy()

            def f(xa):
                xx = xf.copy()
                xx[act] = xa
                return f_full(xx)
            r0 = f(x[act])
            lo, hi = M.LO[act], M.HI[act]
            xa0 = np.clip(x[act], lo + 1e-9, hi - 1e-9)
            sol = least_squares(f, xa0, bounds=(lo, hi), loss="soft_l1", f_scale=1.5, x_scale="jac", max_nfev=60, diff_step=1e-6)
            x = xf.copy()
            x[act] = sol.x
            r1 = f(x[act])
            self.log(f"it {it} R {R:g} matches {len(rows)} | med|r| {np.median(np.abs(r0[:len(rows)])):.2f} -> "
                     f"{np.median(np.abs(r1[:len(rows)])):.2f} | nfev {sol.nfev} {time.time() - t0:.0f}s")
            self.log("   ", {n: round(float(v), 3) for n, v in zip(M.NAMES, x)})
            self.save(x, f"it{it}")
            self.push_blender()
        self.bound_hits(x)
        tag = a.tag or "fit"
        if a.no_eval:
            self.log(f"[{tag}] done (no evaluation)")
            return 0
        res = self.evaluate(x, tag)
        npass = self.summary(res, tag)
        write_metrics(os.path.join(self.wd, "metrics.json"), res, self.displaced)
        write_metrics(os.path.join(self.wd, f"metrics_{tag}.json"), res, self.displaced)
        return 0 if npass == len(res) and displaced_ok({DISPLACED: self.displaced})[0] else 1


def main(argv=None):
    return Fit(parse(argv)).run()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ModelError as exc:   # a malformed model: the message and exit status 1 of a script error
        sys.exit(str(exc))
