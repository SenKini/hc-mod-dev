# -*- coding: utf-8 -*-
"""把 FINAL5.npz 打成 sock_mesh.json（hc_write_mesh.py 的输入）：绕向翻转、法线、权重。

输入 out/scratch/sock_foot/FINAL5.npz，输出 out/scratch/sock_foot/sock_mesh.json。
"""
import os, json, sys
import numpy as np
from scipy.spatial import cKDTree

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
OUT = os.path.join(REPO, 'out', 'scratch', 'sock_foot')
sys.path.insert(0, os.path.join(HERE, '..'))
from mw.core import mesh as hm  # noqa: E402
import glove_pack  # noqa: E402

TEMPLATE = r'D:/game_copy/HC/abdata/chara/co_socks_010_00.unity3d'
MESH = 'o_cf_socks_tundere00'


def norm_w4(dd):
    items = sorted(dd.items(), key=lambda kv: -kv[1])[:4]
    items = [(k, float(v)) for k, v in items if v > 1e-6]
    tot = sum(v for _, v in items)
    return [[v / tot, k] for k, v in items]


def smooth_short_edges(W4, P, T, thresh=0.002, tol=1e-6, max_iter=500):
    """短边权重连续化（common/06 §10.5）：rest < thresh 的边两端权重反复取均值到 L1 → 0。"""
    E = np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    L = np.linalg.norm(P[E[:, 0]] - P[E[:, 1]], axis=1)
    E = np.unique(np.sort(E[L < thresh], axis=1), axis=0)
    if len(E) == 0:
        return W4, 0
    D = [{nm: float(w) for w, nm in ws} for ws in W4]
    for it in range(max_iter):
        mx = 0.0
        for a, b in E:
            da, db = D[int(a)], D[int(b)]
            keys = set(da) | set(db)
            avg = {k: 0.5 * (da.get(k, 0.0) + db.get(k, 0.0)) for k in keys}
            avg = {k: v for k, v in avg.items() if v > 1e-12}
            s = sum(avg.values())
            avg = {k: v / s for k, v in avg.items()}
            l1 = sum(abs(da.get(k, 0.0) - avg[k]) for k in keys) + sum(abs(db.get(k, 0.0) - avg[k]) for k in keys)
            mx = max(mx, l1)
            D[int(a)] = avg; D[int(b)] = dict(avg)
        if mx < tol:
            break
    out = []
    for d in D:
        items = sorted(((v, k) for k, v in d.items() if v > 1e-9), reverse=True)[:4]
        tot = sum(v for v, _ in items)
        out.append([[v / tot, k] for v, k in items])
    return out, len(E)


def main():
    F = np.load(os.path.join(OUT, 'FINAL5.npz'))
    P = np.asarray(F['pos'], np.float64)
    T = np.asarray(F['tri'], np.int64).copy()
    UV = np.asarray(F['uv'], np.float64)
    NEW = np.asarray(F['is_new_v'], bool)
    nv = len(P)
    nup = int((~NEW).sum())
    upper_tri = ~NEW[T].any(1)
    T[upper_tri] = T[upper_tri][:, ::-1]
    print('tri: upper %d (flipped), shell/band %d' % (int(upper_tri.sum()), int((~upper_tri).sum())))

    b = np.load(os.path.join(REPO, 'work', 'verify', 'body.npz'), allow_pickle=True)
    BP = np.asarray(b['positions'], np.float64)
    kd_b = cKDTree(BP)
    Nn = hm.vertex_normals(P, T)
    d_o, i_o = kd_b.query(P)
    out = (Nn * (P - BP[i_o])).sum(1) > 0
    print('normals outward frac: upper %.3f shell %.3f' % (float(out[:nup].mean()), float(out[nup:].mean())))

    # ---- 权重：全部取素体表面最近点的重心插值（与皮肤同权重同变形，姿态下净空不丢）
    BW = np.asarray(b['weights'], np.float64)
    BI = np.asarray(b['bone_indices'], np.int64)
    sk = json.load(open(os.path.join(REPO, 'work', 'verify', 'body_skel.json'), encoding='utf-8'))
    bones = list(sk['bones'])
    BT = np.asarray(b['triangles'], np.int64).reshape(-1, 3)
    sq = hm.SurfaceQuery(BP, BT)
    db, cb, tbi, bary = sq.closest(P)
    print('body surface: dist mm p50 %.3f p95 %.3f max %.3f' % (
        np.median(db) * 1000, np.percentile(db, 95) * 1000, db.max() * 1000))
    W4 = []
    for k in range(nv):
        dd = {}
        for kk in range(3):
            wb = float(bary[k, kk])
            if wb <= 1e-9:
                continue
            vb = int(BT[tbi[k], kk])
            for s in range(4):
                w = float(BW[vb, s])
                if w > 1e-6:
                    nm = bones[int(BI[vb, s])]
                    dd[nm] = dd.get(nm, 0.0) + wb * w
        W4.append(norm_w4(dd))
    W4, nse = smooth_short_edges(W4, P, T)
    print('short-edge weight smoothing (rest<2mm): %d edges' % nse)

    tgt = [x for x in glove_pack.template_bones(TEMPLATE, MESH) if x]
    tset = set(tgt)
    usedb = sorted(set(nm for ws in W4 for _w, nm in ws))
    miss = [nm for nm in usedb if nm not in tset]
    print('tgt bones %d; used %d: %s' % (len(tgt), len(usedb), usedb))
    if miss:
        raise SystemExit('missing template bones: %s' % miss)
    lens = [len(ws) for ws in W4]
    sums = [sum(w for w, _ in ws) for ws in W4]
    print('weights4: max entries %d, sum [%.6f..%.6f]' % (max(lens), min(sums), max(sums)))
    for ws in W4:
        assert 1 <= len(ws) <= 4

    out_j = {
        'name': 'hanabi_socks',
        'source': os.path.join(OUT, 'sock_mesh.json'),
        'bones': tgt,
        'positions': P.tolist(),
        'uv0': UV.tolist(),
        'uv1': None,
        'normals': Nn.tolist(),
        'triangles': T.reshape(-1).tolist(),
        'tri_mat': [0] * len(T),
        'mats': ['m_cf_socks_tundere00'],
        'weights4': W4,
    }
    outdir = OUT
    os.makedirs(outdir, exist_ok=True)
    op = os.path.join(outdir, 'sock_mesh.json')
    json.dump(out_j, open(op, 'w', encoding='utf-8'), ensure_ascii=False)
    print('saved %s (%.2f MB) verts %d tris %d' % (op, os.path.getsize(op) / 1e6, nv, len(T)))


if __name__ == '__main__':
    main()
