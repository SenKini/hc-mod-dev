# -*- coding: utf-8 -*-
"""里层件向外件腔体让位（通用）：沿素体表面法向把里层件收进外件以内。

用途：里层件（袜 / 内衬 / 手套）与外层件（鞋 / 袖口 / 外衣）同穿时，里层件鼓出外件壁。
本工具把里层件顶点沿素体法向**向内**收到外件壁以内，保持「素体 < 里层件 < 外件」的层次；
权重 / UV / 三角形 / 顶点数一律不动（只写 positions，法线按新位置重算）。

算法（每个顶点，逐状态 s ∈ {静置, 摆位}）：
  cp, n   = 素体表面最近点 / 该点法向
  d_in    = 顶点到素体的有符号距离（正 = 在皮外）
  d_hit   = 从 cp 沿 +n 射线打到外件的第一命中距离（无命中 = inf）
  allowed = d_hit - margin
  target_s= clip(min(d_in, allowed), floor, +inf)     # 只收不放，且不低于素体 + floor
  target  = min_s target_s                            # 所有驱动状态都要满足 → 取最紧
位移 delta = n * (target - d_in)（<= 0）；区域 = 到外件距离 < --reach 的顶点，
边界 --fade 米内按壳上测地距离线性渐隐，再做 --smooth 轮 Laplacian，最后逐轮精确收口。

三条实测修正（改成别的写法会静默失效，勿删）：
  1) **只靠射线约束不够**：里层件顶点可以横向鼓出，素体法向射线碰不到外件壁（实测漏掉侧面
     的顶点），那时射线读出 inf，顶点却已在外件外 7 mm。必须叠加「顶点自己到外件的有符号距离
     <= -margin」这条约束。
  2) **顶点到外件的符号要用最近三角形法向定符号**（`cloth_snap.TriQuery.signed`），不能用
     射线奇偶（`hcmesh.SurfaceQuery.signed_parity`）：外件网格常有未焊合的边界小环（实测某双鞋
     58 个小环），奇偶判据会把明明在外件之外的顶点判成「内部」，约束因此静默失效。
  3) **逐轮收口只能在「与输入顶点同一空间」的状态里量**：拿静置空间的顶点去量摆位状态的素体
     是跨空间读数，无意义；第一版就是在这一步发散的。摆位状态只参与定 target。

外件开口豁免（--collar-cut）：高于「外件最高点 − collar-cut」的里层件部分是从外件口里穿出去
的，属正常穿着，不参与顶点约束。不能改用「贴近开口边界的三角形」当判据：外件边界环一多，
rim 扩散会吃掉大半三角形，等于把外件壁约束全关掉。

用法：
  python tools/cloth_inner_fit.py \\
    --inner in_rest.npz --outer out_rest.npz --body body_rest.npz \\
    --inner-posed in_posed.npz --outer-posed out_posed.npz --body-posed body_posed.npz \\
    --out in_fixed.npz --report fit.json

输入 npz 需含 positions(n,3) / triangles(m,3)；可选 normals / uv0 / weights / bone_indices
（有 weights+bone_indices 且给了 --skeleton 时，报告按主导骨分区域给位移读数）。
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mw.core import mesh as hm                                   # noqa: E402
from cloth_snap import neighbours, geodesic, TriQuery  # noqa: E402


def load_npz_geom(path):
    d = np.load(path, allow_pickle=True)
    V = np.asarray(d["positions"], np.float64)
    T = np.asarray(d["triangles"], np.int64).reshape(-1, 3)
    return d, V, T


def state_constraint(Vin, bodyV, bodyT, outV, outT, margin, floor, reach, maxd,
                     collar_cut):
    """一个状态下每个里层件顶点的目标离皮距离与区域掩码（两条约束同时生效，见模块注释 1/2）。"""
    sqb = hm.SurfaceQuery(bodyV, bodyT)
    sd, cp, n, _ti = sqb.signed_parity(Vin)
    sqo = hm.SurfaceQuery(outV, outT)
    d_hit, _ = sqo.ray_hits(cp, -n, maxd=maxd)
    tq = TriQuery(outV, outT)
    d_out, sd_outer, _n_outer, _cp_outer = tq.signed(Vin)
    # 外件开口以上：从口里穿出的部分不算穿模（见模块注释「外件开口豁免」）
    above = Vin[:, 1] > (outV[:, 1].max() - collar_cut)
    allowed = np.where(np.isfinite(d_hit), d_hit - margin, np.inf)
    deficit = np.where(above, 0.0, np.maximum(0.0, sd_outer + margin))
    target = np.minimum(np.minimum(sd, allowed), sd - deficit)
    target = np.maximum(target, floor)
    target = np.minimum(target, sd)                     # 只收不放
    return dict(sd=sd, cp=cp, n=n, d_out=d_out, d_hit=d_hit, sd_outer=sd_outer,
                above=above, target=target, region=d_out < reach, allowed=allowed)


def laplace(field, nbl, iters, mask):
    """逐轮 Laplacian 平滑（只对 mask 内的顶点生效；区域外 delta=0 天然形成过渡）。"""
    f = field.copy()
    for _ in range(iters):
        acc = np.zeros_like(f)
        cnt = np.zeros(len(f))
        for i in range(len(f)):
            k = nbl[i]
            if len(k):
                acc[i] = f[k].sum()
                cnt[i] = len(k)
        avg = np.where(cnt > 0, acc / np.maximum(cnt, 1), 0.0)
        f = np.where(mask, 0.5 * f + 0.5 * avg, f)
    return f


def stat(x):
    if len(x) == 0:
        return dict(n=0)
    return dict(n=int(len(x)), p50_mm=float(np.percentile(x, 50) * 1000),
                p95_mm=float(np.percentile(x, 95) * 1000), max_mm=float(x.max() * 1000))


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="里层件向外件腔体让位（沿素体法向收进外件以内；只改 positions）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：\n"
               "  python tools/cloth_inner_fit.py --inner in_rest.npz --outer out_rest.npz\n"
               "      --body body_rest.npz --inner-posed in_pose.npz --outer-posed out_pose.npz\n"
               "      --body-posed body_pose.npz --out in_fixed.npz --report fit.json\n")
    ap.add_argument("--inner", required=True, help="里层件（要修的件）npz，静置位")
    ap.add_argument("--outer", required=True, help="外层件（腔体）npz，静置位")
    ap.add_argument("--body", required=True, help="素体（皮肤）npz，静置位")
    ap.add_argument("--inner-posed", help="里层件摆位状态 npz（与静置同拓扑）")
    ap.add_argument("--outer-posed", help="外层件摆位状态 npz")
    ap.add_argument("--body-posed", help="素体摆位状态 npz")
    ap.add_argument("--margin", type=float, default=0.0003,
                    help="里层件与外件壁之间要留的余量（m，默认 0.0003）")
    ap.add_argument("--floor", type=float, default=0.0003,
                    help="里层件离素体的最小距离（m，默认 0.0003；防止陷进皮）")
    ap.add_argument("--reach", type=float, default=0.020,
                    help="只处理到外件距离小于此值的顶点（m，默认 0.020）")
    ap.add_argument("--fade", type=float, default=0.005,
                    help="区域边界沿壳上测地距离的渐隐长度（m，默认 0.005）")
    ap.add_argument("--smooth", type=int, default=6, help="Laplacian 平滑轮数（默认 6）")
    ap.add_argument("--iters", type=int, default=10, help="精确收口最多轮数（默认 10）")
    ap.add_argument("--maxd", type=float, default=0.060,
                    help="素体法向射线的最长距离（m，默认 0.060）")
    ap.add_argument("--collar-cut", dest="collar_cut", type=float, default=0.003,
                    help="高于「外件最高点 − 此值」的里层件部分视为从外件口穿出，不参与约束（m）")
    ap.add_argument("--drive", default="rest,heel",
                    help="哪些状态参与定目标（rest / 摆位状态名，逗号组合）。只有两个状态的语义"
                         "都成立时才默认全用：高跟鞋在静置位鞋底不在鞋位，那一态的约束会把里层件"
                         "脚部往下摇")
    ap.add_argument("--posed-tag", default="posed", help="摆位状态在报告里的标签（默认 posed）")
    ap.add_argument("--skeleton", help="可选：skel json（含 bones 列表），用于按主导骨分区域读数")
    ap.add_argument("--out", required=True, help="输出 npz（里层件，只改 positions/normals）")
    ap.add_argument("--report", required=True, help="输出 json 报告")
    a = ap.parse_args(argv)

    d_in, Vin, Tin = load_npz_geom(a.inner)
    _d_out, Vout, Tout = load_npz_geom(a.outer)
    _d_body, Vbody, Tbody = load_npz_geom(a.body)
    nbl = neighbours(len(Vin), Tin)

    states = [dict(tag="rest", on=Vin, bodyV=Vbody, bodyT=Tbody, outV=Vout, outT=Tout)]
    if a.inner_posed and a.outer_posed and a.body_posed:
        _di, Vip, Tip = load_npz_geom(a.inner_posed)
        _do, Vop, Top = load_npz_geom(a.outer_posed)
        _db, Vbp, Tbp = load_npz_geom(a.body_posed)
        # 摆位状态的 npz 通常与静置同拓扑（摆位只换 positions）；顶点数不一致时才退回静置拓扑
        states.append(dict(tag=a.posed_tag, on=Vip,
                           bodyV=Vbp, bodyT=Tbp if len(Vbp) == len(Vbody) else Tbody,
                           outV=Vop, outT=Top if len(Vop) == len(Vout) else Tout))

    # --- 目标离皮距离：驱动状态取最紧，再按静置态的 (顶点 -> 目标) 组合位移 --------------
    cons = [state_constraint(s["on"], s["bodyV"], s["bodyT"], s["outV"], s["outT"],
                             a.margin, a.floor, a.reach, a.maxd, a.collar_cut)
            for s in states]
    drive = [t.strip() for t in a.drive.split(",") if t.strip()]
    dsel = [i for i, s in enumerate(states) if s["tag"] in drive]
    if not dsel:
        raise SystemExit("--drive 里没有任何已提供的状态（可用：%s）"
                         % ",".join(s["tag"] for s in states))
    tgt = cons[dsel[0]]["target"].copy()
    region = cons[dsel[0]]["region"].copy()
    for i in dsel[1:]:
        tgt = np.minimum(tgt, cons[i]["target"])
        region |= cons[i]["region"]
    sd_rest = cons[0]["sd"].copy()
    n_rest = cons[0]["n"].copy()
    delta = np.minimum(np.where(region, tgt - sd_rest, 0.0), 0.0)

    # --- 边界渐隐（壳上测地距离） ------------------------------------------------
    Wt = np.zeros(len(Vin), bool)
    Wt[region] = True
    rim = np.zeros(len(Vin), bool)
    for v in np.flatnonzero(region):
        if np.any(~Wt[nbl[v]]):
            rim[v] = True
    if rim.any():
        geo = geodesic(np.arange(len(Vin)), nbl, Vin, rim)
        w = np.where(region, np.clip(geo / max(a.fade, 1e-9), 0.0, 1.0), 0.0)
        w = np.where(rim, 1.0, w)                  # 边界上不留 0，靠 Laplacian 兜平滑
    else:
        w = Wt.astype(float)
    delta *= np.nan_to_num(w, nan=0.0)

    # --- 平滑（只在区域内外都算，外侧 delta=0 天然形成过渡） ---------------------
    delta = np.minimum(laplace(delta, nbl, a.smooth, np.ones(len(Vin), bool)), 0.0)

    # --- 逐轮精确收口：只在静置态量（见模块注释 3），摆位态的约束只参与定目标 ------
    V = Vin + n_rest * delta[:, None]
    hist = []
    s0 = states[0]
    for it in range(a.iters):
        sqb = hm.SurfaceQuery(s0["bodyV"], s0["bodyT"])
        sd_now, _cp, _n, _ti = sqb.signed_parity(V)
        need = np.where(region, np.minimum(0.0, tgt - sd_now), 0.0)
        need = np.maximum(need, np.minimum(0.0, a.floor - sd_now))   # 不许陷进皮
        bad = need < -1e-9
        hist.append(dict(iter=it, fixed=int(bad.sum()), worst_mm=float(need.min() * 1000)))
        print("PASS %d: 收口 %d 顶点，最深 %.3f mm" % (it, int(bad.sum()), need.min() * 1000))
        if not bad.any():
            break
        V = V + n_rest * np.where(region, need, 0.0)[:, None]

    # --- 读数 ------------------------------------------------------------------
    disp = np.linalg.norm(V - Vin, axis=1)
    mv = disp > 1e-6
    per_state = {}
    sqb = hm.SurfaceQuery(s0["bodyV"], s0["bodyT"])
    sd_now, _cp, _n, _ti = sqb.signed_parity(V)
    d_out_now, sd_outer_now, _n4, _c4 = TriQuery(s0["outV"], s0["outT"]).signed(V)
    offrim_now = ~cons[0]["above"]
    over = (cons[0]["allowed"] < np.inf) & (sd_now > cons[0]["allowed"] + 1e-6)
    reg0 = d_out_now < a.reach
    out0 = reg0 & offrim_now & (sd_outer_now > -a.margin)
    per_state["rest(after)"] = dict(
        verts_in_outer_reach=int(reg0.sum()),
        still_beyond_allowed=int(over.sum()),
        worst_over_mm=float((sd_now - cons[0]["allowed"])[over].max() * 1000) if over.any() else 0.0,
        verts_outside_outer=int(out0.sum()),
        worst_outside_outer_mm=float(max(0.0, sd_outer_now[reg0 & offrim_now].max() + a.margin) * 1000)
        if (reg0 & offrim_now).any() else 0.0,
        sd_min_mm=float(sd_now.min() * 1000),
        sd_p01_mm=float(np.percentile(sd_now, 1) * 1000),
        sink_verts=int((sd_now < -1e-4).sum()),
        dist_to_outer_min_mm=float(d_out_now.min() * 1000))
    # 其余状态的读数是**输入几何**的约束余量：修好后的摆位态要靠外部重蒙皮后重新评估
    for c, s in zip(cons[1:], states[1:]):
        ov = (c["allowed"] < np.inf) & (c["sd"] > c["allowed"] + 1e-6)
        per_state["%s(before)" % s["tag"]] = dict(
            verts_in_outer_reach=int(c["region"].sum()),
            still_beyond_allowed=int(ov.sum()),
            worst_over_mm=float((c["sd"] - c["allowed"])[ov].max() * 1000) if ov.any() else 0.0,
            verts_outside_outer=int((c["region"] & ~c["above"] & (c["sd_outer"] > -a.margin)).sum()),
            worst_outside_outer_mm=float(max(0.0, c["sd_outer"][c["region"] & ~c["above"]].max()
                                             + a.margin) * 1000)
            if (c["region"] & ~c["above"]).any() else 0.0,
            sd_min_mm=float(c["sd"].min() * 1000),
            sd_p01_mm=float(np.percentile(c["sd"], 1) * 1000),
            sink_verts=int((c["sd"] < -1e-4).sum()),
            dist_to_outer_min_mm=float(c["d_out"].min() * 1000))

    # 区域标签：主导骨分档（可选，只用于读数）
    labels = {}
    if a.skeleton and "bone_indices" in d_in and "weights" in d_in and os.path.isfile(a.skeleton):
        W = np.asarray(d_in["weights"], np.float64)
        I = np.asarray(d_in["bone_indices"], np.int64)
        bones = json.load(open(a.skeleton, encoding="utf-8")).get("bones", [])
        for v in np.flatnonzero(mv):
            b = bones[int(I[v, int(np.argmax(W[v]))])] if bones else "?"
            if "toes" in b:
                z = "趾"
            elif "foot" in b:
                z = "跟/足弓"
            else:
                z = "踝/外件口带"
            labels.setdefault(z, []).append(int(v))

    rep = dict(tool="cloth_inner_fit", version=1,
               params=dict(margin_mm=a.margin * 1000, floor_mm=a.floor * 1000,
                           reach_mm=a.reach * 1000, fade_mm=a.fade * 1000,
                           smooth=a.smooth, iters=a.iters, collar_cut_mm=a.collar_cut * 1000,
                           states=[s["tag"] for s in states], drive=drive),
               counts=dict(verts=int(len(Vin)), region=int(region.sum()), moved=int(mv.sum())),
               displacement=stat(disp[mv]),
               by_region={k: stat(disp[np.array(v)]) for k, v in labels.items()},
               per_state=per_state, passes=hist,
               inputs={k: os.path.abspath(getattr(a, k)) for k in
                       ("inner", "outer", "body", "inner_posed", "outer_posed", "body_posed")
                       if getattr(a, k)})

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    out = {k: d_in[k] for k in d_in.files}
    out["positions"] = V
    out["normals"] = hm.vertex_normals(V, Tin)
    np.savez(a.out, **out)
    os.makedirs(os.path.dirname(os.path.abspath(a.report)), exist_ok=True)
    json.dump(rep, open(a.report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print("FIT> 移动 %d/%d 顶点（区域 %d） 位移 p50 %.3f / p95 %.3f / max %.3f mm"
          % (mv.sum(), len(Vin), region.sum(), rep["displacement"].get("p50_mm", 0),
             rep["displacement"].get("p95_mm", 0), rep["displacement"].get("max_mm", 0)))
    for k, v in rep["by_region"].items():
        print("     %-10s n=%-4d p50 %5.2f p95 %5.2f max %5.2f mm"
              % (k, v["n"], v.get("p50_mm", 0), v.get("p95_mm", 0), v.get("max_mm", 0)))
    for k, v in per_state.items():
        print("     [%s] 区域 %d  仍超壁 %d 顶点(最深 %.2f mm)  顶点在外件外 %d(最深 %.2f mm)"
              "  sd_min %+.2f mm"
              % (k, v["verts_in_outer_reach"], v["still_beyond_allowed"], v["worst_over_mm"],
                 v["verts_outside_outer"], v["worst_outside_outer_mm"], v["sd_min_mm"]))
    print("FIT> wrote %s" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
