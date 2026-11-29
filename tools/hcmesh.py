# -*- coding: utf-8 -*-
"""Shared geometry core for the clothing pipeline.

Contents
  * mesh IO (npz from geom_dump, JSON from cloth_src_export / fit json)
  * closest-point / signed-distance queries against a triangle mesh
  * connected components, boundary loops, edge statistics
  * a z-buffer rasteriser (perspective camera) that returns colour / id / depth images
  * camera helpers so every view used by the detectors is reproducible

All positions are metres in game space (Unity, Y-up, character stands at y=0).
"""
import json
import math
import os

import numpy as np
from PIL import Image


def kdtree(V):
    """scipy 只在做最近点/距离查询时才需要；渲染类工具（acc_icon/acc_view）不该被它拖住，
    所以这里延迟导入，缺 scipy 时报一句能看懂的话。"""
    try:
        from scipy.spatial import cKDTree
    except ImportError:
        raise SystemExit("这个操作要 scipy（最近邻查询）：python -m pip install scipy")
    return cKDTree(V)

# ----------------------------------------------------------------------------- IO


def load_src(path):
    """cloth_src_export JSON -> dict(V, UV, T, tri_mat, mats, vert_comp)."""
    d = json.load(open(path, encoding="utf-8"))
    return {
        "V": np.asarray(d["verts"], dtype=np.float64),
        "UV": np.asarray(d["uv"], dtype=np.float64),
        "T": np.asarray(d["tris"], dtype=np.int64),
        "tri_mat": np.asarray(d["tri_mat"], dtype=np.int64),
        "mats": d["materials"],
        "vert_comp": np.asarray(d.get("vert_comp") or [], dtype=np.int64),
        "meta": d,
    }


def load_npz(path):
    d = np.load(path, allow_pickle=True)
    return {
        "V": d["positions"].astype(np.float64),
        "N": d["normals"].astype(np.float64) if "normals" in d else None,
        "UV": d["uv0"].astype(np.float64),
        "T": d["triangles"].astype(np.int64).reshape(-1, 3),
        "W": d["weights"].astype(np.float64),
        "I": d["bone_indices"].astype(np.int64),
        "name": str(d["name"]),
    }


def save_npz(path, V, T, UV=None, N=None, W=None, I=None, name="", **extra):
    kw = {"positions": V, "triangles": T.reshape(-1)}
    if UV is not None:
        kw["uv0"] = UV
    if N is not None:
        kw["normals"] = N
    if W is not None:
        kw["weights"] = W
    if I is not None:
        kw["bone_indices"] = I
    kw.update(extra)
    np.savez_compressed(path, name=name, **kw)


# ------------------------------------------------------------------- basic geometry


def tri_points(V, T):
    return V[T]  # (M,3,3)


def vertex_normals(V, T):
    fn = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    n = np.zeros_like(V)
    for k in range(3):
        np.add.at(n, T[:, k], fn)
    ln = np.linalg.norm(n, axis=1)
    ln[ln < 1e-12] = 1.0
    return n / ln[:, None]


def face_normals(V, T):
    fn = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    ln = np.linalg.norm(fn, axis=1)
    ln[ln < 1e-12] = 1.0
    return fn / ln[:, None]


def components(nvert, T):
    """Union-find connected components over triangles; returns (labels, sizes)."""
    parent = np.arange(nvert)

    def find(a):
        root = a
        while parent[root] != root:
            root = parent[root]
        while parent[a] != root:
            parent[a], a = root, parent[a]
        return root

    for tri in T:
        for a, b in ((tri[0], tri[1]), (tri[1], tri[2])):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra
    labels = np.array([find(i) for i in range(nvert)])
    uniq, inv = np.unique(labels, return_inverse=True)
    return inv, np.bincount(inv)


def boundary_edges(T):
    """Edges used by exactly one triangle -> (E,2) array of vertex indices."""
    e = np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]], axis=0)
    e = np.sort(e, axis=1)
    key = e[:, 0] * np.iinfo(np.int64).max // 4 + e[:, 1]
    order = np.argsort(key)
    k = key[order]
    same = np.r_[False, k[1:] == k[:-1]]
    # boundaries are edges appearing exactly once
    vals, counts = np.unique(k, return_counts=True)
    once = vals[counts == 1]
    mask = np.isin(key, once)
    return e[mask]


def edge_lengths(V, T):
    e = np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]], axis=0)
    return np.linalg.norm(V[e[:, 0]] - V[e[:, 1]], axis=1), np.sort(e, axis=1)


def triangle_areas(V, T):
    return 0.5 * np.linalg.norm(np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]]), axis=1)


def closest_on_triangles(P, A, B, C):
    """Vectorised closest point on each triangle (Ericson).  P:(N,3) A/B/C:(K,3).

    N must equal K (one query per triangle) or broadcast; returns
    (closest (N,3), bary (N,3)).
    """
    ab = B - A
    ac = C - A
    ap = P - A
    d1 = np.einsum("ij,ij->i", ab, ap)
    d2 = np.einsum("ij,ij->i", ac, ap)
    bp = P - B
    d3 = np.einsum("ij,ij->i", ab, bp)
    d4 = np.einsum("ij,ij->i", ac, bp)
    cp = P - C
    d5 = np.einsum("ij,ij->i", ab, cp)
    d6 = np.einsum("ij,ij->i", ac, cp)

    n = len(P)
    out = np.zeros((n, 3))
    bary = np.zeros((n, 3))
    done = np.zeros(n, dtype=bool)

    def put(mask, pts, bw):
        if not np.any(mask):
            return
        out[mask] = pts[mask]
        bary[mask] = bw[mask]
        done[mask] = True

    m = (~done) & (d1 <= 0) & (d2 <= 0)
    put(m, A, np.tile([1.0, 0.0, 0.0], (n, 1)))

    m = (~done) & (d3 >= 0) & (d4 <= d3)
    put(m, B, np.tile([0.0, 1.0, 0.0], (n, 1)))

    vc = d1 * d4 - d3 * d2
    m = (~done) & (vc <= 0) & (d1 >= 0) & (d3 <= 0)
    if np.any(m):
        v = np.zeros(n)
        denom = (d1 - d3)
        denom[denom == 0] = 1e-12
        v = d1 / denom
        pts = A + ab * v[:, None]
        put(m, pts, np.stack([1 - v, v, np.zeros(n)], axis=1))

    m = (~done) & (d6 >= 0) & (d5 <= d6)
    put(m, C, np.tile([0.0, 0.0, 1.0], (n, 1)))

    vb = d5 * d2 - d1 * d6
    m = (~done) & (vb <= 0) & (d2 >= 0) & (d6 <= 0)
    if np.any(m):
        denom = (d2 - d6)
        denom[denom == 0] = 1e-12
        w = d2 / denom
        pts = A + ac * w[:, None]
        put(m, pts, np.stack([1 - w, np.zeros(n), w], axis=1))

    va = d3 * d6 - d5 * d4
    m = (~done) & (va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0)
    if np.any(m):
        denom = (d4 - d3) + (d5 - d6)
        denom[denom == 0] = 1e-12
        w = (d4 - d3) / denom
        pts = B + (C - B) * w[:, None]
        put(m, pts, np.stack([np.zeros(n), 1 - w, w], axis=1))

    m = ~done
    if np.any(m):
        denom = va + vb + vc
        denom[denom == 0] = 1e-12
        v = vb / denom
        w = vc / denom
        pts = A + ab * v[:, None] + ac * w[:, None]
        bw = np.stack([1 - v - w, v, w], axis=1)
        out[m] = pts[m]
        bary[m] = bw[m]
    return out, bary


class SurfaceQuery:
    """Nearest-point / signed-distance queries against a closed-ish triangle mesh."""

    def __init__(self, V, T, nvert=None):
        self.V = V
        self.T = T
        self.nv = vertex_normals(V, T)
        self.tree = kdtree(V)
        self.k = 12
        v2t = [[] for _ in range(len(V))]
        for ti, tri in enumerate(T):
            for v in tri:
                v2t[v].append(ti)
        self.v2t = v2t

    def _candidates(self, P):
        k = min(self.k * 3, len(self.V))
        _, idx = self.tree.query(P, k=k)
        cand = np.empty((len(P), self.k), dtype=np.int64)
        for i in range(len(P)):
            seen, lst = set(), []
            for v in np.atleast_1d(idx[i]):
                for ti in self.v2t[int(v)]:
                    if ti not in seen:
                        seen.add(ti)
                        lst.append(ti)
                    if len(lst) >= self.k:
                        break
                if len(lst) >= self.k:
                    break
            while len(lst) < self.k:
                lst.append(lst[-1] if lst else 0)
            cand[i] = lst[: self.k]
        return cand

    def closest(self, P, cand=None, chunk=20000):
        """Return (dist, closest_point, tri_index, bary) for each query point."""
        P = np.asarray(P, dtype=np.float64)
        n = len(P)
        best_d = np.full(n, np.inf)
        best_cp = np.zeros((n, 3))
        best_t = np.zeros(n, dtype=np.int64)
        best_b = np.zeros((n, 3))
        if cand is None:
            cand = self._candidates(P)
        for s in range(0, n, chunk):
            sl = slice(s, min(n, s + chunk))
            sub = P[sl]
            ti = cand[sl]
            k = ti.shape[1]
            for c in range(k):
                ids = ti[:, c]
                A, B, C = self.V[self.T[ids, 0]], self.V[self.T[ids, 1]], self.V[self.T[ids, 2]]
                cp, bary = closest_on_triangles(sub, A, B, C)
                d = np.linalg.norm(sub - cp, axis=1)
                better = d < best_d[sl]
                if np.any(better):
                    g = np.arange(sl.start, sl.stop)[better]
                    best_d[g] = d[better]
                    best_cp[g] = cp[better]
                    best_b[g] = bary[better]
                    best_t[g] = ids[better]
        return best_d, best_cp, best_t, best_b

    def signed(self, P, cand=None):
        """Signed distance (negative = inside the surface)."""
        d, cp, ti, bary = self.closest(P, cand)
        nrm = np.einsum("ij,ijk->ik", bary, self.nv[self.T[ti]])
        ln = np.linalg.norm(nrm, axis=1)
        ln[ln < 1e-12] = 1.0
        nrm = nrm / ln[:, None]
        sign = np.sign(np.einsum("ij,ij->i", P - cp, nrm))
        sign[sign == 0] = 1.0
        return d * sign, cp, nrm, ti

    def ray_hits(self, P, N, maxd=0.01, eps=1e-7):
        """Distance along -N until the first triangle of this mesh is hit (inf if none).

        This is the "does the body cross the garment along the garment's own normal"
        test: it is what decides whether a cup really covers the skin, without being
        confused by body parts the garment is not supposed to cover.
        """
        P = np.asarray(P, dtype=np.float64)
        N = np.asarray(N, dtype=np.float64)
        if not hasattr(self, "_ctree"):
            self._cent = self.V[self.T].mean(axis=1)
            self._ctree = kdtree(self._cent)
        V, T = self.V, self.T
        out = np.full(len(P), np.inf)
        hits = np.zeros(len(P), dtype=np.int64) - 1
        for i in range(len(P)):
            idx = self._ctree.query_ball_point(P[i], maxd + 1e-4)
            if not idx:
                continue
            idx = np.asarray(idx, dtype=np.int64)
            A = V[T[idx, 0]]
            e1 = V[T[idx, 1]] - A
            e2 = V[T[idx, 2]] - A
            dr = -N[i]
            pv = np.cross(dr, e2)
            det = np.einsum("ij,ij->i", e1, pv)
            ok = np.abs(det) > eps
            if not np.any(ok):
                continue
            inv = np.zeros_like(det)
            inv[ok] = 1.0 / det[ok]
            tv = P[i] - A
            u = np.einsum("ij,ij->i", tv, pv) * inv
            qv = np.cross(tv, e1)
            v = np.einsum("j,ij->i", dr, qv) * inv
            t = np.einsum("ij,ij->i", e2, qv) * inv
            good = ok & (u >= 0) & (u <= 1) & (v >= 0) & (u + v <= 1) & (t > 0) & (t < maxd)
            if np.any(good):
                cand = np.where(good, t, np.inf)
                j = int(np.argmin(cand))
                if np.isfinite(cand[j]):
                    out[i] = cand[j]
                    hits[i] = idx[j]
        return out, hits

    def signed_parity(self, P, cand=None):
        """Signed distance with the sign decided by ray parity (authoritative)."""
        d, cp, ti, bary = self.closest(P, cand)
        nrm = np.einsum("ij,ijk->ik", bary, self.nv[self.T[ti]])
        ln = np.linalg.norm(nrm, axis=1)
        ln[ln < 1e-12] = 1.0
        nrm = nrm / ln[:, None]
        ins = self.inside(P)
        return np.where(ins, -d, d), cp, nrm, ti

    def inside(self, P, dirs=None, chunk=64, eps=1e-7):
        """Ray-parity inside test (majority vote over several ray directions).

        The pseudo-normal sign above is unreliable on strongly convex parts (a garment
        cup vertex whose nearest body point sits in the cleavage gets the wrong sign),
        which silently hides real penetration.  Parity against the closed body mesh does
        not have that failure mode.
        """
        P = np.asarray(P, dtype=np.float64)
        if dirs is None:
            dirs = [(1.0, 0.00713, 0.01371), (-0.00917, 1.0, 0.00641), (0.00553, -0.00839, 1.0)]
        T = self.T
        A = self.V[T[:, 0]]
        e1 = self.V[T[:, 1]] - A
        e2 = self.V[T[:, 2]] - A
        votes = np.zeros(len(P), dtype=np.float64)
        for dr in dirs:
            dr = np.asarray(dr, dtype=np.float64)
            dr /= np.linalg.norm(dr)
            pv = np.cross(dr, e2)
            det = np.einsum("ij,ij->i", e1, pv)
            ok = np.abs(det) > eps
            inv = np.zeros_like(det)
            inv[ok] = 1.0 / det[ok]
            cnt = np.zeros(len(P), dtype=np.int64)
            for s in range(0, len(P), chunk):
                sub = P[s:s + chunk]
                tv = sub[:, None, :] - A[None, :, :]
                u = np.einsum("ij,qij->qi", pv, tv) * inv
                qv = np.cross(tv, e1[None, :, :])
                v = np.einsum("k,qik->qi", dr, qv) * inv
                t = np.einsum("ij,qij->qi", e2, qv) * inv
                hit = ok & (u >= 0) & (u <= 1) & (v >= 0) & (u + v <= 1) & (t > 0)
                cnt[s:s + chunk] = hit.sum(axis=1)
            votes += (cnt % 2).astype(np.float64)
        return votes > len(dirs) / 2.0


# ------------------------------------------------------------------------ rendering


def look_at(eye, target, up=(0.0, 1.0, 0.0)):
    eye = np.asarray(eye, dtype=np.float64)
    target = np.asarray(target, dtype=np.float64)
    up = np.asarray(up, dtype=np.float64)
    f = target - eye
    f /= np.linalg.norm(f)
    up = up - f * np.dot(up, f)
    if np.linalg.norm(up) < 1e-8:
        up = np.array([0.0, 0.0, 1.0])
    up /= np.linalg.norm(up)
    s = np.cross(f, up)
    s /= np.linalg.norm(s)
    u = np.cross(s, f)
    # rows: right, up, forward
    m = np.stack([s, u, -f], axis=0)
    return m, eye


def project(V, view, eye, fov_deg, W, H):
    """Perspective projection.  Returns (xs, ys, depth, visible) in pixel coords."""
    cam = (V - eye) @ view.T          # camera space, -z forward
    z = -cam[:, 2]
    eps = 1e-6
    zz = np.where(z > eps, z, eps)
    f = 0.5 * H / math.tan(math.radians(fov_deg) * 0.5)
    xs = W * 0.5 + f * cam[:, 0] / zz
    ys = H * 0.5 - f * cam[:, 1] / zz
    return xs, ys, zz, z > eps


def rasterize(V, T, view, eye, fov_deg, W, H, face_color=None, shade=True,
              light=(-0.4, 0.65, 0.65), depth_only=False, cull=False):
    """Z-buffer rasterise a triangle mesh.

    Returns dict(depth, id, rgb, mask) with float32 depth (inf = empty),
    int32 triangle id per pixel, uint8 rgb.  ``cull`` drops back faces, which is what a
    game shader does and what you want when judging a closed shell (otherwise the inside
    of a cuff or a lining shows up and reads as a defect).
    """
    K = len(T)
    depth = np.full((H, W), np.inf, dtype=np.float64)
    tid = np.full((H, W), -1, dtype=np.int32)

    xs, ys, zs, vis = project(V, view, eye, fov_deg, W, H)
    keepmask = vis[T].all(axis=1)
    if cull:
        fn = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
        cen = V[T].mean(axis=1)
        keepmask &= np.einsum("ij,ij->i", fn, np.asarray(eye) - cen) > 0.0
    tri = T[keepmask]
    orig = np.flatnonzero(keepmask)
    if len(tri) == 0:
        return {"depth": depth.astype(np.float32), "id": tid, "rgb": np.zeros((H, W, 3), np.uint8),
                "mask": np.zeros((H, W), bool)}
    px, py, pz = xs[tri], ys[tri], zs[tri]

    x0 = np.floor(px.min(axis=1)).astype(int)
    x1 = np.ceil(px.max(axis=1)).astype(int)
    y0 = np.floor(py.min(axis=1)).astype(int)
    y1 = np.ceil(py.max(axis=1)).astype(int)
    keep = (x1 >= 0) & (x0 < W) & (y1 >= 0) & (y0 < H)
    tri, px, py, pz = tri[keep], px[keep], py[keep], pz[keep]
    orig = orig[keep]
    x0, x1, y0, y1 = x0[keep], x1[keep], y0[keep], y1[keep]
    x0 = np.clip(x0, 0, W - 1)
    x1 = np.clip(x1, 0, W - 1)
    y0 = np.clip(y0, 0, H - 1)
    y1 = np.clip(y1, 0, H - 1)

    order = np.argsort(-pz.mean(axis=1))  # far first; painter's over z-buffer
    for i in order:
        xx0, xx1, yy0, yy1 = x0[i], x1[i], y0[i], y1[i]
        if xx1 < xx0 or yy1 < yy0:
            continue
        gx = np.arange(xx0, xx1 + 1) + 0.5
        gy = np.arange(yy0, yy1 + 1) + 0.5
        gx, gy = np.meshgrid(gx, gy)
        ax, ay = px[i, 0], py[i, 0]
        bx, by = px[i, 1], py[i, 1]
        cx, cy = px[i, 2], py[i, 2]
        d = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(d) < 1e-12:
            continue
        w0 = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) / d
        w1 = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) / d
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
        if not np.any(inside):
            continue
        z = w0 * pz[i, 0] + w1 * pz[i, 1] + w2 * pz[i, 2]
        sub_depth = depth[yy0:yy1 + 1, xx0:xx1 + 1]
        upd = inside & (z < sub_depth)
        if not np.any(upd):
            continue
        sub_depth[upd] = z[upd]
        depth[yy0:yy1 + 1, xx0:xx1 + 1] = sub_depth
        sub_id = tid[yy0:yy1 + 1, xx0:xx1 + 1]
        sub_id[upd] = int(orig[i])
        tid[yy0:yy1 + 1, xx0:xx1 + 1] = sub_id

    rgb = np.zeros((H, W, 3), np.uint8)
    mask = np.isfinite(depth)
    flat = tid.reshape(-1)
    if depth_only:
        return {"depth": depth.astype(np.float32), "id": tid, "rgb": rgb, "mask": mask}
    idx = np.flatnonzero(mask)
    if len(idx):
        tri_ids = flat[idx]
        cols = np.zeros((len(idx), 3), np.float64)
        if face_color is not None:
            cols[:] = face_color[tri_ids]
        if shade:
            fn = face_normals(V, T)
            L = np.asarray(light, dtype=np.float64)
            L /= np.linalg.norm(L)
            lam = np.clip(np.abs(fn[tri_ids] @ L), 0.0, 1.0)
            cols = cols * (0.35 + 0.65 * lam)[:, None]
        rgb.reshape(-1, 3)[idx] = np.clip(cols * 255, 0, 255).astype(np.uint8)
    return {"depth": depth.astype(np.float32), "id": tid, "rgb": rgb, "mask": mask}


def orbit_view(yaw_deg, pitch_deg, center, dist):
    yaw = math.radians(yaw_deg)
    pitch = math.radians(pitch_deg)
    d = np.array([math.sin(yaw) * math.cos(pitch), math.sin(pitch), math.cos(yaw) * math.cos(pitch)])
    eye = np.asarray(center, dtype=np.float64) + d * dist
    view, eye = look_at(eye, center)
    return view, eye


def save_png(path, rgb):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    Image.fromarray(rgb).save(path)


def montage(paths, out, cols=None, scale=1.0):
    ims = [Image.open(p) for p in paths]
    if cols is None:
        cols = min(4, len(ims))
    rows = (len(ims) + cols - 1) // cols
    w, h = ims[0].size
    canvas = Image.new("RGB", (w * cols, h * rows), (24, 24, 28))
    for i, im in enumerate(ims):
        canvas.paste(im.convert("RGB"), ((i % cols) * w, (i // cols) * h))
    if scale != 1.0:
        canvas = canvas.resize((int(canvas.width * scale), int(canvas.height * scale)))
    canvas.save(out)
    return out
