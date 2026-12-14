# -*- coding: utf-8 -*-
"""检验"后裙是否真的绑在物理骨上"：把骨链转一下，看网格跟不跟。

做法就是 Unity 的蒙皮公式：p' = Σ w_i · (M_i · B_i) · p
    M_i = 骨骼当前世界矩阵（prefab 根空间，由 Transform 链算）
    B_i = mesh 自带的 bindpose
静止姿态下 M_i·B_i 应为单位阵；转动某几节骨后，顶点必须跟着弯。若权重没写对，
这里会显示"骨头动了、网格不动"。

用法:
  python tools/acc_pose_check.py --bundle <饰品包> --mesh <mesh名> --bone joint02_01 --deg 25 \
      --out work/acc2/后裙_pose.npz
"""
import argparse
import os
import sys

import numpy as np
import UnityPy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acc_rig_skirt import local_matrix, quat_mat  # noqa: E402


def bind_mat(d):
    return np.array([[d["e%d%d" % (r, c)] for c in range(4)] for r in range(4)], float)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--prefab", default="", help="只认这个 prefab 下的渲染器（包里可能有共用同一 mesh 的另一个 prefab）")
    ap.add_argument("--bone", action="append", default=[], help="要旋转的骨名，可重复")
    ap.add_argument("--deg", type=float, default=25.0)
    ap.add_argument("--axis", default="x")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    env = UnityPy.load(a.bundle)
    go_name, tr_tree, go_to_tr = {}, {}, {}
    for o in env.objects:
        if o.type.name == "GameObject":
            go_name[o.path_id] = o.read_typetree().get("m_Name")
        elif o.type.name in ("Transform", "RectTransform"):
            d = o.read_typetree()
            tr_tree[o.path_id] = d
            go_to_tr[(d.get("m_GameObject") or {}).get("m_PathID")] = o.path_id

    def tr_name(pid):
        d = tr_tree.get(pid)
        return go_name.get((d.get("m_GameObject") or {}).get("m_PathID")) if d else None

    def ancestors(gopid):
        out = []
        q = go_to_tr.get(gopid)
        while q:
            d = tr_tree[q]
            out.append(go_name.get((d.get("m_GameObject") or {}).get("m_PathID")))
            q = (d.get("m_Father") or {}).get("m_PathID")
        return out

    smr = None
    for o in env.objects:
        if o.type.name == "SkinnedMeshRenderer":
            t = o.read_typetree()
            mid = (t.get("m_Mesh") or {}).get("m_PathID")
            mo = next((x for x in env.objects if x.path_id == mid and x.type.name == "Mesh"), None)
            if mo is None or mo.read_typetree().get("m_Name") != a.mesh:
                continue
            if a.prefab and a.prefab not in ancestors((t.get("m_GameObject") or {}).get("m_PathID")):
                continue
            smr = (o, t, mo)
            break
    if smr is None:
        sys.exit("SMR with mesh %r not found" % a.mesh)
    _, st, mo = smr
    mt = mo.read_typetree()

    # 顶点 / 权重 / 索引 —— 必须按 m_Channels 声明推导，不能硬编码 stride。
    # （上一版写死 40/8/32，写入器把 UV 当 8 字节、声明却是 half2(4 字节)，
    #   两边同时错、互相印证，离线全绿而游戏里权重整体错位。见 docs/parts/27-挂点-饰品与配饰.md）
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from mw.core.geom import layout, chan_val, norm_channels

    vd = mt["m_VertexData"]
    nn = vd["m_VertexCount"]
    raw = bytes(vd["m_DataSize"])
    ch = norm_channels(list(vd["m_Channels"]), len(raw), nn)
    offs, strides, total = layout(ch, nn)
    print("POSE> vertex layout strides=%s base=%s total=%d (data %d)  %s"
          % (strides, offs, total, len(raw), "OK" if total == len(raw) else "MISMATCH"))
    if total != len(raw):
        sys.exit("顶点流声明与数据长度不一致：Unity 会读错权重")
    P = chan_val(ch, 0, offs, strides, raw, nn)
    W = chan_val(ch, 12, offs, strides, raw, nn)
    I = chan_val(ch, 13, offs, strides, raw, nn).astype(np.int64)
    T = np.frombuffer(bytes(mt["m_IndexBuffer"]), dtype="<u2").reshape(-1, 3)

    bones = [(b or {}).get("m_PathID") for b in st["m_Bones"]]
    bnames = [tr_name(b) for b in bones]
    binds = [bind_mat(x) for x in mt["m_BindPose"]]
    print("POSE> verts %d  bones %d" % (nn, len(bones)))

    # 骨世界矩阵
    def world(pid, override=None):
        M = np.eye(4)
        path = []
        p = pid
        while p:
            d = dict(tr_tree[p])
            if override and p in override:
                d = override[p]
            path.append(d)
            p = (d.get("m_Father") or {}).get("m_PathID")
        for d in reversed(path):
            M = M @ local_matrix(d)
        return M

    def skin(override=None):
        Mm = np.zeros((len(bones), 4, 4))
        for i, b in enumerate(bones):
            Mm[i] = world(b, override) @ binds[i]
        out = np.zeros((nn, 3))
        for v in range(nn):
            acc = np.zeros(4)
            for k in range(4):
                if W[v, k] <= 0:
                    continue
                M = Mm[int(I[v, k])]
                acc[:3] += W[v, k] * (M[:3, :3] @ P[v] + M[:3, 3])
                acc[3] += W[v, k]
            out[v] = acc[:3] / max(1e-9, acc[3])
        return out

    # 先看骨链有没有"包住"网格：顶点到它主骨的距离。
    # 只报静止偏差是不够的——bindpose 的职责就是让静止姿态原样返回，塌在中轴上的顶点
    # 静止时同样是 0 偏差；错要等骨头动起来才暴露（docs/parts/27-挂点-饰品与配饰.md）。
    bpos = np.array([np.linalg.inv(b)[:3, 3] for b in binds])
    dom = I[np.arange(nn), W.argmax(1)]
    dd = np.linalg.norm(P - bpos[dom], axis=1)
    print("POSE> vertex->dominant-bone dist: median %.3f  p95 %.3f  max %.3f m" % (
        float(np.median(dd)), float(np.percentile(dd, 95)), float(dd.max())))
    if dd.max() > 0.20:
        print("POSE> WARNING 主骨距离 >0.20 m：骨链覆盖体积可能包不住网格，动起来会撕开")
    top = np.bincount(dom, minlength=len(bones)).argmax()
    print("POSE> most-used bone: idx %d (%d/%d verts)" % (top, int((dom == top).sum()), nn))

    base = skin()
    print("POSE> rest deviation from mesh space: max %.6f" % np.abs(base - P).max())

    override = {}
    for name in a.bone:
        # 必须按**本 SMR 的 m_Bones** 定位骨。模板包里有整套重名骨架
        # （ao_neck_01 就是两套 19 根同名骨），按名字全局搜会转到另一套上，
        # 于是"骨头动了网格不动"——那是验证工具自己的错，不是产物的错。
        idx = [i for i, nm2 in enumerate(bnames) if nm2 == name]
        if not idx:
            sys.exit("bone %r not in m_Bones (have %s)" % (name, bnames))
        pid_target = bones[idx[0]]
        d = dict(tr_tree[pid_target])
        q = d["m_LocalRotation"]
        R = quat_mat((q["x"], q["y"], q["z"], q["w"]))
        th = np.deg2rad(a.deg)
        c, s = np.cos(th), np.sin(th)
        Radd = {"x": np.array([[1, 0, 0], [0, c, -s], [0, s, c]]),
                "y": np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]),
                "z": np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])}[a.axis.lower()]
        Rn = Radd @ R
        # 矩阵 -> 四元数
        t = np.trace(Rn)
        w = np.sqrt(max(0.0, 1 + t)) / 2
        x = (Rn[2, 1] - Rn[1, 2]) / (4 * w)
        y = (Rn[0, 2] - Rn[2, 0]) / (4 * w)
        z = (Rn[1, 0] - Rn[0, 1]) / (4 * w)
        d["m_LocalRotation"] = {"x": float(x), "y": float(y), "z": float(z), "w": float(w)}
        override[pid_target] = d
        print("POSE> rotate %s by %s %.1f deg" % (name, a.axis, a.deg))

    posed = skin(override)
    dmax = np.linalg.norm(posed - base, axis=1)
    print("POSE> displacement: max %.4f m  mean %.4f m  verts moved >1mm: %d/%d" % (
        dmax.max(), dmax.mean(), int((dmax > 0.001).sum()), nn))

    np.savez(a.out, positions=posed.astype(np.float32), triangles=T.reshape(-1),
             uv0=np.array([np.frombuffer(raw, dtype="<f4", count=2,
                                         offset=((40 * nn + 15) & ~15) + i * 8) for i in range(nn)], np.float32),
             rest=base.astype(np.float32))
    print("POSE> wrote", a.out)


if __name__ == "__main__":
    main()
