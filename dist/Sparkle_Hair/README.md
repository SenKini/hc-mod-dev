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
- **按自制头重新拟合过**：本包最初是对原版颅骨拟合的；换成 `dist/Sparkle_Head` 的大头后，
  刘海/头盖会被吞、后颈发缘会浮空。现版把与头的接触关系重做了一遍（推出到 2 mm 站离、
  后颈发缘贴到 3 mm），**UV / 权重 / 骨索引 / 三角形索引 / 顶点数一律不变**，发件轮廓与
  前后发相对位置不变（脸框宽度 +0.7 mm）。用法与门槛见 docs/parts/25-头部-头发.md §2.5.1。
- `preview/` 是离线预览，只画头部与头发（不含素体），不是游戏内截图；头画的是自制头。

## 文件

| 文件 | 大小 |
| --- | --- |
| `abdata/chara/MOD/hanabi/hair/hanabi_hair_b.unity3d` | 645785 B |
| `abdata/chara/MOD/hanabi/hair/hanabi_hair_f.unity3d` | 632113 B |
| `abdata/chara/thumb/hanabi_hair_b.unity3d` | 115224 B |
| `abdata/chara/thumb/hanabi_hair_f.unity3d` | 147344 B |
| `abdata/list/characustom/000_845040_hanabi_hair_f.unity3d` | 1390 B |
| `abdata/list/characustom/000_845041_hanabi_hair_b.unity3d` | 1411 B |
| `preview/hair_back.png` | 44774 B |
| `preview/hair_front.png` | 65916 B |
| `preview/hair_left.png` | 41984 B |
| `preview/hair_q34.png` | 65615 B |
| `preview/hair_right.png` | 43789 B |
| `preview/hair_top.png` | 48452 B |

## 实测读数

本件的实测读数（定标、间隙、收缘、裁包），复跑方式见 `docs/parts/25-头部-头发.md` §5。正文已出现过的数值不在此重复。

| 项 | 读数 |
| --- | --- |
| 定标 | `s = 1.39565`、`t = (0, −1.67975, +0.00033)`（游戏头高 0.2479 m ÷ 源头高 0.1776 m） |
| 模板 prefab 根偏移 | `(0, −0.0281, −0.0055)`（写进包的顶点是头局部坐标，不要乘它） |
| 乘错根偏移的后果 | 943 顶点进颅骨（直接用原坐标则 0 顶点、p1 = 4.2 mm） |
| 后发到头皮间隙（p1 / p5 / p50，对原版头） | 16.7 / 39.2 / 304.9 mm |
| 刘海尖端 | `near(<1.5 mm) = 3` 个点 |
| 后颈收缘范围 | 只动发际线后颈弧的边界顶点（y<60 / z<30 / \|x\|<220 mm 带内 **38 点**），高斯跟随带动邻域共 155 点 |
| 收缘效果 | 发缘到皮肤 gap p50 **9.56 → 3.01 mm**（p95 20.81 → 3.21），最大拉动 17.2 mm |
| 口径修正证据 | 远处顶点会给出 `−26 cm` 级假穿透；`sunk_stats(cap=0.05)` 后前发 402 个假穿透 → 0 |
| 配自制头的二次拟合（前发） | 1140/1309 顶点移动（>1 mm 的 408 点）、最大 11.03 mm；陷入 **114 → 0**（排除开口边口径；含进去 116 → 2）、p1 **−7.71 → +2.00 mm**；脸框 `max|x|` +0.69 mm；UV / 权重 / 骨索引 / 拓扑逐字节相同 |
| 配自制头的二次拟合（后发） | 155/1514 顶点移动、最大 18.27 mm；后颈发缘 gap p50 **9.56 → 3.01 mm**（38 个边界顶点）；陷入 0 |
| 法线改动 | 只重算动过的地方、按位移混回：角变 p50 0.4°、p99 28.6°、>45° 仅 10 点（均在 9 mm 折弯处） |
| 包围盒 | `m_LocalAABB` 按新顶点重烘（源包是紧框；不重烘前发会出框 0.83 mm） |
| 遮蔽率（离线正视图，头皮可见像素） | 8950 → **1744**；同发件配原版头的设计基线 1536 |
| 包级 diff | 前发 1/98、后发 1/90 个对象变化，均为对应 Mesh；其余对象逐字节相同 |
| 交付哈希 | 前发 `3C08631A5DA12E69AF477A02C8E3673C51FED47A2EDD8CD29515C8B6CB066A99`、后发 `39DFCD08077A8109AA2F0665064EF4818FF6956BAF829C503D604D92D22D7927` |
| 裁包 | 172.8 MB → 0.64 MB；模板自带的 `resS` 大纹理 148 MB（清空内容但保留记录，否则虚胖到 15 MB） |
| preload 重建 | 2522 项 → 147 项（按依赖闭包重建后全活） |
