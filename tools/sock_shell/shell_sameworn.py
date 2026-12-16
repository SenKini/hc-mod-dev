# -*- coding: utf-8 -*-
"""袜 × 鞋 同穿冲突计数（a/b/c/u 四栏），两态（静置 / 高跟）。

- 件间相交对：sock↔shoe 三角对（orig_fidelity.self_intersections）。
- 露头顶点：袜顶点在鞋面外侧（cloth_snap 法向符号），且不在鞋口线上。
  a = 该点 (x,z) 列上鞋没有任何面高于它（从鞋口穿出，正常穿着）
  b = 最近鞋三角在鞋开口带（边界 1 环内）
  c = 该处鞋壁距素体 < floor+margin（0.6 mm，让位不可满足）
  u = 其余
"""
import os, sys, json
import numpy as np

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.path.insert(0, os.path.join(REPO, 'tools', 'ab'))
from mw.core import mesh as hm  # noqa: E402
import orig_fidelity as of  # noqa: E402
import cloth_pose as cp  # noqa: E402
import heel_pose as hp  # noqa: E402

OUT = os.path.join(REPO, 'out', 'scratch', 'sock_foot')
F = np.load(os.path.join(OUT, 'FINAL5.npz'))
P0 = np.asarray(F['pos'], float); TS = np.asarray(F['tri'], np.int64)
W4 = json.load(open(os.path.join(OUT, 'sock_mesh.json'), encoding='utf-8'))['weights4']

sh = np.load(os.path.join(REPO, 'work', 'verify', 'o_shoes_huahuo01.npz'), allow_pickle=True)
Shoe = np.asarray(sh['positions'], float); TShoe = np.asarray(sh['triangles'], np.int64).reshape(-1, 3)
heel = os.path.join(REPO, 'out', 'scratch', 'sock_probe', 'shoe_heel')
Shoe_h = np.asarray(np.load(os.path.join(heel, 'heel_pose.npz'))['positions'], float)
Body_h = np.asarray(np.load(os.path.join(heel, 'heel_body_posed.npz'))['positions'], float)
body = np.load(os.path.join(REPO, 'work', 'verify', 'body.npz'), allow_pickle=True)
Body = np.asarray(body['positions'], float); TB = np.asarray(body['triangles'], np.int64).reshape(-1, 3)

COLLAR, FLOOR, MARGIN = 0.003, 0.0003, 0.0003

skd = json.load(open(os.path.join(REPO, 'work', 'verify', 'body_skel.json'), encoding='utf-8'))
sk = cp.Skeleton(os.path.join(REPO, 'work', 'verify', 'body_skel.json'), prefer_pids=skd['bone_pid'])
sk.set_anchors(skd['bone_pid'])
sk.clear_pose(); sk.clear_heel(); sk.set_heel(0.034, 21.2, 0.0)
P1 = sk.skin_named(P0, W4)

rim1 = hp.rim_triangles(TShoe, rings=1)
rim2 = hp.rim_triangles(TShoe, rings=2)
be = hm.boundary_edges(TShoe)
NS = len(P0); nts = len(TS)


def covered_from_above(v, Vsh, Tsh, tol=1e-4):
    """(x,z) 列上鞋是否有面高于 v（2D 点在三角内 + 该三角在该点插值 y > v.y）。"""
    x, y, z = v
    T = Vsh[Tsh]
    x0, y0, z0 = T[:, 0, 0], T[:, 0, 1], T[:, 0, 2]
    x1, y1, z1 = T[:, 1, 0], T[:, 1, 1], T[:, 1, 2]
    x2, y2, z2 = T[:, 2, 0], T[:, 2, 1], T[:, 2, 2]
    d = (z1 - z2) * (x0 - x2) + (x2 - x1) * (z0 - z2)
    ok = np.abs(d) > 1e-12
    w0 = np.where(ok, ((z1 - z2) * (x - x2) + (x2 - x1) * (z - z2)) / np.where(ok, d, 1), -1)
    w1 = np.where(ok, ((z2 - z0) * (x - x2) + (x0 - x2) * (z - z2)) / np.where(ok, d, 1), -1)
    w2 = 1 - w0 - w1
    ins = ok & (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
    yy = w0 * y0 + w1 * y1 + w2 * y2
    return bool((ins & (yy > y + tol)).any())


def classify(Vs, Vsh, Vb, tag):
    # 1) 件间相交对
    V = np.vstack([Vs, Vsh]); T = np.vstack([TS, TShoe + NS])
    pr = of.self_intersections(V, T)
    if len(pr):
        cross = (pr[:, 0] < nts) ^ (pr[:, 1] < nts)
        pr = pr[cross]
        st = np.where(pr[:, 0] < nts, pr[:, 0], pr[:, 1])
        ht = np.where(pr[:, 0] < nts, pr[:, 1], pr[:, 0]) - nts
    else:
        st = ht = np.zeros(0, np.int64)
    ymax = float(Vsh[:, 1].max()); collar = ymax - COLLAR
    sqb = hm.SurfaceQuery(Vb, TB)
    sq = hm.SurfaceQuery(Vsh, TShoe)

    def cls_of(pts):
        sd, cpnt, nrm, ti = sq.signed(pts)
        c = np.full(len(pts), 3, int)
        for i in range(len(pts)):
            if sd[i] <= 0:
                c[i] = -1
            elif pts[i, 1] > collar:
                c[i] = -2
            elif not covered_from_above(pts[i], Vsh, TShoe):
                c[i] = 0
            elif rim1[ti[i]]:
                c[i] = 1
            elif abs(float(sqb.signed(Vsh[TShoe[ti[i]]].mean(0)[None])[0][0])) < FLOOR + MARGIN:
                c[i] = 2
        return c, sd

    # 相交对（袜三角质心）
    pc = cls_of(Vs[TS[st]].mean(1))[0] if len(st) else np.zeros(0, int)
    pa = [int((pc == k).sum()) for k in range(4)]

    # 2) 露头顶点
    out = (sq.signed(Vs)[0] > 0)
    idx = np.where(out & ~(Vs[:, 1] > collar))[0]
    cls = np.full(len(Vs), -1, int)
    c0, sd = cls_of(Vs[idx])
    cls[idx] = c0
    na, nb, nc, nu = [int((cls == k).sum()) for k in range(4)]
    print('[%s] 件间相交对 %d = a %d + b %d + c %d + u %d（袜三角质心归类）' % (tag, len(st), pa[0], pa[1], pa[2], pa[3]))
    print('    露头顶点 %d = a %d + b %d + c %d + u %d；最深 %.2f mm' % (
        len(idx), na, nb, nc, nu, float(sd.max() * 1000) if len(idx) else 0.0))
    if nu:
        w = idx[cls[idx] == 3]
        print('    u 顶点 %d：最深 %.2f mm，例 %s' % (len(w), float(sd[cls[idx] == 3].max() * 1000), w[:6].tolist()))
    return dict(pairs=int(len(st)), pair_a=pa[0], pair_b=pa[1], pair_c=pa[2], pair_u=pa[3],
                exposed=int(len(idx)), a=na, b=nb, c=nc, u=nu,
                exposed_max_mm=float(sd.max() * 1000) if len(idx) else 0.0,
                above_collar=int((out & (Vs[:, 1] > collar)).sum()),
                u_max_mm=float(sd[cls[idx] == 3].max() * 1000) if nu else 0.0)


r_rest = classify(P0, Shoe, Body, '静置')
r_heel = classify(P1, Shoe_h, Body_h, '高跟')
json.dump(dict(rest=r_rest, heel=r_heel, collar_cut_mm=COLLAR * 1000, floor_mm=FLOOR * 1000, margin_mm=MARGIN * 1000,
               sock_verts=NS, sock_tris=nts, shoe_verts=len(Shoe), shoe_tris=len(TShoe),
               shoe_boundary_edges=int(len(be)), rim1=int(rim1.sum()), rim2=int(rim2.sum()),
               heel_params=dict(height=0.034, angle=21.2, toe=0.0)),
          open(os.path.join(OUT, 'sameworn.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print('saved sameworn.json')
