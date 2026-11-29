# -*- coding: utf-8 -*-
"""后裙物理版 v2：把模板骨链**搬到裙片上**再蒙皮（v1 的失败点就在这里）。

v1（acc_rig_skirt.py）假设骨架不动、只重烘 bindpose。对窄布片成立，对后裙不成立：
模板三条链在 x=−0.09/0/+0.09、z≈−0.08，后裙网格却张到 x=±0.334、z 到 −0.489，
于是 48% 顶点被就近塌到 `joint02_00`——而它正是 DynamicBone 的 m_Root，运行时**自己不动**。
一半裙片被链拽着摆、一半钉死，就是那版"冒烟"的尖刺。

v2 做四件不同的事：

  1. **搬骨**。三条链 joint01/02/03 的每一节，按"该层裙片在弧上的分位质心"重新落位，
     让骨链躺在网格里而不是网格外。骨的 local rotation 保持原值，只算 local position
     （逐级重算父的世界矩阵，从 _00 往 _04 推）。
  2. **不用 DB root 当挂点**。`_00` 层是 m_Root 自身（不动），只用来钉住裙腰；
     摆动权重全落在 `_01.._04`。
  3. **权重按几何参数化**：方位 u = θ/θ95（θ = atan2(x, −z)，后裙全在背后半环）
     × 层 t = (y_top−y)/(y_top−y_bot)×4。每顶点 2 列 × 2 层 = 4 槽，正好吃满 4 bone 上限，
     且权重在空间上连续——这是不撕的充要条件。
  4. **实测覆盖误差**。搬完之后逐顶点算"到主骨距离"，>0.20 m 立刻告警；
     v1 那个数是中位 137 / p95 281 mm，v2 的目标是 p95 < 100 mm。

用法:
  python tools/acc_rig_skirt2.py --template D:/game_copy/HC/abdata/chara/ao_neck_01.unity3d \
      --prefab p_acs_neck_reaper00 --fit work/acc2/后裙_place_waist.json \
      --chains joint01,joint02,joint03 --out work/acc2/后裙_phys.unity3d \
      --ab-name chara/MOD/hanabi/acc/hanabi_backskirt02.unity3d \
      --prefab-new p_acs_waist_hanabi03 \
      --container-dir assets/illgames/assetbundle/chara_jm/acessory/mod/hanabi_backskirt02
"""
import argparse
import copy
import json
import os
import shutil
import struct
import sys

import numpy as np
import UnityPy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acc_rig_skirt import calc_normals, local_matrix, quat_mat  # noqa: E402

# 摆动权重落在 _01.._04；_00 是 DynamicBone 的 m_Root，运行时不动，只钉裙腰
LEVELS_SWING = 4


def mat_to_tt(M):
    return {"e%d%d" % (r, c): float(M[r, c]) for r in range(4) for c in range(4)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", required=True)
    ap.add_argument("--prefab", required=True)
    ap.add_argument("--fit", required=True)
    ap.add_argument("--uv-from", default="",
                    help="UV 来源 json（键 uv0）。place json 里的 uv0 通常是全 0——"
                         "UV 是烘图集时单独产出的，必须从这里读，否则贴图全采样到 (0,0)")
    ap.add_argument("--chains", default="joint01,joint02,joint03")
    ap.add_argument("--mode", default="single", choices=("single", "fan"),
                    help="single=单列纵向（默认，同层只一根骨，横向不会撕）; "
                         "fan=三列扇形（横向更贴合，但同层内骨距 0.5 m，摆幅不一致就撕）")
    ap.add_argument("--levels", type=int, default=5, help="每条链的节数（含 _00）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--ab-name", required=True)
    ap.add_argument("--prefab-new", required=True)
    ap.add_argument("--container-dir", required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    fit = json.load(open(a.fit, encoding="utf-8"))
    P = np.array(fit["positions"], float)
    UV = np.array(fit["uv0"], float)
    if a.uv_from:
        UV = np.array(json.load(open(a.uv_from, encoding="utf-8"))["uv0"], float)
        if len(UV) != len(P):
            sys.exit("uv-from has %d uv, fit has %d verts" % (len(UV), len(P)))
        print("RIG2> uv from %s: u %.3f~%.3f  v %.3f~%.3f" % (
            os.path.basename(a.uv_from), UV[:, 0].min(), UV[:, 0].max(),
            UV[:, 1].min(), UV[:, 1].max()))
    T = [tuple(int(x) for x in t) for t in fit["triangles"]]
    n = len(P)

    env = UnityPy.load(a.template)
    go_obj, go_name, tr_tree, go_to_tr, tr_obj = {}, {}, {}, {}, {}
    for o in env.objects:
        if o.type.name == "GameObject":
            d = o.read_typetree()
            go_obj[o.path_id] = o
            go_name[o.path_id] = d.get("m_Name")
        elif o.type.name in ("Transform", "RectTransform"):
            d = o.read_typetree()
            tr_tree[o.path_id] = d
            tr_obj[o.path_id] = o
            go_to_tr[(d.get("m_GameObject") or {}).get("m_PathID")] = o.path_id

    def tr_gopid(pid):
        d = tr_tree.get(pid)
        return (d.get("m_GameObject") or {}).get("m_PathID") if d else None

    def name_of_tr(pid):
        return go_name.get(tr_gopid(pid))

    root_pid = next((pid for pid, nm2 in go_name.items() if nm2 == a.prefab), None)
    if root_pid is None:
        sys.exit("prefab %r not found" % a.prefab)
    root_tr = go_to_tr[root_pid]
    print("RIG2> prefab %r  root transform %s" % (a.prefab, root_tr))

    def accum(tr_pid):
        """世界矩阵（包内绝对，含 _00 之上的 nc / N_move / reaper01）。"""
        M = np.eye(4)
        chain, p = [], tr_pid
        while p and p in tr_tree:
            chain.append(tr_tree[p])
            p = (tr_tree[p].get("m_Father") or {}).get("m_PathID")
        for d in reversed(chain):
            M = M @ local_matrix(d)
        return M

    def write_tr(pid, d):
        tr_tree[pid] = d
        tr_obj[pid].save_typetree(d)

    # ---- 1. 归零模板的"摆位节点"（nc 带 (0,−0.003,−0.025)），否则整件再挪一次
    gadget = []
    for pid in tr_tree:
        nm2 = name_of_tr(pid) or ""
        if pid == root_tr or nm2.startswith(("joint", "j_", "ef")):
            continue
        lp = tr_tree[pid]["m_LocalPosition"]
        if abs(lp["x"]) + abs(lp["y"]) + abs(lp["z"]) > 1e-9:
            gadget.append((nm2, (lp["x"], lp["y"], lp["z"])))
            d = dict(tr_tree[pid])
            d["m_LocalPosition"] = {"x": 0.0, "y": 0.0, "z": 0.0}
            write_tr(pid, d)
    for nm2, lp in gadget:
        print("RIG2> zero gadget node %r (was %s)" % (nm2, tuple(round(v, 4) for v in lp)))

    # ---- 2. 网格节点相对 prefab root 的变换 -> 顶点搬到 root 空间
    # 模板包里常有**两套同名骨架 + 共用一个 mesh**（ao_neck_01 就是）。
    # 必须只认 root 子树里那个 SMR：另一套的 m_Bones 不同，bindpose 对不上，
    # 会表现为"静止就偏 0.25 m、转骨却不动"。
    subtree = {root_tr}
    changed = True
    while changed:
        changed = False
        for pid, d in tr_tree.items():
            if pid in subtree:
                continue
            if (d.get("m_Father") or {}).get("m_PathID") in subtree:
                subtree.add(pid)
                changed = True
    smr = None
    for o in env.objects:
        if o.type.name != "SkinnedMeshRenderer":
            continue
        t = o.read_typetree()
        gopid = (t.get("m_GameObject") or {}).get("m_PathID")
        if go_to_tr.get(gopid) not in subtree:
            continue
        mid = (t.get("m_Mesh") or {}).get("m_PathID")
        mo = next((x for x in env.objects if x.path_id == mid and x.type.name == "Mesh"), None)
        if mo is None:
            continue
        mt = mo.read_typetree()
        if mt["m_VertexData"]["m_VertexCount"] == 0:
            continue
        smr = o
        break
    if smr is None:
        sys.exit("no SkinnedMeshRenderer under prefab %r" % a.prefab)
    print("RIG2> subtree %d transforms, picked SMR %s" % (len(subtree), smr.path_id))
    st = smr.read_typetree()
    mo = next((x for x in env.objects
               if x.path_id == (st.get("m_Mesh") or {}).get("m_PathID") and x.type.name == "Mesh"), None)
    mt = mo.read_typetree()
    mesh_go = (st.get("m_GameObject") or {}).get("m_PathID")
    M_node = accum(go_to_tr[mesh_go])
    inv_root = np.linalg.inv(accum(root_tr))
    M_rel = inv_root @ M_node
    print("RIG2> mesh %r  verts %d  bones %d  mesh-node rel root %s"
          % (mt.get("m_Name"), mt["m_VertexData"]["m_VertexCount"], len(st["m_Bones"]),
             np.round(M_rel, 4).tolist()))
    Pm = (np.hstack([P, np.ones((n, 1))]) @ np.linalg.inv(M_rel).T)[:, :3]

    # ---- 3. 把三条链搬到裙片上
    bone_pids = [(b or {}).get("m_PathID") for b in st["m_Bones"]]
    bone_names = [name_of_tr(b) for b in bone_pids]
    bidx = {}
    for i, nm2 in enumerate(bone_names):
        bidx.setdefault(nm2, i)

    chains = [c.strip() for c in a.chains.split(",") if c.strip()]
    levels = a.levels
    for c in chains:
        for k in range(levels):
            if "%s_%02d" % (c, k) not in bidx:
                sys.exit("bone %r missing (have %s)" % ("%s_%02d" % (c, k), bone_names))

    y_top, y_bot = float(Pm[:, 1].max()), float(Pm[:, 1].min())
    span = max(1e-9, y_top - y_bot)
    # 层边界：0 = 裙腰（钉死），逐级往下到裙摆
    y_level = [y_top - span * k / (levels - 1) for k in range(levels)]
    theta = np.degrees(np.arctan2(Pm[:, 0], -Pm[:, 2]))
    th_scale = float(np.percentile(np.abs(theta), 95)) or 1.0
    print("RIG2> y %.3f~%.3f  layers %s" % (y_top, y_bot, [round(v, 3) for v in y_level]))
    print("RIG2> theta(atan2(x,-z)) %+.1f~%+.1f deg  scale(p95) %.1f" % (
        theta.min(), theta.max(), th_scale))

    # 每条链在这个层的方位：θ 的 8% / 50% / 92% 分位处的局部质心
    frac = np.linspace(0.08, 0.92, len(chains)) if len(chains) > 1 else [0.5]
    drive = chains[len(chains) // 2] if a.mode == "single" else None
    if a.mode == "single":
        # 单列：整片裙按 y 分层挂到**一条**垂链上。同一层内所有顶点共用一根骨，
        # 层内是刚体变换 —— 横向剪切（翻面/尖刺的唯一来源）在结构上不可能发生。
        print("RIG2> mode single: 只驱动 %s 一条链，其余骨保留但权重为 0" % drive)
    for k in range(levels):
        hi = y_top if k == 0 else y_level[k - 1]
        lo = y_level[k]
        m = (Pm[:, 1] <= hi) & (Pm[:, 1] >= lo)
        if m.sum() < 8:                      # 层太薄就用邻近区间
            c0 = 0.5 * (hi + lo)
            m = np.abs(Pm[:, 1] - c0) <= span * 0.12
        sub, th = Pm[m], theta[m]
        if a.mode == "single":
            # x 强制 0：后裙是左右对称的背后半环，弧心在中轴。用 median 会在样本少的
            # 底层被拽偏（layer4 曾偏到 +0.155），骨链歪着摆，穿腿风险更大。
            target = np.array([0.0, y_level[k], float(np.median(sub[:, 2]))])
            name = "%s_%02d" % (drive, k)
            trpid = next(bone_pids[i] for i, nm2 in enumerate(bone_names) if nm2 == name)
            d = dict(tr_tree[trpid])
            Wp = accum((d.get("m_Father") or {}).get("m_PathID"))
            lp = (np.linalg.inv(Wp) @ np.array([target[0], target[1], target[2], 1.0]))[:3]
            old = d["m_LocalPosition"]
            d["m_LocalPosition"] = {"x": float(lp[0]), "y": float(lp[1]), "z": float(lp[2])}
            write_tr(trpid, d)
            print("RIG2> %-11s layer%d n=%4d  (%+.3f,%+.3f,%+.3f) -> (%+.3f,%+.3f,%+.3f)"
                  % (name, k, int(m.sum()), old["x"], old["y"], old["z"],
                     target[0], target[1], target[2]))
            continue
        for ci, c in enumerate(chains):
            q = frac[ci] if len(chains) > 1 else 0.5
            tq = np.percentile(th, q * 100)
            pick = np.argsort(np.abs(th - tq))[:max(6, len(th) // 14)]
            target = np.median(sub[pick], axis=0)
            if k > 0:                        # 保证链是往下走的，别往回折
                target[1] = min(target[1], y_level[k])
            name = "%s_%02d" % (c, k)
            trpid = None
            for i, nm2 in enumerate(bone_names):
                if nm2 == name:
                    trpid = bone_pids[i]
                    break
            d = dict(tr_tree[trpid])
            Wp = accum((d.get("m_Father") or {}).get("m_PathID"))
            lp = (np.linalg.inv(Wp) @ np.array([target[0], target[1], target[2], 1.0]))[:3]
            old = d["m_LocalPosition"]
            d["m_LocalPosition"] = {"x": float(lp[0]), "y": float(lp[1]), "z": float(lp[2])}
            write_tr(trpid, d)
            if k in (0, levels - 1):
                print("RIG2> %-11s layer%d  %s -> world (%+.3f, %+.3f, %+.3f)" % (
                    name, k,
                    "(%+.3f,%+.3f,%+.3f)" % (old["x"], old["y"], old["z"]),
                    target[0], target[1], target[2]))

    # ---- 4. 搬完后的骨世界位置（相对 root）
    bone_pos = np.array([accum(b)[:3, 3] for b in bone_pids])
    # bindpose 必须按搬完的骨架重烘：B = inverse(M_bone)
    new_bind = [mat_to_tt(np.linalg.inv(accum(b))) for b in bone_pids]
    old_bind = mt.get("m_BindPose") or []
    drift = (max(abs(float(old_bind[i]["e%d%d" % (r, c)]) - new_bind[i]["e%d%d" % (r, c)])
                 for i in range(len(new_bind)) for r in range(4) for c in range(4))
             if len(old_bind) == len(new_bind) else None)
    mt["m_BindPose"] = new_bind
    print("RIG2> bindpose rebaked (%d bones, max delta vs template %s)"
          % (len(new_bind), "n/a" if drift is None else "%.3f" % drift))

    # ---- 5. 权重
    #    single：只按层，2 槽（相邻两节）—— 同层同骨
    #    fan   ：方位 u × 层 t 双线性，4 槽
    u = np.clip(theta / th_scale, -1.0, 1.0)
    t = np.clip((y_top - Pm[:, 1]) / span, 0.0, 1.0) * (levels - 1)
    u_pos = (np.array([-1.0, 0.0, 1.0]) if len(chains) == 3
             else np.linspace(-1.0, 1.0, len(chains)))

    W = np.zeros((n, 4))
    I = np.zeros((n, 4), dtype=np.int64)
    for v in range(n):
        t0 = min(int(np.floor(t[v])), levels - 2)
        f = float(t[v] - t0)
        if a.mode == "single":
            pairs = [(bidx["%s_%02d" % (drive, t0)], 1.0 - f),
                     (bidx["%s_%02d" % (drive, t0 + 1)], f)]
        else:
            # 方位：三角基
            cw = np.maximum(0.0, 1.0 - np.abs(u[v] - u_pos))
            if cw.sum() <= 1e-9:
                cw[np.argmin(np.abs(u[v] - u_pos))] = 1.0
            cw = cw / cw.sum()
            pairs = []
            for ci in np.nonzero(cw > 1e-6)[0]:
                for li, lw in ((t0, 1.0 - f), (t0 + 1, f)):
                    w = float(cw[ci]) * lw
                    if w <= 1e-6:
                        continue
                    # _00 是 DB root，不动；摆动权重从这里开始往下
                    pairs.append((bidx["%s_%02d" % (chains[int(ci)], li)], w))
        pairs.sort(key=lambda x: -x[1])
        pairs = [p for p in pairs if p[1] > 1e-6][:4]
        s = sum(p[1] for p in pairs) or 1.0
        for k, (bi, w) in enumerate(pairs):
            W[v, k] = w / s
            I[v, k] = bi

    dom = I[np.arange(n), W.argmax(1)]
    dd = np.linalg.norm(Pm - bone_pos[dom], axis=1)

    # 真正的撕裂判据：一条三角形边的两端若挂在**两条各自独立模拟的骨链**上，
    # 摆幅差会把这条边直接拉开（v1 就是这样翻面变黑的）。父子骨 / 同骨之间的相对
    # 位移由骨链自身结构保证，不会撕。这里数"跨链边"。
    par_tr = {pid: (tr_tree[pid].get("m_Father") or {}).get("m_PathID") for pid in tr_tree}
    edge_bad = 0
    for ia, ib, ic in T:
        for u1, u2 in ((ia, ib), (ib, ic), (ic, ia)):
            b1, b2 = bone_pids[dom[u1]], bone_pids[dom[u2]]
            if b1 == b2 or par_tr.get(b1) == b2 or par_tr.get(b2) == b1:
                continue
            edge_bad += 1
    print("RIG2> cross-chain edges: %d / %d  (相邻顶点挂在无父子关系的两根骨上)" % (
        edge_bad, len(T) * 3))
    print("RIG2> weights: mean slots %.2f  zero %d" % ((W > 0).sum(1).mean(), int((W.sum(1) <= 0).sum())))
    print("RIG2> vertex->dominant-bone: median %.1f mm  p95 %.1f mm  max %.1f mm  (>200mm: %d)"
          % (np.median(dd) * 1000, np.percentile(dd, 95) * 1000, dd.max() * 1000, int((dd > 0.20).sum())))
    cnt = np.bincount(dom, minlength=len(bone_pids))
    top = cnt.argmax()
    print("RIG2> most-used bone: %s %d/%d" % (bone_names[top], cnt[top], n))
    for i, nm2 in enumerate(bone_names):
        if cnt[i] and (nm2.startswith("joint")):
            print("        %-11s %4d verts" % (nm2, cnt[i]))
    if a.mode == "fan" and (dd > 0.20).sum() > n * 0.02:
        print("RIG2> WARNING 扇形的同层骨间距过大，摆幅不一致就会撕（换 --mode single）")
    if edge_bad > len(T) * 0.001:
        print("RIG2> WARNING 存在跨链边，动起来会撕")
    if a.dry_run:
        worst = np.argsort(-dd)[:12]
        print("RIG2> worst verts (y / theta / layer / dom / dist):")
        for v in worst:
            print("        v%-5d y%+.3f th%+.1f u%+.2f t%.2f dom=%-11s d=%.0f mm"
                  % (v, Pm[v, 1], theta[v], u[v], t[v], bone_names[dom[v]], dd[v] * 1000))

    if a.dry_run:
        print("RIG2> dry-run, nothing written")
        return

    # ---- 6. 顶点流
    Nm = calc_normals(Pm, T)
    chans = [
        {"stream": 0, "offset": 0, "format": 0, "dimension": 3},
        {"stream": 0, "offset": 12, "format": 0, "dimension": 3},
        {"stream": 0, "offset": 24, "format": 0, "dimension": 4},
        {"stream": 0, "offset": 0, "format": 0, "dimension": 0},
        # UV 必须是 format=0（float32×2 = 8 B）。模板这里是 format=1（half×2 = 4 B），
        # 若照抄 format=1 却按 8 B 写数据，Unity 会按 4 B 推进 —— stream2 的权重/索引
        # 整体错位，顶点被绑到随机骨上，进游戏就是裙摆下面一片黑色碎块。§12.9
        {"stream": 1, "offset": 0, "format": 0, "dimension": 2},
        {"stream": 0, "offset": 0, "format": 0, "dimension": 0},
        {"stream": 0, "offset": 0, "format": 0, "dimension": 0},
        {"stream": 0, "offset": 0, "format": 0, "dimension": 0},
        {"stream": 0, "offset": 0, "format": 0, "dimension": 0},
        {"stream": 0, "offset": 0, "format": 0, "dimension": 0},
        {"stream": 0, "offset": 0, "format": 0, "dimension": 0},
        {"stream": 0, "offset": 0, "format": 0, "dimension": 0},
        {"stream": 2, "offset": 0, "format": 0, "dimension": 4},
        {"stream": 2, "offset": 16, "format": 10, "dimension": 4},
    ]
    strides = {0: 40, 1: 8, 2: 32}

    def align16(x):
        return (x + 15) & ~15

    base, acc = {}, 0
    for s in sorted(strides):
        base[s] = acc
        acc = align16(acc + strides[s] * n)
    buf = bytearray(acc)
    for v in range(n):
        vals = {0: tuple(Pm[v]), 1: tuple(Nm[v]), 2: (1.0, 1.0, 1.0, 1.0),
                4: tuple(UV[v]), 12: tuple(W[v]), 13: tuple(int(x) for x in I[v])}
        for ci, c in enumerate(chans):
            d = c["dimension"]
            if d == 0:
                continue
            p = base[c["stream"]] + v * strides[c["stream"]] + c["offset"]
            if c["format"] == 0:
                struct.pack_into("<%df" % d, buf, p, *vals[ci])
            elif c["format"] == 10:
                struct.pack_into("<%dI" % d, buf, p, *vals[ci])
            else:
                sys.exit("unsupported format")
    # ---- 6.5 用 Unity 的规则反推一遍起点，必须与我们写入的位置完全一致
    #   Unity 只信 m_Channels：stride = Σ(dimension × 该 format 的字节数)，每段之后 16 对齐。
    #   声明和数据一旦差一个字节，后面所有流全部错位；而"我们的读取器"如果照抄同一个错
    #   假设就会双双通过（上一版就是这样瞒过了静止偏差和五视图两道验收）。
    CH_SIZE = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4, 11: 4}
    unity_stride = {}
    for c in chans:
        if c["dimension"] == 0:
            continue
        if c["format"] not in CH_SIZE:
            sys.exit("channel %r: unknown format %d" % (c, c["format"]))
        unity_stride[c["stream"]] = (unity_stride.get(c["stream"], 0)
                                     + c["dimension"] * CH_SIZE[c["format"]])
    u_off, u_base = 0, {}
    for s in sorted(unity_stride):
        u_base[s] = u_off
        u_off = align16(u_off + unity_stride[s] * n)
    bad = {s: (u_base[s], base[s]) for s in base if u_base[s] != base[s]}
    print("RIG2> layout check: unity_stride=%s  unity_base=%s  ours=%s  %s"
          % (unity_stride, u_base, base, "MISMATCH %s" % bad if bad else "OK"))
    if bad:
        sys.exit("vertex stream layout mismatch: 声明与实际写入不一致，Unity 会读错权重")
    if align16(u_off) != len(buf):
        sys.exit("dataSize mismatch: unity expects %d, we wrote %d" % (align16(u_off), len(buf)))

    aabb = {"m_Center": {"x": float((Pm[:, 0].min() + Pm[:, 0].max()) / 2),
                         "y": float((Pm[:, 1].min() + Pm[:, 1].max()) / 2),
                         "z": float((Pm[:, 2].min() + Pm[:, 2].max()) / 2)},
            "m_Extent": {"x": float((Pm[:, 0].max() - Pm[:, 0].min()) / 2),
                         "y": float((Pm[:, 1].max() - Pm[:, 1].min()) / 2),
                         "z": float((Pm[:, 2].max() - Pm[:, 2].min()) / 2)}}
    vd = mt["m_VertexData"]
    vd["m_Channels"] = chans
    vd["m_DataSize"] = bytes(buf)
    vd["m_VertexCount"] = n
    mt["m_StreamData"] = {"offset": 0, "size": 0, "path": ""}
    mt["m_IndexBuffer"] = [b for t in T for b in struct.pack("<3H", *t)]
    mt["m_SubMeshes"] = [{"firstByte": 0, "indexCount": len(T) * 3, "topology": 0, "baseVertex": 0,
                          "firstVertex": 0, "vertexCount": n, "localAABB": aabb}]
    mt["m_LocalAABB"] = aabb
    mo.save_typetree(mt)
    print("RIG2> wrote %d verts / %d tris  %d B" % (n, len(T), len(buf)))

    # ---- 7. 组件 / 身份
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        d = o.read_typetree()
        if "rendNormal" not in d:
            continue
        if (d.get("m_GameObject") or {}).get("m_PathID") != root_pid:
            continue
        d["rendNormal"] = [{"m_FileID": 0, "m_PathID": smr.path_id}]
        d["rendAlpha"] = []
        d["rendHair"] = []
        for k in ("defColor01", "defColor02", "defColor03", "defColor04"):
            if k in d:
                d[k] = {"r": 1.0, "g": 1.0, "b": 1.0, "a": 1.0}
        o.save_typetree(d)
        print("RIG2> ChaAccessoryComponent rendNormal=[%s] defColor->white" % smr.path_id)

    abo = next(o for o in env.objects if o.type.name == "AssetBundle")
    ab = abo.read_typetree()
    ab["m_Name"] = a.ab_name
    ab["m_AssetBundleName"] = a.ab_name
    proto = copy.deepcopy((ab.get("m_Container") or [["", {}]])[0][1])
    proto["asset"] = {"m_FileID": 0, "m_PathID": root_pid}
    ab["m_Container"] = [["%s/%s.prefab" % (a.container_dir.rstrip("/"), a.prefab_new), proto]]
    abo.save_typetree(ab)
    g = go_obj[root_pid].read_typetree()
    g["m_Name"] = a.prefab_new
    go_obj[root_pid].save_typetree(g)
    print("RIG2> prefab -> %r  AB -> %r" % (a.prefab_new, a.ab_name))

    scratch = os.path.join("work", "acc", "_save2")
    os.makedirs(scratch, exist_ok=True)
    for f in os.listdir(scratch):
        if f.endswith(".unity3d"):
            os.remove(os.path.join(scratch, f))
    env.save(pack="lz4", out_path=scratch)
    made = [os.path.join(scratch, f) for f in os.listdir(scratch) if f.endswith(".unity3d")]
    if not made:
        sys.exit("save produced no bundle")
    made = max(made, key=os.path.getsize)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    shutil.copyfile(made, a.out)
    print("RIG2> saved %s (%d B)" % (a.out, os.path.getsize(a.out)))

    # ---- 8. 回读
    chk = UnityPy.load(a.out)
    mo2 = next(o for o in chk.objects if o.type.name == "Mesh")
    d = mo2.read_typetree()
    nn = d["m_VertexData"]["m_VertexCount"]
    raw = d["m_VertexData"]["m_DataSize"]
    back = np.array([struct.unpack_from("<3f", raw, i * 40) for i in range(nn)])
    off_w = ((40 * nn + 15) & ~15) + ((8 * nn + 15) & ~15)
    wsum = np.array([sum(struct.unpack_from("<4f", raw, off_w + i * 32)) for i in range(nn)])
    print("RIG2> verify verts %d pos err %.6f weight sum %.4f~%.4f"
          % (nn, np.abs(back - Pm).max(), wsum.min(), wsum.max()))


if __name__ == "__main__":
    main()
