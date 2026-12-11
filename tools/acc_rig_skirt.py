# -*- coding: utf-8 -*-
"""把一片布（后裙）蒙到**原版带物理骨的饰品骨链**上。

为什么走这条：HC 的配件槽（ao_waist / ao_neck …）不做"素体裙骨重定向"——全库 47 个 ao_*
包里，没有任何一个 SkinnedMeshRenderer 绑到 `cf_j_sk_*`（逐包扫过）。想让配件摆动，只能用
**原版配件自带的骨链 + DynamicBone**。所以挑一个形状最接近的原版件做骨架模板：

    ao_neck_01 / p_acs_neck_reaper00（"reaper" = 长袍下摆）
        三条链 joint01/02/03_00..04，每节 ~0.21 m，总长 0.84 m —— 和后裙的长度几乎一样；
        三个 DynamicBone 分别挂在三条链的根上（damp 0.4 / stiff 0.2 / elastic 0.005）。

骨架本身不动，所以 bindpose 可以原样保留。工具做四件事：

  1. 把网格顶点 / UV / 索引换成新的布片；
  2. 按 **列（左/中/右）× 层（5 节骨）** 生成权重，每顶点最多 4 槽；
  3. 重建顶点流（pos/normal/color/uv0/blendWeights/blendIndices）；
  4. 换掉包的身份（内部 AB 名、container、prefab 名），避免和别的 mod 撞名（docs/parts/27-挂点-饰品与配饰.md）。

用法:
  python tools/acc_rig_skirt.py --template D:/game_copy/HC/abdata/chara/ao_neck_01.unity3d \
      --prefab p_acs_neck_reaper00 --fit work/acc2/后裙_place_waist.json \
      --cols joint01,joint02,joint03 --out work/acc2/后裙_rig.unity3d \
      --ab-name chara/MOD/hanabi/acc/hanabi_backskirt01.unity3d \
      --prefab-new p_acs_waist_hanabi02 \
      --container-dir assets/illgames/assetbundle/chara_jm/acessory/mod/hanabi_backskirt01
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


def calc_normals(P, T):
    N = np.zeros((len(P), 3))
    for a, b, c in T:
        fn = np.cross(P[b] - P[a], P[c] - P[a])
        N[a] += fn
        N[b] += fn
        N[c] += fn
    ln = np.linalg.norm(N, axis=1)
    ln[ln < 1e-12] = 1.0
    return N / ln[:, None]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", required=True)
    ap.add_argument("--prefab", required=True)
    ap.add_argument("--fit", required=True)
    ap.add_argument("--cols", default="joint01,joint02,joint03")
    ap.add_argument("--levels", type=int, default=5)
    ap.add_argument("--out", required=True)
    ap.add_argument("--ab-name", required=True)
    ap.add_argument("--prefab-new", required=True)
    ap.add_argument("--container-dir", required=True)
    a = ap.parse_args()

    fit = json.load(open(a.fit, encoding="utf-8"))
    P = np.array(fit["positions"], float)
    UV = np.array(fit["uv0"], float)
    T = [tuple(int(x) for x in t) for t in fit["triangles"]]
    n = len(P)

    env = UnityPy.load(a.template)
    go_obj, go_name = {}, {}          # go pid -> object / name
    tr_tree = {}                      # tr pid -> typetree
    go_to_tr = {}                     # go pid -> (tr pid, tree)
    for o in env.objects:
        if o.type.name == "GameObject":
            d = o.read_typetree()
            go_obj[o.path_id] = o
            go_name[o.path_id] = d.get("m_Name")
        elif o.type.name in ("Transform", "RectTransform"):
            d = o.read_typetree()
            tr_tree[o.path_id] = d
            go_to_tr[(d.get("m_GameObject") or {}).get("m_PathID")] = (o.path_id, d)

    def tr_gopid(tr_pid):
        d = tr_tree.get(tr_pid)
        return (d.get("m_GameObject") or {}).get("m_PathID") if d else None

    def name_of_go(gopid):
        return go_name.get(gopid)

    # ---- prefab root
    root_pid = next((pid for pid, nm2 in go_name.items() if nm2 == a.prefab), None)
    if root_pid is None:
        sys.exit("prefab %r not found" % a.prefab)
    root_tr_pid = go_to_tr[root_pid][0]
    print("RIG> prefab %r  root transform %s" % (a.prefab, root_tr_pid))

    # ---- 子树
    subtree = {root_tr_pid}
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
        gopid = (o.read_typetree().get("m_GameObject") or {}).get("m_PathID")
        if gopid in go_to_tr and go_to_tr[gopid][0] in subtree:
            smr = o
            break
    if smr is None:
        sys.exit("no SkinnedMeshRenderer under prefab %r" % a.prefab)
    st = smr.read_typetree()
    mesh_pid = (st.get("m_Mesh") or {}).get("m_PathID")
    mesh_obj = next((o for o in env.objects if o.path_id == mesh_pid and o.type.name == "Mesh"), None)
    if mesh_obj is None:
        sys.exit("mesh %s not found" % mesh_pid)
    mt = mesh_obj.read_typetree()
    print("RIG> mesh %r verts %d bones %d" % (mt.get("m_Name"), mt["m_VertexData"]["m_VertexCount"], len(st["m_Bones"])))

    # ---- 把 prefab 里的"摆位节点"归零。
    # 顶点是按挂点局部坐标给的（acc_place_body 的产物），模板在 root 与骨链之间还有一串
    # 摆位节点（n_acs_* / nc；实测 nc 带 (0,−0.003,−0.025)），会把整件再挪一次。归零后
    # 渲染位置 = 挂点 × 顶点坐标，和服装线摆放的结果一致。
    for pid in list(subtree):
        if pid == root_tr_pid:
            continue
        d = tr_tree[pid]
        gname = name_of_go(tr_gopid(pid)) or ""
        if gname.startswith("joint") or gname.startswith("j_") or gname.startswith("ef"):
            continue
        lp = d["m_LocalPosition"]
        if abs(lp["x"]) + abs(lp["y"]) + abs(lp["z"]) > 1e-9:
            print("RIG> zero gadget node %r (was %s)" % (gname, tuple(round(lp[k], 4) for k in "xyz")))
            d["m_LocalPosition"] = {"x": 0.0, "y": 0.0, "z": 0.0}
            tr_tree[pid] = d
            for o in env.objects:
                if o.type.name in ("Transform", "RectTransform") and o.path_id == pid:
                    o.save_typetree(d)
                    break

    # ---- 网格节点相对 prefab root 的累计变换
    def accum(tr_pid, stop):
        M = np.eye(4)
        path = []
        p = tr_pid
        while p and p != stop:
            d = tr_tree.get(p)
            if d is None:
                break
            path.append(d)
            p = (d.get("m_Father") or {}).get("m_PathID")
        for d in reversed(path):
            M = M @ local_matrix(d)
        return M

    M_node = accum(go_to_tr[st["m_GameObject"]["m_PathID"]][0], root_tr_pid)
    if not np.allclose(M_node, np.eye(4), atol=1e-6):
        print("RIG> mesh node matrix (rel. root): %s" % np.round(M_node, 4).tolist())
    Pm = (np.hstack([P, np.ones((n, 1))]) @ np.linalg.inv(M_node).T)[:, :3]

    # ---- 骨骼
    bone_names, bone_pos = [], []
    for b in st["m_Bones"]:
        trpid = (b or {}).get("m_PathID")
        gopid = tr_gopid(trpid)
        bone_names.append(name_of_go(gopid))
        bone_pos.append(accum(trpid, root_tr_pid)[:3, 3])
    bone_pos = np.array(bone_pos)
    bidx = {}
    for i, nm2 in enumerate(bone_names):
        bidx.setdefault(nm2, i)
    print("RIG> bones", bone_names)

    # bindpose 必须跟着"归零后的骨架"重算：Unity 的蒙皮是 p' = Σ w·(M_bone·B_bone)·p，
    # B = inverse(bind 姿态下的骨骼世界矩阵)。模板原来的 B 是按带 nc 偏移的姿态烘的，
    # nc 归零后必须重烘，否则整件会平移那 2.5 cm（静止姿态对不上挂点）。
    def mat_to_tt(M):
        return {"e%d%d" % (r, c): float(M[r, c]) for r in range(4) for c in range(4)}

    new_bind = []
    for b in st["m_Bones"]:
        W = accum((b or {}).get("m_PathID"), root_tr_pid)
        new_bind.append(mat_to_tt(np.linalg.inv(W)))
    drift = None
    old_bind = mt.get("m_BindPose") or []
    if len(old_bind) == len(new_bind):
        drift = max(abs(float(old_bind[i]["e%d%d" % (r, c)]) - new_bind[i]["e%d%d" % (r, c)])
                    for i in range(len(new_bind)) for r in range(4) for c in range(4))
    mt["m_BindPose"] = new_bind
    print("RIG> bindpose rebaked (%d bones, max delta vs template: %s)" % (
        len(new_bind), "n/a" if drift is None else "%.4f" % drift))

    cols = [c.strip() for c in a.cols.split(",") if c.strip()]
    chains = []
    for c in cols:
        head = c + "_00"
        if head not in bidx:
            sys.exit("chain head %r missing (bones: %s)" % (head, bone_names))
        ids = [bidx[head]]
        for k in range(1, a.levels):
            nm2 = "%s_%02d" % (c, k)
            if nm2 not in bidx:
                sys.exit("bone %r missing (bones: %s)" % (nm2, bone_names))
            ids.append(bidx[nm2])
        chains.append({"ids": ids, "x": float(bone_pos[ids[0]][0]), "ys": [float(bone_pos[i][1]) for i in ids]})
        print("RIG> chain %-8s x %+.4f  ys %s" % (c, bone_pos[ids[0]][0], [round(float(bone_pos[i][1]), 4) for i in ids]))

    ys_ref = chains[0]["ys"]
    xs = np.array([ch["x"] for ch in chains], float)
    order = np.argsort(xs)
    # 列中心：按 x 排序后均匀放到 [-1, 0, +1]（三列时正好与骨的真实 x 无关，取相对位置）
    us = np.zeros(len(chains))
    if len(chains) == 3:
        us[order[0]], us[order[1]], us[order[2]] = -1.0, 0.0, 1.0
    else:
        us[order] = np.linspace(-1.0, 1.0, len(chains))

    xmax = max(1e-6, float(np.max(np.abs(Pm[:, 0]))))
    uv_norm = np.clip(Pm[:, 0] / xmax, -1.0, 1.0)

    W = np.zeros((n, 4))
    I = np.zeros((n, 4), dtype=np.int64)
    for v in range(n):
        y = float(Pm[v, 1])
        if y >= ys_ref[0]:
            layers = [(0, 1.0)]
        else:
            j = len(ys_ref) - 2
            for k in range(len(ys_ref) - 1):
                if ys_ref[k + 1] <= y <= ys_ref[k]:
                    j = k
                    break
            span = ys_ref[j] - ys_ref[j + 1]
            t = 0.0 if abs(span) < 1e-9 else (y - ys_ref[j + 1]) / span
            t = max(0.0, min(1.0, t))
            layers = [(j, t), (j + 1, 1.0 - t)]
        # 列：间距 1 的三角基，最多两个非零
        cws = np.maximum(0.0, 1.0 - np.abs(uv_norm[v] - us))
        if cws.sum() <= 1e-9:
            cws[np.argmin(np.abs(uv_norm[v] - us))] = 1.0
        cws = cws / cws.sum()
        pairs = []
        for ci in np.nonzero(cws > 1e-6)[0]:
            for li, lw in layers:
                w = float(cws[ci]) * lw
                if w > 1e-6:
                    pairs.append((chains[int(ci)]["ids"][li], w))
        pairs.sort(key=lambda x: -x[1])
        pairs = pairs[:4]
        s = sum(p[1] for p in pairs) or 1.0
        for k, (bi, w) in enumerate(pairs):
            W[v, k] = w / s
            I[v, k] = bi

    print("RIG> weights mean slots %.2f  zero-weight verts %d" % ((W > 0).sum(1).mean(), int((W.sum(1) <= 0).sum())))

    # ---- 顶点流
    Nm = calc_normals(Pm, T)
    chans = [
        {"stream": 0, "offset": 0, "format": 0, "dimension": 3},
        {"stream": 0, "offset": 12, "format": 0, "dimension": 3},
        {"stream": 0, "offset": 24, "format": 0, "dimension": 4},
        {"stream": 0, "offset": 0, "format": 0, "dimension": 0},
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
    # Unity 的顶点流是按 stream 顺序拼接、每条 stream 起点 16 字节对齐的（原版 40n / 8n / 28n
    # 刚好都整除 16；n 变了就必须显式补 padding，否则读回时最后一条通道越界）。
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
                sys.exit("unsupported format %s on ch %d" % (c["format"], ci))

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
    mesh_obj.save_typetree(mt)
    print("RIG> wrote %d verts / %d tris  datasize %d  aabb %s" % (
        n, len(T), len(buf), [round(aabb["m_Center"][k], 4) for k in "xyz"]))

    # ---- 配件组件：渲染器列表必须是"本 prefab 自己的那一个渲染器"。
    # 模板里 rendNormal 可能挂着别的件的渲染器（reaper01 子树里的 SMR），游戏按这个列表
    # 决定渲染谁，多一个/少一个都会导致"列表里选得中但模型不出现"。defColor 也要抹成白，
    # 否则装配时会把模板的灰色写回材质颜色槽，直通化的贴图又被乘暗（docs/parts/27-挂点-饰品与配饰.md）。
    fixed_mb = 0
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
        fixed_mb += 1
        print("RIG> ChaAccessoryComponent: rendNormal = [%s]  defColor* -> white" % smr.path_id)
    if not fixed_mb:
        print("RIG> WARNING: no ChaAccessoryComponent on prefab root")

    # ---- 身份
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
    print("RIG> prefab %r -> %r  AB -> %r" % (a.prefab, a.prefab_new, a.ab_name))

    scratch = os.path.join("work", "acc", "_save")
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
    print("RIG> saved %s (%d B)" % (a.out, os.path.getsize(a.out)))

    # ---- 回读
    chk = UnityPy.load(a.out)
    mo = next(o for o in chk.objects if o.type.name == "Mesh")
    d = mo.read_typetree()
    vdd = d["m_VertexData"]
    nn = vdd["m_VertexCount"]
    raw = vdd["m_DataSize"]
    print("RIG> verify verts %d stride %d indices %d" % (nn, len(raw) // max(1, nn), len(d["m_IndexBuffer"]) // 2))
    back = np.array([struct.unpack_from("<3f", raw, i * 40) for i in range(nn)])
    print("RIG> verify pos max err %.6f" % np.abs(back - Pm).max())
    off_w = ((40 * nn + 15) & ~15) + ((8 * nn + 15) & ~15)
    wsum = np.array([sum(struct.unpack_from("<4f", raw, off_w + i * 32)) for i in range(nn)])
    print("RIG> verify weight sum min %.4f max %.4f" % (wsum.min(), wsum.max()))
    for o in chk.objects:
        if o.type.name == "AssetBundle":
            t = o.read_typetree()
            print("RIG> verify AB %r container %s" % (t.get("m_Name"), [k for k, _ in t.get("m_Container") or []]))


if __name__ == "__main__":
    main()
