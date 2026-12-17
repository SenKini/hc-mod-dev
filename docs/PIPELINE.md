# PIPELINE：HC hardmod 制作流程

从源模型到可交付 hardmod 的最短主干。动作判据、阈值与失败模式见 `common/`、`parts/`、`preview/`。命令在仓库根执行，`$py` / `$HC` 约定见 [common/01](common/01-环境与工具链.md)。

## 0 适用与前置

- 适用 HoneyCome `hardmod`：`abdata` 放包，`abdata/list/characustom` 放列表行。HC 无 Sideloader，不读 zipmod；不新建 AssetBundle，一律复制原版包、裁依赖闭包再修改（见 [common/02](common/02-路线判定与基线对齐.md)）。
- 环境自检：`& $py -c "import UnityPy,numpy,scipy,PIL,cv2,msgpack,etcpak,mw;print(UnityPy.__version__,mw.__version__)"`；缺 `etcpak` 会静默写坏 DXT。
- 素体缓存：`& $py tools/fidelity_ops.py prepare --game $HC`（生成 `body.npz` 与 `base_runtime.npz`）。
- 重计算纪律：单域单进程串行；贴图先降采样到 2048/1024；大数组用完 `del`；Blender 不与 numpy 全量重算同跑。dense 源（>20k 顶点、多帧 delta）避免全量 M1，见 [common/14](common/14-四域验收仪器.md) §13。

## 1 路线判定

复制现成 bundle 改网格是唯一主线；新建 AB 与 KKBP 转 HC 均不成立。判定证据见 [common/02](common/02-路线判定与基线对齐.md) §1。选模板时枚举同类原版与已装 hardmod，按槽位、骨表、材质、贴图槽逐项对表（`hc_inventory.py`、`probe_cloth_bones.py`、`probe_cloth_mat.py`、`cloth_template_score.py`）。

## 2 源取证

- 导出入口：`blend_geom_export.py`（obj → npz）；`cloth_src_export.py`（服装/发/鞋：三角形、UV、材质、连通块，支持 `--arm/--straighten` 摆平手臂与 `--pose-chain/--pose-target/--pose-alpha` 摆姿势）；`head_part_export_v2.py`（头部合并导出）；`head_part_export.py`（分区源基准）。
- 只取真实几何对象，忽略刚体代理与关节 `EMPTY`；袖口、腕带等硬小件单独标记，留待细分。
- A-pose 摆平：左右臂按骨链摆成水平后导出；姿势只改姿态，不改拓扑与 UV；发件垂链先摆成下垂再导出。
- 贴图：共用图集先降采样（2048，或按件 1024），UV 不动、不重烘。

## 3 定标冻结

- 闭式相似变换 `s·A+t`：`baseline_solve.py`（固定 24 种轴/手性先验，`--loo` / `--measure` 校核）；关节锚点用 `joint_read.py` / `joint_read_blend.py` 读取 HC `cf_j_*` 与源骨点，按部位分族定标，躯干/末端/头族不互推。
- 冻结 `s/A/t` 后写入 `align.json`；此后只允许相似变换与绕关节旋转，禁止逐点推、各向异性缩放与重拟合；姿态只在验收时施加，不烘进网格。见 [common/02](common/02-路线判定与基线对齐.md) §4–§9、[common/08](common/08-通用规律与反模式.md) §4–§5。

## 4 分件整形

- 穿模回推：`cloth_chord.py`（三角形内部采样，处理顶点净零但面内弦切）；大三角细分：`glove_refine.py --levels 1`；里层让位：`cloth_inner_fit.py`（沿素体法向只收不放，叠加有符号距离，两态取紧）；层叠让位：`cloth_snap.py --over <里层> --over-gap`。
- 禁止删面；优先回推、细分、里层让位。被同件外壁完全遮住的内衬接触按隐藏接触豁免。
- 收敛目标：回源忠实 + 双面。`_Cull` 携带源 `use_backface_culling`，薄片开口壳按源设双面；禁止多轮叠局部补丁，一轮收敛后停止并保留读数。

## 5 权重

- 模板骨表原样保留，按骨名映射，禁止按序号。权重取当前素体表面最近三角形重心插值，4 槽归一；重新贴合过的壳不得沿用源权重。
- 工具：`cloth_weights.py`（躯干/裙骨）、`glove_pack.py`（手部 52 骨映射 + UV1 窄窗广播）、`sock_weights.py`（袜模板骨表）、`hair_physics.py`（发链折线投影 + 关节混合 + 链尾末节 + 离颅 clearance 门限，写后回读权重和）。
- 手部验收：每根指骨权重分布解剖合理，无整掌挂错指；指权错配 <1%，祖先回退落空为 0。

## 6 打包身份链

- 写包：服装/袜/鞋用 `cloth_build.py`（或 `hc_package.py` + `hc_write_mesh.py`）；饰品刚性件用 `acc_write_mesh.py`（按 offset 反推通道维度、清 `m_StreamData` 内联，禁复用服装写网格）；头发用 `hair_build.py`（模板必须已带 `lif_main_cloth`，裁包后重建 preload）。
- 身份五层：CAB 重打、AB 名（`m_Name` 与 `m_AssetBundleName` 等于实际相对路径）、container 键（键等于对象 `m_Name`）、prefab 名、材质/贴图名；逐层回读，主包、列表行、缩略图、预设四处互证。
- 列表行与 manifest：`hc_cloth_list.py` 生成列表行（`--no-mask` 清遮罩列，贴图 AB 列指向自身）；`hc_cloth_list` 不自动做 manifest，须用 `ab_manifest_build.py` 生成列全 mod 包的 `<add9xx>_00`，再用 `ab_list_manifest_patch.py` 把每行 `MainManifest` 指向它。
- 缩略图统一图标：`build_thumb_bundle.py --icon <统一图标> --base <唯一原版底包> --sprite ... --sprite-b ...`；同一交付内底包不可复用，容器序为 `Texture2D → Sprite`。

## 7 头部线（MMD 新源适配）

```powershell
$b -b blender/<源>_头.blend --python tools/head_src_export_v2.py -- $tmp/head/src/head_src.npz
& $py tools/head_fix.py --bundle <模板包> --out $tmp/p1.unity3d --src-face $tmp/head/src/head_src.npz [--src-face-mat "face=<材质>"]
& $py tools/head_route.py --bundle $tmp/p1.unity3d --out $tmp/p2.unity3d --weld-seams 3 --prepend-empty --hide-eye1-2 `
      --shadow-power 0 --light-cancel 1 --no-line --no-shadow-cast --disable-dupes --tex-dir $tmp/head/src/tex
& $py tools/head_expr.py --bundle $tmp/p2.unity3d --out $tmp/p3.unity3d --src $tmp/head/src/head_src.npz
```

- 导出：`head_src_export_v2.py` 合并导出，顶点序按块连续；`head_part_export.py` 输出分区源基准。
- `head_fix --src-face` 默认组名表只覆盖内置组名；新源用 `--src-face-mat` 映射或运行时补组表。
- 图集与材质：主皮肤 `lif_main_skin_head` 直出；牙/口内用平光 `lif_main_acs`，牙单独平光；眼 `lif_main_eye` 换平光；贴花槽清零。
- 表情：`head_expr` 按 `CHANNELS` 语义映射（54 通道 / 26 shapes，`index_gate` 校验键序，缺省键为 0），读回逐通道非全零。
- 颈对齐：钉领口（颈底环）→ 颈区位移调和渐隐 → 源重合顶点按簇同步位移。
- 收口：`head_container_sync.py --ab-name <相对路径> --require <名>` 同步 container 与 AB 名，再跑 `head_part_fidelity.py`（geometry/delta/attachments/intersections/layout）。

## 8 验收三线

1. 离线门禁：`& $py -m mw gate check --bundle <包>`；整目录用 `gate batch --root <交付目录> --out <out>/gate`；同时跑 `hc_validate_bundle.py`。判定 `HARD/REVIEW/PASS`，退出码 0/1/2/3。
2. 四域读数：`orig_fidelity.py --name <件> --src-... --prod-bundle <包> --body <body.npz> --base-mesh <base_runtime.npz> --out <out>`，单域单进程串行；`fidelity_tear.py` 查 M12/M13/G3。必要适配必须用 `--declare-adaptation <json>` 显式声明区域，否则 shape/stretch/texel 报假 HARD；左右分件 `component_split` 按源 pieces 数判；自交/相交按不劣于源。再跑 `& $py -m mw preview check --bundle <包> --out <out>`（默认 `game` 口径）。
3. 实机 `mw live round`：`& $py -m mw live round --cmd-json <cmd.json> --dest <out> --timeout 300`。统一 T-pose（`pose:"tpose"`）；maker 穿脱需插件重绑活 Human；`cardLoad` 只给文件名（相对 `UserData/chara/female`）；`result.json` 数组逐条覆盖只留末条，逐 seq 用 `bridge.log` 行与 PNG 清点审计；`size` 会被渲染目标上限覆盖。截图完整性核对：漏帧/多帧/空帧为 0、PNG 与 cmd 一一对应、stddev 与色彩数合理、md5 唯一、锚骨 `frame: bone 0`、可见件 `keep` 计数合理、`pose: played tpose` 无 f_pose。每轮杀进程并核 0、清 `enable.flag`。
- 口径：视觉为主、数据为辅；离线只作中间核对，交付截图用实机实拍并带源模型基准多角度对照；颜色偏差属缺陷，个案豁免须明确授权，不作通用规则。

## 9 部署与制卡

- 部署：`dist/<作者>/abdata/` 整树合并进 `<HC>/abdata/`（先备份、幂等、读回校验 md5 与 manifest 哈希）；mod 包注册到自建 `add9xx_00` manifest，列表行 Manifest 列指向它；重启游戏（HC 不热重载）。
- 制卡：角色卡 Coordinate 组是穿着、头发、饰品的唯一入口。解析容器 → 取 `Coordinate` blob → 按 `[u32 len][msgpack]` 解包 → 只改目标槽 `parts[i].id`，其余槽保持原值；饰品槽清空；整装发只挂后发时前发槽置「无」，整发挂后发槽（`HumanHair` 槽序：0=后发，1=前发）；重打包并离线回读，进游戏回存对照是否被接受。

## 10 已知工具局限速查

| 工具/现象 | 局限 | 绕法 |
| --- | --- | --- |
| `mw geom dump` | `m_IndexFormat=1`(u32) 被按 u16 误读索引 | 三角数用自写 u32 解析核对 |
| `mw preview render --fit` | 入口崩溃（`material_color` AttributeError） | 用 `--bundle` 现场解码 |
| `head_fix.py` | 默认组名表不含新源组名 | 运行时补组名或 `--src-face-mat` |
| `probe_cloth_bones.py` | 骨名含 `?` / 重名时解析异常 | 按 `body_skel.json` path-id 取值，不按名 |
| `sock_check` | 路径硬编码 | 改读入参数或复制后调整 |
| `acc_check_set.py` | 头包顶点流布局误判 FAIL（14 通道常规排列假设） | 头包以 `head_part_fidelity.py` 布局项为准 |
| `head_part delta` | 缺 keys 的旧键表致源 composite 归零 | 用完整 54 通道 / 26 shapes 键表 |
| `orig_fidelity` M4 | `new_boundary` 配对失败不等于真开口 | 看 `prod_only_edges` 与 `unpaired_edges` 拆分 |
