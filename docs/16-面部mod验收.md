# 16 面部 mod 验收：游戏内非 UI 桥

**需求**：代替人工启动游戏操作，作面部 mod 制作的辅助/调试/验收工具。面部 = 脸的一切（皮肤、眼、眉、睫、睑/眼线、牙/口、妆面、默认脸型/表情态），不只是头壳。**光照不考虑；贴图、外貌必须吻合，达到视觉一致。** 验收态 = 默认角色（不涉角色卡）。**路线 = 游戏内非 UI 桥（已验证）；离线预览器不在本路线。**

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
| 相机/截图 | `CameraControl_Ver2`（`SetCameraBase`/`LoadCamera`）；`ScreenshotHandlerBase.TakeScreenshot(int,int,Action<Texture2D>)`（子类 `ScreenshotHandlerURP`）；`SaveFrame.CaptureFace(Texture2D,Material)` |

## 2. 桥技术定论（实测）

- **编译**：Roslyn `csc.exe`＋游戏自带 net6 门面（`dotnet\System.Private.CoreLib.dll` 等）＋interop 全套＋BepInEx/0Harmony；`artifacts/HCHeadBridge/build.ps1` 可复现。
- **运行态**：显式反射 `harmony.Patch(Type.GetType("…,Assembly-CSharp").GetMethod("Update"))` 绑 `Manager.Sound.Update`/`HumanCustom.Update`（属性式 PatchAll 对 interop 桩静默不命中）；postfix 内 `__instance` 直转 interop 类型＋泛型 API（`FindObjectOfType<T>`/`GetComponentsInChildren<T>(bool)`）；**绝不传 net8 `System.Type`**；IL2CPP 不能 `AddComponent<托管类>`。
- **零点击进 maker**：`Manager.Game.LoadSceneAsync(HC.Scenes.CharaCustom)`；默认角色 `chaF_00`，非卡。
- **隐身白名单**：keep=11 头件 / hidden=29（`cf_O_body`/`cf_O_hara`/`o_dankon`/`o_dan_f`/`o_gomu` 等渲染器 `enabled=false`）；`_Nip`/`_Hokuro` 中性兜底。
- **出图**：`TakeScreenshot`→`Texture2D.EncodeToPNG()` 写盘；**测毕 Kill 游戏并核验进程=0**。
- **NSFW 隔离在盘**：`BepInEx\plugins_NSFW_disabled\`＋`config_NSFW_disabled\`（Ahegao/HSceneBreastJiggle/PovX 三 DLL＋三 cfg，未还原，agent 模式保持）。
- **安全口径**：执行子代理只读插件日志＋头裁图；禁全屏/全身/桌面截图；lead 不直接操作游戏。
- **换头（已打通）**：裸 `AssetBundle.LoadFromFile`＋`.Cast<TextAsset>()` 取 `bo_head[845_050]`（`as` 转换得 null，须 Cast）；注册进**活表** `ChaListControl._table[bo_head]`（`GetCategoryInfo` 返回副本、写入丢）；mod 头以 **ID=845050** 键存在、不增 ordinal 计数（count 5→5 属正常）；`fileFace.headId=845050`＋`face.ChangeHead(845050,true)`＋`Human.ReloadHead()` 直用 ID 生效（`infoHead.name=[hanabi] 花火`）。**视图**：关制作者轨道相机 `hc.CamCtrl.enabled=false`；按头骨 `objHeadBone.transform` 朝向定位 front/back/side（`d=0.62`、`fov=24`、`LookAt(头心)`）使头满幅，**替代二次裁剪**；**纯色背景**＝`cam.clearFlags=SolidColor`＋`backgroundColor`＋`cullingMask=头层并集`（实测单层 1024），大厅/身体不渲染。

## 3. 验收口径：视觉一致

- **真值**＝桥同态头裁：默认头（已获）＋hanabi 头同态（待出）；既有花火三截图（`tools/data/truth/hanabi_head/`）作交叉真值。
- **对照腿**：① hanabi 桥裁 vs 花火三截图（同包态应一致＝验桥复现力）；② hanabi 桥裁 vs 默认头桥裁（mod 差异/缺陷判别）；③ vs 源 `.blend` 设计（还原度）。
- **检查表**：皮肤贴图与烘焙妆面 / 眼白·虹膜·瞳 / 眉形·色 / 睫线 / 眼睑·眼线 / 牙·口 / 腮红·泪痣·眼影·唇色 / 件齐全 / 轮廓·脸型。逐项 一致/不一致＋一句依据。
- **任一严重不一致 = 失败**；两腿逐项一致＋视觉签核后桥取得替代资格。**mod 缺陷须如实呈现**（调试价值），不掩盖。
- 量化辅助：剪影 IoU/chamfer、分区色差，记录不判死；判档以视觉为准。

## 4. 捕获台账

| 腿 | 状态 | 路径 |
| --- | --- | --- |
| 默认头 front | 已获（整帧＋fov12 推近两版） | `tools/data/truth/default_head/front.png`；`HeadBridge_out/view_default_front.png` |
| hanabi front/side/back | 已获 | `tools/data/truth/hanabi_head/bridge_{front,side,back}.png`（游戏自渲染，与花火截图同态） |

## 5. 花火头包现状（盘上实测）

旧三项硬缺陷（六件隐藏/脸 `lif_main_acs`/色槽非白）已在盘上修复。余 `face.shapeAmp`（53 通道 deltas 全 0＝表情死形）＋`face.degen`（`cf_O_eyelid` 152 顶点坍一点）；侧视轮廓单向 mod 外扩＝mod 缺陷。修法 = 制作侧按原版写增量/补网格；**验收不改包**。现判决：花火头不通过。

## 6. 交付与下一步

**桥已交付**（运行态验证）：零点击进 maker、隐身只留头、推近、三视图、头裁写盘、测毕关游戏；**默认头＋hanabi 头真值均已获**。
**下一步**：① 按 §3 视觉签核（hanabi 桥裁 vs 花火截图＝复现力；vs 默认头＝缺陷判别）；② 视图已满幅纯底，可微调 side 朝向/近景。
**现场**：NSFW 保持隔离（可逆）；桥保留；abdata 零改动；不再启游戏。