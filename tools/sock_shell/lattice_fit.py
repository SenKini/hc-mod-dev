# -*- coding: utf-8 -*-
"""L 脚菱格拟合 1：两族线 (θ,p,c) 精修（交替分配）+ 线宽/底色剖面。输出 out/scratch/sock_foot/lattice_fit.json。
"""
import os, json
import numpy as np
from PIL import Image, ImageDraw
from scipy.optimize import least_squares

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
OUT = os.path.join(REPO, 'out', 'scratch', 'sock_foot')
W, H = 2048, 1024


def fam_geom(px, th, p, c):
    a, b = np.cos(th), np.sin(th)
    d = a * px[0] + b * px[1] - c
    k = np.round(d / p)
    return np.abs(d - k * p), a * px[0] + b * px[1] - k * p * 0  # distance


def main():
    img = np.array(Image.open(os.path.join(REPO, 'out/scratch/sock_fresh/tex/mat_衣服.png')).convert('RGB')).astype(np.float32)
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
    ys, xs = np.where(mL)
    X = xs.astype(float); Y = ys.astype(float)
    lum = img @ np.array([0.299, 0.587, 0.114], np.float32)
    dark = (lum < 60) & mL
    Xd = np.where(dark)[1].astype(float); Yd = np.where(dark)[0].astype(float)
    print('dark px', len(Xd))

    def dists(par, XX, YY):
        thA, pA, cA, thB, pB, cB = par
        rA = np.abs((np.cos(thA) * XX + np.sin(thA) * YY - cA + 0.5 * pA) % pA - 0.5 * pA)
        rB = np.abs((np.cos(thB) * XX + np.sin(thB) * YY - cB + 0.5 * pB) % pB - 0.5 * pB)
        return rA, rB

    # init: FFT k=(9,-5),(9,5) on 256 window: g=(k/256) cycles/px → p=1/|g|
    par = np.array([
        np.arctan2(-5 / 256.0, 9 / 256.0), 256 / np.hypot(9, 5), 0.0,
        np.arctan2(5 / 256.0, 9 / 256.0), 256 / np.hypot(9, 5), 0.0,
    ])
    # 相位 init: histogram
    for i in range(2):
        th, p = par[3 * i], par[3 * i + 1]
        t = np.cos(th) * Xd + np.sin(th) * Yd
        fr = (t % p) / p
        hist, ed = np.histogram(fr, bins=80, range=(0, 1))
        hs = np.convolve(np.r_[hist[-2:], hist, hist[:2]], np.ones(3) / 3, 'valid')
        j = int(np.argmax(hs))
        par[3 * i + 2] = 0.5 * (ed[j] + ed[j + 1]) * p
        print('init fam%d θ%.2f° p%.2f c%.2f' % (i, np.degrees(th), p, par[3 * i + 2]))
    for it in range(30):
        rA, rB = dists(par, Xd, Yd)
        selA = rA <= rB
        newpar = par.copy()
        for i, sel in ((0, selA), (1, ~selA)):
            xx, yy = Xd[sel], Yd[sel]
            def resid(v):
                th, p, c = v
                return (np.cos(th) * xx + np.sin(th) * yy - c + 0.5 * p) % p - 0.5 * p
            th0, p0, c0 = par[3 * i], par[3 * i + 1], par[3 * i + 2]
            r = least_squares(resid, [th0, p0, c0], loss='soft_l1', f_scale=0.6,
                              bounds=([th0 - 0.12, p0 * 0.9, -1e6], [th0 + 0.12, p0 * 1.1, 1e6]))
            newpar[3 * i:3 * i + 3] = r.x
        ch = np.abs(newpar - par).max()
        par = newpar
        if it % 5 == 0 or ch < 1e-7:
            rA, rB = dists(par, Xd, Yd)
            rr = np.minimum(rA, rB)
            print('it%d loss %.4f p50 %.3f p90 %.3f ch %.2e' % (it, float(np.mean(np.minimum(rr, 2) ** 2)), np.median(rr), np.percentile(rr, 90), ch))
        if ch < 1e-7:
            break
    for i in range(2):
        th, p, cc = par[3 * i:3 * i + 3]
        print('fam%d: θ %.3f°  p %.4f px  c %.4f  (normal (%.5f,%.5f))' % (i, np.degrees(th), p, cc, np.cos(th), np.sin(th)))
    # 剖面/颜色 with global grid
    YY, XX = np.mgrid[0:H, 0:W]
    rA, rB = dists(par, XX, YY)
    rimg = np.minimum(rA, rB)
    print('profile:')
    for k in np.arange(0, 4.01, 0.5):
        sel = mL & (rimg >= k) & (rimg < k + 0.5)
        if sel.any():
            print('  r %.1f n=%5d rgb %s' % (k, int(sel.sum()), img[sel].mean(0).round(1).tolist()))
    lsel = mL & (rimg < 0.4); bsel = mL & (rimg > 1.8)
    print('line color', img[lsel].mean(0).round(1).tolist(), 'n', int(lsel.sum()))
    print('base color', img[bsel].mean(0).round(1).tolist(), 'std', img[bsel].std(0).round(2).tolist(), 'n', int(bsel.sum()))
    by, bx = np.where(bsel)
    A = np.c_[np.ones(len(bx)), bx, by, bx * by, bx * bx, by * by]
    for ch in range(3):
        coef, *_ = np.linalg.lstsq(A, img[by, bx, ch], rcond=None)
        pred = A @ coef
        print('ch%d base std %.2f → poly resid %.2f' % (ch, img[by, bx, ch].std(), (img[by, bx, ch] - pred).std()))
    # 线宽模型: lum 剖面 vs r → 估 coverage: (base−img)/(base−line)
    json.dump(dict(fams=[dict(th=float(par[3 * i]), p=float(par[3 * i + 1]), c=float(par[3 * i + 2])) for i in range(2)],
                   line=img[lsel].mean(0).tolist(), base=img[bsel].mean(0).tolist()), open(os.path.join(OUT, 'lattice_fit.json'), 'w'), indent=1)


if __name__ == '__main__':
    main()
