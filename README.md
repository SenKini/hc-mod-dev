# HoneyCome 服装 MOD 工作区

把 Blender（MMD）花火服装与头发做成 HoneyCome 可用 MOD 的可复现工作区。交付件：
`dist/Sparkle_Cloth/`（上衣 + 内裤 + 手套 + 四件饰品：面具 / 发带 / 后裙 / 腰饰）、
`dist/Sparkle_Hair/`（前发 + 后发）、`dist/Sparkle_Socks/`（袜子）、`dist/HC_Heelz/`（高跟鞋插件）。

- 目标游戏：`D:\game_copy\HC`（v2.0.7 整合包，Unity 2021.3.14f1 / IL2CPP / BepInEx 6，无 Sideloader ⇒ 走 hardmod）。
- 源素材：`blender\花火1.0_Tpose_上衣.blend`、`花火1.0_Tpose_内裤.blend`、`花火1.0_Tpose_头发.blend`、`花火1.0_Tpose_袜子.blend`。
- 目标：形状尽量保持原样地复刻花火的服装。

> **红线：`blender/` 里的任何文件都不许删除、不许移动、不许覆盖。** 它是所有产物的唯一源头。

## 现状（2026-12-03 收尾）

| 项 | 状态 |
| --- | --- |
| 上衣 `dist/Sparkle_Cloth/.../hanabi_top01.unity3d` | 2.69 MB；列表 ID 845010，第 7 列 `Coordinate=0`（不禁用下装，可与内裤同时穿） |
| 内裤 `dist/Sparkle_Cloth/.../hanabi_bot01.unity3d` | 3.25 MB；列表 ID 845011 |
| 手套 `dist/Sparkle_Cloth/.../hanabi_gloves01.unity3d` | 2.09 MB；列表 ID 845020；源件左右不同款（右手全长手套 + 左袖喇叭口），走「体表贴皮壳」而不是重定向。读数见 [14 §16](docs/14-手套mod可行性审视.md) |
| 面具 `dist/Sparkle_Cloth/.../acc/hanabi_mask01.unity3d` | 474 KB（484 961 B）；列表 ID 845030，装饰→头，挂点 `a_n_head`；**不蒙皮**（刚性饰品，另一条装配路线）。配准残差 4.7 mm、到头皮最小间隙 15.21 mm（= 源件的设计间隙）、穿透 0/390；在**角色左脸**（源件同侧，源→游戏要 x 取反，见 [16 §5.5](docs/16-饰品mod.md)）；与后发 0 对相交、与前发 148 对（刘海压过面具下缘，见 [16 §13](docs/16-饰品mod.md)） |
| 发带 `.../acc/hanabi_hairband01.unity3d` | 1.45 MB；列表 ID 845031，装饰→发，挂点 `a_n_head`（`a_n_hair_pin` 在 1/9.6 缩放的小 prefab 变体里，不可用，见 [16 §12.1](docs/16-饰品mod.md)）；1039 v / 906 t，512² 贴图（UV 岛密排）；到头皮 min 54.2 mm 是给双马尾留的量，叠 `hanabi_hair_b` 后正好卡在两个马尾根部 |
| 后裙 `.../acc/hanabi_backskirt01.unity3d` | 3.68 MB；列表 ID 845032，**装饰→腰**，挂点 `a_n_waist`（与腰饰同槽，二选一）；1867 v / 2440 t，1024² 贴图；从腰垂到膝、背面是完整裙片+腰带；**物理骨摆动**（`ao_neck_01` 搬骨 + 单列 5 节，跨链边 0/7320，见 [16 §12.7](docs/16-饰品mod.md)）；到身体 min +1.3 mm、p05 +8.2、中位 +60.9 mm，贴面 <2 mm 只有 1/1867 |
| 腰饰 `.../acc/hanabi_waistcharm01.unity3d` | 1.01 MB；列表 ID 845033，装饰→腰，挂点 `a_n_waist`；1370 v / 1400 t，512² 贴图（UV 岛密排）；穿透 0/1370、min +18.5 mm；在**角色左前腰**（狐面挂坠） |
| 捏人列表 / 缩略图 | 已装（七件各用一个不同的原版底包做缩略图，避免 PathID 撞车） |
| 前发 `dist/Sparkle_Hair/.../hair/hanabi_hair_f.unity3d` | 617 KB（631 641 B）；列表 ID 845040（cat 102 `bo_hair_f`）；1309 v / 1470 t，1024² 源图集直出；刚性 → `cf_J_hairF_top`；陷入颅骨 0、间隙 p1/p5/p50 = 1.7 / 8.9 / 35.2 mm、陷入身体 0 |
| 后发 `dist/Sparkle_Hair/.../hair/hanabi_hair_b.unity3d` | 631 KB（645 707 B）；列表 ID 845041（cat 101 `bo_hair_b`）；1514 v / 2037 t；双马尾源 T-pose 是张开的，导出前用源骨链摆成下垂（x ±0.41 → ±0.19 m）；发际线后颈弧下垂 8 mm 后前贴到后颈皮肤 3 mm（只收下缘、不加几何）；陷入颅骨 0、间隙 p1 16.7 mm、陷入身体 0 |
| 头发缩略图 / 列表行 | 缩略图 = mod 图标 `assets/icon/sparkle_avatar_1306.png`（花火头像）；两行列表包与两个缩略图包各自换了 CAB（同源模板会撞 CAB 被 Unity 拒载）；缩略图按 sprite 自己的贴图引用写像素并只留该对对象；裁包后 preload 表按依赖闭包重排；`rendHair`/`rendLines` 只能填渲染器（填材质点选即闪退），见 [19 §5](docs/19-头发mod.md) |
| 袜子 `dist/Sparkle_Socks/.../hanabi_socks.unity3d` | 1.42 MB（1 424 022 B）；列表 ID 845620，`[hanabi] 花火ソックス`（类目 111 袜子 / kind 27）；**6424 v / 11329 t**，103 骨，1 材质 `m_cf_socks_tundere00`，2048×1024 单图集（12 层 mip）；源件是残件（开壳、五瓣分趾、无厚度、左右不同款），走「从体表生成壳 + 附件迁移」补全：脚部整片圆头封口（28 个截面全单环、脚尖留白 0.110 mm）、角色姿态下壳到素体最小 1.60 / 1.56 mm、中位 2.73 / 2.53 mm、穿入 0；长筒袜口按源件剖面成形（σ=2 格圆滑后 rmse 0.239 mm、逐格 max|Δ| 0.613 mm、唇线局部起伏 0.93 mm），短袜口 0.2371；附件 64 件全部有接触（跑到腿外的 4 个环件已投影到宿主面 +1.0 mm）；门禁 hc_equiv HARD=0（PASS 39 / REVIEW 2）；做法见 [26](docs/26-经验-衣物件补全通则.md)，逐项读数与复跑见 [24](docs/24-袜子mod.md) |
| 拟合读数（上衣/内裤） | T-pose 陷入 0、像素穿模 0.00%（0/39894）、裂缝 0、后吊带间隙 2.84 mm（回贴前 13.4）、衣服间穿模 0 对 / 露头 0 顶点；BodyMask 四列置 0（不挖空身体）。全表见 [12 §8](docs/12-服装拟合验证.md) |
| 拟合读数（手套） | 三姿势陷入 15~17 顶点 4.0 mm（全是腕带**内壁**，被外壁包住不可见）、像素穿模 0.00%、缝分裂 0、strain p99 0.000 |
| 验收方式 | 游戏内运行不可靠 ⇒ 全部判定来自离线数值 + 透视渲染，见 [12](docs/12-服装拟合验证.md)；装进游戏之前的等价门禁与真值对表见 [25](docs/25-离线验证-方案.md) |
| 门禁复核 | `tools/hc_equiv.py check --bundle <包>`：`HARD` 的每一条带 `data-equal:` 证据，`REVIEW` 才是要人看的 |

刚性基线的竖向锚点：上衣 `t_y = −0.1147`、内裤 `t_y = −0.0805`，依据与复现见 [13 §5.6](docs/13-基线对齐-方案调研.md)。

四件都已装机（`D:\game_copy\HC`），重启游戏后在「上衣 / 下装 / 手袋」里找 `[hanabi] …`，面具在「装饰 → 头」里。
袜子也已装机，在「服装 → 袜子」里选：类型栏的系列名就是 `[hanabi] 花火ソックス`，格子第一格为「无」，其后就是本件。
前发 / 后发也已装机，在「发型 → 前发 / 后发」里找 `[hanabi] 花火前发` / `[hanabi] 花火后发`。
经验分五层，换一件东西可以直接套：
**贴皮件怎么做**（路线选择、接缝顶点、弦切、权重、模板通道、验收五级）见 [15](docs/15-经验-贴皮类服装通则.md)；
**挂件怎么做**（槽位与挂点空间、三段配准、贴图直通、刚性/蒙皮决策、身份五层、六道门）见 [18](docs/18-经验-配件挂件线的通用做法.md)；
**浮空件怎么贴合**（射线覆盖判据、先查"透过去看到的是什么"、五种修法的代价排序、边缘局部贴皮的硬约束）见 [20](docs/20-经验-浮空曲面件的贴合与验收.md)；
**贴皮衣物件怎么补全**（以原版为尺子、间隙曲线而非单值、开口唇线的口径、附件按环/飘带分治、姿态空间投影再反蒙皮）见 [26](docs/26-经验-衣物件补全通则.md)；
**头发怎么做**（姿势必须先修、cloth 直通材质、UnityPy 三次静默丢改动、裁包后必须重排 preload 表、近距离才算穿透）见 [19](docs/19-头发mod.md)；
**做坏了怎么查**（判据三层、十条通则、形态学分诊、交付门禁）见 [17](docs/17-经验-改包类工作的通用排障方法.md)。
具体到花火这六件的读数、命令与每一次失败复盘，在 [16](docs/16-饰品mod.md) 与 [19](docs/19-头发mod.md)。

## 目录

```
blender/      源模型（7 个 .blend）—— 只读，永不删除
dist/         交付物：Sparkle_Cloth（上衣 + 内裤 + 手套 + 四件饰品 + 缩略图 + 列表 + 预览）、
              Sparkle_Hair（前发 + 后发 + 缩略图 + 列表 + 预览）、Sparkle_Socks（袜子 + 缩略图 + 列表 + 预览）、HC_Probe（游戏内探针插件），装法见各自的 README
docs/         文档：路线 / 工具链 / 流程 / 拟合 / 调研 / 手套（14）· 制衣通则（15）· 饰品日志（16）· 排障方法（17）· 挂件通则（18）· 头发（19）· 浮空件贴合通则（20）· 袜子（24）· 离线验证方案（25）· 衣物件补全通则（26）
tools/        现役工具 + sock_check/（贴皮件验收脚本）+ hcr/（离线内核）+ ab/（打包与写网格核心）+ bin/（仅存 SB3UGS 压缩包，生产线不用），地图见 docs/02
assets/       icon/（mod 图标）+ 交付用的图标源图
work/         过程目录（不入库，见下）
```

`work/` 只保留**构建与门禁直接读的输入**（2026-12-03 袜子线收尾后 10.1 MB）：

```
work/hair/src/  hc_face.npz / hc_body.npz / hc_head_bone.json（游戏头、身体、头骨参照）· tex_f / tex_b（图集切片）
work/hair/fit/  f.json / b.json（摆位结果，hair_build 的唯一几何输入）· b_nape.json（hair_install 每次重建）
work/verify/    body.npz / body_skel.json（游戏身体网格与骨表，袜子与贴图渲染的比对面）
work/socks/     mod_R.npz / mod_L.npz（壳）、reg_sock.json / legfit.json（配准与剖面）、src_left/right.json、tex/（图集）、pkg/（成品包）、render/（预览）
```

中间包、调试图、对齐结果、逐版本快照、门禁产物一律不留——源几何与摆位都能由 `.blend`、
`tools/cloth_src_export.py`、`tools/hair_place.py` 按 [19 §9](docs/19-头发mod.md) 重新生成，跑完即删。

**判据**：删掉任何文件后，按 [19 §9](docs/19-头发mod.md) 的复现命令能重新产出一致的包；
不能重现的才叫资产，其余都叫过程。证据图在 `docs/img/`（手套的在 `docs/img/glove/`）。

**判据**：删掉任何文件后，按 [16](docs/16-饰品mod.md) 的复现命令能重新产出一致的包；
不能重现的才叫资产，其余都叫过程。证据图在 `docs/img/`（手套的在 `docs/img/glove/`）。

## 复验 / 装机

```powershell
$py = 'C:\Users\SenKini\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
& $py tools/cloth_verify.py check --bundle 'D:\game_copy\HC\abdata\chara\MOD\hanabi\cloth\hanabi_top01.unity3d' --game 'D:\game_copy\HC' --poses tpose
& $py tools/baseline_view.py --help                         # 正交三视图 / 局部放大 / A-B 对照
```

任意 HC 服装包的检验入口是 `tools/cloth_verify.py check --bundle <包>`；判据、口径与门禁顺序在 [12](docs/12-服装拟合验证.md)，修复命令在 [11](docs/11-服装拟合修复.md) §4。
**装进游戏之前的等价门禁**是 `tools/hc_equiv.py check --bundle <包>`（`HARD`/`REVIEW`/`PASS` + 退出码 0/1/2），离线内核是 `tools/hcr/cli.py`，出图与调试判决是 `tools/hc_preview.py`（`render` 一条命令从包出图、`check` 一次出 `debug.json`），方案、命令与「能证/不能证」见 [25](docs/25-离线验证-方案.md)。
头发包的检验入口是 `tools/hair_verify.py --abdata dist/Sparkle_Hair/abdata`（从要交付的包读回网格与贴图再算读数 + 出六视图预览，预览只画头 + 发），口径见 [19 §7](docs/19-头发mod.md)。
袜子包的检验入口是 `tools/ab/hc_validate_bundle.py <包>` + `tools/tex_render.py`（逐像素贴图渲染：三角形内插 UV + 双线性采样，唯一能判贴图连续性的查看器），口径见 [24 §8](docs/24-袜子mod.md)。

饰品加一道**包身份唯一性**门禁——`tools/acc_check_set.py`（CAB 名 / AB 名必须全套唯一）。
Unity 判"同一个包"用的是包内 SerializedFile 的 CAB 名，同源复制的包会让第二个直接拒载，
表现为"列表里选得中、模型不出现"。原理与日志见 [16 §12.8](docs/16-饰品mod.md)。

## 界面操作脚本（创建角色 · 女角色）

把「启动游戏 → 创建角色 → 女角色」这一段界面做成可脚本操作的流程，方案与坐标表见
[21](docs/21-女角色创建界面操作脚本方案.md)。

```powershell
$py = 'C:\Users\SenKini\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
& $py tools/hc_ops.py enter          # 标题 → 创建角色 → 女角色
& $py tools/hc_ops.py calibrate      # 反推并补偿鼠标注入偏移
& $py tools/hc_ops.py cat 1; & $py tools/hc_ops.py sub 1 0; & $py tools/hc_ops.py slider 0 70
```

`tools/hc_ui.py`（Win32 注入与截屏）· `tools/hc_locate.py`（元素定位）·
`tools/hc_cc.py`（界面模型与校验）· `tools/hc_ops.py`（命令入口）· `tools/hc_shot.py`（核对截屏）。
偏移补偿与实测行位缓存在 `assets/ui/`。

## 高跟鞋插件

`dist/HC_Heelz/` 是 HC 的高跟鞋插件：穿带跟的鞋时按预设抬高 `cf_n_height`、旋转
`cf_j_foot_L/R` 与 `cf_j_toes_L/R`，换鞋/脱鞋后恢复原版。内置原版 `o_shoes_pumps00`
预设（0.05 m / 25° / 15°），`H` 键开 GUI，`Edit Mode` 调参、`Save Config` 存当前鞋。

```powershell
# 安装：把 dist/HC_Heelz/BepInEx 覆盖到游戏根目录
Copy-Item 'dist\HC_Heelz\BepInEx' 'D:\game_copy\HC\' -Recurse -Force
```

实现、HC 适配的三个时序问题与实机验收见 [23](docs/23-高跟鞋插件-实现与验证.md)。

## 文档

| 文档 | 内容 |
| --- | --- |
| [08-流程-服装](docs/08-流程-服装.md) | 仿制路线（抽模板 → 拟合 → 权重 → 写网格 → 换贴图 → 列表）、实测规格与坑表 |
| [11-服装拟合修复](docs/11-服装拟合修复.md) | 相似变换对齐、分件算子选型、已知限制与复现命令 |
| [12-服装拟合验证](docs/12-服装拟合验证.md) | 五类缺陷判据与阈值、读数口径、误报/漏检、门禁顺序、交付件实测结果 |
| [13-基线对齐-方案调研](docs/13-基线对齐-方案调研.md) | 为什么尺度和朝向必须先定、只做相似变换怎么把服装放到位 |
| [09-服装外部资料与路线对比](docs/09-服装外部资料与路线对比.md) | zipmod/KKBP/Unity 三条路的证据判定与可溯源资料 |
| [14-手套 mod 可行性审视](docs/14-手套mod可行性审视.md) | 手套从源件到装机的全过程：左右不对称的证据、接缝顶点与弦切两类穿模、权重与 UV1、打包与验收读数 |
| [15-经验-贴皮类服装通则](docs/15-经验-贴皮类服装通则.md) | **通用经验（制衣）**：三条路线的适用边界、八条硬规则、装配约定、验收五级口径、反模式清单 |
| [16-饰品 mod 线](docs/16-饰品mod.md) | **逐件日志**：挂点列与坐标空间（`a_n_*` 混着三种空间）、模板主贴图、外置顶点流、通道维度、UV 方向、三段摆位判据、四个饰品的槽位与读数、复现命令、§12.6–12.10 的排障复盘 |
| [17-经验-改包类工作的通用排障方法](docs/17-经验-改包类工作的通用排障方法.md) | **通用经验（排障）**：判据三层结构、十条通则、现象→判据速查表、交付前十项门禁、反模式。不限于服装，任何"没有源码、只能改二进制包"的工作都适用 |
| [18-经验-配件挂件线的通用做法](docs/18-经验-配件挂件线的通用做法.md) | **通用经验（挂件）**：挂件 vs 贴皮的判定、配件解剖五问、三段式配准、贴图烘焙与直通化、刚性/蒙皮决策表、身份五层、模板继承清点、六道验收门、交付清单模板。换一个引擎/一件配件照样能用 |
| [20-经验-浮空曲面件的贴合与验收](docs/20-经验-浮空曲面件的贴合与验收.md) | **通用经验（浮空件贴合）**：射线覆盖判据（H/K/B/透 四分类）、先判定"透过去看到的是什么"（法线点积辨内壁）、五种修法的代价排序、加层只有"不可见位置"合法、边缘局部贴皮的硬约束、构建改动证明与离线/实机差异的分工。适用于任何有意悬空的曲面件 |
| [19-头发mod](docs/19-头发mod.md) | **逐件日志（头发）**：为什么走 cloth 直通材质、坐标与尺度、双马尾姿势怎么修、摆位读数、打包模板的硬条件与 UnityPy 三次静默丢改动、裁包后重建 preload 表（死 pathID = 点选闪退）、列表行与 CAB 唯一性、交付门禁 |
| [24-袜子mod](docs/24-袜子mod.md) | **逐件日志（袜子）**：残件补全的路线判定、源件解剖、原版袜子基线读数、配准、壳生成（脚趾/脚底/袜口/法线）、柱面 UV 与设计迁移（48 带渐变、双图集）、打包与列表行两处必改、13 条坑表 |
| [02-工具链与环境](docs/02-工具链与环境.md) | 本机环境与 `tools/` 工具地图 |
| [21-女角色创建界面操作脚本方案](docs/21-女角色创建界面操作脚本方案.md) | 捏人界面的脚本化：坐标模型、点击偏移三层成因与自校准、逐动作校验、手册动作到命令的对照表 |
| [22-高跟鞋插件-外部调研](docs/22-高跟鞋插件-外部调研.md) | KK/KKS 高跟原理、HC 插件栈、Swdz HighHeels 方案与未决问题 |
| [23-高跟鞋插件-实现与验证](docs/23-高跟鞋插件-实现与验证.md) | 重编译 Swdz 源码、HC 上的三个时序修复、构建命令、实机验收读数与限制 |
| [25-离线验证-方案](docs/25-离线验证-方案.md) | **离线验证唯一入口**：为什么离线判过游戏却错、五段式方案、实跑命令、失败模式 F1–F22、能证/不能证边界、已知局限与现状（T02 已验收：单命令 53.6 s 采 6 件；`compare.py` 退出码 1、10 个字段超差；预览调试器 `hc_preview.py` 为唯一渲染/判决入口，三判据分档见 C4 §4） |
| [dist/Sparkle_Cloth/README](dist/Sparkle_Cloth/README.md) | 装法、源几何、对齐量、修复与验收读数 |
| [dist/Sparkle_Hair/README](dist/Sparkle_Hair/README.md) | 装法、文件清单、发色固定方式 |
| [dist/Sparkle_Socks/README](dist/Sparkle_Socks/README.md) | 装法、文件清单、部件与不进包的部分 |
| [dist/HC_Heelz/README](dist/HC_Heelz/README.md) | 高跟鞋插件装法、GUI 用法、预设格式与注意事项 |
