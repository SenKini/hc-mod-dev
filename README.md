# HoneyCome MOD 工作区

一句话：把 `blender/` 的花火源模型做成 HC 可用的服装 / 头发 / 袜子 / 饰品 / 鞋 MOD，并维护高跟鞋插件。

## 目标与环境

| 项 | 值 |
| --- | --- |
| 目标游戏 | `D:\game_copy\HC`，HoneyCome v2.0.7 整合包 |
| 运行时 | Unity 2021.3.14f1 / IL2CPP / BepInEx 6.0.0-be.697 / Il2CppInterop 1.4.6 |
| 路线 | **无 Sideloader ⇒ hardmod**：直接改 `abdata` 资产包 + 捏人列表行，装进游戏目录 |
| 源素材 | `blender/` 下 9 个 `.blend`：`花火1.0_Tpose`、`_上衣`、`_内裤`、`_头`、`_头发`、`_手套`、`_袜子`、`_鞋`、`_饰品` |
| Python | `C:\Users\SenKini\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`（UnityPy 1.25.4 / numpy 2.3.5 / scipy / Pillow 12.3.0） |
| Blender | `C:\Program Files\Blender Foundation\Blender 4.2\blender.exe`（无头导入 `.blend`） |
| 插件构建 | .NET SDK 6.0.428（`tools/dotnet-sdk`）+ `D:\game_copy\HC\BepInEx\interop` |

- 所有命令在仓库根执行；`$HC` 可用环境变量 `HC_ROOT` 覆盖。
- 判定走**预览体系**（[11](docs/preview/11-预览体系.md)）：**离线预览器**（`tools/hc_preview.py`）管结构与几何读数，**桥接 API**（游戏内实拍，`artifacts/HCHeadBridge/`）出真值图。服装 / 饰品 / 鞋 / 发 / 素体以离线预览器为主、桥接 API 抽检；**头 / 脸**只认桥接 API（见 [26-头部：面部与头](docs/parts/26-头部-面部与头.md)）。
- 输出目录（`--out` / `--outdir`）由调用方指定，过程产物不入库。

## 目录

```
README.md      本文件：目标 / 目录 / 交付物 / 红线 / 复验 / 文档索引
assets/        icon/（mod 图标 sparkle_avatar_1306.png，各包缩略图都来自它）
blender/       源模型（9 个 .blend）—— 只读，所有产物的唯一源头
dist/          交付物：Sparkle_Cloth / Sparkle_Hair / Sparkle_Socks / Sparkle_Shoes
               / Sparkle_Head / HC_Heelz + HC_Heelz.zip
docs/          一般性方法与经验（不记某个成品件的数据），入口 docs/README.md：common/（路线、拟合、贴皮、浮空、验证、排障、通用规律、工具链）、
               preview/（预览体系 / 离线预览器 / 桥接 API）、parts/（八个部位或类型的“流程 + 经验”）、research/（外部调研，带引用）
src/           HC_Heelz/ 高跟鞋插件源码（.csproj + 4 个 .cs）
artifacts/     HCHeadBridge/ 桥接 API（头/脸与整身实拍的入口）：插件源码 + DLL + build.py
               + cmd.sample.json + headbridge-client.py
out/           运行期过程目录（不入库）；唯一入库的是桥接一轮的驱动脚本 bridge/run_round.py
tools/         现役工具：顶层 *.py + ab/（打包与写网格核心）+ face/（整头面模分步修正）+ head_merge/（整头后脑缝合/颈对齐）+ hcr/（离线内核）+ sock_check/（贴皮件验收）
               + data/truth/（桥真值头裁图）+ dotnet-sdk/（.NET SDK，插件构建用）；nuget/ dotnet-home/ temp/ 构建时生成，不入库
```

## 交付物

装机统一做法：把对应包的 `abdata/` 整个覆盖进 `D:\game_copy\HC\abdata\`（保留目录结构），**重启游戏**（HC 不热重载 bundle）。卸载 = 删掉对应文件。

### Sparkle_Cloth（上衣 + 内裤 + 手套 + 四件饰品）

| 件 | 包内路径 | 列表 ID | 关键读数 | 装机位置 |
| --- | --- | --- | --- | --- |
| 上衣 | `abdata/chara/MOD/hanabi/cloth/hanabi_top01.unity3d`（8 393 095 B） | 845010 | 源 2781 v / 3478 t、两材质合并成单材质；陷入 0、像素穿模 0/39894、缝分裂 0、后吊带绝对间隙 2.84 mm；浮空块 72.0 cm²（REVIEW：浮空＝裙摆与蕾丝外扩）；对齐 `s=1.309893`、`t_y=−0.1147`；列表第 7 列 `Coordinate=0`（不禁用下装）；含半脱态真网格、三张主贴图带完整 mip 链（RGBA32 内联，体积因此到 8.39 MB） | 服装 → 上衣 |
| 内裤 | `.../cloth/hanabi_bot01.unity3d`（3 253 920 B） | 845011 | 源 426 v → 细分 3243 v / 5922 t；陷入 0、像素穿模 0/13908、缝分裂 0；浮空块 184.5 cm²（REVIEW：裙摆外扩）；`s=1.31`、`t=(0, −0.0805, −0.0403)`；打包按模板原网格绝对位置放置（偏移 `+0.1829 m`） | 服装 → 下装 |
| 手套 | `.../cloth/hanabi_gloves01.unity3d`（2 087 509 B） | 845020 | 1677 v / 2756 t（右手壳 900 v + 右腕带 227 v + 左袖口 550 v）；陷入 15~17 顶点（1.0%）最深 4.0 mm，全在右手腕带**内壁**（被外壁包住，不可见）；像素穿模 0.00%、缝分裂 0；手部尺度 `s≈0.98`（不是躯干的 1.3099） | 服装 → 手袋 |
| 面具 | `.../acc/hanabi_mask01.unity3d`（484 960 B） | 845030 | 390 v / 580 t、256² 贴图；刚性件**不蒙皮**，挂点 `a_n_head`；到头皮 min 15.21 mm（= 源件设计间隙）、穿透 0/390；在角色左脸；与后发 0 对相交、与前发 148 对（刘海压过面具下缘，忠于源件的取舍） | 装饰 → 头 |
| 发带 | `.../acc/hanabi_hairband01.unity3d`（1 448 152 B） | 845031 | 1039 v / 906 t、512² 贴图；刚性，挂点 `a_n_head`；到头皮 min +54.2 mm 是给双马尾留的体积，叠后发后正好卡在两个马尾根部 | 装饰 → 发 |
| 后裙 | `.../acc/hanabi_backskirt01.unity3d`（3 855 037 B） | 845032 | 1867 v / 2440 t、1024² 贴图；**蒙皮**，借用原版配件物理骨链（搬骨 + 单列 5 节，跨链边 0/7320）；到身体 min +1.3 mm、p05 +8.2、中位 +60.9 mm，贴面 <2 mm 只有 1/1867 | 装饰 → 腰（与腰饰同槽，二选一） |
| 腰饰 | `.../acc/hanabi_waistcharm01.unity3d`（1 007 430 B） | 845033 | 1370 v / 1400 t、512² 贴图；刚性，挂点 `a_n_waist`；穿透 0/1370、min +18.5 mm；在角色左前腰 | 装饰 → 腰（与后裙二选一） |

七件缩略图在 `abdata/chara/thumb/`，列表行在 `abdata/list/characustom/000_<ID>_<名字>.unity3d`；缩略图统一用 `assets/icon/sparkle_avatar_1306.png`，每件各换 CAB 并用不同的原版底包（否则 PathID / CAB 撞车）。

### Sparkle_Hair（前发 + 后发）

| 件 | 包内路径 | 列表 ID | 关键读数 | 装机位置 |
| --- | --- | --- | --- | --- |
| 前发 | `abdata/chara/MOD/hanabi/hair/hanabi_hair_f.unity3d`（641 644 B） | 845040（cat 102 `bo_hair_f`） | 1309 v / 1470 t，1024² 源图集直出；已按自制头重拟合：陷入颅骨 0（射线奇偶口径）、p1 2.0 mm、位移 ≤11.0 mm；权重沿物理链骨分布（多骨 53%、根骨占比 61%）、离颅骨 <10 mm 的区域钉死刚性；UV/拓扑不变 | 发型 → 前发 |
| 后发 | `.../hair/hanabi_hair_b.unity3d`（652 462 B） | 845041（cat 101 `bo_hair_b`） | 1514 v / 2037 t；双马尾源 T-pose 张开，导出前用源骨链摆成下垂（x ±0.41 → ±0.19 m）；按自制头重拟合：后颈发缘 p50 9.56 → 3.01 mm（收 38 个边界点、位移 ≤18.3 mm）、陷入颅骨 0；权重多骨 36%、根骨占比 39% | 发型 → 后发 |

发色固定（`lif_main_cloth` + `_Create_main_texture` 源贴图直出，不跟随游戏发色滑块）；缩略图 = 花火头像，两行列表与两个缩略图包各自换 CAB。

### Sparkle_Socks（袜子）

| 件 | 包内路径 | 列表 ID | 关键读数 | 装机位置 |
| --- | --- | --- | --- | --- |
| 袜子 | `abdata/chara/MOD/hanabi/cloth/hanabi_socks.unity3d`（1 424 022 B） | 845620 | 6424 v / 11329 t、103 骨、1 材质 `m_cf_socks_tundere00`、2048×1024 单图集（12 层 mip）；源件是残件（开壳、五瓣分趾、无厚度、左右不同款）→ 从体表生成壳 + 附件迁移补全；脚部 28 个截面全单环、脚尖留白 0.110 mm；角色姿态壳到素体最小 1.60 / 1.56 mm、中位 2.73 / 2.53 mm、穿入 0；附件 64 件全部有接触；门禁 `hc_equiv` HARD=0（PASS 39 / REVIEW 2） | 服装 → 袜子（类型栏 `[hanabi] 花火ソックス`） |

### Sparkle_Shoes（鞋）

| 件 | 包内路径 | 列表 ID | 关键读数 | 装机位置 |
| --- | --- | --- | --- | --- |
| 鞋 | `abdata/chara/MOD/hanabi/cloth/hanabi_shoes01.unity3d`（2 278 651 B） | 845601（cat 112 `co_shoes`） | 618 v / 900 t、单网格 1 槽、模板 `p_cf_shoes_pumps00` 的 8 骨（有权重 4 根 222 / 222 / 110 / 110，权重和 1.000）、1 材质 `m_cf_shoes_pumps00`（`_Cull = 2`，与模板一致）、主图 2048×1024 RGBA32 12 层 mip；`heel_pose` 高跟态鞋底 −0.0 mm、脚出鞋 0/1128（原版基线 48 点 / 6.5 mm）、鞋进腿脚 0/618（最深 −0.9 mm，原版基线 138 点 / 12.2 mm）、边比 1.000；`cloth_verify` PASS、`hc_equiv` HARD=0（REVIEW 5 / PASS 42） | 服装 → 鞋子 |
| 高跟预设 | `BepInEx/plugins/SwdzHighheels/config/o_shoes_huahuo01_618.json`（157 B） | 渲染器 `o_shoes_huahuo01` / 618 顶点 | `height = 0.034`、`angle = 21.2`、`toe = 0`（21.2° = 源件鞋腔自身倾角） | 覆盖到游戏根目录 |

缩略图 `abdata/chara/thumb/hanabi_shoes.unity3d`（92 086 B），列表行 `abdata/list/characustom/000_845601_hanabi_shoes.unity3d`，装法与卸载另见 `dist/Sparkle_Shoes/README.md`。**依赖 `dist/HC_Heelz/`**：鞋腔是 21.2° 斜腔，平底脚踝姿态下必须由插件把脚摆成高跟态；不装插件时鞋底 **−42.2 mm**，整只埋进地面。做法与两态判据见 [24-足部：鞋与高跟](docs/parts/24-足部-鞋与高跟.md)。

### Sparkle_Head（花火头/脸）

| 件 | 包内路径 | 列表 ID | 关键读数 | 装机位置 |
| --- | --- | --- | --- | --- |
| 头 | `abdata/chara/MOD/hanabi/hanabi_head01.unity3d`（4 756 738 B，SHA256 `6D3777C1…`） | 845050 | 源脸 3157 v + stock 后脑帽 300 v + zipper 带 + 颈孔 16→24 v = **3503 v / 5322 tri**；53 blendshape / 42 骨 / 颈环 `cf_s_Faceneck` 保留；**尺寸已归一（k=0.98，颈环钉死，正面宽 369 vs stock 368 px）**；后脑水密无洞、冠顶无鳍；颈环↔身体领口几何接缝 0.0163 mm = stock 原生；头包内材质把 `_Create_jm_main_skin_head` 指到包内源图集 `cf_t_head`；smile/close 原生；**皮肤色已对齐角色皮肤**（step2 烤入游戏皮肤 RT 色 + 整脸电平修正，同镜头对 stock 颏部残差 1）；**皮肤壳改走 `lif_main_skin_head`**（step3：slot1 → `cm_m_face_hanabi`，10 个 stock-UV 贴花槽改黑图，`_Line_power`/`_Line_color_power`=0，`_Rim_color` a=0）→ 吃光照、有鼻影与 yaw 明暗；**头会投影**（`m_CastShadows=1`，同 stock）→ 下颌在脖子上有接触阴影、头↔颈不再是一条硬边 | 捏人 → 头（`[hanabi]` 头） |
| 眼 | `.../hanabi_eye.unity3d` | 845070 | 源虹膜直出（实拍可见） | 随头 |
| 脸贴图 | `.../hanabi_face_tx.unity3d` | 845060 | 列表行引用的脸/妆面贴图列；**默认材质下不上屏**（脸皮槽是运行时 RT，标记实测），源图集实际走头包内的 `cf_t_head` | 随头 |

验收只认桥接实拍（按 [13-桥接API](docs/preview/13-桥接API.md) §10 跑一轮）对照源同源渲染；**头颈衔接须 bald（`hide=hair` 保留身体颈）无遮挡实拍**，不得用头发/衣领遮盖缺陷。预览拼图 `dist/Sparkle_Head/preview/`。**路线定案（借鉴 KKS）+ 后脑壳缝合 + 头颈对齐 + 经验教训**见 [26C](docs/parts/26C-面部-路线定案与整头合并.md)；整头做法见 [26](docs/parts/26-头部-面部与头.md)；脸型/脸皮通道路由见 [26A](docs/parts/26A-面部-脸型的骨形通道与shape表.md) / [26B](docs/parts/26B-面部-脸皮与妆面通道.md)（通道事实参考）。

### HC_Heelz（高跟鞋插件）

| 件 | 包内路径 | 标识 | 关键读数 | 装机位置 |
| --- | --- | --- | --- | --- |
| 插件 | `dist/HC_Heelz/BepInEx/plugins/SwdzHighheels/HC_Heelz.dll`（52 224 B） | net6.0 / BepInEx 6 IL2CPP | `height` → `cf_n_height`、`angle` → `cf_j_foot_L/R`、`toe` → `cf_j_toes_L/R`；H 键 GUI、`Edit Mode` 调参、`Save Config` 存当前鞋 | 覆盖到游戏根目录 |
| 内置预设 | `.../SwdzHighheels/config/o_shoes_pumps00_2014.json`（155 B） | 渲染器 `o_shoes_pumps00` / 2014 顶点 / 列表 ID 9 | `height = 0.05`、`angle = 25`、`toe = 15`（手调起点，不是通用公式）；鞋类预设的匹配键是「渲染器名 + 顶点数」，文件名 `<渲染器名>_<顶点数>.json`。花火鞋自带的那条 `o_shoes_huahuo01_618.json`（`0.034 / 21.2 / 0`）随 `dist/Sparkle_Shoes/` 交付 | 同上 |

交付压缩包 `dist/HC_Heelz.zip`（24 966 B）用于分发。

## 红线

- **`blender/` 下任何文件不许删除、不许移动、不许覆盖**：它是所有产物的唯一源头。
- **`assets/`、`dist/` 不得被清理误删**：`dist/` 是交付物（含 `HC_Heelz.zip`），`assets/icon/sparkle_avatar_1306.png` 是各包缩略图的源图。
- 过程产物（中间包、调试图、对齐结果、门禁产物）一律不入库；源几何与摆位都能由 `blender/` + `tools/` 重新生成。

## 复验与装机

```powershell
$py = 'C:\Users\SenKini\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
$HC = 'D:\game_copy\HC'
$env:PYTHONIOENCODING = 'utf-8'

# 只做一次：从游戏目录缓存素体 + 骨架（之后所有验收复用）
& $py tools/cloth_verify.py prepare --game $HC

# 任意服装 / 饰品包：陷入 / 浮空 / 像素穿模 / 分裂 / 姿势应变
& $py tools/cloth_verify.py check --bundle "$HC\abdata\chara\MOD\hanabi\cloth\hanabi_top01.unity3d" --poses tpose,walk,twist

# 两件同时穿：衣服间互穿（--inner 指明哪一侧是里层）
& $py tools/cloth_pair.py --a dist\Sparkle_Cloth\abdata\chara\MOD\hanabi\cloth\hanabi_bot01.unity3d `
    --b dist\Sparkle_Cloth\abdata\chara\MOD\hanabi\cloth\hanabi_top01.unity3d --inner a

# 装进游戏之前的等价门禁 + 一条命令出图
& $py tools/hc_equiv.py check --bundle dist\Sparkle_Cloth\abdata\chara\MOD\hanabi\cloth\hanabi_top01.unity3d
& $py tools/hc_preview.py render --bundle dist\Sparkle_Cloth\abdata\chara\MOD\hanabi\cloth\hanabi_top01.unity3d `
    --views front,back,left,three --out out\preview\cloth

# 头发：从要交付的包读回网格与贴图再算读数 + 六视图
# 头部 / 身体 / 头骨参照先按 [25-头部：头发](docs/parts/25-头部-头发.md) §2 从游戏目录导出一次
& $py tools/hair_verify.py --abdata dist/Sparkle_Hair/abdata `
    --head out\hair\hc_face.npz --body out\hair\hc_body.npz --head-bone out\hair\hc_head_bone.json `
    --out out\verify --preview dist/Sparkle_Hair/preview

# 袜子：包结构校验
& $py tools/ab/hc_validate_bundle.py dist\Sparkle_Socks\abdata\chara\MOD\hanabi\cloth\hanabi_socks.unity3d
& $py tools/hc_equiv.py check --bundle dist\Sparkle_Socks\abdata\chara\MOD\hanabi\cloth\hanabi_socks.unity3d

# 鞋：两态（高跟态 / 不装插件的静置态）
& $py tools/heel_pose.py --bundle dist\Sparkle_Shoes\abdata\chara\MOD\hanabi\cloth\hanabi_shoes01.unity3d `
    --height 0.034 --angle 21.2 --toe 0 --out out\heel\pack\pose_dist --mode game
& $py tools/heel_pose.py --bundle dist\Sparkle_Shoes\abdata\chara\MOD\hanabi\cloth\hanabi_shoes01.unity3d `
    --height 0 --angle 0 --toe 0 --out out\heel\pack\pose_flat --mode game
& $py tools/cloth_verify.py check --bundle dist\Sparkle_Shoes\abdata\chara\MOD\hanabi\cloth\hanabi_shoes01.unity3d --poses tpose
& $py tools/hc_equiv.py check --bundle dist\Sparkle_Shoes\abdata\chara\MOD\hanabi\cloth\hanabi_shoes01.unity3d

# 饰品身份门禁：CAB / AB 名全套唯一 + 顶点流布局
& $py tools/acc_check_set.py --dir dist\Sparkle_Cloth\abdata --glob 'chara/MOD/hanabi/acc/*.unity3d'
```

- 头/脸**不在 `hc_preview`（离线预览器）里**：出图与判据走 `artifacts/HCHeadBridge/`（桥接 API：零点击进 maker、按 `part`×`dir` 取景、测毕杀进程），命令接口见 [13-桥接API](docs/preview/13-桥接API.md)，视觉一致口径见 [26-头部：面部与头](docs/parts/26-头部-面部与头.md)；`hc_preview` 的 `head` 只是发饰/服装取景的参照站点。
- 桥接 API 默认**不生效**：游戏带 `-hcbridge` 启动（或放 `enable.flag`）才进 maker；普通启动与没装插件一致。

- 判据、阈值、误报与门禁顺序：[06-验证与门禁](docs/common/06-验证与门禁.md)；拟合与整形算子：[03-拟合与整形算子](docs/common/03-拟合与整形算子.md)。
- 门禁三档：`HARD`（一定错）/ `REVIEW`（要人看）/ `PASS`，`hc_equiv.py` 退出码 0 / 1 / 2。
- 袜子的贴图连续性只能用 `tools/tex_render.py`（逐三角形内插 UV + 双线性采样的逐像素渲染）判，完整命令见 [23-腿部：袜子](docs/parts/23-腿部-袜子.md) §5。
- 各类包的检验入口与完整命令链：见各部位篇 §5（[21](docs/parts/21-服装-上衣与下装.md)、[22](docs/parts/22-手部-手套与袖口.md)、[23](docs/parts/23-腿部-袜子.md)、[24](docs/parts/24-足部-鞋与高跟.md)、[25](docs/parts/25-头部-头发.md)、[26](docs/parts/26-头部-面部与头.md)、[27](docs/parts/27-挂点-饰品与配饰.md)、[28](docs/parts/28-运行时-骨骼补偿插件.md)）。

## 高跟鞋插件

`dist/HC_Heelz/` 是 HC 的高跟鞋插件：穿带跟的鞋时按预设抬高 `cf_n_height`、旋转 `cf_j_foot_L/R` 与 `cf_j_toes_L/R`，换鞋 / 脱鞋后恢复原版。

```powershell
# 安装：把 dist/HC_Heelz/BepInEx 覆盖到游戏根目录
Copy-Item 'dist\HC_Heelz\BepInEx' 'D:\game_copy\HC\' -Recurse -Force

# 构建
New-Item -ItemType Directory -Force tools\temp, tools\dotnet-home, tools\nuget | Out-Null
$env:TMP="$PWD\tools\temp"; $env:TEMP="$PWD\tools\temp"
$env:DOTNET_CLI_HOME="$PWD\tools\dotnet-home"; $env:NUGET_PACKAGES="$PWD\tools\nuget"
& tools\dotnet-sdk\dotnet.exe build src\HC_Heelz\HC_Heelz.csproj -c Release
```

- 用法：游戏内按 `H` 开窗口 → 打开 `Edit Mode` → 调 `Height` / `Ankle` / `Toe` → `Save Config` → 关 `Edit Mode`；预设写到 `BepInEx/plugins/SwdzHighheels/config/<渲染器名>_<顶点数>.json`（字段 `id` / `shoeName` / `matchName` / `vertCount` / `height` / `angle` / `toe`），换角色 / 重进游戏仍生效。
- 内置预设 `o_shoes_pumps00_2014.json` 对应原版「簡約浅口鞋」（列表 ID 9、2014 顶点），`0.05 m / 25° / 15°`；随鞋交付的 `o_shoes_huahuo01_618.json`（`0.034 / 21.2 / 0`）在 `dist/Sparkle_Shoes/` 下。
- 应用时机必须在动画 / IK 之后（`Human.LateUpdate` postfix + `Camera.onPreCull` 兜底）；三个时序问题、实机检查项与限制见 [28-运行时：骨骼补偿插件](docs/parts/28-运行时-骨骼补偿插件.md)。

## 文档

`docs/` 只写**一般性**的制作流程与经验（不提具体成品件、不带成品 ID）；成品件自己的读数、列表 ID 与装机清单在本文件上文与 `dist/*/README.md`。索引与阅读路径见 **[docs/README.md](docs/README.md)**。

### 通用方法 `docs/common/`

| 篇 | 内容 |
| --- | --- |
| [01 环境与工具链](docs/common/01-环境与工具链.md) | 环境清单与自检 + `tools/` 按线分组的地图 + 常用命令 |
| [02 路线判定与基线对齐](docs/common/02-路线判定与基线对齐.md) | 三条 mod 路线的判定证据；形变之前用一次相似变换定 `s / A / t` 并冻结基线 |
| [03 拟合与整形算子](docs/common/03-拟合与整形算子.md) | 对齐之后按件分治整形：算子选型、四类注定取舍、可复跑命令链 |
| [04 贴皮与残件补全通则](docs/common/04-贴皮与残件补全通则.md) | 贴皮件与残件补全的 14 条规则 + 装配约定 + 验收口径 + 反模式 |
| [05 浮空件与边缘贴合](docs/common/05-浮空件与边缘贴合.md) | 有意悬空曲面件的边缘判据、五种修法的代价排序、证明"改动真的进了构建" |
| [06 验证与门禁](docs/common/06-验证与门禁.md) | 五类缺陷怎么量、阈值、误报 / 漏检、交付前门禁、离线等价门禁 |
| [07 排障方法](docs/common/07-排障方法.md) | 改二进制资源包的通用排障：三层判据、十条通则、现象速查、反模式 |
| [08 通用规律与反模式](docs/common/08-通用规律与反模式.md) | 跨界规律：路线、原版基线、两态验收、形变与空间纪律、身份链、参数化 |

### 判定与出图 `docs/preview/`

| 篇 | 内容 |
| --- | --- |
| [11 预览体系](docs/preview/11-预览体系.md) | 离线预览器与桥接 API 的分工、四条共用契约、该用哪边 |
| [12 离线预览器](docs/preview/12-离线预览器.md) | `hc_preview.py render/check` 的输入三态、五模式口径、取景、判决与局限 |
| [13 桥接 API](docs/preview/13-桥接API.md) | 启动门控、`cmd.json` 全键表、`part`×`dir` 机位、可见性与 NSFW、表情 / 姿势 / 诊断 |

### 各部位 / 类型 `docs/parts/`

每篇结构固定：**这一类的边界 → 制作流程（每步带命令与验收信号）→ 判据与阈值 → 经验总结（规则 / 坑表 / 反模式 / 已知限制）→ 复跑命令链**。

| 篇 | 部位·类型 | 覆盖内容 |
| --- | --- | --- |
| [21 服装：上衣与下装](docs/parts/21-服装-上衣与下装.md) | `co_top` / `co_bot` | 模板选型评分、39 列与 5 个 AB 列、五槽位、网格 / 贴图规格、列表与缩略图、坑表 |
| [22 手部：手套与袖口](docs/parts/22-手部-手套与袖口.md) | `co_gloves` | 源件切片、末端件尺度、三节指骨模板、体表生成壳、UV1、左右不同款、打包与坑表 |
| [23 腿部：袜子](docs/parts/23-腿部-袜子.md) | `co_socks`（类目 111，服装族 39 列） | 残件补成闭合壳、脚部圆头、袜口对正、附件三类分治、单网格打包、列表两处必改 |
| [24 足部：鞋与高跟](docs/parts/24-足部-鞋与高跟.md) | `co_shoes` | 25 列与 8 骨模板、反旋落静置版、高跟两态判据、插件依赖、坑表与限制 |
| [25 头部：头发](docs/parts/25-头部-头发.md) | `bo_hair_f` / `bo_hair_b` | 薄片开口壳 + cloth 直通材质：姿势预处理、定标、摆位读数、模板硬条件、裁包与列表 |
| [26 头部：面部与头](docs/parts/26-头部-面部与头.md) | 捏人「头」 | 源网格重切颈与拆雷、表情通道、颈与衣领衔接、贴图 / 外貌；验收只认桥接实拍 |
| [26A 面部：脸型的骨形通道与 shape 表](docs/parts/26A-面部-脸型的骨形通道与shape表.md) | 捏人「头」/ `bo_head` | **脸型=骨形**：`bo_head` 第 7 列 + shape 表格式与语义、改表即改脸（实拍）、通道稀疏 / 同通道抢占 / 逐件表只在建角色时绑定，以及因此的正确交付形态（默认头 + 贴图 + 预设参数） |
| [26B 面部：脸皮与妆面通道](docs/parts/26B-面部-脸皮与妆面通道.md) | 捏人「头」/ `bo_head` 第 10–14 列 | **脸皮=材质槽 `_Create_jm_main_skin_head`**：默认材质里是运行时 RT、头件贴图列不上屏（标记实测），要上屏必须头件自带材质；图集与网格成对；径向扇图集的传送管线与实测缺陷 |
| [27 挂点：饰品与配饰](docs/parts/27-挂点-饰品与配饰.md) | `ao_*` 15 列 | 路线判定（挂件 / 贴皮）、配件解剖五问、三段配准、挂点空间与手性、贴图直通、身份五层、借骨蒙皮 |
| [28 运行时：骨骼补偿插件](docs/parts/28-运行时-骨骼补偿插件.md) | BepInEx 插件 | 参数与骨骼语义、应用时机、按件识别与持久化、三处时序修复、构建与实机检查项 |

### 外部调研 `docs/research/`

| 篇 | 内容 |
| --- | --- |
| [鞋类与高跟适配-调研](docs/research/鞋类与高跟适配-调研.md) | KK / KKS / HC 鞋类 mod 与高跟插件的公开资料、参数与骨骼对照、已知坑表、模板选型（带出处） |
