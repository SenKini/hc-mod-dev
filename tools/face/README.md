# tools/face —— 整头面模的分步修正

交付包 `dist/Sparkle_Head/` 的 `cf_O_face` 定案（3503 v / 5322 tri / 53 blendshape / 42 骨 / 10 submesh）之后，
针对「头略大 / 皮肤不符 / 不吃光照」三条外观问题**逐条**做的修正脚本（另两条——眼球跟随与表情幅度——的定位与方案见
`docs/common/09-外来头脸件-五个典型问题的根因与修法.md`）。
每步只动一条链路，产物各自成包，验收只认游戏内桥接实拍（`python -m mw live round`，
口径见 `docs/preview/13-桥接API.md`）。

| 文件 | 阶段 | 动什么 | 不动什么 |
| --- | --- | --- | --- |
| `meshio.py` | 公共 | 读写 `cf_O_face`：位置 / 法线 / 权重 / 逐子网格三角形 / 53 帧 shape delta | 其它对象一律原样拷贝（UnityPy `pack="original"`） |
| `bundle.py` | 公共 | 按名字找对象 / 材质 / shader / 读改 typetree / 存包 / 逐对象 `diff()` | 未被改到的对象逐字节拷贝 |
| `step1_scale.py` | ① 尺寸 | 位置 + shape delta（单一相似变换 k=0.98，颈环钉死） | 法线 / UV / 颜色 / 权重 / 索引 / AABB |
| `step3_light.py` | ③ 光照 | `cf_O_face` slot1 → 包内 `cm_m_face_hanabi`（`lif_main_skin_head`）；10 个 stock-UV 贴花槽 → 黑图；`_Line_power` / `_Line_color_power` → 0；`_Rim_color` alpha → 0；渲染器 `m_CastShadows` → 1 | 槽 2..9 的材质、几何、UV、贴图 |
| `step2_skin.py` | ② 肤色 | `cf_t_head` 的**肤色纹素**（40.9%）线性重上色到目标肤色；alpha 不动 | 墨线 / 红晕 / 唇线 / 泪滴 / 近中性空白 / UV 区外（断言 moved=0） |

交付链：`step1_scale.py → step3_light.py → step2_skin.py`（每步都是独立可回读的包，`diff()` 只出现预期对象）。

## meshio.py

`FaceMesh(bundle)` 读出 `pos / nrm / w / wi / index / sub_ranges / channels / deltas`，
`set_positions()` + `scale_shapes()` + `save()` 写回。

- 顶点缓冲是三段式：`m_DataSize` 里按 `m_Channels[].stream` 串接，各段 stride = 该段所有通道
  `dimension × fmt size` 之和，段间 16 字节对齐；`tools/ab/hc_write_mesh.layout()` 不区分段基址，
  这里按 `stream` 加好基址再读（本件 stride 40/44/32，缓冲 406368 B）。
- 索引缓冲格式按 `m_IndexFormat` 判（本件 u32，子网格 `firstByte` 要按 4 B/索引换算）；
  stock 头是 u16，直接按 u32 读会读到 65536 这种假下标。
- shape 帧是**池式**存储：`m_Shapes.shapes[i]` 只给 `firstVertex/vertexCount`，
  真实 delta 在 `m_Shapes.vertices` 里带 `index`；通道本身只有 `name/nameHash/frameIndex/frameCount`，
  没有 `vertexCount`（按通道取 delta 会拿到 0）。

## step1_scale.py —— ① 头略大

```
python tools/face/step1_scale.py --k 0.98            # 写包
python tools/face/step1_scale.py --k 0.98 --dry      # 只出读数
```

- **量级来自实拍**：同机位 bald（`hide=hair`、保留身体颈）对 stock 头，正面宽 368 vs 378 px（+2.7%），
  脸特写 506 vs 515（+1.8%），3D bbox 207.9×247.9×204.9 vs 219.4×251.1×232.1 mm。
- **一次相似变换**：绕头 bbox 中心 `(0, 89.6, 13.4) mm` 均匀 `k`；53 帧 shape delta 按同一因子缩放，
  所以每个表情后面的脸型比例不变。
- **颈环钉死**：24 个 `cf_s_Faceneck` 权重 1.0 的颈环顶点 w=0（它们与身体领口共边，动 0.1 mm 就是台阶）；
  `w = smoothstep(d / band)`，`d` 是到颈环折线的**欧氏距离**，`band` 默认 25 mm。
- **为什么不用测地距离**：`cf_O_face` 是 ~60 个岛的拼片，颈环与脸壳根本不相连（开环 30 个），
  测地距离只能覆盖颈环自己那 70 个顶点。
- **为什么位置场是安全的**：w 只由位置决定 → 位置重合但未焊接的顶点（327 簇，UV 缝 / 帽沿）
  拿到逐比特相同的因子，脚本会断言「簇内 w 极差 = 0」，裂缝在原理上不可能出现。
- **为什么不动法线**：按 Jacobian 修正会让缩放带内法线最多转 ~8°，而颈环处身体侧法线不变，
  等于在 0.0163 mm 的焊缝上做出明暗台阶；收益远小于风险，保留原法线。
- 读数与实拍回执（k=0.98）：位移 max 2.94 / mean 2.08 mm，边应变 p99 0.051，
  bbox → 215.0×246.1×227.5 mm；实拍正面 369 vs 368 px、脸特写 505 vs 506、高 658 vs 662。

## step3_light.py —— ③ 不吃游戏光照

```
python tools/face/step3_light.py --check            # 只报当前材质 / 槽位
python tools/face/step3_light.py --in <k=0.98 基线> # 写包
```

- 旧材质 `hz_skin` 是 `lif_main_acs` 平光（`_LightCancel=1`、`_TypeSelect=0`、`_RimLight=0`、
  `_Shadow_power=0`）；stock 头是 `lif_main_skin_head`（`_TypeSelect=3`、`_RimLight=1`、
  `_Shadow_power=0.66`、`_ReceiveShadows=1`）。包内 `cm_m_face_hanabi` 的 float 与 stock
  `cf_m_head_00` 逐项相同，只是没被指派——所以本条只是**指派 + 关掉不该开的 pass**。
- 只换 slot1（3222 tri 皮肤壳）；睫毛 / 眉 / 眼 / 口所在的槽 2..9 保持 acs 平光，
  否则 skin_head 的 rim 会把描线笔画照成油亮片。
- 10 个 stock-UV 贴花槽（`_expressionmap`、`_Lip_*`、`_Nose`、`_Cheek`、`_Detail_mask_*`、
  `_Texture2`、`_shadematcap`、`_Lamp`）指向包内黑图 `cf_black_makeup`：它们按 stock UV 作画，
  换成 null 会采到白 → pass 全局打开（实测会让自带墨线渲染成饱和深红）。
- `_Line_power=0` / `_Line_color_power=0`：本包的脸是 ~60 个岛，描边 hull 会沿每个岛画红棕弧。
- 渲染器 `m_CastShadows` 0 → 1（stock `cf_O_face` 是 1）。包里这颗头**不投影**，下颌就不落到脖子上，
  而脖子是 body 网格、用游戏自己的皮肤——没有接触阴影时「头顶」与「脖子」就是两块电平不同的皮硬接：
  下颌环 2–5 px 实测头侧 `[254 219 207]` vs 颈侧 `[229 197 186]`。开投影后颈侧 G 197→183，
  出现与 stock 同形的暖色阴影带。`--keep-cast` 可保持不投影。
- 断言 shader 家族按**签名**认（`_TypeSelect==3 && _RimLight==1 && _Shadow_power>0 &&
  有 _Create_jm_main_skin_head 槽`），因为 shader 对象在共享 bundle 里只有 pathID。

## step2_skin.py —— ② 肤色不符

```
python tools/face/step2_skin.py --in <step3 输出> --dry   # 只报读数
python tools/face/step2_skin.py --in <step3 输出>         # 写包
```

- 先确认游戏**不会**给第三方脸建皮肤 RT（`skinreg ... noTexture`，即使材质有
  `_Create_jm_main_skin_head` 槽）→ 只能烤静态色。
- `new = texel × (target / base) ** w`，线性空间、逐通道；`base` 是**只采肤色纹素**的大核低通
  （半径 96），所以密集深色特征不会把自己的 base 拉低（否则 ratio→1 反而变亮）。
- `w = w_sat × w_fea`：饱和度门分开「近中性空白」（眼白 / 头皮 / 后脑壳）与脸皮；
  `dev = max_c|log(texel/base)|` 在 0.06→0.18 把红晕 / 唇线 / 墨线 / 泪滴的权重压到 0。
- 后脑与两侧是 **UV 退化**成一点，整片壳采同一纹素，单独给满权重，否则发际线出硬边。
- 断言：`ink` / `features` / `UV 区外` 三组纹素 **moved=0**，alpha 逐字节不变，只动 `Texture2D`。
- `--target` 默认 `1.0,0.7369,0.6567`（游戏皮肤 RT 均匀格 × 一轮闭环，再乘整脸电平修正
  `(1, 0.962, 0.979)`）；实拍同镜头对 stock 颏部残差 **1**、嘴周残差 ≤5。