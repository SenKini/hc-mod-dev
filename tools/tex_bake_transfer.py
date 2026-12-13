# -*- coding: utf-8 -*-
"""跨网格图集重烘：把源模型的 artwork 通过"表面级对应"重新采样进交付件的 UV。

什么时候用它
------------
交付件自己的图集内容坏了（大块纯黑洞、岛拉伸、图案被压成细线），而源模型里有干净的
artwork。这时**不能用**源 artwork 原图直接替换：交付 UV 往往是按柱面/投影拟合做出来的、
与源 UV 不同构，原图塞进去会渲染成"大片平黑 + 别的部位碎片"。正确做法是把 artwork 按
**表面**重采样：每个交付三角形找到源模型上对应的三角面，再用两个 UV 三角形之间的仿射
映射把 artwork 搬过来。

四个子命令（按顺序跑）：

  fit      把源模型注册到游戏空间（固定尺度 ICP）。尺度**没有**先验时必须给锚点：
           `--rim-shell` 用"交付壳的最高点 / 源模型沿 z 的最高点"（前提是该件是 1:1 拷贝
           源件轮廓的壳，如贴皮壳），或直接给 `--scale`。旋转自由，因为源件常是摆姿的
           （鞋跟抬起、手臂下垂）。ICP 以"源 → 目标表面（素体）"最近距离为目标，不拿壳
           当目标：壳是素的等距外推、源是宽松造型，两者直接相似变换是病态的。

  pick     姿态消歧。两条近似平行的肢体（腿/臂）互换后 ICP 距离几乎不变，纯几何选不出
           来。这里用**语义判据**：每个网格按连接分量沿"上"轴的跨度排序（长/短），
           要求壳的长件映射到源的长件、短件到短件；同一判据 + 距离 p50 排序选姿。
           四个轴姿态（identity / ry90 / ry180 / ry270）的全部分数留在 json 里备查。

  bake     逐三角重采样。对应 = 最近 6 个源顶点的一环三角形里，先按**法向同侧**筛选，
           再取质心最近；角点对应 = 6 种置换里 3D 距离和最小的那个（逐顶点搬运会把源
           UV 缝两侧拼错，必须逐三角 + 置换）。目标 UV 三角形做仿射光栅化，双线性采样。
           边缘不外扩（外扩交给 `--pad`，即 `tools/tex_pad.py` 的最近岛色策略）。
           同时出门禁：覆盖率、零 UV 面积三角形、岛内纯黑 share（给了 `--ref` 就按参照
           图的下限判）、未覆盖清单。

  profile  高度→颜色剖面门禁：把"源件在其自身 UV 上的颜色"与"交付件在映射后 UV 上的
           颜色"按高度分带对比。位置错、上下反、左右互换、纵向缩放都会立刻表现为剖面
           不一致（`--max-d` 是每带平均 |ΔRGB| 的上限）。

约定
----
* Unity 与 Blender 的 UV 都是 v-up；PNG 的行号统一用 y=(1-v)*H，两侧一致。
* 覆盖不到的边距用最近写入的 texel 外扩（不跨岛平均），与 `tools/tex_pad.py` 同口径。
* 图集尺寸默认取 artwork 尺寸，也可 `--size WxH` 显式给。

用法：
  python tools/tex_bake_transfer.py fit --src src/mesh.npz --target body.npz --rim-shell shell.npz --out fit.json
  python tools/tex_bake_transfer.py pick --shell shell.npz --src src/mesh.npz --fit fit.json --out chosen.json
  python tools/tex_bake_transfer.py fit --src src/mesh.npz --target body.npz --init-json chosen.json --out fit2.json
  python tools/tex_bake_transfer.py bake --shell mesh.npz --src src --fit fit2.json --out atlas.png --report bake.json --pad --pad-out atlas_pad.png
  python tools/tex_bake_transfer.py profile --suv atlas_suv.npz --src src --fit fit2.json --out prof.json
"""
import argparse
import glob
import itertools
import json
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tex_pad  # noqa: E402

# 源 Z-up → 游戏 Y-up 的默认轴映射：(x, y, z) -> (-x, z, y)
AXIS_DEFAULT = np.array([[0.0, -1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]])
TURNS = {
    "identity": np.eye(3),
    "ry90": np.array([[0.0, 0.0, 1.0], [0.0, 1.0, 0.0], [-1.0, 0.0, 0.0]]),
    "ry180": np.diag([-1.0, 1.0, -1.0]),
    "ry270": np.array([[0.0, 0.0, -1.0], [0.0, 1.0, 0.0], [1.0, 0.0, 0.0]]),
}


# ---------------------------------------------------------------- 基础 -------------------
def load_mesh(p):
    """接受 npz（positions/triangles[/uv0]）或目录（取目录下的 mesh.npz）。"""
    if os.path.isdir(p):
        p = os.path.join(p, "mesh.npz")
    z = np.load(p, allow_pickle=True)
    P = np.asarray(z["positions"] if "positions" in z.files else z["V"], np.float64)
    T = np.asarray(z["triangles"] if "triangles" in z.files else z["T"], np.int64).reshape(-1, 3)
    UV = np.asarray(z["uv0"], np.float64) if "uv0" in z.files else None
    return P, T, UV


def nn_points(A, B, block=256, k=1):
    idx = np.empty((len(A), k), np.int64)
    d = np.empty((len(A), k))
    for i0 in range(0, len(A), block):
        i1 = min(len(A), i0 + block)
        dm = np.linalg.norm(A[i0:i1, None, :] - B[None, :, :], axis=2)
        part = np.argpartition(dm, k - 1, axis=1)[:, :k] if k > 1 else dm.argmin(1)[:, None]
        idx[i0:i1] = part
        d[i0:i1] = np.take_along_axis(dm, part, axis=1)
    return idx, d


def rigid(X, Y):
    mx, my = X.mean(0), Y.mean(0)
    U, S, Vt = np.linalg.svd((Y - my).T @ (X - mx))
    D = np.diag([1.0, 1.0, np.sign(np.linalg.det(U @ Vt))])
    R = U @ D @ Vt
    return R, my - R @ mx


def comps(n, T):
    par = list(range(n))

    def f(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    for t in T:
        a, b, c = f(int(t[0])), f(int(t[1])), f(int(t[2]))
        if b != a:
            par[b] = a
        c = f(int(c))
        a = f(a)
        if c != a:
            par[c] = a
    lab = np.array([f(i) for i in range(n)], np.int64)
    _, inv = np.unique(lab, return_inverse=True)
    return inv, inv[T[:, 0]]


def vnormals(P, T):
    fn = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
    n = np.zeros_like(P)
    for k in range(3):
        np.add.at(n, T[:, k], fn)
    ln = np.linalg.norm(n, axis=1)
    ln[ln == 0] = 1.0
    return n / ln[:, None]


def bilinear(img, x, y):
    h, w = img.shape[:2]
    x = np.clip(x, 0, w - 1)
    y = np.clip(y, 0, h - 1)
    x0 = np.floor(x).astype(int)
    y0 = np.floor(y).astype(int)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    fx = (x - x0)[:, None]
    fy = (y - y0)[:, None]
    return (img[y0, x0] * (1 - fx) * (1 - fy) + img[y0, x1] * fx * (1 - fy) +
            img[y1, x0] * (1 - fx) * fy + img[y1, x1] * fx * fy)


def artwork_of(src, art=None):
    if art:
        return art
    if os.path.isdir(src):
        c = sorted(glob.glob(os.path.join(src, "tex_*.png")))
        if c:
            return c[0]
    raise SystemExit("找不到 artwork：给 --art，或让 --src 目录里有 tex_*.png")


def fit_of(p):
    f = json.load(open(p, encoding="utf-8"))
    return f.get("chosen", f)


def apply_fit(P, fit):
    s = float(fit["scale"])
    R = np.array(fit["R"], float)
    t = np.array(fit["t_mm"], float) / 1000.0
    return s * (P @ R.T) + t


# ---------------------------------------------------------------- fit --------------------
def cmd_fit(a):
    SP, ST, _SUV = load_mesh(a.src)
    BP, _BT, _ = load_mesh(a.target)
    R0 = AXIS_DEFAULT.copy() if a.axis in ("zup", "default") else \
        np.array([float(x) for x in a.axis.replace(",", " ").split()], float).reshape(3, 3)
    if a.init_json:
        ini = fit_of(a.init_json)
        R0 = np.array(ini["R"], float)
        s = float(ini.get("scale", a.scale or 1.0))
        t = np.array(ini["t_mm"], float) / 1000.0
    else:
        if a.scale is not None:
            s = float(a.scale)
        elif a.rim_shell:
            HP, _HT, _ = load_mesh(a.rim_shell)
            s = float(HP[:, 1].max() / (SP @ R0.T)[:, 1].max())
            print("尺度锚点：壳最高点 %.2f mm / 源沿映射上轴最高点 %.2f mm = %.5f"
                  % (HP[:, 1].max() * 1000, (SP @ R0.T)[:, 1].max() * 1000, s))
        else:
            raise SystemExit("没有尺度先验：给 --scale，或 --rim-shell <交付壳 npz>（1:1 拷贝源轮廓的壳）")
        t = np.zeros(3)
    if a.flip_lr:
        R0 = np.diag([-1.0, 1.0, -1.0]) @ R0
    X = s * (SP @ R0.T) + t
    if not a.init_json:                      # 首次：先把 x 中线对到目标上
        X[:, 0] += BP[:, 0].mean() - X[:, 0].mean()
        t = t + np.array([BP[:, 0].mean() - (s * (SP @ R0.T) + t)[:, 0].mean(), 0.0, 0.0])
    R = R0
    for it in range(a.iters):
        idx, d = nn_points(X, BP)
        idx, d = idx[:, 0], d[:, 0]
        keep = d <= np.quantile(d, a.trim)
        R2, t2 = rigid(s * SP[keep], BP[idx[keep]])
        moved = np.linalg.norm((s * (SP @ R2.T) + t2) - X, axis=1).max()
        R, t = R2, t2
        X = s * (SP @ R.T) + t
        if it % 5 == 0 or it == a.iters - 1:
            idx, d = nn_points(X, BP)
            d = d[:, 0]
            print("  it %2d: p50 %.2f p90 %.2f mm | 最大位移 %.4f mm"
                  % (it, np.median(d) * 1000, np.percentile(d, 90) * 1000, moved * 1000))
        if moved < 1e-5:
            break
    idx, d = nn_points(X, BP)
    d = d[:, 0]
    rep = dict(src=a.src, target=a.target, scale=s, R=R.tolist(),
               t_mm=(t * 1000).round(4).tolist(),
               nn_target_p50_mm=round(float(np.median(d)) * 1000, 3),
               nn_target_p90_mm=round(float(np.percentile(d, 90)) * 1000, 3),
               nn_target_p99_mm=round(float(np.percentile(d, 99)) * 1000, 3),
               nn_target_max_mm=round(float(d.max()) * 1000, 3),
               anchor=("init-json" if a.init_json else ("scale" if a.scale is not None else "rim-shell")),
               iters=it + 1)
    json.dump(rep, open(a.out, "w", encoding="utf-8"), indent=1)
    print("注册：源 %d v → 目标 %d v | 最近距离 p50 %.2f p90 %.2f p99 %.2f max %.2f mm"
          % (len(SP), len(BP), rep["nn_target_p50_mm"], rep["nn_target_p90_mm"],
             rep["nn_target_p99_mm"], rep["nn_target_max_mm"]))
    print("  s %.5f | R %s | t_mm %s" % (s, np.round(R, 4).tolist(), np.round(t * 1000, 2).tolist()))
    print("-> %s" % a.out)
    return 0


# ---------------------------------------------------------------- pick -------------------
def cmd_pick(a):
    SP, ST, _ = load_mesh(a.shell)
    MP, MT, _ = load_mesh(a.src)
    fit = fit_of(a.fit)
    s = float(fit["scale"])
    R0 = np.array(fit["R"], float)
    t0 = np.array(fit["t_mm"], float) / 1000.0
    slab, stlab = comps(len(SP), ST)
    cnt = np.bincount(stlab)
    big = list(np.argsort(-cnt)[:2])
    yld = {int(c): float(SP[slab == c, 1].max()) for c in big}
    long_c = max(yld, key=yld.get)
    short_c = [c for c in big if c != long_c][0]
    mlab, mtlab = comps(len(MP), MT)
    mcnt = np.bincount(mtlab)
    mbig = list(np.argsort(-mcnt)[:2])
    zld = {int(c): float(MP[mlab == c, 2].max()) for c in mbig}
    mlong = max(zld, key=zld.get)
    print("交付壳：长件 c%d y=%.0f mm / 短件 c%d y=%.0f mm"
          % (long_c, yld[long_c] * 1000, short_c, yld[short_c] * 1000))
    print("源模型：长件 m%d z=%.0f mm / 短件 m%d z=%.0f mm"
          % (mlong, zld[mlong] * 1000, [c for c in mbig if c != mlong][0],
             zld[[c for c in mbig if c != mlong][0]] * 1000))
    sub = SP[np.linspace(0, len(SP) - 1, min(a.samples, len(SP))).astype(int)]
    rows = []
    for name in a.variants.split(","):
        name = name.strip()
        if name not in TURNS:
            raise SystemExit("未知姿态变体 %s（可选 %s）" % (name, ",".join(TURNS)))
        R = TURNS[name] @ R0
        c0 = MP.mean(0)
        X = s * ((MP - c0) @ R.T) + (s * (c0 @ R0.T) + t0)
        X = X + ((s * (MP @ R0.T) + t0).mean(0) - X.mean(0))   # 平移自由：只比形态
        _i, dsub = nn_points(sub, X)
        votes = {}
        for cid in (long_c, short_c):
            v = np.nonzero(slab == cid)[0]
            v = v[np.linspace(0, len(v) - 1, min(250, len(v))).astype(int)]
            ii, _ = nn_points(SP[v], X)
            h = np.bincount(mlab[ii[:, 0]], minlength=int(mlab.max() + 1))
            votes[cid] = (int(np.argmax(h)), round(float(h.max() / max(h.sum(), 1)), 3))
        lo, sh = votes[long_c], votes[short_c]
        rows.append(dict(variant=name, R=R.tolist(), t_mm=(t0 * 1000).round(3).tolist(),
                         shell_src_p50_mm=round(float(np.median(dsub)) * 1000, 2),
                         shell_src_p90_mm=round(float(np.percentile(dsub, 90)) * 1000, 2),
                         long_maps_to=lo[0], long_share=lo[1],
                         short_maps_to=sh[0], short_share=sh[1],
                         long_ok=bool(lo[0] == mlong), short_ok=bool(sh[0] != mlong)))
        print("  %-9s → 壳→源 p50 %7.2f p90 %7.2f | 长件→m%-3d(%s %.2f) 短件→m%-3d(%s %.2f)"
              % (name, rows[-1]["shell_src_p50_mm"], rows[-1]["shell_src_p90_mm"],
                 lo[0], "OK" if lo[0] == mlong else "SWAP", lo[1],
                 sh[0], "OK" if sh[0] != mlong else "SWAP", sh[1]))
    ok = [r for r in rows if r["long_ok"] and r["short_ok"]]
    if not ok:
        print("!! 没有任何姿态满足「长↔长 / 短↔短」语义判据：不选，全部候选留在 json 里供人工定")
        best = None
    else:
        best = sorted(ok, key=lambda r: r["shell_src_p50_mm"])[0]
        print("CHOSEN %s | 壳→源 p50 %.2f p90 %.2f | 长↔长 OK 短↔短 OK"
              % (best["variant"], best["shell_src_p50_mm"], best["shell_src_p90_mm"]))
    json.dump(dict(chosen=best, all=rows,
                   semantic=dict(shell_long=int(long_c), shell_short=int(short_c),
                                 src_long=int(mlong), src_short=int([c for c in mbig if c != mlong][0]),
                                 rule="长件↔长件、短件↔短件（跨度取交付 y / 源 z）")),
              open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("-> %s" % a.out)
    return 0


# ---------------------------------------------------------------- bake --------------------
def bake(shell, src, fit_json, art_path, size=None, seed_trials=6, min_tri_px=1.5):
    SP, ST, SUV = load_mesh(shell)
    MP, MT, MUV = load_mesh(src)
    if SUV is None or MUV is None:
        raise SystemExit("壳与源都需要 uv0")
    fit = fit_of(fit_json)
    MQ = apply_fit(MP, fit)
    art = np.asarray(Image.open(art_path).convert("RGB"), np.float64)
    ah, aw = art.shape[:2]
    W, H = size or (aw, ah)
    if (W, H) != (aw, ah):
        art = np.asarray(Image.fromarray(art.astype(np.uint8)).resize((W, H), Image.BILINEAR),
                         np.float64)

    # 分量对待（只用于报告：壳的每个分量多数票归到哪个源分量）
    slab, stlab = comps(len(SP), ST)
    mlab, mtlab = comps(len(MP), MT)
    comp_src = {}
    for c in range(int(slab.max() + 1)):
        idx = np.nonzero(slab == c)[0]
        idx = idx[np.linspace(0, len(idx) - 1, min(200, len(idx))).astype(int)]
        votes = {}
        for v in idx:
            k = int(np.argmin(np.linalg.norm(MQ - SP[v], axis=1)))
            votes[int(mlab[k])] = votes.get(int(mlab[k]), 0) + 1
        comp_src[int(c)] = max(votes.items(), key=lambda kv: kv[1])[0]

    # 逐三角对应：最近 6 个源顶点的一环三角形 → 法向同侧 → 质心最近
    C = SP[ST].mean(1)
    vid, _vd = nn_points(C, MQ, k=6)
    inc = {}
    for k, tri in enumerate(MT):
        for v in tri:
            inc.setdefault(int(v), []).append(k)
    tri_sn = vnormals(SP, ST)[ST].mean(1)
    tri_mn = vnormals(MQ, MT)[MT].mean(1)
    tri_sn /= np.maximum(np.linalg.norm(tri_sn, axis=1, keepdims=True), 1e-9)
    tri_mn /= np.maximum(np.linalg.norm(tri_mn, axis=1, keepdims=True), 1e-9)
    src_tri = np.full(len(ST), -1, np.int64)
    map_d = np.full(len(ST), 9.99)
    n_same, n_abs = 0, 0
    for k in range(len(ST)):
        cs = set()
        for v in vid[k]:
            cs.update(inc.get(int(v), []))
        if not cs:
            continue
        cs = np.array(sorted(cs))
        cc = MQ[MT[cs]].mean(1)
        dd = np.linalg.norm(cc - C[k], axis=1)
        dot = tri_mn[cs] @ tri_sn[k]
        ok = np.nonzero(dot > 0.2)[0]
        if len(ok):
            n_same += 1
        else:
            ok = np.nonzero(np.abs(dot) > 0.2)[0]
            if len(ok):
                n_abs += 1
            else:
                ok = np.arange(len(cs))
        j = int(ok[np.argmin(dd[ok])])
        src_tri[k] = int(cs[j])
        map_d[k] = dd[j]

    # 角点置换 + 光栅化
    canvas = np.zeros((H, W, 3), np.float64)
    written = np.zeros((H, W), bool)
    dpx = np.stack([SUV[:, 0] * (W - 1), (1 - SUV[:, 1]) * (H - 1)], 1)
    perms = list(itertools.permutations(range(3)))
    vtx_suv = np.zeros((len(SP), 2))
    vtx_set = np.zeros(len(SP), bool)
    n_ok = n_skip = n_zero = 0
    for k, tri in enumerate(ST):
        st = int(src_tri[k])
        if st < 0:
            n_skip += 1
            continue
        i0, i1, i2 = int(tri[0]), int(tri[1]), int(tri[2])
        D = dpx[[i0, i1, i2]]
        area = 0.5 * abs((D[1, 0] - D[0, 0]) * (D[2, 1] - D[0, 1]) -
                         (D[1, 1] - D[0, 1]) * (D[2, 0] - D[0, 0]))
        if area < min_tri_px:
            n_zero += 1
            continue
        Ps = SP[[i0, i1, i2]]
        best = None
        for p in perms:
            e = ((Ps[0] - MQ[MT[st][p[0]]]) ** 2).sum() + ((Ps[1] - MQ[MT[st][p[1]]]) ** 2).sum() + \
                ((Ps[2] - MQ[MT[st][p[2]]]) ** 2).sum()
            if best is None or e < best[0]:
                best = (e, p)
        p = best[1]
        S = np.stack([MUV[MT[st][p[j]]] for j in range(3)])
        for j, vi in enumerate((i0, i1, i2)):
            if not vtx_set[vi]:
                vtx_suv[vi] = MUV[MT[st][p[j]]]
                vtx_set[vi] = True
        Sp = np.stack([S[:, 0] * (W - 1), (1 - S[:, 1]) * (H - 1)], 1)
        xmin, ymin = np.floor(D.min(0)).astype(int)
        xmax, ymax = np.ceil(D.max(0)).astype(int)
        xmin, ymin = max(xmin, 0), max(ymin, 0)
        xmax, ymax = min(xmax, W - 1), min(ymax, H - 1)
        if xmax < xmin or ymax < ymin:
            n_skip += 1
            continue
        X, Y = np.meshgrid(np.arange(xmin, xmax + 1) + 0.5, np.arange(ymin, ymax + 1) + 0.5)
        Yg, Xg = np.meshgrid(np.arange(ymin, ymax + 1), np.arange(xmin, xmax + 1), indexing="ij")
        v0, v1 = D[1] - D[0], D[2] - D[0]
        den = v0[0] * v1[1] - v0[1] * v1[0]
        if abs(den) < 1e-9:
            n_skip += 1
            continue
        ex, ey = X.ravel() - D[0][0], Y.ravel() - D[0][1]
        b1 = (ex * v1[1] - ey * v1[0]) / den
        b2 = (v0[0] * ey - v0[1] * ex) / den
        b0 = 1.0 - b1 - b2
        m = (b0 >= -1e-9) & (b1 >= -1e-9) & (b2 >= -1e-9)
        if not m.any():
            n_skip += 1
            continue
        q = Sp[0][None, :] * b0[:, None] + Sp[1][None, :] * b1[:, None] + Sp[2][None, :] * b2[:, None]
        canvas[Yg.ravel()[m], Xg.ravel()[m]] = bilinear(art, q[m, 0], q[m, 1])
        written[Yg.ravel()[m], Xg.ravel()[m]] = True
        n_ok += 1

    # 边距外扩（最近写入 texel，不跨源平均）
    fill, cnt, rounds = canvas.copy(), written.copy(), 0
    while rounds <= 32 and (~cnt).any():
        empty, grew = ~cnt, False
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            sh_c = np.roll(np.roll(fill, dy, 0), dx, 1)
            sh_m = np.roll(np.roll(cnt, dy, 0), dx, 1)
            take = empty & sh_m
            if take.any():
                fill[take] = sh_c[take]
                cnt[take] = True
                grew = True
        rounds += 1
        if not grew:
            break
    out = np.clip(fill, 0, 255).astype(np.uint8)
    dark = (out.max(axis=2) < 8) & written
    rep = dict(shell=shell, src=src, fit=fit_json, art=art_path, size=[W, H],
               verts=int(len(SP)), tris=int(len(ST)),
               correspondence=dict(
                   mapped=int((src_tri >= 0).sum()), skipped=int(n_skip),
                   normal_same_side=int(n_same), normal_abs_fallback=int(n_abs),
                   median_centroid_mm=round(float(np.median(map_d)) * 1000, 3),
                   p90_centroid_mm=round(float(np.percentile(map_d, 90)) * 1000, 3),
                   max_centroid_mm=round(float(map_d.max()) * 1000, 3)),
               components=dict(shell=int(slab.max() + 1), src=int(mlab.max() + 1)),
               coverage=round(n_ok / max(len(ST), 1), 5),
               zero_uv_tris=int(n_zero), min_tri_px=min_tri_px,
               texels_written=int(written.sum()),
               texel_share=round(float(written.sum()) / (W * H), 5),
               black_texels=int(dark.sum()),
               black_share=round(float(dark.sum()) / max(int(written.sum()), 1), 6),
               dilate_rounds=int(rounds))
    return out, rep, dict(suv_per_vertex=vtx_suv, set=vtx_set, shell_positions=SP, shell_uv=SUV)


def cmd_bake(a):
    out, rep, suv = bake(a.shell, a.src, a.fit, artwork_of(a.src, a.art), a.size_px,
                         a.seed_trials, a.min_tri_px)
    Image.fromarray(out).save(a.out)
    np.savez(a.out.replace(".png", "_suv.npz"), **suv)
    gates = dict(coverage_ge_0_99=bool(rep["coverage"] >= 0.99))
    if a.ref:
        r = np.asarray(Image.open(a.ref).convert("RGB"), np.int16)
        rshare = float((r.max(2) < 8).mean())
        rep.update(ref=a.ref, ref_near_black_share=round(rshare, 6), floor_source="ref")
        gates["black_below_ref"] = bool(rep["black_share"] <= rshare)
    if a.max_black is not None:
        gates["black_below_max"] = bool(rep["black_share"] <= a.max_black)
        rep["max_black"] = a.max_black
    rep["gates"] = gates
    if a.pad:
        z = np.load(a.shell, allow_pickle=True)
        UV = np.asarray(z["uv0"], np.float64)
        T = np.asarray(z["triangles"], np.int64).reshape(-1, 3)
        H, W = out.shape[:2]
        covered, _imap, _lab, _nisl = tex_pad.covered_mask(UV, T, W, H)
        rgba = np.dstack([out, np.full((H, W), 255, np.uint8)])
        padded, pst, src_map, band = tex_pad.pad_nearest(rgba, covered, a.pad_rounds)
        cs = tex_pad.copy_share(padded, rgba, covered, src_map, band)
        png = a.pad_out or a.out.replace(".png", "_pad.png")
        Image.fromarray(np.clip(padded[:, :, :3], 0, 255).astype(np.uint8)).save(png)
        rep["padding"] = dict(png=png, rounds=a.pad_rounds, **pst, copy=cs,
                              gate=bool(cs["band_share"] == 1.0 and pst["filled_all"]))
        print("padding：近 %d 轮 + 远 %d 轮，写 %d px，近场拷贝率 %.6f -> %s"
              % (pst["rounds_near"], pst["rounds_far"], pst["pixels_written"],
                 cs["band_share"], "PASS" if rep["padding"]["gate"] else "FAIL"))
        print("  -> %s" % png)
    json.dump(rep, open(a.report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("== 重烘 %s -> %s (%dx%d)" % (os.path.basename(a.shell), os.path.basename(a.out),
                                        rep["size"][0], rep["size"][1]))
    print("   对应 %d/%d 三角（法向同侧 %d、退 |dot| %d）| 质心 p50 %.2f p90 %.2f max %.2f mm"
          % (rep["correspondence"]["mapped"], rep["tris"],
             rep["correspondence"]["normal_same_side"], rep["correspondence"]["normal_abs_fallback"],
             rep["correspondence"]["median_centroid_mm"], rep["correspondence"]["p90_centroid_mm"],
             rep["correspondence"]["max_centroid_mm"]))
    print("   覆盖 %.4f | 零 UV 面积三角形 %d | 写入 texel %d (%.3f%%) | 岛内纯黑 %.6f（%d px）"
          % (rep["coverage"], rep["zero_uv_tris"], rep["texels_written"],
             100 * rep["texel_share"], rep["black_share"], rep["black_texels"]))
    if "ref" in rep:
        print("   参照纯黑 %.6f（%s）-> 黑洞门禁 %s"
              % (rep["ref_near_black_share"], os.path.basename(a.ref),
                 "PASS" if gates.get("black_below_ref") else "FAIL"))
    print("   suv -> %s" % a.out.replace(".png", "_suv.npz"))
    print("-> %s" % a.report)
    return 0


# ---------------------------------------------------------------- profile -----------------
def cmd_profile(a):
    z = np.load(a.suv, allow_pickle=True)
    SP, SUVm, keep = z["shell_positions"], z["suv_per_vertex"], z["set"].astype(bool)
    src = a.src if os.path.isdir(a.src) else os.path.dirname(a.src)
    MP, MT, MUV = load_mesh(a.src)
    art = np.asarray(Image.open(artwork_of(a.src, a.art)).convert("RGB"), np.float64)
    MQ = apply_fit(MP, fit_of(a.fit))

    def colours(uv):
        h, w = art.shape[:2]
        x = np.clip(uv[:, 0] * (w - 1), 0, w - 1)
        y = np.clip((1 - uv[:, 1]) * (h - 1), 0, h - 1)
        return art[y.astype(int), x.astype(int)]

    yhi = float(max(SP[keep, 1].max(), MQ[:, 1].max()))
    rows = []
    for k in range(a.bins):
        a0, a1 = yhi * k / a.bins, yhi * (k + 1) / a.bins
        sm = (MQ[:, 1] >= a0) & (MQ[:, 1] < a1)
        ss = keep & (SP[:, 1] >= a0) & (SP[:, 1] < a1)
        if sm.sum() == 0 or ss.sum() == 0:
            rows.append(dict(band=k, y_mm=[round(a0 * 1000, 1), round(a1 * 1000, 1)],
                             n=[int(sm.sum()), int(ss.sum())]))
            continue
        cm, cs = colours(MUV[sm]).mean(0), colours(SUVm[ss]).mean(0)
        rows.append(dict(band=k, y_mm=[round(a0 * 1000, 1), round(a1 * 1000, 1)],
                         n=[int(sm.sum()), int(ss.sum())],
                         authored_rgb=[round(float(v), 1) for v in cm],
                         rebaked_rgb=[round(float(v), 1) for v in cs],
                         d_rgb=round(float(np.abs(cm - cs).mean()), 1)))
    d = [r["d_rgb"] for r in rows if "d_rgb" in r]
    mean_d = round(float(np.mean(d)), 3) if d else None
    print("带   高度 mm          n(源/交付)   源自 UV 颜色        重烘后颜色         |ΔRGB|")
    for r in rows:
        if "d_rgb" not in r:
            print("  %2d  %8.1f-%8.1f  %s  （空带）" % (r["band"], r["y_mm"][0], r["y_mm"][1], r["n"]))
            continue
        print("  %2d  %8.1f-%8.1f  %5d/%-5d  %-18s%-18s%5.1f"
              % (r["band"], r["y_mm"][0], r["y_mm"][1], r["n"][0], r["n"][1],
                 str(r["authored_rgb"]), str(r["rebaked_rgb"]), r["d_rgb"]))
    rep = dict(suv=a.suv, src=a.src, fit=a.fit, bins=a.bins, rows=rows, mean_d_rgb=mean_d,
               max_d=a.max_d, gate_pass=bool(mean_d is not None and (a.max_d is None or mean_d <= a.max_d)))
    json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("平均 |ΔRGB| %.2f（%d 带）| 上限 %s -> %s"
          % (mean_d or -1, len(d), a.max_d, "PASS" if rep["gate_pass"] else "FAIL"))
    print("-> %s" % a.out)
    return 0


# ---------------------------------------------------------------- CLI ---------------------
def main(argv=None):
    ap = argparse.ArgumentParser(
        description="跨网格图集重烘：源 artwork → 交付 UV（表面级对应 + 三项门禁）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：\n"
               "  python tools/tex_bake_transfer.py fit --src src --target body.npz --rim-shell shell.npz --out fit.json\n"
               "  python tools/tex_bake_transfer.py pick --shell shell.npz --src src --fit fit.json --out chosen.json\n"
               "  python tools/tex_bake_transfer.py bake --shell mesh.npz --src src --fit fit.json --out atlas.png --report bake.json --pad\n"
               "  python tools/tex_bake_transfer.py profile --suv atlas_suv.npz --src src --fit fit.json --out prof.json --max-d 12\n")
    sub = ap.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fit", help="源 → 游戏空间的固定尺度 ICP 注册")
    f.add_argument("--src", required=True, help="源网格 npz（或含 mesh.npz 的目录）")
    f.add_argument("--target", required=True, help="目标表面 npz（素体）")
    f.add_argument("--out", required=True)
    f.add_argument("--scale", type=float, default=None, help="固定尺度（没有锚点时必给）")
    f.add_argument("--rim-shell", dest="rim_shell", default=None,
                   help="用这个交付壳算尺度锚点：壳最高点 / 源沿映射上轴最高点")
    f.add_argument("--axis", default="zup",
                   help="轴映射：'zup'（默认 (x,y,z)->(-x,z,y)）或 9 个逗号分隔数字")
    f.add_argument("--flip-lr", dest="flip_lr", action="store_true", help="初始 180° 绕竖轴（左右互换）")
    f.add_argument("--init-json", dest="init_json", default=None, help="从已有 fit/chosen json 起步")
    f.add_argument("--iters", type=int, default=40)
    f.add_argument("--trim", type=float, default=0.8, help="ICP 每轮保留的分位（默认 0.8）")
    f.set_defaults(func=cmd_fit)

    p = sub.add_parser("pick", help="姿态消歧（长件↔长件 / 短件↔短件）")
    p.add_argument("--shell", required=True)
    p.add_argument("--src", required=True)
    p.add_argument("--fit", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--variants", default="identity,ry90,ry180,ry270")
    p.add_argument("--samples", type=int, default=1500)
    p.set_defaults(func=cmd_pick)

    b = sub.add_parser("bake", help="逐三角重采样 + 覆盖率/黑洞门禁（可选 padding）")
    b.add_argument("--shell", required=True)
    b.add_argument("--src", required=True, help="源目录（含 mesh.npz 与 tex_*.png）或网格 npz")
    b.add_argument("--fit", required=True)
    b.add_argument("--art", default=None, help="artwork PNG（默认取 --src 下第一个 tex_*.png）")
    b.add_argument("--out", required=True)
    b.add_argument("--report", required=True)
    b.add_argument("--size", dest="size_px", default=None, type=lambda s: tuple(
        int(x) for x in s.lower().split("x")), help="输出尺寸 WxH（默认取 artwork 尺寸）")
    b.add_argument("--ref", default=None, help="参照图（源 artwork）：给了就按它的纯黑占比判黑洞")
    b.add_argument("--max-black", dest="max_black", type=float, default=None,
                   help="岛内纯黑占比上限（不给则只记录）")
    b.add_argument("--min-tri-px", dest="min_tri_px", type=float, default=1.5,
                   help="UV 面积小于此值的三角形不烘焙（px²，默认 1.5）")
    b.add_argument("--seed-trials", dest="seed_trials", type=int, default=6,
                   help="对应搜索的最近源顶点数（默认 6）")
    b.add_argument("--pad", action="store_true", help="烘焙后调 tools/tex_pad.py 做 padding")
    b.add_argument("--pad-out", dest="pad_out", default=None)
    b.add_argument("--pad-rounds", dest="pad_rounds", type=int, default=16)
    b.set_defaults(func=cmd_bake)

    pr = sub.add_parser("profile", help="高度→颜色剖面门禁（源自 UV vs 重烘后）")
    pr.add_argument("--suv", required=True, help="bake 产出的 *_suv.npz")
    pr.add_argument("--src", required=True)
    pr.add_argument("--fit", required=True)
    pr.add_argument("--out", required=True)
    pr.add_argument("--art", default=None)
    pr.add_argument("--bins", type=int, default=14)
    pr.add_argument("--max-d", dest="max_d", type=float, default=None,
                    help="每带平均 |ΔRGB| 上限（不给则只记录）")
    pr.set_defaults(func=cmd_profile)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
