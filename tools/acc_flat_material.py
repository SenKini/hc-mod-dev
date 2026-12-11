# -*- coding: utf-8 -*-
"""把饰品材质改成"贴图直通"，让 _Main_texture 的颜色原样出现在游戏里。

背景（docs/parts/27-挂点-饰品与配饰.md）：HC 的服装/饰品材质是**可染色**的——`_Main_texture` 存的是
白底 + 图案（原版实测 mean=255），真正的颜色来自 `_Main_color_mask` 的分区
（蓝=color_01 区，青=color_02 区）乘上 `_Main_color_01..04` 四个颜色槽。
我们自己烘焙的彩色图集塞进 `_Main_texture` 后，颜色又被槽色乘了一遍：
后裙乘米黄 (0.94,0.84,0.69)、腰饰的青块乘 0.745 灰，结果就是"发黑"。

这个工具把槽色统一成纯白、关掉 matcap、把阴影强度降到面具那一档（0.5），
于是 shader 的输出 = `_Main_texture`，与面具的配置完全一致。

用法:
  python tools/acc_flat_material.py <in.unity3d> --material m_acs_xxx <out.unity3d>
      [--keep-detail]   # 不动 _DetailAlbedoMapScale
"""
import argparse
import os
import shutil

import UnityPy

WHITE = {"r": 1.0, "g": 1.0, "b": 1.0, "a": 1.0}
COLOR_KEYS = ["_Main_color_01", "_Main_color_02", "_Main_color_03", "_Main_color_04",
              "_Sub_color_01", "_Sub_color_02", "_Sub_color_03", "_Sub_color_04"]
FLOAT_ZERO = ["_Matcaponoff", "_Matcap_power_01", "_Matcap_power_02", "_Matcap_power_03",
              "_Emission", "_EmissionPower",
              "_GlossMapScale", "_Glossiness", "_GlossyReflections", "_EnvironmentReflections"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bundle")
    ap.add_argument("--material", required=True)
    ap.add_argument("out")
    ap.add_argument("--keep-detail", action="store_true")
    ap.add_argument("--shadow-power", type=float, default=0.5,
                    help="与面具一致；1.0 会把暗部再压一层（默认 0.5）")
    a = ap.parse_args()

    env = UnityPy.load(a.bundle)
    hit = None
    for o in env.objects:
        if o.type.name != "Material":
            continue
        d = o.read_typetree()
        if d.get("m_Name") == a.material:
            hit = (o, d)
            break
    assert hit, "material not found: " + a.material
    o, tree = hit
    props = tree["m_SavedProperties"]

    changed = []

    def set_color(name, val):
        for e in props["m_Colors"]:
            if e[0] == name:
                old = dict(e[1])
                e[1].update(val)
                if any(abs(old[k] - val[k]) > 1e-6 for k in "rgba"):
                    changed.append("%s %s -> %s" % (name, tuple(round(old[k], 3) for k in "rgb"),
                                                    tuple(round(val[k], 3) for k in "rgb")))
                return
        props["m_Colors"].append([name, dict(val)])
        changed.append("%s (added) = %s" % (name, tuple(round(val[k], 3) for k in "rgb")))

    def set_float(name, val):
        lst = props["m_Floats"]
        for i, e in enumerate(lst):
            if e[0] == name:
                old = e[1]
                lst[i] = tuple(e[:1]) + (val,) + tuple(e[2:]) if isinstance(e, tuple) else [e[0], val] + list(e[2:])
                if abs(float(old) - float(val)) > 1e-6:
                    changed.append("%s %.3f -> %.3f" % (name, old, val))
                return
        row = (name, val) if lst and isinstance(lst[0], tuple) else [name, val]
        lst.append(row)
        changed.append("%s (added) = %.3f" % (name, val))

    for k in COLOR_KEYS:
        set_color(k, WHITE)
    for k in FLOAT_ZERO:
        set_float(k, 0.0)
    set_float("_Shadow_power", a.shadow_power)
    if not a.keep_detail:
        set_float("_DetailAlbedoMapScale", 0.0)

    o.save_typetree(tree)
    print("FLAT> %s: %d 项改动" % (a.material, len(changed)))
    for c in changed:
        print("   ", c)

    scratch = os.path.join("work", "acc", "_flat")
    os.makedirs(scratch, exist_ok=True)
    for f in os.listdir(scratch):
        if f.endswith(".unity3d"):
            os.remove(os.path.join(scratch, f))
    env.save(pack="lz4", out_path=scratch)
    produced = [os.path.join(scratch, f) for f in os.listdir(scratch) if f.endswith(".unity3d")]
    if not produced:
        raise SystemExit("save produced no bundle")
    produced = max(produced, key=os.path.getsize)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    shutil.copyfile(produced, a.out)
    print("FLAT> saved", a.out)


if __name__ == "__main__":
    main()
