#!/usr/bin/env python3
"""Displaced-copy test: do the photo lines tell the model from copies of itself moved a few pixels aside?

The distance to the nearest photo edge is small everywhere on tiles, planks or leaves, so "<= 4 px" alone also accepts a
wrong model there. Each part is therefore copied along every direction its own edges run in (a part can slide along its
long edges without those edges noticing), LO_PX..HI_PX px to each side, the same way in all frames. Only samples whose
edge leaves its own line by more than TRUNC_PX count for a direction. Score = mean of min(distance, TRUNC_PX);
p = (1 + copies that score as well) / (1 + COPIES), the worst direction and side of the part.

TRUNC_PX = the 4 px limit; LO_PX = twice that, so a model inside the limit has only copies outside it; HI_PX = pf_fit's
first search radius; the copies are spread evenly, so the same input gives the same p. A direction with fewer than
MIN_SAMPLES such samples is "loose": the photos cannot tell the part's position along it (a long rail without its ends).
Research: docs/research/honest-checks.md (B2). The verdict on a written file is metrics_file.displaced_ok.
"""
import numpy as np

TRUNC_PX, LO_PX, HI_PX, COPIES = 4.0, 8.0, 24.0, 99
SAME_DEG = 15.0                 # edges within this angle run in one direction
MIN_SAMPLES = 10                # as pf_fit.PART_MIN_SAMPLES
STEPS = np.r_[np.linspace(LO_PX, HI_PX, COPIES), -np.linspace(LO_PX, HI_PX, COPIES)]


class Test:
    def __init__(self, edges):
        """edges: [(name, part, A, B)] in world coordinates, straight pieces of everything that is scored."""
        self.dirs, self.names, self.of = [], [], {}          # unit vectors, the edge that names each, part -> directions
        self.acc = {}
        rows = sorted(((float(np.linalg.norm(np.subtract(b, a))), n, p, np.subtract(b, a)) for n, p, a, b in edges),
                      key=lambda r: (-r[0], r[1]))
        for length, name, part, v in rows:
            if length > 1e-6:
                self.of.setdefault(part, set()).add(self._direction(v / length, name))
        for part, own in self.of.items():
            if len(own) == 1:                                # posts, one rail: also test the two directions across it
                a, name = self.dirs[min(own)], "across " + self.names[min(own)]
                b = np.cross(a, np.eye(3)[int(np.argmin(np.abs(a)))])
                b /= np.linalg.norm(b)
                own |= {self._direction(b, name), self._direction(np.cross(a, b), name)}

    def _direction(self, v, name):
        k = next((i for i, d in enumerate(self.dirs) if abs(float(d @ v)) >= np.cos(np.radians(SAME_DEG))), len(self.dirs))
        if k == len(self.dirs):
            self.dirs.append(v)
            self.names.append(name)
        return k

    def add(self, frame, dts, bins, S, normal, part):
        """One frame's visible samples. dts (8, h, w): distance to the nearest photo edge per direction bin, of the crop
        at frame["off"]; S: world points; normal: image normals."""
        R, t, off = frame["w2c"][:3, :3], frame["w2c"][:3, 3], frame["off"]
        h, w = dts.shape[1:]
        cam = np.asarray(S, float) @ R.T + t
        focal = np.array([frame["fx"], frame["fy"]])
        centre = np.array([frame["cx"], frame["cy"]]) - off

        def look(p, b):                                      # p (..., 3) camera coordinates
            uv = p[..., :2] / p[..., 2:] * focal + centre
            x = np.clip(np.round(uv[..., 0]).astype(int), 0, w - 1)
            y = np.clip(np.round(uv[..., 1]).astype(int), 0, h - 1)
            return np.minimum(dts[b, y, x], TRUNC_PX)
        for name in np.unique(part):
            mine = part == name
            c, n, b = cam[mine], normal[mine], bins[mine]
            metre = float(np.median(c[:, 2])) / frame["fx"]  # metres that look like 1 px, square to the view
            for k, d in enumerate(self.dirs):
                e = R @ d * metre
                speed = (e[:2] - c[:, :2] / c[:, 2:] * e[2]) / c[:, 2:] * focal          # px per px of STEPS
                off_line = np.abs((speed * n).sum(1)) * LO_PX > TRUNC_PX
                if not off_line.any():
                    continue
                q, bq = c[off_line], b[off_line]
                a = self.acc.setdefault((str(name), k), [0.0, np.zeros(len(STEPS)), 0])
                a[0] += float(look(q, bq).sum())
                a[1] += look(q[:, None, :] + STEPS[:, None] * e, bq[:, None]).sum(0)
                a[2] += len(q)

    def table(self):
        """{part or "all": {p, along (the edge that names the worst direction), score, copies (median), n, loose}}."""
        out = {}
        for key in [*sorted(self.of), "all"]:
            worst, loose = None, []
            for k in sorted(self.of.get(key, range(len(self.dirs)))):
                got = [a for (p, j), a in self.acc.items() if j == k and key in (p, "all")]
                n = sum(a[2] for a in got)
                if n < MIN_SAMPLES:
                    loose.append(self.names[k])
                    continue
                s, c = sum(a[0] for a in got), sum(a[1] for a in got)
                good = (c <= s + 1e-9).reshape(2, COPIES).sum(1).max()
                row = {"p": round((1 + int(good)) / (1 + COPIES), 2), "along": self.names[k], "score": round(s / n, 2),
                       "copies": round(float(np.median(c)) / n, 2), "n": n}
                if worst is None or (row["p"], row["score"] - row["copies"]) > (worst["p"], worst["score"] - worst["copies"]):
                    worst = row
            if worst or loose:
                out[key] = {**(worst or {"p": None, "n": 0}), "loose": loose}
        return out
