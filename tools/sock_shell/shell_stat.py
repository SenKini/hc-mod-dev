# -*- coding: utf-8 -*-
"""FINAL5 新壳 UV 统计：纹素密度 / 各向异性（按 3D 高度带 + 按 v 带）、退化三角。
"""
import os, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
W, H = 2048, 1024


def main(path=None):
    p = path or os.path.join(REPO, 'out/scratch/sock_foot/FINAL5.npz')
    F = np.load(p)
    P = F['pos']; T = F['tri']; UV = F['uv']; NEW = F['is_new_v']
    tn = NEW[T].all(1)
    c3 = P[T].mean(1)
    for nm, sel in (('L', tn & (c3[:, 0] < 0)), ('R', tn & (c3[:, 0] > 0))):
        t = T[sel]; c = c3[sel]
        S = []; an = []; dens = []; ymid = []
        for tt in t:
            pp = P[tt]; q = UV[tt] * [W, H]
            e1 = pp[1] - pp[0]; e2 = pp[2] - pp[0]
            L = np.linalg.norm(e1)
            n = np.cross(e1, e2); a = np.linalg.norm(n)
            if L < 1e-9 or a < 1e-14:
                continue
            n /= a; xh = e1 / L; yh = np.cross(n, xh)
            Pl = np.array([[L, 0.0], [e2 @ xh, e2 @ yh]]) * 1e3
            D = np.array([[q[1, 0] - q[0, 0], q[1, 1] - q[0, 1]], [q[2, 0] - q[0, 0], q[2, 1] - q[0, 1]]])
            J = np.linalg.inv(Pl) @ D
            sv = np.linalg.svd(J, compute_uv=False)
            S.append(sv); an.append(sv[0] / max(sv[1], 1e-12)); dens.append(np.sqrt(abs(np.linalg.det(J)))); ymid.append(np.mean(pp[:, 1]))
        S = np.array(S); an = np.array(an); dens = np.array(dens); ymid = np.array(ymid)
        print('===', nm, 'n', len(dens), 'dens p05 %.2f p50 %.2f p95 %.2f | aniso p50 %.2f p90 %.2f | s1 %.2f s2 %.2f | area %.0f' % (
            np.percentile(dens, 5), np.median(dens), np.percentile(dens, 95), np.median(an), np.percentile(an, 90), np.median(S[:, 0]), np.median(S[:, 1]), dens.sum()))
        for lo, hi in ((0.0, 0.03), (0.03, 0.06), (0.06, 0.09), (0.09, 0.115)):
            m = (ymid >= lo) & (ymid < hi)
            if m.sum():
                print('  y3d[%.2f..%.2f] n%3d dens p50 %.2f aniso p50 %.2f s1 %.2f s2 %.2f' % (
                    lo, hi, m.sum(), np.median(dens[m]), np.median(an[m]), np.median(S[m, 0]), np.median(S[m, 1])))


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else None)
