"""2D outlines of point components (research note section 17.3, recess action).

    poly = component_outline(Q, cell)        # Q: (n, 2) plane coordinates -> counter-clockwise polygon
    poly = simplify(poly, tol)               # Douglas-Peucker on a closed polygon
    poly = offset(poly, d)                   # miter offset, outward for d > 0

The component is rasterised at `cell`, closed once, its holes filled, and its largest region traced by marching
squares at the 0.5 level, so the outline runs half a cell outside the occupied cell centres (the edge of the
sampled area). numpy + scipy only.
"""
import numpy as np
from scipy import ndimage


def polygon_area(V):
    x, y = V[:, 0], V[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


# marching-squares cases: corner bits (bottom-left 1, bottom-right 2, top-right 4, top-left 8) -> edge pairs.
# Edges: 0 bottom, 1 right, 2 top, 3 left. Saddles (5, 10) are split so that occupied corners stay connected.
_CASES = {1: [(3, 0)], 2: [(0, 1)], 3: [(3, 1)], 4: [(1, 2)], 5: [(3, 2), (1, 0)], 6: [(0, 2)], 7: [(3, 2)],
          8: [(2, 3)], 9: [(2, 0)], 10: [(0, 3), (2, 1)], 11: [(2, 1)], 12: [(1, 3)], 13: [(1, 0)], 14: [(0, 3)]}


def _edge_point(i, j, e):
    """Midpoint of edge e of the square whose bottom-left corner is grid node (i, j) (i = row, j = column)."""
    return {0: (j + 0.5, i), 1: (j + 1.0, i + 0.5), 2: (j + 0.5, i + 1.0), 3: (j, i + 0.5)}[e]


def trace(mask):
    """Closed loops (x = column, y = row, in node units) around True regions of a padded mask."""
    m = np.pad(mask.astype(np.uint8), 1)
    code = m[:-1, :-1] * 1 + m[:-1, 1:] * 2 + m[1:, 1:] * 4 + m[1:, :-1] * 8
    nxt = {}
    for i, j in zip(*np.nonzero((code > 0) & (code < 15))):
        for a, b in _CASES[int(code[i, j])]:
            pa, pb = _edge_point(i, j, a), _edge_point(i, j, b)
            nxt[pa] = pb
    loops = []
    while nxt:
        start, p = next(iter(nxt.items()))
        loop = [start]
        cur = start
        while True:
            q = nxt.pop(cur, None)
            if q is None or q == start:
                break
            loop.append(q)
            cur = q
        if len(loop) >= 3:
            loops.append(np.asarray(loop, float) - 1.0)          # undo the padding
    return loops


def component_outline(Q, cell):
    """Counter-clockwise outline (plane units) of the largest raster region of points Q."""
    Q = np.asarray(Q, float)
    lo = Q.min(0) - cell
    ij = np.floor((Q - lo) / cell).astype(int)
    shape = ij.max(0) + 2
    occ = np.zeros((shape[1], shape[0]), bool)                     # rows = y, columns = x
    occ[ij[:, 1], ij[:, 0]] = True
    occ = ndimage.binary_fill_holes(ndimage.binary_closing(occ, iterations=1) | occ)
    lab, n = ndimage.label(occ)
    if n == 0:
        return None
    big = lab == (np.argmax(np.bincount(lab.ravel())[1:]) + 1)
    loops = trace(big)
    if not loops:
        return None
    L = max(loops, key=lambda v: abs(polygon_area(v)))
    V = lo + (L + 0.5) * cell                                      # node (j, i) = centre of cell (j, i)
    return V if polygon_area(V) > 0 else V[::-1]


def _dp(P, tol):
    if len(P) < 3:
        return P
    a, b = P[0], P[-1]
    ab = b - a
    n = np.hypot(*ab)
    D = P - a
    d = np.abs(ab[0] * D[:, 1] - ab[1] * D[:, 0]) / n if n > 1e-12 else np.hypot(*D.T)
    k = int(np.argmax(d))
    if d[k] <= tol:
        return np.array([a, b])
    return np.vstack([_dp(P[:k + 1], tol)[:-1], _dp(P[k:], tol)])


def simplify(V, tol):
    """Douglas-Peucker on a closed polygon, split at the vertex farthest from the first one."""
    V = np.asarray(V, float)
    if len(V) <= 4:
        return V
    k = int(np.argmax(np.hypot(*(V - V[0]).T)))
    A = _dp(np.vstack([V[:k + 1]]), tol)
    B = _dp(np.vstack([V[k:], V[:1]]), tol)
    out = np.vstack([A[:-1], B[:-1]])
    return out if len(out) >= 3 else V


MITER_COS = 2.0 ** -0.5          # miter up to a 90 deg turn (sqrt(2) d at a square corner), bevel beyond


def offset(V, d):
    """Offset of a counter-clockwise polygon by d (outward for d > 0). Section 18.5: a miter at a turn sharper than
    90 deg reaches d / cos(half turn) from the outline (up to the old cap of 4 d), so a staircase vertex threw the
    cutter 2.8 x 3 sigma_bar beyond the data. Turns up to 90 deg keep their miter (a rectangle stays square, every
    point within sqrt(2) d); sharper turns away from the polygon get a bevel (two points, each at d along its edge's
    normal), as the Minkowski sum with a disc would. Turns into the polygon keep the capped miter."""
    V = np.asarray(V, float)
    E = np.roll(V, -1, axis=0) - V
    n = np.column_stack([E[:, 1], -E[:, 0]]) / np.maximum(np.hypot(*E.T), 1e-12)[:, None]
    n_prev = np.roll(n, 1, axis=0)
    bis = n + n_prev
    L = np.maximum(np.hypot(*bis.T), 1e-12)
    bis = bis / L[:, None]
    cos_half = np.clip((bis * n).sum(1), 0.25, 1.0)
    E_prev = np.roll(E, 1, axis=0)
    turn = E_prev[:, 0] * E[:, 1] - E_prev[:, 1] * E[:, 0]          # > 0: convex vertex of a CCW polygon
    away = (turn > 0) if d > 0 else (turn < 0)
    out = []
    for i in range(len(V)):
        if away[i] and cos_half[i] < MITER_COS - 1e-9:
            out.append(V[i] + n_prev[i] * d)
            out.append(V[i] + n[i] * d)
        else:
            out.append(V[i] + bis[i] * (d / cos_half[i]))
    return np.asarray(out)
