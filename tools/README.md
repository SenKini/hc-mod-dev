# tools/ 说明（服装线）

只保留服装制作**当前在用**的脚本 + `ab/`（打包与写网格核心）。预览 / 门禁 / 离线内核 / 桥接**不在这个目录**：它们在独立中间件 **hc-mw**（模块名 `mw`，见 [`docs/common/01-环境与工具链.md`](../docs/common/01-环境与工具链.md) §1），本目录的脚本一律 `import mw` 而不是自带一份。完整用途与命令见 [`docs/common/01`](../docs/common/01-环境与工具链.md)，流程见 [`docs/parts/21-服装-上衣与下装.md`](../docs/parts/21-服装-上衣与下装.md)。

**已知缺陷 / 坑**：
- `head_fix._SRC_FACE_GROUPS` 的组名写死花火中文；新源需运行时补组名或传 `--src-face-mat`。
- `mw geom dump` 对 `m_IndexFormat=1`（u32）误按 u16 解析索引（已知中间件缺陷）；核对三角数请用自写 u32 解析。
- `mw preview render --fit` 入口崩溃（`material_color` AttributeError），已知缺陷。

## 取证 / 查看

| 脚本 | 作用 |
| --- | --- |
| `mw geom list\|dump`（中间件） | 查 bundle 内容；把某网格导出成 npz（顶点/法线/UV/权重/三角形）。**任何离线分析前先 dump**；多段顶点流（发型）也能解，维度按 offset **分 stream** 反推。⚠️ `m_IndexFormat=1`（u32）索引会被误按 u16 解析，三角数核对用自写 u32 解析 |
| `skel_dump.py <bundle> <mesh> <out.json>` | 导出骨架 rest 变换（每个 Transform 的局部 pos/rot/scale + father）与某网格的 SMR 骨序（Unity 四元数是 x,y,z,w） |
| `blend_geom_export.py` | Blender 无头：`.blend` 任一 obj → 同格式 npz（世界坐标、按材质记 tri_mat），基线/视图工具的源侧输入 |
| `probe_cloth.py list\|bundle` | 解列表行（ChaListData）/ 丢包内 GameObject、SMR、材质、贴图 |
| `probe_cloth2.py <bundle> <prefab>` | 按 prefab 名打印对象树 + `ChaClothesComponent` 字段 + 每个 SMR 的网格/通道/材质 |
| `probe_cloth_bones.py <bundle>` | 逐 SMR 打印顶点数 / 骨骼数 / 顶点通道（选模板第一步） |
| `probe_cloth_mat.py <bundle>` | 材质贴图槽 → 实际 Texture2D 名（查主图是哪张） |
| `hc_inventory.py co_top\|co_bot` | 全库统计：每个 AB 里有哪些条目、包多大 |
| `cloth_template_score.py` | 选模板评分器：结构硬门槛 + 纵向覆盖 + 轮廓距离 → 0~100 分与 JSON 快照 |

## 基线（s/A/t）

| 脚本 | 作用 |
| --- | --- |
| `baseline_solve.py` | 配对点/测量 → 闭式相似变换 `s·A+t`（`A` 由轴/手性先验 24 选 1）；`--loo` 留一法、`--measure` 用距离比定 `s`、4×4 矩阵落盘；自由拟合与先验差 >5° 会告警 |
| `joint_read.py` | 关节三读数（npz+skel）：骨点 rest head / 权重区域质心 / 父子骨混叠带质心 |
| `joint_read_blend.py` | 同上，Blender 侧：armature 骨点 + 顶点组质心 |
| `baseline_validate.py` | 源件按 `s·A+t` 变换后逐顶点算到素体的有符号距离（陷入率/最深/中位间隙），给定高度出截面表 |
| `baseline_view.py` | 同一变换后在素体上出正交三视图；`--zoom` 局部放大、`--ref` A/B 对照 |
| `fit_view.py` | `baseline_view.py` 的渲染依赖（正交软件光栅 + 相机旋转） |

## 拟合与构建

| 脚本 | 作用 |
| --- | --- |
| `cloth_src_export.py` | Blender 无头：`.blend` → 三角形 + UV + 世界坐标顶点 JSON（含 tri_mat / 连通块 / 贴图） |
| `geom_npz_to_fit.py` | `mw geom dump` 的 npz → `hc_write_mesh` 的 fit json（带骨骼名） |
| `cloth_align.py` | 对齐：均匀 `s` + 平移 `t`，损失只由穿透驱动（`--w-float 0 --w-prior 0`） |
| `cloth_register_bottom.py` | 内裤确定性配准：角色尺度 + 腰口高度 + 深度中心（不跑优化器） |
| `cloth_deform.py` | 分件修复：焊接重合顶点 → 三线性笼格 → 解 Laplacian 位移场；`--only`/`--apply-only` 只动真穿模件，`--rigid`/`--cyl*`/`--shift`/`--polish` 等算子 |
| `cloth_fix.py` | 细分、三角形级弦切/poke、凹面搭桥与硬投影收尾 |
| `cloth_chord.py` | 弦切回推：顶点读数全 0 但凹面大三角形跨过体面时，采样三角形内部并沿法向推回 |
| `cloth_snap.py` | 悬空件回贴 + 端头回接 + 层叠让位（`--rejoin --to`、`--over --over-gap`） |
| `cloth_weights.py` | 身体最近三角形重心插值 + 裙骨程序化权重 |
| `mw.core.mesh`（中间件） | 几何基座：有符号距离、反向射线、光栅化、连通块、UV 采样 |
| `cloth_build.py` | 按 fit json 写多槽网格 + 塌陷多余槽 + 换贴图 + 改 AB 名 |
| `hc_cloth_list.py` | 生成服装列表行；改写 MainAB + 4 个贴图 AB 列；`--no-mask` 置零 BodyMask/BraMask |
| `build_thumb_bundle.py` / `thumb_icon.py` | 生成缩略图 bundle / 把 PNG 写进已有 bundle（内联 RGBA32） |
| `sock_shell/` | 袜子脚部「续接重建」管线（踝下新壳几何 → 新壳 UV → 新岛贴图 → `sock_mesh.json`），步骤与命令见 [`sock_shell/README.md`](sock_shell/README.md) |

## 手套线

| 脚本 | 作用 |
| --- | --- |
| `glove_src_parts.py` | 按**连通块**把源 `手套` 材质拆出来摆到游戏空间（每侧用各自 `t`，**不镜像**）。`--comp 3,4` 是左手喇叭袖口，`--comp 0,1,2,5,6,7` 是右手全长手套 |
| `glove_sock.py` | 手部覆盖件：取体表 `\|x\|>x0` 的三角面沿法线外推成贴皮壳，UV/材质从 donor 手套最近的布面投影。`--sides R` 只做右手。**内置 `weld_groups`**：素体的贴图接缝是位置重合、索引不同的两份顶点，不归一就会被外推开 1–2 mm（掌缘横向那道缝） |
| `glove_refine.py` | 线性 1→4 细分（UV 中点插值、材质 id 下传）。**硬表面小件（袖口/护腕/扣具）做 band 之前要先细分**：`band` 只推顶点，大三角形会从皮肤鼓起处弦切过去，顶点全在皮外也照样穿模 |
| `glove_band.py` | 硬挺小件（袖口/腕带）的局部外推：只把穿透顶点沿体表法向推出去、位移在件内平滑；**不**做径向放大（会把翻片撑离手腕）。结尾有 `collapse_groups`，防止把输入件里的接缝重新拉开 |
| `glove_pack.py` | 装入：贴皮壳 → `hc_write_mesh` 的 fit json。权重 = 体表最近三角形重心插值后映射到模板 52 骨；UV1 取模板自己的小窗（不填 UV0） |
| `glove_hands.py` | 验收：双手同机位渲染 + 逐像素露皮/穿透 + 镜像自检（**镜像一致不算验证**，见 docs/common/04-贴皮与残件补全通则.md） |
| `glove_view.py` | 从**打包后的 bundle** 读回网格、用包内贴图按 UV 采样出图——离线最接近游戏内观感的一张 |

> 源手套**左右不同款**（右手全长手套、左手仅喇叭袖口），完整证据见 `docs/parts/22-手部-手套与袖口.md`。
> 手套线的反模式清单见 [`docs/common/04-贴皮与残件补全通则.md`](../docs/common/04-贴皮与残件补全通则.md)。

## 饰品线（刚性件，见 docs/parts/27-挂点-饰品与配饰.md）

| 脚本 | 作用 |
| --- | --- |
| `acc_place_mask.py` | 头部件摆位三段：源头部→游戏面部平移配准（固定轴先验 + 角色尺度）→ 相对位姿归一到源件 → 最小间隙归一到源件；输出**挂点局部**坐标 |
| `acc_place_body.py` | 身体件摆位：直接套服装线标定的 `s/t`（或给源/游戏骨锚点），出挂点局部坐标；`--body` 会报世界空间的间隙/穿透 |
| `acc_bake_tex.py` | 把配件 UV 覆盖的图集逐三角形重采样成独立贴图（边距 + 膨胀），UV 重映射到 [0,1]；**v 要按 `y=(1-v)·H` 翻**；`--repack` 按 UV 岛密排（覆盖率 4%→30% 级别），`--fill-bg` 用最近岛色铺满背景 |
| `acc_write_mesh.py` | 写饰品网格：通道语义显式声明、维度按 offset 反推、**清空 `m_StreamData` 改内联**、按模板节点链换算坐标。**不要用 `hc_write_mesh.py`**（它按服装的通道序号取数） |
| `acc_attach_tex.py` | 把烘焙好的 PNG **就地替换**指定的贴图槽（默认 `_Main_texture`，`--prop` 可换 `_Main_color_mask` 等），强制 `m_TextureFormat=4`（RGBA32，绕开 DXT 编码器）；模板包里有多件时用 `--material` 点名 |
| `acc_flat_material.py` | 把材质改成「贴图直通」：`_Main_color_01..04`/`_Sub_color_*` 全白、`_Matcaponoff=0`、`_Shadow_power=0.5`。HC 服装的颜色本来由颜色槽乘出来，塞彩色图后会被二次上色压黑（见 docs/parts/27-挂点-饰品与配饰.md） |
| `acc_icon.py` | 出 128² 缩略图：按 UV 采样包内贴图渲染、按像素包围盒居中裁切；`--sheet 'y,p;y,p;...'` 先拼候选视角挑；带 cull 渲染，节点有旋转的件要给 `--node-rot` |
| `acc_rebrand.py` | 给饰品包换身份：内部 `AssetBundle.m_Name` / `m_AssetBundleName`、`m_Container` 资源路径、prefab 名（= 列表行 MainData），并把 `defColor01..04` 抹白。两个 mod 抄同一个原版包时内部名会撞，后加载的直接失败（选得中、无模型） |
| `acc_cab.py` | 换包内 **SerializedFile 的 CAB 名**。改 `m_Name` 不算改身份——Unity 用 CAB 判"是否同一个包"，同源复制的包 CAB 一字不差，第二个 `LoadFromFile` 直接失败（`another AssetBundle with the same files is already loaded`）。新旧名等长，保存后对整份字节替换，连带修 `m_StreamData.path` 里的 `archive:/CAB-*/…resS` |
| `acc_check_set.py` | 扫整套包（主包 / 缩略图 / 列表包）报 **CAB 名与 AB 名的唯一性**、提示"内部名还是模板名"，并做**顶点流布局门禁**：按 `m_Channels` 声明推导的 stride/总长必须等于 `m_DataSize`，蒙皮件再查权重和 ∈[0.999,1.001] 与骨索引 < SMR 骨数。装机前的必跑项，`RESULT PASS` 才装。<br>⚠️ **局限**：其布局门禁假定 14 通道的常规排列（blend 通道在末尾）；头包这类 blend 通道**在末尾之外**的布局会被其顶点流段误判为 `FAIL`（与出厂包逐条同样报错，非真缺陷）。**头包的布局门禁以 `head_part_fidelity.py` 为准**，`acc_check_set` 只取它的 CAB/AB 唯一性结论 |
| `acc_rig_skirt.py` | 把布片蒙到**原版配件自带的物理骨链**上（配件不能绑素体 `cf_j_sk_*`）：换顶点/UV/索引、按「列 × 层」生成权重、重烘 bindpose、归零摆位节点、重写 `rendNormal`。⚠️ 骨架**不动**，只适用于骨链本来就包得住网格的窄布片（披风/单侧裙摆）；环绕式裙片会被塌到中轴根骨、动起来撕开 |
| `acc_rig_skirt2.py` | 同上，但**允许搬骨**：把模板链路按「每层裙片在弧上的分位质心」重新落位、逐级反算 local position，再烘 bindpose。`--mode single`（默认）只用一条链纵向 5 层——同一高度只有一根骨，跨链边恒为 0，结构上不可能撕裂；`--mode fan` 三列扇形，横向贴合但同层骨距 0.5 m，摆幅不一致就撕。⚠️ `--uv-from` 不能省（place json 的 uv0 全是 0） |
| `acc_prune_dup.py` | 清掉包里不属于我们的渲染物：① root 子树之外的第二套 prefab（SMR `m_Enabled=0`、`ChaAccessoryComponent.rendNormal=[]`）；② **所有模板特效**（`ParticleSystem`/`TrailRenderer`/`LineRenderer` 所在 GameObject `m_IsActive=0`，粒子再 `playOnAwake/looping=0`）。⚠️ 模板的特效挂在会被搬动的骨上，不关就会从裙摆下方喷雾（`docs/parts/27-挂点-饰品与配饰.md`）。`--fx-only` 只做第 ② 项，刚性件用它 |
| `acc_skirt_scan.py` | 扫原版库：每个带 DynamicBone 的蒙皮件报顶点数 / 骨数 / DB 数 / 骨链包围盒 / **顶点到主骨距离的 p50·p95·max**。选骨骼模板前先跑它，别凭"看着像"挑 |
| `acc_pose_check.py` | 用 Unity 的蒙皮公式 `p' = Σ w·(M·B)·p` 验"骨头动了网格跟不跟"：先报**顶点到主骨距离**（>0.20 m 会告警——静止偏差为 0 也可能已经塌了），再报静止偏差，再转指定的骨若干度报位移分布。`--prefab` 过滤共用同一 mesh 的另一个 prefab。**顶点流布局从 `m_Channels` 推导、不硬编码 stride**——写死过一次 UV 的字节数，结果写入器与校验器一起错、离线全绿（`docs/parts/27-挂点-饰品与配饰.md`） |
| `acc_view.py` | 从 bundle 读回网格 + 用包内贴图按 UV 采样渲染五视图；`--extra 'hair_f.npz:4a2b33,...'` 可把头发等参照件画在配件之下，用来看互穿；`--center/--dist/--node-rot` 给身体件用 |
| `verify_acc.py` | 饰品三件套验收（包/网格/贴图绑定/清单行/缩略图），默认读游戏目录；模板包里有多件时必须 `--mesh` 点名 |

> 饰品的网格没有骨骼、顶点在外置 `.resS` 流里、通道里没有 tangent——这三条让它和服装线工具不通用，
> 具体坑与判据见 `docs/parts/27-挂点-饰品与配饰.md`。配件的互穿验收走 `acc_view.py --extra` 的同空间叠画与三角求交（见该篇 §2.10 附加门）。

## 头部线（外来整头 / 脸壳）

| 脚本 | 作用 |
| --- | --- |
| `head_container_sync.py` | **按名加载的一致性门禁**：把 container 键重写成对象的 `m_Name`（Material/TextAsset），给无条目的改名/克隆对象补裸名键 + 真实依赖闭包 preload（不借用切片）；`--ab-name` 同时写 `m_Name`/`m_AssetBundleName`（资源表按它索引）；写完 `--require` 逐个重读校验，幂等 |
| `head_acc_fix.py` | 头脸配件网格收口：清空**冗余配件副本**（睫/眉/牙/舌/犬齿，交付件里本就 `m_Enabled=0` 的重复件）的合成帧；坍缩眼睑改单骨 weight=1；可选关掉读错图集区域的件。**最接近点 delta 转移路线已弃**（会落到相邻壳层），不要再接回 |
| `head_expr.py` | 表情通道表写入：源 `.blend` 的卡通表情键按语义组合成 HC 通道名，delta 按**源顶点索引**写入，入口强制 `index_gate`（顶点数 + 拟合后逐点残差 p50 阀值），焊接/合并/重排后拒绝执行 |
| `face_card.py` | 角色卡容器读写：只改 Custom 组（rec0 脸部 40 键 / rec1 身体 23 键）+ `--dump` 回读；`--set`/`--set-rec1` 改任意字段。**服装槽在 Coordinate 组，不归它管**（见 `docs/common/11`） |
| `head_part_export.py` | **源模型逐分区导出（Blender 无头）**：`--blend --object --out [--parts]`，按材质分出"纯分区"（所有相邻面同材质的顶点；跨材质顶点单独计数并另存位置），导出每分区 `pos/nrm/uv/tris` + 全局行号 + 逐 shape key 逐分区 delta（JSON + npz）。`--scale/--translate/--axis-map` 可一次换到交付空间（`p'=s·A·p+T`，`d'=s·A·d`，写出 `applied` 标记）；主 blend 无 UV 时 `--uv-fallback auto` 去同目录 Tpose 主 blend 按位置取 UV。`--list` 只看分区表 |
| `head_part_fidelity.py` | **分区源忠实门禁**：`--bundle --mesh --src [--rows] [--channels] [--out]`，六类检查——分区几何残差（p50/p95/max/覆盖率，源侧退化三角形用顶点距离兜底）、逐分区逐通道 delta 源忠实（峰值比 / 非零集合 / 逐行差 ±0.01mm，对应关系走"重合窗口+重合重复点"）、副本网格声明清帧实测（逐帧 `vertexCount` + delta 池）、分区×分区相交对数 vs 源自身基线（相似变换不变量）、新出现相交的相切深度分级（≤0.05mm 记量化相切，>0.05mm = HARD）、布局（stride/缓冲长/权重和/骨索引/池切段/AABB）。退出码 0 PASS / 1 HARD / 2 REVIEW / 3 输入错误 |

## 裂缝 / 接缝 / 贴图空间

| 脚本 | 作用 |
| --- | --- |
| `cloth_crack_view.py` | 裂缝类缺陷的**看图/计数/UV 量**五子命令：`thin` 暗细线 + 暗块计数（隔离前景、形态学开闭，`--edge-pad` 保证贴边的背景不会被当成细结构）；`mask` 裂缝掩码（`flat` 隔离前景 / `game` 游戏口径）；`sections` 定 z 截面的**环数表**（判断回焊/让位有没有多出环）；`density` **分带纹素密度 px²/mm² + 退化三角形 + UV 翻转 + 等周上限**（环周长 P 的 UV 内接面积上限 = P²/4π，超过则“不开 UV 缝不可达”）；`atlas` **图集内容门禁**（岛内纯黑 vs 参照图下限、逐岛密度散布/拉伸、与参照的逐像素相同率、并排目视图）。只读图与 npz，不做修复 |
| `tex_bake_transfer.py fit\|pick\|bake\|profile` | **跨网格图集重烘**（图集内容崩坏时用）：`fit` 源→游戏空间的固定尺度 ICP（尺度必须给锚点 `--scale` / `--rim-shell`）；`pick` 姿态消歧（长件↔长件 / 短件↔短件，四个轴姿态全部分数留档）；`bake` 逐三角重采样（最近顶点一环 + **法向同侧** + **角点 6 置换取最近**，逐顶点搬会把源 UV 缝拼错）、覆盖率/零 UV 面积/岛内纯黑门禁、`--pad` 直接调 `tex_pad`；`profile` 高度→颜色剖面门禁。**修的是颜色/图案，修不了每平方毫米多少 texel**（密度问题见 `cloth_crack_view density`） |
| `cloth_seam_zip.py` | 接缝三事：`profile` 边界环**宽度剖面三分类**（自镜像零面积折叠缝 / 窄缝 / 真实开口）+ 环形状分类 + `--step0` 源对照表给 `present_in_source`/`pipeline_introduced` 标签；`zip` 三模式拉链（`fold` 重合焊 / `bridge` ≤阈值桥接 / `back` 回焊到锚环），硬门禁 = figure-8 不变多、锚环逐字节相同、权重和、退化政策；`pxgate` 静态外观门禁（掩码外差异 + AA 带对照 + 整图位移搜索）。**设计开口一个顶点不动** |
| `cloth_inner_fit.py` | 同族里外件**里层让位**：里层顶点沿素体法向收进外件腔体（只收不放）。双约束 = 素体法向射线命中外件壁距离 − `--margin`，叠加顶点自身到外件的有符号距离（只靠射线会漏侧面鼓出）；符号用 `TriQuery.signed`（射线奇偶在未焊合边界上不可靠）；`--collar-cut` 豁免开口穿出；`--drive` 两态取 min；`--floor` 是“陷进素体”的下限（不可满足点列表报、不硬压） |
| `tex_pad.py` | 贴图 padding：`pad --mode map\|normal` 岛内**逐字节不动** + 岛外按最近岛色逐字节拷贝 + 背景长满；`dump` 从 bundle 导出 Texture2D。门禁 = 岛内 0 差异 + 近场带逐字节拷贝 + 全图填满。<br>⚠️ **mip 采样命中旧底色的比例不能当判据**：岛边颜色接近底色时 pad 后该比例会**上升**（实测 22.41%→22.73%），该度量有内容下限（用内部对照 + 每岛均值色地板值测）；低于下限的部分是布局渗色（岛间距不足），padding 修不了 |

## 离线验证（契约 → 内核 → 门禁 → 预览）

装进游戏之前的完整验证链（方案、命令、失败模式与能证 / 不能证边界）见 [`docs/common/06-验证与门禁.md`](../docs/common/06-验证与门禁.md)。**这一段的入口都不在本目录**，而在中间件 hc-mw（`python -m mw ...`）；本表只说明它们各自解决什么。

| 脚本 | 作用 |
| --- | --- |
| `mw gate check\|batch\|neg` | **等价门禁**：`check --bundle <包>` 逐行给 `HARD`/`REVIEW`/`PASS` 并带 `data-equal:` / `unverifiable:` 证据；`batch --root <交付目录>` 扫整套；`neg` 跑 13 个负样本回归。退出码 0 PASS / 1 HARD / 2 REVIEW / 3 输入错误。`runtime.probe` 在没有运行时真值时恒为 REVIEW |
| `mw kernel selftest\|snapshot\|lists`（中间件） | **离线内核**：`selftest` 跑 9 项不依赖游戏的自检；`snapshot --all-samples --out <目录>` 按统一 schema 出 6 件快照；`lists` 校验全部列表链 |
| `mw kernel compare`（中间件） | 内核快照 vs 运行时真值的逐字段 `max\|Δ\|` 表；缺真值即 `NO-TRUTH` |
| `mw preview render\|check`（中间件） | ⚠️ `render --fit` 入口崩溃（`material_color` AttributeError，已知缺陷）。**预览调试器（唯一渲染入口）**：`render` 一条命令出图，三种输入（`--bundle` 现场解码 / `--snapshot` 只读快照 / `--fit + --body` 旧摆姿几何）共用同一颗光栅，六类部位 × 五模式（`game/texture/flat/heat/nofill`；**默认 `game`** = 游戏口径：单 z-buffer、按材质 `_Cull` 单双面、不遮素体、按颜色槽相乘（`_Main_texture × lerp(_Main_color_01, _Main_color_02, _Main_color_mask.g)`，线性空间，色槽没置白就照实发暗/染色）；所有模式都按包内 `activeSelf` / `activeInHierarchy` / `Renderer.enabled` 剔除游戏不画的件）× 默认三视图/真值机位/近景（`waist`/`neck`/`hem`/`feet`）；**姿势只两档**（原姿势 / T-pose，`--pose`）；`check` 对单包/整目录一次出 `HARD/REVIEW/PASS` 逐行证据（与 `mw gate` 同源）+ 有真值时三判据 + `debug.json`。`flat` 分样本件色（`--flat-color`）与参照件色（`--flat-body-color`） |
| `mw iou check` | 真值三判据（位置/形状/贴图）核对；真值出图经内部后端 `mw/preview/truth.py`（无独立 CLI/页面），被 `mw preview check --truth` 复用，阈值不变 |

## 验收

| 脚本 | 作用 |
| --- | --- |
| `orig_fidelity.py` | **四域主仪器**（M0–M11 + 门禁 + REPORT）：形状 / 贴图 / 穿模 / 还原度与源模型 + 素体双向比；`--selftest`、`--calibrate self\|pair\|transform`、`--prod-uv-quant none\|half`；参数与判据见 `docs/common/14-四域验收仪器.md` |
| `fidelity_tear.py` | 断裂后三层：M12 可见裂痕 / M13 连通件分裂 / G3 折痕链；自带注入标定表与 `--selftest` |
| `fidelity_ops.py` | 穿模域算子层与包解码：`prepare` 缓存素体+骨架；`dump_bundle` / `merged_skel` / `measure_pose` / `float_mask` / `chord_metrics`（阈值表 `TH`） |
| `fidelity_fixlist.py` | 读数 → 可执行工单：定位 + 推荐算子 + 豁免判定 + 回归护栏；`--selftest` |
| `fidelity_probe.py` | 已知答案注入集：10 用例 / 50 条断言，判据 `fails == []` |
| `cloth_pose.py` | 骨架 LBS 摆姿（**不进预览器**：预览器只认原姿势 / T-pose 两档）；`set_heel(h,a,t)` / `--heel 0.05,25,15` 是 HC 高跟鞋插件的摆脚语义（局部后乘、`cf_n_height` 绝对覆盖） |
| `heel_pose.py` | 高跟两态一条命令：按插件语义摆脚 → 读数（`sole_min_y` / `shoe_inside_body` / `foot_out` / `edge_ratio` / `lift` / `collar`）+ 摆姿 npz + PNG（默认 `front,left,three,feet`，默认口径 `game` = 游戏口径：单 z-buffer、按材质 `_Cull`、不遮素体；视角与屏幕 x 均以角色为准——`left` 机位在 −x、`right` 在 +x，出图与实机同手性）；`--body-only` 验证抬 `height` 后脚仍落地 |
| `shoes_delivery_check.py` | 鞋类**成品交叉校验**：包内顶点数 = 渲染器名 = 预设文件名 = 列表行，缩略图 Sprite 已注册、预览计数齐；只读 `dist/Sparkle_Shoes`，`FAIL=0` 才收。列表/预设的期望值写在该文件头部常量里 |

## ab/

打包与写网格核心，仅 4 个：`hc_package.py`（抽包/打包，`cloth_build`/`hc_cloth_list` 走它）、`hc_write_mesh.py`（写网格，`cloth_build` 走它）、`hc_list.py`（列表数据结构，被 `hc_package`/`hc_cloth_list`/`hc_inventory`/`probe_cloth` import）、`hc_validate_bundle.py`（打包后校验 AB 结构，防启动崩溃）。

## 头部 / 表情

| 脚本 | 作用 |
| --- | --- |
| `head_expr_field.py` | 表情位移场传递：同分区 + 法线对齐供体、精确行钉住、Laplacian 平滑、逐行分级；六道硬闸全过才允许 `--write`（"源侧静止分区整块置零"是硬规则） |
| `head_part_export.py` / `head_part_fidelity.py` | 分区源忠实线的两端：前者从源 `.blend` 导出逐分区几何 + 逐键 delta（可一次换到交付空间）；后者对交付头包跑六类门禁（几何残差 / delta 源忠实 / 副本清帧 / 相交基线 / 相切深度 / 布局），退出码 0/1/2。配方见 [26C §C.5](../docs/parts/26C-面部-路线定案与整头合并.md) |
| `bs_channel_reorder.py` | blendshape 通道表重排/改名/合并（按名字与 `nameHash` 对齐，保持 frame 索引一致） |
| `ab_manifest_build.py` | 从目录树生成 AssetBundle manifest（含依赖与容器键），供 manifest 注册门校验 |
| `ab_list_manifest_patch.py` | 把列表行 / manifest 补丁写进 `abdata/list/characustom` 一类列表包（带备份与回读核对） |
