# -*- coding: utf-8 -*-
"""Assemble the delivered hair mod: two thumb bundles, two list rows, dist tree, README.

Everything is rebuilt from scratch into dist/Sparkle_Hair so the folder is the product.
The game install is a separate step (--install) because it overwrites files in
D:\\game_copy\\HC.

usage:
  python tools/hair_install.py [--install]
"""
import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.join(HERE, "ab"))
import hc_package as HP

GAME = r"D:\game_copy\HC"
DIST = os.path.join(ROOT, "dist", "Sparkle_Hair")

TEMPLATE = os.path.join(GAME, "abdata", "chara", "TekitoMOD", "TekitoMOD_ArimaKana.unity3d")
ID_F, ID_B = 845040, 845041
NAME_F = "[hanabi] 花火前发"
NAME_B = "[hanabi] 花火后发"
PREFAB_F, PREFAB_B = "p_cf_hair_f_hanabi", "p_cf_hair_b_hanabi"
AB_F = "chara/MOD/hanabi/hair/hanabi_hair_f.unity3d"
AB_B = "chara/MOD/hanabi/hair/hanabi_hair_b.unity3d"
THUMB_AB_F = "chara/thumb/hanabi_hair_f.unity3d"
THUMB_AB_B = "chara/thumb/hanabi_hair_b.unity3d"


def run(args):
    print("RUN>", " ".join(args[1:]))
    r = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    for line in (r.stdout or "").splitlines():
        if line.startswith(("LIST>", "THUMB>", "BUNDLE>", "CAB>", "Traceback", "  File", "SystemExit")):
            print("   " + line)
    if r.returncode:
        sys.exit("%s failed:\n%s\n%s" % (args[0], r.stdout, r.stderr))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--install", action="store_true", help="copy the tree into the game")
    a = ap.parse_args()

    out = os.path.join(DIST, "abdata")
    for sub in ("chara/MOD/hanabi/hair", "chara/thumb", "list/characustom"):
        os.makedirs(os.path.join(out, *sub.split("/")), exist_ok=True)

    # bundles（直接从拟合结果构建，不经中间包）
    # 后发下缘（发际线后颈弧 27 点）收到贴着后颈皮肤 3 mm：整件头发浮空是设计，
    # 唯有下缘没有遮挡，会从背面看见发缘与脖子之间露出一块皮肤。只收这一圈（1.2 cm 内高斯跟随），
    # 不加几何、不动高度与宽度，发型不变。
    run([PY, "tools/hair_nape.py", "--fit", "work/hair/fit/b.json",
         "--head", "work/hair/src/hc_face.npz",
         "--body", "work/hair/src/hc_body.npz",
         "--head-bone", "work/hair/src/hc_head_bone.json",
         "--out", "work/hair/fit/b_nape.json"])

    for part, fit, tex in (("f", "work/hair/fit/f.json", "work/hair/src/tex_f/tex_00.png"),
                           ("b", "work/hair/fit/b_nape.json", "work/hair/src/tex_b/tex_00.png")):
        run([PY, "tools/hair_build.py", "--part", part, "--template", TEMPLATE,
             "--fit", fit, "--tex", tex,
             "--out", os.path.join(out, "chara/MOD/hanabi/hair/hanabi_hair_%s.unity3d" % part)])

    # thumbnails: both parts show the character avatar, which is also the mod icon
    for part, base, sprite, ab in (
            ("f", "bo_hair_f_00", "hanabi_hair_f", THUMB_AB_F),
            ("b", "bo_hair_b_00", "hanabi_hair_b", THUMB_AB_B)):
        run([PY, "tools/build_thumb_bundle.py",
             "--icon", "assets/icon/sparkle_avatar_1306.png",
             "--base", os.path.join(GAME, "abdata", "chara", "thumb", base + ".unity3d"),
             "--sprite", sprite, "--sprite-b", sprite + "_b",
             "--ab-name", ab,
             "--out", os.path.join(out, "chara/thumb", "hanabi_hair_%s.unity3d" % part)])

    # list rows (category 102 = front hair, 101 = back hair)
    for part, ta, rid, name, ab, prefab, thumb_ab, sprite in (
            ("f", "bo_hair_f[000_00]", ID_F, NAME_F, AB_F, PREFAB_F, THUMB_AB_F, "hanabi_hair_f"),
            ("b", "bo_hair_b[000_00]", ID_B, NAME_B, AB_B, PREFAB_B, THUMB_AB_B, "hanabi_hair_b")):
        run([PY, "tools/hc_cloth_list.py",
             "--base-list", os.path.join(GAME, "abdata", "list", "characustom", "000_00.unity3d"),
             "--base-ta", ta, "--copy-row", "1",
             "--id", str(rid), "--name", name,
             "--main-ab", ab, "--main-data", prefab,
             "--thumb-ab", thumb_ab, "--thumb-tex", sprite,
             "--template", os.path.join(GAME, "abdata", "list", "characustom", "1600_06_01_claire.unity3d"),
             "--list-name", "000_%d" % rid,
             "--out", os.path.join(out, "list/characustom", "000_%d_hanabi_hair_%s.unity3d" % (rid, part))])

    # drop the scratch the build passes leave behind (intermediate .bin + save() copies)
    for name in os.listdir(HP.SCRATCH):
        if name.endswith((".bin", ".unity3d")):
            os.remove(os.path.join(HP.SCRATCH, name))

    # readme
    listing = []
    for root, _, files in os.walk(DIST):
        for f in sorted(files):
            if f == "README.md":
                continue
            p = os.path.join(root, f)
            rel = os.path.relpath(p, DIST).replace("\\", "/")
            listing.append("| `%s` | %d B |" % (rel, os.path.getsize(p)))
    readme = """# Sparkle_Hair — 花火 前发 + 后发（HoneyCome hardmod）

## 装法

把 `abdata/` 整个覆盖进 `D:\\game_copy\\HC\\abdata\\`（保留目录结构），然后重启游戏
（HC 不热重载 bundle）。卸载 = 删掉下面 4 个文件 + 2 行列表。

```
abdata/chara/MOD/hanabi/hair/hanabi_hair_f.unity3d    前发模型
abdata/chara/MOD/hanabi/hair/hanabi_hair_b.unity3d    后发模型
abdata/chara/thumb/hanabi_hair_f.unity3d              前发缩略图
abdata/chara/thumb/hanabi_hair_b.unity3d              后发缩略图
abdata/list/characustom/000_845040_hanabi_hair_f.unity3d   前发列表行（ID 845040，cat 102）
abdata/list/characustom/000_845041_hanabi_hair_b.unity3d   后发列表行（ID 845041，cat 101）
```

游戏内位置：捏人 → 发型 → 前发 / 后发 → 找 `[hanabi] 花火前发` / `[hanabi] 花火后发`，缩略图是花火头像。

## 说明

- 发带（原源模型里的 `发带` 材质）不在本包内——它已经是饰品 `hanabi_hairband01`（ID 845031），
  在「装饰 → 发」里单独穿。本包只含头发本体：前发含刘海+侧发，后发含头盖+双马尾。
- 发色固定：材质走 `lif_main_cloth` + `_Create_main_texture`（源贴图直出），
  所以不跟随游戏发色滑块，黑发紫红渐变始终一致。
- 头发是薄片开口壳体，材质 `_Cull = 0`（双面）。
- 双马尾在导出时已由源骨骼摆成自然下垂（源 T-pose 里是向外张开的），
  接缝/穿模已按素体头部与身体做离线校验（见 docs/parts/25-头部-头发.md）。
- `preview/` 是离线预览，只画头部与头发（不含素体），不是游戏内截图。

## 文件

| 文件 | 大小 |
| --- | --- |
%s
""" % "\n".join(listing)
    open(os.path.join(DIST, "README.md"), "w", encoding="utf-8", newline="\n").write(readme)
    print("WRITE>", os.path.join(DIST, "README.md"))

    if a.install:
        for root, _, files in os.walk(out):
            for f in files:
                src = os.path.join(root, f)
                rel = os.path.relpath(src, out)
                dst = os.path.join(GAME, "abdata", rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, dst)
                print("INSTALL>", dst)


if __name__ == "__main__":
    main()