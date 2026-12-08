# 16 面部 mod 验收：游戏内非 UI 桥

**需求**：代替人工启动游戏操作，作面部 mod 制作的辅助/调试/验收工具。面部 = 脸的一切（皮肤、眼、眉、睫、睑/眼线、牙/口、妆面、默认脸型/表情态），不只是头壳。**光照不考虑；贴图、外貌必须吻合，达到视觉一致。** 验收态 = 默认角色（不涉角色卡）。**路线 = 游戏内非 UI 桥（已验证）；头/脸不在离线预览器线。**

**答案**：过往预览不一致的根因 = 离线管线未完整复现游戏面部链路（绑定/合成/妆面/眼区语义）。现路线直接取游戏自渲染的头裁图——真值即实机，同态同包下视觉一致天然成立。桥零点击、只出头裁、NSFW 隔离，误点与审查两个风险切断。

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

- **编译**：Roslyn `csc.exe`＋游戏自带 net6 门面（`dotnet\System.Private.CoreLib.dll` 等）＋interop 全套＋BepInEx/0Harmony；`artifacts/HCHeadBridge/build.ps1` 可复现。
- **运行态**：显式反射 `harmony.Patch(Type.GetType("…,Assembly-CSharp").GetMethod("Update"))` 绑 `Manager.Sound.Update`/`HumanCustom.Update`（属性式 PatchAll 对 interop 桩静默不命中）；postfix 内 `__instance` 直转 interop 类型＋泛型 API；**绝不传 net8 `System.Type`**；IL2CPP 不能 `AddComponent<托管类>`。
- **零点击进 maker**：`Manager.Game.LoadSceneAsync(HC.Scenes.CharaCustom)`；默认角色 `chaF_00`，非卡。
- **隐身白名单**：keep=11 头件 / hidden=29（`cf_O_body`/`cf_O_hara`/`o_dankon`/`o_dan_f`/`o_gomu` 等渲染器 `enabled=false`）；`_Nip`/`_Hokuro` 中性兜底。
- **换头**：裸 `AssetBundle.LoadFromFile`＋`.Cast<TextAsset>()` 取 `bo_head[845_050]`（`as` 得 null，须 Cast）；注册进**活表** `ChaListControl._table[bo_head]`（`GetCategoryInfo` 是副本）；mod 头以 **ID=845050** 键存在、不增 ordinal 计数；`fileFace.headId=845050`＋`face.ChangeHead(845050,true)`＋`Human.ReloadHead()` 生效。
- **机位（满幅保全脸）**：关制作者轨道相机 `hc.CamCtrl.enabled=false`。**头盒不可用包围盒**：`Renderer.bounds` 与 `objHeadBone` 子树都跨全身（1.94m/1.52m）→ 自适应算出 4m 远。可靠锚＝头骨 **position**：`center=objHeadBone.position+(0,0.11,0)`、名义头盒 `size=(0.20,0.30,0.22)`（高 0.30 过下巴）；`dist=max(halfV/tan(fov/2),halfH/tan(fovH/2))`、`margin=1.2`、`fov=24` → 实机 dist≈0.85m 全脸含下巴。`target`/`dist`/`fov` 可覆盖。
- **纯色背景**：`cam.clearFlags=SolidColor`＋`backgroundColor`＋`cullingMask=头层并集`（单层 1024），大厅/身体不渲染。
- **出图**：`TakeScreenshot`→`EncodeToPNG()` 写盘；**测毕 Kill 游戏并核验进程=0**。
- **NSFW 隔离在盘**：`plugins_NSFW_disabled\`＋`config_NSFW_disabled\`（Ahegao/HSceneBreastJiggle/PovX，未还原）。
- **安全口径**：执行子代理只读插件日志＋头裁图；禁全屏/全身/桌面截图；lead 不直接操作游戏。

## 3. 命令接口 cmd.json（桥 API，不限三视图）

桥每帧读 `HeadBridge_out\cmd.json`（不存在跑内置 demo）；**对象数组**按序执行（切头→静置→自适应机位→出图）；跑完 idle，**改 mtime 热重载**。字段：

| 键 | 类型/默认 | 含义 |
| --- | --- | --- |
| `head` | `default`\|`hanabi`\|整数ID | 目标头（default=0，hanabi=845050） |
| `preset` | `front`\|`side`\|`back` | 机位预设，可被 yaw/pitch 覆盖 |
| `yaw` `pitch` | 度 | 绕 target 方位角/仰角（HC 头朝 +Z） |
| `dist` | 米，0=自适应 | 相机距 target |
| `fov` | 度，0=26 | 垂直视场 |
| `target` | `[x,y,z]` | 加到自适应头盒中心的偏移 |
| `bg` | `[r,g,b(,a)]` 0–1 | 纯色背景（默认 0.5 灰） |
| `out` | 文件名 | 写到 `HeadBridge_out\` 的 PNG 名 |

示例见 `artifacts/HCHeadBridge/cmd.sample.json`；客户端 `headbridge-client.ps1` 投放 cmd＋轮询 out＋tail 日志。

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

旧三项（六件隐藏/脸 `lif_main_acs`/色槽非白）已在盘上修复。余两项盘上事实：**表情死形**（`cf_O_face` 53 通道 deltas 全 0）＋**眼睑退化**（`cf_O_eyelid` 152 顶点坍一点）；侧视轮廓单向 mod 外扩。判档现以桥图视觉为准（离线头部门禁已随预览器拆分移除）。修法 = 制作侧按原版写增量/补网格；**验收不改包**。现判决：花火头不通过。

## 7. 交付与下一步

**桥已交付**（v17 实机验证）：零点击进 maker、隐身只留头、满幅自适应机位（含下巴）、纯色背景、cmd.json 接口、头裁写盘、测毕关游戏；默认头＋hanabi 真值已获。
**下一步**：按 §4 视觉签核；可微调 side 朝向/近景。
**现场**：NSFW 保持隔离（可逆）；桥保留；abdata 零改动。