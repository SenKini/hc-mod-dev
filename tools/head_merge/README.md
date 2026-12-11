# tools/head_merge — 花火（源）脸 → HC `cf_O_face` 整头管线

把源模型的「一张脸壳」做成 HC 可用的**完整头**：源脸皮（原 UV / 原 albedo / 53 表情 / 42 骨）
+ stock 后脑帽缝合 + 头颈孔按 stock 约定对齐。产出即 `dist/Sparkle_Head/` 里那颗 `cf_O_face`。

| 项 | 值 |
| --- | --- |
| 交付网格 | **3503 v / 15966 idx(u32) / 5322 tri / 53 blendshape / 42 骨 / 10 submesh** |
| 交付 bundle | `dist/Sparkle_Head/abdata/chara/MOD/hanabi/hanabi_head01.unity3d` = **4740769 B**，SHA256 `25EA110E660DDB98F5959CE46E85C3C9E40C587BA87FFAEFEFECBD102F24F03C` |
| 构成 | 源脸 3157 v（4678 tri）+ stock 后脑帽 300 v（538 tri）+ zipper 带 38 v（98 tri）+ 颈孔重采样 8 v（8 tri） |
| 图集 | 源 `cf_t_head` 512²，**零像素修改**，帽/带 UV 重投到自由肤色块 |

本目录只归档**最终可复用**的脚本（中间的探测/可视化脚本已随 `out/scratch/` 清理）。
所有脚本里的输入路径集中在文件顶部的 `ROOT / SK / K` 常量，改一处即可指向你解包的目录。

---

## 1. 管线四阶段

```
[0] 前置数据解包（只读）
     D:/game_copy/HC/abdata/chara/oo_base.unity3d  →  stock cf_O_face 3446 v / o_body 10508 v
     blender/ 源模型（花火）                       →  源 cf_O_face 3322 v / 4679 tri
     dist/Sparkle_Head/.../hanabi_head01.unity3d   →  源图集 cf_t_head / 骨架 / 53 morph

[1] 面部位移场        (原 geo/，未归档)  stock 3446 v 头 → 源脸外形
     逐顶点位移 + 覆盖权重 + 耳保护 + 眼球刚体 + eyelid 继承 face delta
     write_head_mesh.py / verify_head_mesh.py 负责写回与 44 条断言

[2] 后脑壳缝合        s25_fix.py → s26_write.py → s27_verify.py
     3157 v 源脸 + 300 v stock 帽 + 38 v zipper → 3495 v / 5314 tri

[3] 头颈对齐          s28_build.py → s29_write.py → s30_verify.py
     颈孔 16 → 24 v 钉到 stock 颈孔 → 3503 v / 5322 tri（= 交付版）
```

`dist/Sparkle_Head/` 里那颗头 = 阶段 [3] 的产物；阶段 [2] 的产物 `hanabi_head01_skull.unity3d`
是它的直接前驱（若只想复现后脑缝合、不动颈口，跑到 `s26/s27` 即可）。

---

## 2. 关键数据 / 结论摘要

### 2.1 KKS/HC 头模机制（源 `REPORT.md`）

* 源与 stock **同帧同骨架**：bindpose 平移/旋转差 **0.0000 mm**，权重可直接搬运。
* 源网格真实规模 **3322 v / 4679 tri**（旧文档写 9358 tri 是把 u32 索引按 u16 读的误读；
  `m_IndexFormat = 1`，`len(m_IndexBuffer) = 56148`）。
* 源后环 **38 v**（弧长 766.3 mm，越颅顶 z≈87、绕耳后到后颈 z −72.6）；stock 帽 **538 tri / 300 v**，
  帽边界环 60 v。
* 权重：源帽 99% `cf_J_FaceUp_ty`、源环 100% `cf_s_Facescale`；stock 后脑 53 通道 delta 全 0。
  骨层级 `cf_s_Facescale → cf_J_FaceBase → cf_J_FaceUp_ty`（`cf_s_Faceneck` 与 `cf_s_Facescale`
  是 `cf_j_FaceRoot` 下的**兄弟**节点）。
* 源头整体比 stock 大 5.8%（stock/src = **0.945147**）。

### 2.2 面部位移场（源 `geo/REPORT2.md`）

* 面形还原度（源正面 → 位移后 stock 面）：**rms 2.93 mm** / p95 6.25 / max 17.51（stock 基线 3.83）。
* 全网格位移 rms 2.47 / max 8.17 mm；耳区残余 |D| 均值 **0.14** mm（v1 曾因覆盖权重视野不足
  产生耳前尖突 607 顶点，已用 `ss(d_ear,55,30)·ss(|x|,52,64)` 门控修掉）。
* 眼球刚体拟合残差 rms **0.08** / max 0.63 mm；眼洞/嘴洞孔径向变化 −0.38 / −0.25 mm。

### 2.3 后脑缝合（源 `skull/REPORT_fin.md`）

* 源脸清理：907 个重合顶点对里焊 **175** 对（UV/法线/权重/53 通道 delta 全同者），剔 1 退化三角 → 3157 v。
* 帽缩放 **s = 1.086**（绕颅中心 (0,100,0)）；帽环↔源环 p50 15.4 / max 24.6 mm。
* 调和 Laplacian 弯曲（`INSET = 1.5 mm`、`FADE_K = 6`，227 未知量）→ 接缝 **p50 = p95 = max = 1.50 mm**。
* zipper **98 tri**（点数不等时天然水密、0 新顶点）；v1 因用弧长起点对齐而扭 180°，
  三角横穿颅腔（面积 86 922 mm²，边长 p50 86.5 mm）= 冠顶「鳍」的根因；v2 改为**最近点投影**
  后面积 2038 mm²、边长 p50 11.7 mm。
* 冠顶外凸：**max +0.00 mm**（v1 为 +110.75 mm）。
* 权重：整帽改投 `cf_s_Facescale`（α = 1 − 0.20·(d/dmax)^0.6），`cf_J_FaceUp_ty` 残留 ≤0.200，权重和恒 1。
* 水密：position-weld 3009 v / 5229 tri，非流形 189 **= 源同数**，源后环 38 条边界边全闭合。

### 2.4 头颈对齐（源 `neck/REPORT_impl.md`）

* 坐标系：头局部 ↔ 身体系 = **纯平移 T = (0, +1465.95, −45.86) mm**（= −bindpose `cf_s_headlink`；
  与环心差 0.011 mm，两条独立推法一致）。
* 缺陷（修复前）：源颈孔 16 v，中心偏 (0,−5.4,−9.0) mm（|d| **10.5 mm**）、半径大 1.14 mm、
  倾角 19.6° vs 29.5°（差 **9.89°**），16 点全在领口平面下侧 −1.85…−21.98 mm（典型 7.2）
  → **颈底台阶 1.9–22 mm**。纯相似变换最优残差仍 3.98–7.09 mm，只能靠边界弯曲。
* 方案：颈孔 **16 → 24 v**（8 个新顶点插到对应边界边，剖分 8 个三角），24 点逐点钉到
  stock 颈孔 / 身体领口；cotangent 调和 Laplacian **R = 35 mm**，**位置重合但未焊接的顶点簇同步位移**
  （329 簇 / 830 点，否则裂 0.5–1.5 mm 发丝缝）；**实动 44 v，max 19.56 mm**，0 翻面。
* 权重：颈孔 24 v → `cf_s_Faceneck` **1.000**（= stock 头颈孔），过渡带 `smoothstep(1−d/35)`，
  其余仍 `cf_s_Facescale`；权重和误差 0，最大骨索引 33。
* 结果：新颈环 ↔ 身体领口 **p50 0.0100 / max 0.0163 mm**，而 **stock 头颈孔 ≡ 身体颈顶同样是 0.0163 mm**
  （即 bundle float32 量化底噪）→ **台阶 0**；边界边 1058 → 1066（+8，正好 8 条环边）、
  开环 30 → 30（无新增）、0 新退化三角、53 morph 名序/51523 delta 顶点不变。
* 回读误差：位置 **7.437e-06 mm** / 法线 2.979e-08 / uv0 2.977e-08 / 权重 2.965e-08。

---

## 3. 文件清单

| 文件 | 作用 | 关键输入 → 输出 |
| --- | --- | --- |
| `write_head_mesh.py` | 阶段[1] 写回位移后的 stock 头（3446 v） | `geo/displaced.npz` + `oo_base.unity3d` → `build/oo_base_displaced.unity3d` |
| `verify_head_mesh.py` | 阶段[1] 回读 + **44 条断言**（属性/bindpose/骨哈希/morph 通道） | 同上 |
| `s6_patch.py` | 最近点/重心投影库，`s25_fix`/`s27_verify` 导入 | `s1_src.npz`、`s5_loops.*`、`fitbase/stock_skin.npz` |
| `s25_fix.py` | 阶段[2] 帽子缩放 + 环对应 + Laplacian 接缝 + zipper + 改权 + UV 重投 | `skull/merged.npz` → `skull/merged2.npz`（3495 v） |
| `s26_write.py` | 阶段[2] 写回 head bundle | `merged2.npz` → `hanabi_head01_skull.unity3d`（4738730 B） |
| `s27_verify.py` | 阶段[2] 回读断言 + 冠顶外凸 + 渲染 | — |
| `s28_build.py` | 阶段[3] 颈孔 16→24 v + 过渡形变 + Faceneck 改权 | `merged2.npz` + `neck/proposed*.npz` + `n7b_plan.json` + `n3_diag.npz` → `neck/final_mesh.npz`（3503 v） |
| `s29_write.py` | 阶段[3] 写回 head bundle | `final_mesh.npz` → `hanabi_head01_neck.unity3d`（4740769 B = 交付版） |
| `s30_verify.py` | 阶段[3] 回读 + **38 条断言**（含接缝 0.0163 mm / 边界边 +8 / 0 新退化） | — |

---

## 4. 复跑

1. **解包前置数据**（只读，勿改游戏目录）：
   * `oo_base.unity3d` 的 `cf_O_face`(3446 v) / `o_body`(10508 v) / stock 后脑帽 / 骨架；
   * 源（花火）`cf_O_face`（3322 v）与其 53 morph、`cf_t_head` 图集。
   这些中间产物（`geo/`、`skull/`、`neck/` 的 `*.npz`）**未随仓库归档**，需按本 README 的
   阶段说明重新生成，或把阶段[1]/[2]产物放到 `ROOT` 指向的目录后从对应阶段开始跑。
2. 阶段[1]：
   ```powershell
   & $py tools/head_merge/write_head_mesh.py
   & $py tools/head_merge/verify_head_mesh.py
   ```
3. 阶段[2]（在 `ROOT/skull/` 下已备好 `merged.npz` / `s1_src.npz` 时）：
   ```powershell
   & $py tools/head_merge/s25_fix.py
   & $py tools/head_merge/s26_write.py
   & $py tools/head_merge/s27_verify.py
   ```
   `s25_fix.py` / `s27_verify.py` 会 `import s6_patch`，两者必须同目录（本目录已满足）。
4. 阶段[3]：
   ```powershell
   & $py tools/head_merge/s28_build.py
   & $py tools/head_merge/s29_write.py
   & $py tools/head_merge/s30_verify.py
   ```
5. 部署：把 `s29_write.py` 的输出覆盖到 `dist/Sparkle_Head/abdata/chara/MOD/hanabi/hanabi_head01.unity3d`，
   然后按 `docs/preview/13-桥接API.md` 走游戏内桥接实拍验收（`out/bridge/run_round.py`）。

所有脚本一律 **只替换 `cf_O_face` 这一个 Mesh 对象**，其余 325 个对象由 UnityPy 的
`original` packer 原字节复制；写回后必须跑对应的 `*_verify.py`。

---

## 5. 已知残留（知情项）

| 现象 | 原因 | 处置 |
| --- | --- | --- |
| 发际一条 1.5 mm 细缝 | zipper 带只有 1.5 mm 宽、法线相对 stock 转过 | 位于发际/耳后/后颈，被头发遮挡 |
| 后颅放大 8.6% | 帽缩放 `s = 1.086`（源头整体大 5.8%，冠顶要齐平） | 头发穿插时把 `s25_fix.py` 的 `CAP_SCALE` 降到 1.04–1.05 重跑 |
| 前颈裙 3 条边 1.50× 拉伸 | 颈孔从 −19.6 mm 处拉回领口 | 被领口/下颌遮挡；不满意可把过渡半径降到 R=30 |
| 帽内部 15–20% 权重仍是 `cf_J_FaceUp_ty` | 故意保留的过渡，防硬剪切 | 若有通道直接驱动该骨，接缝会轻微剪切 |
| 切线全 0 | 源 mod 本来不写 tangent | 要法线贴图效果需整网格补算 |
| bundle 里 93 个零面积三角 / 189 非流形边 | 合并头固有（= 源 + stock 拓扑） | 未新增，不影响渲染 |