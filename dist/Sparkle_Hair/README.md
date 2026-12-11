# Sparkle_Hair — 花火 前发 + 后发（HoneyCome hardmod）

## 装法

把 `abdata/` 整个覆盖进 `D:\game_copy\HC\abdata\`（保留目录结构），然后重启游戏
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
| `abdata/chara/MOD/hanabi/hair/hanabi_hair_b.unity3d` | 645707 B |
| `abdata/chara/MOD/hanabi/hair/hanabi_hair_f.unity3d` | 631648 B |
| `abdata/chara/thumb/hanabi_hair_b.unity3d` | 115224 B |
| `abdata/chara/thumb/hanabi_hair_f.unity3d` | 147344 B |
| `abdata/list/characustom/000_845040_hanabi_hair_f.unity3d` | 1390 B |
| `abdata/list/characustom/000_845041_hanabi_hair_b.unity3d` | 1411 B |
| `preview/hair_back.png` | 46595 B |
| `preview/hair_front.png` | 67112 B |
| `preview/hair_left.png` | 41489 B |
| `preview/hair_q34.png` | 64060 B |
| `preview/hair_right.png` | 41944 B |
| `preview/hair_top.png` | 48072 B |

## 实测读数

本件的实测读数（定标、间隙、收缘、裁包），复跑方式见 `docs/parts/25-头部-头发.md` §5。正文已出现过的数值不在此重复。

| 项 | 读数 |
| --- | --- |
| 定标 | `s = 1.39565`、`t = (0, −1.67975, +0.00033)`（游戏头高 0.2479 m ÷ 源头高 0.1776 m） |
| 模板 prefab 根偏移 | `(0, −0.0281, −0.0055)`（写进包的顶点是头局部坐标，不要乘它） |
| 乘错根偏移的后果 | 943 顶点进颅骨（直接用原坐标则 0 顶点、p1 = 4.2 mm） |
| 后发到头皮间隙（p1 / p5 / p50） | 16.7 / 39.2 / 304.9 mm |
| 刘海尖端 | `near(<1.5 mm) = 10` 个点 |
| 后颈收缘范围 | 只动发际线后颈弧 27 点（x ±0.071、y −0.020..0.024、z −0.069..−0.033），高斯跟随带动 39 点 |
| 收缘效果（背后射线判据） | 见皮 78 → 68 格、头发 52 → 62 格 |
| 口径修正证据 | 远处顶点会给出 `−26 cm` 级假穿透；`sunk_stats(cap=0.05)` 后前发 402 个假穿透 → 0 |
| 裁包 | 172.8 MB → 0.64 MB；模板自带的 `resS` 大纹理 148 MB（清空内容但保留记录，否则虚胖到 15 MB） |
| preload 重建 | 2522 项 → 147 项（按依赖闭包重建后全活） |
