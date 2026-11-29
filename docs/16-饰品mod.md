# 16 · 饰品 mod 线（面具 / 发带 / 后裙 / 腰饰）

服装线的三件（上衣/内裤/手套）走的是"换网格 + 蒙皮到 `cf_*` 骨架"。饰品走另一条路：挂在角色骨架的
某个 `a_n_*` 空节点上，靠 prefab 自己的渲染器出图。其中**面具 / 发带 / 腰饰是刚性件**（`MeshFilter`，
整件跟着挂点走），**后裙是蒙皮件**（借原版配件自带的骨链 + 物理模拟，见 §12.7），
但两者都不绑身体骨——配件通道不做骨骼重定向。这条差异带来一整套不同的坑，本文按
"现象 → 为什么 → 怎么验 → 怎么修"记下来，命令可直接复算。

> 本文是**逐件日志**（读数、命令、每一次失败复盘）。要拿去做一件新配件，流程读
> [18-经验-配件挂件线的通用做法](18-经验-配件挂件线的通用做法.md)；出问题怎么查读 [17](17-经验-改包类工作的通用排障方法.md)。

交付件：`dist/Sparkle_Cloth/abdata/chara/MOD/hanabi/acc/hanabi_mask01.unity3d`（ID 845030，头饰槽，名称 `[hanabi] 花火面具`）。

---

## 1. 结论先行：饰品与服装是两条装配路线

| 项 | 服装 | 饰品 |
| --- | --- | --- |
| 网格 | `SkinnedMeshRenderer`，绑 103/151 根 `cf_*` | `MeshFilter` + `MeshRenderer`，**无骨骼** |
| 决定位置的东西 | 顶点坐标（世界）+ 权重 | 顶点坐标（**挂点局部**）+ 列表行里的挂点名 |
| 列表类别 | `co_top` / `co_bot`（39 列，5 个 AB 列） | `ao_head`（15 列，2 个 AB 列 + 一列挂点） |
| 关节跟着动吗 | 跟（权重） | 不跟（刚性），整体随挂点走 |
| 顶点通道 | 7 个（含 tangent / color / 权重） | 4 个（位置 / 法线 / 颜色 / UV0，**没有 tangent、没有权重**） |

所以**不要拿服装模板套饰品**：`hc_write_mesh.py` 按服装的通道序号取数据（2=tangent、3=color、4=uv0），
饰品的 color 正好落在序号 2，会把 tangent 写进顶点色。饰品用 `tools/acc_write_mesh.py`，通道语义显式声明、
维度从模板 offset 反推。

## 2. 列表行：15 列，第 8 列是挂点

`ao_head[845_030]`（cat=122）实测列集：

```
cols = [26, 27, 58, 42, 33, 31, 32, 57, 25, 67, 68, 109, 110, 111, 137]
        ID  kind 保 名称 清单 MainAB MainData 挂点 保留 ThumbAB ThumbTex 选项×3 保留
```

- **第 57 列（挂点）决定它长在哪**。全库 525 条 `ao_head` 行的分布：`a_n_head` 355、`a_n_headtop` 136、
  `a_n_headside` 15、耳环 16、其余 4。面具要的是 `a_n_head`（额头—太阳穴那一带，原版"一本角"用的也是它）。
- 挂点写错不会报错，只会**位置整体偏**——上一版把网格按 `a_n_headtop`（头顶）的局部坐标系烘，而列表行写的是
  `a_n_head`，结果面具浮在头顶上方 10 cm 处。这是本次返工的直接原因。
- `MainData` 必须等于包里 prefab 的 GameObject 名（本次 `p_acs_head_nurse1`）；改模板就要跟着改。
- 单元格仍然必须是字符串（和服装线同一条红线，见 [08](08-流程-服装.md) §6）。

## 3. 模板：要挑"主贴图真的绑着东西"的那个

面具需要 `_Main_texture` 采样自己的贴图。第一版模板挑的是 `ao_head_00` 里的 `p_acs_head_tuno00`（原版"一本角"）：

```
_Main_texture:  PathID 0（空）
_Main_color_mask: 'red' 4×4     ← 唯一那张贴图是颜色遮罩，不是主图
```

结果只能拿到一色纯色。换成 `chara/ao_head_010_00.unity3d`（护士帽，`p_acs_head_nurse1`）后一次到位：

| 槽 | 模板里的贴图 | 本次写入 |
| --- | --- | --- |
| `_Main_texture` | `t_acs_head_nurse1_t` 1024² DXT1 | 面具烘焙图 256² RGBA32 |
| `_Main_color_mask` | `t_acs_head_nurse1_mc` 512² | 纯红 `FF0000`（全部落 Color01，默认白 ⇒ 不改色） |
| `_Detail_mask_01/02` | 512² ×2 | 纯黑（不出描边/发光） |
| `_Normal` | 512² DXT5 | 平坦法线 `8080FF` |
| `_Lamp` | `jm_lamp_05` 1024² | 保留模板的（卡通渐变靠它） |

模板的 `_Matcaponoff = 0`、`_Matcap_mask` 为空，所以不用再关 matcap；如果换的模板带 matcap 且它的
`_Matcap_mask` 与 `_Main_color_mask` 指向同一张贴图，两者没法分别替换——要么换模板，要么新增一张贴图对象改 PPtr。

## 4. 顶点流：只改 `m_DataSize` 不生效

饰品的网格顶点数据是**外置流**：

```
m_DataSize: 空
m_StreamData: {path: 'archive:/CAB-xxx/CAB-xxx.resS', offset: 4543920, size: 26464}
```

`size / vertexCount = 26464 / 827 = 32` 字节，正好是 `pos(12) + normal(8) + color(8) + uv0(4)`。

**现象**：把新顶点写进 `m_DataSize`、`m_VertexCount` 也改了，进游戏还是旧形状（或直接看不见）。
**为什么**：Unity 只要 `m_StreamData.path` 非空就按流去读，内联缓冲区被忽略。
**怎么修**：写网格时**清空流指针**（`path=""`, `offset=0`, `size=0`）改用内联数据——`acc_write_mesh.py` 默认这么做。
**怎么验**：写完从包里 dump 回来，顶点数/包围盒要与 fit json 一致；`m_StreamData.path` 为空。

## 5. 通道维度：UnityPy 会把打包法线读成 52

```
ch1 {'format': 1, 'dimension': 52, 'offset': 12}   ← 实际是 4×Float16 = 8 字节
ch2 {'format': 1, 'dimension': 4,  'offset': 20}
ch4 {'format': 1, 'dimension': 2,  'offset': 28}
```

**为什么**：`dimension` 是个打包字段，常规值 1~4；这里读出来的 52 不能直接拿去算 stride（会算成 128 字节/顶点，
`struct.pack_into` 直接抛"expected 52 items"）。
**怎么修**：**以 offset 为准**反推维度——同一段流里相邻 offset 之差 ÷ 格式字节数；单流时最后一个通道用 `stride - offset`。
`acc_write_mesh.py` 和 `geom_dump.py` 都按这个来（`geom_dump` 原来在这里崩，已修）。

**反推必须按 stream 分组**：一条网格可以有 2~3 段顶点流（发型就是 3 段：`pos/normal/color` | `uv0/uv1` | `weights/indices`，
各段首尾相接、段间 16 字节对齐）。跨流把 offset 混在一起排序，会把位置通道从 3 维算成 1 维，
`geom_dump` 于是把发型 dump 成 ±1 的一坨垃圾（看着像"外置流解不了"，其实数据就在包里）。
现在 `norm_channels()` 先按 `stream` 分组、组内按 offset 排序，多流时本流最后一个通道不再用总长度估算——
发型的读数恢复正常（`hair_o_b_04_00`：5106 顶点，x ±0.513、y −0.556~0.247、z −0.477~0.042）。

## 5.5 左右手性：源 → 游戏必须做一次 x 取反

这是本线**最容易悄悄错**的一步，因为它对对称件完全看不出来（上衣、内裤、头发都过）。

两套坐标系对"角色的左/右"定义是反的：

| | 源（Blender，右手系，Z-up） | 游戏（Unity，左手系，Y-up） |
| --- | --- | --- |
| 脸朝 | **−Y**（眼白质心 y=−0.038、牙齿 y=−0.053，都比头心 y=−0.005 更负） | **+Z**（脚→趾 dz=+0.100；面部中线最前点 z=+0.0999） |
| 角色的右手 | **−X** | **+X**（`cf_j_hand_R` 在 x=+0.5295，`cf_j_hand_L` 在 −0.5295） |

所以正确的轴映射是 **`(x,y,z) → (−x, z, −y)`**（det = −1，必须带镜像）：

```
源 (1,0,0)=角色左  →  游戏 (−1,0,0)=角色左  ✓
源 (0,−1,0)=脸前  →  游戏 (0,0,1)=脸前      ✓
源 (0,0,1)=上      →  游戏 (0,1,0)=上        ✓
```

- 只做 `(x,z,−y)`（det = +1，旧的服装线一直用的那个）会把整件**左右翻**。面具是单边件，一装就露馅：
  源件在角色左脸（质心 x=+0.0446），旧成品落在角色右侧。
- **镜像必须同时把三角形索引反向**（`T[:, ::-1]`）：det = −1 的变换会把缠绕方向一起翻，法向变成朝内；
  HC 的饰品 shader 单面渲染（Cull Back）时，整件会只剩背面甚至消失。
  验法：面积加权法向应当是旧版的 **x 镜像**——实测旧 `(−0.655,−0.290,−0.698)` → 新 `(+0.655,−0.290,−0.698)`；
  再按顶点看 `normal · (顶点 − 最近头皮点)`，81% 顶点为正（朝外）。
- `acc_place_mask.py` 默认带镜像，`--no-mirror-x` 保留旧行为（只有源件本身就是镜像件时才用）。

> 这条**同样适用于服装线**：上衣/内裤对称，镜像不可见；手套左右不同款（右手全长 + 左袖喇叭口），
> 若要严格对齐左右，源侧拆分也得走这套映射。见 §14 的待办。

## 6. 坐标：挂点局部，而 prefab 里还有平移和缩放

`p_acs_head_nurse1` 的节点链是：

```
p_acs_head_nurse1 (0,0,0) → nc (0,-0.005,-0.025) → N_move (0,0,0) → o_acs_head_nurse1 (scale 1.1)
```

网格顶点不是"挂点局部"，而是**这条链之后的局部**。两级都是纯平移+缩放，所以可以直接展开成一行：

```
p_anchor = 1.1 · v_mesh + nc          （nc = (0, -0.005, -0.025)）
p_head   = anchor + p_anchor          （anchor = (0, 0.1281, 0.106) 是 p 节点在头骨空间的位置）
⇒ v_mesh = (p_head − anchor − nc) / 1.1
```

`acc_write_mesh.py --node-scale 1.1 --node-offset 0,-0.005,-0.025` 就是这一步（输出的坐标已经是挂点局部）；
`acc_view.py --anchor 0,0.1281,0.106` 再把它加回头骨空间好和面部网格比。
**漏掉 `anchor` 会让面具有一半陷进头里**（实测 181/390 顶点在面部内侧、最深 88 mm）——这是本文最容易犯的算术错。

不改 prefab，保持与模板同一约定（游戏如果运行时又驱动 `nc`/`N_move`，我们的件会跟着一起动，和原版一致）。

> 另一个选择是把链上的平移/缩放清零，让"网格坐标 = 挂点坐标"。但那样就改变了原版 prefab 的约定，
> 一旦运行时对 `nc` 有写入，表现会和原版件不一致。**跟随模板约定**更安全。

## 7. UV：图集 v 向上，PNG 行向下

面具 UV 只占 `衣服.png` 右上角一小块（u 0.889~0.993、v 0.755~0.983）。直接按 UV 包围盒裁矩形会带进邻居；
按三角形重心采样时若忘了 `y=(1-v)·H`，会拿到图集**另一头**的图案——出来的图看着"像一块布"，
而不是"明显错"，很容易蒙混过关。

`acc_bake_tex.py` 做三件事：逐三角形重心采样 → 映射到 256²（边距 6 px）→ 向外膨胀 10 圈（防双线性/ mip 吃背景）。
覆盖率 64.1%（42015 px），UV 重映射到 0.023~0.977。

## 8. 摆位：三段判据，缺一段都会偏

面具是刚性件，位置只有 6 个自由度，但不能靠手感。实际用的是：

1. **配准（定朝向 + 大致位置）**：源头部（`花火1.0_Tpose_头.blend` 的脸/眉/眼材质顶点，取眼线以上）→ 游戏面部
   （`oo_base` 的 `cf_O_face`，3264 顶点）。固定旋转 `(x,y,z)→(x,z,−y)`、固定尺度 1.309893（与服装线同一角色尺度），
   只解平移，trimmed ICP（丢最差 30%）。残差：**中位 4.7 mm / p90 12.1 mm**。
2. **相对位姿归一**：HC 的头比源 MMD 头高 1.39 倍、宽 1.32 倍（不是同一个比例），配准后的件相对头部偏低。
   以头骨包围盒中心和高度为单位，把配件的相对质心归一到源件的值：源 `(−0.251, 0.599, 0.299)`
   → 归一时 `(−0.236, 0.449, 0.302)`，平移 `(−0.0039, 0.0371, -0.0007)`。
3. **间隙归一**：源件与源头的最小间隙是 **15.21 mm**（作者把它戴在头发上），归一后是 31.6 mm —— 差的那 16 mm
   就是头发体积。沿体表法向把最小间隙补回 15.21 mm（挪 16.4 mm）。

三段都留读数，任何一段写错都能在日志里看出来。**A/B 对照**（源 / 只做配准 / 三段全做）当时出过图，
随 2026-11-26 过程文件清理移除；重跑上面的命令会重新生成，判定仍以三段读数差为准，不靠看图。
（过程文件，不入库）；只做配准时面具明显偏高，三段全做后与源件的覆盖范围一致。

## 9. 成品读数（从游戏目录读回复测）

| 项 | 值 |
| --- | --- |
| 源几何 | `花火1.0_Tpose_饰品.blend` 的「花火1.0_面具」：390 顶点 / 580 三角形 / 1 材质「面具」 |
| 成品 | 390 顶点 / 580 三角形 / 面积 0.0554 m² / 顶点色白 / 无法线贴图 |
| 头骨局部包围盒 | x −0.1227~0.0221（角色左脸）、y 0.1329~0.3302、z −0.0113~0.1168（头高 0.2479，颅顶 y=0.2072） |
| 相对质心 | (−0.235, 0.585, 0.237)（源件 −0.251 / 0.599 / 0.299，单位为头高；x 为负＝角色左） |
| 到头皮间隙 | 最小 **15.21 mm**、p05 21.5 mm、中位 62.9 mm、**穿透 0 / 390** |
| 包 | 484 961 B（22 对象；主贴图 256² RGBA32；`jm_lamp_05` 走 resS） |
| 缩略图 | 93 705 B，`p_acs_head_hanabi01` 128²，底包 `chara/thumb/ao_head_010_00.unity3d`（与上衣/内裤/手套不同底包） |
| 列表行 | 1 429 B，ID 845030，挂点 `a_n_head`，MainData `p_acs_head_nurse1` |

验收脚本（读的是**游戏目录里的文件**，不是 `work/`）：

```powershell
$py = 'C:\Users\SenKini\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
& $py tools/ab/hc_validate_bundle.py 'D:\game_copy\HC\abdata\chara\MOD\hanabi\acc\hanabi_mask01.unity3d'
& $py tools/verify_acc.py         # 包结构 / 网格 / 贴图绑定 / 清单行 / 缩略图，逐项 OK（默认读游戏目录）
```

## 10. 复现（从源文件到装机）

```powershell
$py = 'C:\Users\SenKini\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'

# 1 导出源几何：头部（配准用）+ 面具（要做的件）
& 'C:\Program Files\Blender Foundation\Blender 4.2\blender.exe' -b 'blender\花火1.0_Tpose_头.blend' `
    --python tools/blend_geom_export.py -- 花火1.0_头 work/acc/head_src.npz
& 'C:\Program Files\Blender Foundation\Blender 4.2\blender.exe' -b 'blender\花火1.0_Tpose_饰品.blend' `
    --python tools/cloth_src_export.py -- 花火1.0_面具 work/acc/mask_src.json work/acc/tex

# 2 游戏侧的面部网格（配准目标）
& $py tools/geom_dump.py dump 'D:\game_copy\HC\abdata\chara\oo_base.unity3d' cf_O_face work/acc/face_game.npz

# 3 贴图：把面具 UV 那块图集烘成独立 256²
& $py tools/acc_bake_tex.py --atlas work/acc/tex/tex_00.png --src work/acc/mask_src.json `
      --out-tex work/acc/mask_tex.png --out-uv work/acc/mask_uv.json

# 4 摆位：配准 -> 相对位姿归一 -> 间隙归一，输出 a_n_head 局部坐标
& $py tools/acc_place_mask.py --src-head work/acc/head_src.npz --src-mask work/acc/mask_src.json `
      --game-face work/acc/face_game.npz --out work/acc/mask_place.json

# 5 打包：以护士帽为模板，换主图 + 颜色遮罩/细节/法线置常量
& $py tools/ab/hc_package.py bundle --in-bundle 'D:\game_copy\HC\abdata\chara\ao_head_010_00.unity3d' `
      --new-cab --ab-name 'chara/MOD/hanabi/acc/hanabi_mask01.unity3d' `
      --png-tex 't_acs_head_nurse1_t=work/acc/mask_tex.png' `
      --solid-tex 't_acs_head_nurse1_mc=FF0000' --solid-tex 't_acs_head_nurse1_md01=000000' `
      --solid-tex 't_acs_head_nurse1_md02=000000' --solid-tex 't_acs_head_nurse1_n=8080FF' `
      --rebuild-ress --out work/acc/mask_tex_bundle.unity3d

# 6 写网格（清外置流、按 offset 反推通道、按模板链换算坐标）
& $py tools/acc_write_mesh.py work/acc/mask_tex_bundle.unity3d o_acs_head_nurse1 work/acc/mask_place.json `
      work/acc/mask_build.unity3d --uv-from work/acc/mask_uv.json `
      --node-scale 1.1 --node-offset 0,-0.005,-0.025

# 7 缩略图 + 列表行
& $py tools/build_thumb_bundle.py --icon assets/icon/sparkle_avatar_1306.png --sprite p_acs_head_hanabi01 `
      --sprite-b p_acs_head_hanabi01_b --base 'D:\game_copy\HC\abdata\chara\thumb\ao_head_010_00.unity3d' `
      --ab-name 'chara/thumb/hanabi_mask01.unity3d' --out work/acc/thumb_mask01.unity3d
& $py tools/hc_cloth_list.py --base-list 'D:\game_copy\HC\abdata\list\characustom\000_02.unity3d' `
      --base-ta 'ao_head[000_02]' --copy-row 2 --id 845030 --name '[hanabi] 花火面具' `
      --main-ab 'chara/MOD/hanabi/acc/hanabi_mask01.unity3d' --main-data p_acs_head_nurse1 `
      --thumb-ab 'chara/thumb/hanabi_mask01.unity3d' --thumb-tex p_acs_head_hanabi01 `
      --template 'D:\game_copy\HC\abdata\list\characustom\000_04.unity3d' --list-name 000_845030 `
      --set 57=a_n_head --set 33=abdata --out work/acc/list_845030.unity3d
```

装机：包 → `abdata/chara/MOD/hanabi/acc/`、缩略图 → `abdata/chara/thumb/`、列表 → `abdata/list/characustom/`，
重启游戏，捏人 → 装饰 → 头 → 找 `[hanabi] 花火面具`（装饰栏在"服装"旁边，不在"服装"里）。

## 11. 坑表（饰品线，按踩中概率排序）

1. **左右手性没做 x 取反** ⇒ 单边件整件翻到脸的另一侧；对称件看不出来，所以能藏很久（本次的返工原因）。见 §5.5。
2. **镜像后没反向三角形索引** ⇒ 法向朝内、单面 shader 下只剩背面或整件消失。`T[:, ::-1]`。
3. **挂点列与坐标空间不一致** ⇒ 件整体偏移（第一次浮空 10 cm 的根因）。先定挂点，再烘坐标。
4. **模板的 `_Main_texture` 是空的** ⇒ 只会出纯色。挑模板前先打印每个贴图槽的 PPtr。
5. **顶点在外置流里** ⇒ 只改 `m_DataSize` 不生效。写完 dump 回来比对包围盒。
6. **通道序号照抄服装** ⇒ tangent 被写进顶点色（颜色被拉花）。用 `acc_write_mesh.py`。
7. **`dimension` 读成 52** ⇒ stride 算错、打包直接抛异常。以 offset 反推。
8. **UV 忘了翻 v** ⇒ 拿到图集另一头的图案，看着"像布"而不是"明显错"。
9. **缩略图与别的件共用底包** ⇒ 第二个件拒载（同一条规则，见 [15](15-经验-贴皮类服装通则.md) §10.2）。
10. **把饰品放到"服装"栏里找** ⇒ 找不到是正常的，`ao_head` 在装饰分类。
11. **多段顶点流跨流比 offset** ⇒ 维度算错、dump 出垃圾（本次把发型误判成"外置流解不了"）。反推维度前先按 stream 分组。
12. **换算坐标漏掉 `anchor`** ⇒ 件有一半陷进头里。`p_head = anchor + nc + 1.1·v`，三个量缺一不可。
13. **缩略图视角写死** ⇒ 件镜像后正面方位跟着变（yaw 45 → −45），图标会拍到背面/内壁。按面积加权法向算朝向，别抄角度。
14. **模板包里不止一件** ⇒ `ao_hair_010_00` 有 4 个网格、3 个材质。换贴图不指名材质会接到**第一个**带图的槽上
    （本次接错到 `m_acs_o_valletta01`，网格看到的还是原贴图）；写网格/验收不指名网格会改到/量到别的件。
    `acc_attach_tex.py --material` + `acc_write_mesh.py <meshName>` + `verify_acc.py --mesh` 三处都要点名。
15. **`MeshRenderer` 上没有 `m_Mesh`** ⇒ 刚性件的网格在同一个 GameObject 的 `MeshFilter` 上，材质在 `MeshRenderer` 上。
    按 "renderer.m_Mesh == mesh" 去找材质永远找不到（验收里表现为 `_Main_texture -> None`）。要经 GameObject 串起来。
16. **拿挂点局部坐标去比素体** ⇒ 间隙读数全错（`acc_place_body.py` 犯过：报 +0.18 m，实际是 −0.03 m）。
    算间隙前先把 `P + anchor` 换回世界。
17. **节点链里藏着旋转** ⇒ `o_acs_body_megami00` 相对挂点绕 Y 转了 180°，不预补偿整件会前后颠倒（后裙已改挂腰部，不再用这个模板）。
    写网格前把 `网格→挂点` 的局部 TRS 全打出来（本文 §12 的"节点链"列），别默认是单位矩阵。
18. **贴图岛只覆盖 8~15% 时留黑底** ⇒ mip 生成会把黑色平均进边缘，成品看着像"脏边"。`acc_bake_tex.py --fill-bg`
    用最近岛色铺满背景。
19. **贴图格式跟着模板走是个陷阱** ⇒ 模板的 `_Main_texture` 是 DXT5（fmt 12），`Texture2D.set_image`
    会照这个格式去压，DXT/BC 分支要 etcpak 编码器；缺编码器时它会**静默**写出"长度对、内容错"的数据。
    表现：游戏里一件纯黑、只有几道红边的东西，怎么调 UV 都没用。`acc_attach_tex.py` 现在直接改 typetree、
    固定 `m_TextureFormat=4`（RGBA32）并自己按行翻转写字节，零额外依赖，写完回读逐像素比对（diff 0）。
20. **只按 UV 包围盒缩放填满正方形** ⇒ 岛是散落的（腰饰 UV 占图集 u 0.13~0.63、v 0.16~0.99），
    256² 下覆盖率只有 4%，每个岛一两个像素，mip 一生成就是黑块；而且 u/v 各缩各的还会各向异性拉伸。
    用 `--repack`：先按 UV 拓扑拆岛，再按**统一比例**密排（腰饰 75 岛 / 后裙 53 岛 / 发圈 82 岛）。
21. **缩略图渲染没补节点旋转** ⇒ `acc_icon.py` 是带 cull 的，后裙的网格节点绕 Y 180°，不补就会被当成
    "从背面看"，大片面料被剔除、图标中间是空的（看着像"裙子的布料丢了"）。`--node-rot y180`（后裙改腰部后已不需要）。
22. **服装贴图是"白底 + 图案"，颜色在颜色槽里** ⇒ 四件原模板的 `_Main_texture` 实测 **mean=255（纯白）**，
    真正的颜色来自 `_Main_color_mask` 分区（蓝=color_01 区、青=color_02 区）乘 `_Main_color_01..04`。
    把彩色图当 `_Main_texture` 塞进去，颜色会被槽色**再乘一遍**：后裙乘米黄 (0.94,0.84,0.69)、
    腰饰的青块乘 0.745 灰，平均亮度掉 **19%**，再叠 `_Shadow_power=1` 就是用户看到的"发黑"。
    修法 `acc_flat_material.py`：槽色全白、`_Matcaponoff=0`、`_Shadow_power=0.5`，mask 换 8×8 纯蓝。
23. **同槽两件互斥** ⇒ `ao_waist` 一次只能穿一件。后裙和腰饰都做进腰饰槽后，玩家只能二选一；
    要同时穿得把其中一件放回 `ao_body`，但那槽的节点链绕 Y 180°，还得补旋转，反而更容易错。
24. **两个 mod 抄同一个原版包** ⇒ 包的 `m_Name` / `m_AssetBundleName` / container 资源路径
    **一字不差**（后裙、腰饰都抄 `ao_waist_01`）。Unity 同一时间只允许一个同名 AB 在内存，
    第二个包加载直接失败：列表里选得中、缩略图正常、模型不出现。每件都必须 `acc_rebrand.py` 换成
    自己的 AB 名 + container 目录 + prefab 名（prefab 名 = 列表行 MainData）。
    **但只改这些还不够**——Unity 真正用来判重的是**包内 SerializedFile 的 CAB 名**
    （`CAB-<32hex>`），复制出来的包连它一起继承，于是"名字全改了还是加载失败"。
    日志原文：`The AssetBundle 'x' can't be loaded because another AssetBundle with the same
    files is already loaded`。`acc_rebrand.py` 现在内建 `acc_cab.py` 的 CAB 重命名。
    列表包同理（6 个共用 `CAB-e0cb02dc…`），见 §12.8。
25. **`ChaAccessoryComponent.rendNormal` 是空的、或指着别的 prefab 的渲染器** ⇒ 游戏按这个列表
    决定渲染谁，空了就是不渲染。它必须恰好包含本件的那一个渲染器（刚性件是 MeshRenderer、
    蒙皮件是 SMR）。验收要**按渲染器反查组件**，不能取包里最后一个 MonoBehaviour。
26. **`defColor01..04` 还是模板的颜色** ⇒ 装配时游戏会把它写回材质颜色槽，§12.6 的直通化被覆盖，
    于是"改完还是黑"。腰饰模板是 0.239 深灰、发带是青色 `(0.58,0.96,0.97)`；面具一直是白的，
    所以只有面具正常。`acc_rebrand.py` 现在顺手把四个 defColor 抹白。
27. **顶点数一变，stream 起点就不再 16 字节对齐** ⇒ 原版的 `40n / 4n / 32n`
    （位置+法线+颜色 40、UV 是 **half2 = 4**、权重 16 + 索引 uint32×4 = 32）在 1608 顶点时
    恰好都整除 16，换成 1867 顶点后 `40×1867` 不是 16 的倍数，stream1/2 起点要补 padding；
    不补的话读回时最后一条通道越界（`unpack_from requires 149376 bytes, buffer is 149360`）。
    **注意这里的 `4n`**：曾经把它记成 `8n`（误以为 UV 是 float32×2），照这个记法写出来的包
    进游戏就是 §12.9 的黑色碎块。
28. **借原版骨链做蒙皮，只核对"绑上了"，没核对"包住了"** ⇒ bindpose 的职责是让静止姿态
    原样返回，所以**静止偏差 0 和五视图正常都不能证明蒙皮对**。只要骨链的覆盖体积小于网格，
    够不到的顶点会被就近塌到中轴根骨，静止看不出来；DynamicBone 一动就整片甩开、撕成尖刺，
    拉伸到极限的三角面翻转朝内就是黑色碎面。判据要加一条分布检查：顶点到主骨距离
    （后裙第一版实测中位 137 mm、p95 281 mm，48% 顶点塌在中轴 `joint02_00` 上）。
29. **"顶点到主骨距离"只是必要不充分** ⇒ 它测的是杠杆臂，不是撕裂。真正决定撕不撕的是
    **相邻顶点是否挂在两根无父子关系的骨上**（见 §12.7 的"跨链边"）。单列骨链的顶点到主骨
    距离可以到 350 mm 却一条跨链边都没有，结构上就不会撕；三列扇形的距离只有它一半，跨链边
    却有上千条。所以判据要成对看：距离看杠杆、跨链边看能不能撕。
30. **模板包里有两套同名骨架、共用一个 mesh** ⇒ `ao_neck_01` 里 `joint01_00` 等 19 个名字
    各出现两次（两个 prefab 树各一套），SMR 也是两个、指向同一个 Mesh。按名字找骨会找到**另一套**
    上：写进去的 bindpose 与渲染器绑的那套对不上，表现为"静止偏差 0.247 m、转骨网格不动"。
    取骨必须走本 SMR 的 `m_Bones`，取渲染器必须先取 root 子树。
31. **顶点流的"声明"和"数据"必须同源，否则 Unity 读到的是错位内存** ⇒ `m_Channels` 里
    每个通道写着 `format`（0=float32、1=float16、10=uint32…），Unity **只信声明**：
    stride = Σ(dimension × 该 format 的字节数)，每段之后 16 对齐。模板的 UV 通道是
    `format=1 / dimension=2` 即 **4 字节**，如果照抄声明却按 float32×2（8 字节）写数据，
    Unity 会提前 4 字节换到下一段，**后面所有权重和索引整体错位**。判据只有一条：
    按声明推导出的总长必须等于 `len(m_DataSize)`。比"看起来对不对"可靠得多（§12.9）。
32. **模板的粒子特效会跟着骨一起被搬走** ⇒ `ao_neck_01` 在三条链的末节
    （`joint0x_03`）各挂了一个黑色雾团粒子 `ef_reaper00`，`playOnAwake`/`looping` 全开。
    骨搬到裙片中轴后，发射器就在裙摆下方持续喷黑雾，看着像"网格碎了"。只关 `m_Enabled`
    不够（粒子照样模拟），要关 GameObject 的 `m_IsActive`。判据：包里 `ef_*` 节点必须全部
    inactive——腰饰包里也藏了一个 `ef_reaper01`（§12.10）。

## 12. 另外三件（同一份 `饰品.blend`，已做）

`blender\花火1.0_Tpose_饰品.blend` 里除面具外还有三件。发带和腰饰走刚性挂件，**后裙走
原版物理骨蒙皮**（第六轮，§12.7）——同一份源、两种装配路线，差别只在"这件需不需要自己动"。
后裙的物理版来之不易：第四轮的直接蒙皮进游戏被撕成尖刺，第五轮回退刚性，第六轮靠**把骨链搬到
网格上**才做成。
发带占发饰槽，**后裙与腰饰同在腰饰槽（二选一）**；两种槽之间互不冲突，都能和面具同时穿：

| 件 | 槽（类别） | 挂点 | 模板（包 / 网格 / 材质） | 节点链 |
| --- | --- | --- | --- | --- |
| 发带（`花火1.0_发圈`） | `ao_hair` 发饰 | `a_n_head` | `ao_hair_010_00` / `o_acs_hair_tundere00` / `m_acs_hair_tundere00` | 全单位 |
| 后裙（`花火1.0_后裙`） | `ao_waist` 腰饰 | `a_n_waist` | `ao_neck_01` / `o_acs_neck_reaper00` / `m_acs_neck_reaper00` | `nc` 归零；`joint02_00..04` 搬到裙片中轴 |
| 腰饰（`花火1.0_腰饰`） | `ao_waist` 腰饰 | `a_n_waist` | `ao_waist_01` / `o_acs_waist_reaper00` / `m_acs_waist_reaper00` | `nc` 在 y 上 **−6.5 mm** |

槽位不是随便挑的：`ao_hair`（ヘアクリップ/ヘアピン）与 `ao_waist`（リボン/猫しっぽ）在
[§2](#2-列表行15-列第-8-列是挂点) 那张挂点分布里各自独立，所以**发带 + 腰饰**可以同穿。

> **后裙和腰饰都在 `ao_waist`**（用户定的：两件都属于腰部饰品），同槽互斥，游戏里只能二选一。
> 这是有意的：后裙本来就要挂在腰上，走 `ao_body`（跟随 `cf_s_spine03` 的背饰槽）时它的
> 节点链绕 Y 180°，还得额外补偿旋转，反而多一层出错面。改挂 `a_n_waist` 后两件共用
> `ao_waist_01` 模板，节点链一致、无旋转，位置和朝向都由同一个锚点决定。

### 12.1 挂点坐标怎么标定（`a_n_*` 不在同一个空间）

`oo_base.unity3d` 里 GameObject 名就是挂点名，把 Transform 链累乘到根就得到坐标——但**根的层级不同**，
所以有的落在世界空间、有的落在面部根空间、还有的落在一个 1/9.6 缩放的小 prefab 变体里：

| 挂点 | 父链终点 | 读数 | 落在哪个空间 | 怎么验证的 |
| --- | --- | --- | --- | --- |
| `a_n_head` | `p_cf_jm_head_00` | (0, 0.1281, 0.106) | 面部根（=`cf_O_face` 网格空间） | 面具摆位一次成功（[§8](#8-摆位三段判据缺一段都会偏)） |
| `a_n_waist` | `p_cf_jm_body_bone_00_low` | (0, 1.0833, 0) | 世界（= `cf_s_waist01`） | 拿原版 `o_acs_waist_belt` 反解：该处间隙中位 **+0.0008 m** |
| `a_n_back` | `p_cf_jm_body_00` | (0, 1.3060, −0.0981) | 世界（= `cf_s_spine03`） | 拿原版 `o_acs_body_megami01` 光环反解：直径 0.72 m 的环落在上背后方 |
| `a_n_hair_pin` | `p_cf_jm_head_bone_00_low` | (0, 0.0090, 0.0155) | **1/9.6 缩放的小变体** | 归一到真实头高会落到下巴前方 → **不可用**，发带改挂 `a_n_head` |

那条 "1/9.6" 是这样看出来的：`a_n_headtop` 的父链走的是 `cf_J_FaceUp_ty` local y=0.0008 的小 prefab，
而 `a_n_head` 走的是 y=0.0081 的大 prefab，两者相差 10 倍；`a_n_headtop` 在小变体里是 (0, 0.0215, 0)，
乘回去正好是颅顶 y≈0.207。**同一份 `oo_base` 里混着好几种缩放的身体 prefab**，不看清父链就会把
`a_n_hair_pin` 的 9 mm 当成真实高度。

挂点名字本身是全局按名查找的，不绑定类别：`ao_face` 的 100 多行 KK/AA2 头发就是 `attach=a_n_head`，
所以"发饰挂 `a_n_head`"是合法组合。类别只决定**槽位**和缩略图目录。

### 12.2 身体件的映射：直接用服装线标定过的 `s/t`

后裙、腰饰没有可靠的贴合面做 ICP，改用服装线已经端到端验证过的那组变换：

```
p_game = s · M · p_src + t        s = 1.309893
M = [[−1,0,0],[0,0,1],[0,−1,0]]   t = (0.000284, −0.1147, −0.028069)
```

（`M` 带 x 取反，理由见 [§5.5](#55-左右手性源--游戏必须做一次-x-取反)；服装线当时用的是不取反的版本，
上衣/内裤左右对称所以没露馅。）交叉验证：源 `頭` 骨 (0, 0.0147, 1.2002) → (0.0003, 1.4574, −0.0473)，
游戏 `cf_j_head` 是 (0, 1.4659, −0.0459)，差 8.5 mm。

摆完还要再减掉挂点、再按节点链反变换：

```
v_mesh = R⁻¹ · ( (p_game − anchor) − off ) / scale
```

`acc_place_body.py` 出 `p_game − anchor`，`acc_write_mesh.py --node-offset/--node-rot` 补后两步。

### 12.3 成品读数

| 件 | 顶点/三角形 | 贴图 | 包 / 缩略图 / 列表行 | 到身体（或头皮）的间隙 |
| --- | --- | --- | --- | --- |
| 发带 | 1039 / 906 | 512² | 1,448,152 B / 176,745 B / 1,451 B | 到头皮 min **+54.2 mm**、p05 +57.9（**给马尾留的量**，见下） |
| 后裙 | 1867 / 2440 | 1024² | 3,855,099 B / 187,361 B / 1,422 B | min **+1.3 mm**、p05 +8.2、中位 +60.9、p95 +320.7；贴面 <2 mm 的顶点 **1/1867** |
| 腰饰 | 1370 / 1400 | 512² | 1,007,431 B / 176,769 B / 1,418 B | min **+18.5 mm**、p05 +22.9、中位 +55.9；穿透 **0/1370** |

> 2026-11-24 第二轮：贴图按 UV 岛密排（`--repack`，覆盖率腰饰 4%→30%、后裙 15%→30%、发圈 9%→43%），
> 并强制 RGBA32（不再沿用模板的 DXT5 槽）。

> 2026-11-25 第三轮（**发黑的真因**）：前两轮都在改贴图，其实贴图一直是对的。HC 的服装贴图是
> **白底 + 图案**（四件原模板 `_Main_texture` 实测 mean=255），颜色由 `_Main_color_mask` 分区
> 乘 `_Main_color_01..04` 得到。我们把彩色图当 `_Main_texture` 塞进去后，颜色又被槽色乘了一遍：
> 后裙乘米黄 (0.94,0.84,0.69)、腰饰的青块乘 0.745 灰，亮度掉 19%，阴影再压一层就成了"黑"。
> 现在三件（腰饰/后裙）统一走 `acc_flat_material.py`：槽色全白、mask 换 8×8 纯蓝（整件归 color_01）、
> `_Matcaponoff=0`、`_Shadow_power=0.5`——与面具完全同构，shader 输出 = `_Main_texture`。

缩略图与图标：四件统一用 `assets/icon/sparkle_avatar_1306.png`（128²、带 alpha），
`build_thumb_bundle.py` 打成各自的 sprite，`acc_icon.py` 只在这张图换掉之前用过。

> **后裙挂在腰上**（`a_n_waist`），从腰垂到膝，背面是完整裙片 + 腰带。正面走光少是设计
> （原件的后衩），`preview/后裙_五视.png` 第 4 格是背面。


发带那 54 mm 不是浮空：源件是**双马尾根部的两条飘带**，本来就要绕着一束头发。
素头渲染时看着像两根天线，叠上 `hanabi_hair_b` 就正好卡在两个马尾根部
（`preview/发带_五视.png` 就是带发渲染的）。

### 12.4 复现

```powershell
$py = '<工作区解释器>'
# 源几何（三件一起导）
foreach ($n in '发圈','后裙','腰饰') {
  & $py tools/cloth_src_export.py "花火1.0_$n" "work/acc2/${n}_src.json" "work/acc2/tex_$n"
}
# 摆位：发带走头部配准，另两件走服装线 s/t
& $py tools/acc_place_mask.py --src-head work/acc/head_src.npz --src-mask work/acc2/发圈_src.json `
      --game-face work/acc/face_game.npz --out work/acc2/发圈_place.json `
      --anchor 0,0.1281,0.106 --no-nudge
& $py tools/acc_place_body.py --src work/acc2/后裙_src.json --t 0.000284,-0.1147,-0.028069 `
      --anchor 0,1.3060,-0.0981 --body work/verify/body.npz --out work/acc2/后裙_place.json
& $py tools/acc_place_body.py --src work/acc2/腰饰_src.json --t 0.000284,-0.1147,-0.028069 `
      --anchor 0,1.0833,0 --body work/verify/body.npz --out work/acc2/腰饰_place.json
# 贴图 / 网格 / 图标 / 缩略图 / 列表行
& $py tools/acc_bake_tex.py --atlas work/acc2/tex_后裙/tex_00.png --src work/acc2/后裙_src.json `
      --out-tex work/acc2/后裙_tex.png --out-uv work/acc2/后裙_uv.json --size 1024 --repack --fill-bg
# 后裙（物理骨版，§12.7）：模板换成 ao_neck_01
# 先跑扫描器，看模板骨链的覆盖分布和包围盒，别凭"看着像"选模板
& $py tools/acc_skirt_scan.py --only ao_neck_01 --glob chara/ao_neck_01.unity3d
# 搬骨 + 单列蒙皮。--uv-from 不能省：place json 里的 uv0 是全 0，贴图会全采样到 (0,0)
& $py tools/acc_rig_skirt2.py --template 'D:/game_copy/HC/abdata/chara/ao_neck_01.unity3d' `
      --prefab p_acs_neck_reaper00 --fit work/acc2/后裙_place_waist.json `
      --uv-from work/acc2/后裙_uv.json --chains joint01,joint02,joint03 --mode single `
      --out work/acc2/后裙_phys.unity3d `
      --ab-name chara/MOD/hanabi/acc/hanabi_backskirt02.unity3d `
      --prefab-new p_acs_waist_hanabi03 `
      --container-dir assets/illgames/assetbundle/chara_jm/acessory/mod/hanabi_backskirt02
& $py tools/acc_attach_tex.py --bundle work/acc2/后裙_phys.unity3d --png work/acc2/后裙_tex.png `
      --material m_acs_neck_reaper00 --size 1024 --out work/acc2/后裙_phys_tex.unity3d
& $py tools/acc_attach_tex.py --bundle work/acc2/后裙_phys_tex.unity3d --png work/acc2/pure_blue.png `
      --material m_acs_neck_reaper00 --prop _Main_color_mask --out work/acc2/后裙_phys_mask.unity3d
& $py tools/acc_flat_material.py work/acc2/后裙_phys_mask.unity3d --material m_acs_neck_reaper00 `
      work/acc2/后裙_phys_flat.unity3d
# 换身份（两次改名：先从模板名改到临时名，再改到最终名，避免包内残留模板 prefab 名）
& $py tools/acc_rebrand.py --bundle work/acc2/后裙_phys_flat.unity3d `
      --out work/acc2/后裙_phys_final.unity3d `
      --ab-name chara/MOD/hanabi/acc/hanabi_backskirt01.unity3d `
      --prefab p_acs_waist_hanabi02 --prefab-old p_acs_waist_hanabi03 `
      --container-dir assets/illgames/assetbundle/chara_jm/acessory/mod/hanabi_backskirt01
# 关掉模板第二个 prefab 的渲染器与配件组件（共用同一个 Mesh，留着会多渲染一件错位裙片）
& $py tools/acc_prune_dup.py --bundle work/acc2/后裙_phys_final.unity3d `
      --prefab p_acs_waist_hanabi02 --out work/acc2/后裙_phys_prune.unity3d
# 验收：静止偏差必须 0（bindpose 与骨对得上）、确认摆动后网格跟随
& $py tools/acc_pose_check.py --bundle work/acc2/后裙_phys_final.unity3d `
      --mesh o_acs_neck_reaper00 --prefab p_acs_waist_hanabi02 `
      --bone joint02_02 --deg 25 --out work/acc2/后裙_phys_pose2.npz
# 缩略图：四件统一用同一张头像（128²、带 alpha）
& $py tools/build_thumb_bundle.py --icon assets/icon/sparkle_avatar_1306.png `
      --sprite p_acs_waist_hanabi02 --sprite-b p_acs_waist_hanabi02_b `
      --base 'D:/game_copy/HC/abdata/chara/thumb/hanabi_backskirt.unity3d' `
      --ab-name chara/thumb/hanabi_backskirt.unity3d --out work/acc2/thumb_backskirtn.unity3d
# 列表行：抄 ao_waist 原版行（不是 ao_body）
& $py tools/hc_cloth_list.py --base-list 'D:/game_copy/HC/abdata/list/characustom/000_00.unity3d' `
      --base-ta 'ao_waist[000_00]' --copy-row 0 --id 845032 --name '[hanabi] 花火后裙' `
      --main-ab chara/MOD/hanabi/acc/hanabi_backskirt01.unity3d --main-data p_acs_waist_hanabi02 `
      --thumb-ab chara/thumb/hanabi_backskirt.unity3d --thumb-tex p_acs_waist_hanabi02 `
      --template 'D:/game_copy/HC/abdata/list/characustom/000_845030_hanabi_mask.unity3d' `
      --list-name 000_845032 --set 57=a_n_waist --out work/acc2/list_845032_waist.unity3d

# 后裙摆位换算：挂点 a_n_back -> a_n_waist，P_waist = P_back + (0, 0.2227, -0.0981)
# 验收（三件参数见 §12.3）
& $py tools/verify_acc.py --bundle 'D:\game_copy\HC\abdata\chara\MOD\hanabi\acc\hanabi_backskirt01.unity3d' `
      --thumb 'D:\game_copy\HC\abdata\chara\thumb\hanabi_backskirt.unity3d' `
      --list 'D:\game_copy\HC\abdata\list\characustom\000_845032_hanabi_backskirt.unity3d' `
      --id 845032 --name '[hanabi] 花火后裙' --parent a_n_waist --verts 1867 --tris 2440 `
      --tex-size 1024 --mesh o_acs_waist_reaper00
# 全套身份唯一性（CAB / AB 名）——装机前必跑，撞了就是"选得中看不见"
& $py tools/acc_check_set.py
```

### 12.5 各自放弃了什么

- **后裙的摆动是"整体钟摆"，横向不变形**：骨链是**一列 5 节**（`joint02_00..04`），同一高度
  上只挂一根骨，所以整片裙随重力前后摆、纵向能弯成弧，但左右两侧不会各自下垂。
  这不是偷懒：同层挂两根骨就会出现"跨链边"，两条链各由一个 DynamicBone 独立模拟，
  摆幅一旦不一致就把布料拉开（判据见 §12.7）。
- **后裙腰以上是固定的**：`joint02_00` 是 DynamicBone 的 `m_Root`，运行时自身不动；
  758/1867 顶点挂在它上面（裙腰那圈褶皱），即"裙腰钉在腰上、下摆飘"。真实裙子正是这样。
- **腰饰是刚性挂件**：贴住左前腰，转身/弯腰时相对身体有位移。它本来就是挂坠，可接受。
  它没有骨链（`ao_waist_01` 模板），要它也飘得换模板重做。
- **发带跟着头动**：挂 `a_n_head`，随头旋转；但不会跟着马尾物理摆动（HC 头发本身也不做物理）。

### 12.6 贴图"发黑"的真因：颜色槽（第三轮才修对）

前两轮都在折腾贴图（覆盖率、格式、重排），贴图其实一直是对的。真正的问题是 HC 的**可染色材质**：

```
原版：  _Main_texture = 纯白 + 图案     ← 实测四件 mean=255
        _Main_color_mask = 分区图（蓝/青）
        游戏：color = _Main_texture × lerp(_Main_color_01, _Main_color_02, mask.g)
我们：  _Main_texture = 彩色图集
        游戏：color = 彩色图 × 槽色          ← 又被乘了一遍
```

实测数据（`tools/acc_flat_material.py` 的动机）：

| 件 | mask 的 G 通道（青块）占比 | 改前平均亮度 | 改后 | 提亮 |
| --- | --- | --- | --- | --- |
| 腰饰 | 35% | 138.1 | 164.9 | **+19%** |
| 后裙 | 0%（全蓝） | 48.9 | 58.3 | **+19%** |

后裙改前 48.9 已经是"暗红一团"，再乘 `_Shadow_power=1.0` 的阴影色就接近黑；
腰饰的青块被乘 0.745 灰，而且 `_Matcaponoff=1` 还叠了一层 matcap 暗化。

修法（对齐面具的配置，面具一直是对的）：

1. `acc_attach_tex.py --prop _Main_color_mask` 把 mask 换成 **8×8 纯蓝**（整件归 color_01 区）
2. `acc_flat_material.py`：`_Main_color_01..04` / `_Sub_color_01..04` **全白**、
   `_Matcaponoff=0`、`_Matcap_power_*=0`、`_Shadow_power=0.5`、`_DetailAlbedoMapScale=0`

于是 shader 输出 = `_Main_texture`，贴图什么样游戏里就什么样。

回读校验（读游戏目录）：两件的 `_Main_color_0N` 全 `(1,1,1,1)`、mask 8×8 fmt4、
`_Main_texture` 512²/1024² fmt4、`_Matcaponoff=0`、`_Shadow_power=0.5`。

### 12.7 后裙的重力：四次失败之后才做对

第四轮把后裙改成借用原版物理骨链的蒙皮件，进游戏后裙片被拉成一簇尖刺、下方散着黑色碎面；
第五轮查清机制后回退刚性；第六轮靠"搬骨 + 单列"解决了撕裂，但装机后裙摆下方散出一片
黑色碎块；第七轮查出顶点流有一笔 4 字节错位（§12.9），修完**照样**冒烟；第八轮才看清
那团黑雾根本不是网格，是模板挂在这三条链末节上的粒子特效（§12.10）。
四次失败各教了一件事：**骨链要包住网格**、**相邻顶点不能挂两条独立骨链**、
**顶点流的声明必须与数据同源**、**雾状碎屑先怀疑粒子**。

**先立住的前提**：配件槽不能绑素体裙骨。逐包扫过 `abdata/chara/ao_*.unity3d` 的 47 个配件包，
所有 SkinnedMeshRenderer 的 `m_Bones` 全是包内自带骨（`joint*` / `j_cape*` / `acs_j_*`），
没有一个绑 `cf_*`——配件系统不做裙骨重定向。想让配件动，只能用**包内自带的骨链 + DynamicBone**。

#### 12.7.1 第四次：骨链没包住网格，一半裙片钉死

模板选 `ao_neck_01` / `p_acs_neck_reaper00`（长袍下摆）。骨架实际是 19 根骨：
`joint_00back` 下挂 `joint01/02/03` 三条链各 5 节（`_00`→`_04`，每节 ~0.21 m，末端向下张开到
x=±0.28），`joint_00front` 下 4 根单节硬骨，配 8 个 DynamicBone。`acc_rig_skirt.py` 只用了其中
3 条链，骨架不动、只重烘 bindpose 和权重。

问题出在**权重被分到了不会动的骨上**。`joint01_00/02_00/03_00` 都是 DynamicBone 的 `m_Root`——
DB 模拟的是它们的**子节点** `_01.._04`，root 自身固定。而当时的权重是按"离哪根骨近就给哪根"
算的，骨链够不到的地方（裙片两侧 x 到 ±0.334，模板链只有 ±0.09 起、z 只到 −0.168）全被就近
塌到中轴 `joint02_00` 上：

```
1867 顶点里 890 个（48%）主骨 = joint02_00 —— 而它运行时一动不动
顶点到主骨距离：中位 0.137 m，p95 0.281 m，max 0.363 m
```

于是同一片裙，一半被链拽着摆、一半钉死，交界处被拉开；拉力超过极限的三角面翻转朝内，
叠在一起看就是黑色碎面。

#### 12.7.2 第五次：误以为"覆盖体积"是距离问题

第五轮的结论是"骨链的覆盖体积包不住网格"，判据加成"顶点到主骨距离 > 0.20 m 告警"，
然后回退刚性。这条判据方向对了一半——它量的是**杠杆臂**，不是**能不能撕**。第六轮把骨链
搬到网格上之后，距离仍然到 350 mm，跨链边却是 0，结构上根本不会撕。区别在于：

> 撕不撕只取决于**相邻顶点是否挂在两根无父子关系的骨上**。
> 挂在同一根骨上 ⇒ 刚体变换，相对位置不变；挂在父子骨上 ⇒ 由骨链自身结构连接；
> 挂在两条独立模拟的链上 ⇒ 两条链摆幅差多少就拉开多少。

这就是为什么第六轮不能沿用"三列扇形"：裙摆弧长 1.1 m、只有 3 个方位控制点，同层相邻两列
的骨间距达 0.5 m，两条链各自模拟，摆幅差一点就是几十厘米的错位（实测 `--mode fan` 下
p95 197 mm、跨链边上千条）。

#### 12.7.3 第六次：把骨链搬到裙片上，且只留一列

两个改动，都在 `tools/acc_rig_skirt2.py`：

1. **搬骨**。模板三条链的位置是给"背后一片长袍下摆"排的，和后裙的几何差得远。既然骨是包内
   自带的 Transform，位置就可以改：按**每层裙片在弧上的分位质心**重新落位（`_00` 在裙腰、
   `_04` 在裙摆，x 强制归零、z 取该层中位），逐级反算 local position（父的世界矩阵从 `_00`
   往 `_04` 递推）。骨的 local rotation 保持原值，bindpose 按搬完的骨架重烘。
2. **只驱动一列**。三条链里只用 `joint02`，整片裙按 y 分 5 层挂到它上面，每顶点 2 槽
   （相邻两节）。同一高度只有一根骨 ⇒ **跨链边恒为 0**，横向剪切在结构上不可能发生。
   `_00` 是 m_Root 不动，正好当"裙腰钉死"，758/1867 顶点挂在它上面。

代价是横向不变形（§12.5），换来的是绝对不会冒烟。搬骨前后：

| | 骨骼位置 | 顶点→主骨（中位/p95/max） | 跨链边 |
| --- | --- | --- | --- |
| 第四轮（骨架不动、三列） | 模板原位 | 137 / 281 / 363 mm | — |
| 第六轮 `--mode fan`（搬骨、三列） | 裙片上，三方位 | 74 / 197 / 458 mm | 上千条 ❌ |
| **第六轮 `--mode single`（搬骨、单列）** | 裙片中轴，5 层 | 139 / 308 / 350 mm | **0 / 7320** ✅ |

单列的距离反而更大，但那是杠杆臂不是撕裂。判定"做成了"的读数是：

```
cross-chain edges : 0 / 7320
rest deviation    : 0.000000 m      （bindpose 与骨对得上）
rotate joint02_02 25° → 949/1867 顶点移动，max 0.226 m
摆动 25° 渲染：裙片连续、无刺、无碎面（preview/后裙_摆动对照.png）
```

#### 12.7.4 剩下的限制

- **横向不各自下垂**：真实布料左右两侧会分别被腿顶开，单列做不到。
  要做得更好只能**加密骨链**（≥6 列、间距 ≤0.12 m），那需要往包里新建 Transform 和
  DynamicBone，工作量与风险都上一个台阶，暂时不做。
- **骨链是单数的**：`joint01` / `joint03` 两条链仍在包里、仍是模板原位，权重为 0，不影响渲染。
  模板的第二个 prefab `p_acs_neck_reaper01` 和它的粒子特效也还在（包从 1.31 MB 涨到 3.68 MB），
  但它的 SMR 已 `m_Enabled=0`、`rendNormal` 已清空（`tools/acc_prune_dup.py`）——它和我们的
  渲染器共用同一个 Mesh，却绑在另一套骨上，留着启用会多渲染出一件错位裙片。
- **模板包有两套同名骨架**，取骨必须走本 SMR 的 `m_Bones`（坑表 30）。

复现见 §12.4 的命令块；扫描全库骨链用 `tools/acc_skirt_scan.py`，它会给出每个原版件
"顶点到主骨"的分布和骨链包围盒，选模板前先跑它。


现状：后裙走 `ao_neck_01` 模板 + `a_n_waist` 挂点，网格 1867 v / 2440 t、1024² 贴图，
挂点以下按单列 5 节物理骨摆动。代价与限制见 §12.5 / §12.7.4。

### 12.8 "选得中却看不见"：包的身份有**五**层，第一层藏在二进制里

腰饰在列表里点得中、缩略图也对，模型就是不出现；第五轮修完之后，后裙又复发了同一个症状。
四次踩坑按踩中顺序排：

| # | 字段 | 错的样子 | 后果 |
| --- | --- | --- | --- |
| 1 | **包内 SerializedFile 的 CAB 名** | 两件都抄 `ao_waist_01`，CAB 一字不差：`CAB-e2c84e77…a584` | Unity 判"同一个包已经加载"，**第二个包直接被拒**，见下方日志 |
| 2 | `AssetBundle.m_Name` / `m_AssetBundleName` | 两件都抄 `chara/ao_waist_01.unity3d` | 同名 AB 不能同时驻留 |
| 3 | `m_Container` 的资源路径 | `.../ao_waist_001/p_acs_waist_reaper00.prefab`，两件一字不差 | 列表行 MainData 与 prefab 名不一致时 `LoadAsset` 找不到 |
| 4 | `ChaAccessoryComponent.rendNormal` | 空数组，或指着包里**另一个 prefab** 的渲染器 | 游戏按这个列表决定渲染谁 |
| 5 | `defColor01..04` | 模板的深灰 `0.239`（腰饰）/ 青色（发带） | 装配时写回颜色槽，§12.6 的直通化被覆盖 → **又发黑** |

**第 1 层是前四次都漏掉的**。改 `m_Name` 只改了"牌子"，Unity 判重的依据是包内
SerializedFile 的 CAB 名。`BepInEx/LogOutput.log` 里写得很直白：

```
[Error : Unity] The AssetBundle 'hanabi_backskirt01.unity3d' can't be loaded because
                another AssetBundle with the same files is already loaded.
[Error : Unity] chara/MOD/hanabi/acc/hanabi_backskirt01.unity3d;p_acs_waist_hanabi02;abdata
[Error : Unity] 読み込みエラー  assetName：p_acs_waist_hanabi02
```

**先看日志再猜包结构**：这条错误一行就把范围从"网格/贴图/挂点"缩到"包身份"，
比渲染五视图有效得多。

修法：`tools/acc_cab.py`（新旧 CAB 等长，保存后对整份字节做替换，连带修
`m_StreamData.path` 里的 `archive:/CAB-xxx/CAB-xxx.resS`）；`acc_rebrand.py` 现在**内建**
这一步，做新饰品不会再漏。

```
旧：CAB-e2c84e772faefdee1fb613784990a584（后裙、腰饰共用）
新：CAB-bb8caaf733e6eef20a7af4984c98d64a（后裙，seed = 包文件名）
    CAB-b801cf4b12ec9cec3779457607ab1322（腰饰）
```

同类隐患一次清干净：**列表包也共用 `CAB-e0cb02dc…`**（6 个）和 `chara/etc.unity3d` 内部名，
只是游戏"加载→读表→卸载"，不同时驻留才没炸。已全部换成 `CAB-<md5(文件名)>` +
`list/characustom/000_8450xx` 独立内部名，TextAsset 字节 md5 前后一致（只改身份不改数据）。

判据脚本 `tools/acc_check_set.py` 扫整套包，输出 CAB / AB 名唯一性：

```
$ python tools/acc_check_set.py
-- CAB 唯一性 --      OK 全部唯一
-- AB m_Name 唯一性 -- OK 全部唯一且无模板名残留
RESULT PASS
```

> 面具能一直正常的原因就是它的 CAB 本来和大家不重样；腰饰既撞 CAB、又撞 AB 名、又是深灰，
> 三个坑全中。

### 12.9 裙摆往下"冒烟"：一笔差 4 字节，权重全错位（第七轮）

第六轮的单列骨链做完，离线三道验收全绿（静止偏差 0、跨链边 0、五视图连续），装机后
**裙摆下方散出一片黑色碎块**（用户截图）。形态和前几次不一样：不是尖刺、不是翻面，
是**碎**——三角面被压成小片、摊在腿后下方。

**真因不在权重算法，在一个 UV 通道的字节数。**

模板 `ao_neck_01` 的 `m_Channels` 是这样的：

| 通道 | stream | offset | 声明 | 实际字节 |
| --- | --- | --- | --- | --- |
| 0 位置 | 0 | 0 | `format=0, dim=3` | 12 |
| 1 法线 | 0 | 12 | `format=0, dim=3` | 12 |
| 2 颜色 | 0 | 24 | `format=0, dim=4` | 16 |
| 4 UV0 | 1 | 0 | `format=1, dim=2` | **4**（half2） |
| 12 blendWeights | 2 | 0 | `format=0, dim=4` | 16 |
| 13 blendIndices | 2 | 16 | `format=10, dim=4` | 16（uint32） |

原版总长 = `1608×40 + 1608×4 + 1608×32 = 122208` ✓ 分毫不差。

而 `acc_rig_skirt2.py` 把 UV 按 **float32×2 = 8 字节**写，声明却是 `format=1`（4 字节）。
于是 Unity 眼里的 stream2 起点是 `align16(74688 + 1867×4) = 82160`，我们实际写在
**89632** —— 差 7472 字节。Unity 从 82160 读"权重"，读到的是 UV 尾巴和一片零字节：
权重和随机、骨索引随机，顶点被绑到任意骨上，整片裙散成碎块。

**为什么三道验收一道都没拦住**：写入器写了 `strides = {0: 40, 1: 8, 2: 32}`，
`acc_pose_check.py` 里也写死了同样三个数（`((40*nn+15)&~15) + ((8*nn+15)&~15)`）。
**写入器和校验器共用同一个错误假设，互相印证**——所以静止偏差依然是 0、跨链边依然是 0、
渲染出来的五视图依然是连续的红黑裙片。离线永远绿，进游戏永远碎。

**修法三条，缺一不可**：

1. 把 UV 通道声明改成 `format=0, dim=2`（float32×2 = 8 字节），与写出的数据一致。
   也可以写 half2 跟原版一样，但那样数据侧要转 float16，改声明更省事。
2. `acc_pose_check.py` 不再硬编码 stride，改为从 `m_Channels` 推导（复用 `geom_dump.py`
   的 `norm_channels` / `layout`），并断言推导总长 == 数据长度。
3. `acc_rig_skirt2.py` 写完立刻用 Unity 的规则反推一遍 stream 起点，与写入位置逐一比对；
   `acc_check_set.py` 增加第 4 条门禁：**每个 Mesh 的布局推导总长必须等于 `m_DataSize`**，
   蒙皮件再加"权重和 ∈ [0.999, 1.001]"和"骨索引 < SMR 骨数"。

```
RIG2> layout check: unity_stride={0: 40, 1: 8, 2: 32}  unity_base={0: 0, 1: 74688, 2: 89632}  ours={0: 0, 1: 74688, 2: 89632}  OK
POSE> vertex layout strides={0: 40, 1: 8, 2: 32} base={0: 0, 1: 74688, 2: 89632} total=149376 (data 149376)  OK
CHECK> 布局 OK ({0: 40, 1: 8, 2: 32})，权重和 1.000~1.000，骨索引 max 17/19
```

**教训**：蒙皮件的验收里，"几何对不对"是最弱的一条——bindpose 天生会把错的东西还原成
对的样子。真正该先立住的是**内存布局对不对**，因为它是一条可以被机械验证的等式：
`Σ(dim × fmt 字节数)` 推出来的总长必须等于数据长度。这一条不过，后面所有渲染都是幻觉。

> **但它不是那次"冒烟"的主因。** 布局修好、装机后裙摆下方**照样**一片黑，用户回"没有变化"。
> 那 4 字节错位是真 bug（等式摆在那里），只是它造成的后果被另一个更显眼的家伙盖住了——
> 模板的粒子特效。真凶见 §12.10。

顺带记一笔 `dimension` 的坑：它是 4 bit 位域，UnityPy 会把打包法线读成 **52**（0x34），
`& 0xF` 才是 4。刚性件的 `stride` 一度因此被算成 128。


### 12.10 裙摆"冒烟"的真凶：模板的三个粒子发射器（第八轮）

§12.9 修完布局，装机后裙摆下方**依旧**一片黑色碎块。回头看截图才发现一直读错了信号：

- 碎块**几乎全黑**，可裙片是红黑相间、下半摆主要是深红——顶点乱飞会把颜色一起带走，
  不会只飞黑色那部分；
- 形态是**均匀的细碎小片、云雾状**，不是三角面被拉长；
- 位置在**裙摆正下方、跟着骨走**。

打开包看对象表，一秒就破案：

```
PRUNE> deactivate FX GameObject 'ef_reaper00'
PRUNE> deactivate FX GameObject 'ef_reaper00'
PRUNE> deactivate FX GameObject 'ef_reaper00'
```

`ao_neck_01`（reaper 长袍模板）在 **`joint01_03` / `joint02_03` / `joint03_03`** 三个节点上
各挂了一个 `ParticleSystem`，名字叫 `ef_reaper00`——长袍下摆的黑色雾团特效，`playOnAwake`
和 `looping` 都是开的。而这三根骨**正好是我在 §12.7 搬过位置的链的末节**：骨被搬到裙片
中轴（y≈−0.35 ~ −0.77），发射器跟着走，于是从裙摆下方持续喷黑雾。

**为什么一直没发现**：第五轮加 `acc_prune_dup.py` 时，只处理了"第二套 prefab 的 SMR"和
"rendNormal"，然后在文档里写了一句"模板自带的粒子特效没清，所以包从 1.31 MB 涨到 3.86 MB"
——把这件事记成了**体积问题**，等于自己把线索写下来又划掉了。第四轮用户说"库库冒烟"，
当时网格确实也撕了（尖刺），但雾团那一半我当时归因给了网格。

**判据**：包内所有 `ParticleSystem` / `TrailRenderer` / `LineRenderer` 所在的 GameObject
必须 `m_IsActive = 0`；只关渲染器的 `m_Enabled` 不够——粒子还在模拟，只是不显示，
换个渲染模式或后期又会出现。

**修法**：`acc_prune_dup.py` 扩成"清掉一切不属于我们的渲染物"，并加 `--fx-only`
给刚性件用（不需要动 SMR / rendNormal 的件）。顺手查了另外三件：

| 包 | 粒子 | 处理 |
| --- | --- | --- |
| `hanabi_backskirt01` | 3 × `ef_reaper00` | 全部 `m_IsActive=0` |
| `hanabi_waistcharm01` | 1 × `ef_reaper01` | 全部 `m_IsActive=0`（同一隐患，用户还没报） |
| `hanabi_mask01` / `hanabi_hairband01` | 0 | — |

**教训**：看到"雾 / 烟 / 碎屑 / 粉末"，先怀疑**粒子**，不要先怀疑网格。辨识信号是
"颜色和贴图无关、形态均匀细碎、位置跟着某根骨走"。金属网格坏了长成尖刺或破洞，
不会长成一团云。

## 13. 与头发的互穿（已测）

`hanabi_hair_f` / `hanabi_hair_b` 与本件同在头骨局部坐标系（发根对 `cf_O_face` 的 p05 间隙 2.7 mm，
说明两个网格可以直接比），因此可以做三角形级互穿检查：

```powershell
# 1 把两个网格从游戏目录 dump 出来
& $py tools/geom_dump.py dump 'D:\game_copy\HC\abdata\chara\MOD\hanabi\hanabi_hair_f.unity3d' hair_f_o_11_00 work/acc/hair_f.npz
& $py tools/geom_dump.py dump 'D:\game_copy\HC\abdata\chara\MOD\hanabi\hanabi_hair_b.unity3d' hair_o_b_04_00 work/acc/hair_b.npz

# 2 面具从"挂点局部"换回头骨空间：p = anchor + nc + 1.1·v
#   anchor = (0, 0.1281, 0.106)、nc = (0, -0.005, -0.025)
& $py -c "import numpy as np; m=np.load('work/acc/installed_mask.npz'); \
  V=np.array(m['positions'],float)*1.1+np.array([0,0.1231,0.081]); \
  np.savez_compressed('work/acc/mask_head.npz', positions=V, triangles=m['triangles'])"

# 3 互穿 + 露头
& $py tools/cloth_pair.py --a work/acc/mask_head.npz --b work/acc/hair_f.npz --name-a mask --name-b hair_f
& $py tools/cloth_pair.py --a work/acc/mask_head.npz --b work/acc/hair_b.npz --name-a mask --name-b hair_b
& $py tools/cloth_pair.py --a work/acc/mask_head.npz --b work/acc/hair_f.npz --inner b --poke-gate 0.02

# 4 叠图看观感（--extra 把参照件画在配件之下）
& $py tools/acc_view.py --mesh work/acc/installed_mask.npz --atlas work/acc/mask_tex2.png \
      --face work/acc/face_game.npz --out work/acc/render_hair --subdiv 1 `
      --node-scale 1.1 --node-offset 0,-0.005,-0.025 --anchor 0,0.1281,0.106 `
      --extra 'work/acc/hair_f.npz:4a2b33,work/acc/hair_b.npz:4a2b33'
```

| 对象 | 三角形 | 相交 | 说明 |
| --- | --- | --- | --- |
| 后发 `hair_o_b_04_00` | 5886 | **0 对** | 后发在头后（z −0.477~0.042），面具最远只到 z 0.117，不接触 |
| 前发 `hair_f_o_11_00` | 2940 | **148 对**（面具 20/580 面、前发 80/2940 面） | 集中在左侧太阳穴—脸颊（x −0.104~−0.006、y 0.140~0.193、z 0.017~0.114） |

前发有 160/2642 顶点落在面具片外侧、最深 19.1 mm——就是刘海压过面具下缘那一块。**这不是摆位错**：
面具到头皮的最小间隙仍是源件的 15.21 mm；是 HC 的前发比源件那一层头发厚，刘海本来就会盖住面具一圈边。
渲染对照当时出过图（过程图，2026-11-26 清理时移除），观感是"面具边被刘海压住"，不是碎面。

若要让面具完全压在头发外侧，沿法向再推 10~20 mm，代价是离脸间隙从 15 mm 变成 25~35 mm（明显浮空）。
两者只能选一个，当前选的是**忠于源件**。

## 14. 未验证 / 风险

- **服装线也有同一个手性问题**：上衣/内裤用的是 `(x,z,−y)`（不取反），源件左右对称所以看不出来；
  但**手套左右不同款**（右手全长手套 + 左袖喇叭口），严格看它现在也落在镜像的那只手上。
  修法与饰品相同（源侧映射改 `(−x,z,−y)` + 反索引），代价是手套要重跑 `glove_src_parts` 的左右拆分与 UV 投影。
  没有用户确认前不动它。
- **游戏内观感未回归**：本次只做了离线验收（结构 + 数值 + 贴图采样渲染），没有启动游戏逐项看。判据与服装线一致：
  几何与贴图不依赖游戏内自动化，最终"好不好看"仍要人眼在捏人界面确认。
- **换短发或光头会浮空**：面具按源件设计是**戴在头发上**的（15.21 mm 的最小间隙就是给头发留的体积）。
  这条在源件里就是这么定的，不是本次引入的偏差。
- **颜色槽**：`useColor01=1`、遮罩全红，游戏里改 Color01 会给面具整体染色。若要锁色，把列表行的
  `useColor01` 关掉需要改 MonoBehaviour，本次没做。
- **腰饰仍是刚性的**：不随腰的形变走（后裙已在第六轮换成物理骨，见 §12.7）。
- **后裙横向不各自下垂**：单列骨链保证不撕，代价是两侧不会分别被腿顶开（§12.7.4）。
- **发带的 `defColor01` 还是模板青色** `(0.58,0.96,0.97)`：没报问题所以没动；若想让它恢复贴图原色，
  跑一次 `acc_rebrand.py` 把 defColor 抹白即可。
- **列表行是复制原版行改的**：`ao_hair` 抄ヘアクリップ、`ao_body` 抄リュック、`ao_waist` 抄リボン，
  因此颜色槽列（109/110/111）继承的是原件的能力，不是这件饰品真有的配色。
- **列表包内部 CAB 名复用**：三个包的 `CAB-e0cb02dc…` 与上衣/手套/面具相同（同一个容器模板）。
  已装机的上衣+手套+面具同时加载没问题，判定为安全；若以后出现"后加载的列表不生效"，先查这里。
