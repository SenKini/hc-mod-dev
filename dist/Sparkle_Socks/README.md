# Sparkle_Socks — 花火 袜（HoneyCome hardmod）

## 装法

**当前状态：已装入 `D:\game_copy\HC`**（游戏需重启后生效，HC 不热重载 bundle）。卸载 = 删掉下面 4 个文件。

把 `abdata/` 覆盖进 `D:\game_copy\HC\abdata\`（保留目录结构）后重启游戏。四个文件（实测大小、md5、sha1）：

```
abdata/add914_00                                          1 687 B  md5 CA18E5D0FD19A12DCEC607C388A96EC0  sha1 30603D125EF45BF5ABFFBE1002043AC90F187037
abdata/chara/MOD/hanabi/cloth/hanabi_socks.unity3d    2 737 419 B  md5 9337FAB6015ECC874397A7ED6C0EEB51  sha1 82C94A7AAD31C67F3639564A58FE03AE17869D2B
abdata/chara/thumb/hanabi_socks.unity3d                 82 220 B  md5 C0DBE8737210C6CF2B7A3A3269A8674B  sha1 786999EC0F5882FE7A94EF8538599B90424B15B1
abdata/list/characustom/000_845620_hanabi_socks.unity3d   1 553 B  md5 9A6537EA5A4EF79788383A99782F8521  sha1 320BC81FDBDA89AFC7B1ADF2A5596C0EB443F54B
```

游戏内位置：捏人 → 服装 → **袜子** → `[hanabi] 花火ソックス`（ID **845620**）。列表行 27 列，MainManifest 列 = `add914_00`；`add914_00` 登记三条 bundle（主包 / 缩略图 / 列表），每条 16 字节 `AssetBundleHash` = 该交付文件 md5（3/3 逐个比对一致）。CAB 名（实测）：

```
主包      CAB-2804eb6377842e42c6886e86b5767d7c
缩略图    CAB-eb55d51539a98ee3357d3b686ab23c8f
列表      CAB-e5493ddc37092e8bc62e5ae9731ca38d
manifest  CAB-a28ff1daef52885a71095add67e9b79a
```

## 当前版本（普通服装流程，补形前）

- **网格**：单网格 `o_cf_socks_tundere00`，**1547 顶点 / 1972 三角面**，1 子网格（5916 个索引）、1 材质 `m_cf_socks_tundere00`，UV 与源袜逐顶点一致（源 UV 缝的重复顶点保留）。
- **几何**：
  - 第一步：源袜映射到游戏空间、脚部绕踝回平足 25.8998°（常量 `THETA_DEG`，`tools/sock_foot_new.py`）、脚片按平脚包围盒缩放；
  - 中间按普通服装流程整件处理：整只袜子作为一件连续件做保形碰撞修复（笼形位移场 + 整件浮空拉回），再对三角面内部做弦切穿透修正；不做逐件拆分、不做环带整体径向撑开；
  - 参数：`cloth_deform --grid 12,24,12 --lam 20,50,120 --iters 3 --polish 4 --loose 0.045 --float 袜子:0.010 --default-clearance 0.002`；`cloth_chord --margin 0.001 --smooth 6 --rounds 10`；
  - 源忠实修复（整件处理之后）：① 组级位移共识回焊——源侧位置重合的顶点在产物里按焊接组取同一位移，组内 spread 3.1e-14 mm；② 组级折痕松弛——只动折痕边对应两三角的 4 个角所属焊接组，一步均匀拉普拉斯 α=0.50，单组累计位移 ≤ 3.0 mm；③ 局部面内推出——对 3 个重心陷入素体的三角所属组沿最近体表面法向最小推出（0.995 mm / 0.874 mm）。修复后不再做整件弦切。
  - 脚部仍为源件开口态（脚趾/脚底开口），补形未做。
- **权重**：模板骨表 103 行；`weights4` 1547 行，实际引用 **19** 根骨（骨名去重；骨索引跨度 2–21，区间内 20 个槽位，索引 8 `cf_d_kneeB_L` 未使用，故实际 19 根），骨索引 max = 21；权重和实测 **1.000000（min = max）**。
- **贴图**：主图 `t_cf_socks_tundere00` = 源 `衣服.png` 2048×1024（RGBA32，**mip 层数 12**）；色罩 `t_cf_socks_tundere00mc` = `000000`（16×16，mip 1）；法线 `t_cf_socks_tundere00nm` = `8080FF`（16×16 平，mip 1）；`_Lamp` 槽 = 模板自带 `jm_lamp_05`（1024×1024 RGB24，mip 1，外置流 3 145 728 B）、`_Liquid` 槽 = 模板自带 `t_liquid_md`（512×512 BC7，mip 10）。
- **缩略图**：两张 128×128 内联贴图（各 65 536 B 载荷，mip 1），`p_cf_socks_hanabi_thumb` 与 `_b` 均用 `assets/icon/sparkle_avatar_1306.png`；底包 `chara/thumb/co_socks_010_00.unity3d`。
- **形貌**：右侧长筒 + 尖齿袜口 + 膝下渐变 + 踝蝴蝶结；左侧短袜 + 菱格 + 荷叶边 + 吊袜带。

## 校验（本部署包）

全部读回都在**游戏目录副本**上跑。

| 项 | 实测读数 |
|---|---|
| `python -m mw gate check` 主包 | `HARD=0 / REVIEW=2 / PASS=39`；两条 REVIEW：① `identity.abName` unverifiable——`m_Name = chara/co_socks_010_00.unity3d` 是模板件名、≠ `m_AssetBundleName = chara/MOD/hanabi/cloth/hanabi_socks.unity3d`；② `runtime.probe` unverifiable——`work/probe/` 无合格真值（T02 尚未产出） |
| `python -m mw gate check` 缩略图 | `HARD=0 / REVIEW=2 / PASS=22`；REVIEW：`skin`（包内没有可用的蒙皮渲染器）+ `runtime.probe`（同上无真值） |
| `tools/ab/hc_validate_bundle.py`（4 个包） | 全部 `OK`：主包 2 737 419 B / 520 对象 / inner 2 文件 / externals 1 / preload 521 / container 3；缩略图 82 220 B / 5 对象；`add914_00` 1 687 B / 2 对象；列表 1 553 B / 2 对象 |
| `tools/cloth_verify.py check --poses tpose` | **PASS**：sink `0`（`0.0%`，p95 `0.0 mm`）、float `0.0 cm²`、poke `0.00%`、strain p99 `0.000`、split `0` |
| `tools/acc_check_set.py` 专项（袜子三包） | **PASS**：CAB 唯一、AB 名唯一且无模板名残留；网格布局 `{0:40, 1:4, 2:32}`、权重和 1.000~1.000、骨索引 max 21/103 |
| `tools/acc_check_set.py` 全量（`abdata`） | **PASS**：25 个包全列，CAB 全部唯一、AB 名全部唯一且无模板名残留 |
| manifest 哈希一致 | `add914_00` 三条 bundle 的 16 字节 hash = 三个交付文件 md5，**3/3 OK** |
| 三处逐字节同哈希 | 暂存区包 = `dist` 包 = 游戏内包：**2 737 419 B，md5 `9337FAB6015ECC874397A7ED6C0EEB51`，sha1 `82C94A7AAD31C67F3639564A58FE03AE17869D2B`** |
| 包内渲染 `mw preview render --mode texture --views front/three/feet` | `RENDER> cloth ok=3 unruleable=0` |

## 形变读数（相对第一步产物）

基线为第一步产物（同拓扑逐顶点对应）；素体 `work/verify/body.npz`。

| 材质 | 顶点 | 三角 | 边长比>1.5 | 边长比<0.8 | 面积比出[0.6,1.7] | 位移 p50 / p95 / max (mm) | 到素体有符号距离 min / p50 (mm) |
|---|---|---|---|---|---|---|---|
| 袜子 | 660 | 1066 | 64 | 49 | 79 | 4.65 / 16.57 / 22.11 | 1.87 / 4.59 |
| 腿环 | 718 | 734 | 51 | 46 | 29 | 5.18 / 14.26 / 20.49 | 1.88 / 6.32 |
| 腿饰 | 169 | 172 | 0 | 67 | 42 | 1.62 / 3.28 / 3.36 | 1.99 / 2.67 |

全材质合计：边长比>1.5 共 115、<0.8 共 162、面积比出带共 150；到素体有符号距离全局最小 1.87 mm（无陷入）。

源忠实修复相对修复前几何的位移（全网格 1547 顶点）：p50 0.00 / p95 0.78 / max 3.37 mm，实际移动 493 顶点（31.87%）。

## 四域忠实度验收（新仪器）

`tools/orig_fidelity.py` 对部署包验收（`--prod-bundle`，源基准 = 原模型 `sock_src.npz` + 源贴图；四域：几何形状 / UV 与纹理 / 蒙皮与穿模 / 结构完整性）。判决 **HARD 19 / REVIEW 7 / PASS 23**（另有 INFO 1、HINT 2）。

已清零的硬缺陷：`component_split` 1 → **0**、`new_selfint_pairs` 3 → **0**、`m10_face_inside_ratio` 0.00162 → **0.00122（PASS）**、`crease_new_length_mm` 180.19 → **77.03 mm**、`seam_tear_mm` 1063.3 → **966.4 mm**（138 → 73 对）。

**读数口径（重要）**：bundle 内 uv0 以 half 精度存储，81.3% 顶点的 1e-4 UV 键被改写，因此同一几何在 `--prod-npz` 与 `--prod-bundle` 两条路径下的 `new_boundary_*` / `seam_tear_*` / `texel_max` / `stretch_max` 读数**不可横向比较**。已做因果验证：把 npz 几何的 UV 量化成 half 后读数与 bundle 逐位相同，换回 float64 后读数回到 npz 态；bundle 读回的网格与写入前的 npz 逐位等价（索引逐元素相同、positions float32 位相同）。同口径（纯几何，npz 路径）下本版相对修复前：new_boundary 44.50 → 17.11 mm、seam_tear 506.9 → 401.5 mm（135 → 46 对）、crease 180.19 → 79.18 mm；代价是 texel_max 3.99 → 7.53、stretch_max 2.85 → 4.73、shape_p95 31.28 → 32.84 mm。

### 残留 HARD 19 条

| key | 值 | 性质 |
|---|---|---|
| shape_p95_mm | 32.444（声明脚/踝适配带 y[0,0.12] 后 13.180，仍 HARD） | 必要适配：源袜比素体细必须外扩 + 第一步脚部缩放；源忠实与零陷体互斥 |
| shape_hausdorff_mm | 63.535 | 同上 |
| stretch_frac / stretch_max / stretch_patch_cm2 | 0.3307 / 6.5123 / 729.725 | 同上（外扩与脚部缩放导致的整体拉伸） |
| texel_frac / texel_max / texel_patch_cm2 | 0.317 / 10.7696 / 317.556 | 同上；texel_max 另含本轮折痕松弛的位移代价（局部 3D 面积变而 UV 不变） |
| solo_iou_min | 0.6583 | 必要适配（单件交并比） |
| new_boundary_mm / new_boundary_edges | 83.033 / 10 | 仪器口径：产物自由边与源**逐条相同（0 条产物独有）**；10 条边全部落在源自身开边界环（踝外侧开口带、袜口上缘、腰头带），长比 0.87–1.26，无新裂缝 |
| seam_tear_mm / seam_tear_pairs | 966.445 / 73 | 仪器口径：源同 UV 键顶点本就不重合（跨组 UV 键误配）；真实组内位置撕裂为 0 |
| sole_coverage | 0.0558 | 源设计开口：脚底开口环覆盖率（禁止补底刷指标） |
| m11_ring_amp_ratio | 9.9902 | 环件外扩变形：齿形/荷叶边幅度比 |
| m11_attach_rigid_mm | 29.709 | 附件外扩变形：飘带/蝴蝶结件内距离变化 |
| tear_thin_delta_px / tear_block_delta_px | 2263 / 2328 | 图案拉伸落地差（纹理版暗线/暗块像素增量） |
| crease_new_length_mm | 77.025 | 继承折痕（仪器 TOL = 0，任何折痕即 HARD）；残留 9 条折痕边、5 条链，位置与源侧共同继承 |

### 残留 REVIEW 7 条

`m10_sink_disputed` 3 → 1（定号分歧顶点数）、`texel_p95` 2.2241、`new_flip_tris` 46、`flip_coverage` 0.9011、`m10_float_defect_mm` 11.835、`m10_float_defect_cm2` 6.491、`crease_max_delta_deg` 89.31。

## 已知限制

- 源袜在踝口/腿环高度比素体细，整件推出后环带与袜口被整体外推、局部被推弯，花纹孔形有变形：面积比出带 袜子 79 / 腿环 29 / 腿饰 42 条，边长比>1.5 共 115 条（袜子 64、腿环 51），边长比<0.8 共 162 条（腿饰 169 顶点里占 67 条，位移 max 仅 3.36 mm）。
- 脚部仍为源件开口态（脚趾/脚底开口），补形未做。
- 法线为未焊接的三角面积加权法线（`tools/sock_pack.py` 的 normals 透传不生效，`fit.normals = null`，`hc_write_mesh` 走无 normals 分支），UV 缝处有硬边。
- 未重测与 Sparkle_Shoes 同穿。
- 只做了 T-pose 离线验收；未做摆姿与游戏内实拍（`cloth_verify` 的 strain p99 = 0、split = 0 是静置几何读数，不证明摆姿不炸）。
- 门禁 REVIEW 两条的原因：`identity.abName`——包内 `m_Name` 仍是模板件名 `chara/co_socks_010_00.unity3d`，游戏按 AB 名还是容器名装载未实证；`runtime.probe`——`work/probe/` 无合格真值（T02 尚未产出）。
- 四域验收残留 19 条 HARD 未清零，性质与数值见上节。

## 预览

| 文件 | 尺寸 | 来源 |
|---|---|---|
| `preview/01_legs_f.png` | 1024×1024 | 本次交付渲染 |
| `preview/02_foot_side.png` | 1024×1024 | 本次交付渲染 |
| `preview/03_icon.png` | 128×128 | 本轮未重出（沿用既有图标） |
| `preview/04_ankle_l.png` | 1024×1024 | 本次交付渲染 |
| `preview/04_atlas.png` | 2048×1024 | 未改（沿用旧图集） |
| `preview/05_cmp_source_ankle.png` | 2700×926 | 源基准 \| 交付 \| 差异红标(\|Δ\|>16) 三联 |
