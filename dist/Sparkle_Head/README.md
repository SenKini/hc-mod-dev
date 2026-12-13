# Sparkle_Head — 花火 头 / 眼 / 脸贴图（HoneyCome hardmod）

> 当前版本 = **整头路线（whole-head）+ 头颈对齐 + 尺寸归一**：源（花火）脸皮 + stock 后脑壳缝合 + 颈孔重采样钉到 stock 颈孔
> + **整头绕 bbox 中心均匀 k = 0.98**（颈环钉死不缩，见「尺寸归一」）。
> 保留 53 blendshape / 42 骨；后脑水密无洞、冠顶无鳍、**颈底台阶已消除**（颈环↔身体领口 0.016 mm = stock 原生量化底噪）。
> 本文只描述这一版；更早的「原生参数化 / 插件妆面」探索已放弃，
> 见 `docs/parts/26C-面部-路线定案与整头合并.md`。

## 装法

把 `abdata/` 整个覆盖进 `D:\game_copy\HC\abdata\`（保留目录结构），然后重启游戏（HC 不热重载 bundle）。

```
abdata/chara/MOD/hanabi/hanabi_head01.unity3d              头：prefab + 换过的面皮网格 + 材质 + 脸图集
abdata/chara/MOD/hanabi/hanabi_eye.unity3d                 眼睛贴图包
abdata/chara/MOD/hanabi/hanabi_face_tx.unity3d             脸 / 妆面贴图包（列表行引用，默认材质下不上屏）
abdata/list/characustom/000_845050_hanabi_head01.unity3d   列表行（ID 845050）
```

卸载 = 删掉上面 4 个文件。游戏内位置：捏人 → **头** → 列表末尾的 `[hanabi]`。

**只要 4 个文件**。本版不依赖任何插件 / 角色卡 / 运行时补丁。

## 尺寸归一

源头的颅骨比 HC 默认头宽，正面实拍大 **2.7%**（宽 378 vs 368 px）、脸特写大 **1.8%**（515 vs 506）。本版做**一次相似变换**把它拉回默认头尺寸：

| 项 | 做法 | 读数 |
| --- | --- | --- |
| 变换 | 绕头 bbox 中心 `(0, 89.6, 13.4) mm` 均匀 **k = 0.98**；53 帧 shape delta 同比缩放 | bbox **219.4×251.1×232.1 → 215.0×246.1×227.5 mm**（stock 207.9×247.9×204.9） |
| 颈环 | 24 顶点颈环（`cf_s_Faceneck`）**钉死不动**；以到颈环折线的距离做 smoothstep，25 mm 外才是全量缩放 | 钉死顶点位移 **0.000000 mm** → 颈↔身体接缝仍 **0.0163 mm** |
| 副作用 | 无：法线 / UV / 颜色 / 权重 / 索引 / AABB / 顶点数 / 三角数 全部未动 | 边应变 max 0.130 / p99 0.051（>10% 的 11 条全在被下颌遮住的喉部） |
| 与发型 | 前发→头皮最近距离 0.89 → **1.56 mm**（更不会穿模） | — |
| 实拍回执 | 同机位 bald 对照（`head=default`） | 正面 **369 vs 368 px（+0.3%）**、脸特写 **505 vs 506（−0.2%）**、高 **658 vs 662（−0.6%）** |

**侧视深仍 +11%**（381 vs 342 px）：那是源脸的鼻/下颌前凸（形），不是尺寸；拉平它就会把脸做小。

## 构成

| 层 | 谁决定 | 本件取值 |
| --- | --- | --- |
| 骨架 / 表情 / 挂点 / 颈环 | prefab 上的 `Avatar` + 42 根 `cf_J_*` 骨 | **原版**：53 条 blendshape（名字+顺序与源一致）、42 骨、颈环骨 `cf_s_Faceneck` 全部保留（颈孔顶点权重已按 stock 约定改投该骨） |
| 面皮网格 | `p_cf_jm_head_hanabi` 的 `cf_O_face` | **源脸 3157 v + stock 后脑帽 300 v + zipper 桥接带 38 v + 颈孔重采样 8 v = 3503 v / 5322 tri**（后脑水密、颈孔与身体领口共边） |
| 脸皮 albedo | 材质槽 `_Create_jm_main_skin_head` | 头包内材质 `cm_m_face_hanabi` → 包内 `cf_t_head`（512² 源图集，未改一个像素） |
| 眼 | 材质 + 贴图 | `cm_m_hitomi_L/R_hanabi` → `cf_eye_01` / `cf_eyepipil_00` / `cf_eye_white_00_00`（全在头包内，与取眼器选的 `mt_eye[845_070]` 无关） |
| 眉 / 睫 / 眼睑 | 材质 + 贴图 | `cm_m_mayuge_hanabi` → `cf_eyebrow_abs`、`cm_m_eyelash_up_hanabi` → `cf_eyelash_up_03`、`cm_m_eyelid_hanabi` → `cf_t_head` |
| 脸型 | 51 个 `shapeValueFace`（预设）→ shape 表 → 骨 TRS | 交付包内表为 stock `cf_anmShapeHead_00`；脸型随**预设**而非网格 |

**两条实测约束**（详见 `docs/parts/26B-面部-脸皮与妆面通道.md`）：

1. 脸皮只有"头件自带材质 + 包内静态图集"这条路能上屏。默认材质 `cf_m_head_00` 的 `_Create_jm_main_skin_head` 是游戏运行时合成的 RenderTexture，`bo_head` 第 11–14 列的贴图不参与（贴图纸上画标记两轮实测均不显）。
2. 图集与网格成对：`cf_t_head` 的 UV 属于本包那颗 `cf_O_face`，不是 `oo_base` 的 stock 网格。

## 后脑壳合并

源网格本来只是一张**脸壳**：背部开口是一个 **38 顶点的边界环**（弧长 766 mm，越过颅顶 z≈87、绕耳后到后颈，z 到 −72.6），后脑是空的。本版把 stock 的**后脑帽**缝上去补完整。

| 步骤 | 做法 | 结果 |
| --- | --- | --- |
| 源网格清理 | 907 个重合顶点对里 **175 对**位置/UV/法线/权重/53 通道 delta 全同 → 焊接；剔 1 个退化三角 | 3322 v / 4679 tri → **3157 v / 4678 tri**（另 732 对是 UV 缝/重合壳，焊了会毁图集或改表情，保留） |
| 取 stock 后脑帽 | 源后环投影到 stock 表面 → 沿 stock 边闭合切线的 Dijkstra，从枕部灌水取帽 | **538 tri / 300 v**，边界环 60 v（不含颈孔、不含 stock 耳朵） |
| 缩放 | 绕颅中心 `(0,100,0)` 均匀 **s = 1.086**（源头整体比 stock 大 5.8%） | 帽环↔源环 15.4 / 24.6 mm（p50 / max） |
| Laplacian 调和弯曲 | 帽环拉到「各自最近源环点沿法线内缩 1.5 mm」，环深>6 的顶点位移固定 0，中间 227 个顶点解均匀 Laplacian | **接缝恒 1.5 mm**（p50 = p95 = max 1.50）；环位移 p50 14.9 / max 23.8 mm |
| zipper 桥接带 | 按**最近点对应**（不是弧长起点，v1 就是这里错了半圈导致 98 个三角横穿颅腔 = 冠顶「鳍」） | **98 tri**，边长 p50 11.7 / max 36.5 mm，总面积 2038 mm²（v1 为 86 922 mm²） |
| 冠顶外凸 | 冠顶（y>150、距源面<40 mm）91 个新顶点对源面的符号距离 | **p50 −3.5 / max +0.00 mm**（无一外凸 >3 mm；v1 为 +110.75 mm） |
| 权重 | 整帽改投 `cf_s_Facescale`：α = 1 − 0.20·(d/dmax)^0.6，接缝 1.00 → 内部 0.80 | 帽 **300/300**、带 **38/38** 主导骨 = `cf_s_Facescale`；`cf_J_FaceUp_ty` 残留 mean 0.086 / max 0.200；权重和恒 1.000000；骨索引 max 33/42 |
| UV | 源环邻近三角在图集上的实测肤色 = (241,195,186)，v1 补丁色 (247,223,221) 偏白 → 把帽+带 UV 重投到图集自由块 **px(454,128)+12×12，色 (240,188,178) std 0.0** | **图集未改一个像素、未新增材质槽**；后脑不会黑、也没有「淡色圆顶」 |
| morph | 53 通道名/序/哈希/fullWeights 不变；stock 后脑 53 通道 delta 实测全 0 | 新顶点 delta 全 0；源 delta max 23.6 mm 原样保留 |

**水密**：重坐标焊接后 3009 v / 5229 tri；边界边 **1066**（= 合并版 1058 + 颈孔重采样新增的 8 条）；非流形边 **189 = 源同数**（源固有 pinched 顶点，未新增）；**开环 30 个**（与合并版完全相同，无新增开环）；源后环 **38 条边界边全部闭合**；剩余开口全是源自带（眼裂、嘴腔、睫毛条带、颈孔）。

## 头颈对齐修缮

源脸自带的颈孔与 HC 身体颈顶**不配套**：源颈孔是 16 顶点环，中心偏 **(0, −5.4, −9.0) mm**（|d| **10.5 mm**）、半径大 1.14 mm、平面倾角 19.6° vs 29.5°（差 9.89°），16 点**全部落在身体领口平面下侧 −1.85…−21.98 mm**（典型 7.2）→ 身体领口边缘整圈外露，即所见**颈底台阶 1.9–22 mm**。

| 步骤 | 做法 | 结果 |
| --- | --- | --- |
| 定位基准 | `oo_base.unity3d` 里 `cf_O_face`(stock) 与 `o_body` 两个 SMR 到 prefab 根均为单位矩阵；用 `cf_s_headlink` 的 bindpose 得头局部↔身体系**纯平移 T = (0, +1465.95, −45.86) mm**（与环心差 0.011 mm，两条独立推法一致） | **stock 头颈孔 ≡ 身体颈顶环，逐点 max 0.0163 mm**（原生即共边；0.0163 mm 就是 bundle float32 量化底噪） |
| 颈孔 16 → 24 v | 环序最近点映射 16 个旧顶点到领口顶点，余 8 个（`23 19 17 14 12 9 7 3`）插入到对应边界边（剖分 8 个邻接三角，1→2），新顶点位置 = 领口坐标 | **+8 v / +8 tri**；颈孔 24 顶点逐点对应领口 24 顶点 |
| 过渡形变 | cotangent 调和 Laplacian，**R = 35 mm**，颈孔钉死 + 区域外边界固定；**位置重合但未焊接的顶点簇同步位移**（329 簇 / 830 点，否则会裂 0.5–1.5 mm 发丝缝） | 区域 109 v / 124 tri；**实动 44 v**，max **19.56 mm**（p50 3.23 / p95 17.67）；**0 翻面**；边长比 max 1.503（仅 3 条 >1.3×，均在前颈裙） |
| 权重 | 颈孔 24 v → `cf_s_Faceneck` **1.000**（与 stock 头颈孔一致）；过渡带 `w_Faceneck = smoothstep(1−d/35)`，其余仍 `cf_s_Facescale` | 重写 151 点；`w_Faceneck>0.01` 121 点；权重和误差 0；最大骨索引 33（未引新骨、不碰嘴/下巴骨） |
| 法线 | 区域 183 v 面积加权重算 + 259 v 一次平滑（0.45 self + 0.55 1‑ring） | 与旧法线夹角 p50 4.7° / max 58°（集中在隐藏的颈裙内壁）；跨缝明暗连续 |
| morph | 颈孔 53 通道 delta 实测 = 0；颈裙 23 通道 ≤1.43 mm 作相对偏移原样保留；新 8 顶点沿剖分边插值 | 53 通道名/序/哈希不变，delta 顶点数仍 **51523** |
| UV | 8 个新顶点沿剖分边插值（`u 0.1325–0.1369 / v 0.1137–0.1288`，面部图集皮肤区） | 图集零修改、无新材质槽 |

**结果**：新颈环 ↔ 身体领口 **p50 0.0100 / max 0.0163 mm**（反向 p50 0.0078 / max 0.0163）→ **几何台阶 0**（与 stock 头↔身体的原生值完全相同）；边界边 1058→**1066（+8，正好是插入的 8 条环边）**，开环 **30→30（无新增）**，0 新退化三角，8 个新三角 min 面积 1.059 mm²。

## 配件网格修复（眨眼爆刺 / 表情共形变）

一次性构建把脸皮/睫毛/牙/舌几何换成源网格时只写了通道**声明**没写 delta 帧，眼睑被写成 152 顶点坍到一点却仍带多骨权重→眨眼时骨骼动画把重合顶点扇成尖刺、睫毛/眉/牙/舌不随脸皮动。修复（`tools/head_acc_fix.py`，只动配件网格与眼睑，脸皮 51523 帧 delta 逐字节不变）：

| 网格 | 做法 | 读数 |
| --- | --- | --- |
| `cf_O_eyelash_up`/`cf_O_mayuge`/`cf_O_tooth`/`o_tango`/`cf_O_canine` | 这些副本在交付件里本就 `m_Enabled=0` + 隐藏材质（可见的同类几何是 `cf_O_face` 的子网格，跟脸皮自己的通道动）→ **清空副本的合成帧**（不留 delta），避免被游戏重新启用时双画 | 逐网格 `vertexCount=0`（清帧后）；可见几何集中在 `cf_O_face` |
| `cf_O_eyelid` | 坍缩到单点 + 全顶点绑单骨 weight=1、清空帧（零面积三角恒不可见、单骨不扇形；painted 脸皮已提供眼睑） | 152 v → bbox min==max，骨 22 |

> 早期版本曾把脸皮 delta 按“与脸皮最近顶点”转移到这些副本上；审计证明副本是同源区域的偏移副本（未走整体归一化），最近点会落到相邻壳层（睫→情绪贴花块、眉→眼睑幅 14.66 mm、犬齿→唇肤），该路线已移除，不要再接回。

验收：桥接眨眼连拍 `eye_f00_def_cl=0/50/100` 全程无尖刺、睫毛随睑下合；`smile` 口型开合见牙。方法论见 `docs/common/10-头脸配件网格-死通道与坍缩网格.md`。

## 验收

只认游戏内桥接实拍（`artifacts/HCHeadBridge/`，口径见 `docs/preview/13-桥接API.md`），离线预览器不覆盖面部管线。
`preview/` 里的图是桥接实拍裁图（**过程渲染目录已清理**，下表“轮次”仅作出处存档）：

| 文件 | 内容 | 实拍出图 |
| --- | --- | --- |
| `preview/face_front.png` | 正面（带身体、`hide=hair`） | `f3/p1_face_front.png` |
| `preview/face_side.png` | 侧面 | `f3/p1_face_side.png` |
| `preview/face_back.png` | 背面：后脑完整闭合、无洞、冠顶无鳍 | `f3/p1_face_back.png` |
| `preview/face_3q.png` | 3/4 侧 | `f3/p1_face_3q.png` |
| `preview/expr_smile.png` | 微笑（表情通道正常，morph 未变） | `f3/p1_expr_smile.png` |
| `preview/expr_close.png` | 闭眼 | `f3/p1_expr_close.png` |
| `preview/face_shape.png` | 正面 + 脸型参数（19 个滑块，见下；`subject=head` 只渲头件） | `p4/p_face_shape.png` |

> 这 7 张拍于 ② 电平修正与 ③ `m_CastShadows=1` 之前：当前包的形状、UV、表情、材质指派与它们完全相同，
> 差异只在下颌↔颈多一层接触阴影与皮肤电平 −2（前视全图 `mean|Δ|` 0.35/255）。

- 四视图与表情图均为 **bald（`hide=hair`、保留身体颈）** 同机位实拍：颈环与身体领口共边已可见；
  只渲头件时（如 `face_shape.png`）颈孔是开放边界、能看进头内部，**属正常**。
- 头颈衔接的**合格门禁** = **bald（`hide = hair`、保留身体颈）无遮挡**实拍 + 同机位 stock 头对照；
  **不得**用头发/衣领遮盖后宣称无缝。

复跑：

```powershell
& $py out/bridge/run_round.py --cmd-name cmd_<轮次>.json --dest-name <轮次> --timeout 300
# cmd json 放在 out/bridge/ 下（命令键：head / shapeSet / expr / hide …），
# 实拍输出到 out/bridge/<轮次>/；判据与命令键见 docs/preview/13-桥接API.md
```

## 脸型配方

`shapeValueFace[51]` 的 19 个非默认值（其余 0.5），最小二乘自源 16 骨 δ，最差位置残差 9.62 mm（下巴 y 不可达）：

```
3=0.48508 7=0.49884 9=0.46928 13=0.24845 14=0.34707 24=0.00153 25=0.49988
26=0.20028 27=0.49984 29=0.49989 35=0.47913 38=0.49916 40=0.49987 42=0.49988
46=0.43854 47=0.01781 48=0.51159 49=0.16179 50=0.49956
```

产生方式见 `tools/face_shape_solve.py`（重跑即解出该配方与残差）。
游戏内可用桥接 `shapeSet "3=0.48508;7=0.49884;..."` 复现。

## 实测读数

| 项 | 读数 |
| --- | --- |
| `cf_O_face`（本包，最终） | **3503 v / 15966 idx / 5322 tri / 53 blendshape / 42 骨 / 10 submesh** |
| └ 构成 | 源脸 3157 v（4678 tri）+ stock 后脑帽 300 v（538 tri）+ 桥接带 38 v（98 tri）= 3495 v / 5314 tri，+ **颈孔重采样 8 v / 8 tri** |
| └ submesh 三角数 | `[0, 3222, 442, 168, 152, 324, 558, 216, 200, 40]`（帽+带+颈孔新三角并入 submesh[1] hz_skin；submesh[0] hz_hide 为 0） |
| └ 颈环 | 24 v（= stock 颈孔 = 身体颈顶），权重 `cf_s_Faceneck` 1.000 |
| `cf_O_face`（源 花火，修正后） | 3322 v / **4679 tri** / 53 blendshape / 42 骨（旧文档写 9358 tri 是把 u32 索引按 u16 读的误读） |
| `cf_O_face`（stock） | 3446 v / 6174 tri / 53 blendshape / 42 骨 |
| 本包 bbox（头局部 mm） | x[−107.5, 107.5] y[−33.5, 212.6] z[−100.3, 127.2]（缩放前 219.4×251.1×232.1） |
| stock bbox（同坐标系） | x[−103.9, 103.9] y[−40.6, 207.2] z[−95.1, 109.8]（207.9×247.9×204.9） |
| 尺寸归一 | k = 0.98，绕 `(0, 89.6, 13.4) mm`；位移 max 2.94 / mean 2.08 mm；颈环 24 v 钉死（位移 0） |
| 顶点属性回读误差 | 位置 **7.4e-06 mm** / 法线 3.0e-08 / UV0 3.0e-08 / 权重 3.0e-08 / 骨索引完全一致 |
| 索引格式 | u32（`m_IndexFormat = 1`），15966 idx = 5322 tri，缓冲 **406368 B**（stride 40/44/32） |
| 头颈接缝 | 新颈环 ↔ 身体领口 **p50 0.0100 / max 0.0163 mm**（= stock 原生值） |
| 水密 | 边界边 **1066**、开环 **30**（均无新增）、非流形 189 = 源同数、0 新退化三角 |
| 脸皮槽 | `_Create_jm_main_skin_head` → `cf_t_head` 512×512 fmt4，alpha 全 255 |
| 脸皮重上色 | 线性空间 `new = texel × (target/base)**w`，target `(1.0, 0.7369, 0.6567)`（= 角色皮肤色 × 整脸电平修正 `(1, 0.962, 0.979)`）；107 289 纹素改（40.9% 图集），墨线 / 特征 / UV 区外纹素 **moved 0**，alpha 逐字节不变 |
| 投影 | `cf_O_face` 的 `m_CastShadows = 1`（同 stock）：下颌给脖子、刘海给额头投影，否则头↔颈是一条硬边（颈侧 G 197 → 183） |
| 妆面槽 | 10 个 stock-UV 贴花槽（`_expressionmap` / `_Lip_texture` / `_Lip_line_texture` / `_Nose_texture` / `_Cheek_texture` / `_Detail_mask_01` / `_Detail_mask_02` / `_Texture2` / `_shadematcap` / `_Lamp`）→ `cf_black_makeup`（黑图，**不是 null**） |
| 描边 | `_Line_power = 0` / `_Line_color_power = 0`（关掉按岛描的描边 hull）、`_Rim_color.a = 0` |
| 默认材质下 live 脸材质 | `cf_m_head_00` / `lif_main_skin_head` / `_Main_texture` 属性不存在 / `_Create_jm_main_skin_head` 为 1024² ARGB32 RT |
| 贴图列是否上屏 | 否（标记测试 `out/bridge/mk1`、`out/bridge/cb1` 两轮均不显） |
| 源→游戏正面相似（4 landmark） | `sx 1.24860 sy 1.34751 t (0.00, −11.77) mm`，残差 max 0.52 mm |
| 实拍机位 | `size=(0.20,0.30,0.22) dist=0.847 fov=24`，`1 px ≈ 0.44 mm` |
## 文件

| 文件 | 大小 |
| --- | --- |
| `abdata/chara/MOD/hanabi/hanabi_head01.unity3d` | **4786096 B**（SHA256 `A745DBCC…3B311EFD`） |
| `abdata/chara/MOD/hanabi/hanabi_eye.unity3d` | 33799 B |
| `abdata/chara/MOD/hanabi/hanabi_face_tx.unity3d` | 151912 B |
| `abdata/list/characustom/000_845050_hanabi_head01.unity3d` | 1477 B |
| `preview/`（7 张桥接实拍裁图） | 共 2643130 B（清单见「验收」表） |

数据与脚本（可复现）：`tools/face/`（`meshio.py` 网格读写 + 按问题分步的 `step*.py`，见该目录 `README.md`）；
合头/颈对齐归档在 `tools/head_merge/`（`s25_fix.py`/`s26_write.py`/`s27_verify.py` 后脑缝合、`s28_build.py`/`s29_write.py`/`s30_verify.py` 头颈对齐）。
过程产物（`out/scratch/**`、各轮桥接渲染目录）已清理，硬数据已收录 `docs/parts/26C` 与本文件。