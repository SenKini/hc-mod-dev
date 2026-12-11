# -*- coding: utf-8 -*-
"""Bake the source model's face makeup into the stock head's UV layout.

Route: the stock cf_O_face mesh is never touched (the face is shaped by the 51 slider
parameters). Only its albedo atlas is replaced: every texel of the stock UV is lifted to
its 3D position on the *fitted* game head, projected onto the source face surface, and
painted with the source face texture sampled at the source UV of that projection.

    python tools/face_tex_transfer.py

Inputs (all read-only):
    out/scratch/fitbase/stock_skin.npz   stock cf_O_face V(m) T UV
    out/hc/fit2/fit.npz                  fitted game head V (mm)
    out/hc/fit2/align.npz                s,R,t with game = s*(R@src)+t
    out/hc/src/tex/脸.png                source face albedo (512^2, makeup included)
    out/hc/face/tex/stock_cf_face_00_t.png  stock atlas (fallback colour)
Outputs:
    out/hc/fit2/tex/face_albedo.png           1024^2 RGBA, drop-in for cf_face_00_t
    out/hc/fit2/tex/face_albedo_preview.png   3-panel visual check (stock | new | front view)
    out/hc/fit2/tex/face_albedo_stats.json    hit / fallback / distance statistics
"""
import json
import os

import numpy as np
from PIL import Image
from scipy.spatial import cKDTree
import scipy.ndimage as ndi

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys_path = os.path.join(ROOT, "tools")


def p(*a):
    return os.path.join(ROOT, *a)


TEX_W = TEX_H = 1024
DIST_LIMIT = 12.0          # mm; beyond this the stock colour is kept
FEATHER_SIGMA = 0.9        # px


# ---------------------------------------------------------------- rasterizer
def rasterize(tri, uvs, W, H, pad_rt=0, depth=None):
    """Rasterize triangles given per-vertex 2D coords in [0,1] (v up).

    Returns (ids, bary) arrays of shape (H*W,) holding the covering triangle index
    (-1 outside) and its barycentric weights. Pixel centres are used; row 0 is v=1.
    When `depth` (per-vertex depth, larger = nearer to the camera) is given, a z-buffer
    keeps the nearest triangle per pixel instead of the last one written.
    """
    ids = np.full(W * H, -1, dtype=np.int32)
    bary = np.zeros((W * H, 3), dtype=np.float32)
    zbuf = np.full(W * H, -np.inf) if depth is not None else None
    # pixel space: u -> x, v -> y with y flipped
    px = uvs[:, 0] * W
    py = (1.0 - uvs[:, 1]) * H
    P = np.stack([px, py], axis=1)
    for t in range(len(tri)):
        i0, i1, i2 = tri[t]
        a, b, c = P[i0], P[i1], P[i2]
        x0 = max(int(np.floor(min(a[0], b[0], c[0]))) - pad_rt, 0)
        x1 = min(int(np.ceil(max(a[0], b[0], c[0]))) + pad_rt + 1, W)
        y0 = max(int(np.floor(min(a[1], b[1], c[1]))) - pad_rt, 0)
        y1 = min(int(np.ceil(max(a[1], b[1], c[1]))) + pad_rt + 1, H)
        if x1 <= x0 or y1 <= y0:
            continue
        xs = np.arange(x0, x1) + 0.5
        ys = np.arange(y0, y1) + 0.5
        gx, gy = np.meshgrid(xs, ys)
        den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if den == 0:
            continue
        w0 = ((b[1] - c[1]) * (gx - c[0]) + (c[0] - b[0]) * (gy - c[1])) / den
        w1 = ((c[1] - a[1]) * (gx - c[0]) + (a[0] - c[0]) * (gy - c[1])) / den
        w2 = 1.0 - w0 - w1
        eps = -1e-6
        m = (w0 >= eps) & (w1 >= eps) & (w2 >= eps)
        if not m.any():
            continue
        li = (gy[m] - 0.5).astype(np.int64) * W + (gx[m] - 0.5).astype(np.int64)
        if depth is not None:
            zd = w0[m] * depth[i0] + w1[m] * depth[i1] + w2[m] * depth[i2]
            keep = zd > zbuf[li]
            if not keep.any():
                continue
            li = li[keep]
            zd = zd[keep]
            zbuf[li] = zd
            w0m, w1m, w2m = w0[m][keep], w1[m][keep], w2[m][keep]
        else:
            w0m, w1m, w2m = w0[m], w1[m], w2[m]
        ids[li] = t
        bary[li, 0] = w0m
        bary[li, 1] = w1m
        bary[li, 2] = w2m
    return ids, bary


def interp(attr, tri, ids, bary):
    """Interpolate per-vertex attribute using the rasterizer output."""
    out = np.zeros((len(ids), attr.shape[1] if attr.ndim > 1 else 1), dtype=np.float64)
    m = ids >= 0
    ii = ids[m]
    v = attr[tri[ii]]                       # (n,3,d)
    w = bary[m]                             # (n,3)
    out[m] = np.einsum("nk,nkd->nd", w, v)
    if attr.ndim == 1:
        out = out[:, 0]
    return out, m


# ---------------------------------------------------------------- geometry
def closest_on_source(P, SV, ST):
    """Nearest point on the source triangle soup.

    Returns (dist, tri_idx, bary) - vectorised over P in chunks.
    """
    cen = SV[ST].mean(1)
    tree = cKDTree(cen)
    K = 48
    n = len(P)
    dist = np.full(n, np.inf)
    ti = np.zeros(n, dtype=np.int32)
    bc = np.zeros((n, 3))
    chunk = 20000
    for s in range(0, n, chunk):
        e = min(s + chunk, n)
        q = P[s:e]
        _, cand = tree.query(q, k=K)          # (m,K)
        cq = np.repeat(q[:, None, :], K, axis=1)       # (m,K,3)
        t = ST[cand]                                    # (m,K,3,3)
        v0 = SV[t[:, :, 0]]
        e1 = SV[t[:, :, 1]] - v0
        e2 = SV[t[:, :, 2]] - v0
        w = cq - v0
        d11 = (e1 * e1).sum(-1)
        d12 = (e1 * e2).sum(-1)
        d22 = (e2 * e2).sum(-1)
        d1 = (w * e1).sum(-1)
        d2 = (w * e2).sum(-1)
        den = d11 * d22 - d12 * d12
        den[den == 0] = 1e-12
        u = (d22 * d1 - d12 * d2) / den
        v = (d11 * d2 - d12 * d1) / den
        inside = (u >= 0) & (v >= 0) & ((u + v) <= 1)
        # clamp the barycentrics to the triangle for the outside case (edge projection)
        uu = np.clip(u, 0, 1)
        vv = np.clip(v, 0, 1)
        over = uu + vv > 1
        uu[over] = uu[over] / (uu[over] + vv[over])
        vv[over] = vv[over] / (uu[over] + vv[over] + 1e-12)
        qq = v0 + uu[..., None] * e1 + vv[..., None] * e2
        d = np.linalg.norm(qq - cq, axis=-1)
        j = np.argmin(d, axis=1)
        rows = np.arange(s, e)
        dist[rows] = d[rows - s, j]
        ti[rows] = cand[np.arange(e - s), j]
        bc[rows, 0] = 1.0 - uu[np.arange(e - s), j] - vv[np.arange(e - s), j]
        bc[rows, 1] = uu[np.arange(e - s), j]
        bc[rows, 2] = vv[np.arange(e - s), j]
    return dist, ti, bc


def bilinear(tex, uv):
    """Sample an HxWx3/4 float texture with uv in [0,1], v up (image row 0 = v1)."""
    H, W = tex.shape[:2]
    x = uv[:, 0] * W - 0.5
    y = (1.0 - uv[:, 1]) * H - 0.5
    x0 = np.clip(np.floor(x).astype(np.int64), 0, W - 1)
    y0 = np.clip(np.floor(y).astype(np.int64), 0, H - 1)
    x1 = np.clip(x0 + 1, 0, W - 1)
    y1 = np.clip(y0 + 1, 0, H - 1)
    fx = np.clip(x - x0, 0, 1)[:, None]
    fy = np.clip(y - y0, 0, 1)[:, None]
    c = tex.shape[2]
    out = np.zeros((len(uv), c), dtype=np.float64)
    for dx, dy, wgt in ((0, 0, (1 - fx) * (1 - fy)), (1, 0, fx * (1 - fy)),
                        (0, 1, (1 - fx) * fy), (1, 1, fx * fy)):
        xx = x1 if dx else x0
        yy = y1 if dy else y0
        out += tex[yy, xx] * wgt
    return out


# ---------------------------------------------------------------- main
def main():
    stock = np.load(p("out/scratch/fitbase/stock_skin.npz"), allow_pickle=True)
    T = stock["T"].astype(np.int64)
    UV = stock["UV"].astype(np.float64)
    fit = np.load(p("out/hc/fit2/fit.npz"))
    Vf = fit["V"].astype(np.float64)             # mm, fitted game head
    al = np.load(p("out/hc/fit2/align.npz"))
    s = float(al["s"]); R = al["R"].astype(np.float64); t = al["t"].astype(np.float64)

    stock_img = np.asarray(Image.open(p("out/hc/face/tex/stock_cf_face_00_t.png")).convert("RGBA"), dtype=np.float64) / 255.0
    if stock_img.shape[0] != TEX_H:
        stock_img = np.asarray(Image.fromarray((stock_img * 255).astype(np.uint8)).resize((TEX_W, TEX_H), Image.LANCZOS), dtype=np.float64) / 255.0
    src_img = np.asarray(Image.open(p("out/hc/src/tex/脸.png")).convert("RGBA"), dtype=np.float64) / 255.0

    from face_param_fit import load_source
    SV, ST, SUV, _mats = load_source()

    # 1) stock UV -> 3D on the fitted head
    ids, bary = rasterize(T, UV, TEX_W, TEX_H)
    covered = ids >= 0
    print("covered texels %d / %d (%.1f%%)" % (covered.sum(), TEX_W * TEX_H, 100.0 * covered.mean()))
    G, _ = interp(Vf, T, ids, bary)

    # 2) game 3D -> source surface -> source UV
    S = ((G - t) @ R) / s                      # src = (R^T (g - t)) / s
    dist, sti, sbc = closest_on_source(S[covered], SV, ST)
    suv = np.zeros((covered.sum(), 2))
    vt = ST[sti]
    suv = np.einsum("nk,nkd->nd", sbc, SUV[vt])
    # the source mesh only covers the face: texels above/below its y range can never hit
    Gy = G[covered][:, 1]
    face_band = (Gy >= SV[:, 1].min() - 6) & (Gy <= SV[:, 1].max() + 6)

    # 3) sample the source albedo
    col = bilinear(src_img, suv)

    # 4) composite with feathering; texels whose source distance is too large keep stock
    hit = dist <= DIST_LIMIT
    hit_img = np.zeros((TEX_H, TEX_W), dtype=bool)
    hit_img.ravel()[covered] = hit
    # fill pinholes: a covered texel that missed but sits within 6 px of a hit takes the colour
    # of the nearest hit texel (otherwise small occluded pockets punch white holes in the face)
    fill = np.zeros_like(hit_img)
    if hit_img.any():
        d2, ind = ndi.distance_transform_edt(~hit_img, return_indices=True)
        fill = (~hit_img) & (d2 <= 6.0)
        cov_img = np.zeros_like(hit_img)
        cov_img.ravel()[covered] = True
        fill &= cov_img
    else:
        ind = None

    col_img = np.zeros((TEX_H, TEX_W, 4))
    col_img.reshape(-1, 4)[covered] = col
    col_img[..., 3] = 1.0
    if ind is not None and fill.any():
        col_img[fill] = col_img[ind[0][fill], ind[1][fill]]

    alpha = ndi.gaussian_filter((hit_img | fill).astype(np.float64), FEATHER_SIGMA)
    alpha = np.clip(alpha, 0.0, 1.0)[..., None]
    out = col_img * alpha + stock_img * (1.0 - alpha)
    out[..., 3] = np.maximum(stock_img[..., 3], alpha[..., 0])

    os.makedirs(p("out/hc/fit2/tex"), exist_ok=True)
    Image.fromarray((np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8)).save(p("out/hc/fit2/tex/face_albedo.png"))

    stats = {
        "texels_total": int(TEX_W * TEX_H),
        "texels_covered": int(covered.sum()),
        "coverage_pct": round(100.0 * covered.mean(), 2),
        "hit": int(hit.sum()),
        "hit_pct_of_covered": round(100.0 * hit.mean(), 2),
        "fallback": int((~hit).sum()),
        "fallback_pct_of_covered": round(100.0 * (~hit).mean(), 2),
        "dist_mm_p50": round(float(np.percentile(dist, 50)), 2),
        "dist_mm_p95": round(float(np.percentile(dist, 95)), 2),
        "dist_mm_max": round(float(dist.max()), 2),
        "dist_limit_mm": DIST_LIMIT,
        "fitted_texels_filled": int(fill.sum()),
        # same figures restricted to the part of the head the source model actually covers
        "face_region_texels": int(face_band.sum()),
        "face_region_hit_pct": round(100.0 * hit[face_band].mean(), 2),
        "face_region_dist_p95_mm": round(float(np.percentile(dist[face_band], 95)), 2),
    }
    json.dump(stats, open(p("out/hc/fit2/tex/face_albedo_stats.json"), "w"), indent=1)
    print(json.dumps(stats, indent=1))

    # 5) preview: stock atlas | new atlas | front render of the fitted head
    PV = 512
    def thumb(img):
        return np.asarray(Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8)).resize((PV, PV), Image.LANCZOS)).astype(np.float64) / 255.0

    front = render_front(Vf, T, UV, out, PV)
    ref = render_front(SV, ST, SUV, src_img, PV)
    panels = [thumb(stock_img), thumb(out), front, ref]
    pv = np.ones((PV, PV * 4 + 36, 4))
    for i, pan in enumerate(panels):
        pv[:, i * (PV + 12):i * (PV + 12) + PV] = pan
    Image.fromarray((np.clip(pv, 0, 1) * 255).astype(np.uint8)).save(p("out/hc/fit2/tex/face_albedo_preview.png"))
    print("wrote face_albedo.png / face_albedo_preview.png")


def render_front(Vf, T, UV, tex, size):
    """Orthographic front view, camera on +Z looking at the face, with a real z-buffer."""
    x = Vf[:, 0]; y = Vf[:, 1]; z = Vf[:, 2]
    x0, x1 = x.min() - 5, x.max() + 5
    y0, y1 = y.min() - 5, y.max() + 5
    u = (x - x0) / (x1 - x0) * 0.98 + 0.01
    v = (y - y0) / (y1 - y0) * 0.98 + 0.01
    ids, bary = rasterize(T, np.stack([u, v], axis=1), size, size, depth=z)
    out = np.ones((size * size, 4))
    out[:, :3] = 0.85
    vis = np.where(ids >= 0)[0]
    vt = T[ids[vis]]
    uvs = np.einsum("nk,nkd->nd", bary[vis], UV[vt])
    out[vis, :] = bilinear(tex, uvs)
    return out.reshape(size, size, 4)


if __name__ == "__main__":
    main()