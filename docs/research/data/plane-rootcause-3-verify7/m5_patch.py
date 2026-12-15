# M5 as a diagnostic patch: plane-detection-rootcause-3.md section 7.4. Not repository code.
# exec'd into structure_card's namespace. A facade-band point counts only for the volume whose roof
# points are nearest in plan; volume_part is otherwise unchanged. One volume: nothing changes.
from scipy.spatial import cKDTree as _m5_tree

_m5_volume_part = volume_part


def _m5_volumes(R, planes, edges, o):
    vols = []
    for group in components(range(len(planes)), edges):
        idx = np.concatenate([planes[k][2] for k in group])
        area = len(np.unique(np.floor(R[idx, :2] / o["cell"]).astype(np.int64), axis=0)) * o["cell"] ** 2
        if area >= o["min_part_m2"]:
            vols.append((sorted(int(k) for k in group), idx))
    return vols


def volume_part(pid, R, P, planes, group, edges, ground, o):
    vols = _m5_volumes(R, planes, edges, o)
    mine = [i for i, (g, _idx) in enumerate(vols) if g == sorted(int(k) for k in group)]
    if len(vols) > 1 and mine:
        band = (P[:, 2] > ground + o["wall_band"]) & (P[:, 2] < ground + o["min_roof_h"] - 0.2)
        rows = np.flatnonzero(band)
        xy = np.concatenate([R[idx, :2] for _g, idx in vols])
        who = np.concatenate([np.full(len(idx), i) for i, (_g, idx) in enumerate(vols)])
        _d, nn = _m5_tree(xy).query(P[rows, :2], k=1)
        keep = np.ones(len(P), dtype=bool)
        keep[rows[who[np.asarray(nn)] != mine[0]]] = False
        P = P[keep]
    return _m5_volume_part(pid, R, P, planes, group, edges, ground, o)
