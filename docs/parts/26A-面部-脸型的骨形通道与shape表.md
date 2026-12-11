# 26A 面部：脸型的骨形通道与 shape 表

> **状态：通道事实参考。** 本篇的 51 滑块 / 骨形 / shape 表通道读数仍然准确（whole-head 交付仍靠
> `shapeValueFace[51]` 预设近似脸型），但据此走的**「不替换网格」原生参数路线已放弃**：外观被 HC 合成 RT
> 皮肤 + 三段遮罩虹膜 + 独立睫/眉拖垮。**定案见 [26C-面部-路线定案与整头合并](26C-面部-路线定案与整头合并.md)**。

本篇回答"面部 mod 该怎么做"。结论只有一句：**脸型是骨形、不是网格；每个头件自带一张 shape 表，改表就是改脸型。**
所以一个"正确"的面部 mod = **默认头 prefab + 自带 shape 表 + 自带贴图 + 一行 `bo_head`**，不动网格、不动骨架。

与 [26-头部：面部与头](26-头部-面部与头.md) 的关系：26 的贴图 / 材质 / 表情 / 颈环读数仍然有效；本篇替换的是那篇里"脸型只能靠换网格"的判断——那条判断被 §3 的实测推翻。

与 [26B-脸皮与妆面通道](26B-面部-脸皮与妆面通道.md) 的分工：本篇管脸型（骨形），26B 管脸皮 / 图集 / 妆面（像素）。

---

## 1 为什么不走整头替换

整头替换（把源模型整颗头连骨带网格塞进头件）的代价不是"难做"，而是**每一样都要重做**：

| 项 | 整头替换后要做什么 | 后果（旧交付 `dist/Sparkle_Head` 的实测） |
| --- | --- | --- |
| 颈接口 | 源网格颈圈要与游戏 `cf_s_Faceneck` 对齐 | 刚性颈平移 δ=[0,−6.43,21.83] mm，露出脖环 |
| 表情 | 游戏 `cf_O_face` 是 53 条 blendshape，源是 76 条 PMX 形态键（名序、语义都不同） | 表情通道全死，只能"默认态验收" |
| 头发 / 饰品 | 挂在 `a_n_head*` / `a_n_hair_*` / `cf_J_Mayu*` 等 30+ 个子节点上 | 挂点跟着网格一起漂，发根错位 |
| 换装 / UV | 脸走 `cf_m_head_00` 的 11 岛图集（u 是柱面压缩） | 源图是平铺正脸，直接贴必然错位 |

这四项没有一项能"修好"，只能各自重做一遍。而游戏自己的脸型通道（§3）本来就是数据驱动的，没有任何理由绕开它。

## 2 三层各自由谁提供

| 层 | 谁决定 | 面部 mod 该动的地方 |
| --- | --- | --- |
| 脸型（轮廓 / 下巴 / 颧骨 / 眼位 / 鼻位 / 嘴位） | 51 个 `shapeValueFace` → shape 表 → 42 根 `cf_J_*` 骨 TRS | **头件自带的 shape 表**（§3） |
| 五官（眼白 / 瞳 / 眉 / 睫 / 眼睑） | 独立网格 + 独立材质 + maker 的件 id | 换贴图 + 选最接近的件 id |
| 皮肤 / 妆面 | 材质槽 `_Create_jm_main_skin_head`（默认材质里是运行时 RT）+ 妆面 uniform（唇线 / 鼻 / 腮红 / 眼影各有 slot） | **头件自带材质**把该槽指到包内静态图集；默认材质的贴图列不上屏（见 [26B](26B-面部-脸皮与妆面通道.md) §2） |

眼睛位置**不能靠贴图骗**：眼孔是 `cf_O_face` 上真的洞，洞跟着 `cf_J_Eye01..06_s_L/R` 走；这 6 对骨 + `cf_J_Eye_rz` 提供的自由度足够把眼型挪到源的位置。

## 3 机制（本次实测）

### 3.1 `bo_head` 18 列

| 列 | 含义 | 原版 `id=0` 的值 |
| --- | --- | --- |
| 0 | id | 0 |
| 1–2 | kind / 分布 | 0 / 1 |
| 3 | 显示名 | タイプ１ |
| 4 | manifest | abdata |
| 5 | 头包 | `chara/oo_base.unity3d` |
| 6 | prefab | `p_cf_jm_head_00` |
| **7** | **shape 表资产名（与 6 同包）** | **`cf_anmShapeHead_00`** |
| 8–10 | manifest / 包 / 头材质 | abdata / `chara/mm_base.unity3d` / `cf_m_head_00` |
| 11–12 | 脸贴图包 / 资产 | `chara/bo_head_00.unity3d` / `cf_face_00_t` |
| 13–14 | 脸材质包 / clone | `chara/bo_head_00.unity3d` / `cf_face_00_mc` |
| 15–16 | 缩略图包 / prefab | `chara/thumb/bo_head_00.unity3d` / `p_cf_head_00` |
| 17 | preset 名 | `preset_head_00` |

第 7 列是逐件的：第三方头 `chara/MOD/[Graf]Bremarton_Head_00.unity3d` 的包内确实带一个 `cf_anmShapeHead_00` TextAsset（96 665 B，与原版同内容）——位置留着让头件带自己的表，只是没人改过里面。两个约束（§6.1 容器名、§6.2 建角色时一次性绑定）决定了改这里**不会**在活动中的人身上生效。

### 3.2 表格式（96 665 B，92 块，可字节级复原）

```
u8    version = 1
i32   92                        // 常量
block × 92:
    i32  A                      // 每块一个负数标记（-9…-19），原样保留
    i32  nameLen; char[nameLen] // 骨名，如 cf_J_ChinTip_Base
    i32  n = 25                 // 采样数，固定 25
    record[n]:                  // 41 B
        u8   flag = 4
        i32  slot               // 0..24
        f32  pos[3]             // 绝对 localPosition（米）
        f32  rot[3]             // 绝对 localRotation，欧拉角**度**
        f32  scl[3]             // 绝对 localScale
```

语义（对拍实拍，见 §3.3）：

- 槽 `k` 对应滑块值 `v = k/24`，`k=12` 就是 `v=0.5`，且**槽 12 恒等于该骨的 rest 局部 TRS**（`pos` = 静置 localPosition，`scl`=1）。
- 表里存的是**绝对** TRS，不是增量：游戏按滑块的当前值线性插值出 pos/rot/scl，直接写进 `transform`。
- 一根骨可以被多个滑块驱动，但**按分量分工**：例如 `cf_J_FaceUp_ty` 的 pos 由滑块 2 驱动、scl 由滑块 3 驱动，两者取的却是同一块 25 个样本。所以"给某根骨的 25 个样本整体加 δ"对任何滑块取值都成立（pos 加 δ、rot 加 δ、scl 乘 k）。
- 表外还有 `a_n_*`（饰品挂点）、`n_cam_*`、`EyeTarget*`、`cf_J_Mayu*` 等块，同样按这个规律动——脸型表顺带决定了饰品与眉的基准位。

### 3.3 数值验证（桥接实拍）

对拍 1：把 `shape_probe`（51 个滑块各取 0/0.25/0.5/0.75/1，逐次 dump 42 骨 TRS）与表比对，16 个滑块的位置分量误差 < 2e-4 m，例如

| 滑块 | 驱动骨 | 表内 pos 跨度 | 实拍跨度 |
| --- | --- | --- | --- |
| 1 | cf_J_FaceUp_tz | 7.0 mm | 7.0 mm |
| 7 | cf_J_CheekLow_s_L/R | 45.4 mm | 50.8 mm（含 y） |
| 24 | cf_J_Eye01_s_L/R | 13.4 mm | 13.4 mm |
| 38 | cf_J_NoseBridge_rx | 61.1 mm | 61.1 mm |
| 49 | cf_J_EarUp_L/R | 879 mm（scl 到 0.121） | 同 |

对拍 2（**改写生效**）：把 `chara/oo_base.unity3d` 里的表改成 `cf_J_FaceUp_ty` pos.y +0.03 / `cf_J_Nose_tip` pos.z +0.02 / `cf_J_Chin_s` scl.x ×1.25，其余不动，实拍读数：

```
cf_J_FaceUp_ty  pos.y  0.00813 -> 0.03813   (+0.03)
cf_J_Nose_tip   pos.z  0.00916 -> 0.02916   (+0.02)
cf_J_Chin_s     scl.x  1.00300 -> 1.25370   (×1.25)
```

即**改表就是改脸**，且只影响被改的骨（42 骨里只有这 3 根变化）。

## 4 交付形态（本次实测后的结论）

脸型**不是**靠头件自带表交付的，而是靠游戏自己的参数：

| 想要的效果 | 唯一能动的通道 | 落在哪 |
| --- | --- | --- |
| 脸轮廓 / 下巴 / 鼻高 / 眼孔大小 | `shapeValueFace[51]` → shape 表 → 42 骨 | 角色卡字段；预设（`preset_head_*`）能带 |
| 眉高、嘴位、眼大小/间距 | `ChaFileFace` 的 `eyeWidth/eyeHeight/eyeX/eyeY` 等 float | 角色卡字段 |
| 五官长相（眼型/瞳色/唇色/腮红） | 贴图 + 材质 uniform | 头件的贴图/材质 |
| 头骨与颈圈、发根 | 默认头 prefab，不动 | — |

所以一个面部 mod 的交付物是：**默认头 prefab + 花火贴图（按 UV 岛重投影）+ 一份预设参数**。表只用来"读懂"参数如何变成骨，不作为交付载体。

1. **定目标骨位。** `tools/face_shape_fit.py`：源网格 landmark → 游戏骨目标（相似变换只 uniform scale + 平移，锚在眼线与下巴平面；`Z_CAP` 限深）。
2. **把骨目标翻译成参数。** `tools/face_shape_solve.py`：用 `shape_probe.txt`（51 滑块 × 5 值 × 42 骨实测）解线性最小二乘，只能落在实测有行程的通道上；不可达的通道必须放弃（§6.4）。
3. **贴图。** 脸 → `cf_face_00_t` 图集（按 UV 岛逐块重投影，别当平面投影）；眼 → `cf_O_hitomi_L/R`；眉 / 睫 / 眼睑 → 对应件；妆面走材质 uniform 或 `cf_m_head_create_00` 的 `_Paint_texture_01..03`。
4. **打包。** 头包 = 默认头 prefab 拷贝 + 贴图/材质 clone + 一份 stock 表（`cf_anmShapeHead_00`，容器名不变）；列表 = 一行 `bo_head`（第 5 列头包、第 6 列 prefab、第 7 列 `cf_anmShapeHead_00`）。
5. **验收。** 只认桥接实拍（[13-桥接API](../preview/13-桥接API.md)）：`shapeSet` 打参数后正面 / 侧面 / 3-4 侧，另加默认参数正面对照源渲染；骨层用 `shapeDump` 与 `tools/bone_delta_check.py` 对拍。

## 5 命令

```bat
:: 解表 / 编码器往返自检（字节级一致）
python tools\head_shape.py out\scratch\anm_shape_head.bin

:: 骨层拟合：源 landmark -> 42 骨 δ
python tools\face_shape_fit.py --out out\hc\fit\delta_hanabi.json
python tools\face_shape_fit_render.py --delta out\hc\fit\delta_hanabi.json   :: 离线对拍渲染

:: δ -> 滑块值（只落在实测有行程的通道上）
python tools\face_shape_solve.py --delta out\hc\fit\delta_hanabi.json

:: 把 δ 烤进头包（保留 stock 资产名，并校验它在 AB 容器里）
python tools\head_shape_install.py --bundle <头包.unity3d> --list <000_xxx.unity3d> \
    --out-dir out\hc\shape\fit --delta out\hc\fit\delta_hanabi.json

:: 只烤表（全局包，测试通道用；改完记得还原）
python tools\head_shape_patch_global.py --in <bundle> --out <out> --delta <delta.json>

:: 表 vs 实拍对拍
python tools\shape_probe_analyze.py
python tools\head_shape_check.py
python tools\bone_delta_check.py <base.txt> <after.txt> <delta.json>
```

`delta.json`：`{"骨名": [dpx,dpy,dpz, drx,dry,drz, dsx,dsy,dsz]}`（父坐标系米 / 度 / 倍数），键以 `_` 开头视为注释。
`shape_values.json`：`{"values": {"滑块号": 值}, "worst_mm": 残差}`。

## 6 坑（每条都有实测）

1. **改资产名会打断容器索引。** UnityPy 改 `TextAsset.m_Name` 不会改 AssetBundle 的 container，`LoadAsset(新名)` 直接落空——表现和"表被忽略"一模一样。`head_shape_install.py` 现在不改名，并断言 `asset in env.container`。
2. **`InitEnd` 是一次性的。** 手动 `sibFace.InitEnd = false` 后再调 `InitShapeFace`，`InitEnd` 会跑回 `true`、`keys` 仍是 25，但 42 骨一根不动 ⇒ 它没有换表；而 `sibFace = null` 时调它直接就地 NRE ⇒ 它也不负责 new。表只在**建角色**那次绑定，换头件只换 prefab。
3. **通道稀疏。** 给全表 92 块统一 +1mm/+1°/×1.01 探针：42 骨里只有 37 根有反应，且每根只在自己那几条通道上（`Eye01_s_L` 只有 y、`Eye04_s_L` 只有 x、`Eye06_s_L` 只有 x、`Nose_tip` 只有 z、`Mouth_L/R` 三个都有）。
4. **同通道多滑块是抢占，不是相加。** 同时给 24/25/26/27/29 时，`Eye01_s_L.y` 要 −0.09mm 实际走了 −6.81mm——最后一个写入者赢了。所以骨层拟合不能整体映射到滑块，只能挑实测可达且不冲突的通道。
5. **可达清单（实测命中）。** 滑块 11 → `ChinTip_Base.y`（要 +5.782mm，实测 +5.781）；36 → `Nose_tip.z`（要 +4.000，实测 +4.000）；眼环只有 24/25/26/27/29 有行程且方向受限；`Mayu_ty`、`MouthBase_ty` 不被 51 个滑块驱动（走 `fileFace` 的眉/嘴参数）。
6. **不要清 `sibFace`**：清了不会重建，直接 NRE。
7. **贴图 UV 不是平面投影。** `u` 对 x 的线性拟合 R² 只有 0.705，`atan2(x,z)` 0.79，`v≈y` 0.933；重投影必须按 UV 岛逐块做。
8. **一个滑块可以同时动 pos 与 scl**（同一块 25 样本、不同分量、不同滑块），"变形来源"要按分量对拍。
9. **测完立刻还原全局包。** `oo_base.unity3d`、头包、列表三处都要还原并用解码复核 stock 值（`Nose_tip` slot12 `z=0.009164`、`EarUp_L` `scl=0.5605`、92 块），否则下一轮验收会被污染。