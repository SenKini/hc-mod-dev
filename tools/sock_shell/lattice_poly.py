# -*- coding: utf-8 -*-
"""L 脚菱格拟合 2：两族相位场二次多项式 φ_i(x,y) + coverage 颜色模型。输出 out/scratch/sock_foot/lattice_fit3.json。
"""
import os, json
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
OUT = os.path.join(REPO, 'out', 'scratch', 'sock_foot')
W, H = 2048, 1024


def basis(x, y):
    return np.stack([np.ones_like(x), x, y, x * x, x * y, y * y], 1)


def main():
    img = np.array(Image.open(os.path.join(REPO, 'out/scratch/sock_fresh/tex/mat_衣服.png')).convert('RGB')).astype(np.float64)
    src = np.load(os.path.join(REPO, 'out/scratch/orig_diff/sock/sock_src.npz'), allow_pickle=True)
    sf = np.load(os.path.join(REPO, 'out/scratch/sock_foot/src_flatfoot.npz'), allow_pickle=True)
    SP = sf['pos']; ST = np.asarray(sf['tri'], int).reshape(-1, 3)
    F1 = json.load(open(os.path.join(REPO, 'out/scratch/sock_foot/F1.json'), encoding='utf-8'))
    c = SP[ST].mean(1)
    footL = (np.sign(c[:, 0]) == -1) & (c[:, 1] < F1['ankle_y']['L'])
    im = Image.new('L', (W, H), 0); dr = ImageDraw.Draw(im)
    for t in ST[footL]:
        pts = [(float(src['uv'][i, 0]) * W, (1 - float(src['uv'][i, 1])) * H) for i in t]
        dr.polygon(pts, fill=255)
    mL = np.array(im) > 0
    mLe = ndi.binary_erosion(mL, iterations=3)
    lum = img @ np.array([0.299, 0.587, 0.114])
    dark = (lum < 75) & mLe
    yd, xd = np.where(dark)
    print('dark px', len(xd))
    lf = json.load(open(os.path.join(OUT, 'lattice_fit.json')))
    coefs = []
    for f in lf['fams']:
        th, p, cc = f['th'], f['p'], f['c']
        A0 = basis(xd, yd)
        c6 = np.linalg.lstsq(A0, (np.cos(th) * xd + np.sin(th) * yd - cc) / p, rcond=None)[0]
        coefs.append(c6)
    coefs = np.array(coefs)
    # 交替 assign & 拟合
    for it in range(15):
        f1 = basis(xd, yd) @ coefs[0]
        f2 = basis(xd, yd) @ coefs[1]
        r1 = np.abs(f1 - np.round(f1)); r2 = np.abs(f2 - np.round(f2))
        sel = r1 <= r2
        newc = []
        for i, s in ((0, sel), (1, ~sel)):
            xx, yy = xd[s], yd[s]
            f = basis(xx, yy) @ coefs[i]
            k = np.round(f)
            A = basis(xx, yy)
            c6 = np.linalg.lstsq(A, k + np.zeros(len(k)), rcond=None)[0]  # placeholder
            # 目标: A c ≈ k + (常数偏移自动); 实际用: minimize |A c − k|^2 → 允许整数解漂移? 相位由 round 固定
            # 更稳: 让 c 拟合 (k) — 但 k 由旧 c 决定; 线性化: 新目标 = f − (f−round(f)) = round(f)
            cc = np.linalg.lstsq(A, k, rcond=None)[0]
            newc.append(cc)
        coefs = np.array(newc)
        f1 = basis(xd, yd) @ coefs[0]; f2 = basis(xd, yd) @ coefs[1]
        r = np.minimum(np.abs(f1 - np.round(f1)), np.abs(f2 - np.round(f2)))
        # 换算 px distance
        g1 = np.hypot(coefs[0][1] + 2 * coefs[0][3] * xd + coefs[0][4] * yd, coefs[0][2] + coefs[0][4] * xd + 2 * coefs[0][5] * yd)
        g2 = np.hypot(coefs[1][1] + 2 * coefs[1][3] * xd + coefs[1][4] * yd, coefs[1][2] + coefs[1][4] * xd + 2 * coefs[1][5] * yd)
        rpx = np.minimum(np.abs(f1 - np.round(f1)) / g1, np.abs(f2 - np.round(f2)) / g2)
        print('it%d resid p50 %.3f p90 %.3f mean|g| %.4f %.4f' % (it, np.median(rpx), np.percentile(rpx, 90), g1.mean(), g2.mean()))
    # 输出对比 swatch: 用模型重绘整个 old island & 与真实比对
    YY, XX = np.mgrid[0:H, 0:W]
    A = basis(XX.ravel().astype(float), YY.ravel().astype(float))
    F1f = (A @ coefs[0]).reshape(H, W); F2f = (A @ coefs[1]).reshape(H, W)
    G1x = (coefs[0][1] + 2 * coefs[0][3] * XX + coefs[0][4] * YY); G1y = (coefs[0][2] + coefs[0][4] * XX + 2 * coefs[0][5] * YY)
    G2x = (coefs[1][1] + 2 * coefs[1][3] * XX + coefs[1][4] * YY); G2y = (coefs[1][2] + coefs[1][4] * XX + 2 * coefs[1][5] * YY)
    R1 = np.abs(F1f - np.round(F1f)) / np.hypot(G1x, G1y)
    R2 = np.abs(F2f - np.round(F2f)) / np.hypot(G2x, G2y)
    Rm = np.minimum(R1, R2)
    print('model profile on old island:')
    prof = {}
    for k in np.arange(0, 3.01, 0.25):
        s = mLe & (Rm >= k) & (Rm < k + 0.25)
        if s.any():
            prof[round(float(k), 2)] = (int(s.sum()), img[s].mean(0))
            print('  r %.2f n=%5d rgb %s' % (k, int(s.sum()), img[s].mean(0).round(1).tolist()))
    # 由剖面拟合 coeff=coverage 模型: 
    base = img[mLe & (Rm > 2.2)].mean(0)
    print('base', base.round(2).tolist())
    # 最小 rgb 中心: r<0.15
    core = img[mLe & (Rm < 0.15)].mean(0)
    print('core', core.round(2).tolist())
    # coverage per r: (base - rgb)/(base-core)
    ks = sorted(prof)
    cov = []
    for k in ks:
        n, rgb = prof[k]
        cov.append(((k + 0.125), float(((base - rgb) / (base - core)).mean())))
    print('cov(r):', [(round(a, 2), round(b, 3)) for a, b in cov])
    json.dump(dict(coefs=coefs.tolist(), base=base.tolist(), core=core.tolist(),
                   cov_r=[a for a, b in cov], cov_v=[b for a, b in cov]), open(os.path.join(OUT, 'lattice_fit3.json'), 'w'), indent=1)
    # 重绘 swatch 直观对比
    # 线性插值 cov(r) → color = base*(1−c)+core*c, c=max(cov(R1),cov(R2))
    rr = np.array([a for a, b in cov]); cc = np.array([b for a, b in cov])
    C1 = np.interp(R1, rr, cc, left=cc[0], right=0); C2 = np.interp(R2, rr, cc, left=cc[0], right=0)
    C = np.maximum(C1, C2)
    paint = base[None, None, :] * (1 - C[..., None]) + core[None, None, :] * C[..., None]
    out = img.copy(); out[mL] = paint[mL]
    Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)[780:960, 430:710]).resize((560, 360), Image.NEAREST).save(os.path.join(OUT, 'lattice_model_swatch.png'))


if __name__ == '__main__':
    main()
