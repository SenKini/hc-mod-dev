状态：T01–T05 已验收 由 lead 做｜等用户复核｜下一步交付

# 预览调试器：离线验证方案 × 旧预览器合二为一

## 完成条件

1. **单一入口**：`tools/hc_preview.py` 提供 `render` 与 `check` 两个子命令。`render` 支持三种输入（`--bundle` / `--snapshot` / `--fit + --body`）、六类部位（body/head/cloth/shoes/acc/hair）、四种模式（texture/flat/heat/nofill）、`--cull back|off`、`--xray`、`--camera`、`--size`、近景视角；`--bundle` 一条命令直接出图，不再要求先跑独立 `export`。全部命令退出码 0（输入错误 3）。
2. **渲染只读快照**：出图阶段只吃快照 JSON（`--bundle` 允许先解码成快照再渲染）；贴图逐像素按 UV 采样、z 缓冲遮挡；缺几何/UV/贴图/相机时落 `UNRULEABLE` 或退出码 3，不用占位色、不猜索引。
3. **旧预览器能力不丢**：`--fit <npz|json> --body <npz>` 路径保留旧预览器的 body+件叠加、材质色、贴图、热力（素体皮肤色 + 件热力同图）与 `pen verts / max / median sd` 有符号距离读数；摆姿（`--pose`）与 align/s/t 入参按旧调用形状兼容。
4. **一次调试出判决**：`check` 对单包/整目录给出与 `tools/hc_equiv.py` 同源的 `HARD / REVIEW / PASS` 逐行证据，并在有 `work/probe/` 真值时按 C4 §4.1 出位置/形状/贴图三判据；写 `debug.json`；退出码 0 PASS / 1 HARD 或 FAIL / 2 REVIEW 或 UNVERIFIABLE / 3 输入错误。同一输入下读数与 `hc_equiv`、`hcr_iou` 一致，不新增判据、不降阈值。
5. **无可视化页面**：按用户指示，交付只走 CLI + PNG + 侧记 JSON；不得保留 HTML/浏览器页面、`preview_html.py`、`preview_ui.py`、`--html` 参数或页面产物。
6. **旧物清零**：删除 `tools/cloth_preview.py`；`tools/hcr_view.py` 迁移为真值渲染后端 `tools/preview_truth.py`（无 CLI/export 入口、无 `hcr_view.py` 残留）；`tools/hcr_iou.py` 改导入后读数零变化；活文档与索引（`docs/25`、`C4`、`tools/README.md`、`docs/02`、根 `README.md`）同步为唯一新命令；全库检索无旧命令残留（历史任务单与账本记录除外）。
7. **可复现**：新文档里的每条命令本 worktree 实跑通过；读数带路径。

## 硬约束

- 只在 `tool` worktree 内改；不启动游戏、不写 `D:\game_copy\HC`；`blender/` 只读。
- 不提交 git（用户未授权）。
- 不留备份、旧文件、`.bak`、被注释掉的旧实现；新旧预览器不并存。
- 画面只含件区与必要的素体/头参照，不出现整身画面。
- 渲染阶段禁止另立第二套顶点通道表；解码复用 `tools/hcr/**` 或新模块已有的唯一实现。
- 判据只沿用 C3 门禁口径与 C4 §4.1 三判据；不新增阈值、不把 `UNVERIFIABLE` 折成 `PASS`。
- 执行者固定 `ALI_Q-38-F`（`qianwen-token-plan/qwen3.8-flash`，reasoning low）。同一片连续两次不达产即停派上报（疑似厂商内容审查禁用会话），由 lead 重开会话，不在原会话重试。

## 范围界定

- 「新离线验证方案」= `tools/hcr/**` 内核 + `tools/hc_equiv.py` 门禁 + `tools/hcr_iou.py` 真值三判据 + `tools/hcr_view.py` 预览器。
- 「旧预览器」= `tools/cloth_preview.py`（docs/02 与 docs/24 称「衣装预览器」）。
- 两类合并为 `tools/hc_preview.py`（预览调试器）；`cloth_preview.py` 删除，`hcr_view.py` 的库函数迁移为 `preview_truth.py`（供 `hcr_iou` 的真值出图，不再有独立 CLI）。
- `tools/acc_view.py`、`glove_view.py`、`hair_view.py`、`fit_view.py`、主检出未入库的 `tex_render.py` 是分线专用渲染器，不在本次「旧预览器」范围；新工具不复制它们的主检出未入库实现。

## 预算档

5 片串行（T01 → T02 → T04 → T03 → T05），每片 1 执行者、12–25 次调用。无并行点：T02 依赖 T01 的渲染/快照接口，T04 依赖 T01–T02，T03（移除页面）依赖 T04 避免同文件并发，T05 依赖全部落地。

## 任务网络

- T01 统一渲染内核（无依赖）→ `tools/hc_preview.py render`、`work/preview/render/**`
- T02 调试判决（依赖 T01）→ `check`、`work/preview/check/**`
- T04 旧代码清理（依赖 T01、T02）→ 删 `cloth_preview.py`、迁 `hcr_view.py` → `preview_truth.py`、改 `hcr_iou.py`
- T03 移除调试图页（依赖 T01、T02、T04）→ 删 `preview_html.py`/`preview_ui.py`/页面产物、去 `--html`
- T05 文档收口（依赖 T01–T04）→ C4/25/README/索引/账本

## 产出物清单

- `tools/hc_preview.py`、`tools/preview_{snapshot,decode,render,fit,check}.py` ← T01/T02
- `work/preview/render/**`、`work/preview/check/**` ← T01/T02
- 删除 `tools/cloth_preview.py`、`tools/hcr_view.py`；新增 `tools/preview_truth.py`；改 `tools/hcr_iou.py` ← T04
- 删除 `tools/preview_html.py`、`tools/preview_ui.py`、`work/preview/html/**` ← T03
- `docs/orchestration/offline-verify/C4-预览器.md`（改写为预览调试器口径）、`docs/25-离线验证-方案.md`、`tools/README.md`、`docs/02-工具链与环境.md`、`README.md`、`docs/orchestration/offline-verify/plan.md`、`ledger.md` ← T05

## 例外登记

- 2026-12-05 14:1x｜用户明确「新工具不需要可视化页面」：原 T03 的 HTML 调试图页撤销，改为移除页面与接线；截图、`preview_html.py`、`preview_ui.py` 一并删除，不留空壳参数。
- 2026-12-05 13:2x｜主检出未入库的袜子线 `docs/24-袜子mod.md`、`tools/tex_render.py` 不在本 worktree；`docs/24` 仍写 `cloth_preview.py` 命令，待袜子线合并时改用新工具，本 worktree 不跨分支改。
- 2026-12-05 13:2x｜`tools/hcr_view.py export --all-sites` 原实现抛 `TypeError: index_tris() takes 1 positional argument but 2 were given`（同名函数两处定义冲突）。T01 的新解码已一条命令从包出图；T04 迁移时不得把该缺陷带进 `preview_truth.py`。
- 2026-12-05 12:4x｜本 worktree 的 `work/probe/on|off/` 现在只保留 `22` 一件真值（六件采集的截图与 JSON 已不在盘上）；验收以本轮 `hcr_iou` 对 22 的实跑读数为基线（位置 PASS、形状 FAIL、贴图 PASS，edgeP95 3.61 px），C4 §4.1 的六件表是历史记录，不当作可复算基线。
- 2026-12-05 13:2x｜历史任务单 `docs/orchestration/offline-verify/T05-预览器.md` 与旧账本行是当时记录，保留原文；活文档（C4/25/README/索引）必须全部指向新工具。
- 2026-12-05 13:4x｜`tools/hcr_view.py` 不是简单删除：`hcr_iou` 的真值出图仍要它的几何补齐、真值相机、遮挡与贴图采样函数；因此迁移为 `preview_truth.py` 并去掉 CLI，用户面只剩 `hc_preview`。这是内部后端，不是第二个预览器入口。