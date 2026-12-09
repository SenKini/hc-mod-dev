# 16 面部 mod 验收：桥接 API 实拍

**需求**：代替人工启动游戏操作，作面部 mod 制作的辅助/调试/验收工具。面部 = 脸的一切（皮肤、眼、眉、睫、睑/眼线、牙/口、妆面、默认脸型/表情态），不只是头壳。**光照不考虑；贴图、外貌必须吻合，达到视觉一致。** 验收态 = 默认角色（不涉角色卡）。**路线 = 游戏内实拍（桥接 API，已验证）；头/脸不在离线预览器的覆盖范围。**

**答案**：过往预览不一致的根因 = 离线管线未完整复现游戏面部链路（绑定/合成/妆面/眼区语义）。现路线直接取游戏自渲染的头裁图——真值即实机，同态同包下视觉一致天然成立。桥接 API 零点击、只出头裁，误点与审查两个风险切断。

## 1. 机制事实（取证，供桥 API 语义）

| 环节 | 游戏机制 |
| --- | --- |
| 脸型 | `shapeValueFace[51]` → `FaceShapeIdx` → `ShapeHeadInfoFemale.Update()` → 55 根 `cf_J_*` 骨 TRS（曲线源 `cf_anmShapeHead_00`） |
| 表情 | `cf_O_face` 53 blendshape；默认眼开 `def_op`/嘴闭 `def_cl`/眉 `def_op` |
| 脸贴图 | 运行时合成 `jm_create_main_skin_head`；列表行运行时注入改写 MatData/MainTex/ColorMask；mod 烘焙妆面在包内 `cf_t_head@mod` |
| 五官 | 独立网格独立 shader（eye/eyebrow/eyelash_up/eyelid），贴花单面、眼睑 alpha 语义特殊 |
| 程序化妆面 | uniform（`_hohoakacolor`/`_Cheek_*`/`_Hokuro_*`/`_Eyelid_*`），颜色在 `mm_base cf_m_head_00`；卡字段 `moleInfo`/`hohoAkaRate`/`cheekPos` 等佐证语义 |
| 换头/加载 | `HumanData.LoadCharaFile`、`Manager.Game.GetOrCreateChara`、`Rebuild`/`RebuildTextureAndSetMaterial` |
| 相机/截图 | `CameraControl_Ver2`；`ScreenshotHandlerBase.TakeScreenshot(int,int,Action<Texture2D>)`（子类 `ScreenshotHandlerURP`）；`SaveFrame.CaptureFace(Texture2D,Material)` |

## 2. 桥技术定论（实测）

- **编译**：Roslyn `csc.exe`＋游戏自带 net6 门面（`dotnet\System.Private.CoreLib.dll` 等）＋interop 全套＋BepInEx/0Harmony；`artifacts/HCHeadBridge/build.py` 可复现。
- **运行态**：显式反射 `harmony.Patch(Type.GetType("…,Assembly-CSharp").GetMethod("Update"))` 绑 `Manager.Sound.Update`/`HumanCustom.Update`（属性式 PatchAll 对 interop 桩静默不命中）；postfix 内 `__instance` 直转 interop 类型＋泛型 API；**绝不传 net8 `System.Type`**；IL2CPP 不能 `AddComponent<托管类>`。
- **零点击进 maker**：`Manager.Game.LoadSceneAsync(HC.Scenes.CharaCustom)`；默认角色 `chaF_00`，非卡。
- **隐身白名单**：keep=11 头件 / hidden=29（`cf_O_body`/`cf_O_hara`/`o_dankon`/`o_dan_f`/`o_gomu` 等渲染器 `enabled=false`）；`_Nip`/`_Hokuro` 中性兜底。
- **换头**：裸 `AssetBundle.LoadFromFile`＋`.Cast<TextAsset>()` 取 `bo_head[845_050]`（`as` 得 null，须 Cast）；注册进**活表** `ChaListControl._table[bo_head]`（`GetCategoryInfo` 是副本）；mod 头以 **ID=845050** 键存在、不增 ordinal 计数；`fileFace.headId=845050`＋`face.ChangeHead(845050,true)`＋`Human.ReloadHead()` 生效。
- **机位（满幅保全脸）**：关制作者轨道相机 `hc.CamCtrl.enabled=false`。**头盒不可用包围盒**：`Renderer.bounds` 与 `objHeadBone` 子树都跨全身（1.94m/1.52m）→ 自适应算出 4m 远。可靠锚＝头骨 **position**：`center=objHeadBone.position+(0,0.11,0)`、名义头盒 `size=(0.20,0.30,0.22)`（高 0.30 过下巴）；`dist=max(halfV/tan(fov/2),halfH/tan(fovH/2))`、`margin=1.2`、`fov=24` → 实机 dist≈0.85m 全脸含下巴。`target`/`dist`/`fov` 可覆盖。
- **纯色背景**：`cam.clearFlags=SolidColor`＋`backgroundColor`＋`cullingMask=头层并集`（单层 1024），大厅/身体不渲染。
- **出图**：`TakeScreenshot`→`EncodeToPNG()` 写盘；**测毕 Kill 游戏并核验进程=0**。
- **NSFW 口径（v52 改）**：不再靠盘上永久隔离。三个成年场景插件（Ahegao/HSceneBreastJiggle/PovX）已还原到 `plugins/`、`config/`，**普通启动不受桥接影响**；桥接侧的保障是"只进 maker、不进 H 场景"＋body 模式的渲染级过滤（[20](20-桥接API.md) §4）。要硬保证，桥接前跑 `artifacts/HCHeadBridge/isolate_nsfw.py --on`，用完 `--off`（只移动、不删除）。
- **安全口径**：执行子代理只读插件日志＋头裁图；禁全屏/全身/桌面截图；lead 不直接操作游戏。

## 3. 命令接口 cmd.json（桥接 API）

**接口全集见 [20-桥接API](20-桥接API.md)**（机位预设、body 可见性、表情、姿势、诊断都在那里）。本节只留面部验收最常用的几个键：

桥每帧读 `HeadBridge_out\cmd.json`（不存在跑内置 demo）；**对象数组**按序执行（切头→静置→自适应机位→出图）；跑完 idle，**改 mtime 热重载**。字段：

| 键 | 类型/默认 | 含义 |
| --- | --- | --- |
| `head` | `default`\|`hanabi`\|整数ID | 目标头（default=0，hanabi=845050） |
| `preset` | `front`\|`side`\|`back` | 机位预设，可被 yaw/pitch 覆盖（等价于 `dir`） |
| `dir` | `front`\|`back`\|`left`\|`right`\|`up`\|`down`\|`three` | 六方向机位；面部常用 `front`/`three` |
| `part` | `head`\|`face` | `face` 是更紧的面部特写盒 |
| `yaw` `pitch` | 度 | 绕 target 方位角/仰角（HC 头朝 +Z） |
| `dist` | 米，0=自适应 | 相机距 target |
| `fov` | 度，0=24 | 垂直视场 |
| `target` | `[x,y,z]` | 加到自适应盒中心的偏移 |
| `bg` | `[r,g,b(,a)]` 0–1 | 纯色背景（默认 0.5 灰） |
| `size` | `[w,h]`，512 | 截图尺寸 |
| `expr` `exprSet` `exprDump` | 预设 / `通道=权重` / 1 | 表情（面部验收要看默认表情态时用） |
| `out` | 文件名 | 写到 `HeadBridge_out\` 的 PNG 名 |

**启动门控（v52 起）**：不带 `-hcbridge` 的普通启动不会进 maker、不会打补丁——见 [20](20-桥接API.md) §1。示例见 `artifacts/HCHeadBridge/cmd.sample.json`；客户端 `headbridge-client.py` / `out/bridge/run_round.py` 投放 cmd＋轮询 out＋tail 日志。

## 4. 验收口径：视觉一致

- **真值**＝桥同态头裁：默认头＋hanabi 头（均已获）；既有花火三截图（`tools/data/truth/hanabi_head/`）作交叉真值。
- **对照腿**：① hanabi 桥裁 vs 花火截图（同包态应一致＝复现力）；② hanabi vs 默认头（mod 差异/缺陷判别）；③ vs 源 `.blend`（还原度）。
- **检查表**：皮肤/烘焙妆面、眼白·虹膜·瞳、眉、睫、睑·眼线、牙·口、腮红·泪痣·眼影·唇色、件齐全、轮廓·脸型。逐项 一致/不一致＋一句依据。
- **任一严重不一致 = 失败**；两腿逐项一致＋视觉签核后桥取得替代资格。**mod 缺陷须如实呈现**，不掩盖。
- 量化辅助（IoU/chamfer/分区色差）记录不判死；判档以视觉为准。

## 5. 捕获台账

| 腿 | 状态 | 路径 |
| --- | --- | --- |
| 默认头 front（满幅纯底） | 已获 | `tools/data/truth/default_head/front.png` |
| hanabi front/side/back（满幅纯底含下巴） | 已获 | `tools/data/truth/hanabi_head/bridge_{front,side,back}.png` |

## 6. 花火头包现状（盘上事实）

旧三项（六件隐藏/脸 `lif_main_acs`/色槽非白）已在盘上修复。余项：
- **表情死形**：`cf_O_face` 53 通道 deltas 全 0（声明在、帧空）；`cf_O_eyelash_up` 同病；`cf_O_eyelid` 152 顶点坍成一点。
- **眼/瞳**：`cm_m_hitomi_*` 四源材质（眼白/眼睛/眼睛1/眼睛2）并成一材质、共用合成贴图 `cf_eye_01`；源侧虹膜 `眼睛.png` 与脸图集 `脸.png` 的 UV 岛完全重叠（虹膜 UV 铺满 [0,1]），一套贴图无法同时喂两组 → 虹膜细节必然丢失。
- **眉/睫**：`cm_m_mayuge`、`cm_m_eyelash_up` 采样的是脸图集 `脸.png`，画面呈现为鼻樑处细斜丝，与源 `.blend`（平光渲染无此丝、眉是脸图集上的淡弧）不符。
- **侧视轮廓**：脸部外缘几何单向外扩 26 mm 量级（`cf_O_face` 246 个顶点不在原版壳内）。

修法 = 制作侧写增量/补网格/改贴图路由；**验收不改包**。现判决：花火头不通过。

## 7. 逐项对照台账（源 `.blend` ↔ 桥裁图）

对照图由 `tools/head_compare.py` 生成（两侧各按剪影裁切并缩放到同一高度，否则尺度不同任何比较都不成立）：源侧 `tools/head_src_render.py`（透视、竖 FOV 24、含下巴），游戏侧桥 `dist 0.8 / fov 24`。总图见 `out/compare/hanabi_vs_source.png`。

| # | 项 | 源模型 | 桥内实拍 | 依据/结论 |
| --- | --- | --- | --- | --- |
| 1 | 皮肤色 | 米白偏冷 `(193,171,166)` | 额头自带明暗带（暗 138 → 亮 223），色相偏粉橙 | 游戏 skin shader 的明暗/肤色未中立化；源无此带 |
| 2 | 眼线/睫毛 | 粗黑眼线带上挑外翼＋密睫 | 仅一条细红褐弧 | 线/睫来自 `表情.png` 贴花件，而该件在包内被埋（见 §7.1） |
| 3 | 虹膜 | 蝴蝶心形居中、外圈黑，约占眼裂 2/3 | 圆盘画被拉满整个眼裂、黑圈压在上缘 | `cf_eye_01` 合成比例与虹膜 UV 岛不符（现按半径 0.39 铺） |
| 4 | 眉 | 黑色细弧两道 | 红褐细弧＋鼻樑三根红丝 | 鼻樑红丝是眉网格采样 `脸.png` 细丝区所致 |
| 5 | 唇 | 有唇色与唇线，形小 | 仅一条淡红细线 | 唇部贴花槽（`_Lip_texture` 等）指向 16² 黑图；透明化后无改善 → 唇 UV 岛与图集不对位 |
| 6 | 泪滴/泪痣 | 右眼下红色泪滴＋痣 | 无；右眼上方有白色椭圆（眼高光贴花） | 泪滴在源是 `脸.png` 上的绘制，包内未对上位 |
| 7 | 侧轮廓 | 鼻梁突出、后脑饱满 | 侧面更圆更扁，脸颊外缘有暗线 | `cf_O_face` 外缘 246 顶点外扩（前一轮测量） |
| 8 | 顶部 | 头顶圆滑 | 顶部有接缝缺口 | 头壳拼缝 |

### 7.1 材质归属（`tools/head_src_matviews.py` 逐材质渲染）

把源头按材质拆开各渲一次，才知道每个特征该由谁提供：

| 材质 | 画面内容 |
| --- | --- |
| `脸` | 皮肤、眼周红眼影弧、腮红、泪滴、唇线与唇色、淡眉弧 |
| `表情` | **黑色睫毛/眼线环**（贴着眼球绕一圈的外框）＋眼下小红块 |
| `眼睛` | 虹膜本体（蝴蝶纹） |
| `眼白` | 眼白 |
| `眉毛` | 眉形细弧 |

结论：源里那圈**粗黑眼线/睫毛是 `表情` 材质**，而包内 `cf_O_eyelash_up` 的 z 只有 0.014–0.041、眼球在 0.030–0.070、脸前缘 0.107 —— 即睫环被埋进眼球里；源侧睫环则在虹膜前 27.7 mm（`表情` 前向中位 −18.3 mm vs `眼睛` −46.0 mm）。这是「游戏里没有粗黑眼线」的根因，不是 shader、也不是渲染队列（两侧 queue 均为 2805）。

**本轮实做（`--cut-eyes RX,RY,ZMIN` / `--liner WIDTH` / `--hide NAME`）**：
1. 焊接后测量确认——包内 `cf_O_face` 焊接后只剩 1 条 972 顶点外边界、**完全没有眼孔**（原版有 55×20 mm 杏仁形眼孔环），所以眼球只能从皮里顶出来，才表现为「一条缝」。现在按椭球删面开孔（`32×14 mm / z>0.05`，删 102 三角）。
2. 眼线不再依赖埋在皮下的贴花件：把开孔后**孔缘的 UV 环**按序描进脸图集 `cf_t_head`（宽 10 px 黑线），实拍眼周出现黑眼线与睫毛状描边。
3. `cf_eye_01` 虹膜占比 0.30、白底；眼形从「细缝＋虹膜拉满」变成「白色杏仁＋黑边＋虹膜」。

对照：`out/compare/round{11,13,14,15}_front_vs_source.png`（11＝未描眼线，13＝描线，14＝虹膜 0.30，15＝再隐藏眉/睫网格）。

仍缺（按可见度）：
- **鼻樑细红丝：已确认在脸皮之下，不是脸皮画的**。把额头/鼻樑一带的脸三角整片删掉开个洞（`--cut-box -0.04,0.04,0.065,0.145,0.072,0.12`，删 178 三角，`round26`），洞里仍能看到同一批细丝 —— 说明它们是**脸皮后面的东西透出来的**，之前「脸皮画的」判断是错的（当时脸是封闭的，看起来像画在皮上）。已排空的材质侧解释：图集该区是均匀肤色 240,188,178、无毛刺三角、重算法线无效、清 `_Detail_mask_01/02` 无效、清 `_expressionmap` 无效、脸 shader 换 `lif_main_acs` 无效、顶点色全白。
  下一轮：`cf_O_face` 连通块已量完（9 块：主壳 2967 三角；口腔/唇块 174；x±0.014 / y0.006–0.009 / z0.079–0.084 的横条 78；耳后块 55+55；另有 36+36+25 的耳侧小块）——**没有一块落在鼻樑细丝的位置**。反向面也试过：`--drop-inward` 删掉正面区 131 个法线朝内的三角（`round31`），细丝不变。

**矛盾已解开：细丝来自脸，且是多层叠在同一位置的三角。**
- `round33`（只留脸，其余 12 件全隐）细丝仍在 ⇒ 是脸件；
- `round34`（只留脸 + 把 `|x|<0.05, 0.05<y<0.16, 0.03<z<0.13` 整条带全切，382 三角）细丝消失 ⇒ 就是这条带里的三角；
- 而单切 `z 0.042–0.073`（134 三角，`round29`）或单切 `z 0.072–0.12`（178 三角，`round26`）都无用 ⇒ 该处有**多层平行几何**，逐层切只会露出下一层。

下一轮：贴图侧已全部排除干净（图集该带 `u0.658–0.842 / v0.742–0.879` 里 1481 个暗像素按包内贴图原位涂成肤色后细丝不变，`round39`；`_shadematcap`+`_Lamp` 清空后不变，`round38`；`_Detail_mask_01/02`、`_expressionmap` 清空均无效）。同时该带 294 个三角里**没有薄片三角**（面积中位数的 5% 以下为 0 个），所以也不是细长几何。
剩下唯一未验证类别：

- **桥内的光照/自阴影**（给 `artifacts/HCHeadBridge` 加关阴影、关直射光的开关再拍）。已排除“运行时合成眉”假设：脸材质换 `lif_main_acs` 切断 skin-head 合成路径后细丝不变（`round40`）。侧证仍是三分之四视角里细丝只在受光侧、贴鼻梁表面。

  桥代码里没有任何光照/阴影开关（`HeadBridgePlugin.cs` 全文无 shadow/light/quality 字样），要加的话插入点明确：`ParseObj` 的 switch（第 265–273 行区）加一个 `case "shadow"`，`Cmd` 加 `bool shadow=true`，然后在 `Shoot(string fname)`（第 343 行）拍摄前设 `QualitySettings.shadows = ShadowQuality.Disable` 并对场景灯光关掉 `Light.shadows`；拍完恢复。改完用 `build.py` 重编 DLL 覆盖 `artifacts/HCHeadBridge/HC_HeadBridge.dll` 与游戏 BepInEx 插件目录，再跑一次 `cmd_round7.json` + `"shadow": 0` 对比。
- 眉弧来自 `cf_O_mayuge`（隐藏后眉消失）与脸材质双方（`round20` 里 mayuge 隐藏仍有弧）；睫环来自 `cf_O_eyelash_up`，两者仍埋在皮下（z 0.014–0.041 vs 脸前缘 0.107）。
- 虹膜位置略偏内眼角；眼孔边缘锯齿（未缝边）。
- 隐藏用 `--hide` 改的是 GameObject 的 `m_IsActive`；若某件的可见性挂在渲染器上需改 `m_Enabled`。

### 7.2 第二轮查到的其它硬证据

- 眼纹能出现的前提是**把眼材质的 shader 从 `lif_main_eye` 换掉**（`lif_main_acs`）：游戏运行时按 `lif_main_eye` 重建眼材质，包内眼贴图挂在原 shader 下永远不生效。
- 默认态**不能**灌原版 blendshape 增量：原版默认通道本就是空帧，注入后默认脸碎成暗红斑块（`out/bridge/round4b`）。
- 材质槽透明化（`cf_black_makeup` → alpha 0）对唇/泪滴无可见改善 → 唇、泪滴的缺失是 UV 对位问题，不是贴花槽。
- 皮肤色/明暗不做处理（用户明确：皮肤不用管）。

### 7.3 工具
- `tools/head_fix.py`：包级材质/贴图修正（眼图集合成、`--flat-shader 子串=shader`、`--clear-texture 名`）。
- `tools/head_compare.py`：源↔桥裁图成对拼版（剪影对齐＋同高缩放）。
- `tools/head_src_render.py`：源 `.blend` 平光渲染，透视/分辨率/FOV 可调，与桥同一取景口径。
- `tools/head_src_matviews.py`：源按材质逐个渲染，用于特征归属。
- `tools/head_patch.py`：blendshape/眼睑迁移——已标注弃用原因，勿再启用。

### 7.4 已固定的眼部参数（复现命令）

```
python tools\head_fix.py --bundle out\scratch\hanabi_head01_orig.unity3d --out out\scratch\hanabi_head.unity3d ^
  --eye-png out\scratch\src_tex\眼睛.png --eye-size 1024 --iris-half 0.26 --iris-offset=-0.04,0.045 ^
  --flat-shader "hitomi=lif_main_acs" --cut-eyes 32,14,0.050 --liner 10 --liner-fit poly ^
  --brow-arc 0.120,0.097,0.062,0.003,0.008
```

- `--cut-eyes 32,14,0.050`：按 32×14 mm 椭圆在脸网格上开眼孔、只删 z>0.05 的三角（包内脸本来没有眼孔）
- `--liner 10`：把开孔后的孔缘 UV 环按序描进 `cf_t_head`，得到黑眼线＋睫毛描边
- `--iris-half 0.26` / `--iris-offset=-0.04,0.045`：虹膜盘在眼贴图里的大小与位置（已按 `round41→43→44→45` 四次实拍收敛）
- `--flat-shader hitomi=lif_main_acs`：眼材质必须离开 eye 系列 shader，否则 `cf_eye_01` 不参与显示

对照图：`out/compare/round46_front_vs_source.png`（正视全脸）、`out/bridge/round45/h_eyes.png`（眼部特写）。

### 7.5 眉毛结论（四条路全已证伪）

| 方案 | 实拍 | 结果 |
|---|---|---|
| 眉材质换 `lif_main_acs` | `round49` | 眉弧变淡，更不可见 |
| 眉网格 `--shift-mesh mayuge,0.095`（z 前移 9.5 cm） | `round51` | 无变化 |
| 只留眉网格、隐藏脸 | `round52` | 额头空无一物 ⇒ 该网格不产生可见像素 |
| 按源笔画在额头 UV 盒重绘黑弧（1993 texel） | `round53` | 额头仍干净 |

包内图集与源 `脸.png` 基本一致（平均差 1.7/255、>25 差异像素 0.9%、颜色数 6643 vs 6642）⇒ 不存在 UV 错位。
**解法（已实现并实拍生效，`round54`）**：`--brow-arc Y,Z_OFF,HALF_SPAN,THICK,ARCH` —— 往 `cf_O_face` 追加左右对称的细长三角带（12 段采样、中心线 `Y+ARCH*sin(πs)`、法线 +z、UV 指向图集已知黑区 `u0.695/v0.770`），因此**不需要新材质**就渲染成黑眉。当前用值 `0.120,0.097,0.062,0.003,0.008`。
实现要点（踩过的坑，改动时勿回退）：① UnityPy 的 `read_typetree()` 会重读文件，改动只存在 `obj.data`，因此追加操作必须先把该对象的 reader 指回 `obj.data`，否则同一命令里的 `--cut-eyes` 会被回滚；② 追加的索引必须加上原顶点数偏移；③ 追加顶点的蒙皮权重**不能置零**（会蒙到骨骼原点），要从最近的原顶点继承（实测权重和 1.000）。

## 8. 交付与下一步

**桥已交付**（v17 实机验证）：零点击进 maker、隐身只留头、自适应机位、纯色背景、cmd.json 接口、头裁写盘、测毕关游戏。
**下一步**（按 §7 表可见度）：① **按源眼部层级重开杏仁形眼孔**（现眼孔是窄缝，虹膜比例再怎么调都对不上）；② 眼孔到位后把 `表情` 的黑睫环按 UV 烘进脸图集眼孔外缘；③ 重算 `cf_eye_01` 虹膜比例；④ 唇/泪滴 UV 对位。
**现场**：游戏内装 `out/scratch/hanabi_head_eye.unity3d`（4 839 917 字节，实机出图正常）；原包留档 `out/scratch/hanabi_head01_orig.unity3d`；NSFW 三插件已还原（桥接不依赖盘上隔离，见 §2）；abdata 其余零改动。