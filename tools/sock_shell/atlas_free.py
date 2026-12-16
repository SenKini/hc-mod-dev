# -*- coding: utf-8 -*-
"""图集空闲矩形：所有 UV 三角占位掩码 + 最大空矩形（看新岛能否放大）。

用法：python tools/sock_shell/atlas_free.py
输出最小占用图 out/scratch/sock_foot/atlas_occ.png。
"""
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
OUT = os.path.join(REPO, 'out', 'scratch', 'sock_foot')
W, H = 2048, 1024


def main():
    F = np.load(os.path.join(OUT, 'FINAL5.npz'))
    UV = F['uv']; T = F['tri']; NEW = F['is_new_v']
    im = Image.new('L', (W, H), 0); dr = ImageDraw.Draw(im)
    for t in T:
        dr.polygon([(float(UV[i, 0]) * W, (1 - float(UV[i, 1])) * H) for i in t], fill=255)
    occ = np.array(im) > 0
    print('occupied px %d (%.1f%%)' % (int(occ.sum()), occ.mean() * 100))
    tn = NEW[T].all(1)
    for side, sgn in (('L', -1), ('R', 1)):
        c3 = F['pos'][T].mean(1)
        m = tn & (np.sign(c3[:, 0]) == sgn)
        vv = np.unique(T[m])
        x = UV[vv, 0] * W; y = (1 - UV[vv, 1]) * H
        print('%s new island: x[%.0f..%.0f] y[%.0f..%.0f] -> %dx%d' % (
            side, x.min(), x.max(), y.min(), y.max(), x.max() - x.min(), y.max() - y.min()))
    free = ~occ
    best = []
    heights = np.zeros(W, int)
    for r in range(H):
        heights = np.where(free[r], heights + 1, 0)
        st = []
        for c in range(W + 1):
            h = heights[c] if c < W else 0
            start = c
            while st and st[-1][1] >= h:
                idx, hh = st.pop()
                wd = c - idx
                area = wd * hh
                if area >= 60000:
                    best.append((area, idx, r - hh + 1, wd, hh))
                start = idx
            st.append((start, h))
    best.sort(reverse=True)
    seen = []
    for a, x, y, w, h in best:
        if any(abs(x - x2) < 20 and abs(y - y2) < 20 and abs(w - w2) < 20 and abs(h - h2) < 20
               for _, x2, y2, w2, h2 in seen):
            continue
        seen.append((a, x, y, w, h))
        if len(seen) >= 12:
            break
    for a, x, y, w, h in seen:
        print('free rect: area %d  x %d..%d  y %d..%d  (%dx%d)' % (a, x, x + w, y, y + h, w, h))
    Image.fromarray((occ * 255).astype(np.uint8)).save(os.path.join(OUT, 'atlas_occ.png'))


if __name__ == '__main__':
    main()
