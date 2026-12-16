# -*- coding: utf-8 -*-
"""FINAL 边界自检：自由边环（开边界）清单 + 出图。
"""
import os, sys, json
from collections import defaultdict
import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
OUT = os.path.join(REPO, 'out/scratch/sock_foot')
sys.path.insert(0, os.path.join(HERE, '..'))
import tex_render as tr  # noqa: E402

F = np.load(os.path.join(OUT, 'FINAL5.npz'))
P = F['pos']; T = F['tri']; UV = F['uv']; new = F['is_new_v']
e = defaultdict(int)
for t in T:
    for i in range(3):
        a, b = int(t[i]), int(t[(i + 1) % 3])
        e[(min(a, b), max(a, b))] += 1
bnd = [k for k, v in e.items() if v == 1]
nm = [k for k, v in e.items() if v > 2]
print('boundary edges', len(bnd), 'nonmanifold>2', len(nm))
grp = defaultdict(int)
for a, b in bnd:
    isn = bool(new[a] or new[b])
    cen = 0.5 * (P[a] + P[b])
    side = 'L' if cen[0] < 0 else 'R'
    # 环形? y 高 & near ring y
    key = ('new' if isn else 'upper') + side
    grp[key] += 1
print(dict(grp))
# 新顶点侧边界边的 3D 分布
nb = [(a, b) for a, b in bnd if new[a] or new[b]]
c = np.array([0.5 * (P[a] + P[b]) for a, b in nb])
print('new-bound bbox', c.min(0).round(3), c.max(0).round(3))
# 直方图 y/z
for side, sgn in (('L', -1), ('R', 1)):
    m = np.sign(c[:, 0]) == sgn
    cc = c[m]
    print(side, 'n', int(m.sum()), 'y[%.3f..%.3f] z[%.3f..%.3f] x[%.3f..%.3f]' % (cc[:, 1].min(), cc[:, 1].max(), cc[:, 2].min(), cc[:, 2].max(), cc[:, 0].min(), cc[:, 0].max()))
    # 按 y 分箱看 x/z 分布: 哪些是 slit
    hi = cc[:, 1] > 0.118
    print('   y>0.118 (ring/band 区) n=%d' % int(hi.sum()))
# 渲染: 把边界边画成红管? 简单: 渲染几何 + 2D 投影叠加
for name, eye, tgt, fov in (('L', (-0.42, 0.14, 0.22), (-0.09, 0.07, 0.02), 26.0), ('R', (0.42, 0.14, 0.22), (0.09, 0.07, 0.02), 26.0)):
    img = tr.render([(P, T, None, np.array([190.0, 190, 190]), None)], np.asarray(eye), np.asarray(tgt), fov, 1000, 1000)
    # 手动投影边界边
    view, ee = tr.hm.look_at(np.asarray(eye, float), np.asarray(tgt, float))
    f = 0.5 * 1000 / np.tan(np.radians(fov) * 0.5)
    cam = (P - ee) @ view.T
    z = -cam[:, 2]
    xs = 500 + f * cam[:, 0] / np.maximum(z, 1e-6)
    ys = 500 - f * cam[:, 1] / np.maximum(z, 1e-6)
    from PIL import ImageDraw
    im = Image.fromarray(img); dr = ImageDraw.Draw(im)
    for a, b in nb:
        if (P[a, 0] < 0) != (name == 'L'):
            continue
        if z[a] > 0 and z[b] > 0:
            dr.line([(xs[a], ys[a]), (xs[b], ys[b])], fill=(255, 0, 0), width=2)
    im.save(os.path.join(OUT, 'BND_%s.png' % name))
    print('saved BND', name)
