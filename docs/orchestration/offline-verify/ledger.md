# 离线验证 · 账本

## 任务账本

**已知**（来自本 worktree 内已入库文档与游戏目录实测）
- HC = Unity 2021.3.14f1 / IL2CPP / BepInEx 6，`D:\game_copy\HC` v2.0.7；`BepInEx/interop/Assembly-CSharp.dll` 与 `HoneyCome_Data/il2cpp_data/Metadata/global-metadata.dat` 都在，可反编译。
- 现有验收是「离线数值 + 透视渲染」（`docs/12`），并已多次出现离线全绿、游戏内错（`docs/16 §12.8/§12.9`、`docs/19 §5`、`docs/23`）。
- 界面自动化齐备（`tools/hc_ops.py` / `hc_ui.py` / `hc_cc.py`，`docs/21`），可在无人值守下进捏人并截图。
- 本机无 Unity Editor（`Unity\Hub\Editor` 为空），无法走「导入 Unity 工程渲染」路线。
- 插件构建链在 `src/HC_Heelz` 已跑通（net6.0 + interop），可用。

**待查**
- 游戏侧「列表 → AB 加载 → prefab 实例化 → 骨骼绑定 → 材质/贴图 → 可见性」的确切调用链与字段（T01）。
- 动态骨（`DynamicBone`）与描边/透明排序在离线侧的可证边界（T03/T05）。

**可推导**
- 只要 mod 与它对标的原版件在「快照」上等价，游戏侧行为即等价（同一输入同一代码路径）。
- 同相机投影轮廓一致 ⇒ 位置/尺寸/遮挡关系一致（渲染风格差异不影响轮廓）。

**猜测**
- HC 的 `ChaCustom` 与 KKS/KK 同源，链路上有可复用的社区结论；但结论一律以本地反编译为准。

**计划**
- T01 → (T02 ∥ T03) → T04 → T05 → T06；每片 1 执行者，ALI_DS-41-F，reasoning off。

## 进度账本

| 片 | 谁 | 产出物 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| T01 游戏侧契约 | contract | `C1-游戏侧契约.md`（520 行）、`work/il2cpp/` | 四条链 + 类::方法 出处 + schema + 失败模式 17 条 | 已验收 |
| T02 真值采集 | in-game-probe → probe2 | `src/HC_Probe/`、`tools/probe_run.py`、`work/probe/**` | 单命令跑完 + 进程清空 + ≥6 样本 + on/off 截图 | **已验收**：单命令 53.6 s，`exitPath=normal`、`processCleared=True`、`errors=0`，游戏进程退出 0；6 件各 on/off JSON + on/off/solo 截图 |
| T03 离线内核 | kernel | `tools/hcr/`（9 模块）、`C2-内核对表.md`、`work/kernel/*.json` | schema 对齐 + selftest 9/9 + compare 出表 | 已验收（6 件快照；`compare.py` 6/6 配对、退出码 1、10 个字段超差） |
| T04 门禁 | gate | `tools/hc_equiv.py`、`C3-门禁口径.md`、`work/gate/**` | 5 类负样本判 FAIL + 原版件判 PASS | 已验收（neg 13/13；原版 top HARD=0；dist 27 包 HARD=7，均为真实 Sprite 未登记缺陷） |
| T05 预览器 | view → c4 → iou3 | `tools/hcr_view.py`、`C4-预览器.md`、`work/view/**`（`--scenes --sweep` 168 张 + compare 对照图）、`tools/hcr_iou.py` | 六类部位 + 四模式 + 三判据（位置 / 形状 / 贴图） | 已验收（出图 168 张、`unruleable=0`、退出码 0，逐像素 z 缓冲遮挡生效；三判据 1 PASS / 3 FAIL / 2 UNVERIFIABLE、退出码 1，口径见 C4 §4.1） |
| T06 文档与接入 | docs | `docs/25-离线验证-方案.md`、`README.md`、`tools/README.md`、`docs/02` | 命令实跑 + 无旧结论残留 | 已验收 |
| 预览调试器合并（preview-debugger T01–T05） | docs | `tools/hc_preview.py`（`render`/`check`，含 `tools/preview_*.py`）、`tools/preview_truth.py`、删 `cloth_preview.py`/`hcr_view.py`、C4 改写为预览调试器口径、`docs/25`+索引同步 | 全部命令实跑：`render` 六部位/四模式/真值机位/近景/fit/快照 exit 0、输入错 exit 3；`check` hard exit 1（HARD=2 REVIEW=2 PASS=20）、review exit 2、truth22 exit 1（位置 PASS/形状 FAIL/贴图 PASS、边界 p95 3.61 px）、batch exit 1（HARD=7 REVIEW=20 PASS=0）、输入错 exit 3；旧命令在 5 份活文档零命中 | **已验收** |
