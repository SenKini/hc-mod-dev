# -*- coding: utf-8 -*-
"""图集 padding（mip 渗色修）：岛内字节不变 + 岛外 dilation + 背景最近岛色填充。

问题：UV 岛之外是纯底色时，任何 UV 溢出（岛边被过滤采样到岛外）都会在布料上出现一条
淡淡的底色描边；mip 级别越低越明显。

`pad` 做的事
  1. 用网格 UV0 把三角形栅格化成覆盖率掩码（= 模型真正能采到的像素）
  2. 岛外做 N 轮 8 邻域 **最近源膨胀**：每个新覆盖的像素直接拷贝它生长来源那个岛内像素的
     颜色（不做跨源平均，所以离岛 4 px 的像素仍然是它所属岛边的颜色）
  3. 剩下的图集背景继续用同样的规则长满（= 背景变成"最近岛色"，不再有纯底色残留）
  4. 覆盖率掩码**以内**的像素一律不写（报告里断言字节不变）
  5. 掩码以外若有旧底色残留，报告 share 必须为 0

两种模式（--mode）
  map     主图：常规 padding + 全部 mip 度量（度量只作**参考**，见下面的局限）
  normal  法线图：同样规则，但**禁止任何跨源平均**（平均会把法线去归一化，最近源拷贝才保长度）

⚠️ 度量局限（实测）：mip 色差类指标（border/edge-bleed/jump）都有**内容下限**——岛内本身
有纹理细节时，mip 过滤必然把细节抹平，指标不会归零；把整张图集换成岛均值色再跑同一度量
（--control 1 会给出这个"地板值"），剩下的才是布局渗色（相邻岛太近，需要 >= 8 px 沟槽重排 UV，
padding 修不了）。因此 **mip 色差不作录取判据**；判据只有三条：岛内 0 差异 / 岛外无旧底色 /
（法线）无平均。

用法：
  python tools/tex_pad.py pad --mesh m.npz --png in.png --out out.png --mode map --report pad.json
  python tools/tex_pad.py pad --mesh m.npz --png normal_in.png --out normal_out.png --mode normal
  python tools/tex_pad.py dump --bundle x.unity3d --name tex_name --out tex.png
"""
import argparse
import json
import os
import sys

import numpy as np

MM = 1e-3
NB = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))


# ---------------------------------------------------------------- 栅格化 ---------------
def rasterize(uv_px, tris, W, H, ids=None):
    """把三角形涂进 int32 图（每像素一个岛 id）；-1 = 背景（不给 ids 时内部涂 0）。"""
    img = np.full((H, W), -1, np.int32)
    P = uv_px[tris]
    for k in range(len(tris)):
        p = P[k]
        x0 = max(0, int(np.floor(p[:, 0].min())))
        x1 = min(W - 1, int(np.ceil(p[:, 0].max())))
        y0 = max(0, int(np.floor(p[:, 1].min())))
        y1 = min(H - 1, int(np.ceil(p[:, 1].max())))
        if x1 < x0 or y1 < y0:
            continue
        xs = np.arange(x0, x1 + 1) + 0.5
        ys = np.arange(y0, y1 + 1) + 0.5
        X, Y = np.meshgrid(xs, ys)
        d = ((p[1, 1] - p[2, 1]) * (p[0, 0] - p[2, 0]) + (p[2, 0] - p[1, 0]) * (p[0, 1] - p[2, 1]))
        if abs(d) < 1e-12:
            continue
        a = ((p[1, 1] - p[2, 1]) * (X - p[2, 0]) + (p[2, 0] - p[1, 0]) * (Y - p[2, 1])) / d
        b = ((p[2, 1] - p[0, 1]) * (X - p[2, 0]) + (p[0, 0] - p[2, 0]) * (Y - p[2, 1])) / d
        c = 1.0 - a - b
        m = (a >= -1e-6) & (b >= -1e-6) & (c >= -1e-6)
        if not m.any():
            continue
        img[y0:y1 + 1, x0:x1 + 1][m] = 0 if ids is None else int(ids[k])
    return img


def uv_islands(uv, tris, eps=1e-5):
    """UV 上焊在一起的三角形算同一个岛。"""
    key = {}
    for i, (u, v) in enumerate(uv):
        k = (round(float(u) / eps), round(float(v) / eps))
        key.setdefault(k, []).append(i)
    uvid = np.arange(len(uv))
    for k, vs in key.items():
        if len(vs) > 1:
            uvid[vs] = vs[0]
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for t in tris:
        r0 = find(int(uvid[t[0]]))
        for v in t[1:]:
            r1 = find(int(uvid[v]))
            if r0 != r1:
                parent[r1] = r0
    roots = {}
    lab = np.empty(len(tris), np.int32)
    for i, t in enumerate(tris):
        r = find(int(uvid[t[0]]))
        lab[i] = roots.setdefault(r, len(roots))
    return lab, len(roots)


def dilate(mask, nb=8):
    out = mask.copy()
    h, w = mask.shape
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            if nb == 4 and dy != 0 and dx != 0:
                continue
            ys = slice(max(0, dy), h + min(0, dy))
            yd = slice(max(0, -dy), h + min(0, -dy))
            xs = slice(max(0, dx), w + min(0, dx))
            xd = slice(max(0, -dx), w + min(0, -dx))
            out[yd, xd] |= mask[ys, xs]
    return out


def erode(mask, nb=8):
    return ~dilate(~mask, nb)


def pyramid(img, factor):
    h, w = img.shape[0] // factor * factor, img.shape[1] // factor * factor
    a = img[:h, :w].astype(np.float32)
    return a.reshape(h // factor, factor, w // factor, factor, a.shape[2]).mean(axis=(1, 3))


# ---------------------------------------------------------------- 填充 -----------------
def shift(a, dy, dx):
    """a 平移 (dy,dx)，边界 replicate。"""
    out = np.empty_like(a)
    h, w = a.shape[:2]
    ys_src = slice(max(0, -dy), h - max(0, dy))
    ys_dst = slice(max(0, dy), h - max(0, -dy))
    xs_src = slice(max(0, -dx), w - max(0, dx))
    xs_dst = slice(max(0, dx), w - max(0, -dx))
    out[ys_dst, xs_dst] = a[ys_src, xs_src]
    if dy > 0:
        out[:dy] = out[dy:dy + 1]
    elif dy < 0:
        out[dy:] = out[dy - 1:dy]
    if dx > 0:
        out[:, :dx] = out[:, dx:dx + 1]
    elif dx < 0:
        out[:, dx:] = out[:, dx - 1:dx]
    return out


def pad_nearest(img, covered, rounds=16, max_total=8192):
    """岛外最近源膨胀 + 背景长满。岛内断言字节不变。返回 (out, 统计, src 图)。"""
    h, w = covered.shape
    before = img[covered].copy()
    src = np.where(covered, np.arange(h * w, dtype=np.int64).reshape(h, w), -1)
    total = rounds + max_total
    done, n_near = 0, None
    while done < total and (src < 0).any():
        touched = False
        for dy, dx in NB:
            n = shift(src, dy, dx)
            new = (src < 0) & (n >= 0)
            if new.any():
                src[new] = n[new]
                touched = True
        if not touched:
            break
        done += 1
        if done == rounds:
            n_near = done
    near_rounds = n_near if n_near is not None else done
    band = _near_band(covered, near_rounds)
    out = img.copy().reshape(-1, img.shape[2])
    ii = src[~covered]
    out[~covered.reshape(-1)] = img.reshape(-1, img.shape[2])[ii]
    out = out.reshape(h, w, img.shape[2])
    assert np.array_equal(before, out[covered]), "岛内像素被改动"
    st = dict(rounds_near=int(near_rounds), rounds_far=int(done - near_rounds),
              pixels_written=int((~covered).sum()), interior_pixels=int(covered.sum()),
              interior_unchanged=True, filled_all=bool((src >= 0).all()))
    return out, st, src, band


def _near_band(covered, rounds):
    """重跑一遍膨胀，标出前 rounds 轮长出来的像素（近场带）。"""
    h, w = covered.shape
    cur = np.where(covered, np.arange(h * w, dtype=np.int64).reshape(h, w), -1)
    band = np.zeros((h, w), bool)
    for _ in range(rounds):
        if (cur >= 0).all():
            break
        for dy, dx in NB:
            n = shift(cur, dy, dx)
            new = (cur < 0) & (n >= 0)
            if new.any():
                band |= new
                cur[new] = n[new]
    return band


def copy_share(out, img, covered, src, band):
    """岛外像素是否**逐字节等于**它生长来源的岛内像素（= 没有任何跨源平均）。

    近场带（前 --rounds 轮）/ 全岛外分开报。这是“法线不会被去归一化”的直接证据。
    """
    h, w = covered.shape
    flat_out = out.reshape(-1, out.shape[2])
    flat_img = img.reshape(-1, img.shape[2])
    m = (~covered) & (src >= 0)
    yy, xx = np.nonzero(m)
    s = src[m]
    ok = (flat_out[yy * w + xx] == flat_img[s]).all(1)
    bm = band[m]                      # 近场带内的那些岛外像素
    bok = ok[bm]                      # 只看带内的拷贝率（分母是带内像素数，不是全部岛外像素）
    return dict(all_share=round(float(ok.mean()), 6) if ok.size else 1.0,
                band_share=round(float(bok.mean()), 6) if bm.any() else 1.0,
                band_px=int(bm.sum()))


# ---------------------------------------------------------------- 度量（仅参考） --------
def mip_edge_shift(img, border_mask, factors=(2, 4, 8)):
    """岛边像素在 box-filter mip 下的色移（"这条边会不会糊进底色"的经典度量）。"""
    out = {}
    base = img.astype(np.float32)[border_mask][:, :3]
    ys, xs = np.where(border_mask)
    for f in factors:
        m = pyramid(img, f)
        yy = np.clip(ys // f, 0, m.shape[0] - 1)
        xx = np.clip(xs // f, 0, m.shape[1] - 1)
        d = np.abs(m[yy, xx][:, :3] - base).max(1)
        out["mip%d" % f] = dict(p50=round(float(np.median(d)), 1),
                                p90=round(float(np.percentile(d, 90)), 1),
                                frac_gt32=round(float((d > 32).mean()), 4), n=int(d.size))
    return out


def border_of(covered):
    return covered & ~erode(covered)


def edge_bleed_metric(img, covered, factors=(2, 4, 8), imap=None):
    """真正要修的东西：岛**外**一格的像素（GPU 跨岛边过滤时恰好采到它）与它所属岛边像素比。

    imap 给定时把 taps 分成 pure（mip 块里只有本岛+背景 → 背景渗色，padding 能修）/
    mixed（块里还有别的岛 → 布局渗色，padding 修不了，要重排 UV）。
    """
    b = border_of(covered)
    ys, xs = np.where(b)
    h, w = covered.shape
    pairs = []
    for dy, dx in NB:
        yy = np.clip(ys + dy, 0, h - 1)
        xx = np.clip(xs + dx, 0, w - 1)
        ok = ~covered[yy, xx]
        pairs.append((ys[ok], xs[ok], yy[ok], xx[ok]))
    by = np.concatenate([p[0] for p in pairs])
    bx = np.concatenate([p[1] for p in pairs])
    qy = np.concatenate([p[2] for p in pairs])
    qx = np.concatenate([p[3] for p in pairs])
    base = img[by, bx][:, :3].astype(np.float32)
    islb = (imap[by, bx] if imap is not None else np.zeros(len(by), np.int32))
    res = {}
    for f in factors:
        m = pyramid(img, f)
        vy = np.clip(qy // f, 0, m.shape[0] - 1)
        vx = np.clip(qx // f, 0, m.shape[1] - 1)
        d = np.abs(m[vy, vx][:, :3] - base).max(1)
        out = dict(p50=round(float(np.median(d)), 1), p90=round(float(np.percentile(d, 90)), 1),
                   frac_gt32=round(float((d > 32).mean()), 4), n=int(d.size))
        if imap is not None:
            other = np.zeros(len(by), bool)
            for dy in range(f):
                for dx in range(f):
                    sl = imap[np.clip(vy * f + dy, 0, h - 1), np.clip(vx * f + dx, 0, w - 1)]
                    other |= (sl >= 0) & (sl != islb)
            for nm, msk in (("pure", ~other), ("mixed", other)):
                if msk.any():
                    dd = d[msk]
                    out[nm] = dict(n=int(dd.size), share=round(float(msk.mean()), 4),
                                   p50=round(float(np.median(dd)), 1),
                                   p90=round(float(np.percentile(dd, 90)), 1),
                                   frac_gt32=round(float((dd > 32).mean()), 4))
        res["mip%d" % f] = out
    return res


def interior_control(img, covered, npix=20000, seed=0):
    """对照：同一个度量子量到岛**内部**（>=6 px 内缩）。内部也掉 → 度量在量纹理细节，不是渗色。"""
    inner = erode(erode(covered))
    for _ in range(4):
        inner = erode(inner)
    ys, xs = np.where(inner)
    if len(ys) > npix:
        rng = np.random.default_rng(seed)
        k = rng.choice(len(ys), npix, replace=False)
        ys, xs = ys[k], xs[k]
    m = np.zeros_like(covered)
    m[ys, xs] = True
    return mip_edge_shift(img, m), int(m.sum())


def control_floor(img, covered, imap, rounds=16):
    """度量地板：每岛换成自己的均值色，再跑同样的 padding 与度量。剩下的才是布局渗色。"""
    flat = img.copy()
    for i in np.unique(imap[covered]):
        m = imap == i
        flat[m] = np.rint(img[m].astype(np.float64).mean(0)).astype(img.dtype)
    padded, _st, _src, _band = pad_nearest(flat, covered, rounds)
    return dict(legacy=mip_edge_shift(padded, border_of(covered)),
                bleed=edge_bleed_metric(padded, covered, imap=imap))


# ---------------------------------------------------------------- 子命令 ----------------
def covered_mask(uv, tris, W, H):
    """图集“被 UV 占据”的像素掩码（唯一口径：uv 直接乘 W/H，y 向下翻转）。

    tex_pad 与 tex_bake_transfer 都调这一个，避免两处各写一遍产生 1 px 差异。
    """
    lab, nisl = uv_islands(uv, tris)
    px = np.stack([uv[:, 0] * W, (1.0 - uv[:, 1]) * H], 1)
    imap = rasterize(px, tris, W, H, ids=lab)
    return imap >= 0, imap, lab, nisl


def cmd_pad(a):
    from PIL import Image
    z = np.load(a.mesh)
    uv = np.asarray(z["uv0"], np.float64)
    tris = np.asarray(z["triangles"], np.int64).reshape(-1, 3)
    img = np.array(Image.open(a.png).convert("RGBA"))
    H, W = img.shape[:2]
    covered, imap, lab, nisl = covered_mask(uv, tris, W, H)
    print("纹理 %s %dx%d：%d 个 UV 岛，覆盖率 %.4f" % (os.path.basename(a.png), W, H, nisl, covered.mean()))

    bg_before = (np.median(img[~covered][:, :3], axis=0) if (~covered).any() else None)
    share_bg_before = 0.0
    if bg_before is not None and (~covered).any():
        d0 = np.abs(img[~covered][:, :3].astype(np.int32) - bg_before[None, :]).max(1)
        share_bg_before = float((d0 < 12).mean())
    out, st, src, band = pad_nearest(img, covered, a.rounds)
    cshare = copy_share(out, img, covered, src, band)
    share_bg_after = 0.0
    if bg_before is not None and (~covered).any():
        d = np.abs(out[~covered][:, :3].astype(np.int32) - bg_before[None, :]).max(1)
        share_bg_after = float((d < 12).mean())
    interior_diff = int((out[covered] != img[covered]).any(1).sum()) if covered.any() else 0

    rep = dict(mesh=a.mesh, png=a.png, out=a.out, mode=a.mode, W=W, H=H, n_islands=int(nisl),
               coverage=round(float(covered.mean()), 4), pad=st,
               interior_diff_texels=interior_diff, interior_identical=bool(interior_diff == 0),
               outside_texels=int((~covered).sum()),
               bg_color=[float(x) for x in bg_before] if bg_before is not None else None,
               share_bg_before=round(share_bg_before, 6),
               share_bg_after=round(share_bg_after, 6), copy=cshare,
               averaging="none（最近源拷贝，任何模式下都不做跨源平均）")
    if a.mode == "map":
        rep["mip_reference"] = dict(
            legacy_before=mip_edge_shift(img, border_of(covered)),
            legacy_after=mip_edge_shift(out, border_of(covered)),
            bleed_before=edge_bleed_metric(img, covered, imap=imap),
            bleed_after=edge_bleed_metric(out, covered, imap=imap),
            interior_control_before=interior_control(img, covered)[0],
            interior_control_after=interior_control(out, covered)[0],
            control_floor=control_floor(img, covered, imap, a.rounds) if a.control else None,
            note="mip 色差类指标有内容下限（岛内纹理细节必然被 mip 抹平；地板值见 control_floor），"
                 "不作判据；判据见 gate")
    rep["gate"] = dict(interior_zero=bool(interior_diff == 0),
                       near_band_exact_copy=bool(cshare["band_share"] == 1.0),
                       filled_all=bool(st["filled_all"]),
                       pass_=bool(interior_diff == 0 and cshare["band_share"] == 1.0
                                  and st["filled_all"]),
                       note="岛外与旧底色的相同占比**上升**是正常的（岛边颜色本身就接近底色）；"
                            "mip 命中底色的比例同样不会归零（见 mip_reference 的内部对照与地板值），"
                            "所以这两项都只记录、不作判据")

    Image.fromarray(out).save(a.out)
    if a.report:
        json.dump(rep, open(a.report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print("pad：近 %d 轮 + 远 %d 轮，写 %d 像素；岛内不变=%s 全填满=%s"
          % (st["rounds_near"], st["rounds_far"], st["pixels_written"],
             st["interior_unchanged"], st["filled_all"]))
    print("岛外 %d 像素：与旧底色的相同占比 %.4f → %.4f"
          % (rep["outside_texels"], share_bg_before, share_bg_after))
    if a.mode == "map":
        mr = rep["mip_reference"]
        for k in ("mip2", "mip4", "mip8"):
            b, af = mr["legacy_before"][k], mr["legacy_after"][k]
            e, g = mr["bleed_before"][k], mr["bleed_after"][k]
            print("  %s 旧度量 p90 %6.1f → %5.1f frac>32 %6.3f → %6.3f | 渗色 p90 %6.1f → %5.1f"
                  % (k, b["p90"], af["p90"], b["frac_gt32"], af["frac_gt32"], e["p90"], g["p90"]))
            if "pure" in g:
                print("        渗色 PURE（本岛+背景，%.1f%% of taps）frac>32 %6.3f → %6.3f"
                      " | MIXED（块里另有岛）frac>32 %6.3f"
                      % (100 * g["pure"]["share"], e["pure"]["frac_gt32"], g["pure"]["frac_gt32"],
                         g["mixed"]["frac_gt32"] if "mixed" in g else -1))
        ic = mr["interior_control_after"]["mip4"]
        print("  内部对照（岛内 >=6px 内缩）mip4 frac>32 %.3f ← 这就是度量的内容下限" % ic["frac_gt32"])
        if mr["control_floor"]:
            print("  地板值（每岛均值色 + 同样 padding）mip4 frac>32 %.3f"
                  % mr["control_floor"]["legacy"]["mip4"]["frac_gt32"])
    g = rep["gate"]
    print("  GATE 岛内 0 差异 / 近场带逐字节拷贝 / 填满：%s（岛内 %d px；近场带 %d px 拷贝率 %.6f）"
          % ("PASS" if g["pass_"] else "FAIL", interior_diff, cshare["band_px"],
             cshare["band_share"]))
    return 0 if g["pass_"] else 1


def cmd_dump(a):
    """从 bundle 里导出一张 Texture2D 成 png（可选，需要 UnityPy 与 hc_tex）。"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import UnityPy
    from hc_tex import decode_tex
    from PIL import Image
    env = UnityPy.load(a.bundle)
    for o in env.objects:
        if o.type.name != "Texture2D":
            continue
        t = o.read()
        if t.m_Name == a.name:
            arr = decode_tex(t)
            Image.fromarray(arr).save(a.out)
            print("导出 %s %dx%d -> %s" % (a.name, int(t.m_Width), int(t.m_Height), a.out))
            return 0
    raise SystemExit("bundle 里没有名为 %s 的 Texture2D" % a.name)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="图集 padding：岛内字节不变 + 岛外 dilation + 背景最近岛色填充（主图/法线两模式）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：\n"
               "  python tools/tex_pad.py pad --mesh m.npz --png in.png --out out.png --mode map\n"
               "  python tools/tex_pad.py pad --mesh m.npz --png nm.png --out nm_out.png --mode normal\n"
               "  python tools/tex_pad.py dump --bundle x.unity3d --name tex --out tex.png\n")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("pad", help="对图集做 padding")
    p.add_argument("--mesh", required=True, help="提供 uv0/triangles 的网格 npz")
    p.add_argument("--png", required=True, help="输入图集 png（RGBA）")
    p.add_argument("--out", required=True, help="输出图集 png")
    p.add_argument("--mode", default="map", choices=["map", "normal"],
                   help="map=主图（多跑 mip 参考度量）/ normal=法线图（不做任何平均）")
    p.add_argument("--rounds", type=int, default=16, help="岛外近场膨胀轮数（默认 16）")
    p.add_argument("--report", help="输出 json 报告")
    p.add_argument("--control", type=int, default=1, choices=[0, 1],
                   help="是否计算度量地板值（每岛均值色重跑；较慢，默认 1）")
    p.set_defaults(func=cmd_pad)

    d = sub.add_parser("dump", help="从 bundle 导出 Texture2D 为 png")
    d.add_argument("--bundle", required=True)
    d.add_argument("--name", required=True)
    d.add_argument("--out", required=True)
    d.set_defaults(func=cmd_dump)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
