# 预览调试器 · 账本

## 任务账本

**已知**
- 合并对象：`tools/hcr/**` 内核 + `tools/hc_equiv.py` 门禁 + `tools/hcr_iou.py` 真值三判据，以及旧预览器 `tools/cloth_preview.py`。
- 唯一入口已落地：`tools/hc_preview.py` 的 `render` / `check`，代码层 `tools/preview_{snapshot,decode,render,fit,check,truth}.py`。
- `tools/hcr_view.py` 已迁移为 `tools/preview_truth.py`（无 CLI/页面），`hcr_iou` 改导入后读数不变；`cloth_preview.py` 已删除。
- 本 worktree 现盘真值只有 `22` 一件：位置 PASS、形状 FAIL（`IoU_stroke 0.9910`、边界 p95 `3.61 px`、mismatch `1949 px`）、贴图 PASS（色度 RMS `1.31`）。
- 用户指示：新工具不做可视化页面；HTML 生成层、页面产物与 `--html` 接线已全部移除。
- 本机无 Unity Editor；渲染只能走 Python 软件光栅。

**可推导**
- `render` 只读快照，`--bundle` 先解码再渲染 ⇒ 图与门禁/真值吃同一份几何，读写同源。
- 旧预览器的 `pen verts/max/median` 与 `heat.signedDistanceM` 是同一几何的两种读数，可同页并存。

**猜测**
- 低推理执行者在 2000+ 行文件上重构易漏分支；用「一条命令实跑 + 明文退出码」当闸门，不靠自述。

**计划**
- 全部交付：T01 → T02 → T04 → T03 → T05，均 `ALI_Q-38-F`（low）；连续两次不达产即停派。
- 未提交 git（用户未授权）。

## 进度账本

| 片 | 谁 | 产出物 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| T01 统一渲染内核 | render | `tools/hc_preview.py` render、`tools/preview_{snapshot,decode,render,fit}.py`、`work/preview/render/**` | 9 条信号 lead 复核：包→四视角、六部位、四模式、fit heat `pen 0/2781`、snapshot 免开包、13 类输入 exit 3；heat 已叠素体参照 | **已验收** |
| T02 调试判决 | judge | `check`、`tools/preview_check.py`、`work/preview/check/**` | 8 条信号 lead 复核：hard HARD=2/REVIEW=2/PASS=20、review HARD=0/REVIEW=6/PASS=63、batch HARD=7、truth-22 FAIL（pos PASS/shape FAIL/tex PASS）、输入 exit 3 | **已验收** |
| T04 旧代码清理 | cleanup | 删 `cloth_preview.py`、`hcr_view.py`→`preview_truth.py`、改 `hcr_iou.py` | 7 条信号 lead 复核：旧文件已删、`tools/*.py` 旧名零命中、compile 0、hcr_iou 22 读数不变、check truth 一致、render bbox 不变 | **已验收** |
| T03 移除调试图页 | ui | 删除 `preview_html.py`/`preview_ui.py`/`work/preview/html/**`、去 `--html` | 6 条信号 lead 复核：三处不存在、tools 检索零命中、help 无 html、render bbox 不变 | **已验收** |
| T05 文档收口 | docs | C4/25/README/02/tools README/索引/账本 | 8 条信号 lead 复核：5 份活文档旧命令零命中、C4 六部位与相机/近景读数实跑、acc/hair 读数修正、`docs/08`/`14`/`C3` 旧工具名清零、链接存在 | **已验收** |