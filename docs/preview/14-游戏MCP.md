# 14 游戏 MCP

把 [13-桥接API](13-桥接API.md) 的文件桥接封成一个 **stdio MCP 服务器**，让外部 agent 用工具调用驱动游戏：启动/退出、角色卡新建与编辑、切场景、进自由H、截图。源码 `artifacts/HCHeadBridge/hc_mcp.py`（纯标准库，无第三方依赖）。

## 1. 接入

MCP 客户端配置（command 用本机 Python 启动器）：

```json
{ "mcpServers": { "hc-game": {
  "command": "py",
  "args": ["<repo>/artifacts/HCHeadBridge/hc_mcp.py"],
  "env": { "HC_DIR": "D:/game_copy/HC" }
} } }
```

- 传输：stdin/stdout 的 JSON-RPC（`initialize` / `tools/list` / `tools/call`），日志走 stderr。
- `HC_DIR` 缺省 `D:\game_copy\HC`；产物目录 `<HC_DIR>\BepInEx\plugins\HeadBridge_out`。
- 服务器**不自动启动游戏**；先 `game_launch`。门控三选一（`-hcbridge` / `HCBRIDGE=1` / `enable.flag`）由 `game_launch` 写 `enable.flag` 满足。

## 2. 工具一览

| 工具 | 参数 | 作用 |
| --- | --- | --- |
| `game_status` | — | 进程数、`enable.flag`、最近一条 `result.json` |
| `game_launch` | `timeout` | 写门控→启动→等日志 `ALL DONE` 基线→返回 |
| `game_kill` | — | taskkill + 删 `enable.flag` + 核对进程数 0 |
| `game_send` | `commands[]`,`timeout` | 原样下发命令数组，按 seq 等回执 |
| `game_round` | `commands[]`,`dest` | 下发并把 PNG/日志收到 `dest` |
| `card_new` | `sex` | 新建默认角色 |
| `card_save` | `path` | 保存角色卡（相对 `UserData`） |
| `card_load` | `path` | 加载角色卡 |
| `card_info` | — | 读 `Parameter` 快照 |
| `card_edit` | `lastname`,`firstname`,`personality` | 改角色信息 |
| `scene_enter` | `scene` | `maker`/`freeh`/`title` |
| `freeh_start` | `card`,`map`,`male` | 进自由H并开局（自动按需先切 freeh；`male` 不给则自动取第一张男卡） |
| `screenshot` | `out`,`w`,`h`,`frame` | 截图（`frame:0` 拍游戏当前画面/UI） |

返回统一为 `{ok, results[], pngs[], log_tail}`；`results` 是本轮各命令的 `result.json` 回执。

## 3. 回执协议

每条命令处理完，插件写 `result.json`：`{seq,i,out,ok,scene,card,errors,ts,pos,hstate}`。服务器按 **seq 累积**等到本轮全部命令回执（不是只数 PNG），纯动作命令（`shot:0`）也有回执。`scene` 标明命令执行时所在场景，`card` 是卡操作时的字段快照；H 开局后 `pos` 是女角色世界坐标、`hstate` 一行给出 `ccFem`（局内换人面板长度）等状态，**验收开局是否真的摆好位只看这两个字段 + `nsfwFiltered`，不需要看图**。

## 4. 口径与坑

- **启动判据用日志基线**：`game_launch` 记录启动前 `bridge.log` 行数，只认其后新出现的 `ALL DONE`，避免读到上一轮旧标记误判就绪。
- **角色卡 sex 不能 null**：`SaveCharaFile`/`LoadCharaFile` 的 `Nullable<byte>` 传 null 会 NRE，服务器统一传卡内 `Parameter.sex`。
- **自由H开局**：`PngFemales` 保持管理器预分配长度（2 格）只填 `[0]`，`PngMale` **必须给真实男卡路径**（空串 / 不给都会让男角色加载不完，`StartAnim` 与 `_chaChoice.Init` 全体不跑，角色停在 `________Stashing` 的 `(0,0,0)`）；调 `LoadHScene()` 而不是裸 `LoadSceneAsync(HScene)`（无限加载）；不 patch `H.HScene.Update`（挂起 H 加载）；已在 freeh 不重复切（竞态）；**不要模拟点 FreeH 的开局按钮**（它 `await` 地图面板的 `ScrollData`，无真人点选时永不返回；插件里该路线已删）。详见 13-桥接API §3b。
- **测毕必杀**：`game_kill` 后核对进程数 0、`enable.flag` 已删，避免门控残留让下次启动自动生效。
- **NSFW**：H 场景强制过滤，服务器不暴露任何生殖/乳首部件的可见性开关。

## 5. 头发验色的标准动作

1. 进 H 后对插件发 `hfix` 落槽位 + `hairtex:1` 转储绑定；
2. 同一机位拍两张：`anchorRend=hair_f_o_*` + `showRend=hair_o_*`（有头发），再 `hideRend=hair_o_*`（没头发）；
3. 两张求差得到头发像素掩膜，掩膜内取"有头发"那张的平均 RGB —— 这就是发色签名，不依赖固定裁切、不用看图；
4. 与 bundle 内主图贴图的平均 RGB 对照，判断是"贴图没绑/绑错"还是"贴图本身就这样"。
   `hideRend` 是粘性的，恢复用 `showRend=<同一子串>`。
