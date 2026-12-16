# Sparkle_Socks — 花火 袜（HoneyCome hardmod）

## 装法

**当前状态：已装入 `D:\game_copy\HC`**（游戏需重启后生效，HC 不热重载 bundle）。卸载 = 删掉下面 4 个文件。

把 `abdata/` 覆盖进 `D:\game_copy\HC\abdata\`（保留目录结构）后重启游戏。四个文件（实测大小、md5、sha1）：

```
abdata/add914_00                                          1 687 B  md5 2235B240A388AAB3893752CA0DFEB541  sha1 C2B301C1FFE6FAA3701E583BB03C746CC8DB6CF0
abdata/chara/MOD/hanabi/cloth/hanabi_socks.unity3d    2 914 217 B  md5 AC21B9FC6CA01C540BC8DD505F24DA5F  sha1 110E002DF87E2AE2C7939EF737187CA094B527C8
abdata/chara/thumb/hanabi_socks.unity3d                 82 220 B  md5 C0DBE8737210C6CF2B7A3A3269A8674B  sha1 786999EC0F5882FE7A94EF8538599B90424B15B1
abdata/list/characustom/000_845620_hanabi_socks.unity3d   1 553 B  md5 9A6537EA5A4EF79788383A99782F8521  sha1 320BC81FDBDA89AFC7B1ADF2A5596C0EB443F54B
```

游戏内位置：捏人 → 服装 → **袜子** → `[hanabi] 花火ソックス`（ID **845620**）。列表行 27 列：第 26 列 id `845620`、第 42 列名、第 33 列 manifest `add914_00`、第 31/37/5 列主包、第 32 列 mainData `p_cf_socks_tundere00`、第 34 列主贴图 `t_cf_socks_tundere00`、第 6 列色罩 `t_cf_socks_tundere00mc`、第 68 列 sprite `p_cf_socks_hanabi_thumb`；`add914_00` 登记三条 bundle（主包 / 缩略图 / 列表），每条 16 字节 `AssetBundleHash` = 该交付文件 md5（3/3 逐个比对一致）。CAB 名（实测）：

```
主包      CAB-fc83e948fee8db8ec1ca13f6b936ad81（另有同名前缀 .resS）
缩略图    CAB-eb55d51539a98ee3357d3b686ab23c8f
列表      CAB-e5493ddc37092e8bc62e5ae9731ca38d
manifest  CAB-0e47dc98f07da6b5aaecd215dc9e5ab7
```

## 当前版本（续接重建：源 upper + 踝下新脚壳）

- **网格**：单网格 `o_cf_socks_tundere00`，**4363 顶点 / 7284 三角面**，1 子网格、1 材质 `m_cf_socks_tundere00`。分件：upper **3372 v / 5321 t**（源袜切踝后保形）+ 新脚壳与 zip 带 **991 v / 1963 t**。
- **补全内容（几何）**：
  1. **upper（源网格延续）**：源袜映射游戏空间、脚部绕踝回平足 25.8998°、在踝高 y = 0.114 m（L）/ 0.116 m（R）切掉源脚片（`tools/sock_foot_new.py`，产物 `f1_keep.npz` 1368 v / 1637 t）。
  2. **适配推出**：把 upper 沿素体法向推到素体表面外 **1.0 mm**（法向位移场 + 邻域平滑 + 迭代压回）。顶点净空 `min 1.000 mm / p50 1.338 mm`；**面内弦切**（N=10 重心采样，检测「三顶点在外、面心已穿体」）仍穿体时，把该面长边（>6 mm）红绿细分（保持共形、无 T 接缝；UV 线性插值不变）再推，4 轮收敛：1637 → 5321 三角，面内最小净空 **+0.22 mm**（穿体面 0 个；N=13 重心采样）。
  3. **踝下新脚壳**：素体脚表焊接（同位置顶点合并）→ 沿素体法向按**鞋腔余量**自适应 offset（`min(1.2 mm, 鞋腔命中 − 0.3 mm)`，夹在 0.3–1.2 mm；鞋腔取高跟态 `heel_pose` 鞋面）→ 踝平面截齐 → 趾位截断 + **趾帽**（9 环收口）+ 焊合 + **面内弦切修复**（穿体面的顶点推到净空 0.95 mm，仍不够就细分长边后再推；L 2 轮 / R 3 轮，最大推 1.37 mm）→ 鞋腔偏移后的壳面最小净空 L +0.098 mm / R −0.038 mm（R 剩 2 面亚微米级）。L 476 v / 915 t / 环 35、R 474 v / 917 t / 环 29；到素体有符号距离 **min 0.854 mm**（无陷入）。
  4. **zip 带**：upper 踝环 ↔ 新壳顶环按共同中心角归并、共享顶点（无 T 接缝）：L 70 三角 / R 63 三角。
  5. 全网格到素体有符号距离：`min 0.854 / p05 0.904 / p50 1.333 mm`，`sink(<0) = 0`。
- **补全内容（UV / 贴图）**：
  - upper 保留源 UV（逐顶点与源一致）；新脚壳用**新 UV 岛**（不占旧岛）：L 图集 px x[470..694] y[798..1020]（u[0.2297..0.3391] v[0.0040..0.2208]），R px x[58..277] y[586..808]（u[0.0281..0.1352] v[0.2107..0.4275]）。踝环 u 沿源环 α 插值（原点 = 源环 UV 缝中点，`u_min/u_max` 归一），v 为环 0 → 趾尖 1 的调和场；背面 UV 缝沿「踝环背面 → 踵后 → 脚底 → 趾尖」切顶点复制。
  - 密度：新壳 `p50 0.82 (L) / 0.84 (R) px/mm`（环向钉在源环 u 刻度 1.05 px/mm，不足由 v 方向补）；源脚面 1.19–1.22 px/mm → 拉伸 ~1.42×。**未达 ≤1.3 约束**（见下节）。
  - 图集（2048×1024，源图集底）：L 新岛按**物理弧长重绘**菱格（相位场 `lattice_fit3`，D = 1.20 px/mm；环附近 50 mm 内按 smoothstep 混到像素相位保接缝连续）；R 新岛填源 R 脚岛纯色 `[52,43,43]`；岛外 **4 px 最近像素 padding**（防双线性采到背景蓝 `[116,125,153]` 的发蓝细线）+ 岛内 0.6 px 高斯软化。本次改图 70 240 px。
  - 贴图包：主图 `t_cf_socks_tundere00` 2048×1024 RGBA32（mip 12 层）；色罩 `t_cf_socks_tundere00mc` = `000000`（16×16，mip 1）；法线 `t_cf_socks_tundere00nm` = `8080FF`（16×16 平，mip 1）；`_Lamp` / `_Liquid` 槽沿用模板自带。
- **权重**：模板 103 骨表（骨对集合相等、顺序不同）；`weights4` 4363 行，全部取**素体表面最近点重心插值**（与皮肤同权重同变形；实引 19 根骨：thigh01-03 / leg01-03 / knee / foot / toes L,R）；每顶点权重和 **1.000000**；rest < 2 mm 的 570 条短边两端权重做连续化（L1 → 0）。
- **游戏内实拍复核（default 站姿，桥接 `meshDump` 已蒙皮 = BakeMesh）**：袜到素体有符号距离 `min +0.383 / p01 0.769 / p05 0.815 / p50 1.205 mm`，**陷入顶点 0 / 4363**；面内（N=10）穿体面 5 / 7284（0.07%），最深 −0.070 mm。修前同口径：`min −1.369 mm`、陷入 61 顶点（1.40%）、穿体面 340（4.69%）/ 最深 −1.857 mm（集中在膝上 y 420–560 mm，因 upper 沿用源件权重而源件与素体在该处权重 L1 差达 1.3）。
- **缩略图**：两张 128×128 内联贴图，`p_cf_socks_hanabi_thumb` 与 `_b` 均用 `assets/icon/sparkle_avatar_1306.png`；底包 `chara/thumb/co_socks_010_00.unity3d`（沿用，未改）。
- **形貌**：右侧长筒 + 尖齿袜口 + 膝下渐变 + 踝蝴蝶结；左侧短袜 + 菱格 + 荷叶边 + 吊袜带；两侧脚部已闭合（趾帽 + 脚底覆盖）。

## 校验（本部署包）

全部读回都在**游戏目录副本**上跑（`D:\game_copy\HC\abdata\`）。

| 项 | 实测读数 |
|---|---|
| `python -m mw gate check` 主包 | `HARD=0 / REVIEW=2 / PASS=39`；REVIEW：① `identity.abName` unverifiable——`m_Name = chara/co_socks_010_00.unity3d` 是模板件名、≠ `m_AssetBundleName = chara/MOD/hanabi/cloth/hanabi_socks.unity3d`；② `runtime.probe` unverifiable——`work/probe/` 无合格真值（T02 尚未产出） |
| `python -m mw gate check` 缩略图 | `HARD=0 / REVIEW=2 / PASS=22`；REVIEW：`skin`（包内无可用的蒙皮渲染器）+ `runtime.probe`（同上无真值） |
| `tools/ab/hc_validate_bundle.py`（4 个包） | 全部 `OK`：主包 2 914 217 B / 520 对象 / inner 2 文件 / externals 1 / preload 521 / container 3；缩略图 82 220 B / 5 对象；`add914_00` 1 687 B / 2 对象；列表 1 553 B / 2 对象 |
| manifest 哈希一致 | `add914_00` 三条 bundle 的 16 字节 hash = 三个交付文件 md5，**3/3 OK** |
| `hc_list_row.py list/show` 列表行 | kind 27 / id 845620 / `[hanabi] 花火ソックス` / 第 33 列 `add914_00` / mainData `p_cf_socks_tundere00` / mainAB `chara/MOD/hanabi/cloth/hanabi_socks.unity3d` |
| 三处逐字节同哈希 | 打包产物 = `dist` 包 = 游戏内包：**2 914 217 B，md5 `AC21B9FC6CA01C540BC8DD505F24DA5F`**（`add914_00` 1 687 B md5 `2235B240A388AAB3893752CA0DFEB541`）；同命令重跑包大小一致（2 914 217 B，仅 CAB 随机名不同） |
| `tools/orig_fidelity.py --name sock`（`--base-mesh work/verify/body.npz`） | 判决 **HARD**：PASS 22 / HARD 20 / REVIEW 7 / INFO 5 / HINT 2；`m10_face_min_sd_mm 0.115` PASS、`m10_face_inside_ratio 0.0` PASS、`m10_poke_fraction 0.0` PASS、`m10_strain_p99 0.1279` PASS、`m10_short_edge_strain_max 0.016` PASS、`m10_short_edge_weight_l1 0.0` PASS、`sink_mm 0.0` PASS、`m10_float_defect_mm 0.0` PASS、`new_selfint_pairs 0` PASS、`m11_pattern_period_ratio 1.0` PASS、`component_split/merge 0` PASS、`sole_coverage 0.9808` PASS、`unpaired_frac 0.0012` PASS |
| 包内渲染 `mw preview render --mode game --views legs,feet,front` | `RENDER> cloth ok=3 unruleable=0` |

## 同穿冲突计数（袜 × `Sparkle_Shoes` 鞋 `o_shoes_huahuo01` 618 v / 900 t）

口径：两态（静置 = T-pose；高跟 = 骨架 `heel(height 0.034 / angle 21.2 / toe 0)` 蒙皮两件）；参数 `collar-cut 3 mm`、`floor 0.3 mm`、`margin 0.3 mm`。分类：**a** 鞋口穿出（该点 (x,z) 列上鞋无面高于它）/ **b** 最近鞋面在鞋开口带（边界 1 环内）/ **c** 该处鞋壁距素体 < floor+margin（让位不可满足）/ **u** 未分类残差。**本版未对鞋跑 `cloth_inner_fit` 让位**（鞋腔约束只做在新脚壳构建时的 offset 里）。

| 读数 | 静置态 | 高跟态 |
|---|---|---|
| 件间相交对（sock↔shoe 三角对） | **192** = a 34 / b 27 / c 6 / u 4 | **198** = a 30 / b 28 / c 6 / u 7 |
| 露头顶点（鞋口线以下、在鞋面外侧） | **66** = a 18 / b 47 / c 0 / u 1（最深 5.97 mm） | **74** = a 23 / b 49 / c 0 / u 2（最深 34.06 mm，属 a 鞋口穿出） |
| 外件客观量 | 鞋边界边 79；rim rings=1 → 554/900、rings=2 → 766/900；鞋 ymax 73.9 mm | 鞋 ymax 127.9 mm |
| u 清单 | v4049（0.30 mm） | v3718、v4049（0.34 mm） |

u 类只有 1–2 个顶点（≤0.34 mm），其余均归入 a/b；`c` 类相交对 6 个来自鞋壁紧贴素体的位置。相交对未去重到顶点、`b` 的 rim(rings=1) 已覆盖 554/900 鞋面三角形，归并口径偏宽，读数按原样列出。

## 四域验收残留（基线 = `body.npz` 绑定姿势）

判决 **HARD**：PASS 22 / HARD 20 / REVIEW 7 / INFO 5 / HINT 2。

### HARD 20 条

| key | 值 | 性质 |
|---|---|---|
| shape_p95_mm / shape_hausdorff_mm | 72.51 / 83.01 | **必要适配**：源袜脚部为开口态、且比素体细（回平足映射与素体差 min −16.3 mm）；本版在踝下新建完整脚壳（源无脚趾/脚底结构）→ 与源形状距离必然大 |
| stretch_frac / stretch_max / stretch_patch_cm2 | 0.1228 / 7.0565 / 501.72 | 同上（外扩 + 新壳 + 细分重推造成的边长比） |
| texel_frac / texel_max / texel_patch_cm2 / texel_p95(REVIEW) | 0.0948 / 5.6237 / 181.33 / 1.5635 | 新壳纹素密度 0.82–0.84 px/mm vs 源脚 1.19–1.22（拉伸 ~1.42×，超 1.30 线）；**未达标** |
| new_boundary_mm / new_boundary_edges | 5065.0 / 499 | 仪器口径：新壳 UV 缝切顶点复制出的自由边（两脚各 ~600 mm）+ 细分后原边界边被对半切（每源边对应 2 条）；`new_boundary_prod_only_*` = 0（INFO） |
| seam_tear_mm / seam_tear_pairs | 447.49 / 60 | 仪器口径（源同 UV 键/重合顶点对的配对误差）；几何上源缝顶点组内位移一致（无真实撕裂）；设计开口另计 `seam_tear_design_mm 23.21`（INFO） |
| tex_p95 / tex_frac | 173.59 / 0.2079 | L 新岛贴图为**重绘**菱格（源脚岛已被替换释放），与源图逐像素比较必然有差（历史未重绘版为 0） |
| solo_iou_min | 0.6488 | 必要适配（单件剪影交并比，源无闭合脚） |
| m11_ring_amp_ratio | 0.2535 | 踝口荷叶边/齿形环幅度比（细分后环顶点集变化，环配对口径失真） |
| m11_attach_rigid_mm | 30.125 | 蝴蝶结等散件件内距离变化（适配位移所致） |
| tear_block_delta_px | 997 | 纹理版暗块像素增量（新壳重绘图案，旧与源逐像素相同） |
| crease_new_length_mm / crease_max_delta_deg | 440.29 / 179.29 | 新增折痕链（细分 + 踝前/足背折弯处），仪器 TOL=0 |

### REVIEW 7 条

`normal_p95_deg 18.41`（细分重推后法向偏离，源 15 线内 PASS / 30 线内 REVIEW）、`texel_p95 1.5635`、`new_flip_tris 11`、`flip_coverage 0.4031`、`m10_sink_disputed 403`、`tear_thin_delta_px 112`、`component_map_coverage 0.8966`。

### 本轮已消的前次 HARD/REVIEW

| 旧读数 | 现读数 | 修法 |
|---|---|---|
| `m10_face_min_sd_mm −2.129` HARD / `m10_face_inside_ratio 0.0266` HARD（高跟态面内弦切） | **+0.115 / 0.0** PASS（T-pose +0.167 / 0.0） | 新壳面内弦切修复（穿体面顶点推到净空 0.95 mm，不够再细分长边）+ upper 权重改素体表面重心插值 |
| `m10_strain_p99 0.1841` REVIEW | **0.1279** PASS | 同上（权重与皮肤同变形） |
| `m11_pattern_period_ratio 1.9997` REVIEW | **1.0000** PASS | 仪器口径修正：两岛互比用同一缩放倍率（原先各自按裁块尺寸挑倍率，高的那块缩一半 → 比值恰为整数倍） |

## 已知限制

- **纹素密度未达标**：新壳 0.82–0.84 px/mm，比源脚 1.19–1.22 低，拉伸 ~1.42×（约束 ≤1.3×）。环向被踝环连续性钉死（环 u 跨度 = 源环 UV 跨度 ≈1.05 px/mm），要提密度只能放大 v 方向尺度（现 `S_V=222`，需 ~300+）或重排图集岛位（新岛必须从源踝环处往外长，L 岛已到图集底 y=1020）。
- **静态面内弦切已清零**：T-pose +0.167 mm / 高跟态 +0.115 mm，穿体面 0；像素级 poke 两态均为 0。游戏默认站姿（桥接实拍口径）顶点 0 陷入、面内 5 / 7284 面（最深 −0.070 mm，亚像素）。
- 源 R 脚岛 UV 绕向自身为镜像（全负），新 R 岛沿用与其一致的全负绕向（未翻转）。
- 四域验收 M11 环/散件类（`m11_*`）与 `solo_iou`、`shape_*` 属「必要适配」与口径失真，未清零；四域判决仍为 HARD。
- `m10_face_*` 以 `body.npz` 为基线（不做相似变换）；默认的 `base_runtime.npz` 与 `body.npz` 差一个相似变换（s=0.9221，见 `docs/common/14`），所以统一用 `body.npz`。
- 未做鞋的 `cloth_inner_fit` 让位；同穿残差见上表（u 1–2 顶点、c 6 对）。
- 门禁 REVIEW 两条为结构性（`identity.abName` 模板件名、`runtime.probe` 无真值），不靠改名绕过。

## 预览

| 文件 | 尺寸 | 来源 |
|---|---|---|
| `preview/01_legs_f.png` | 1024×1024 | 本次交付渲染（素体 + FINAL5 + 新图集） |
| `preview/02_foot_side.png` | 1024×1024 | 本次交付渲染 |
| `preview/03_icon.png` | 128×128 | 未重出（头像图标，与缩略图同源） |
| `preview/04_ankle_l.png` | 1024×1024 | 本次交付渲染 |
| `preview/04_atlas.png` | 2048×1024 | 本次重出的图集 `tex_new.png` |
| `preview/05_cmp_source_ankle.png` | 2700×926 | 源（回平足、源图集） \| 交付 \| 差异红标（\|Δ\|>16：20.49%）三联 |
| `preview/game/` | 25 张 1024×1024 + 3 总览 | 离线中间件渲染（游戏口径：`mw preview render --bundle` 快照 + 同一 z-buffer / 背面剔除 / 颜色槽乘色）自定义机位：整袜 8 方位（`sock_a0..a315`）、脚部 6 向含脚底（`foot_b0..b270`、`foot_bsole`）、踝口/袜口近景（`ankle_c*`、`cuff_d*`）；总览 `sheet_01_whole.png` / `sheet_02_foot.png` / `sheet_03_ankle_cuff.png`，机位清单 `shots.json` |
| `preview/live/` | 30 张 1280×720 + 4 总览 | **游戏内桥接实拍**（`python -m mw live round`，游戏自制图 `TakeScreenshot`，角色穿着 `socks:845620`、`shoes:-1`、default 站姿）：整袜 8 方位（`live_whole_000..315.png`）、左脚 8 向（`live_foot_L_*.png`）、右脚 8 向（`live_foot_R_*.png`）、袜口近景 6 张（`live_cuff_*.png`）；总览 `live_sheet_01_whole.png` / `02_foot_L` / `03_foot_R` / `04_cuff` |
