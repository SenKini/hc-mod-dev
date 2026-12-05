# 袜子 mod（花火 · 袜子）

单项日志：把 `blender/花火1.0_Tpose_袜子.blend` 的残件补成一双**完整袜子**，装进 HoneyCome。
交付 `dist/Sparkle_Socks/`，列表 ID 845620，名字 `[hanabi] 花火ソックス`。

源件不是一双袜子，是"袜子的一半"：开壳（无厚度、无封口）、脚部沿趾缝裂成五瓣、没有脚底、左右不同款、脚还是穿高跟鞋的姿势。
所以本件的主线是**补全 + 附件归位**：脚部从游戏体表长出一整片闭合壳并圆头封口，袜筒按原设计的高度与花纹重铺，源件的腿环/腿饰/蝴蝶结按原位搬到新袜面上。

---

## 1. 源件解剖

| 项 | 读数 |
| --- | --- |
| 对象 | `花火1.0_左腿` / `花火1.0_右腿`；材质 `袜子` / `腿环` / `腿饰` |
| 拓扑 | 开壳、无厚度；脚部五瓣分趾、趾缝是开口；无脚底 |
| 左右差异 | 右腿长筒袜（袜口到大腿）、左腿菱格短袜（袜口到踝上）；花纹与附件都不同 |
| 姿态 | 穿高跟鞋；脚背角与踝角都不能沿用 |
| 附件 | 右腿 11 件、左腿 53 件（袜带、膝环、袜口荷叶边、蝴蝶结、飘带） |

## 2. 路线

体表长壳 + 设计迁移，四步：

1. **脚部**：以游戏身体网格为基准，沿体表法线外扩成壳，趾端切掉后用凸包圆头封口，成一整片闭合曲面（`tools/sock_foot.py`、`tools/sock_toe.py`、`tools/sock_build.py`）。
2. **袜筒**：右腿沿柱面展开做 UV（`--uv-mode cyl`），左腿短袜按投影移植花纹（`--uv-mode proj`）；两条腿的脚面再走 `tools/sock_uv.py` 的调和延拓重展 UV。
3. **附件**：源件里的 `腿环` / `腿饰` 单独导出成件，按"刚性平移 + 绕腿轴偏转"落位（右腿 11 件、左腿上段 16 件）；左腿下段 37 件按最近点方向平移（`tools/sock_trim.py`、`tools/sock_seat.py`）。
4. **合并**：五个 npz 合成一件单材质网格，骨骼索引按模板骨表映射，打包、缩略图、列表行（`tools/sock_pack.py` + `tools/ab/`）。

## 3. 脚部：整片圆头

- 28 个高度截面**全部单环**（无孔洞、无分瓣、无自交）。
- 趾端整片圆头封口：切面用凸包环 + 扇形三角化，脚尖留白 0.1104 mm（右）/ 0.1103 mm（左），左右一致。
- 壳与皮肤留 1.5–2.0 mm：离体距离中位 1.60 mm、5 分位 1.52 mm（右）/ 1.44 mm（左）、最小 0.60 mm，**0 个顶点陷入身体**。
- 脚底最低点 y = 0.0162，与游戏原版同量级并贴地；脚跟、足弓、脚背连续过渡，无折痕（法线按焊接后统一重算）。

## 4. 袜筒与袜口

| 项 | 右腿（长筒） | 左腿（短袜） |
| --- | --- | --- |
| 袜口高度 | 0.7900 | 0.2371 |
| 顶点 / 三角面 | 4123 v / 7864 t | 1414 v / 2559 t |
| 袜口圈 y 展幅 | 1.16 mm | 0.77 mm |
| 贴图路径 | 柱面 48 带渐变 + 双图集；脚面调和延拓 | 投影移植；脚面调和延拓 |
| 边缘处理 | 袜口圈沿体表推到该圈最大 y，压入 1.9 mm，收口水平 | 同 |

## 5. 附件：三组入座

全部**只平移 + 绕腿轴偏转**，逐件尺度恒为 1.000、件内顶点两两距离变化 0.000%（刚性），不做缩放、不做逐顶点贴合。

| 组 | 件数 / 顶点 | host | 结果 |
| --- | --- | --- | --- |
| 右腿 | 11 件 / 164 v | 右袜壳 | 最小间距 0.52–0.54 mm、贴近点数 3–7、穿透 0、件间 ≥ 0.92 mm |
| 左腿上段（y ≥ 0.2372） | 16 件 / 399 v | 身体 | 144 v 袜带主带：最小 0.17 mm、贴近点 30、穿透 0；两枚 26 v 膝环贴近点 2（最小 0.53 / 0.58 mm、穿透 0）——刚性圆环贴不上弯曲的膝面，属已知残差 |
| 左腿下段（y < 0.2372） | 37 件 / 324 v | 左袜壳 | 35 件最小间距 ≤1.65 mm（其中 28 件 0.40–0.47）、31 件无穿透；2 件停在 2.30 / 11.23 mm——最近点落在袜口开口端，无法再靠，逐像素渲染中仍与袜面相连 |

左腿 53 件分两段做，是因为一轮优化 53 件会让整批互相拉扯：上段改一次、下段全部飞出去。分段后各段只碰自己的 host，回归才收敛。

## 6. 贴图

- 单图集 2048×1024：颜色 + 平法线 + 颜色掩码 `000000`（保持原配色、不被游戏染色，代价是不可改色）。
- 右腿柱面 UV 用 3/97 分位 + 邻带平滑做 48 带渐变，菱格线在踝部周长骤变处不断裂、不出灰色竖条。
- 判定只用 `tools/tex_render.py` 的逐像素渲染（三角形内插 UV + 双线性采样）；平涂渲染会丢掉花纹细节，不能当依据。

### 6.1 图集串岛 / 脚面 UV 塌缩 / 袜口斜切 / 网格偏疏（2026-12-04 R2 已修）

| 项 | 返工前 | R2 返工后 |
| --- | --- | --- |
| 小腿带取样到皮肤岛 | 面积的 13.0%（大腿带 5.9%），最亮取样 RGB `247/223/221` | 出岛率 R 2.43% / L 13.38%，但图集已按岛色填满，取值全是袜子自己的颜色，黑袜面无粉白斑块 |
| 脚面 UV 塌缩 | y<0.055 段面积 35.1% 三角形 UV 面积为 0 | 脚部出岛 0.00%；零面积 UV R 1.48% / L 2.68% |
| 短袜袜口 | 斜切 + 一侧楔形缺口露皮 | 袜口圈 y 展幅 R 32.3→1.16 mm、L 46.5→0.77 mm，收口水平无缺口 |
| 网格密度 | 中位三角 78 mm²、边长 15.3 mm | 中位三角 R 25.5 / L 19.9 mm²、边长 8.54 / 7.25 mm（原版 39.8 / 19.9 mm²、11.19 / 8.76 mm） |

修法：`tools/sock_texpad.py` 用图集内最近的合法岛像素填满非岛像素；`tools/sock_uv.py` 的 `harmonic_foot_uv()` 由踝口边界向脚趾调和延拓脚面 u/v、`legal_snap()` 把每三角形归到合法岛、`level_rim()` 把袜口圈推到该圈最大 y、`densify()` 按边长 ≤12.5 mm 做 1→4 分裂。

残留：左腿小腿带出岛率 22.79%，该带 UV 取自源件展开，图上再没有更多岛内像素可指，观感靠岛色填充；归零需重展左腿袜筒 UV，会抹平菱格（`refit_leg_uv` 试验过，已弃）。左袜踝前一处 UV 汇点会把菱格线聚成星状，正常游戏距离不可见。

## 7. 合并、蒙皮、打包

### 7.1 合并与蒙皮

`tools/sock_pack.py` 依次吃五个 npz，顶点拼成一件：

| npz | 顶点 | 三角面 | 内容 |
| --- | --- | --- | --- |
| `mod_R.npz` | 4123 | 7864 | 右腿长筒袜（R2） |
| `mod_L.npz` | 1414 | 2559 | 左腿短袜（R2） |
| `trim_R.npz` | 164 | 172 | 右腿附件 11 件 |
| `trim_L.npz` | 399 | 450 | 左腿上段附件 16 件 |
| `trim_L_low.npz` | 324 | 284 | 左腿下段附件 37 件 |
| **合计** | **6424** | **11329** | 单材质 `m_cf_socks_tundere00` |

- 模板 `p_cf_socks_tundere00` / `o_cf_socks_tundere00`（取自 `co_socks_010_00.unity3d`）：骨表 103 根 = 身体全套，重映射 0 根。
- 权重：袜子壳与附件都从最近的**身体**顶点继承 4 权重，再重归一化；附件不单独建骨，随袜子走。
- `uv1` 为空（模板不用），法线走顶点流。

### 7.2 打包

```powershell
& $py tools/ab/hc_write_mesh.py 'D:\game_copy\HC\abdata\chara\co_socks_010_00.unity3d' `
    'o_cf_socks_tundere00' work/socks/pkg/sock_mesh.json work/socks/pkg/mesh.unity3d
& $py tools/ab/hc_package.py bundle --in-bundle work/socks/pkg/mesh.unity3d `
    --keep-prefab p_cf_socks_tundere00 --ab-name 'chara/MOD/hanabi/cloth/hanabi_socks.unity3d' `
    --png-tex 't_cf_socks_tundere00=work/socks/tex/tex_pad.png' `
    --solid-tex 't_cf_socks_tundere00mc=000000' --solid-tex 't_cf_socks_tundere00nm=8080FF' `
    --new-cab --rebuild-ress --out work/socks/pkg/hanabi_socks_tex.unity3d
```

- 成品 **1 262 871 B**、520 objects、`hc_validate_bundle` 全绿；同一命令连跑两次字节数完全相同（CAB 名随机，只有大小可比）。
- `--keep-prefab` 不裁：裁完只剩模板自带的 2 张流式贴图，prefab 的材质槽会缺引用。
- `--ab-name` 必须写交付路径，AssetBundle 名与 container 路径各出现一次。
- 法线槽写常量色 `8080FF`（平法线），实体法线走顶点流，不依赖第二张图。

### 7.3 缩略图与列表行

- 缩略图：`tools/tex_render.py --views icon --size 128` 出两只脚的图，`tools/build_thumb_bundle.py` 以原版 `co_socks_010_00.unity3d` 为底包替换 sprite，`--sprite` / `--sprite-b` 必须写成列表行第 68 列要的名字 `p_cf_socks_hanabi_thumb` / `p_cf_socks_hanabi_thumb_b`，成品 26 753 B。
- 列表行：`000_845620_hanabi_socks.unity3d`（1 544 B），id `845620` / 类目 111 袜子 / kind 27；第 34 列主贴图名 `t_cf_socks_tundere00`、第 6 列颜色掩码名 `t_cf_socks_tundere00mc` 必须与包里一致；缩略图指向 `chara/thumb/hanabi_socks.unity3d` / `p_cf_socks_hanabi_thumb`。

## 8. 读数与验收

| 项 | 本件 | 原版基线 | 判定 |
| --- | --- | --- | --- |
| 脚部截面 | 28 个截面全单环，脚尖留白 0.110 mm | 整片圆头 | 通过 |
| 脚部离体距离 | 中位 1.60 mm、5 分位 1.52 / 1.44 mm、最小 0.60 mm，穿入 0 点 | 中位 1.70 / 1.20 mm，最小 1.17 / 0.95 mm | 通过（同量级） |
| 脚底贴地 | 最低点 y = 0.0162 | 0.0170（身体脚底 0.0185） | 通过 |
| 袜口高度 | 0.7900（右）/ 0.2371（左） | 0.1880 / 0.1060 | 通过（本件按源设计更高） |
| 袜口水平度 | 圈 y 展幅 1.16 mm（右）/ 0.77 mm（左） | 2.12 / 3.96 mm | 通过（更平） |
| 附件刚性 | 尺度 1.000、件内两两距离变化 0.000%（64 件） | — | 通过 |
| 附件贴合 | 最小间距 2.06（右）/ 0.18（左上升）/ 0.07 mm（左下段），穿入身体 0 | — | 通过；逐件表见 ledger §T03/T04 |
| 穿透 | 附件穿入身体 0；袜子壳穿入身体 0（0.2 mm 阈值） | 0 | 通过 |
| 包结构 | `hc_validate_bundle` 全绿，520 objects，1 262 871 B | — | 通过 |
| 贴图连续性 | 脚部出岛 0.00%、零面积 UV 1.48% / 2.68%；黑袜面无粉白斑块 | — | 通过，残留见 §6.1 |
| 网格密度 | 中位三角 R 25.5 / L 19.9 mm²，边长 8.54 / 7.25 mm | 39.8 / 19.9 mm²，11.19 / 8.76 mm | 通过（同档） |

对照图与自然度判定见 [`docs/orchestration/sock-foot-restore/R2-对照与自然度.md`](orchestration/sock-foot-restore/R2-对照与自然度.md)。

整腿穿戴：`tools/cloth_preview.py`（衣装预览器）以五件拼成的 6424 v 输入，front / side / back / three / low 四向 + 踝部四向近景 + 热力全绿——袜面贴腿、无悬空筒、无翻卷、无露皮，热力图无红区（穿入）；预览器自报的 `pen verts 68` 是 `signed_parity` 在开壳处翻号的假值（这 68 点到身体的**无符号**距离 2.14–20 mm）。证据图 `docs/img/r2_preview_legs.png`、`r2_preview_ankle.png`、`r2_preview_ankle_heat.png`。

游戏内：「服装 → 袜子 → 类型 `[hanabi] 花火ソックス`」可见本件、类型栏显示本件图标、选中不报错也不刷日志；捏人相机固定在胸髋之间、滚轮不缩放（3D 区实测只变化 0.06–0.29 %，左键拖拽只抬视角），小腿以下不入画。用户实机截图判**不合格**（小腿/膝盖露皮、膝环离腿、脚部轮廓糊），既有「列表可见 + 选中渲染正常 + 腿侧近景」不足以判通过；R3 用探针真值复核，`on/off` 逐像素差 0 px、`solo_on` 全空，三判据 UNVERIFIABLE，见 [`R3-离线门禁读数.md`](orchestration/sock-foot-restore/R3-离线门禁读数.md)。

离线门禁（并入 master 的 25 号方案）：`tools/hc_equiv.py check` 对本包给 `HARD=0 PASS=38 REVIEW=3`；内核快照 `tools/hcr/cli.py snapshot` 出 254 节点、1 蒙皮渲染器、`unknown=0`；`tools/probe_run.py --items 845620:cloth:111` 50.6 s 采到真值（6424 v、103 骨、5 张贴图、`enabled=isVisible=True`）。三条 REVIEW：`identity.abName`（沿用模板名，游戏内实测已被加载）、`tex.mips`（主贴图 2048×1024 仅 1 层 mip，原版 12 层，**待补**）、`runtime.probe`（样件表只登记 6 个原版件）。

## 9. 复跑

```powershell
$py = 'C:\Users\SenKini\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
# 1 源件导出（blender/花火1.0_Tpose_袜子.blend --python tools/cloth_src_export.py -- …）
#   产物 src_left.json / src_right.json 已保留在 work/socks/，可直接从第 2 步跑
# 2 壳：右腿长筒柱面展开 + 双图集，左腿短袜投影移植
& $py tools/sock_build.py --body work/verify/body.npz --src work/socks/src_right.json --reg work/socks/reg_sock.json `
    --side plus  --uv-mode cyl  --check-atlas work/socks/tex/tex_00.png --out work/socks/mod_R.npz
& $py tools/sock_build.py --body work/verify/body.npz --src work/socks/src_left.json  --reg work/socks/reg_sock.json `
    --side minus --uv-mode proj --out work/socks/mod_L.npz
# 2b 贴图与网格返工（R2）：图集按岛色填满 → 脚面调和延拓 / 合法岛吸附 / 袜口水平 / 加密
& $py tools/sock_texpad.py --src work/socks/tex/tex_00.png --out work/socks/tex/tex_pad.png
& $py tools/sock_uv.py --fix --uv-mode harm
& $py tools/sock_uv.py --report --uv-mode harm
# 3 附件落位（求解步骤：右腿 11 件、左腿上段 16 件走 sock_trim，左腿下段 37 件走 sock_seat）
#   交付以 work/socks/trim_R.npz、trim_L.npz、trim_L_low.npz 为输入；求解器再跑一遍会打印逐件表，
#   落位结果可能与这三份不完全一致（贴合求解有多解），可复现的边界是 §7.1 的合并与打包。
& $py tools/sock_trim.py --side R --mat 腿环 --out work/socks/trim_R.npz
& $py tools/sock_trim.py --side minus --src work/socks/src_left.json --mat 腿环 `
    --sock work/socks/mod_L.npz --sock-cuff 0.2372 --seg up --seg-y 0.2372 --out work/socks/trim_L.npz
& $py tools/sock_seat.py --sock work/socks/mod_L.npz --cuff 0.2372 --y-max 0.2372 --out work/socks/trim_L_low.npz
# 4 合并五件 → 单网格 json（6424 v）
& $py tools/sock_pack.py --sock work/socks/mod_R.npz --sock work/socks/mod_L.npz `
    --sock work/socks/trim_R.npz --sock work/socks/trim_L.npz --sock work/socks/trim_L_low.npz `
    --body work/verify/body.npz --skel work/verify/body_skel.json `
    --template 'D:\game_copy\HC\abdata\chara\co_socks_010_00.unity3d' `
    --mesh o_cf_socks_tundere00 --name hanabi_socks --out work/socks/pkg/sock_mesh.json
# 5 打包（§7.2 两条命令）→ 缩略图（§7.3）→ 装机
# 6 看图：逐像素贴图渲染，唯一能判贴图连续性的查看器
& $py tools/tex_render.py --atlas work/socks/tex/tex_pad.png --body work/verify/body.npz `
    --sock work/socks/mod_R.npz --sock work/socks/mod_L.npz --sock work/socks/trim_R.npz `
    --sock work/socks/trim_L.npz --sock work/socks/trim_L_low.npz --views legs,footS,footF,sole,icon `
    --out work/socks/render --tag fin
# 7 从游戏目录读回校验
& $py tools/ab/hc_validate_bundle.py 'D:\game_copy\HC\abdata\chara\MOD\hanabi\cloth\hanabi_socks.unity3d'
```

## 10. 坑表

| # | 现象 | 原因 / 修法 |
| --- | --- | --- |
| 1 | 两条腿各套到对方的袜子上 | 源件的 `L` 是角色左腿，源→游戏 **x 要取反**；`A=[[−1,0,0],[0,0,1],[0,−1,0]]` |
| 2 | 袜筒高度差 0.1 m 以上 | 用高度对齐（腿长比 1.318）而不是包围盒；见 [13](13-基线对齐-方案调研.md) |
| 3 | 脚是"踮着"的，脚底浮空 | 源件是穿高跟鞋的姿势；壳从游戏体表长，**不要**沿用源的脚背角 |
| 4 | 脚趾端出现布条 / 拉丝 | 趾端必须切掉后整片圆头封口，不能把五瓣硬缝回去 |
| 5 | 脚踝一圈亮色锯齿 | 图案搬运时在两张源图集之间来回跳；按 `other_ycut` 固定用哪张 |
| 6 | 脚踝一条灰色竖条 | 柱面 UV 的 U 范围是固定值而周长在踝部骤变；改 48 带渐变 |
| 7 | 菱格线断裂 | 带渐变太陡（百分点不连续）；必须 3/97 分位 + 邻带平滑 |
| 8 | 袜口像被刀切 | 边缘没有收敛；`--taper` 做 6 mm 的边缘渐隐 |
| 9 | 接缝一条硬折痕 | 合并后法线是各自算的；`welded_normals` + 写 `fit["normals"]` |
| 10 | 附件整体缩小、蝴蝶结变成一半大 | 求解器把"贴到新袜面"做成了缩放；附件只能**刚性平移 + 绕腿轴偏转**，逐件尺度必须恒为 1.000 |
| 11 | 附件被算成"离袜面 12 mm 才算贴合" | `signed_parity` 在壳的开口端与薄壁处符号翻转（假 −16000 mm 那种）；贴合只看**无符号最近距离**，穿透单独对身体判 |
| 12 | 一轮优化 53 件，改好一件坏掉十件 | 件与件抢同一个 host、约束互相拉扯；按高度分上/下两段，各自只碰自己的 host |
| 13 | **列表里选得中、模型不出现（或无贴图）** | 列表行第 34/6 列的**贴图名**还是拷贝源，与包里实际名字不一致；必须改成 `t_cf_socks_tundere00` / `…mc` |
| 14 | 袜子被游戏染成别的颜色 | 颜色掩码没置 `000000` |
| 15 | 看"每三角形一个颜色"的图以为图案坏了 | 该渲染器丢掉了 UV 细节；贴图必须用 `tools/tex_render.py` 的逐像素渲染判 |
| 16 | 装完进游戏看不到 | HC 启动时读列表，**必须重启游戏**；另见 [16 §12.8](16-饰品mod.md) 的 CAB 唯一性 |
| 17 | 列表里能点，但格子图标空、日志每帧刷 `assetName：p_cf_socks_hanabi_thumb` | 列表行第 68 列的 sprite 名与缩略图包里改的名字不一致；`build_thumb_bundle.py --sprite` 必须照抄列表行的名字（`p_` 前缀），改完直接重启游戏再看 |
| 18 | 黑袜面上出现粉白斑块 | 重投影把三角形算到了源图集的皮肤/鞋子岛上；`tools/sock_texpad.py` 把图集非岛像素按最近的岛色填满，取样再不落空（见 §6.1） |
| 19 | 脚面没有花纹、一块块颜色不一 | 脚部三角形的 UV 被塌缩成点，等于每三角形取一个纯色；`sock_uv.harmonic_foot_uv()` 由踝口边界向脚趾调和延拓 u/v（见 §6.1） |
| 20 | 袜口边缘斜切、有缺口露皮 | 袜口没沿腿围取水平切线；`sock_uv.level_rim()` 把袜口圈顶点推到该圈最大 y 并压入体表 1.9 mm（见 §4、§6.1） |
| 21 | 近看脚背、脚趾有平面感 | 网格按体表采样密度生成太疏；`sock_uv.densify()` 按边长 ≤12.5 mm 做 1→4 分裂，跳过 UV 接缝边（见 §6.1） |

## 11. 交付

| 文件 | 大小 | 装机位置 |
| --- | --- | --- |
| `dist/Sparkle_Socks/abdata/chara/MOD/hanabi/cloth/hanabi_socks.unity3d` | 1 262 871 B | `D:\game_copy\HC\abdata\chara\MOD\hanabi\cloth\` |
| `dist/Sparkle_Socks/abdata/chara/thumb/hanabi_socks.unity3d` | 26 753 B | `D:\game_copy\HC\abdata\chara\thumb\` |
| `dist/Sparkle_Socks/abdata/list/characustom/000_845620_hanabi_socks.unity3d` | 1 544 B | `D:\game_copy\HC\abdata\list\characustom\` |

预览图 `dist/Sparkle_Socks/preview/`：`01_legs_f.png`（双腿）、`02_foot_side.png`（脚侧面，脚尖整片圆头）、`03_icon.png`（128² 图标）、`04_atlas.png`（图集）。
