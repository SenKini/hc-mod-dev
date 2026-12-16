# -*- coding: utf-8 -*-
"""FINAL5.npz 门禁统计：几何 / UV / 分组 / 权重覆盖。
"""
import os, sys, json
from collections import defaultdict
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
OUT = os.path.join(REPO, 'out/scratch/sock_foot')

BODY_NPZ = os.path.join(REPO, 'work/verify/body.npz')


def main():
    F = np.load(os.path.join(OUT, 'FINAL5.npz'))
    P = F['pos']; T = F['tri']; UV = F['uv']; FN = F['is_new_v']
    nv = len(P)
    print('FINAL: %dv %dt  newv %d' % (nv, len(T), int(FN.sum())))
    # 分组
    allnew = FN[T].all(1); allold = (~FN[T]).all(1); mixed = ~(allnew | allold)
    print('tris upper %d  shell(new) %d  band(mixed) %d' % (allold.sum(), allnew.sum(), mixed.sum()))
    nL = ((P[:, 0] < 0) & FN).sum(); nR = ((P[:, 0] > 0) & FN).sum()
    print('new verts L %d R %d' % (nL, nR))
    # edges
    E = defaultdict(int)
    for t in T:
        for i in range(3):
            a, b = int(t[i]), int(t[(i + 1) % 3])
            E[(min(a, b), max(a, b))] += 1
    el = np.array([np.linalg.norm(P[a] - P[b]) for a, b in E])
    print('edges %d: min %.4fmm p0.5 %.3f p05 %.2f p50 %.2f; <0.05mm %d, <0.5mm %d' % (
        len(E), el.min() * 1000, np.percentile(el, 0.5) * 1000, np.percentile(el, 5) * 1000, np.percentile(el, 50) * 1000,
        int((el < 0.05e-3).sum()), int((el < 0.5e-3).sum())))
    bed = [k for k, v in E.items() if v == 1]
    nonman = [k for k, v in E.items() if v > 2]
    print('boundary edges %d  nonmanifold(>2) %d' % (len(bed), len(nonman)))
    bset = set()
    for a, b in bed:
        bset.add(a); bset.add(b)
    print('boundary verts: upper %d new %d' % (sum(1 for v in bset if not FN[v]), sum(1 for v in bset if FN[v])))
    # ---- sd vs body
    from mw.core import mesh as hm
    b = np.load(BODY_NPZ, allow_pickle=True)
    BP = b['positions'] if 'positions' in b else b['pos']
    BT = (b['triangles'] if 'triangles' in b else b['tri']).reshape(-1, 3)
    sq = hm.SurfaceQuery(BP, BT)
    sdraw = sq.signed(P[FN])
    sd = sdraw[0] if isinstance(sdraw, tuple) else sdraw
    print('new shell sd: min %.3f p05 %.3f p50 %.3f p95 %.3f max %.3f mm' % (
        sd.min() * 1000, *np.percentile(sd, [5, 50, 95]) * 1000, sd.max() * 1000))
    sdAraw = sq.signed(P[~FN])
    sdA = sdAraw[0] if isinstance(sdAraw, tuple) else sdAraw
    print('upper sd: min %.3f p05 %.3f p50 %.3f' % (sdA.min() * 1000, np.percentile(sdA, 5) * 1000, np.percentile(sdA, 50) * 1000))
    # ---- UV per group
    up = UV * [2048, 1024]
    a3 = 0.5 * np.linalg.norm(np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]]), axis=1) * 1e6
    cr = (up[T[:, 1], 0] - up[T[:, 0], 0]) * (up[T[:, 2], 1] - up[T[:, 0], 1]) - (up[T[:, 2], 0] - up[T[:, 0], 0]) * (up[T[:, 1], 1] - up[T[:, 0], 1])
    dens = np.sqrt(0.5 * np.abs(cr) / np.maximum(a3, 1e-9))
    for name, m in (('upper', allold), ('shell', allnew), ('band', mixed)):
        print('%-6s n=%4d 3d=%8.0fmm2 uv=%7.0fpx2 density p05 %.2f p50 %.2f p95 %.2f  neg %d  uvarea<1px %d' % (
            name, int(m.sum()), a3[m].sum(), 0.5 * np.abs(cr[m]).sum(),
            *np.percentile(dens[m], [5, 50, 95]), int((cr[m] < 0).sum()), int((np.abs(cr[m]) * 0.5 < 1).sum())))
    # 完整 check: uv 三角形 bbox / 越界
    print('uv bbox u[%.4f..%.4f] v[%.4f..%.4f]' % (UV[:, 0].min(), UV[:, 0].max(), UV[:, 1].min(), UV[:, 1].max()))
    off = (UV < 0).any(1) | (UV > 1).any(1)
    print('uv out-of-range verts', int(off.sum()))
    # 每条 shell 边与面的 flips: per-side sign consistency
    for side, m in (('L', (P[T].mean(1)[:, 0] < 0)), ('R', (P[T].mean(1)[:, 0] > 0))):
        sh = allnew & m
        print('%s shell neg %d/%d' % (side, int((cr[sh] < 0).sum()), int(sh.sum())))
    # degenerate uv-area (zero) in band
    z = mixed & (np.abs(cr) * 0.5 < 0.5)
    print('band zero-uv-area tris (<0.5px2):', int(z.sum()))


if __name__ == '__main__':
    main()
