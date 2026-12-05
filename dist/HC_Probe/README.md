# HC_Probe —— HoneyCome 运行时真值采集插件

在捏人界面里对单件（衣服 / 头发 / 饰品）做「不穿 → 穿」两次应用，落运行时快照（JSON）与同机位截图（PNG）。
快照 schema 见 `docs/orchestration/offline-verify/C1-游戏侧契约.md` §5。

## 安装

把 `BepInEx/plugins/HC_Probe/` 整个目录拷进游戏的 `BepInEx/plugins/`。

## 运行

插件由 BepInEx 自加载（`[BepInPlugin]` 标在 `HCProbe.ProbePlugin` 上），`Load()` 里建常驻 Runner，
并注册 `SceneManager.sceneLoaded` 在每次场景加载后补建；不需要控制台手工启动。

采集由命令文件驱动：写 `BepInEx/plugins/HC_Probe/probe_cmd.json`

```json
{ "mode": "capture", "items": ["<id>:<class>:<category>:<roots+roots>:<slot>"],
  "accessorySlot": 0, "waitHumanSec": 120, "warmFrames": 6,
  "itemTimeoutSec": 120, "shotTimeoutSec": 6, "quitAfterSec": 20 }
```

- `class` ∈ `cloth` / `hair` / `accessory`
- `category`：服装 105–112（`co_top`…`co_shoes`）；头发 101–104（`bo_hair_b/f/s/o`，即 `ChangeHair` 的 kind = category−101）；饰品 122 等 `ao_*`
- `roots` 可留空（自动按换装后新增的渲染器定位件根），`slot` 是饰品槽位

Runner 每帧把状态写进 `probe_tick.txt`（`scene=` / `frame=` / `mode=`），采完写 `probe_result.json`，
产物在 `out/on/`、`out/off/`。采集期间 `Time.timeScale` 置 0 并把身体动画钉到当前 clip 的 t=0，
保证同一件的 `_on` / `_off` 是同一姿势（差分才只含件区）。

## 自动化

一条命令跑完全流程（编译 → 安装 → 启动 → 进捏人 → 采集 → 退出 → 校验）：

```
py tools/probe_run.py --items 22:cloth:105,840010102:cloth:105,1:accessory:122::0,121:accessory:122::0,3:hair:101,6100000:hair:102
```

产物落在 `work/probe/on|off/<id>.json`、`<id>_on.png`、`<id>_off.png` 与样本表 `work/probe/index.md`。

## 退出

自动化脚本在正常、超时、异常三条路径上都会结束 `HoneyCome.exe`；手工使用时随时关掉游戏即可，插件不驻留任何外部进程。