# -*- coding: utf-8 -*-
"""扫描原版饰品库：每件"带 DynamicBone 的蒙皮件"的骨链覆盖半径。

背景（docs/parts/27-挂点-饰品与配饰.md）：后裙第一次做物理版失败，根因不是权重算法，是**骨链覆盖体积包不住网格**。
被就近塌到中轴根骨的顶点在静止时看不出来（bindpose 原样送回），DynamicBone 一动就整片甩开。

所以选模板不能用"看着像"来定，要用一个数：
    d(v) = |顶点世界坐标 − 该顶点主骨世界坐标|
模板自己的网格一定是对的，它的 d 分布就是这个骨架的**覆盖容忍度**；把我们的网格套上去，
d 分布若远差于模板自身，就是不合格，不必等进游戏看冒烟。

输出每个件一行：顶点数、骨数、DB 数、骨链 x/z 跨度、d 的 p50/p95/max。

用法:
  python tools/acc_skirt_scan.py                         # 扫 abdata/chara/ao_*.unity3d
  python tools/acc_skirt_scan.py --glob "abdata/chara/*.unity3d"
  python tools/acc_skirt_scan.py --only ao_neck_01       # 只报某个包的细节（列/层）
"""
import argparse
import glob
import os
import struct
import sys

import numpy as np
import UnityPy

ROOT = "D:/game_copy/HC/abdata"

# Unity VertexChannel format -> (bytes, numpy 读法)
FMT = {
    0: (4, "f"),    # Float32
    1: (2, "f"),    # Float16（下面单独处理）
    2: (1, "B"),    # Color (UNorm8x4)
    3: (1, "B"),    # UNorm8
    4: (1, "b"),    # SNorm8
    5: (2, "H"),    # UNorm16
    6: (2, "h"),    # SNorm16
    7: (1, "B"),    # UInt8
    8: (1, "b"),    # SInt8
    9: (2, "H"),    # UInt16
    10: (4, "I"),   # UInt32
    11: (4, "i"),   # SInt32
}

# 关心的通道：0 位置 / 1 法线 / 4 uv0 / 12 blendWeights / 13 blendIndices
WANT = {0: "pos", 1: "nrm", 4: "uv0", 12: "w", 13: "i"}


def quat_mat(q):
    x, y, z, w = q
    n = x * x + y * y + z * z + w * w
    if n < 1e-12:
        return np.eye(3)
    s = 2.0 / n
    return np.array([
        [1 - s * (y * y + z * z), s * (x * y - z * w), s * (x * z + y * w)],
        [s * (x * y + z * w), 1 - s * (x * x + z * z), s * (y * z - x * w)],
        [s * (x * z - y * w), s * (y * z + x * w), 1 - s * (x * x + y * y)],
    ])


def local_matrix(t):
    p = np.array([t["m_LocalPosition"][k] for k in "xyz"], float)
    r = np.array([t["m_LocalRotation"][k] for k in "xyzw"], float)
    s = np.array([t["m_LocalScale"][k] for k in "xyz"], float)
    M = np.eye(4)
    M[:3, :3] = quat_mat(r) @ np.diag(s)
    M[:3, 3] = p
    return M


def read_channels(mesh_tree):
    """按 m_Channels 解顶点流。返回 {名字: ndarray}。

    stream 起点按 16 字节对齐累加（原版 40n/8n/28n 恰好整除；顶点数变了必须显式对齐，
    见 docs/parts/27-挂点-饰品与配饰.md 坑表第 27 条）。stride 由该 stream 内各通道的最大 offset+size 反推。
    """
    vd = mesh_tree.get("m_VertexData") or {}
    chans = vd.get("m_Channels") or []
    n = int(vd.get("m_VertexCount") or 0)
    raw = vd.get("m_DataSize")
    if isinstance(raw, str):
        raw = raw.encode("latin-1")
    raw = bytes(raw or b"")
    if n == 0 or not raw:
        return {}

    used = [(ci, c) for ci, c in enumerate(chans) if int(c.get("dimension") or 0) > 0]
    stride = {}
    for ci, c in used:
        d = int(c["dimension"])
        sz = FMT.get(int(c.get("format") or 0), (4, "f"))[0]
        st = int(c.get("stream") or 0)
        end = int(c.get("offset") or 0) + d * sz
        stride[st] = max(stride.get(st, 0), end)
    base, acc = {}, 0
    for st in sorted(stride):
        base[st] = acc
        acc = (acc + stride[st] * n + 15) & ~15
    if acc > len(raw):
        # 没有 stream 间 padding 的包（累计长度刚好）：退回紧排
        base, acc = {}, 0
        for st in sorted(stride):
            base[st] = acc
            acc += stride[st] * n

    out = {}
    for ci, c in used:
        name = WANT.get(ci)
        if name is None:
            continue
        d = int(c["dimension"])
        st = int(c.get("stream") or 0)
        sz, code = FMT.get(int(c.get("format") or 0), (4, "f"))
        arr = np.zeros((n, d), float)
        for v in range(n):
            off = base[st] + v * stride[st] + int(c.get("offset") or 0)
            if off + d * sz > len(raw):
                continue
            arr[v] = struct.unpack_from("<%d%s" % (d, code), raw, off)
        out[name] = arr
    return out


def scan_one(path, detail=False):
    env = UnityPy.load(path)
    go_name, tr_tree, go_tr = {}, {}, {}
    for o in env.objects:
        n = o.type.name
        if n == "GameObject":
            go_name[o.path_id] = o.read_typetree().get("m_Name")
        elif n in ("Transform", "RectTransform"):
            d = o.read_typetree()
            tr_tree[o.path_id] = d
            go_tr[(d.get("m_GameObject") or {}).get("m_PathID")] = o.path_id

    def tr_go(tr):
        d = tr_tree.get(tr)
        return (d.get("m_GameObject") or {}).get("m_PathID") if d else None

    def world(tr):
        M = np.eye(4)
        chain, p = [], tr
        while p and p in tr_tree:
            chain.append(tr_tree[p])
            p = (tr_tree[p].get("m_Father") or {}).get("m_PathID")
        for d in reversed(chain):
            M = M @ local_matrix(d)
        return M

    # DynamicBone：MonoBehaviour 里带 m_Particles / m_Damping 的
    dbs = []
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        d = o.read_typetree()
        # 注意：HC 用的 DynamicBone 是"运行时生成粒子"的旧版，typetree 里**没有** m_Particles，
        # 只有 m_Root + m_Damping 那一族参数。别拿 m_Particles 当判据。
        if "m_Damping" in d and "m_Root" in d:
            dbs.append({
                "root": (d.get("m_Root") or {}).get("m_PathID"),
                "n": int(d.get("m_EndLength") is not None),
                "damp": d.get("m_Damping"),
                "stiff": d.get("m_Stiffness"),
                "elastic": d.get("m_Elasticity"),
                "colliders": len(d.get("m_Colliders") or []),
            })
    if not dbs:
        return []

    rows = []
    for o in env.objects:
        if o.type.name != "SkinnedMeshRenderer":
            continue
        t = o.read_typetree()
        gopid = (t.get("m_GameObject") or {}).get("m_PathID")
        mesh_o = next((x for x in env.objects
                       if x.path_id == (t.get("m_Mesh") or {}).get("m_PathID")), None)
        if mesh_o is None:
            continue
        mt = mesh_o.read_typetree()
        ch = read_channels(mt)
        if "pos" not in ch or "w" not in ch or "i" not in ch:
            continue
        P = ch["pos"]
        Wt, Ii = ch["w"], ch["i"].astype(int)

        bones = [(b or {}).get("m_PathID") for b in (t.get("m_Bones") or [])]
        bw = np.array([world(b)[:3, 3] for b in bones if b in tr_tree] or [[0, 0, 0]])
        if len(bw) != len(bones):
            continue

        Mnode = world(go_tr.get(gopid)) if gopid in go_tr else np.eye(4)
        Pw = (np.hstack([P, np.ones((len(P), 1))]) @ Mnode.T)[:, :3]

        # 主骨 = 权重最大的那一个；到主骨的距离就是骨链的覆盖误差
        dom = np.argmax(Wt, axis=1)
        # blendIndices 是骨表下标；越界说明数据异常
        dom = np.clip(dom, 0, len(bones) - 1)
        pick = np.take_along_axis(Ii, dom[:, None], axis=1)[:, 0]
        valid = (pick >= 0) & (pick < len(bones))
        d = np.linalg.norm(Pw - bw[np.clip(pick, 0, len(bones) - 1)], axis=1)

        rows.append({
            "pkg": os.path.basename(path),
            "go": go_name.get(gopid) or "?",
            "mesh": mt.get("m_Name"),
            "verts": len(P),
            "bones": len(bones),
            "dbs": len(dbs),
            "dbn": sum(x["n"] for x in dbs),
            "coll": sum(x["colliders"] for x in dbs),
            "bx": (float(bw[:, 0].min()), float(bw[:, 0].max())),
            "bz": (float(bw[:, 2].min()), float(bw[:, 2].max())),
            "by": (float(bw[:, 1].min()), float(bw[:, 1].max())),
            "mx": (float(Pw[:, 0].min()), float(Pw[:, 0].max())),
            "mz": (float(Pw[:, 2].min()), float(Pw[:, 2].max())),
            "p50": float(np.percentile(d, 50)) * 1000,
            "p95": float(np.percentile(d, 95)) * 1000,
            "max": float(d.max()) * 1000,
            "bad": int((d > 0.20).sum()),
            "valid": int(valid.sum()),
        })
        if detail:
            print("  -- %s  verts=%d bones=%d" % (rows[-1]["go"], len(P), len(bones)))
            names = [go_name.get(tr_go(b)) for b in bones]
            print("     bones:", ", ".join(names[:40]))
            for k, x in enumerate(dbs):
                print("     DB%d n=%d damp=%s stiff=%s elastic=%s colliders=%d"
                      % (k, x["n"], x["damp"], x["stiff"], x["elastic"], x["colliders"]))
            print("     bone bbox x %.3f~%.3f  y %.3f~%.3f  z %.3f~%.3f"
                  % (bw[:, 0].min(), bw[:, 0].max(), bw[:, 1].min(), bw[:, 1].max(),
                     bw[:, 2].min(), bw[:, 2].max()))
            print("     mesh bbox x %.3f~%.3f  z %.3f~%.3f"
                  % (Pw[:, 0].min(), Pw[:, 0].max(), Pw[:, 2].min(), Pw[:, 2].max()))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--glob", default="chara/ao_*.unity3d")
    ap.add_argument("--only", default="")
    ap.add_argument("--min-dbs", type=int, default=1, help="只报 DB 数 >= 这个值的件")
    a = ap.parse_args()

    paths = sorted(glob.glob(os.path.join(ROOT, a.glob)))
    if a.only:
        paths = [p for p in paths if a.only in os.path.basename(p)]
    print("SCAN> %d bundles" % len(paths))
    rows = []
    for p in paths:
        try:
            rows.extend(scan_one(p, detail=bool(a.only)))
        except Exception as e:  # noqa: BLE001
            print("  !! %s: %s" % (os.path.basename(p), e))
    rows = [r for r in rows if r["dbs"] >= a.min_dbs]
    rows.sort(key=lambda r: -r["p95"])
    hdr = "%-26s %-24s %5s %5s %4s %6s %-15s %-17s %6s %6s %6s %5s" % (
        "package", "renderer", "verts", "bones", "DB", "pts", "bone x", "bone z", "p50", "p95", "max", ">200")
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        print("%-26s %-24s %5d %5d %4d %6d %6.2f %+6.2f %6.3f %+6.3f %6.1f %6.1f %6.1f %5d" % (
            r["pkg"], (r["go"] or "")[:24], r["verts"], r["bones"], r["dbs"], r["dbn"],
            r["bx"][0], r["bx"][1], r["bz"][0], r["bz"][1], r["p50"], r["p95"], r["max"], r["bad"]))
    if not rows:
        print("(none)")
        return
    best = min(rows, key=lambda r: r["p95"])
    print("\nSCAN> 覆盖最准（p95 最小）: %s / %s  p95=%.1f mm max=%.1f mm"
          % (best["pkg"], best["go"], best["p95"], best["max"]))
    wide = max(rows, key=lambda r: r["bx"][1] - r["bx"][0])
    print("SCAN> 骨链最宽:            %s / %s  x %.3f~%.3f (%.3f m)"
          % (wide["pkg"], wide["go"], wide["bx"][0], wide["bx"][1], wide["bx"][1] - wide["bx"][0]))


if __name__ == "__main__":
    main()
