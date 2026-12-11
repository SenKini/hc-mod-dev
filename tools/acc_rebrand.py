# -*- coding: utf-8 -*-
"""给饰品包换"身份"：内部 AssetBundle 名、bundle 名、container 资源路径、prefab 名。

为什么必须换：饰品包都是从原版包复制出来的，**内部 AssetBundle 名（m_Name）和 container
里的资源路径原封不动地继承了原版**。两个 mod 若抄的是同一个原版包（后裙和腰饰都抄
`ao_waist_01`），它们的内部名就完全一样。Unity 同一时间只允许一个同名 AssetBundle 在内存里，
第二个包 `LoadFromFile` 会直接失败——列表里选得中，模型却什么都不显示。docs/parts/27-挂点-饰品与配饰.md。

    m_Name             原版内部名，会撞 -> 换成 mod 自己的路径
    m_AssetBundleName  加载时用的文件名，也要跟 mod 一致
    m_Container        资源路径的最后一段必须等于列表行的 MainData(prefab 名)

用法:
  python tools/acc_rebrand.py --bundle in.unity3d --out out.unity3d \
      --ab-name chara/MOD/hanabi/acc/hanabi_waistcharm01.unity3d \
      --prefab p_acs_waist_hanabi01 \
      --container-dir assets/illgames/assetbundle/chara_jm/acessory/mod/hanabi_waistcharm01
"""
import argparse
import copy
import os
import shutil
import sys

import UnityPy


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--ab-name", required=True, help="内部 AssetBundle 名 / bundle 名，如 chara/MOD/hanabi/acc/x.unity3d")
    ap.add_argument("--prefab", required=True, help="新的 prefab 名（= 列表行 MainData）")
    ap.add_argument("--prefab-old", default="", help="要改名的 prefab；默认取 container 第一条")
    ap.add_argument("--container-dir", required=True, help="container 资源路径的目录部分")
    a = ap.parse_args()

    env = UnityPy.load(a.bundle)
    go = {}
    for o in env.objects:
        if o.type.name == "GameObject":
            go[o.path_id] = o
    abs_ = [o for o in env.objects if o.type.name == "AssetBundle"]
    if len(abs_) != 1:
        sys.exit("expected exactly one AssetBundle object, got %d" % len(abs_))
    abo = abs_[0]
    ab = abo.read_typetree()
    cont = ab.get("m_Container") or []
    if not cont:
        sys.exit("bundle has no container")

    old_name = a.prefab_old
    if not old_name:
        for k, v in cont:
            pid = (v.get("asset") or {}).get("m_PathID")
            g = go.get(pid)
            if g is not None:
                old_name = g.read_typetree().get("m_Name")
                break
    if not old_name:
        sys.exit("cannot determine the prefab to rename (pass --prefab-old)")

    root_pid = None
    for pid, g in go.items():
        if g.read_typetree().get("m_Name") == old_name:
            root_pid = pid
            break
    if root_pid is None:
        sys.exit("prefab %r not found in bundle" % old_name)

    # 1) prefab 名
    t = go[root_pid].read_typetree()
    t["m_Name"] = a.prefab
    go[root_pid].save_typetree(t)

    # 2) ChaAccessoryComponent 的 defColor：装配时游戏会把它写进材质的颜色槽。
    #    模板自带的深灰（腰饰 0.239）会把直通化后的贴图再乘暗一层，等于白做了 §12.6 的修法。
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        d = o.read_typetree()
        if "rendNormal" not in d:
            continue
        if (d.get("m_GameObject") or {}).get("m_PathID") != root_pid:
            continue
        olds = {k: d.get(k) for k in ("defColor01", "defColor02", "defColor03", "defColor04") if k in d}
        for k in olds:
            d[k] = {"r": 1.0, "g": 1.0, "b": 1.0, "a": 1.0}
        o.save_typetree(d)
        print("  defColor* -> white (was %s)" % {
            k: tuple(round(v[x], 3) for x in "rgb") if isinstance(v, dict) else v for k, v in olds.items()})
        print("  rendNormal = %s" % [v.get("m_PathID") for v in d.get("rendNormal") or []])

    # 3) 内部 AB 名 + bundle 名
    print("REBRAND> %s" % old_name)
    print("  AB  %r -> %r" % (ab.get("m_Name"), a.ab_name))
    print("  bundle %r -> %r" % (ab.get("m_AssetBundleName"), a.ab_name))
    ab["m_Name"] = a.ab_name
    ab["m_AssetBundleName"] = a.ab_name

    # 3) container 只留一条，路径重写（旧路径里也带着旧 prefab 名）
    proto = copy.deepcopy(cont[0][1])
    proto["asset"] = {"m_FileID": 0, "m_PathID": root_pid}
    new_path = "%s/%s.prefab" % (a.container_dir.rstrip("/"), a.prefab)
    ab["m_Container"] = [[new_path, proto]]
    abo.save_typetree(ab)
    print("  container -> %s" % new_path)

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

    # 4) 换 CAB 名：只改 m_Name 不够，Unity 判"同一个包"用的是包内 SerializedFile 的
    #    CAB 名。两个 mod 抄同一个原版包时 CAB 一字不差，第二个包会被直接拒载
    #    （"another AssetBundle with the same files is already loaded"）。
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from acc_cab import recab_file
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    stage = os.path.join(scratch, "_stage.unity3d")
    shutil.copyfile(made, stage)
    recab_file(stage, a.out, tag=os.path.splitext(os.path.basename(a.ab_name))[0])
    print("REBRAND> saved %s (%d B)" % (a.out, os.path.getsize(a.out)))

    # 回读校验：改了名之后 container/prefab 必须还能对上
    chk = UnityPy.load(a.out)
    gc = {o.path_id: o for o in chk.objects if o.type.name == "GameObject"}
    for o in chk.objects:
        if o.type.name == "AssetBundle":
            d = o.read_typetree()
            print("  verify AB %r bundle %r" % (d.get("m_Name"), d.get("m_AssetBundleName")))
            for k, v in d.get("m_Container") or []:
                g = gc.get((v.get("asset") or {}).get("m_PathID"))
                print("  verify container %s -> %r" % (k, g.read_typetree().get("m_Name") if g else None))


if __name__ == "__main__":
    main()
