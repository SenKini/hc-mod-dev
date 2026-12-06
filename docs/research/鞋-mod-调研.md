结论：KK/KKS 的鞋是「软 mod（zipmod）+ 列表 cat 112 `co_shoes` + 插件按鞋名读角度」三件套，高跟不是改鞋而是运行时把脚踝/脚趾转到鞋里已经烘焙好的角度；HC 没有 Sideloader，鞋只能是「克隆原版包 + 换网格 + 补行」的 hardmod，高跟由 Swdz HighHeels 用同一套「height/ankle/toe」参数补偿，鞋的几何按倾斜脚做、没有公开的高度→角度预设表。

# T01 调研：KK/KKS/HC 鞋类 mod 与高跟适配

证据等级：**直读**＝读到源码/文件原文；**实测**＝在本机 HC 数据或工作区源码上跑工具得到；**摘要**＝只读到搜索引擎摘要或页面首屏，未读到全文。

## 1. 结论表

| # | 问题 | 结论 | 等级 | 来源 |
|---|---|---|---|---|
| 1.1 | KK/KKS 鞋的类别与槽位 | 列表类别 `co_shoes`（cat 112）；角色有两个鞋槽，由 `ChaFileStatus.shoesType` 在 `ClothesKind.shoes_inner` / `shoes_outer` 之间选一个，并各自带 `clothesState`（脱/穿） | 直读 | [Stiletto HeelInfo.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/HeelInfo.cs) |
| 1.2 | HC 鞋的槽位 | 单槽：`coorde.Now.Clothes.parts[7]`，空则回退 `parts[8]`；没有 KK 的 inner/outer 切换 | 实测 | 工作区 `src/HC_Heelz/HeelzPlugin.cs:328`；列表另有 `ShoesType` 列（见 1.6） |
| 1.3 | 鞋蒙皮绑哪几根骨（HC 实测） | 原版鞋的 SkinnedMeshRenderer 只有 **8 根骨**：`cf_j_foot_L/R`、`cf_j_toes_L/R`、`cf_s_leg02_L/R`、`cf_s_leg03_L/R`（同一双鞋的骨表左右各一套，不含全身 103 骨） | 实测 | 本机 `D:\game_copy\HC\abdata\chara\co_shoes_00.unity3d`（`o_shoes_pumps00`、`o_shoes_01`） |
| 1.4 | KK 侧鞋绑哪几根骨 | 鞋的 `SkinnedMeshRenderer.bones` 里出现 `cf_j_foot_L` / `cf_j_foot_R` 是插件的判定依据（Stiletto 的鞋形变按这两个名字命中 bindpose 才修改） | 直读 | [Stiletto HeelInfo.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/HeelInfo.cs) |
| 1.5 | 权重是否 100% 单骨 | 公开资料没有成文规定；插件侧的假设是「鞋体刚性地跟着脚骨走」（只改 `cf_j_foot_*` 的 bindpose 就能整体挪鞋）。同代引擎的公开教程则要求「把鞋绑到对应脚骨、删掉镜像侧的权重」。HC 原版鞋的真实权重分布需 T03 用 mesh 解码实测，本报告不下结论 | 摘要 | [Stiletto HeelInfo.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/HeelInfo.cs)；[COM3D2 教程 第5课](https://90135.gitbook.io/com3d2_simple_mod_guide_chinese/jiao-cheng/90135/90135-de-com3d2-jian-ming-mod-jiao-cheng/di-5-ke-zuo-yi-shuang-highhell-cha-jian-gao-gen-xie) |
| 1.6 | HC 列表行（`co_shoes`）要改哪几列 | 25 列。实测 id 1/2/9/12：`31 MainAB`、`32 MainData`、`33 Manifest`、`34 主贴图名`、`37 主贴图 AB`（贴图同包时为 `0`）、`5 ColorMaskAB`、`6 ColorMaskTex`、`67 缩略图 AB`、`68 缩略图 sprite 名`（=prefab 名）、`129 ShoesType`、`42 显示名`、`109 Image`、`110 Attribute`、`111 Detail` | 实测 | 本机列表包 `abdata/list/characustom/000_00.unity3d` 等；列名映射见 `tools/hcr/lists.py` |
| 1.7 | 缩略图要求 | 缩略图是独立的 thumb AB 里的 sprite，行里第 67/68 列指向它；`68` 必须与主 prefab 同名（实测 `p_cf_shoes_pumps00` 两处一致）。社区已知坑：两件物品用同一个缩略图底包会因 `m_PreloadTable` 完全相同而被引擎拒载第二件 | 实测 | 本机行数据；[03-服装制作流程](../03-服装制作流程.md) §5 |
| 2.1 | KK 高跟插件改哪几根骨 | Stiletto：`cf_j_foot_L/R`（ankle）、`cf_j_toes_L/R`（toes）、`cf_j_leg03_L/R`（leg）；整体高度是抬身体根对象 `objBodyBone.transform.parent` 的 `localPosition`（不动 `cf_n_height`）；高级面板还能改 `cf_j_waist02`、`cf_j_thigh00_*`、`cf_j_leg01_*` 做姿势补偿 | 直读 | [Stiletto HeelInfoAnimation.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/HeelInfoAnimation.cs) |
| 2.2 | HC 高跟插件改哪几根骨 | Swdz HighHeels：`cf_n_height`（`localPosition.y = height`）、`cf_j_foot_L/R`（`Rotate(Vector3.right, angle)`）、`cf_j_toes_L/R`（`localRotation = Euler(toe,0,0)`）；姿势补偿另动 hips/thigh/knee | 直读 | [SWDZ_HighHeels/HeelsController.cs](https://github.com/a1415102876-alt/SWDZ_HighHeels/blob/master/HeelsController.cs) |
| 2.3 | 改多少（公开的现成数值） | Stiletto 测试夹具「Chunky Maryjanes」＝ `angleAnkle=32 / angleLeg=8 / height=0.07`，无 toes；Swdz 内置预设＝ 0.05 m / 25° / 15°；KK 社区给的量级是同一条（手调、按鞋型存文件） | 直读 | [Chunky Maryjanes.txt](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Test/Resources/Heels/Chunky%20Maryjanes.txt)；[HC-HF_Patch 内置预设说明](../11-高跟鞋插件.md) |
| 2.4 | 鞋的几何做在平底脚还是倾斜脚上 | **倾斜脚**。作者在建模时把脚摆成穿高跟的姿态、让鞋跟底面与地面平行；导出后鞋相对平底骨架已经带了这个角度，游戏里再用插件把脚踝转到同一角度，鞋才「穿对」。插件文档原文把这件事说成「角度用度、应当与你 CAD 里设的一致」 | 摘要 + 直读 | [Stiletto README「For mod makers」](https://github.com/IllusionMods/Stiletto)；[anse_mm 的做法说明](https://x.com/anse_mm/status/1724711334527599051)（同一串的 [1724711336557568418](https://x.com/anse_mm/status/1724711336557568418)：「以在游戏内弯曲脚踝为前提来制作」） |
| 2.5 | 「先转鞋、再由插件转回来」是否有公开做法/反例 | 有同类做法：Stiletto 的 **Shoe Warp** 对 `cf_j_foot_*` 的 bindpose 先乘 `Euler(-AnkleAngle-LegAngle)`、再乘 `Euler(AnkleAngle+LegAngle+shoeAngle)`，净效果＝把鞋相对脚再多转 `shoeAngle`，专门用来救「作者角度烘得不准」的 mod。反例也在文档里：没配过的鞋进游戏是「全放平」的、整只不对；`whole foot` 拉到极端会出「不自然的脚跟角」 | 直读 | [Stiletto HeelInfo.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/HeelInfo.cs)；[Stiletto README](https://github.com/IllusionMods/Stiletto) |
| 3.1 | 公开的跟高→height/angle/toe 预设表 | **没有**。三个实现都把手调常量写进每双鞋的配置文件，没有任何插件做「跟高→角度」推导 | 直读 | [Stiletto CustomHeel.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/Models/CustomHeel.cs)（字段只有 `angleAnkle/angleToes/angleLeg/height`）；[SWDZ README](https://github.com/a1415102876-alt/SWDZ_HighHeels) |
| 3.2 | 换算关系 | 几何上 `跟高 h ≈ L_foot · sin(θ)`（绕踝/前掌转，L 取踝到鞋跟落点或脚长）。用它把「跟高」换算成角度可用：23 cm 脚 50/70/100/130/150 mm ⇒ 12.6°/17.7°/25.8°/34.4°/40.7°。现实经验值是 5 cm ≈ 20°（≈4°/cm），与上式同量级 | 摘要 + 推导 | [5cm≈20° 的说法](https://ajmea.org/highheels/)；[COM3D2 教程用 22.5·sin42°≈150 mm 的换算](https://90135.gitbook.io/com3d2_simple_mod_guide_chinese/jiao-cheng/90135/90135-de-com3d2-jian-ming-mod-jiao-cheng/di-5-ke-zuo-yi-shuang-highhell-cha-jian-gao-gen-xie) |
| 3.3 | 插件里的 `height` 是不是鞋跟高 | 不是。它是根骨抬升量，作用是让抬高后的脚尖重新落地，量级≈「踝到前掌」距离 × sinθ，所以 25°/0.05 m 与 32°/0.07 m 自洽；另有 knee bend 修正会再分走一半高度 | 直读 + 推导 | [Stiletto HeelInfoAnimation.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/HeelInfoAnimation.cs) |
| 4.1 | HC 除 Swdz 外还有没有第三方高跟插件 | **没找到**。HC 生态里唯一的现成实现就是 Swdz（Sawadz）HighHeels，同一份 dll 通吃 HoneyCome / DigitalCraft / Aicomi；HC-HF_Patch 直接内置 | 直读 | [HC-HF_Patch 插件清单](https://github.com/ManlyMarco/HC-HF_Patch/blob/main/Plugin%20Readme.md)；[SWDZ_HighHeels README](https://github.com/a1415102876-alt/SWDZ_HighHeels)；[日站记事（v1.03 自动着脱、可单装、三作通用）](https://yuki-portal.com/uploader/honeycome/%e3%81%9d%e3%81%ae%e4%bb%96-2/114762/) |
| 4.2 | HC 生态里鞋类怎么发 | 两条：**hardmod**（`abdata/chara/...` + 列表行，HF Patch 的 Hardmod pack 就是这么发的）与 **STP softmod**（SardineTail）。没有 Sideloader/zipmod，也没有 ExtensibleSaveFormat。同作者同一件的 hard 版与 STP 版不能共存（cab 值冲突，最坏起不来） | 直读 + 摘要 | [HC-HF_Patch 清单（Hardmod pack / SardineTail / Fishbone / VarietyOfScales）](https://github.com/ManlyMarco/HC-HF_Patch/blob/main/Plugin%20Readme.md)；[日站记事（hard/STP 共存与 cab 冲突）](https://yuki-portal.com/uploader/honeycome/%e3%81%9d%e3%81%ae%e4%bb%96-2/114762/) |
| 4.3 | HC 实机上的鞋分布（实测） | 本机 `co_shoes` 共 25+ 行：原版 1–23（`co_shoes_00/002/005/010/011/012/015/01...`），其余是第三方 hardmod 鞋（gkms、SPY×FAMILY、LLLL、shinycolors、cinderella、TekitoMOD…），全部落在 `abdata/chara/MOD/**` 下 | 实测 | `tools/hc_inventory.py co_shoes` 输出 |
| 4.4 | HC 与 KK/KKS 的差异点 | ① 分发：zipmod+Stiletto 配置 vs hardmod（或 STP）；② 槽：inner/outer 双槽+`shoesType` vs 单槽 `parts[7]`；③ 鞋骨表：KK 走 `cf_j_foot/toes` 的小骨表，HC 原版实测 8 骨并带 `cf_s_leg02/03`；④ 插件识别鞋：KK 用列表名 txt（Stiletto）/Sideloader GUID+ID（Heelz），HC 用「显示名+顶点数」JSON；⑤ 材质：HC 原版鞋 1 个材质/1 张贴图 + 色罩（`_t` + `_mc`），无需 KK 的 mask 列 | 直读 + 实测 | 同 1.1/1.3/1.6、[Stiletto HeelInfo.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/HeelInfo.cs)、[IL_Heelz XMLLoader.cs](https://github.com/hooh-hooah/IL_Heelz/blob/master/IL_Heelz/XMLLoader.cs) |
| 4.5 | HC 鞋 mod 为什么少 | ① ILLGAMES 的规约限制改版；② 脚本后端与 KKS 不同、mod 制作门槛更高。所以 HC 侧鞋类供给远小于 KK，社区更依赖 HF Patch 的 hardmod pack | 摘要 | [nukige.net 评测](https://nukige.net/honeycome-review-old) |
| 5.1 | 已公开的主要坑 | 见 §5 坑表：浮空、脚趾/脚跟穿出、鞋口开裂、鞋底不接地、换体型不合脚、多 renderer 只改一只、增量旋转漂移、ID 解析失败、CAB 冲突 | 直读 + 实测 | 见 §5 每行来源 |
| 6.1 | HC 原版哪几双适合当模板（公开推荐） | **无公开推荐**。可用的是可核对的候选清单（§6）与判定方法：`hc_inventory.py co_shoes` 枚举 → `probe_cloth_bones.py` / `probe_cloth_mat.py` 量槽数/骨数/材质数 | 实测 | `tools/hc_inventory.py`、`tools/probe_cloth_bones.py` |

标注「实测」的行没有公开 URL：证据是本机 HC 数据（`D:\game_copy\HC\...`）与工作区源码（路径列在来源列），不是网上资料；其余行都带可点击 URL。

## 2. KK/KKS 做鞋的标准流程

### 2.1 模板包怎么选

KK/KKS 的鞋是 **zipmod 软 mod**：一个 AB 里放 prefab（`p_cf_shoes_*` / `cf_o_shoes_*`），配一行 `co_shoes[<id>]` 列表与一张缩略图。公开教程没有「鞋专属」一篇，走的是通用服装流程——复制一个原版包当模板、改身份（CAB/AB 名）、换网格与贴图、补列表行与缩略图；这是 Illusion 系「仿制」的标准做法，coshane 的「既存衣装の複製」一篇就是这条链的公开版本（[note.com/coshane](https://note.com/coshane/n/n10ed4834ff91)，摘要级）。HC 侧同一个流程在 [03-服装制作流程](../03-服装制作流程.md) 有完整命令链，鞋只差类别与列数。

选模板的判据（KK 与 HC 通用）：单槽（1 个 SMR、1 个材质）优先、骨表只含脚部那几根、贴图数量少。HC 原版候选见 §6。

### 2.2 网格槽

HC 实测：每双原版鞋 1 个 `SkinnedMeshRenderer` + 1 个材质（`m_cf_shoes_pumps00` 等），顶点 1.8k–5.8k。KK 的实现同样按 `objClothes[shoes]` 下的所有 `SkinnedMeshRenderer` 遍历（Stiletto 的 warp 就是逐 renderer 做的），说明「一双鞋 = 若干 SMR」是两代共同结构；HC 原版恰好是 1 个。

### 2.3 蒙皮绑哪几根骨

- HC 实测 8 根：`cf_j_foot_L/R`、`cf_j_toes_L/R`、`cf_s_leg02_L/R`、`cf_s_leg03_L/R`。前四根是脚踝/脚趾；`cf_s_leg02/03` 是小腿的「s」骨，给高筒靴的筒部留的绑定位（平底鞋也带着，权重为 0 即可）。
- KK 侧能确证的是 `cf_j_foot_L/R` 必须存在：Stiletto 的鞋形变只在 `bones[i].name == "cf_j_foot_L" / "cf_j_foot_R"` 时改 bindpose（[HeelInfo.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/HeelInfo.cs)）。脚趾骨 `cf_j_toes_*` 是插件转脚趾的目标，鞋头的可动部分也应绑它。

**结论**：鞋不要套全身 103 骨表，只留脚部骨（HC 原版就是 8 根）；靴子把筒部权重给 `cf_s_leg02/03`（HC）或对应小腿骨（KK）。

### 2.4 权重是否 100% 单骨

没有公开成文规范。可确证的是插件的行为模型：Stiletto 只改 `cf_j_foot_*` 的 bindpose 就能让整只鞋跟着脚走 —— 这只有在鞋体权重基本是「足骨 1.0」时成立；若权重在踝/腿之间渐变，旋转后鞋面会被拉变形。同代引擎的公开教程给的是同一套做法：把鞋绑到对应脚骨、把镜像出来的另一侧权重删掉（[COM3D2 第5课](https://90135.gitbook.io/com3d2_simple_mod_guide_chinese/jiao-cheng/90135/90135-de-com3d2-jian-ming-mod-jiao-cheng/di-5-ke-zuo-yi-shuang-highhell-cha-jian-gao-gen-xie)，摘要级）。

工程口径建议（供 T04 用）：鞋体、鞋底、鞋跟 → `cf_j_foot_*` 100%；鞋头（若与鞋身分件）→ `cf_j_toes_*` 100%；靴筒上沿 → 小腿骨；接缝处允许 ≤2 根骨的窄过渡带。HC 原版鞋的实测权重分布留给 T03 用 mesh 解码确认。

### 2.5 UV 与贴图规格

- HC 行数据给出的是「1 张主贴图 + 1 张色罩」：`t_cf_shoes_pumps00_t` / `t_cf_shoes_pumps00_mc`，分别落在第 34 列与第 6 列，AB 列（37/5）在贴图与主包同包时填 `0`，换包时填自己的 AB 路径。实测 `p_cf_shoes_bonesandal00` 就是后者（37/5 均指向 `chara/co_shoes_002_00.unity3d`）。
- UV 布局没有公开规格（KK/KKS 也没有）：能查到的是「鞋从袜子/脚模改出来、贴图沿用皮肤/布料图集」这类做法层面的描述（[COM3D2 教程](https://90135.gitbook.io/com3d2_simple_mod_guide_chinese/jiao-cheng/90135/90135-de-com3d2-jian-ming-mod-jiao-cheng/di-5-ke-zuo-yi-shuang-highhell-cha-jian-gao-gen-xie)），具体岛位要按模板件的 UV 原样继承。本项目的可行口径是「复制模板件的 UV 岛与贴图尺寸，只重画内容」，与 [03-服装制作流程](../03-服装制作流程.md) 一致。

### 2.6 列表行

HC `co_shoes` 实测 25 列（id 1/2/9/12 全量列名与取值见 §1 表 1.6）。要改的最小集：

| 列 | 名字 | 改成什么 |
|---|---|---|
| 42 | Name | 显示名 |
| 31 | MainAB | 你的主包路径 |
| 32 | MainData | 包里的 prefab 名 |
| 33 | Manifest | 复制源的 manifest（原版是 `abdata` / `add002_00`） |
| 34 / 37 | MainTex / MainTexAB | 主贴图名；贴图在你包里就填你的 AB，否则 `0` |
| 5 / 6 | ColorMaskAB / ColorMaskTex | 色罩；同上 |
| 67 / 68 | 缩略图 AB / sprite | 缩略图包与 sprite 名，68 与 prefab 同名 |
| 129 | ShoesType | 沿用模板值（实测原版 1 与 2 都有，语义待 T03/T05 采样确认） |

`26`（id）/`27`（kind）是行键，必须与容器里的键一致；`109/110/111` 是配色与属性位，抄模板。

### 2.7 缩略图要求

单独一个 thumb AB（`chara/thumb/co_shoes_XX.unity3d`），里面一个与主 prefab 同名的 sprite；行 67/68 指向它。两件物品不要共用同一个底包，否则 `m_PreloadTable` 撞车、第二件在列表里没图标甚至整项缺失（[03-服装制作流程](../03-服装制作流程.md) §5；本项目已踩过）。

## 3. 高跟鞋怎么落地

### 3.1 三个实现的参数与骨骼对照

| 实现 | 平台 | 高度 | 踝 | 脚趾 | 腿/膝 | 存储 | 识别鞋 |
|---|---|---|---|---|---|---|---|
| Stiletto | KK/KKS | 身体根对象 `localPosition`（不是 `cf_n_height`） | `cf_j_foot_L/R` | `cf_j_toes_L/R` | `cf_j_leg03_L/R`，高级面板另有 waist/thigh/leg01 姿势补偿 | `BepInEx/config/Stiletto/Heels/<列表名>.txt`（`angleAnkle/angleToes/angleLeg/height` + shoe warp） | 列表里的鞋名 |
| Heelz（IL_Heelz） | AI/HS2 系（非 KK） | `root` 向量 | `foot01` | `toes01` | `foot02` | zipmod 内 `heel_manifest.xml`，按 Sideloader GUID + 鞋 ID 注册 | Sideloader 反解后的鞋 ID |
| Swdz HighHeels | HC / DC / Aicomi | `cf_n_height` | `cf_j_foot_L/R` | `cf_j_toes_L/R` | hips/thigh/knee 姿态预设 | `plugins/SwdzHighheels/config/<显示名>_<顶点数>.json` | 显示名 + 顶点数 |

来源：[Stiletto](https://github.com/IllusionMods/Stiletto)、[Stiletto CustomHeel.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/Models/CustomHeel.cs)、[IL_Heelz ConfigData.cs](https://github.com/hooh-hooah/IL_Heelz/blob/master/IL_Heelz/Heels/Structs/ConfigData.cs)、[IL_Heelz XMLLoader.cs](https://github.com/hooh-hooah/IL_Heelz/blob/master/IL_Heelz/XMLLoader.cs)、[SWDZ_HighHeels](https://github.com/a1415102876-alt/SWDZ_HighHeels)。

注：「HeelsSettings」不是独立插件，公开检索里只有 Stiletto 的 Heels settings 面板与 Heelz 的配置结构（见 §8 无果表）。

### 3.2 改哪几根骨、改多少

三家的共识：**只动脚踝 + 脚趾两根，加整体抬升**（Stiletto 抬身体根对象，HC/Heelz 抬 `cf_n_height`/`root`），其余都是可选姿势补偿。

- 角度是**手调的度数常量**，没有任何一家做「跟高→角度」推导；插件配置里就是 `32 / 8 / 0.07` 这种数字（Stiletto 测试夹具，[Chunky Maryjanes.txt](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Test/Resources/Heels/Chunky%20Maryjanes.txt)）。
- 施加方式：全部在动画/IK **之后**每帧覆盖。Stiletto 挂 `FullBodyBipedIK.solver.OnPostUpdate`（无 IK 时退回 `LateUpdate`），HC 侧挂 `Character.Human.LateUpdate` 的 Harmony Postfix 并补 `Camera.onPreCull`（[HeelInfo.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/HeelInfo.cs)、[11-高跟鞋插件](../11-高跟鞋插件.md)）。
- 写法差异是本项目的坑：Swdz 上游用 `_footL.Rotate(Vector3.right, angle)` **增量**旋转，同一帧被多处调用会累积漂移；工作区版本已改成「缓存本帧原始局部旋转再乘角度」（`src/HC_Heelz/HeelsController.cs`，[11-高跟鞋插件](../11-高跟鞋插件.md) §4）。

### 3.3 鞋的几何做在平底脚上还是倾斜脚上

**做在倾斜脚（脚背下压）上，并且把角度烘进鞋相对平底骨架的姿态里。**

- 公开做法：建模时把脚摆成穿跟的姿态、让鞋跟底面与地面平行，游戏内「给脚踝一个角度」就得到穿鞋的脚——原作者的原话见 [anse_mm 的说明串](https://x.com/anse_mm/status/1724711336557568418)（摘要级：「以在游戏内弯曲脚踝为前提来制作」）。
- 插件侧印证：Stiletto 文档对 mod 作者写「角度是度，应当与你 CAD 里设的一致」（[README](https://github.com/IllusionMods/Stiletto)）；也就是说鞋作者在 CAD 里转了多少，配置里就写多少，运行时把脚踝转到同一角度。
- 后果（也是判据）：一双按倾斜脚做的鞋，不配角度进游戏时脚是平的、鞋是斜的，看起来「鞋被压平/脚顶穿鞋面」；配错角度则整只偏。Stiletto 文档直接承认这种鞋「不进设置就是全平的」。

### 3.4 有没有「先转鞋、再由插件转回来」的公开做法/反例

- **有同类机制**：Stiletto 的 Shoe Warp。它把 `cf_j_foot_*` 的 bindpose 先乘 `Euler(-AnkleAngle-LegAngle)`（撤掉身体的踝/腿角）、再乘 `Euler(AnkleAngle+LegAngle+shoeAngle)`（加上鞋自己的角），净效果是**鞋相对脚多转 `shoeAngle`**，用来救「作者烘的角度不准」或鞋跟形状需要微调的 mod（[HeelInfo.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/HeelInfo.cs)）。这等价于「鞋先预转 −θ、插件再加回 θ+Δ」。
- **反例**：① 没有配置的鞋在插件面板里是全 0，表现为整只鞋被放平——Stiletto README 说这在一些 mod 鞋上「你应该已经见过」；② `whole foot` 与 `ankle` 同时拉到极端会出现不自然的脚跟角；③ 源件本身是「踮脚姿势」的服装/鞋，直接沿用其脚背角会与平底骨架对不上——本项目做袜子时就踩过，结论是「壳要从游戏体表长、不要沿用源的脚背角」（[10-袜子](../10-袜子.md) §3、§10）。
- **对本项目的直接含义**：若源鞋是「按倾斜脚做、烘了 θ」的，那么把鞋绕踝反转 −θ 后，静态（平底）姿态就可以容纳平底脚；游戏里再用插件转回 +θ。这正是 T04 的「绕关节取逆」路线，且回转误差只来自接缝处权重混合。

## 4. 高度 → 角度：有没有公开经验值/预设表

**没有公开的预设表**（KK/KKS/HC 都没有；插件作者把这件事留给每双鞋手调）。能拿到的是三个数据点 + 一条可复算的几何关系。

| 来源 | height | angle | toe | leg | 备注 |
|---|---|---|---|---|---|
| Stiletto 测试夹具「Chunky Maryjanes」 | 0.07 m | 32° | — | 8° | 真实仓库内的配置样例 |
| Swdz HighHeels 内置预设 | 0.05 m | 25° | 15° | — | HC 现成插件的默认（工作区内置预设，见 [11-高跟鞋插件](../11-高跟鞋插件.md) §3） |
| COM3D2 教程（同代引擎） | 150 mm 跟 | 42° | — | — | 22.5 cm 脚，`22.5·sin42°≈15.05` |

几何关系（推导，供 T04/T05 当起点，不是公开公式）：

- 鞋跟高与脚背角：`h ≈ L_foot · sinθ`，`θ = asin(h / L_foot)`。以脚长 23 cm 算：50 mm→12.6°、70 mm→17.7°、100 mm→25.8°、130 mm→34.4°、150 mm→40.7°。与「5 cm≈20°」（[ajmea.org](https://ajmea.org/highheels/)，摘要级）同量级。
- 插件里的 `height` 不等于跟高：它是根骨抬升，量级≈「踝→前掌」距离 × sinθ，所以 25°/0.05 与 32°/0.07 自洽（0.15·sin25°=0.063、0.15·sin32°=0.079）；配 knee bend 时高度还会被分走一半（[HeelInfoAnimation.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/HeelInfoAnimation.cs)）。
- `toe` 与 `ankle` 的分工：ankle 决定鞋整体俯仰（跟抬起多少），toe 决定鞋头弯折（脚趾在鞋腔里的位置）。细高跟 `toe` 常给 0–15°，厚底/坡跟要把 platform 高度先扣掉再算等效角。

鞋型差异：尖头细跟（stiletto）踝角最大、脚趾角小；厚底/坡跟（platform/wedge）等效踝角要扣掉 platform 厚度，`height` 近似为 0；靴子还要一段小腿补偿（否则筒口会顶小腿）。

## 5. 已知坑表

| # | 现象 | 成因 | 社区修法 / 本项目口径 | 来源 |
|---|---|---|---|---|
| 1 | 鞋浮空 / 站不到地 | 没配 `height`，或跟高与 `height` 不匹配 | 用插件的高度读数（头高差）反推；HC 侧看 `Height` 从 1.505→1.555 的 0.05 差 | [11-高跟鞋插件](../11-高跟鞋插件.md) §8 |
| 2 | 脚趾顶穿鞋头 | `toe` 不足，或鞋头容积按更小的脚做 | 加 `toe`；建模时鞋头留 3–5 mm 余量 | [Stiletto README](https://github.com/IllusionMods/Stiletto)（toes rotation 独立可调） |
| 3 | 脚跟/脚背穿出鞋口、鞋口开裂 | `ankle` 过大 + 鞋口一圈权重在踝/腿之间渐变，旋转后被拉开 | 降 `angle`；鞋口权重归一到 `cf_j_foot_*`；必要时用 Shoe Warp 微调而不是继续加角度 | [Stiletto HeelInfo.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/HeelInfo.cs) |
| 4 | 鞋底不接地（悬空或陷地） | `height` 与鞋底最低点不匹配；厚底鞋按细跟公式配 | 以「鞋底最低点落地」为准则调 `height`，不要照抄别的鞋 | [11-高跟鞋插件](../11-高跟鞋插件.md) |
| 5 | 换体型后不合脚 | 鞋按固定脚长建模，身高/脚长滑条改了之后脚变大变小；插件只改旋转不改尺度 | 无解，只能按目标体型做；或在插件侧用 scale（Stiletto 有 shoeScale，HC 没有） | [Stiletto CustomHeel.cs](https://github.com/IllusionMods/Stiletto/blob/master/Stiletto.Core/Models/CustomHeel.cs) |
| 6 | 只有一只鞋（或一只鞋的一半）跟着动 | 一双鞋由多个 SMR 组成，形变/位移只作用到第一个 renderer | Stiletto 曾有此 bug 并修复（PR #21→#23）；自研时逐 renderer 遍历 | [issue #21](https://github.com/IllusionMods/Stiletto/issues/21) / [PR #23](https://github.com/IllusionMods/Stiletto/pull/23) |
| 7 | 角度越穿越歪、每帧漂移 | 用增量 `Rotate()` 反复叠加 | 改为「缓存基准局部旋转 × 角度」重放；HC 工作区版本已修 | [SWDZ HeelsController.cs](https://github.com/a1415102876-alt/SWDZ_HighHeels/blob/master/HeelsController.cs)、[11-高跟鞋插件](../11-高跟鞋插件.md) §4 |
| 8 | 插件装了、GUI 正常、脚不动 | 骨骼查找过早且失败后不再重试；写入早于游戏 `LateUpdate` | 找到全部目标骨才置 initialized；Harmony Postfix + `onPreCull` | [11-高跟鞋插件](../11-高跟鞋插件.md) §6 |
| 9 | KK：鞋的跟高配置不生效 | Heelz 只接受 Sideloader 能反解出的鞋 ID；ID 冲突直接放弃注册 | 确认 zipmod GUID+ID 可解析；冲突时改 ID | [IL_Heelz XMLLoader.cs](https://github.com/hooh-hooah/IL_Heelz/blob/master/IL_Heelz/XMLLoader.cs) |
| 10 | HC：装了两双鞋，只有一双出现/图标缺失 | 列表包或缩略图包共用 CAB/AB 名，引擎判为同族变体拒载 | 每个包独立 CAB/AB 名，缩略图底包每件不同 | [03-服装制作流程](../03-服装制作流程.md)；[日站记事（cab 冲突）](https://yuki-portal.com/uploader/honeycome/%e3%81%9d%e3%81%ae%e4%bb%96-2/114762/) |

## 6. 模板选型（HC 原版鞋）

**公开推荐：无**（检索不到任何「哪双原版鞋适合当模板」的讨论）。可核对的是候选清单与量法。

候选（`tools/hc_inventory.py co_shoes` 实测，原版部分）：

| id | 显示名 | prefab | 主包 | 备注 |
|---|---|---|---|---|
| 1 | カジュアルスニーカー | `p_cf_shoes_casual_00` | `co_shoes_00` | 平底、结构简单，兜底 |
| 2 | ローファー | `p_cf_shoes_loafer_00` | `co_shoes_00` | 平底浅口 |
| 4 | コンシェルジュブーツ | `p_cf_shoes_fincent00` | `co_shoes_000_02` | 靴，含筒部 |
| 9 | シンプルパンプス | `p_cf_shoes_pumps00` | `co_shoes_00` | **2014 v、1 SMR、1 材质、8 骨**；已有高跟预设，最贴近「高跟泵把」目标 |
| 12 | ボーンサンダル | `p_cf_shoes_bonesandal00` | `co_shoes_002_00` | 贴图/色罩在主包内（行 37/5 非 0），可看「自带贴图」写法 |
| 13 | リーパーシューズ | `p_cf_shoes_reaper00` | `co_shoes_01` | 靴型 |
| 16 | ポップシューズ | `p_cf_shoes_tundere00` | `co_shoes_010_00` | 单材质 |
| 20 | レースアップブーツ | `p_cf_shoes_boots1` | `co_shoes_010_00` | 高筒，筒部权重样板 |

量法（T03 可直接复用）：

```powershell
$py = 'C:\Users\SenKini\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
& $py tools/hc_inventory.py co_shoes
& $py tools/probe_cloth_bones.py 'D:\game_copy\HC\abdata\chara\co_shoes_00.unity3d'
& $py tools/probe_cloth_mat.py  'D:\game_copy\HC\abdata\chara\co_shoes_00.unity3d' m_cf_shoes_pumps00
```

判定：1 SMR / 1 材质 / 8 骨 / 无裙骨 / 顶点 2k 上下 的最省事；`o_shoes_pumps00`（id 9）是唯一已有高跟预设的件，做「高跟鞋」时它以现成验收口径直接可用（[11-高跟鞋插件](../11-高跟鞋插件.md) §1）。

## 7. 对本项目的 5 条可执行建议

1. **模板定 `p_cf_shoes_pumps00`（id 9，2014 v / 1 SMR / 1 材质 / 8 骨），靴类另备 `p_cf_shoes_boots1`（id 20）当筒部权重样板。** 前者已有 0.05/25/15 的现成高跟预设与实机验收记录，能把「鞋型是否合脚」和「插件是否生效」两件事分开验。
2. **鞋体权重按「脚骨 1.0」写，鞋头分件绑 `cf_j_toes_*`，靴筒上沿才给 `cf_s_leg02/03`。** Stiletto 的 shoe warp 只在 `cf_j_foot_*` 的 bindpose 上生效，这等于承认鞋是刚性的；权重一旦在踝/腿之间渐变，转角度就会把鞋面拉裂（§2.4、§5 坑 3）。
3. **把「鞋的烘焙角 θ」当成资产的必填字段：源鞋在倾斜脚上建模，导出前绕踝反转 −θ，插件运行时再转回 +θ。** T04 的取逆要绕 `cf_j_foot_*` 的关节取，尺度用 T03 的关节读数；θ 从源鞋的鞋底/跟落点量出来，别照抄 32°（§3.3–3.4）。
4. **`height` 按「鞋底最低点落地」反推，不按跟高抄。** 先用 `h≈L·sinθ` 估角度（23 cm 脚：100 mm→26°、130 mm→34°），再用 `height ≈ 0.15·sinθ` 取初值（25°→0.063、32→0.079），最后以实机 `Height` 读数（1.505→1.555 差 0.05）校验（§4）。
5. **打包走「复制模板 → 换网格/贴图 → 25 列行 → 独立缩略图包」四步，身份（CAB/AB 名）每件唯一。** 行里 31/32/34/37、5/6、67/68 必改，33/42/109/110/111 抄模板，129 沿用模板值；缩略图底包不与既有件共用，避免 `m_PreloadTable` 撞车（§2.6–2.7、坑 10）。

## 8. 检索路径记录

引擎：`web_search`（deepseek 路由）、`multi_search`（exa / tavily / anysearch / bing / ddg）、`platform_search`（github）、`research`（exa+tavily 抓全文）、`domain_search`（openalex，429 未用成）。抓取：`web_fetch` 对 github.com / api.github.com / posfie.com / yuki-portal.com 可用；note.com、x.com、ameblo、blogspot、reddit、pixiv、catbox 等返回 404/504，只能用摘要。

| 主题 | 关键词 | 命中 |
|---|---|---|
| KK 高跟插件实现 | `Stiletto`, `HeelsSettings`, `Heelz`, `angleAnkle`, `heel manifest` | Stiletto 源码/README、IL_Heelz 源码、SWDZ 源码 |
| 做鞋方法 | `コイカツ 靴 MOD 作り方`, `Koikatsu shoe mod weight`, `靴 ウェイト 足首 角度` | anse_mm 说明串（摘要）、Cz-999 wiki（摘要）、COM3D2 教程（摘要）、coshane note（摘要） |
| HC 生态 | `HoneyCome 靴 MOD`, `ハニカム ハイヒール`, `HF Patch shoes`, `SWDZ HighHeels` | HC-HF_Patch 清单、SWDZ repo、yuki-portal 记事、nukige 评测 |
| 跟高↔角度 | `heel height plantarflexion angle`, `ヒール 高さ 角度` | ajmea 5cm≈20°、COM3D2 42°/150mm、mdpi/jkspm 论文（摘要） |
| 本地实测 | `hc_inventory.py co_shoes`、`probe_cloth_bones.py`、列表行解码 | 25+ 行鞋清单、8 骨骨表、25 列行数据 |

### 已检索但无果

| 想找的 | 检索过的站/关键词 | 结论 |
|---|---|---|
| HC 原版鞋的「模板推荐」 | github、pixiv、note、yuki-portal、honeycome.wikiru.jp；`ハニカム 靴 テンプレート`、`HC co_shoes template` | 无公开讨论；只能用 §6 的实测清单 |
| KK/KKS「跟高→角度」预设表 | github、reddit、pixiv、patreon；`heel height angle table koikatsu`、`ハイヒール 角度 一覧` | 无。所有实现都是每鞋手调并存文件 |
| KK 鞋的通用 UV/贴图规格 | github、koikatsu-info、coshane、Cz-999 wiki；`コイカツ 靴 UV テクスチャ サイズ` | 无成文规格；只有「沿用模板 UV」这种做法描述 |
| 名为 `HeelsSettings` 的独立插件 | github、web；`"HeelsSettings" plugin`、`HeelsSettings BepInEx` | 不存在；只有 Stiletto 的 Heels settings 面板与 Heelz 的配置结构 |
| HC 除 Swdz 外的第三方高跟鞋插件 | github、yuki-portal、HF Patch 清单、bepisdb；`HoneyCome highheel plugin` | 无。Swdz 是唯一实现，且跨 HC/DC/Aicomi |
| HC 鞋类 mod 制作教程（专用一篇） | pixiv、note、youtube、bilibili；`ハニカム 靴 MOD 作り方` | 无。只有 KK→HC 移植笔记与通用服装流程 |
| HC 原版鞋的真实权重分布 | 本机 mesh 解码（UnityPy typetree 无 `m_Skin`） | 本次未拿到，留 T03 用离线内核实测 |