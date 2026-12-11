# -*- coding: utf-8 -*-
"""把烘焙好的 PNG 写进饰品模板的 `_Main_texture` 贴图对象。

为什么不是"新建贴图 + 改 PPtr"：新建对象会改变 bundle 的对象表，PathID 要自己编，
而且模板的贴图可能还带着 mip/stream 设置。直接**就地替换像素**最稳——对象数不变，
引用不变，只是 m_Width/m_Height/m_TextureFormat 跟着图走。

注意：模板的 `_Main_texture` 必须是**非空 PPtr**。HC 里有些件的 `_Main_texture` 是
PathID=0（只有 `_Main_color_mask` 的 4×4 'red'），那种模板只会出纯色，挑模板时要先
打印贴图槽确认（见 docs/parts/27-挂点-饰品与配饰.md）。

用法:
  python tools/acc_attach_tex.py --bundle <模板.unity3d> --png <tex.png> --out <out.unity3d>
      [--material m_acs_xxx] [--size 256]
"""
import argparse
import os
import shutil
import sys

import UnityPy
from PIL import Image


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--png", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--material", default="", help="只改这个材质的槽；默认取第一个 _Main_texture 非空的")
    ap.add_argument("--prop", default="_Main_texture",
                    help="要替换的贴图槽名。改颜色分区时用 --prop _Main_color_mask，"
                         "传一张纯蓝图就等于把整件设为 color_01 区（直通）")
    ap.add_argument("--size", type=int, default=0, help="强制缩放到 N×N（0 = 用 PNG 原尺寸）")
    ap.add_argument("--format", type=int, default=4,
                    help="目标 m_TextureFormat，默认 4=RGBA32。别跟着模板走 DXT5："
                         "set_image 的 DXT/BC 分支要 etcpak 编码器，缺了会写出错数据；"
                         "RGBA32 是无损的，体积换来的是颜色一定对（面具一直用 4，游戏读得动）")
    a = ap.parse_args()

    img = Image.open(a.png).convert("RGBA")
    if a.size:
        img = img.resize((a.size, a.size), Image.LANCZOS)

    env = UnityPy.load(a.bundle)
    mats = [o for o in env.objects if o.type.name == "Material"]
    target, mat_name = None, None
    for o in mats:
        t = o.read_typetree()
        if a.material and t.get("m_Name") != a.material:
            continue
        for e in (t.get("m_SavedProperties", {}).get("m_TexEnvs") or []):
            k, v = e if isinstance(e, (tuple, list)) else (e.get("first"), e.get("second"))
            k = k.get("name") if isinstance(k, dict) else k
            if k != a.prop:
                continue
            pid = (v.get("m_Texture") or {}).get("m_PathID")
            if pid:
                target, mat_name = pid, t.get("m_Name")
                break
        if target:
            break
    if not target:
        sys.exit("没有找到 _Main_texture 非空的材质（模板是纯色件？见 docs/parts/27-挂点-饰品与配饰.md）")

    for o in env.objects:
        if o.type.name != "Texture2D" or o.path_id != target:
            continue
        # 直接改 typetree，不走 Texture2D.set_image：
        # set_image 会跟着模板的 m_TextureFormat 走（比如 12=DXT5），而 DXT/BC 分支要
        # etcpak 编码器；缺编码器时它会静默写出长度对、内容错的数据——游戏里就是
        # "黑块 + 几道红边"，而且 256²×4 的 RGBA 被按 1 字节/像素解释，怎么调 UV 都没救。
        # 这里把格式固定成 RGBA32(4) 并自己按行翻转写字节，零额外依赖。
        d = o.read_typetree()
        old = (d["m_Name"], d["m_Width"], d["m_Height"], d["m_TextureFormat"])
        w, h = img.width, img.height
        raw = img.tobytes("raw", "RGBA")
        # Unity 的贴图数据是从下往上存的
        stride = w * 4
        flipped = b"".join(raw[y * stride:(y + 1) * stride] for y in range(h - 1, -1, -1))
        d["m_Width"], d["m_Height"] = w, h
        d["m_TextureFormat"] = a.format
        d["m_CompleteImageSize"] = len(flipped)
        d["image data"] = flipped
        if "m_MipMap" in d:
            d["m_MipMap"] = False
        if "m_MipCount" in d:
            d["m_MipCount"] = 1
        sd = d.get("m_StreamData")
        if isinstance(sd, dict):
            sd["path"] = ""
            sd["offset"] = 0
            sd["size"] = 0
        o.save_typetree(d)
        print("TEX> %s: %s %dx%d fmt%d -> %dx%d fmt%d (%d B)" % (
            mat_name, old[0], old[1], old[2], old[3], w, h, a.format, len(flipped)))
        break
    else:
        sys.exit("Texture2D %s 不在包里" % target)

    scratch = os.path.join("work", "acc", "_save")
    os.makedirs(scratch, exist_ok=True)
    for f in os.listdir(scratch):
        if f.endswith(".unity3d"):
            os.remove(os.path.join(scratch, f))
    env.save(pack="lz4", out_path=scratch)
    produced = [os.path.join(scratch, f) for f in os.listdir(scratch) if f.endswith(".unity3d")]
    if not produced:
        sys.exit("save produced no bundle")
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    shutil.copyfile(max(produced, key=os.path.getsize), a.out)
    print("TEX> saved", a.out, os.path.getsize(a.out), "B")


if __name__ == "__main__":
    main()
