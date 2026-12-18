# 13 桥接 API

让**游戏自己**画出你要看的那一帧：零点击进 maker、按命令数组摆机位、出 PNG、测毕杀进程。最终视觉验收统一走本篇（§14）；离线预检与诊断见 [12-离线预览器](12-离线预览器.md)。本篇只讲接口与用法（改插件源码本身的编译配方 / 注入约束 / IL2CPP 限制在 §12），面部判据表在 [26-头部-面部与头](../parts/26-头部-面部与头.md)。

## 1. 启动门控：不用就不生效

插件默认**什么也不做**。只有下面三种情形之一成立才会打补丁、才会自己进 maker：

| 触发 | 写法 |
| --- | --- |
| 命令行开关（推荐） | `HoneyCome.exe -hcbridge`（等价写法 `--hcbridge` / `-hclive`） |
| 环境变量 | `set HCBRIDGE=1` 后再启动 |
| 开关文件 | 在 `BepInEx\plugins\HeadBridge_out\` 下放一个 `enable.flag` |

三条都不满足时，`Load()` 只写一行日志 `idle: not a bridge launch ... game untouched` 就返回：不挂 Harmony、不关轨道相机、不改渲染器可见性、不动相机、不读 `cmd.json`。`python -m mw live round` 在任何退出路径都会清掉 `enable.flag`，所以手动启动不会被残留武装。

桥运行期做的改动全在**内存里**（渲染器 `enabled`、相机 TRS / `cullingMask` / `clearFlags`、blendShape 权重、姿势索引），落盘的只有 `HeadBridge_out\` 下的 PNG 与日志。插件不写游戏数据、不改 `abdata`、不改 BepInEx 配置。

## 2. 一轮的生命周期

```
启动(-hcbridge)
  └ +12s  进 maker（LoadSceneAsync CharaCustom，默认角色 chaF_00，非角色卡）
  └ step0 关掉制作者轨道相机 / 按 subject 设可见性 / 读 cmd.json（无则跑内置 demo）
  └ step1 逐条命令：换头 → 姿势 → 表情 → 面部材质键 → 重建渲染器清单 → 可见性 → 取景
  └ step2 等 3s 让重绘稳定 → 再贴一次姿势/表情（游戏每帧会盖）→ 摆机位 → 按请求 w×h 渲染 → 写 PNG → 下一条
  └ step99 空闲：cmd.json 的 mtime 变了就热重载，不需要重启游戏
```

取景截图由插件把相机渲染到请求 `w×h` 的 RenderTexture（`frame:0` 保留整屏 `ScreenCapture`，含 UI），只取相机画面，不碰桌面；落盘 PNG 尺寸与 `size` 一致，取景宽高比也按 `size` 计算。`mw live round` 收图后自动写 `round.log`（启动偏移之后的会话切片）与 `round_audit.json`（逐 `seq` 回执、PNG 存在/非空/非单色/尺寸、日志失败键），任一不过整轮返回 1。跑完由调用方杀掉进程并核对进程数为 0（`mw live round` 走 `taskkill /F /IM HoneyCome.exe`，再数一遍剩余进程）。

## 3. 命令接口 `cmd.json`

文件：`BepInEx\plugins\HeadBridge_out\cmd.json`，内容是**对象数组**，按序执行；写文件即热重载。每个键都是 **per-shot** 的：上一条命令设过的值不会漏到下一条。

### 3.1 通用

| 键 | 类型 / 默认 | 含义 |
| --- | --- | --- |
| `out` | 文件名，`shot.png` | 写到 `HeadBridge_out\` 的 PNG 名 |
| `size` | `[w,h]` 或 `[n]`，`512` | 输出分辨率；取景宽高比与落盘 PNG 尺寸均按它（`[768,1024]` 出竖构图全身）；`frame:0` 抓整屏时按屏幕尺寸 |
| `bg` | `[r,g,b(,a)]` 0–1，0.5 灰 | 纯色背景；`cullingMask` 同步收到"只画人" |
| `head` | `default`\|`<注册别名>`\|整数 ID | 目标头：`default` = 原版头（id 0）；别名 = 插件内置注册过的某角色头（读它的列表行把交付头挂进游戏，见 `HeadBridgePlugin.cs` 的注册函数）；整数 = 直接给该头的列表 ID |
| `subject` | `head`\|`body`\|`full`，`head` | 可见性范围，见 §4 |

### 3.2 机位

| 键 | 类型 / 默认 | 含义 |
| --- | --- | --- |
| `part` | 见 §5；空 = `subject` 为 body 时 `torso`、否则 `head` | 取景部位（挂在哪根骨上、名义盒多大） |
| `dir` | `front`\|`back`\|`left`\|`right`\|`up`\|`down`\|`three`\|度数 | 六个方向（`up` / `down` 是俯视 / 仰视）；也可直接给 yaw 度数 |
| `side` | `L`\|`R`，`L` | `part` 成对时取哪一侧 |
| `anchor` | 骨骼名 | 直接指定锚骨，压过 `part` |
| `box` | `[x,y,z]` 米 | 覆盖名义盒的某一维（0 = 用名义值） |
| `zoom` | 倍数，1 | 乘在自动距离上（`0.7` 拉近、`1.3` 拉远） |
| `dist` | 米，0 = 自动 | 直接指定相机距离，压过 `zoom` |
| `fov` | 度，24 | 垂直视场 |
| `yaw` `pitch` | 度 | 直接给方位 / 仰角，压过 `dir` 的对应分量（可以只覆盖一个） |
| `roll` | 度，0 | 画面滚转（人像可用） |
| `margin` | 系数，1.2 | 自动取景的留白系数 |
| `target` | `[x,y,z]` 米 | 加在锚点上的世界偏移（最终兜底手段） |
| `preset` | `front`\|`side`\|`back` | 旧接口，等价于 `dir` 的三种写法 |

自动距离的算法：

```
halfV = max(size.y, size.z) * margin / 2      halfH = max(size.x, size.z) * margin / 2
dist  = max(halfV / tan(fov/2), halfH / tan(fovH/2)) * zoom
pos   = target + dist * (cos(pitch)sin(yaw), sin(pitch), cos(pitch)cos(yaw))
```

### 3.3 可见性

| 键 | 类型 / 默认 | 含义 |
| --- | --- | --- |
| `nsfw` | 1 | body 模式下过滤 §4 的 NSFW 件；`0` 关掉过滤 |
| `hide` | 逗号分隔的名字片段 | 强制隐藏匹配的渲染器（如 `hide: "cf_O_hair,o_sk"`） |
| `show` | 同上 | 强制显示，**优先级高于 `hide` 与 `nsfw`** |

### 3.4 表情与姿势

| 键 | 类型 / 默认 | 含义 |
| --- | --- | --- |
| `expr` | 预设名 | `neutral`/`smile`/`smile_cl`/`close`(=`blink`,`eye_close`)/`open`/`angry`/`sad`/`heart`/`serious`/`pout`/`kiss`；解析成一组「通道片段=权重」并粘住（见 §7） |
| `exprSet` | `"通道=权重;通道=权重"` | 直接写 blendshape 权重（0–100，通道名按子串匹配），可与 `expr` 混用，`bs:` 前缀可省略 |
| `exprDump` | 1 | 落一份通道表：`Pattern` 类型成员 + 每个面部网格的 blendshape 全名与当前权重 |
| `exprMap` | 1 | 逐个调用 `ChangeEyesPtn/ChangeMouthPtn/ChangeEyebrowPtn(i)` 并读回权重，用来标定"图案索引→通道" |
| `pose` | `default`\|`tpose` | **只有这两档**：`tpose` = 游戏姿势列表最后一项（索引 110），`default` = 索引 0（进来时的站姿）。别的值在 `python -m mw live` 侧就被拒（见 §8） |
| `poseDump` | 1 | 落姿势底账：`PoseList` 数量与前 / 中 / 末三条目（`Bundle :: Asset :: State`）、角色上的 Animator；`2` 加 animator / 字段深挖，`3` 再枚举角色层级上所有名字带 pose 的成员 |

### 3.5 诊断

| 键 | 含义 |
| --- | --- |
| `probe` | 1 = 在 `HeadBridge_out\facts.txt` 落一份现场事实：每个渲染器的名字 / 类型 / 层 / 初始可见性 / 材质、脸部各网格的 blendshape 全名、`cf_*` 骨名清单、`HumanCustom`/`Human`/face/姿势相关类型的成员表；同时把 `fbsCtrl`（`ILLGames.Unity.FaceBlendShape`）的成员表和角色上的 Animator 写进 `bridge.log` |
| `skinSave` | `皮肤 RT 名.png`：把 live 的 RenderTexture 落盘（走 `TryCast<RenderTexture>` + `ReadPixels`）。判"当前脸的 albedo 到底是什么"的第一证据；例：`skinSave: "rt_face.png"` → `HeadBridge_out\rt_face.png`，日志 `skinsave wrote rt_face.png 1024x1024 ... how=readpixels` |
| `probeStr` | `"bundle|asset;bundle|asset"`：逐条查 `ListInfoBase.IsSuccess` 与 `sibFace` 的 `type/sex/initEnd/keys`，用来判"资产名在容器里能不能 Load 到" |
| `meshDump` | 渲染器名子串（取遍历到的第一个命中 SkinnedMeshRenderer），落该网格文本：头行 `mesh <名> verts N tris M mode <baked\|bind>`，随后 `matrix` / `root` 与逐行 `v x,y,z` / `t a b c` |
| `meshBaked` | 默认 `1`：`BakeMesh`（当前姿势的蒙皮结果）；`0`：`sharedMesh`（绑定姿势）。烘焙失败记 `meshDump bake FAIL ... -> bind` 且 mode 为 `bind(bakefail)` |
| `meshFile` | 落盘文件名，默认 `mesh_<渲染器名>.txt`，写到 `HeadBridge_out\`；成功日志 `meshDump -> <文件> verts=N tris=M mode=baked` |
| `createChara` | `"<headId>"`：调游戏自己的 `LoadChara` 全量重建 Human（副作用：表情重置为闭眼；dump 目标失效） |

`meshDump` 每条命令只导出一个渲染器；件与素体分别发命令，每条仍需 `shot: 1` 与 `out`。导出前用 `pose` / `cloth` / `cstate` 固定同一状态，`mode` 必须为 `baked`；`meshDump: no human` / `meshDump: miss <子串>` 表示未导出。运行时贴合与覆盖复核见 [common/14 §4](../common/14-四域验收仪器.md)。

`facts.txt` 是**改代码前先看事实**的入口：骨名、渲染器名、blendshape 名、姿势控制器类型都以它为准，不靠猜。

### 3.6 面部材质键

`makeup`、`eyebrow*`、`eyeline*`、`pupil*`、`white*`、`matWhite`/`matR..B`/`matProps`/`matFloats`、`faceTexBlack`、`inkTex*`、`skin*`、`eyeDump`/`skinDump`/`faceDump` 等——语义见 [26-头部-面部与头](../parts/26-头部-面部与头.md) §2–§3，本篇不重复。

### 3.7 服装：穿着 / 半脱 / 材质试改

服装件不能像头部那样靠 `head` 切；要**按列表行穿**、**按状态位切**，材质改动还得限定到某个渲染器。这一组命令都是 per-shot，且只作用于**当前穿着**的件。

| 键 | 类型 / 默认 | 含义 |
| --- | --- | --- |
| `cloth` | `"top:<行id>,bot:<行id>"` | 按列表行穿衣服：`<槽>:<行 id>`，槽名 `top`/`bot`/`bra`/`shorts`/`gloves`/`panst`/`socks`/`shoes`，值 `-1` = 脱掉。走游戏自己的 `ChangeClothes*`，等价于在 maker 里点那件。**注意**：maker 内 `HumanCustom.Human` 在 `LoadCharaFile` 后失效（见 §13.4）；视觉验收需插件 v85+ 重绑活 Human，旧插件下 maker 里只做数据层断言 |
| `clothPath` | `reload` | 穿不上时的备选路径：`reload` = 重读 coordinate（`ReloadCoordinate`）再把 `cloth` 的槽逐个套上 |
| `cstate` | `"top:half"`、`"all:clothing"` | 驱动 `ChaFileDefine.ClothesState`：`clothing`(=`0`，全着衣) / `half`(=`1`，半脱) / `naked`(=`2`，脱掉)；`all` / `*` 走 `SetClothesStateAll`，日志回读 `GetClothesStateType` |
| `clothRend` | 名字子串，如 `o_cf_top_parker01` | 把下面三个键的改动**只**限到名字含该子串的渲染器；不给 = 全身上所有穿着材质（会误伤内衣） |
| `clothMat` | `"_RimLight=1;_BumpMapScale=1.8"` | 对穿着材质设 float（`;` 分隔）；材质上没有该属性会静默跳过，日志 `floatSets=N` 报实际改到几处 |
| `clothTex` | `"_Normal_map=C:/x.png;_Detail_mask_01=C:/y.png"` | 对穿着材质换贴图，png 现场读入 |
| `clothTexLinear` | 0 | `1` = 换进去的贴图按**线性**导入（法线 / 遮罩必须 1，albedo 用 0），否则颜色通道会被当 sRGB 反 gamma 一次 |
| `shaderDump` | 1 | 把穿着材质的 shader 属性表落日志：`props=N keywords=[...]` 加逐条 `prop 名 f=值` / `TEX=名/宽x高`。**改材质前先跑它**——属性名以它为准（例：`lif_main_cloth` 有 `_BumpMapScale`、没有 `_Smoothness`） |
| `dumpTypes` / `liveDump` | 类型名或字段名 | 枚举 `Append`/`Change` 系列成员、或把某个 live 对象的字段打出来 |
| `scene` | `maker`/`freeh`/`title` | 切场景（`Manager.Game.LoadSceneAsync`，等场景就绪再回执） |
| `hstart` / `hmap` / `hmale` | 卡路径 / int / 男卡路径 | 自由H开局：填 `HSceneManager.PngFemales[0]`+`PngMale`+`MapID` 调 `LoadHScene()`；`hmap` 默认 0，`hmale` 不给则自动取 `UserData/chara/male` 第一张 |
| `cardNew` | 1 | 新建默认角色（`HumanData` 重置） |
| `cardLoad` / `cardSave` | 卡路径 | 加载（`LoadCharaFile`，Edit flags）/ 保存（`SaveCharaFile`，目录相对 `UserData`）。`cardLoad` 路径只给相对 `UserData/chara/female` 的**文件名**（如 `<卡名>.png`）：插件基址已含 `chara/female/`，给全相对路径会二次拼接失败 |
| `cardEdit` | `"姓,名,性格"` | 改 `Parameter`（性格 -1 = 不改） |
| `cardInfo` | 1 | 把 `Parameter` 快照写进 `result.json` 的 `card` |
| `shot` | 0 | 0 = 只做动作不截图（纯场景 / 卡操作） |
| `frame` | 0 | 0 = 不架相机、保留游戏当前画面（拍 UI） |
| `hideRend` / `showRend` | 名字子串串 | 按名子串强制禁用 / 恢复渲染器（sticky，每帧重贴）；逐件隔离爆面 / 配件来源 |

口径提醒：

- `clothMat` 改的是**运行时材质实例**，只活在当前进程里，下次启动即失效；判"该不该写进包"用它做 A/B，定稿必须回写 bundle。
- 同一轮的每张图都从**上一张留下的状态**继续（衣服穿着不脱），要对照就得显式给每张图写好 `cloth` / `cstate`。
- 服装件的 `nsfw` 过滤照常生效（§4）。半脱态会**露内衣**，这是游戏自己的内衣件，不是被过滤掉的件。

## 3b. 场景控制、角色卡与机器回执

- **全局驱动**：`Manager.Sound.Update` 的 postfix 驱动 `GlobalTick`，maker 之外（title / freeh / hscene）也能跑队列；maker 内仍由 `HumanCustom.Update` 驱动。切场景用 step 97 挂起队列、`WaitScene` 轮询就绪（90s 超时写错误回执）。
- **`result.json`**：每条命令处理完写 `{seq,i,out,ok,scene,card,errors,ts,pos,hstate}`；数组**逐条覆盖、只留末条**（不是累积历史）。逐 `seq` 审计用 `mw live round` 产出的 `round.log` 切片与 `round_audit.json`（或 `bridge.log` 行 + PNG 清点）。`scene`∈maker/freeh/hscene/title/boot/…；`card` 是卡操作时的 `Parameter` 快照；`errors` 收集命令级异常；H 场景下 `pos` = 女角色 0 号的世界坐标、`hstate` = 一行 H 运行时状态（`mode/modeCtrl/ccFem/cf0/ft0/cm0`…），**不看图也能判定开局是否真的摆好位**。**外部工具按 `seq` 等回执，不要只数 PNG**。
- **非 maker 截图**：`ShootCam` 优先 `ScreenCapture.CaptureScreenshotAsTexture()`（含 UI），失败回退 `camera.Render`+`ReadPixels`；`frame:0` 保留游戏相机，适合拍 FreeH / 标题界面。
- **角色卡 API 口径**：`SaveCharaFile`/`LoadCharaFile` 的 `Nullable<byte> sex` **不能传 null**（会 NRE），传卡内 `Parameter.sex`（女=1）；路径相对 `UserData`（`UserData/chara/female`）。
- **自由H开局坑**（三条都会让角色停在原点，且**都不报错**）：
  1. `PngFemales` 要保持管理器预分配的长度（女角色 2 格），只写 `[0]`、其余留空串。建成 1 长度数组会让 `HScene.Start()` 越界，协程直接中止。
  2. `PngMale` 必须是**真实存在的男卡**。留空串男角色永远加载不完 → `SetStartAnimationInfo`/`StartAnim`/`ChangeModeCtrl`/`HSceneSpriteChaChoice.Init` 一个都不跑，`_chaFemales[0]` 停在 `________Stashing` 下 `(0,0,0)`、`_chaChoice._females` 为 null。
  3. 用 `LoadHScene()`（它做 H 资源表初始化，**裸 `LoadSceneAsync(HScene)` 会无限加载**）；**不要 Harmony-patch `H.HScene.Update`**（会让 H 场景加载挂起）；已在 freeh 时不要再发 `scene:freeh`（重复加载竞态）。

  就绪判据见 `WaitScene`：`Females[0]` 非空 **且** `_chaChoice._females.Length>0` **且** 世界坐标非零（25s 兜底），否则回执会拍到"角色还没摆位"的瞬间。
- **不要走 FreeH 的 UI 开局**：`_btnStart.onClick` 处理器 `await` 地图选择面板（`MapSelectUI`）给出的 `ScrollData`，而 `_scrollData` 在没有人真的点选地图时恒为 null（`_isMapLoadEnd=False`），异步链永不续跑；`CharaInfoItem.Entry()` 能把卡选中（卡的 `FullPath` 形如 `D:/.../HoneyCome_Data/../UserData/chara/female/x.png`，**按文件名匹配**才靠得住），但按钮依然不动作。开局只用管理器直连；这条 UI 模拟路线（`startui` / `click` 两个 hprobe 子模式）已从插件删除，不要再接回。
- **NSFW 过滤**：H 场景强制 `nsfw=1`，`ApplyVisibilityH` 对全场景 Renderer 按名单关生殖 / 乳首部件。

## 3c. 能力层：`python -m mw live`

桥接的 Python 侧在 `mw/bridge/`：`endpoints.py`（路径 / 门控 / 回执 / 日志）、`process.py`（起停与残留核对）、`commands.py`（键表与取值校验）、`round.py`（一轮的编排）、`driver.py`（对上层暴露的能力对象）。没有中间协议层，直接用命令行驱动：

| 子命令 | 作用 |
| --- | --- |
| `status` | 进程数 / 门控状态 / 最近一条回执 / 日志尾 |
| `launch` | 武装门控 → 起游戏 → 等 maker 就绪 |
| `kill` | `taskkill` 并核对进程数为 0，同时撤门控 |
| `send` | 投一份 cmd.json 给已在跑的游戏，按 `seq` 等回执 |
| `round` | 完整一轮：清旧图 → 起 → 出图 → 收 → 杀 |
| `card` | `new` / `save` / `load` / `info` / `edit` 角色卡 |
| `scene` / `freeh` / `shot` | 切场景 / 进自由H开局 / 按任意 cmd 键拍一张 |
| `keys` | 从 `HeadBridgePlugin.cs` 的 `ParseObj` 派生全键表（键名以它为准，不手抄） |
| `build` | 编译 `plugin/HeadBridgePlugin.cs` → `HC_HeadBridge.dll`（`--deploy` 同时覆盖游戏侧） |
| `isolate` | 成人向插件移出 / 放回 `BepInEx` 加载路径 |

`commands.py` 的 `check()` 在投命令前就挡掉非法取值——命令键写错、`pose` 写成两档之外、`dir` / `part` 拼错，都会在**启动游戏之前**报输入错误。

## 4. 可见性：`head` 与 `body`

| `subject` | 留什么 | 用在哪 |
| --- | --- | --- |
| `head`（默认） | 只留 11 类头件（`cf_O_face`/`mayuge`/`hitomi`/`eyelash`/`eyelid`/`namida`/`tooth`/`canine`/`tang*`/`nose`），其余全关 | 面部验收（[26-头部-面部与头](../parts/26-头部-面部与头.md)） |
| `body` / `full` | 把游戏自己设的可见性**原样恢复**（衣服、饰品、头发、素体都在），再按 `nsfw` / `hide` 扣掉要挡的件 | 服装 / 饰品 / 头发 / 鞋 / 整身效果 |

body 模式不是"全开"，而是**回放游戏自己的初始 `Renderer.enabled`**——没穿上的备选衣服槽、没激活的饰品挂点不会被点亮。

渲染器清单**每张图重建一次**：换头 / 换装会销毁旧件、建新件，缓存的旧列表会留一堆已销毁的引用（表现为头件全丢、`expr: no face renderers`）。重建时先把已知件还原成游戏给的状态，再重新扫描，日志 `renderer cache N -> N (headpieces=11 face=1)` 就是这一步。

body 模式的 NSFW 过滤（`nsfw=1`，默认开）按 HC 自己的渲染器名扣：

```
o_dankon  o_dan_f  o_gomu  cf_O_kokan  cf_O_ana  cf_O_bnip  cf_O_nip  cf_t_okan  (+变体)
```

命中就关掉并在日志里记账 `nsfwFiltered=...`。这是**渲染级**过滤，不是改包：正常启动游戏时这些件照样在。剩下的选择性遮挡用 `hide`（例如只要上半身就 `hide: "cf_O_leg,o_sk,cf_O_shoes"`），要看全就用 `nsfw: 0`。

## 5. 机位预设：`part` × `dir`

锚骨与名义盒（米），全部取自 HC 骨架实测：

| `part` | 锚骨 | 盒 `(x,y,z)` | 锚点偏移 | 说明 |
| --- | --- | --- | --- | --- |
| `head` | `cf_j_head` | 0.20 / 0.30 / 0.22 | +0.11 y | 满幅头含下巴 |
| `face` | `cf_j_head` | 0.17 / 0.22 / 0.18 | +0.06 y | 面部特写 |
| `neck` | `cf_j_neck` | 0.16 / 0.20 / 0.16 | +0.02 y | 颈 / 项链 / 项圈 |
| `chest` | `cf_j_spine03` | 0.40 / 0.32 / 0.30 | — | 胸 / 上衣上半 |
| `waist` | `cf_j_waist02` | 0.38 / 0.28 / 0.30 | — | 腰 / 臀 / 腰饰 |
| `torso` | `cf_j_spine03` | 0.46 / 0.66 / 0.32 | −0.17 y | 躯干整段（body 默认） |
| `arm` | `cf_j_arm00_L/R` | 0.18 / 0.36 / 0.18 | −0.14 y | 上臂 / 袖 |
| `forearm` | `cf_j_forearm01_L/R` | 0.14 / 0.30 / 0.14 | −0.12 y | 前臂 / 手套口 |
| `hand` | `cf_j_hand_L/R` | 0.11 / 0.12 / 0.16 | −0.02 y +0.02 z | 手 / 手套 |
| `finger` | `cf_j_index01_L/R` | 0.08 / 0.06 / 0.12 | +0.02 z | 指节 / 指甲 |
| `leg` | `cf_j_thigh00_L/R` | 0.22 / 0.46 / 0.24 | −0.20 y | 大腿 |
| `knee` | `cf_j_leg01_L/R` | 0.18 / 0.26 / 0.20 | — | 膝 / 袜口 |
| `shin` | `cf_j_leg01_L/R` | 0.18 / 0.38 / 0.20 | −0.18 y | 小腿 / 长袜 |
| `foot` | `cf_j_foot_L/R` | 0.11 / 0.10 / 0.27 | +0.04 z | 脚 / 鞋 |
| `toes` | `cf_j_toes_L/R` | 0.10 / 0.06 / 0.13 | +0.03 z | 脚尖 / 鞋头 |
| `full` | `cf_j_root` | 0.60 / 1.75 / 0.55 | +0.85 y | 整身 |

方向（`dir`，相机在 `+Z` 前方；角色朝 `+Z`）：

| `dir` | yaw | pitch | 画面 |
| --- | --- | --- | --- |
| `front` | 0° | +5° | 正面 |
| `back` | 180° | +5° | 背面 |
| `left` | −90° | 0° | 角色左侧（`+x` 是右手） |
| `right` | +90° | 0° | 角色右侧 |
| `up` | 0° | +78° | 俯视（看头顶 / 脚背 / 肩线） |
| `down` | 0° | −55° | 仰视（看下颌 / 鞋底 / 裙摆走向） |
| `three` | +35° | +10° | 四分之三侧 |

`head`/`face`/`chest`/`waist`/`torso`/`hand`/`foot`/`toes`/`full` 六个方向都有意义；`arm`/`forearm`/`leg`/`shin` 的上下多用来看截面对齐（袖口、袜口的环），`knee` 的上下等价于前后。

## 6. 精细调整入口

自动取景只是起点，四层覆盖按"越具体越优先"叠加：

1. `zoom` / `margin`：整档缩放与留白；
2. `box`：只改盒的某一维（比如给 `foot` 加高到 `box: [0,0.14,0]` 把鞋帮也框进来）；
3. `anchor`：换一根骨当锚（如 `anchor: "cf_j_toes_L"` 看鞋尖，或 `anchor: "cf_j_bust03_L"` 看胸）；
4. `dist`/`fov`/`yaw`/`pitch`/`roll`/`target`：完全手工，`target` 是最后的微调（世界米制偏移）。

`dir` 与 `yaw` / `pitch` 可以混用：写 `dir: front` 再写 `pitch: 20` 只覆盖仰角，保留"正面"的方位。

## 7. 表情：命名 blendshape + 每帧重贴

面部不由图案索引驱动，而是**命名 blendshape**：`cf_O_face` 有 53 条（`face.kuti_f00_egao_op` 笑、`face.eye_f00_def_cl` 闭眼…），`cf_O_eyelid` 13 条，`cf_O_mayuge` 11 条，`cf_O_namida_*` 各 8 条。桥接的做法：

1. `expr` / `exprSet` 解析成一组「通道名片段 = 权重」；
2. 立刻写一遍；
3. **同时记录这组值**，由 `FaceBlendShape.OnLateUpdate` 的 Harmony 后置补丁**每帧再写一遍**——游戏自己在 LateUpdate 里重算所有通道（眨眼、视线、口型），不补这一下，只写一次的闭眼会被它盖回去。

两个可直接用的读数：

- `smile` → `kuti_f00_egao_op=100` + `eye_f00_egao_s_op=100`（张口笑、露齿）；
- `close` → `eye_f00_def_cl=100`（上下眼睑合拢、只剩睫毛线）。

`expr: neutral` 把全部通道清零；`expr` 缺省时粘性状态被清掉（下一条命令不继承上一条的表情）。只闭一只眼用 `exprSet: "winkL=100"`（`cf_O_eyelid` 里有 `eyelid.eye_f00_winkL/winkR`）。

图案索引那条路走不通：`HumanFace.ChangeEyesPtn(int,bool)` 之类只吃索引，而 `Manager.Game+Expression+Pattern` 不是枚举（是带 `Ptn` / `Blend` 的类，名字表不暴露）。所以预设表按**通道名**写；要标定某个索引，用 `exprMap: 1` 逐个调用再把权重读回来。

## 8. 姿势：换控制器、播 state

姿势列表在 `CharacterCreation.HumanCustom.PoseList` 上，实测 **111 条**，每条是 `{Bundle, Asset, State}`：

- 索引 0 = `custom/animation/f/000.unity3d :: custom_pose_f :: f_pose_00_01`（进编辑器时的站姿）；
- 索引 110 = `craft/anime/000_00.unity3d :: tpose :: tpose`（游戏姿势列表最后一项）。

角色身上本来就有 Animator（挂在 `p_cf_jm_body_bone_00`，avatar `cf_jm_body_bone_00Avatar`）。切姿势就是把这个条目交给它：

```
anim.runtimeAnimatorController = entry.Asset    // 游戏自己的 controller
anim.Play(entry.State, 0, 0f);
anim.Update(0f);
```

| 写法 | 效果 |
| --- | --- |
| `pose: "tpose"` | 索引 110，与角色编辑器里那个 T 字逐骨一致（手臂完全水平、手指自然） |
| `pose: "default"` | 回到**进本轮时**的姿势（原样 `Play` 回去） |

**只开放这两档**。`PoseList` 里 111 条姿势插件都播得动（`poseDump` 能把它们列出来），但验收只认"原姿势"与"T-pose"：其余姿势既不是游戏原版默认态也不是 blender 原模型，拿它比出来的差异分不清是件错还是姿势错。`python -m mw live` 在投命令前就把别的值挡掉。`pose` 生效后会**保持**（游戏自己不会回弹），下一条命令不写 `pose` 就沿用。

实现上有三件事必须如此，改动时别拆：

- **不能靠 `NowPose`**：`NowPose` 与 `_nowPoseStateHash` 只是记账字段，写进去骨骼一位都不动；驱动只能走 Animator。
- **原控制器要钉住**：一换控制器，编辑器持有的 `custom_pose_f` 就会被 `Resources.UnloadUnusedAssets` 回收（它只认原生引用），`default` 再也回不去。做法是第一次换之前用一个隐藏 `Animator`（`HideAndDontSave` + `DontDestroyOnLoad`）持有它，并记下当时 state 的 `fullPathHash` 与归一化时间，`default` 时原样 `Play` 回去。代价是这个控制器驻留到进程退出。
- **同一个包只开一次**：`LoadFromFile` 对同一文件第二次返回 null（复制文件、`LoadFromMemory` 也一样，Unity 按包内容判重），所以包句柄要缓存复用。

日志里一旦出现 `pose: FALLBACK bindpose (approximation, ...)`，那张图就不能当游戏姿势用——它是按绑定姿势拼的近似，正常路径（换控制器 + 播 state）走不到这里，兜底只为不让整轮抓图因一个 pose 失败而中断。

## 9. 客户端

```powershell
$py = '<python>'            # 见 common/01
$work = '<work>'            # 过程根，默认 <仓库根>/work

# 一轮抓图：清旧图 -> 启动(-hcbridge，默认经 shell) -> 进 maker -> 投 cmd.json -> 等出齐 -> 收图 -> 杀进程
& $py -m mw live round --cmd-json <work>\bridge\cmd_<轮次>.json --dest <work>\bridge\round<N>

# 已在游戏里（带 -hcbridge 启动）：只投命令
& $py -m mw live send --cmd-json $work\bridge\cmd_<轮次>.json
```

命令文件放哪都行，`--cmd-json` 接路径（`-` 读 stdin）；`--dest` 缺省时收到 `<work>\bridge\<命令文件名>/`。全部子命令见 §3c。

**为什么默认经 shell 启动**：从被注入的环境里起的子进程会带上宿主的 `tsbx.dll`，游戏一加载就 `0xc0000005` 崩在它里面（事件查看器里能看到"错误模块 tsbx.dll"）。`explorer.exe` 走用户 shell，子进程不继承这层注入（现行 `mw live round` 默认走此路，无额外参数）；代价是 shell 没法传命令行参数，所以改用 `enable.flag` 武装，插件读过即删。脚本在**任何退出路径**都会清掉这个 flag 并核对残留进程数。

`python -m mw live send` 是轻量客户端（投命令 + 轮询出图 + tail 日志），命令样例见 `mw/bridge/plugin/cmd.sample.json`。

## 11. 故障排查

| 现象 | 先查 |
| --- | --- |
| 出图还是老样子，`cmd.json` 改了没用 | `bridge.log` 里有没有 `cmd reload N shots`；没有就是 mtime 没变或文件写坏（JSON 里对象不能嵌套） |
| 改了插件源码但行为一点没变 | 只重编没部署：`python -m mw live build --deploy` 会把 DLL 同时写到 `<work>/bridge/` 与 `<HC>/BepInEx/plugins/`；只写了前者的话游戏跑的还是旧 DLL，日志首行的 `Load ok vNN` 能看出跑的是哪个构建（见 §12） |
| 插件完全没动作 | 启动参数里有没有 `-hcbridge`；日志首行应是 `Load ok vNN active=True`（NN 为插件源码里写死的当前版本号），否则是 `idle: not a bridge launch` |
| 新加的命令字段完全无效（日志版本号也不变） | `BepInEx/plugins/` 里是不是有同一插件的第二份 DLL（如 `*.backup.dll`）：BepInEx 会加载旧那份，且不报错。备份要移出 plugins |
| 游戏一启动就退出，BepInEx 一行日志都没有 | 启动方式：直接 spawn 的子进程带 `tsbx.dll` 注入会崩；改用默认的 shell（explorer）启动 |
| 图里空无一人 | `cullingMask` 被算成 0（可见性把该层全关了）：看日志 `frame ... mask=` |
| 身体出图叠了多套衣服 | 用成了强制 `enabled=true` 的旧语义；body 模式应回放初始状态，日志 `visibility mode=body` |
| 换头后头件全丢 / `expr: no face renderers` | 渲染器缓存没重建：日志应有 `renderer cache N -> N (headpieces=11 face=1)`；没有就是跑的是旧 DLL |
| 机位跑到奇怪的地方 | 看 `frame bone=<骨名>`：`<骨名>(missing)` 说明锚骨不在这个角色上，退回了兜底位置 |
| 眼睛闭不上（嘴型却生效） | `FaceBlendShape.OnLateUpdate` 的补丁没挂上：日志要有 `patched FaceBlendShape.OnLateUpdate`；缺了就是类型没找到 |
| T-pose 没切 | `poseDump: 1` 看 `PoseList count` 与条目；日志要有 `pose: controller .../tpose.controller` + `pose: played tpose`，`PoseProbe` 的 `handL` 应在 `(-0.487, 1.245)` 这量级 |
| `pose=default` 回到 T-pose | 控制器没钉住：日志 `pose: arrived with 'custom_pose_f' ...` 后面要跟 `pose: controller pinned`；缺了就是资产被回收，`default` 只能退化成绑定姿势 |

## 12. 编译与注入约束（改插件本身前必读）

插件不是普通 BepInEx 托管插件：宿主是 IL2CPP + Il2CppInterop，编译与运行态各有一套硬约束。违反时多数表现为**静默不生效**（没日志、不报错），而不是抛异常。

### 12.1 编译配方（可复现）

`python -m mw live build` 就是完整配方，核心是**绕开 msbuild / NuGet / 工程文件**，直接调 Roslyn：

```
csc.exe /nologo /noconfig /nostdlib+ /unsafe /target:library /deterministic+ /out:HC_HeadBridge.dll /r:<每个引用> HeadBridgePlugin.cs
```

- `/noconfig /nostdlib+` 的意义：**引用表就是整个世界**，不许编译器自己带 .NET Framework 的程序集进来。
- 引用分三组：
  1. **游戏自带的 net6 门面**（`<HC>/dotnet/`：`System.Private.CoreLib.dll`、`System.Runtime.dll`、`netstandard.dll`、`System.dll`、`System.Collections.dll`、`mscorlib.dll`）——必须用游戏自己那一份，因为 Il2CppInterop 的类型身份是照它建的；
  2. **interop 全套**（`<HC>/BepInEx/interop/`：`Il2Cppmscorlib.dll`、`Il2CppSystem*.dll`、`UnityEngine*.dll`、`Assembly-CSharp.dll`、`IL.dll` 等）；
  3. **BepInEx / Harmony**（`<HC>/BepInEx/core/`：`0Harmony.dll`、`BepInEx.Core.dll`、`BepInEx.Unity.IL2CPP.dll`、`BepInEx.Unity.Common.dll`、`Il2CppInterop.Runtime.dll`、`Il2CppInterop.HarmonySupport.dll`）。
- 换机器 / 换游戏版本时，缺引用会表现为一大片 `CS0006`，所以 `build.py` 先把每个路径的存在性检查一遍并打印 `MISSING <路径>`。
- 产物要同时覆盖两处：`<work>/bridge/HC_HeadBridge.dll`（仓库侧）与 `<HC>/BepInEx/plugins/HC_HeadBridge.dll`（游戏侧）。`python -m mw live build --deploy` 一次做完两步。

### 12.2 运行态注入约束

| 约束 | 为什么 | 正确写法 |
| --- | --- | --- |
| 不能用属性式 `[HarmonyPatch]` + `PatchAll` | 对 interop 桩**静默不命中**：一句日志都没有，补丁就是没挂上 | 显式反射拿方法再 Patch：`harmony.Patch(Type.GetType("<类型>,Assembly-CSharp").GetMethod("<方法>"), postfix)`；宿主更新方法实测为 `Manager.Sound.Update` / `HumanCustom.Update` |
| 不能把 net8 的 `System.Type` 传进游戏侧 | 两套 BCL 的类型身份不互通，传过去要么运行期炸、要么静默丢 | postfix 里把 `__instance` **直转 interop 类型**，后续调泛型 API |
| **IL2CPP 下不能 `AddComponent<托管类>`** | 托管类在 il2cpp 侧没有对应类型，运行时创建不出来 | 要么拿已有的 il2cpp `MonoBehaviour` 宿主，要么把逻辑寄生在宿主更新流（Harmony postfix）里 |
| "每帧重贴"的语义要自己维持 | 游戏在 `LateUpdate` 里会重算表情 / 姿势并覆盖一次性写入 | 记录状态，在 postfix 里每帧再写一遍（见 §7） |

### 12.3 加一个开关的标准流程

1. 命令解析处加键（`ParseObj` 的 switch 加一个 `case`，`Cmd` 加字段）；
2. 消费点用它（例如 `Shoot()` 里拍摄前改 `QualitySettings` / 灯光，拍完恢复）；
3. `python -m mw live build --deploy` 重编并覆盖两边；
4. 用同一份 cmd 加新键重拍，做前后对照（例：`shadow: 0` 拍光照对照）。

漏了第 3 步的 `--deploy` 就看不到任何变化；`bridge.log` 首行的 `Load ok vNN` 可以确认跑的是哪个构建。

## 13 表情 / 头发线的取景与验色命令

### 13.1 机位：`anchorRend`（渲染器 bounds 取景）

`part` / `anchor` 走骨骼（`cf_J_Head`、`cf_j_root` …）。头和头发这类"画出来的包围盒"与骨骼枢轴并不重合，用骨骼取景会出现"头占满画幅 / 头发被裁掉"。`anchorRend:<名字子串>` 改成**从渲染器世界包围盒取景**：

| 键 | 语义 |
| --- | --- |
| `anchorRend` | 取名字含该子串、且 `enabled=true` 的渲染器里包围盒体积最大的那个，用其 `bounds.center/size` 当靶心与画幅；日志打印 `bone=rend:<子串>`，未命中打印 `anchorRend miss <子串>` |

- 命中判据只读日志里 `frame cam=... bone=rend:xxx target=... size=...`，不要凭画面判断。
- `zoom` 是**自动距离的倍数**（`dist = auto * zoom`），不是"放大倍率"；`zoom<1` 会把相机推进几何体内部，得到纯色帧。

### 13.2 验色：`hairtex`（材质绑定只读转储）

`hairtex:1` 对每个头发槽位的每个渲染器打印一行：材质名 + 主图槽（`_Create_main_texture` 等）实际绑定的 `Texture2D` 名字 / 尺寸（`null` = 空绑定，`absent` = 该材质没有这个属性）+ 颜色槽数值。

- 材质有两套命名体系：**create-main-texture 系**（`_Create_main_texture`/`_Main_color_mask`/`_Mat_cap_01..03`/`_Main_color_01..04`）与**头发 shader 系**（`_Hair_color_mask`/`_Highlight_texture`/`_md_01`/`_Color_01..04`）。前者靠贴图定色，后者靠 `_Color_01..04` 由游戏写入角色发色。
- 判断"发色不对是不是贴图没绑 / 绑错"看这一行的贴图名与尺寸，再去 bundle 里比对同名贴图的像素均值；不要用截图肉眼看颜色（不同机位 / 覆盖率会把结论带偏）。

### 13.3 头发槽位语义

`HumanHair` 的槽位是 **0 = 后发（`bo_hair_b`）、1 = 前发（`bo_hair_f`）**，与角色卡 / 坐标里"前、后"的书写顺序相反。把前发 id 写进槽 0，重建时 `ChangeHair` 会拿它去 `bo_hair_b` 查表 → 查不到 → **静默回落默认发**（表现为"头发永远是默认款"，不报错）。判别与修法：

1. 挂钩 `HumanHair.ChangeHair(bool)` 的 postfix，打印四个槽的 `id/bundleId` 与随后 `GetListInfo(cat,id)` 的结果；若出现 `bo_hair_b[<前发id>] -> null` 紧跟 `bo_hair_b[0] -> <默认名>`，即槽位反了。
2. 修法：写坐标 `Hair.parts` 时按 `HumanHair` 次序落槽（槽0←后发、槽1←前发，`id` 与 `bundleId` 同写），再 `HumanCoordinate.AssignCoordinate(Plain, coord)` + `ChangeHair(true)`；不要用 `ChangeHair(kind,id,bool)` 逐槽写。

### 13.4 maker 内的视觉验收

v85+ 插件在 `LoadCharaFile` 后重绑活 Human（`await LoadChara` 的 `UniTask<Human>` 再 `AssignCoordinate`/`Reload`/重绑骨与渲染器），可在 maker 内做服装 / 头发视觉验收（见 §3.7 `cloth` 注）。旧插件下 maker 内 `HumanCustom.Human` 处于 `_disposed`，只能做数据层断言。

## 14 统一验收出口

- 最终视觉验收统一在游戏内完成：`mw live round` 出多角度实拍，逐视角与源 `.blend` 同源渲染 / 原版同机位对照；头部与面部同样走桥接。离线 `mw preview render` 仅用于制作期预检、几何/贴图诊断与回归，不作交付签核依据。
- 机审是签核前置：`mw live round` 产出 `round.log` 与 `round_audit.json`，缺图 / 空白图 / PNG 尺寸与 `size` 不符 / 逐 `seq` 回执缺失或 `ok=false` / 会话日志失败键任一命中，整轮返回 1，必须先修复再签；`live verify` 另核对 `--cmd-json` 与轮次目录内 `cmd.json` 哈希一致。
- 按部位签核用 `mw live checklist --profile <名>` 生成 `mw-live-checklist/1` 检查表，逐项填 `verdict`（`pass` / `fail` / `na`）+ `reason` + `views`（必须是本轮有效 PNG）；再用 `mw live verify --profile <名>` 汇总机审、机位/状态覆盖、检查表、基线与运行时证据、门禁豁免，写 `mw-live-accept/1` 验收记录并绑定各输入 SHA-256。`--profile`：`top` / `bottom` / `gloves` / `socks` / `shoes` / `hair` / `accessory` / `head`（profile 定义在 `mw/live/profiles.py`）。
- 运行时几何复核在同一轮桥接里取：`meshDump` 写 `meshBaked:1`，`runtime_fit_audit` / `garment_coverage_audit` 判贴合与覆盖（[common/14 §4.1–§4.2](../common/14-四域验收仪器.md)）；对 `top / bottom / gloves / socks / shoes` 这四个需要基线/运行时证据的 profile，`live verify` 要求 `fidelity.json` 基线 `is_runtime=true` 且非 `fallback`、`runtime_fit` 全 `mode=baked`、`coverage` 带参考件并有 front/back 的 `ref_cover_body_px`。
- 与游戏无关的门仍离线：包结构 / 列表 / 缩略图门禁走 `mw gate batch --json <gate.json>` 与交付校验脚本；每条 REVIEW 必须用 `mw gate waive` 按包 SHA-256 结构化豁免（运行期关键键不得 `design` 豁免，须给 `live-round` / `mesh-dump` / `tool-output` 证据并绑定 SHA-256），`live verify` 同时校验门禁与豁免；真值三判据走 `mw iou`；拟合阶段直接对未打包几何出 `heat` / `flat` / `texture` / `nofill` 诊断图。
- 验收姿态仅限 `default` / `tpose`（鞋另含静置 / 高跟两态）；动态、物理摆动与其他姿势不在机审内，写进交付说明的已知限制。视觉与数据冲突时以游戏内多角度实拍为准（[common/14 §8.1](../common/14-四域验收仪器.md)）。

```powershell
& $py -m mw live round --cmd-json <work>\bridge\cmd_<轮次>.json --dest <work>\bridge\round<N>
& $py -m mw live checklist --profile <部位> --out <work>\bridge\round<N>\checklist.json
& $py -m mw gate batch --root <交付目录> --json <work>\bridge\round<N>\gate.json
& $py -m mw gate waive --gate <work>\bridge\round<N>\gate.json --template <work>\bridge\round<N>\waivers.json
# 填完检查表与豁免后：
& $py -m mw live verify --cmd-json <cmd> --round <work>\bridge\round<N> --profile <部位> `
       --checklist <checklist.json> --gate <gate.json> --waiver <waivers.json> `
       --asset <交付包> --out <work>\bridge\round<N>\acceptance.json
# top / bottom / gloves / socks / shoes 另加：
#   --fidelity <fidelity.json> --runtime-fit <runtime_fit.json> --coverage <coverage.json>
```
