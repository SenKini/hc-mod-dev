# -*- coding: utf-8 -*-
"""新图集：L 新岛按「物理弧长 (a,b) mm × 环上源刻度」重绘菱格（与踝上源菱格同物理尺寸、环处相位连续）；
R 新岛填源深色纯色；岛边 4px padding + 0.6px 软化。输入 FINAL5.npz + lattice_fit3.json，输出 tex_new.png。
"""
import os, sys, json
import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
OUT = os.path.join(REPO, 'out', 'scratch', 'sock_foot')
W, H = 2048, 1024
PAD = 4
D_B = float(os.environ.get('D_B', 1.20))   # px/mm 沿 b（匹配踝环上方源腿 |∇v| 刻度）


def load_final():
    F = np.load(os.path.join(OUT, 'FINAL5.npz'))
    return F['pos'], F['tri'], F['uv'], F['is_new_v']


def shell_fields(P, T, UV):
    """对一个壳子网格求 a(绕环弧长 mm), b(离环弧长 mm) 物理坐标。返回 (P4, T4, X, Y, a, b, ringv)。"""
    vs = np.unique(T)
    lm = -np.ones(len(P), int); lm[vs] = np.arange(len(vs))
    P4 = P[vs]; T4 = lm[T]; X = UV[vs, 0] * W; Y = (1.0 - UV[vs, 1]) * H
    nv = len(P4)
    tri_gx = np.full(len(T4), np.nan); tri_gy = np.full(len(T4), np.nan)
    for k, tt in enumerate(T4):
        pp = P4[tt]
        e1 = pp[1] - pp[0]; e2 = pp[2] - pp[0]
        Mx = np.array([[e1 @ e1, e1 @ e2], [e1 @ e2, e2 @ e2]])
        if np.linalg.norm(np.cross(e1, e2)) < 1e-12:
            continue
        dX = np.array([X[tt[1]] - X[tt[0]], X[tt[2]] - X[tt[0]]])
        dY = np.array([Y[tt[1]] - Y[tt[0]], Y[tt[2]] - Y[tt[0]]])
        cx = np.linalg.solve(Mx, dX); cy = np.linalg.solve(Mx, dY)
        gX = np.linalg.norm(cx[0] * e1 + cx[1] * e2) / 1e3  # px/mm
        gY = np.linalg.norm(cy[0] * e1 + cy[1] * e2) / 1e3
        if gX < 0.05 or gY < 0.05:
            continue
        tri_gx[k] = 1.0 / gX  # mm/px along u
        tri_gy[k] = 1.0 / gY  # mm/px along v
    gx_v = np.zeros(nv); gy_v = np.zeros(nv); cnt = np.zeros(nv)
    for k, tt in enumerate(T4):
        if np.isfinite(tri_gx[k]):
            for i in tt:
                gx_v[i] += tri_gx[k]; gy_v[i] += tri_gy[k]; cnt[i] += 1
    gx_v /= np.maximum(cnt, 1); gy_v /= np.maximum(cnt, 1)
    clip = float(os.environ.get('G_CLIP', '2.0'))
    gx_v = np.clip(gx_v, 0.5, clip)
    gy_v = np.clip(gy_v, 0.5, clip)
    ed = {}
    for tt in T4:
        for i in range(3):
            a_, b_ = int(tt[i]), int(tt[(i + 1) % 3])
            ed.setdefault((min(a_, b_), max(a_, b_)), 0)
    edges = np.array(list(ed.keys()))
    e_gx = 0.5 * (gx_v[edges[:, 0]] + gx_v[edges[:, 1]])
    e_gy = 0.5 * (gy_v[edges[:, 0]] + gy_v[edges[:, 1]])
    e_w = np.linalg.norm(P4[edges[:, 1]] - P4[edges[:, 0]], axis=1)
    e_w = np.maximum(e_w, 1e-6)
    Y0 = float(Y.min())

    def ls_solve(rhs, fixed):
        free = np.ones(nv, bool)
        for k in fixed:
            free[k] = False
        fid = -np.ones(nv, int); fid[free] = np.arange(int(free.sum()))
        nf = int(free.sum())
        rows, cols, vals, b = [], [], [], []
        r = 0
        for (i, j), rv in zip(edges, rhs):
            ci = fid[i]; cj = fid[j]
            w = e_w[r]
            if ci >= 0:
                rows.append(r); cols.append(ci); vals.append(w)
            if cj >= 0:
                rows.append(r); cols.append(cj); vals.append(-w)
            b.append(rv * w); r += 1
        A = sp.csr_matrix((vals, (rows, cols)), shape=(r, nf))
        N = (A.T @ A).tocsc(); rhs2 = A.T @ np.array(b)
        x = spla.spsolve(N, rhs2)
        out = np.zeros(nv)
        for k, v in fixed.items():
            out[k] = v
        out[free] = x
        return out

    ringv = np.where(Y < Y0 + 0.5)[0]
    b = ls_solve(-e_gy * (Y[edges[:, 1]] - Y[edges[:, 0]]), {int(k): 0.0 for k in ringv})
    anchor = int(ringv[np.argmin(X[ringv])])
    a = ls_solve(-e_gx * (X[edges[:, 1]] - X[edges[:, 0]]), {anchor: 0.0})
    return P4, T4, X, Y, a, b, ringv


def basis(x, y):
    return np.stack([np.ones_like(x), x, y, x * x, x * y, y * y], 1)


def paint_pattern(out8, px, aa, bb, fit, y_ref, x0, D_a, D_b, use_px=False):
    coefs = np.array(fit['coefs']); base = np.array(fit['base']); core = np.array(fit['core'])
    rr = np.array(fit['cov_r']); ccv = np.array(fit['cov_v'])
    if use_px:
        Xv = px[:, 0].astype(np.float64)
    else:
        Xvb = x0 + D_a * aa
        Lh = float(os.environ.get('HYB_L', '50.0'))
        if Lh > 0:
            t = np.clip(bb / Lh, 0.0, 1.0)
            w = t * t * (3 - 2 * t)
            Xv = px[:, 0].astype(np.float64) + w * (Xvb - px[:, 0].astype(np.float64))
        else:
            Xv = Xvb
    Yv = y_ref + D_b * bb
    c0 = coefs[0]; c1 = coefs[1]
    F1 = basis(Xv, np.full_like(Xv, y_ref)) @ c0
    F2 = basis(Xv, np.full_like(Xv, y_ref)) @ c1
    g1x = c0[1] + 2 * c0[3] * Xv + c0[4] * y_ref
    g1y = c0[2] + c0[4] * Xv + 2 * c0[5] * y_ref
    g2x = c1[1] + 2 * c1[3] * Xv + c1[4] * y_ref
    g2y = c1[2] + c1[4] * Xv + 2 * c1[5] * y_ref
    dy = Yv - y_ref
    F1 = F1 + g1y * dy; F2 = F2 + g2y * dy
    R1 = np.abs(F1 - np.round(F1)) / np.maximum(np.hypot(g1x, g1y), 1e-6)
    R2 = np.abs(F2 - np.round(F2)) / np.maximum(np.hypot(g2x, g2y), 1e-6)
    C1 = np.interp(R1, rr, ccv, left=ccv[0], right=0.0)
    C2 = np.interp(R2, rr, ccv, left=ccv[0], right=0.0)
    C = np.maximum(C1, C2)
    col = base[None, :] * (1 - C[:, None]) + core[None, :] * C[:, None]
    out8[px[:, 1].astype(int), px[:, 0].astype(int)] = np.clip(np.round(col), 0, 255).astype(np.uint8)


def main():
    src_img = np.array(Image.open(os.path.join(REPO, 'out/scratch/sock_fresh/tex/mat_衣服.png')).convert('RGB')).astype(np.float64)
    img = src_img.copy()
    P, T, UV, NEW = load_final()
    c3 = P[T].mean(1)
    tn = NEW[T].all(1)
    fit = json.load(open(os.path.join(OUT, 'lattice_fit3.json')))
    # ---- R: 源旧脚岛纯色
    sf = np.load(os.path.join(REPO, 'out/scratch/sock_foot/src_flatfoot.npz'), allow_pickle=True)
    src = np.load(os.path.join(REPO, 'out/scratch/orig_diff/sock/sock_src.npz'), allow_pickle=True)
    SP = sf['pos']; SF = np.asarray(sf['tri'], int).reshape(-1, 3)
    cc = SP[SF].mean(1)
    F1j = json.load(open(os.path.join(REPO, 'out/scratch/sock_foot/F1.json'), encoding='utf-8'))
    footR = (np.sign(cc[:, 0]) == 1) & (cc[:, 1] < F1j['ankle_y']['R'])
    im = Image.new('L', (W, H), 0); dr = ImageDraw.Draw(im)
    for t in SF[footR]:
        dr.polygon([(float(src['uv'][i, 0]) * W, (1 - float(src['uv'][i, 1])) * H) for i in t], fill=255)
    mR = np.array(im) > 0
    rcol = np.median(src_img[ndi.binary_erosion(mR, iterations=2)], 0)
    print('R color', rcol.round(1).tolist())
    upx = UV * [W, H]

    def raster_mask(tris):
        im = Image.new('L', (W, H), 0); dr = ImageDraw.Draw(im)
        for t in tris:
            dr.polygon([(float(upx[i, 0]), H - float(upx[i, 1])) for i in t], fill=255)
        return np.array(im) > 0
    tL = raster_mask(T[tn & (c3[:, 0] < 0)]); tR = raster_mask(T[tn & (c3[:, 0] > 0)])
    print('target L px %d  R px %d' % (int(tL.sum()), int(tR.sum())))
    img[ndi.binary_dilation(tR, iterations=PAD)] = rcol
    # ---- L: 物理坐标重绘
    sel = tn & (c3[:, 0] < 0)
    P4, T4, X, Y, a, b, ringv = shell_fields(P, T[sel], UV)
    ring = ringv
    print('L shell: %dv %dt  ring %d  a[%.1f..%.1f]mm  b[%.1f..%.1f]mm' % (len(P4), len(T4), len(ring), a.min(), a.max(), b.min(), b.max()))
    D_a = float(os.environ.get('D_A', 1.20))   # px/mm 沿 a（默认与 D_B 同 → 20.4mm 方格 ≈ 源脚 20.6mm）
    x0 = float(X[ring].min()); y_ref = float(Y[ring].max())
    print('D_a %.3f px/mm  D_b %.3f px/mm  x0 %.1f  y_ref %.1f' % (D_a, D_B, x0, y_ref))
    fill = ndi.binary_dilation(tL, iterations=PAD)
    painted = np.zeros((H, W), bool)
    for tt in T4:
        q = np.c_[X[tt], Y[tt]]
        x0i = int(np.floor(q[:, 0].min())); x1i = int(np.ceil(q[:, 0].max()))
        y0i = int(np.floor(q[:, 1].min())); y1i = int(np.ceil(q[:, 1].max()))
        gx, gy = np.meshgrid(np.arange(x0i, x1i + 1), np.arange(y0i, y1i + 1))
        gx = gx.ravel(); gy = gy.ravel()
        d = (q[1, 1] - q[2, 1]) * (q[0, 0] - q[2, 0]) + (q[2, 0] - q[1, 0]) * (q[0, 1] - q[2, 1])
        if abs(d) < 1e-9:
            continue
        w0 = ((q[1, 1] - q[2, 1]) * (gx - q[2, 0]) + (q[2, 0] - q[1, 0]) * (gy - q[2, 1])) / d
        w1 = ((q[2, 1] - q[0, 1]) * (gx - q[2, 0]) + (q[0, 0] - q[2, 0]) * (gy - q[2, 1])) / d
        w2 = 1 - w0 - w1
        ok = (w0 >= -0.002) & (w1 >= -0.002) & (w2 >= -0.002)
        if not ok.any():
            continue
        gi = gx[ok].astype(int); gj = gy[ok].astype(int)
        inb = (gi >= 0) & (gi < W) & (gj >= 0) & (gj < H)
        if not inb.any():
            continue
        gi = gi[inb]; gj = gj[inb]
        W0 = w0[ok][inb]; W1 = w1[ok][inb]; W2 = w2[ok][inb]
        aa = W0 * a[tt[0]] + W1 * a[tt[1]] + W2 * a[tt[2]]
        bb = W0 * b[tt[0]] + W1 * b[tt[1]] + W2 * b[tt[2]]
        paint_pattern(img, np.c_[gi, gj], aa, bb, fit, y_ref, x0, D_a, D_B,
                      use_px=bool(os.environ.get('PAINT_PX')))
        painted[gj, gi] = True
    # 岛边缘向外 padding：最近像素色渡让 4px（防 bilinear 采样渗到背景）
    padm = ndi.binary_dilation(painted, iterations=PAD) & ~painted
    idx = ndi.distance_transform_edt(~painted, return_indices=True)[1]
    img[padm] = img[idx[0][padm], idx[1][padm]]
    out8 = np.clip(np.round(img), 0, 255).astype(np.uint8)
    # 菱格线抗锯齿：岛内做 0.6px 高斯软化（底色均一，不影响底色）
    from scipy.ndimage import gaussian_filter
    soft = np.stack([gaussian_filter(out8[:, :, c].astype(np.float64), 0.6) for c in range(3)], -1)
    m = (painted | padm) | ndi.binary_dilation(tR, iterations=PAD)
    out8 = out8.copy()
    out8[m] = np.clip(np.round(soft[m]), 0, 255).astype(np.uint8)
    Image.fromarray(out8).save(os.path.join(OUT, 'tex_new.png'))
    Image.fromarray(out8[780:1024, 390:760]).resize((740, 488), Image.NEAREST).save(os.path.join(OUT, 'tex_new_Lzone.png'))
    Image.fromarray(out8[560:830, 20:300]).resize((560, 540), Image.NEAREST).save(os.path.join(OUT, 'tex_new_Rzone.png'))
    print('saved tex_new.png; changed px %d' % int((np.abs(out8.astype(int) - src_img.astype(int)).max(2) > 0).sum()))


if __name__ == '__main__':
    main()
