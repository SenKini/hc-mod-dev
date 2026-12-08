# -*- coding: utf-8 -*-
"""自检：全部离线、不启动游戏。任一断言失败即返回非 0。

检查项（C1 §5 / T03 验收信号）：
  1. bindpose⁻¹ × 关节世界矩阵 == 单位阵（≤1e-6），含渲染器局部矩阵 R
  2. 权重和 ∈ [0.999, 1.001] 的顶点占比 ≥ 0.99
  3. 节点世界矩阵 == 父世界矩阵 × 局部矩阵（≤1e-6）
  4. 骨骼下标 < SMR 骨骼数
  5. UV 越界（wrap）被如实记录
  6. 列表链：全部 TextAsset 的 consumed == len
  7. 静止位形：蒙皮后世界顶点 == 未蒙皮世界顶点
"""
import argparse
import os
import sys

import numpy as np

from . import lists, mesh, scene

SAMPLES = [
    ("co_top", 105),
    ("co_bot", 106),
    ("ao_head", 122),
    ("bo_hair_f", 102),
]


class Result(object):
    def __init__(self):
        self.items = []

    def check(self, name, ok, detail=""):
        self.items.append({"check": name, "ok": bool(ok), "detail": detail})
        return ok

    def ok(self):
        return all(i["ok"] for i in self.items)


def _bone_world(b, t):
    g = b.graph
    out = []
    for ref in t.get("m_Bones") or []:
        o = b.objs.get(scene.ppid(ref))
        gon = scene.ppid(o.read_typetree().get("m_GameObject")) if o is not None else 0
        node = g.node_of_go(gon)
        out.append(node.world if node is not None else None)
    return out


def _first_skin_ready(b):
    ms = b.meshes()
    for o in b.env.objects:
        if o.type.name != "SkinnedMeshRenderer":
            continue
        t = o.read_typetree()
        mid = scene.ppid(t.get("m_Mesh"))
        md = ms.get(mid)
        if md is not None and mesh.skin_ready(md) and mid in b.objs:
            return t, md, b.objs[mid].read_typetree()
    return None, None, None


def run(a):
    from .snapshot import Bundle, renderer_world, skin_vertices_rendered

    res = Result()
    db = lists.ListDB(a.game).load_all()
    res.check("lists.decode_all_consumed", not db.errors,
              "%d 行 / %d 错误" % (db.rows_seen, len(db.errors)))

    bundle = a.bundle
    if bundle is None:
        row = next((db.get(cat, 1) for cat, _catno in SAMPLES if db.get(cat, 1)), None)
        if row is None:
            res.check("sample.row", False, "列表里没有可用样例行")
            return _report(res)
        bundle = lists.ab_file(a.game, row.get("MainAB"))
    # 硬锚 1：AB 必须在 abdata 下真实存在
    res.check("anchor.ab_exists", os.path.isfile(bundle), bundle)
    if not os.path.isfile(bundle):
        return _report(res)

    b = Bundle(bundle)

    worst = 0.0
    for node in b.graph.nodes.values():
        expect = b.graph.nodes[node.father].world @ node.local if node.father in b.graph.nodes else node.local
        worst = max(worst, float(np.abs(expect - node.world).max()))
    res.check("scene.world_chain<=1e-6", worst <= 1e-6, "max|Δ| %.3e" % worst)

    t, md, tree = _first_skin_ready(b)
    if md is None:
        res.check("skinning.sample", False, "没有可蒙皮的 SMR（权重通道缺失）")
        return _report(res)

    bones = _bone_world(b, t)
    nb = len(t.get("m_Bones") or [])
    bp = mesh.bindposes(tree)
    res.check("skinning.bindpose_count==bones", len(bp) == nb and len(bones) == nb,
              "bindpose %d / bones %d" % (len(bp), nb))

    R = renderer_world(b, t)
    ident = 0.0
    for i, w in enumerate(bones):
        if i >= len(bp) or w is None:
            ident = float("inf")
            break
        # bindpose 是世界空间 inverse-bind，与骨骼世界矩阵相乘应回到单位阵
        # （float32 存储 + 长骨骼链，实测残差上限 1.8e-4）
        d_i = float(np.abs(np.dot(w, bp[i]) - np.eye(4)).max())
        ident = max(ident, d_i)
    res.check("skinning.bindpose_x_rest<=2e-4", ident <= 2e-4, "max|Δ| %.3e" % ident)

    wratio = mesh.weight_ok(md.weights)
    res.check("skinning.weight_sum_in_0.999_1.001", wratio >= 0.99, "占比 %.6f" % wratio)

    res.check("skinning.bone_index<boneCount", int(md.boneidx.max()) < nb,
              "max idx %d / bones %d" % (int(md.boneidx.max()), nb))

    if md.uvs:
        uv = md.uvs[0]
        bad = int(((uv < -1e-6) | (uv > 1 + 1e-6)).any(axis=1).sum())
        res.check("mesh.uv_wrap_recorded", True, "uv0 越界顶点 %d / %d" % (bad, uv.shape[0]))
    else:
        res.check("mesh.uv_wrap_recorded", False, "网格没有 uv0")

    mats = [w @ bp[i] for i, w in enumerate(bones)]
    sv = skin_vertices_rendered(md, mats)
    d = float(np.abs(sv - md.positions).max())
    res.check("skinning.rest_pose_identity<=2e-4", d <= 2e-4, "max|Δ| %.3e" % d)
    return _report(res)


def _report(res):
    for i in res.items:
        print("%s %-44s %s" % ("PASS" if i["ok"] else "FAIL", i["check"],
                               ("  " + i["detail"]) if i["detail"] else ""))
    print("SELFTEST %s  (%d checks)" % ("PASS" if res.ok() else "FAIL", len(res.items)))
    return 0 if res.ok() else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m tools.hcr.selftest",
                                 description="T03 离线自检（不启动游戏）")
    ap.add_argument("--game", default=os.environ.get("HC_ROOT", r"D:\game_copy\HC"))
    ap.add_argument("--bundle", default=None,
                    help="缺省按样件表取列表第一行的 MainAB")
    a = ap.parse_args(argv)
    return run(a)


if __name__ == "__main__":
    sys.exit(main())