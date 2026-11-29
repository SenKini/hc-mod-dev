# 19 · 头发 mod 线：花火 前发 / 后发

交付件 `dist/Sparkle_Hair/`（前发 + 后发 + 缩略图 + 列表行），装机在 `D:\game_copy\HC`。
通用经验抽在 [15](15-经验-贴皮类服装通则.md)（贴皮路线）与 [18](18-经验-配件挂件线的通用做法.md)（挂件路线）；
本文只记这一件：路线怎么选、数字是多少、坑在哪。

---

## 1. 头发和服装不是同一条路

头发**不贴体**、是薄片开口壳、要挂在骨架的头发链上、还要能被游戏换色。四件事决定了做法：

| 判断 | 结论 | 依据 |
| --- | --- | --- |
| 能不能走「修原件 + 相似变换」 | 能，但**姿势必须先修** | 源件是 T-pose，双马尾朝两侧张开（源 bbox x ±0.41 m）；相似变换没有剪切/扭转自由度，摆不平 |
| 能不能走「从体表生成壳」 | 不能 | 头发不是包住皮肤的壳，生成出来是光头套 |
| 材质用 `lif_main_hair` 还是 `lif_main_cloth` | **cloth** | hair shader 的颜色由 `ChaCustomHairComponent.rendHair` 在运行时按发色覆盖，黑发紫红尖的花火配色存不住；cloth 的 `_Create_main_texture` 是直通全色贴图 |
| 权重 | 先刚性到根骨（`cf_J_hairF_top` / `cf_J_hairB_top`） | 静置姿势已经正确，物理质量离线无法判定；先保证不陷不浮 |

> 社区头发 mod（LLLL / shinycolors 那一类）也是 cloth 直通路线，色槽全 0、`_Mat_cap` 关。
> 代价：不跟随游戏发色滑块。对花火这是**优点**，配色是硬需求。

---

## 2. 坐标与尺度（一次定死，后面全用它）

| 量 | 值 | 怎么来的 |
| --- | --- | --- |
| 轴映射 Blender→HC | `(x, y, z)_bl → (x, z, −y)` | HC 头局部是 Y-up、+Z 朝前 |
| 尺度 | `s = 1.39565` | 游戏头高 0.2479 m ÷ 源头高 0.1776 m |
| 平移 | `t = (0, −1.67975, +0.00033)` | 两个头部 bbox 中心对齐 |
| 网格所在空间 | `cf_O_face` 的 bind 空间 | 素体 `hair_f_o_10_00` 直接用原坐标 → 0 顶点进颅骨、p1 = 4.2 mm；套上 prefab 根偏移反而 943 顶点进颅骨 |

`tools/hair_head_align.py` 用**颅骨面**（排除鼻、口、眼窝）跑 ICP 校过这组 `s/t`：五官造型两边不一样，
把脸一起丢进去会把颅骨拖偏几厘米；只对颅骨时有符号距离的最小值就落在额头顶部，和刘海的设计间隙一致。

**所以：写进包里的顶点就是头局部坐标，不要再乘 prefab 根的 `(0,−0.0281,−0.0055)`。**
根偏移只对 prefab 自带骨骼层级有意义（`cf_N_j_hair_f_05`→`cf_J_hairF_top` 已经含 +0.23 m 的抬升）。

头部 bbox 对齐不改脸部：游戏的眼睛在头高 39% 处、源件在 45% 处，所以刘海落点会比源件**压得低一点**，
正好落在游戏眼睛上沿。这是两侧头部比例差，不是摆位错误，不要靠整体上移去"修"。

---

## 3. 双马尾必须先摆姿势（这条最容易漏）

源文件是 T-pose，头发链 `yb__1..14`（左）/ `zb_0_1..12`（右）被摆成向两侧+向后张开，
直接搬进游戏就是"翅膀"。相似变换没有扭转自由度，所以姿势必须在 Blender 里改完再导出。

`tools/cloth_src_export.py` 为此加了三个参数（头发骨骼是源骨架的一部分，用 pose 骨骼旋转即可）：

```powershell
$b = 'C:\Program Files\Blender Foundation\Blender 4.2\blender.exe'
& $b -b blender/花火1.0_Tpose_头发.blend --python tools/cloth_src_export.py -- `
    '花火1.0_后发' work/hair/src/b_posed.json work/hair/src/tex_b `
    --arm '花火1.0_arm' --pose-chain 'yb__' --pose-chain 'zb_' `
    --pose-target '0.06,0.04,-1.0' --pose-alpha 0.85
```

- `--pose-chain PREFIX`：把该前缀的整条骨链按层级顺序逐节转向目标方向；
- `--pose-alpha`：每节转向目标的强度（1 = 每节都拉直，0.85 保留一点原曲线）；
- 导出走评估后网格（`new_from_object`），UV/材质/分量都不变。

效果：尾巴 x 范围 ±0.41 m → ±0.19 m，长度仍在（垂到膝上）。**只改姿势，不改形状。**

---

## 4. 摆位与验收读数

工作区只留**构建真正读的输入**（游戏头/身/头骨参照、两张图集切片、两个摆位结果 `f.json` / `b.json`）。
下面三条是从 `.blend` 重新生成的命令，只在要改源几何或重新摆位时才跑；产物用完即可删，不进仓库。

```powershell
$py = 'C:\Users\SenKini\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
# 源头几何（前缀那条带 --pose-chain 的是摆好姿势的后发）
& $b -b blender/花火1.0_Tpose_头发.blend --python tools/cloth_src_export.py -- `
    '花火1.0_前发' work/hair/src/f.json work/hair/src/tex_f
& $py tools/hair_head_align.py --src work/hair/src/src_head.npz --game work/hair/src/hc_face.npz `
    --out work/hair/src/head_align.json
& $py tools/hair_place.py --hair work/hair/src/f.json --src-head work/hair/src/src_head.npz `
    --game work/hair/src/hc_face.npz --bone cf_J_hairF_top --out work/hair/fit/f.json
& $py tools/hair_place.py --hair work/hair/src/b_posed.json --src-head work/hair/src/src_head.npz `
    --game work/hair/src/hc_face.npz --bone cf_J_hairB_top --out work/hair/fit/b.json
```

`hair_place.py` 做三件事：相似变换（`s` 由头高定，`t` 由头心定）→ 有符号距离算到颅骨 →
把所有 < 1.0 mm 的顶点沿法线推出（`--clear`）。

| 件 | 顶点/面 | 陷入颅骨 | 到头皮间隙 p1 / p5 / p50 | 陷入身体 | 结论 |
| --- | --- | --- | --- | --- | --- |
| 前发 | 1309 v / 1470 t | 0（最负 0.00 mm） | 1.7 / 8.9 / 35.2 mm | 0 | 刘海贴额、侧发离脸 |
| 后发 | 1514 v / 2037 t | 0 | 16.7 / 39.2 / 304.9 mm | 0 | 头盖离皮 1.7 cm（发量）、发际线后颈弧贴住后颈、尾巴垂到腿 |

前发的 p1 = 1.7 mm 是刘海与额头的设计间隙（源件本身就是 1~2 mm 贴面）；
`near(<1.5 mm) = 10` 个点是刘海尖端，不是穿模。

**后颈只收下缘**（`tools/hair_nape.py`）：整件头发浮在头外是设计——全贴合会拉崩形态（实测会把后发
压出折痕、头顶还会掉发量），前发也会过度盖住脸。唯独后发下缘没有东西挡：浮空在那里露成一条
「发缘—脖子」之间的空档，从背面看就是后颈空出一块。做法只动发际线的后颈弧（27 点，
x ±0.071、y −0.020..0.024、z −0.069..−0.033）：先整体下垂 8 mm，再沿法线朝最近的后颈皮肤走、
停在离皮 3 mm；周围 2 cm 内按欧氏距离高斯跟随（共带动 39 点），变成发缘贴着脖子收进去。
**不新增任何几何**（仍 1514 v / 2037 t），高度与宽度基本不变，所以发型外观不变；只在下缘局部变薄。
背后射线判据（x ±0.09、y 0.03..−0.08）：见皮 78 → 68 格、头发 52 → 62 格，发缘与皮肤之间不再隔着背景。

试过但被否的路线，别再走：把整段后颈拉到贴颈（改形态）、另加内侧发帘（多出一块帘子）、
把发缘往颅骨里收（会露出头壳内壁）。

**身体判定要用「近距离才算」口径**：素体没有头、头没有脖子，远处顶点的"内外"由最近三角形的法线决定，
会给出 −26 cm 的假穿透。`tools/hair_check.py` 的 `sunk_stats(cap=0.05)` 只统计 5 cm 内的负距离，
这条改了以后前发 402 假穿透 → 0。

---

## 5. 打包（模板必须是「已经带 cloth shader」的包）

UnityPy 不能新建 Shader，所以不能拿原版 hair 包去换 shader。选模板的硬条件：

1. 包内**已经**有 `lif_main_cloth` shader；
2. 有一个 `_Create_main_texture` 已赋值的 cloth 材质（可以直接改造成头发材质）；
3. 有 `p_cf_hair_f_*` / `p_cf_hair_b_*` prefab（骨名必须和原版一致：`cf_J_hairF_top` 等）。

`abdata/chara/TekitoMOD/TekitoMOD_ArimaKana.unity3d` 三条全中，前/后发各用它构建一次。

```powershell
& $py tools/hair_build.py --part f --template 'D:\game_copy\HC\abdata\chara\TekitoMOD\TekitoMOD_ArimaKana.unity3d' `
    --fit work/hair/fit/f.json --tex work/hair/src/tex_f/tex_00.png `
    --out dist/Sparkle_Hair/abdata/chara/MOD/hanabi/hair/hanabi_hair_f.unity3d
& $py tools/hair_build.py --part b --template '...' --fit work/hair/fit/b.json --tex ... --out .../hanabi_hair_b.unity3d
```

（这两条 `hair_install.py` 会替你跑，见 §6。）

`hair_build.py` 一轮做完：SMR 指到 cloth 材质 → 把 `ChaCustomHairComponent.rendHair/rendLines` 也指到它 →
改造成头发材质（改名、四色槽拉白、`_Cull=0`、matcap 关）→ prefab/材质改名 → 按依赖闭包裁包
（172.8 MB → 0.64 MB）→ 写网格（主线 = 头发，`*_line` 塌成一个退化三角形）→ 贴图（头发图集进
`_Create_main_texture`，四张 mask 全部中和）→ 改 AB 名。

**八个坑，撞了都不报错、只是悄悄不对（第 7、8 条会让点选即闪退）：**

1. `read_typetree()` 永远从原始字节读，`save_typetree()` 之后**再读一次会读回原样、再存一次就丢改动**。
   所以一个对象只能「读一次 + 改完 + 存一次」。写网格必须放在最后，不能再改这个名字的 Mesh。
2. `dependency_closure()` 也是读原始字节算的：它看不到你刚存的 SMR 改动，会把 cloth 材质裁掉；
   反过来它还会按模板原本的 `m_Materials` 把模板的 hair 材质和两张 2K 细节图一起留下。
   → 编辑完先落盘、**重新加载再裁包**（`hair_build.py` 的两趟结构）。
3. UnityPy 保存时用「加载时那个文件的 basename」命名输出。第二趟从 `*.bin` 中间文件加载的话，
   输出会叫 `hair_edit_f.bin`，`hc_package.save` 找不到 `*.unity3d` 就报"没有产物"。
   → 重新加载后把 `env.files` 的键改成目标文件名。
4. 裁包是普通字典 `del`，不会自动标记改动；`Environment.save()` 只写 `is_changed` 的文件。
   → 存之前对 SerializedFile 和 BundleFile 都 `mark_changed()`。
5. 模板的 `.resS` 里塞着它自己的大纹理（ArimaKana 这个包是 148 MB）。纹理全内联之后如果只是
   「保留原 resS 记录」，包会膨胀到 15 MB。→ 记录要留（删掉会 `The file 'none' is corrupted!`），
   但**内容可以清空**。
6. `AssetBundle.m_Name` 是包身份的一部分，不只是 `m_AssetBundleName`。前后发从同一个模板裁出来，
   只改 `m_AssetBundleName` 会让两个包的 `m_Name` 都是 `chara/mt_body_bump_000_02.unity3d`，
   装进游戏后第二个被当成重复包拒载（列表能选、模型不出现）。两个字段都要改。
7. **裁包之后必须重建 `m_PreloadTable` 和每个 container 的 `(preloadIndex, preloadSize)`**。
   这两个字段是「装这个资产时 Unity 要顺手预载哪一段对象」的下标，裁掉的对象留在表里就是死 pathID；
   加载器会逐个解引用这一段，撞上死 pathID 就是原生崩溃。按依赖闭包重建后表里 2522 项 → 147 项，全活。
   `hc_package.rebuild_preload()` 做这件事，`hc_validate_bundle.py` 会把「used slice 里有死 pathID」
   判成 FAIL。切片越界只是**不被预载**，所以服装线当年没重建也侥幸没炸。
8. **`ChaCustomHairComponent.rendHair` / `rendLines` 是 `Renderer[]`，只能填渲染器，不能填材质**。
   游戏把这两个数组当渲染器用（取 `sharedMaterial` 推发色、配物理），填进去材质 PPtr 后类型对不上，
   载入阶段不报错，一点选就在原生 `HumanHair::ChangeHairBack` 里踩空：
   `Fatal error. System.AccessViolationException` → `il2cpp_runtime_invoke`，游戏直接闪退、日志无栈。
   要改发色的是渲染器自己的 `m_Materials`（指向我们的材质），把材质塞进这个数组既没用又致命。

材质最终形态（`cf_hair_f_m_hanabi` / `cf_hair_b_m_hanabi`）：

| 项 | 值 | 原因 |
| --- | --- | --- |
| shader | `lif_main_cloth` | 直通全色贴图 |
| `_Create_main_texture` | 源 `头发.png` 1024² | 颜色即所见 |
| `_Main_color_01..04` | 全白 | 防止任何乘色 |
| `_Main_color_mask` | 16² 全红（全归 color_01） | 同上 |
| `_Detail_mask_01/02`、`_Texture2`、`_liquidmask`、`_Lamp`、`_Mat_cap_01..03`、`_Matcap_mask` | 16² 全黑 / 置空 | 关掉细节染色与高光罩 |
| `_Normal_map` | 16² 8080FF | 平法线 |
| `_Cull` | **0** | 头发是薄片开口壳，背面要画 |

---

## 6. 列表行与缩略图

```powershell
& $py tools/hair_install.py            # 重建 dist/Sparkle_Hair
& $py tools/hair_install.py --install  # 再拷进游戏（需要工作区外写权限）
```

| 件 | 列表 ID | 类别 | TextAsset | 主包 | prefab |
| --- | --- | --- | --- | --- | --- |
| 前发 | 845040 | 102 `bo_hair_f` | `bo_hair_f[845_040]` | `chara/MOD/hanabi/hair/hanabi_hair_f.unity3d` | `p_cf_hair_f_hanabi` |
| 后发 | 845041 | 101 `bo_hair_b` | `bo_hair_b[845_041]` | `chara/MOD/hanabi/hair/hanabi_hair_b.unity3d` | `p_cf_hair_b_hanabi` |

- 行从 `000_00.unity3d` 的 `[000_00]` 第 1 行（原版普通前发）复制，`kind` 保持原行；
- 状态列 `[109,110,111]` = `0/1/2/3/4/5`（原版六档），不是 0；
- 缩略图 128²、带 alpha，图上就是 mod 图标 `assets/icon/sparkle_avatar_1306.png`（花火头像），两个部件共用；
  底包用 `chara/thumb/bo_hair_f_00.unity3d` / `bo_hair_b_00.unity3d`。
- **缩略图里 Sprite 和 Texture2D 是两串独立对象，顺序也不对应**：按「前两个 sprite 改名 + 前两个 texture 写字」
  分别处理，Sprite 仍指向别人的贴图，图标永远不换。`build_thumb_bundle.py` 现在顺着 sprite 自己的
  `m_RD.texture` 找到它的贴图再写像素，然后只留这两对对象（其余原版发型的贴图指向不随包发的 `.resS`），
  重排 container 与 preload 表——成品包 5 个对象、147 KB，纹理全内联。
- **缩略图包与列表包都必须换 CAB**：照抄底包的 CAB 会被 Unity 当成"同一个包已经加载过"
  （`another AssetBundle with the same files is already loaded`）而整包拒载——图标消失、列表行不生效。
  两个列表行都从同一份模板列表包复制，CAB 一模一样，所以 `hc_cloth_list.py` 存盘后也走 `rename_cabs`。
- 同一份模板复制出来的列表包，`m_Name` / `m_AssetBundleName` 也必须各写自己（原版就是包自己的路径
  `list/characustom/<文件名>`）：照抄模板会让所有列表包都叫 `list/characustomtrial/000_00.unity3d`，
  Unity 按名字判重时把后加载的那份当重复包。`hc_cloth_list.py` 现在两个字段一起写。

旧的废件行 `000_845002_hanabi_hair.unity3d` / `000_845003_hanabi_hair_b.unity3d` 已从
`dist/Sparkle_Cloth/` 删除：它们指向 `chara/MOD/hanabi/hanabi_hair_f.unity3d` 这类**不存在的包**，
留在列表里就是一个选中后不出模型的死条目。

---

## 7. 交付门禁

```powershell
& $py tools/hair_verify.py --abdata dist/Sparkle_Hair/abdata `
    --head work/hair/src/hc_face.npz --body work/hair/src/hc_body.npz `
    --head-bone work/hair/src/hc_head_bone.json --out work/verify --preview dist/Sparkle_Hair/preview
& $py tools/ab/hc_validate_bundle.py (dist/Sparkle_Hair/abdata/**/*.unity3d)
```

`hair_verify.py --abdata` 从**要交付的那份包**读回网格和贴图（不传就退回读游戏里的安装件），
再跑 `hair_check.py` 的数值与出图：

- 陷入颅骨 / 身体 = 0 顶点（阈值：5 cm 内的负距离）；
- 间隙 p1/p5/p50 与上表一致（读回与输入的读数必须逐位相同，这就是"写网格没写坏"的证据）；
- 六视图预览写到 `dist/Sparkle_Hair/preview/`（front/left/back/right/q34/top），**只画头 + 发**：
  素体不进渲染、几何不裁切，取景框按头高定（`frame_h = 2.1 × h`，相机距离 0.97 m），
  双马尾从画框下沿自然出画。全身图不要出。

包身份另跑一道（CAB / AB `m_Name` 唯一、preload 切片无死 pathID、顶点流布局、权重和）：

```powershell
& $py tools/acc_check_set.py --dir dist/Sparkle_Hair/abdata --glob 'chara/MOD/hanabi/hair/*.unity3d'
& $py tools/acc_check_set.py --dir dist/Sparkle_Hair/abdata --glob 'chara/thumb/*.unity3d'
```

**出图时相机距离必须由 FOV 反算**（`d = 半尺寸 / tan(fov/2) × 1.05`）。
相机贴近被摄体时透视除法会把远处的三角形拉成扇面，看起来像模型炸了，其实是视图问题。

---

## 8. 外部资料与本地证据

**本地证据（判据强度最高，全部可复读）**

| 事实 | 从哪里读到的 |
| --- | --- |
| 头发 prefab 的解剖：root → `cf_N_j_hair_f_05` → `cf_J_hairF_top`(+0.23 m) → 链；SMR 8 骨（前）/ 13 骨（后） | `chara/bo_hair_f_004_00.unity3d`、模板包的 `p_cf_hair_f_*` |
| 原版头发材质是 `lif_main_hair`，颜色槽 `_Color_01..04`，贴图槽 `_Hair_color_mask` / `_Highlight_texture` / `_md_01` / `_md_02` —— **颜色由 mask + 色槽乘出来，不是全色贴图** | 同上，`tools/mat_dump.py` |
| `ChaCustomHairComponent`（挂在 prefab 根）持有 `rendHair` / `rendLines` 两个**渲染器**数组，是游戏把发色推进去的入口（填材质会闪退，见 §5 第 8 条） | 模板包里 script `6585790733277666597` 的 MB 字段 |
| 头发列表分两类：cat 102 `bo_hair_f`、cat 101 `bo_hair_b`，行模板取 `000_00.unity3d` 第 1 行 | `tools/ab/hc_list.py` + 原版列表 |
| 游戏里有现成的第三方头发 mod 可以直接当模板：`chara/TekitoMOD/TekitoMOD_ArimaKana*.unity3d` 带 `p_cf_hair_f_arimakana*` / `p_cf_hair_b_arimakana*`、MagicaCloth 物理骨、以及 `lif_main_cloth` | 模板包本身（本文 §5 的三条选包条件就是从它反推的） |

**外部资料（KK / KKS 生态，仅作路线旁证，均为外部不可信内容）**

- [IllusionMods/KoikatsuModdingTools](https://github.com/IllusionMods/KoikatsuModdingTools)：KK 的头发/饰品 mod 是「Unity 里做好 prefab → 导出包 → 写列表行」，头发 prefab 根上要带 `ChaCustomHairComponent`；其源码里 `rendHair` / `rendAccessory` / `acsDefColor` 就是运行时改颜色的那几组引用。
- [IllusionMods/KoikatsuSunshineModdingTools](https://github.com/IllusionMods/KoikatsuSunshineModdingTools)：KKS 的工具集与 KK 同构（含 "Accessory Hair" 示例），印证用户给的"KKS 教程多于 HC、两者通用"这条情报；但 HC 没有 Sideloader、列表是 `abdata/list/characustom` 里的 `ChaListData`，这部分只能靠本地证据。
- 整合包里出现过的 `HC_Hair_v0.0.2(头发着色器覆盖)` 这类组件说明 HC 侧也有人走"覆盖头发 shader"的路子；本件没有采用，因为它改的是全局 shader，会连带影响别的头发。

结论：**KK/KKS 的教程能告诉你"头发是什么形状的包、组件要哪些字段"，不能告诉你"HC 这一版列表列是什么"。**
所以流程是先用本地证据定死规格（列表列、坐标空间、材质槽），再用外部资料核对概念。

---

## 9. 复现清单（从零到装机）

工作区常态只留第 2 步的产物与第 0 步的参照（`work/hair/src/{hc_face,hc_body,hc_head_bone,tex_f,tex_b}` +
`work/hair/fit/{f,b}.json`）；第 1、2 步的中间文件用完即删，不占仓库。

```powershell
# 0 参照（游戏头、身体、头骨位姿）与图集切片：acc_* / hair_* 工具从装机件导出，命令见 §2
# 1 源几何 + 贴图（前发）与摆好姿势的后发（只在改源几何时跑）
& $b -b blender/花火1.0_Tpose_头发.blend --python tools/cloth_src_export.py -- `
    '花火1.0_前发' work/hair/src/f.json work/hair/src/tex_f
& $b -b blender/花火1.0_Tpose_头发.blend --python tools/cloth_src_export.py -- `
    '花火1.0_后发' work/hair/src/b_posed.json work/hair/src/tex_b `
    --arm '花火1.0_arm' --pose-chain 'yb__' --pose-chain 'zb_' --pose-target '0.06,0.04,-1.0' --pose-alpha 0.85
# 2 摆位（尺度/平移/推出）
& $py tools/hair_place.py --hair ... --out work/hair/fit/f.json
& $py tools/hair_place.py --hair work/hair/src/b_posed.json ... --bone cf_J_hairB_top --out work/hair/fit/b.json
# 3 打包 + 组装（hair_install 内部先跑 hair_nape 收后颈，再调 hair_build 出前后发，最后出缩略图与两行列表）
& $py tools/hair_install.py            # 只重建 dist/Sparkle_Hair
& $py tools/hair_install.py --install  # 顺手拷进 D:\game_copy\HC（需要工作区外写权限）
# 4 门禁
& $py tools/hair_verify.py --abdata dist/Sparkle_Hair/abdata ... ; & $py tools/ab/hc_validate_bundle.py ...
```
