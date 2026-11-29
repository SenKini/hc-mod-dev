# -*- coding: utf-8 -*-
"""关掉饰品包里不属于我们的残留渲染物：模板第二个 prefab 的渲染器、配件组件的
rendNormal，以及**模板自带的粒子特效**。

为什么需要：像 `ao_neck_01` 这类模板，一个包里塞了**两个完整 prefab**（reaper00 / reaper01），
各有自己的 19 根同名骨、自己的 SkinnedMeshRenderer，而且**两个 SMR 指向同一个 Mesh**。
我们只改其中一个 root（container 指向的那个），另一个的 bindpose 立刻失效——它绑的是另一套骨，
静止位置就可能错开零点几米。

只要游戏那边有任何一条路径去读另一个 `ChaAccessoryComponent`，就会多渲染出一件错位裙片。
不删对象（删了要动对象表和 PathID，风险高），只把字段关掉：
    - root 子树之外的 SkinnedMeshRenderer：`m_Enabled = 0`
    - root 之外的 ChaAccessoryComponent：`rendNormal = []`（列表空 = 不渲染任何东西）
    - **所有 ParticleSystem / TrailRenderer / LineRenderer**：所在 GameObject `m_IsActive = 0`，
      粒子再 `playOnAwake = 0` / `looping = 0`。这一条是后裙"裙摆往下冒烟"的真因：
      `ao_neck_01` 模板在 `joint01_03 / joint02_03 / joint03_03` 上各挂了一个 `ef_reaper00`
      黑色雾团粒子；骨被搬到裙摆中轴后，这些发射器就跟着从裙摆下方喷黑雾，
      看上去像"网格碎了"，其实网格完好。`m_Enabled = 0` 关渲染器不够——粒子还在模拟。

用法:
  python tools/acc_prune_dup.py --bundle in.unity3d --prefab p_acs_waist_hanabi02 --out out.unity3d
"""
import argparse
import os
import shutil
import sys

import UnityPy


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--prefab", default=None, help="要保留的 prefab 名（= container 指向的 root）")
    ap.add_argument("--fx-only", action="store_true",
                    help="只关模板自带的特效（粒子/拖尾/线），不碰渲染器与 rendNormal")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    env = UnityPy.load(a.bundle)
    go_name, tr_tree, go_tr, tr_obj = {}, {}, {}, {}
    for o in env.objects:
        if o.type.name == "GameObject":
            go_name[o.path_id] = o.read_typetree().get("m_Name")
        elif o.type.name in ("Transform", "RectTransform"):
            d = o.read_typetree()
            tr_tree[o.path_id] = d
            tr_obj[o.path_id] = o
            go_tr[(d.get("m_GameObject") or {}).get("m_PathID")] = o.path_id

    if a.fx_only:
        keep, root_pid = set(), None
        go_tr = {k: v for k, v in go_tr.items()}
        print("PRUNE> fx-only mode")
    else:
        if not a.prefab:
            sys.exit("--prefab is required unless --fx-only")
        root_pid = next((p for p, n in go_name.items() if n == a.prefab), None)
        if root_pid is None:
            sys.exit("prefab %r not found" % a.prefab)

    if a.fx_only:
        keep = set()
    else:
        keep = {go_tr[root_pid]}
    changed = True
    while changed:
        changed = False
        for pid, d in tr_tree.items():
            if pid in keep:
                continue
            if (d.get("m_Father") or {}).get("m_PathID") in keep:
                keep.add(pid)
                changed = True
    if not a.fx_only:
        keep_go = {go_name.get((tr_tree[p].get("m_GameObject") or {}).get("m_PathID")) for p in keep}
        print("PRUNE> keep subtree %d transforms, GOs %s" % (
            len(keep), sorted(x for x in keep_go if x)))

    off_smr, cleared, killed_fx = 0, 0, 0
    for o in ([] if a.fx_only else env.objects):
        if o.type.name == "SkinnedMeshRenderer":
            t = o.read_typetree()
            gopid = (t.get("m_GameObject") or {}).get("m_PathID")
            if go_tr.get(gopid) in keep:
                print("PRUNE> keep SMR %s on %r (enabled=%s)"
                      % (o.path_id, go_name.get(gopid), t.get("m_Enabled")))
                continue
            if t.get("m_Enabled", 1):
                t["m_Enabled"] = 0
                o.save_typetree(t)
                off_smr += 1
                print("PRUNE> disable SMR %s on %r" % (o.path_id, go_name.get(gopid)))
        elif o.type.name == "MonoBehaviour":
            d = o.read_typetree()
            if "rendNormal" not in d:
                continue
            gopid = (d.get("m_GameObject") or {}).get("m_PathID")
            if go_tr.get(gopid) in keep:
                continue
            if d.get("rendNormal"):
                d["rendNormal"] = []
                d["rendAlpha"] = []
                d["rendHair"] = []
                o.save_typetree(d)
                cleared += 1
                print("PRUNE> clear rendNormal on %r" % go_name.get(gopid))

    # ---- 关掉模板自带的特效（粒子/拖尾/线）：它们挂在骨上，骨一搬就喷到裙摆里
    fx_go = set()
    for o in env.objects:
        if o.type.name in ("ParticleSystem", "ParticleSystemRenderer",
                           "TrailRenderer", "LineRenderer"):
            d = o.read_typetree()
            gopid = (d.get("m_GameObject") or {}).get("m_PathID")
            fx_go.add(gopid)
            if o.type.name == "ParticleSystem":
                ch = False
                if d.get("playOnAwake"):
                    d["playOnAwake"] = False
                    ch = True
                if d.get("looping"):
                    d["looping"] = False
                    ch = True
                if ch:
                    o.save_typetree(d)
            elif d.get("m_Enabled", 1):
                d["m_Enabled"] = 0
                o.save_typetree(d)
    for o in env.objects:
        if o.type.name != "GameObject":
            continue
        if o.path_id not in fx_go:
            continue
        d = o.read_typetree()
        if d.get("m_IsActive", 1):
            d["m_IsActive"] = 0
            o.save_typetree(d)
            killed_fx += 1
            print("PRUNE> deactivate FX GameObject %r" % d.get("m_Name"))

    if not off_smr and not cleared and not killed_fx:
        print("PRUNE> nothing to do")
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    tmp = "work/acc/_prune_tmp"
    if os.path.isdir(tmp):
        shutil.rmtree(tmp)
    os.makedirs(tmp)
    env.save(pack="lz4", out_path=tmp)
    # 内部 AB 名带斜杠时 UnityPy 会建子目录，只能递归找
    made = [os.path.join(dp, f) for dp, _, fs in os.walk(tmp) for f in fs if f.endswith(".unity3d")]
    if not made:
        sys.exit("save produced nothing")
    shutil.copyfile(max(made, key=os.path.getsize), a.out)
    print("PRUNE> saved %s (%d B)" % (a.out, os.path.getsize(a.out)))
    shutil.rmtree(tmp)

    chk = UnityPy.load(a.out)
    for o in chk.objects:
        if o.type.name == "SkinnedMeshRenderer":
            t = o.read_typetree()
            print("PRUNE> check SMR %s enabled=%s" % (o.path_id, t.get("m_Enabled")))
        elif o.type.name == "MonoBehaviour":
            d = o.read_typetree()
            if "rendNormal" in d:
                print("PRUNE> check comp rendNormal=%s" % [v.get("m_PathID") for v in d["rendNormal"]])
        elif o.type.name == "ParticleSystem":
            d = o.read_typetree()
            print("PRUNE> check PS playOnAwake=%s looping=%s" % (d.get("playOnAwake"), d.get("looping")))


if __name__ == "__main__":
    main()
