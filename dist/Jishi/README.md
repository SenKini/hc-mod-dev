# 基石少女（Jishi / 永恒的新生）HoneyCome hardmod 交付说明

## 1. 概述

- 角色来源：MMD 源模型「基石少女」（《明日方舟：终末地》「永恒的新生 / Timeless Nascence」，详见 `assets/icon/jishi_avatar_128.README.md`）。
- 形式：HoneyCome `hardmod`，由 `blender/基石少女/` 全部分件（头/后发/上衣/内裤/手套/袜/鞋）转换而来。
- 交付件与 ID（列表类别 / 名称）：

| 件 | ID | 列表分包 | 主包 |
|---|---:|---|---|
| 上衣 | 846010 | `list/characustom/000_846010_jishi_top.unity3d` | `chara/MOD/jishi/cloth/jishi_top01.unity3d` |
| 内裤 | 846011 | `list/characustom/000_846011_jishi_bot.unity3d` | `chara/MOD/jishi/cloth/jishi_bot01.unity3d` |
| 手套 | 846020 | `list/characustom/000_846020_jishi_gloves.unity3d` | `chara/MOD/jishi/cloth/jishi_gloves01.unity3d` |
| 袜子 | 846021 | `list/characustom/000_846021_jishi_socks.unity3d` | `chara/MOD/jishi/cloth/jishi_socks01.unity3d` |
| 鞋 | 846022 | `list/characustom/000_846022_jishi_shoes.unity3d` | `chara/MOD/jishi/cloth/jishi_shoes01.unity3d` |
| 后发 | 846041 | `list/characustom/000_846041_jishi_hair_b.unity3d` | `chara/MOD/jishi/hair/jishi_hair_b.unity3d` |
| 头 | 846050 | `list/characustom/000_846050_jishi_head01.unity3d` | `chara/MOD/jishi/head/jishi_head01.unity3d` |

- 前发槽 846040 不出行、不出包（整颗头发挂后发单槽，见 `work/jishi_hair/report.md §2`）。
- 主 manifest：`add921_00`（含 21 条 AssetBundle 路径：7 模型包 + 7 缩略图包 + 7 列表包）。
- 配套测试角色卡：`UserData/chara/female/jishi_test.png`（基于 `hanabi_full.png` 离线改写 Custom 头 ID 与 Coordinate 服装/头发槽，见 `work/deploy_card/report.md`）。

## 2. 装法 / 卸载

### 安装

1. 将 `dist/Jishi/abdata/` 整体按相对路径合并覆盖到 `D:\game_copy\HC\abdata\`（只增不删，本包 22 个源文件，部署回读 22/22 SHA1 一致）。
2. 将 `jishi_test.png`（若随附）放到 `D:\game_copy\HC\UserData\chara\female\`。
3. 重启 HoneyCome 生效。

文件清单（21 个 `.unity3d` 包 + 1 个 manifest）：

- `add921_00`（manifest）
- `chara/MOD/jishi/cloth/jishi_top01.unity3d`、`jishi_bot01.unity3d`、`jishi_gloves01.unity3d`、`jishi_socks01.unity3d`、`jishi_shoes01.unity3d`
- `chara/MOD/jishi/hair/jishi_hair_b.unity3d`
- `chara/MOD/jishi/head/jishi_head01.unity3d`
- `chara/thumb/jishi_top.unity3d`、`jishi_bot.unity3d`、`jishi_gloves.unity3d`、`jishi_socks.unity3d`、`jishi_shoes.unity3d`、`jishi_hair_b.unity3d`、`jishi_head01.unity3d`
- `list/characustom/000_846010_jishi_top.unity3d`、`000_846011_jishi_bot.unity3d`、`000_846020_jishi_gloves.unity3d`、`000_846021_jishi_socks.unity3d`、`000_846022_jishi_shoes.unity3d`、`000_846041_jishi_hair_b.unity3d`、`000_846050_jishi_head01.unity3d`

### 卸载

删除上述 `add921_00` 与 21 个 `.unity3d` 文件（以及 `UserData/chara/female/jishi_test.png`）后重启即可。本包不改动、不覆盖原版文件。

## 3. 源与定标

坐标为 HC Y-up：`p_game = s*(x,z,-y) + t`（除注明外）。

| 件 | 源规模 | s | A / t（m） | 说明 |
|---|---|---|---|---|
| 头（846050） | 13 对象 7,858 v / 10,946 t，26 表情 morph | 1.061491 | `A=[[1,0,0],[0,0,1],[0,-1,0]]`，`t=(-0.001036, -1.531443, -0.013046)` | 对齐基准头 ICP；H5 颈底环对齐身体领口（507 顶点位移，p50 10.428 mm） |
| 后发（846041） | 24,469 v / 36,223 t（`000_hair`） | 1.074695 | `t=(-0.00174349, -1.54061155, -0.03191527)` | 颅骨面 ICP，Chamfer RMS 5.83 mm；13 骨权重 + 推出净空 1.0 mm |
| 上衣（846010） | 24,185 v / 38,064 t | 1.069871 | `A=[[1,0,0],[0,0,1],[0,-1,0]]`，`t=(-0.003392, -0.071543, -0.049316)` | 9 对躯干/腿骨地标，残差 RMS 32.06 mm；颈根锚定后重算 t；末轮 `fix_parity2`（8 陷入，max 2.236 mm） |
| 内裤（846011） | 477 v / 577 t | 1.31 | `A=x,z,-y`，`t=(-0.000003, -0.286417, -0.079927)` | 腰口 `cf_s_waist02 y=1.016349` 锚定；缝线感知贴体（陷入 0，最小间隙 +2.426 mm） |
| 手套（846020） | 11,680 v / 9,004 t（右 9,565 v + 左 338 v 合并） | 闭式手长定标 | 左右各自 `t` | 左右不同款、不镜像；游戏 -X 长款+4 环，+X 袖口款；模板 52 骨（指骨 30/30） |
| 袜子（846021） | 730 v / 1,233 t（右 333 v / 左 397 v） | R 1.07692 / L 1.07977 | R `t=(0.00155,-0.01212,-0.03684)`；L `t=(-0.00131,-0.01297,-0.03551)`；`A=[[-1,0,0],[0,0,1],[0,-1,0]]` | 左右分别定标不镜像；模板 103 骨，实引 12 骨 |
| 鞋（846022） | 2,277 v / 3,636 t（右 1,161 v / 左 1,116 v） | 1.15 | `A=[[1,0,0],[0,0,1],[0,-1,0]]`，`t=(0, 0.0002024, -0.0260278)` | 平底路线（跳过 heel 两态/preset）；脚进鞋扫描 s=1.15，脚底 y=0；足/趾双骨过渡 |

## 4. 验收

- **离线门禁**：`mw gate batch --root dist\Jishi` 扫描 21 个包，HARD 总数 8，全部来自头包 `jishi_head01.unity3d` 且为惰性模板基线豁免（`work/jishi_head/h6_audit.md`：3 条小网格 layout 长度差、3 条 slotConflict、2 条非 2 的幂尺寸，与 Sparkle 花火/wip4 头包同名同证据，活性 HARD=0）。会计有效活性 HARD=0；7 个缩略图包各自 HARD=0 且列表 `list.ThumbTex` 全部 PASS。
- **四域适应区豁免**：socks 15 / shoes 10 / bot 9 / hair 11 / head 1，共 **46 个 region**（`work/accept_final/adapt_*.json`）；区外 shape_p95 均回阈值内（socks 0.526 / shoes 0.239 / bot 0.862 / hair 0.0 / head 0.0 mm）。
- **head_part_fidelity**：**PASS**（geometry/delta/attachments/intersections/layout 全 PASS；完整 26 shapes 键表，最差行差 0.0000 mm；见 `work/accept_final/verdict.md`）。
- **实机 round 8**：全机位统一 T-pose，32 张截图一一对应、漏截 0 / 多截 0 / 空帧 0；`full_tpose.png` 与 `full_front.png` md5 相同故去重，入库 **31 张**，目录 `dist/Jishi/preview/accept/`（清单见其 `MANIFEST.md`）。
- 结构校验：`hc_validate_bundle.py` 全部 OK；列表 manifest 第 33 列全为 `add921_00`；缩略图 7 包 128×128 RGBA 与图标逐像素一致。

## 5. 已知限制（不阻断）

1. 袖口内衬白面在 T-pose 间隙露出（`handR_front.png`、`full_up.png`；颜色/设计类，用户自处理）。
2. 后颈鲑红环带/头模下缘台阶（`neck_bald_back.png` 近景可见，带发机位被头发遮住）。
3. 秃头模式头顶 2 处白色三角缝（`expr_*.png` / `mouth_voa.png` 等无发近景可见，带发遮住）。
4. 后腰开衩顶部约 2 px 细条（`waist_back.png`，远景不可见）。
5. 前颈/下颌下自阴影橙色带（`neck_bald_front.png` / `neck_stock_front.png` 同见，颜色类）。
6. 手部冗余机位两张取景不全（`handL_three.png` 仅露指尖、`handR_front.png` 手掌被遮；`handL_front.png` 与 `handR_three.png` 达标）。
7. 袜口星角为源设计（非破面）。
8. 手套内衬为隐藏接触，按豁免记录；左右分件按源 pieces 判（`component_split` 与源一致，鞋/袜均为 2 件）。
9. 离线四域 fidelity 仍有 5 件 27 个未豁免 HARD 键（折痕/裂痕/自交/接缝等，见 `work/accept_final/verdict.md §4`）与 top/gloves 读数缺口，属口径/后续改进项，不阻断交付。

## 6. 图标

全套 7 件统一使用 `assets/icon/jishi_avatar_128.png`（128×128 RGBA），已生成 7 个缩略图包（`chara/thumb/jishi_*.unity3d`）并逐像素回读一致。来源、角色身份与许可限制见 `assets/icon/jishi_avatar_128.README.md`（同人素材，非商用，不随模型再分发）。

## 7. 复跑指引

- 流程文档：`docs/`（总流程 forthcoming `docs/PIPELINE.md`；分件规范在 `docs/parts/`；公共口径在 `docs/common/`）。
- 各件工序与复跑命令：`work/jishi_{probe,head,hair,top,bot,gloves,socks,shoes,thumb}/report.md`。
- 部署与测试卡：`work/deploy_card/report.md`。
- 终版验收矩阵与豁免/真缺陷账：`work/accept_final/verdict.md`。
- 实机 round 8：`work/bridge/jishi_r8_report.md`；命令文件 `work/bridge/cmd_jishi_r8.json`。
