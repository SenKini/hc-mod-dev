状态：预览调试器已合并（旧 `hcr_view` / `cloth_preview` 已并入唯一入口 `tools/hc_preview.py`，活文档与索引同步为 `render` / `check`）
状态：T01–T06 已交付并验收；T02 采集链路验收（单命令 53.6 s、6 件）；`compare.py` 退出码 1（10 个字段超差）；三判据（位置 / 形状 / 贴图）6 件定稿为 1 PASS / 3 FAIL / 2 UNVERIFIABLE（`hcr_iou.py` 退出码 1），口径见 C4 §4

# 离线验证方案（HC mod：预览器判过 ⇒ 游戏内必过）

## 完成条件

1. **一条命令出判决**：`python tools/hc_equiv.py check --bundle <包> [--vanilla <原版包>]` 不启动游戏即给出 `HARD / REVIEW / PASS`，每个 PASS 项必须带依据字段（数据等价项 / 运行时对表误差项）；存在「未校验即 PASS」即视为未达成。
2. **运行时对表通过**：离线内核快照与游戏内实拍数据，在 服装 / 饰品 / 头发 三类各 ≥ 2 个样本上，顶点世界坐标 `max|Δ| ≤ 1e-4 m`、变换矩阵 `≤ 1e-5`、材质属性字典全等；任何取不到的字段必须在 C2 登记为 `UNKNOWN` 并给出替代判据，`UNKNOWN` 不得计入 PASS。
3. **负样本门禁有效**：对 5 类人为破坏（包身份重复 / 网格被改 / 材质槽与贴图错绑 / 列表主 AB 错 / 贴图格式与尺寸错）逐一构造样本，全部判 `FAIL` 且失败类型正确。
4. **预览器覆盖六类部位且渲染可控**：素体、头/脸、服装、鞋、饰品、头发各出一张同机位图（贴图来自包内，按 UV 采样），并能切 `texture / flat（纯色，可指定颜色）/ heat（距离热力）/ nofill` 四种模式与背剔除开关；有 `work/probe/` 真值时逐件按三项判据判 `PASS`/`FAIL`/`UNVERIFIABLE`：位置（包围盒中心 `|Δc| ≤ 3 px` 且尺寸比 0.97–1.03）、形状（描边归一后 `IoU_stroke ≥ 0.95` 且对称边界距离 p95 ≤ 2 px）、贴图（材质槽名/贴图槽名一致 + 颜色 RMS ≤ 12/255），渲染风格差异不算不合格。
5. **现有交付全过闸**：`dist/Sparkle_Cloth/`、`dist/Sparkle_Hair/` 资产部分全部跑门禁并归档读数；不能过的项逐条说明并改到能过。
6. **文档可复现**：`docs/25-离线验证-方案.md` 里每条命令实跑通过；`README.md`、`tools/README.md`、`docs/02-工具链与环境.md` 三处索引已同步；全库检索无「旧结论/旧命令」残留。

## 硬约束

- **日常验证不启动游戏**。游戏只在真值采集（T02）与必要标定时启动，且由脚本自己退出；每轮结束必须确认 `Get-Process HoneyCome` 为空（同时有其他 agent 在用）。
- `blender/` 只读，不删不移不覆盖；不留备份、旧版本、临时文件、被注释掉的旧代码。
- 不提交 git（用户未授权）。
- 交付物只写进本 worktree；`tools/dotnet-sdk/`、`tools/ilspy/`、`tools/nuget/` 被 gitignore、本 worktree 没有，构建时用主检出 `C:\Users\SenKini\文件\dsh_workspace\game-mod-dev\tools\` 下的同一份，不复制进 worktree。
- 安全口径：任务单、文档、提示只描述资产格式、坐标、着色器、代码与数值；测试角色用默认装束，渲染只裁件区。任何一片的执行者连续两次不达产（疑似触发厂商内容审查），停派并上报 lead，由 lead 重开会话，不在原会话重试。
- 结论必须可核对：行文里不允许「大概 / 可能 / 应该是」；每个判定项要么有证据路径，要么标 `UNKNOWN`。

## 尺子（原版实测，不可凭感觉）

- 位置：原版件在游戏内的顶点世界坐标就是唯一尺子（T02 实拍），不是"看起来对"。
- 可见性：原版件的 `renderer.enabled`、`cull`、材质 keyword、`BodyMask` 列取原版值，不从文档猜。
- 轮廓：同相机下原版件与 mod 件的投影掩膜，按包围盒中心偏移与尺寸比（位置）、描边归一后的 `IoU_stroke` 与边界 p95（形状）机验，是"位置与形状一致"唯一可机验的口径。

## 预算档

6 片（超出 2–4 片档），单片 1 执行者、15–25 次调用；T02 与 T03 互不依赖可并行，其余串行。执行者固定 `ALI_DS-41-F`（`qianwen-token-plan/deepseek-v4.1-flash-1017`，reasoning off）。

## 任务网络

- T01 游戏侧契约（无依赖）→ C1 + `work/il2cpp/`
- T02 真值采集（依赖 T01）→ `src/HC_Probe/`、`tools/probe_run.py`、`work/probe/`
- T03 离线内核（依赖 T01，与 T02 并行）→ `tools/hcr/`
- T04 门禁（AND：T02 的 `work/probe/`、T03 的 `tools/hcr/`）→ `tools/hc_equiv.py`
- T05 预览器（AND：T02 的相机与截图、T03 的快照）→ `tools/hcr_view.py`
- T06 文档与接入（AND：T02–T05 全部）→ `docs/25-离线验证-方案.md` + 三处索引

## 产出物清单

- `docs/orchestration/offline-verify/C1-游戏侧契约.md`、`work/il2cpp/**` ← T01
- `src/HC_Probe/**`、`dist/HC_Probe/**`、`tools/probe_run.py`、`work/probe/*.json`、`work/probe/*.png`、`work/probe/index.md` ← T02
- `tools/hcr/**`（含 `cli.py`、`compare.py`）、`docs/orchestration/offline-verify/C2-内核对表.md`、`work/kernel/**` ← T03
- `tools/hc_equiv.py`、`docs/orchestration/offline-verify/C3-门禁口径.md`、`work/gate/**` ← T04
- `tools/hcr_view.py`、`docs/orchestration/offline-verify/C4-预览器.md`、`work/view/**` ← T05
- `docs/25-离线验证-方案.md`、`README.md`、`tools/README.md`、`docs/02-工具链与环境.md` ← T06

## 例外登记

- 2026-12-04 19:2x｜worktree 建立在 `e0d6500`，主检出里未入库的袜子/腿型工具（`tools/sock_*.py`、`tools/leg_*.py`、`docs/24`）**不在**本 worktree；本方案不依赖它们，需要读时只读主检出，不复制。
- 2026-12-04 19:2x｜本 worktree 无 Unity Editor（`C:\Program Files\Unity\Hub\Editor` 为空），因此不采用「导入 Unity 工程渲染」路线；保真靠「实拍真值对表 + 数据等价」两条腿，渲染风格差异由用户明确允许。
- 2026-12-04 20:2x｜T02 的游戏侧运行时调试由 lead 亲自做（子会话文件策略是 workspace-write，写不了 `D:\game_copy\HC`，提权被自动拒绝）。lead 修了插件入口（`ProbePlugin`）、场景钩子、`PlayerLoop` 协程驱动（嵌套 IEnumerator 用栈推进）、`HumanComponent` 取角色、窗口尺寸归一到 1920×1080、构建时 TMP/TEMP 重定向。当时未通节点/材质落盘与截图，该两项已在 2026-12-05 10:3x 验收。
- 2026-12-04 20:4x｜C1 §1.1 的 `ChaListData` 偏移：lead 曾据 `ChaListData.cs` 片段判定原表写错并要求改；contract 用三处独立证据（`.ctor` 写入指令、`LoadListInfo` 取用指令、`il2cpp.h` 无 `_lstKeyCache`）证明原表正确，lead 的判断被推翻，按原表保留。同轮 contract 证伪了「列表是文本 JSON」的说法（183/183 全二进制，`TextAsset.get_bytes` + MemoryPack），C1 §1.5 已改。
- 2026-12-05 07:5x｜T05 收尾时 lead 直接改了两处代码（非子会话产物）：`tools/hcr_view.py` 的 `--flat-color` 原先同时染样本件与身体参照、判穿模时两色合一不可用，改为只染样本件并新增 `--flat-body-color`；`frame_of` 里调用了未定义的 `_head_bone`（潜在 `NameError`），删掉该调用后六类出图 bbox 与删前逐字节一致。C4 已按新行为与实测读数改写。
- 2026-12-05 10:3x｜T02 验收：单命令 `py tools/probe_run.py --items 22:cloth:105,840010102:cloth:105,1:accessory:122::0,121:accessory:122::0,3:hair:101,6100000:hair:102` 跑完 53.6 s，`exitPath=normal`、`processCleared=True`、`errors=0`，6 件各落 on/off JSON + on/off/solo 截图。`compare.py` 6/6 配对、退出码 1（10 个字段超差）；`hcr_iou.py check` 原始逐像素 IoU 读数 0.8617/0.5986/0.8664/0.9374/0.8309/0.6784，退出码 1；三判据结论 1 PASS / 3 FAIL / 2 UNVERIFIABLE，口径见 C4 §4.1。
