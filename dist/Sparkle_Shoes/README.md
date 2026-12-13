# Sparkle_Shoes — 花火 鞋（HoneyCome hardmod）

## 装法

1. **先装 `HC_Heelz` 插件**（`dist/HC_Heelz/`，见其 README）。不装插件 = 鞋子按静置态摆放，**整只沉到地面以下 42.2 mm**：本鞋鞋腔是按 21.2° 斜腔做的，平底脚踝姿态下必须由插件把脚摆成高跟态才对得上。
2. 把 `Sparkle_Shoes/abdata/` 整个覆盖进 `D:\game_copy\HC\abdata\`（保留目录结构），`BepInEx/` 里的预设同样按目录结构覆盖，然后**重启游戏**（HC 不热重载 bundle）。
3. 卸载 = 删掉下面 4 个文件。

```
abdata/chara/MOD/hanabi/cloth/hanabi_shoes01.unity3d            鞋模型 + 材质 + 贴图（2 278 651 B）
abdata/chara/thumb/hanabi_shoes.unity3d                         缩略图（92 086 B）
abdata/list/characustom/000_845601_hanabi_shoes.unity3d         列表行（ID 845601）
BepInEx/plugins/SwdzHighheels/config/o_shoes_huahuo01_618.json  高跟预设（157 B）
```

游戏内位置：捏人 → 服装 → **鞋子** → 名字 `[hanabi] 花火シューズ`（追加在列表末尾）。选中后插件按「渲染器名 `o_shoes_huahuo01` + 618 顶点」自动套用预设 `height 0.034 / angle 21.2 / toe 0`，鞋底正好落地；换鞋或脱鞋后脚回到原版。

## 内容

| 项 | 值 |
|---|---|
| 网格 | 单网格 `o_shoes_huahuo01`，**618 顶点 / 900 三角面**，单子网格，1 个材质 `m_cf_shoes_pumps00` |
| 蒙皮 | 模板 8 骨（`cf_j_foot_L/R`、`cf_j_toes_L/R`、`cf_s_leg02_L/R`、`cf_s_leg03_L/R`），bindpose 沿用模板；实际有权重的只有 foot/toes 4 根（222 / 222 / 110 / 110 顶点），腿部 4 根权重为 0；每顶点权重和 1.000 |
| 贴图 | 主图 `t_cf_shoes_pumps00_t` 2048×1024 RGBA32（源件 `衣服.png` 直出，12 层 mip）；色罩 `t_cf_shoes_pumps00_mc` 全红、法线 `t_cf_shoes_pumps00_n` 平坦 `8080FF`、DetailMask `t_cf_shoes_pumps00_md01` 全黑；MatCap `t_cf_matcap06` 用模板自带的那张 |
| 颜色 | `defMainColor01..04` 置白，鞋面即源图原色 |
| 列表列 | 改 `26`(ID 845601)、`42`(名)、`31`(MainAB)、`37`(MainTexAB)、`5`(ColorMaskAB)、`67`(ThumbAB)、`68`(ThumbTex)；`32`(MainData) 保留模板 prefab 名 `p_cf_shoes_pumps00`，`34`/`6`(贴图名) 不变；鞋类专列 `62`/`129`/`60` 按复制源行（原版同一双 `co_shoes` 行 ID 9）取值 |
| 缩略图 | `assets/icon/sparkle_avatar_1306.png` → Sprite `p_cf_shoes_hanabi_thumb`(+`_b`)，128×128 RGBA32 内联；底包用 `chara/thumb/co_shoes_00.unity3d`（与既有四套交付物的底包都不同） |

## 来源与参数

- 源：`blender/花火1.0_Tpose_鞋.blend`（材质「鞋子」），经贴合：相似变换 `s=1.50` + 绕 `cf_j_foot` 反旋 −21.2° 落到静置版（中间产物不入库，复跑命令见 `docs/parts/24-足部-鞋与高跟.md` §5）。
- 模板：`p_cf_shoes_pumps00` / `o_shoes_pumps00`（列表 ID 9，`chara/co_shoes_00.unity3d`）——8 骨、1 材质、1 子网格、顶点通道正好是 `pos/normal/tangent/uv0(half)/weights4/indices(uint32)`，与写网格工具的通道集一一对应；另两个候选 `tundere00` 有 103 骨、`boots1` 10 骨 5886 顶点，都要么多出用不到的骨、要么多一个槽。
- 高跟参数：`height 0.034` / `angle 21.2` / `toe 0`（21.2° = 源件鞋腔自身倾角）。预设与渲染器名、顶点数三处互相印证：`o_shoes_huahuo01` / 618 / `o_shoes_huahuo01_618.json`。
- 校验（对**成品包**复跑）：
  - `heel_pose`：鞋底最低 **−0.0 mm**（目标 0 ± 2）、脚出鞋外 **0/1128**（原版基线 48 点 / 6.5 mm）、鞋进身体 **0/618**（最深 −0.9 mm，原版基线 138 点 / 12.2 mm）、边长比 `1.000…1.000` 出带 0 条，VERDICT OK。
  - `cloth_verify --poses tpose`：陷入 0、像素穿模 0.00%、T-pose 应变 p99 0.000、缝分裂 0、浮空 0.3 cm²，PASS。
  - `hc_equiv`：主包 / 缩略图包 / 列表行包 HARD=0（整目录 batch 亦 HARD=0）；`hc_validate_bundle` 三包全 OK。

## 已知限制

- **必须配 `HC_Heelz`**：不装插件时鞋底在 −42.2 mm，整只埋进地面（见装法第 1 条）。
- 鞋按 `s=1.50` 放大（源鞋只有 HC 脚长的 0.72，放大后 1.08 倍），观感是厚底／厚跟；相似变换不允许单向压扁，改比例要回 T04 重拟合。
- 喉口有 2 个顶点在「严格 40 mm 口径」下出鞋 5.97 mm——那是脚背从鞋口露出的正常部分，T02 分区口径为 0。
- 源鞋没有内底几何，鞋腔只是一层壳，脚是「贴着壳内面」而不是坐在内底上：`_Cull = 2`（背面剔除）下从鞋口看进去是透的，实机看着就像脚陷进鞋里。这是**源件鞋型与材质剔除行为**，不是包写错；要判断实机长什么样，看 `--mode game` 的预览，不要看 `texture/flat/heat`。
- 鞋帮是深口（口沿高出踝关节 52.6 mm，泵把鞋通常 0–15 mm），脚会坐得很深；这是源件鞋型，不是贴合错位——`heel_pose` 的 0/618、0/1128 说明鞋与脚没有互相插进对方。
- 色罩按 `docs/parts/21` §2.6 取全红 ⇒ 游戏内只有 Color01 一个可调色通道；`_Lamp` 槽沿用原版的外链贴图（原版 `co_shoes` 材质同样如此）。
- 预览图：`01–04` 是高跟态（`heel_pose`，默认口径 `game`，`height 0.034 / angle 21.2 / toe 0`，红=鞋、蓝=腿脚；前 / **右侧** / 三口 / 足部近景；左右以角色为准，`02_side` 取的是角色右侧——与实机同手性，鞋侧看到的穿帮落在同一侧）；`05_texture_rest_three.png` 是**静置态**的贴图与 UV 核对图（`hc_preview --mode texture`）；`06–08` 是**不装插件**的静置态（鞋底 −42.2 mm，正是插件要补的那一段）。`game` 是游戏口径：单 z-buffer、按材质 `_Cull`、不遮素体，和实机一致；旧的 `flat/texture` 是双面 + BodyMask，会把鞋口内侧遮掉，看起来永远正常。

## 实测读数

本件的实测读数（权重、包围盒、门禁、两态），复跑方式见 `docs/parts/24-足部-鞋与高跟.md` §5。正文已出现过的数值不在此重复。

| 项 | 读数 |
| --- | --- |
| 权重和分布 | 单骨顶点 572、双骨顶点 46 |
| 包围盒（放大后） | 229 × 96 × 128 mm |
| 单层壳朝向判定 | 900 面中 888 面朝外 |
| 包结构 | 1347 条 preload、3 条容器（preload 与容器自洽） |
| 深口鞋 `collar` | 口沿 127.9 mm / 踝关节 75.3 mm |
| 摆姿与边长比 | `lift` 摆姿脚底位移 dy 48.0 mm；`edge_ratio` 1510 条边全在 [0.8, 1.25]（无一条出带） |
| 门禁快照 | `HARD=0 / REVIEW=5 / PASS=42`，共 22 项检查；REVIEW 明细中带 `R=3`、`R=1` 各一条 |

## 与 `Sparkle_Socks` 同穿（鞋不动的口径）

鞋包**未修改**（sha1 `276bde8f4eb2f52233f64d3af9e3134576828427` 未变，部署轮的 `deploy_report.json` 里 `shoes_untouched` 两项均同此值），同穿问题在袜侧解决：
当前配套袜包 `hanabi_socks.unity3d` = sha1 `302fb7313b87ed31092cc1eecf93c73d94345035` / 1 613 967 B（几何=两态让位 + 回焊，6416 v）。
袜（里层）在鞋覆盖区沿素体法向向内让位（`tools/cloth_inner_fit.py`，`--floor 0.1 mm / --margin 0.3 mm / --collar-cut 3 mm`）。

| 状态 | 相交对（前→后） | 露头顶点（前→后） | 最深（前→后） | c 真穿壁（后） |
| --- | --- | --- | --- | --- |
| 静置（height 0） | 229 → **104** | 146 → **13** | +9.22 → **+6.51 mm** | **0** |
| 高跟（0.034 / 21.2 / 0） | 261 → **114** | 153 → **15** | +7.31 → **+4.61 mm** | **0** |

剩下的相交/露头全部归入三类豁免（`docs/common/06 §20.4`）：a 鞋口穿出、b 鞋源设计开口带、
u 几何不可满足（鞋面在该处离素体只剩 0.00–0.77 mm，中位 0.15，袜无法同时不进皮又不进鞋壁——3 个顶点，列清单不硬压）。
静置态不是可穿戴配置（鞋底 −42.15 mm），该态数字测的是“鞋错位”；修复约束以高跟态为准，两态取最紧。

实拍（桥接 `subject=body`）：同穿轮 20 张（`cloth "socks:845620,shoes:845601"`，`foot` L/R × front/three/down、
`toes` L/R front、`shin` L/R left；同机位另拍只穿袜对照 20 张）20/20 `ok=True`、`errors=[]`；
组合部署轮再加 `top:845010` 拍 11 张（`foot` L/R × front/three、`toes` L/R front、`shin` L left、`waist` front、
`neck` front + 只穿袜 `foot` L/R front），11/11 `ok=True`、`proc=0`；
袜面未穿出鞋壁、袜筒从鞋口自然穿出、无黑缝/破面。
