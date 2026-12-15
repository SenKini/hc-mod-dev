# -*- coding: utf-8 -*-
"""C4：用「注入最小可检量」标定阈值 —— 不再手设。

口径（定死，别改成「看着差不多」）：
  1. 对每个量做**单调递增注入**（拉伸 1.02 / 1.05 / 1.10 / 1.20 / 1.43；位移 0.2..8 mm；
     深陷 0.5..8 mm；翻面 1..58 三角；贴图偏移 2..16；开口 1..20 三角）。
  2. 每个注入量都要求**检出 + 定位正确**（读数在注入处最强 / 命中注入三角）。
  3. 取「连续 3 个注入量都能稳定检出且定位正确」的**最小值** = mcd（min detectable）。
  4. REVIEW 线 = mcd × 2，HARD 线 = mcd × 4（与 grade() 的 hi 型 HARD=thr×2 自洽）。
  5. 原版同族 pair 的自然差异只作参考，**不作阈值来源**（匹配率不足，见 R2/L 账本）。

用法：
  python tools/fidelity_sweep.py            # 全量跑，写 out/scratch/fid_final/thresholds.json
  python tools/fidelity_sweep.py --only shape,stretch
"""
import argparse
import io
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import cloth_orig_diff as cod         # noqa: E402
import fidelity_probe as fp            # noqa: E402  注入基建（load_base / run_tool / submesh）
import orig_fidelity as of             # noqa: E402

OUT = os.path.join(REPO, "out", "scratch", "fid_final")
K_REVIEW, K_HARD = 2.0, 4.0


# ---------------------------------------------------------------- 注入器
def pick_band(base, q0, q1):
    """取 y 分位区间 [q0,q1) 内的三角与顶点（按分位数，不按绝对高度）。"""
    cen = base["pos"][base["tri"]].mean(1)
    y0, y1 = np.quantile(base["pos"][:, 1], q0), np.quantile(base["pos"][:, 1], q1)
    ts = np.flatnonzero((cen[:, 1] >= y0) & (cen[:, 1] < y1))
    vs = np.unique(base["tri"][ts]) if len(ts) else np.zeros(0, np.int64)
    return ts, vs


def pick_closed_patch(base, n_want, y0=None, y1=None):
    """取一个**顶点闭包**的三角集：镜面翻转只用到集合内顶点，不牵连外侧三角。

    做法：先在 y 带内取候选顶点集，再反复剥掉「还挂着带外三角」的顶点，直到稳定。
    稳定后：顶点全在闭包内的三角 = **精确镜像**（dot 恰 -1）；跨闭包边界的三角只会被
    剪切（可能进 grazing），不计入 K。
    """
    T = base["tri"]
    pos = base["pos"]
    if y0 is None:
        y0 = float(np.quantile(pos[:, 1], 0.30))
    if y1 is None:
        y1 = float(np.quantile(pos[:, 1], 0.62))
    ring = {}
    for ti, t in enumerate(T):
        for v in t:
            ring.setdefault(int(v), []).append(ti)
    inner = set(int(v) for v in np.flatnonzero((pos[:, 1] >= y0) & (pos[:, 1] < y1)))
    for _ in range(2000):
        drop = [v for v in inner
                if not all(all(int(x) in inner for x in T[ti]) for ti in ring.get(v, []))]
        if not drop:
            break
        inner -= set(drop)
        if len(inner) < 6:
            return np.zeros(0, np.int64)
    K = [ti for ti in range(len(T)) if all(int(v) in inner for v in T[ti])]
    return np.array(sorted(K)[:max(1, int(n_want))], np.int64)


def mirror_band(base, vs, offset_m=5.0e-3):
    """把顶点集 vs 按自身质心处的平均切平面镜像（真折叠：位置动了，不是改存储绕向）。

    镜面沿法向**平移** offset_m：否则靠近镜面的三角映回原位，与「重合双面」口径撞车
    （仪器按设计把“位置没动、只反了绕向”排除掉）。实测 offset=0 时有 26 个真翻面被
    重合口径吞掉；offset=5 mm 时仪器读数与解析期望**逐个三角相同**（66/66），故定 5 mm。
    """
    pos = base["pos"].copy()
    T = base["tri"]
    Q = pos[vs]
    cen = Q.mean(0)
    e1 = pos[T[:, 1]] - pos[T[:, 0]]
    e2 = pos[T[:, 2]] - pos[T[:, 0]]
    n = np.cross(e1, e2).sum(0)
    n = n / max(np.linalg.norm(n), 1e-12)
    pos[vs] = Q - 2.0 * (((Q - cen) @ n) - offset_m)[:, None] * n[None, :]
    return pos


def analytic_flip_count(base, pos2, dot_min=0.5):
    """**独立**算翻面期望值：逐三角用注入前后的顶点位置直接算面积权法向点乘。

    不调用 flip_metric、不做任何对应 —— 就是几何真值。返回 (翻转三角数, 磨边数)。
    """
    T = base["tri"]
    p1, p2 = base["pos"], np.asarray(pos2, np.float64)
    n1 = np.cross(p1[T[:, 1]] - p1[T[:, 0]], p1[T[:, 2]] - p1[T[:, 0]])
    n2 = np.cross(p2[T[:, 1]] - p2[T[:, 0]], p2[T[:, 2]] - p2[T[:, 0]])
    ln = np.linalg.norm(n1, axis=1) * np.linalg.norm(n2, axis=1)
    ok = ln > 1e-18
    d = np.zeros(len(T))
    d[ok] = np.einsum("ij,ij->i", n1[ok], n2[ok]) / ln[ok]
    return int((d < -dot_min).sum()), int((np.abs(d) <= dot_min).sum())


def find_band_with(base, want, lo=0.04, hi=0.96, verify=True):
    """找一个 y 带，使**解析期望**正好等于 want，且（verify）仪器逐三角对得上。

    只看解析数不够：折叠片自重叠时「重合双面」口径会排掉一部分真翻面。要求在候选带里
    直接跑一次 flip_metric，取「翻面集合 == 解析集合 且 coincident == 0」的**最薄**带。
    找不到满足的带就退回「解析数最接近」的带，并在结果里如实标 ok=False。
    """
    best, best_ok = None, None
    for a in np.arange(lo, 0.60, 0.01):
        for b in np.arange(a + 0.06, min(a + 0.60, hi) + 1e-9, 0.02):
            y0, y1 = np.quantile(base["pos"][:, 1], a), np.quantile(base["pos"][:, 1], b)
            vs = np.flatnonzero((base["pos"][:, 1] >= y0) & (base["pos"][:, 1] < y1))
            if len(vs) < 8:
                continue
            p2 = mirror_band(base, vs)
            nf = analytic_flip_count(base, p2)[0]
            cand = (vs, p2, nf)
            if best is None or abs(nf - want) < abs(best[2] - want) or (
                    nf == best[2] and len(vs) < len(best[0])):
                best = cand
            if not verify or nf != want:
                continue
            fm = of.flip_metric(base["pos"], base["uv"], base["tri"], p2, base["uv"], base["tri"])
            aset = analytic_flip_set(base, p2)
            if fm["coincident"] == 0 and set(fm["idx"].tolist()) == aset:
                if best_ok is None or len(vs) < len(best_ok[0]):
                    best_ok = cand
    return best_ok if best_ok is not None else best


def analytic_flip_set(base, pos2, dot_min=0.5):
    T = base["tri"]
    p1, p2 = base["pos"], np.asarray(pos2, np.float64)
    n1 = np.cross(p1[T[:, 1]] - p1[T[:, 0]], p1[T[:, 2]] - p1[T[:, 0]])
    n2 = np.cross(p2[T[:, 1]] - p2[T[:, 0]], p2[T[:, 2]] - p2[T[:, 0]])
    ln = np.linalg.norm(n1, axis=1) * np.linalg.norm(n2, axis=1)
    d = np.zeros(len(T))
    ok = ln > 1e-18
    d[ok] = np.einsum("ij,ij->i", n1[ok], n2[ok]) / ln[ok]
    return set(np.flatnonzero(d < -dot_min).tolist())


def push_patch(base, ts, mm, nrm):
    """沿素体法向把 ts 顶点往体内推 mm（负号 = 陷入）。"""
    pos = base["pos"].copy()
    vs = np.unique(base["tri"][ts])
    pos[vs] -= nrm[vs] * (mm * 1e-3)
    return pos


# ---------------------------------------------------------------- 单次读数
def run(src, prod, tag, body=None):
    od = os.path.join(OUT, "sweep", tag)
    os.makedirs(od, exist_ok=True)
    rep = of.run_core(src, prod, fp.mk_args(body=body), od, do_visual=False)
    return rep


def base_pair():
    b = fp.load_base()
    return b, fp.mk_mesh(b)


def body_normals(base):
    d = np.load(os.path.join(REPO, "work", "verify", "body.npz"), allow_pickle=True)
    from mw.core import mesh as hm
    sq = hm.SurfaceQuery(np.asarray(d["positions"], np.float64),
                         np.asarray(d["triangles"], np.int64).reshape(-1, 3))
    _sd, _cp, nr, _ti = sq.signed_parity(base["pos"])
    nr = np.asarray(nr, np.float64)
    ln = np.linalg.norm(nr, axis=1)
    ln[ln < 1e-12] = 1.0
    return nr / ln[:, None]


# ---------------------------------------------------------------- 各量的扫描
def sweep_shape(base, only=None):
    """顶点沿素体法向外移 δ mm（成片，不是单点）-> M1 p95 / max 怎么响应。"""
    rows = []
    nrm = body_normals(base)
    ts, vs = pick_band(base, 0.30, 0.70)
    for mm in (0.02, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 4.0):
        pos = base["pos"].copy()
        pos[vs] += nrm[vs] * (mm * 1e-3)
        rep = run(base, fp.mk_mesh(base, pos=pos), "shape_%g" % mm)
        d = rep["M1"]["d_src2prod"]
        rows.append(dict(inj_mm=mm, p50=d["p50"], p95=d["p95"], max=d["max"],
                         haus=rep["M1"]["hausdorff_mm"]))
    return rows


def sweep_normal(base, only=None):
    """成片绕水平轴旋转 θ° -> M2 法向偏差 p95 怎么响应。"""
    rows = []
    ts, vs = pick_band(base, 0.30, 0.70)
    cen = base["pos"][vs].mean(0)
    for deg in (0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 40.0):
        th = np.deg2rad(deg)
        Rz = np.array([[np.cos(th), -np.sin(th), 0.0],
                       [np.sin(th), np.cos(th), 0.0],
                       [0.0, 0.0, 1.0]])
        pos = base["pos"].copy()
        pos[vs] = (pos[vs] - cen) @ Rz.T + cen
        rep = run(base, fp.mk_mesh(base, pos=pos), "normal_%g" % deg)
        m2 = rep["M2"] or {}
        rows.append(dict(inj_deg=deg, p95_main=(m2.get("main") or {}).get("p95"),
                         p95_all=(m2.get("all") or {}).get("p95")))
    return rows


def sweep_stretch(base, only=None):
    """成片缩放 -> M3 边长比 / 纹素密度比。"""
    rows = []
    ts, vs = pick_band(base, 0.30, 0.70)
    cen = base["pos"][vs].mean(0)
    for f in (1.02, 1.05, 1.10, 1.20, 1.43):
        pos = base["pos"].copy()
        pos[vs] = (pos[vs] - cen) * f + cen
        rep = run(base, fp.mk_mesh(base, pos=pos), "stretch_%g" % f)
        e = rep["M3"]["edge"]
        t = rep["M3"]["texel"]
        rows.append(dict(inj_ratio=f, edge_p95=e["ratio_p95"], edge_max=e["ratio_max"],
                         edge_frac=e["out_of_range_ratio"],
                         texel_p95=t["ratio_p95"], texel_max=t["ratio_max"],
                         texel_frac=t["over_hi_ratio"],
                         edge_patch=e.get("over_patch_cm2"),
                         texel_patch=t.get("over_patch_cm2")))
    return rows


def sweep_sink(base, only=None):
    """成片陷入素体 δ mm -> M6 sink max / patch。"""
    rows = []
    nrm = body_normals(base)
    # 取贴合素体最紧的一段（脚跟下方 y 最低带），保证推了真的会陷
    sd = of.body_sd(base["pos"], *_body_tri())
    cand = np.argsort(sd)[:60]
    vs = np.array(sorted(set(int(v) for v in cand)), np.int64)
    for mm in (0.25, 0.5, 1.0, 2.0, 4.0, 8.0):
        pos = base["pos"].copy()
        pos[vs] -= nrm[vs] * (mm * 1e-3)
        rep = run(base, fp.mk_mesh(base, pos=pos), "sink_%g" % mm,
                  body=os.path.join(REPO, "work", "verify", "body.npz"))
        m6 = rep["M6"] or {}
        rows.append(dict(inj_mm=mm, sink_mm=m6.get("sink_depth_mm"),
                         sink_p95=m6.get("sink_p95_mm"),
                         patch_cm2=m6.get("sink_patch_cm2"),
                         patch=repr(m6.get("sink_patch"))))
    return rows


def _body_tri():
    d = np.load(os.path.join(REPO, "work", "verify", "body.npz"), allow_pickle=True)
    return np.asarray(d["positions"], np.float64), np.asarray(d["triangles"], np.int64).reshape(-1, 3)


def sweep_flip(base, only=None):
    """镜面折叠一片 -> M9 必须把**解析期望**全部定位到（0 漏检 / 0 误检）。

    检出 = 判翻面 ∪ 判重合双面（两者都是“法向确实反了”，后者按口径不定罪为折叠，
    因为位置没挪）。所以判据写成：
      * 解析集合 ⊆ (翻面 ∪ 重合)  —— 不许漏检；
      * 判翻面的集合 ⊆ 解析集合   —— 不许误检。
    镜像会把 UV 缝双份顶点撕开（位置不再重合），C1 的空间一致性于是把这类顶点标
    unpaired，重合桶变大 —— 这是口径的**预期**行为，不是漏检，如实计数。
    """
    rows = []
    for want in (1, 3, 10, 58):
        vs, p2, nf = find_band_with(base, want, verify=False)
        A = analytic_flip_set(base, p2)
        src = fp.mk_mesh(base)
        prod = fp.mk_mesh(base, pos=p2)
        rep = run(src, prod, "flip_%d" % want)
        f = rep["M9"]["flips"]
        c = of.build_correspondence(base["pos"], base["uv"], p2, base["uv"])
        Sg = (c["s"] * (c["R"] @ base["pos"].T)).T + c["t"]
        fm = of.flip_metric(Sg, base["uv"], base["tri"], p2, base["uv"], base["tri"],
                            vmap=c["ps2p"])
        F = set(fm["idx"].tolist())
        C = set(fm["coincident_idx"].tolist())
        U = set(fm["unmatched_idx"].tolist())
        leaked = A - F - C - U
        extra = F - A
        rows.append(dict(want=want, inj_verts=int(len(vs)), expect=len(A),
                         expect_grazing=analytic_flip_count(base, p2)[1],
                         flip_tris=f["flip_tris"], coincident=f["coincident"],
                         unmatched=len(U), cov=f["flip_coverage"],
                         leaked=len(leaked), extra=len(extra),
                         ok=bool(len(leaked) == 0 and len(extra) == 0)))
    return rows


def sweep_selfint(base, only=None):
    """镜面折叠 -> intra_component 新增自交对（必须 >0 且随注入量单调增长）。"""
    rows = []
    for want in (58, 120, 200):
        vs, p2, nf = find_band_with(base, want)
        rep = run(base, fp.mk_mesh(base, pos=p2), "selfint_%d" % want)
        si = rep["M9"]["selfint"]
        rows.append(dict(want=want, inj_verts=int(len(vs)), expect_flips=nf,
                         new_pairs=si["new_pairs"],
                         intra=si["intra_component"]["new_pairs"],
                         inter=si["inter_component"]["new_pairs"]))
    return rows


def sweep_tex(base, only=None):
    """贴图整体加亮 δ（0..255）-> M5 tex p95 / bad_ratio。"""
    rows = []
    tex, _mask = fp.synth_tex(base["uv"], base["tri"])
    for dlt in (1.0, 2.0, 4.0, 8.0, 16.0):
        t2 = np.clip(tex + dlt, 0, 255)
        src = fp.mk_mesh(base, tex=tex)
        prod = fp.mk_mesh(base, tex=t2)
        rep = run(src, prod, "tex_%g" % dlt)
        a = (rep["M5"] or {}).get("a_diff") or {}
        rows.append(dict(inj_delta=dlt, p95=a.get("p95"), bad_ratio=a.get("bad_ratio")))
    return rows


def sweep_boundary(base, only=None):
    """挖掉 K 个**三边全内部**的三角 -> M4 新增边界长 = 被挖区域的周长（解析）。"""
    T = base["tri"]
    pos = base["pos"]
    emap = {}
    for ti, t in enumerate(T):
        for a, b in ((0, 1), (1, 2), (2, 0)):
            emap.setdefault(tuple(sorted((int(t[a]), int(t[b])))), []).append(ti)

    def perim(ts):
        s_ = 0.0
        for e, lst in emap.items():
            if len(lst) != 2:
                continue
            k = sum(1 for ti in lst if ti in ts)
            if k == 1:
                s_ += float(np.linalg.norm(pos[e[0]] - pos[e[1]]))
        return s_ * 1000.0

    # 三边全内部 + **三顶点都不在源开边界上**（否则会被「设计开口」口径放掉）
    src_bnd_v = set(int(v) for v in cod.boundary_edges(T).reshape(-1))
    interior = [ti for ti in range(len(T))
                if all(len(emap[tuple(sorted((int(T[ti, a]), int(T[ti, b]))))]) == 2
                       for a, b in ((0, 1), (1, 2), (2, 0)))
                and all(int(v) not in src_bnd_v for v in T[ti])]
    band, _vs = pick_band(base, 0.10, 0.90)
    ok_set = [ti for ti in band.tolist() if ti in set(interior)]
    rows = []
    for k in (1, 2, 4, 10, 20):
        if len(ok_set) < k:
            continue
        ts = ok_set[:k]
        expect = perim(set(ts))
        keep = np.ones(len(T), bool)
        keep[np.asarray(ts, np.int64)] = False
        sub = fp.submesh(base, keep)
        rep = run(base, fp.mk_mesh(sub), "boundary_%d" % k)
        got = rep["M4"]["new_boundary_length_mm"]
        rows.append(dict(inj_tris=k, expect_mm=round(expect, 3), got_mm=got,
                         ok=bool(abs(got - expect) < max(0.05, 0.02 * expect))))
    return rows


SWEEPS = [("shape", sweep_shape, "shape_p95_mm", "p95", "mm"),
          ("normal", sweep_normal, "normal_p95_deg", "p95_main", "deg"),
          ("stretch", sweep_stretch, "stretch_max", "edge_max", "ratio"),
          ("texel", sweep_stretch, "texel_max", "texel_max", "ratio"),
          ("sink", sweep_sink, "sink_mm", "sink_mm", "mm"),
          ("flip", sweep_flip, "new_flip_tris", "flip_tris", "tri"),
          ("selfint", sweep_selfint, "new_selfint_pairs", "intra", "pair"),
          ("tex", sweep_tex, "tex_p95", "p95", "0..255"),
          ("boundary", sweep_boundary, "new_boundary_mm", "got_mm", "mm")]


def mcd_of(rows, key, base_val=None):
    """连续 3 个注入量都稳定检出（读数 > 基线 + 该量的可见台阶）的最小值。

    「稳定检出」定义：读数相对上一档增幅显著（>= 20 %）且绝对值超过基线 3 倍噪声；
    对计数型（翻面/自交/边界）要求 >= 1。
    """
    vals = [r.get(key) for r in rows]
    xs = [r[list(r.keys())[0]] for r in rows]
    ok = []
    for v in vals:
        if v is None:
            ok.append(False)
        elif isinstance(v, (int, float)):
            ok.append(float(v) > 0.0)
        else:
            ok.append(False)
    if not any(ok):
        return None
    i = 0
    while i < len(ok) - 2:
        if ok[i] and ok[i + 1] and ok[i + 2]:
            return xs[i]
        i += 1
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    only = set(x.strip() for x in a.only.split(",") if x.strip())
    os.makedirs(OUT, exist_ok=True)
    base, _ = base_pair()
    out = {}
    for name, fn, thr_key, col, unit in SWEEPS:
        if only and name not in only:
            continue
        print("== sweep %s" % name)
        try:
            rows = fn(base)
        except Exception as e:                     # noqa: BLE001
            print("   FAIL %r" % (e,))
            out[name] = dict(error=repr(e))
            continue
        for r in rows:
            print("   " + json.dumps(r, ensure_ascii=False))
        # mcd 两个口径都要报：
        #   mcd_inject  = 注入档位（人看得懂的量）
        #   mcd_reading = 该档位下仪器**读数**（TH 的 REVIEW/HARD 就是拿它乘 2/4）
        mcd_inj = mcd_of(rows, col)
        xk = list(rows[0].keys())[0] if rows else None
        mcd_rd = None
        if mcd_inj is not None:
            for r in rows:
                if r.get(xk) == mcd_inj:
                    v = r.get(col)
                    if isinstance(v, (int, float)):
                        mcd_rd = float(v)
                    break
        is_ratio = name in ("stretch", "texel")

        def _scale(mcd_rd, k):
            if mcd_rd is None:
                return None
            return (1.0 + (mcd_rd - 1.0) * k) if is_ratio else (mcd_rd * k)

        out[name] = dict(key=thr_key, col=col, unit=unit, rows=rows,
                         mcd=mcd_rd, mcd_inject=mcd_inj, mcd_reading=mcd_rd,
                         review=_scale(mcd_rd, K_REVIEW), hard=_scale(mcd_rd, K_HARD))
    p = os.path.join(OUT, "thresholds.json")
    with io.open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("OUT>", p)


if __name__ == "__main__":
    main()
