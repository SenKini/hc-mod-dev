# 袜子脚部「续接重建」管线（sock_shell）

踝下脚壳的完整链路：源袜踝上保形 → 踝下新壳 → 新壳 UV → 新岛贴图 → 打包网格 json。
全部在仓库根目录执行；输入输出都在 `out/scratch/sock_foot/`（过程产物，不入库）。

| 顺序 | 脚本 | 作用 | 读 | 写 |
| --- | --- | --- | --- | --- |
| 0 | `../sock_foot_new.py f1/f2` | 源袜回平足 → 切踝（upper）+ 素体脚表新脚壳 | 源袜、素体 | `f1_keep.npz`、`src_flatfoot.npz`、`F1.json`、`f2_assembled.npz` |
| 1 | `shell_geo.py` | upper 推到素体外 1 mm + 踝下新壳（鞋腔 offset + 趾帽）+ zip 带 | 上表 + 鞋高跟态 | `GEO.npz`、`GEO_rings.json` |
| 2 | `shell_uv.py` | 新壳 UV：v 调和（踝环→趾尖）、u 共轭，环 u 对齐源踝环 UV 线 | `GEO.npz` | `FINAL5.npz` |
| 3 | `lattice_fit.py` | L 脚菱格两族线 (θ,p,c) 拟合 + 线宽/底色剖面 | 源贴图、源袜 | `lattice_fit.json` |
| 3b | `lattice_poly.py` | 两族相位场二次多项式 + coverage 颜色模型 | `lattice_fit.json` | `lattice_fit3.json` |
| 4 | `shell_tex.py` | 新图集：L 新岛按物理弧长重绘菱格（环处相位连续）+ R 深色纯色 + padding | `FINAL5.npz`、`lattice_fit3.json`、源贴图 | `tex_new.png` |
| 5 | `shell_pack.py` | `FINAL5.npz` → `sock_mesh.json`（绕向翻转 / 法线 / 权重） | `FINAL5.npz`、`body.npz` | `sock_mesh.json` |
| 6 | `../ab/hc_write_mesh.py` → `../ab/hc_package.py bundle` | 写回 Mesh → 重打包（主图 / 常量掩码 / 平法线 / 换 CAB） | `sock_mesh.json`、`tex_new.png` | 交付 bundle |

诊断（只读）：`shell_stat.py`（新壳纹素密度 / 各向异性 / 退化三角）、`shell_an.py`（FINAL5 几何 / UV / 加权覆盖 / 到素体 sd）、`shell_bnd.py`（自由边环 + 出图）、`shell_render.py [视角名…]`（新图集逐像素渲染 `RN_*.png` / 接缝近景 `SM_*.png`）、`shell_sameworn.py`（袜 × 鞋两态同穿冲突计数 a/b/c/u → `sameworn.json`）、`atlas_free.py`（图集空矩形与最大可放大倍数）。
离线预检与游戏内验收实拍（最终视觉验收以 `mw live round` 的多角度实拍为准）：

| 脚本 | 作用 | 入口 | 输出 |
| --- | --- | --- | --- |
| `shell_preview.py` | 交付预览（素体 + FINAL5 + 新图集渲染 + 源/交付差异三联） | 直接跑 | `dist/Sparkle_Socks/preview/01…05` |
| `game_shots.py` + `game_sheets.py` | 离线预检（游戏口径多角度，不作验收；整袜 8 方位 / 脚部 6 向 / 踝口 5 向 / 袜口 6 向）+ 3 张总览 | 先 `mw preview render --bundle <交付包> --mode game --out out/scratch/sock_prev`，再 `game_shots.py` | `dist/Sparkle_Socks/preview/game/` |
| `live_shots_cmd.py` + `live_sheets.py` | 桥接实拍机位清单 + 实拍图与 4 张总览归档 | `mw live round --cmd-json work/bridge/cmd_socks_live.json --dest out/scratch/sock_live` 后跑 `live_sheets.py` | `dist/Sparkle_Socks/preview/live/` |
| `live_diag_cmd.py` + `gamepose_diag.py` | 游戏姿态下袜 vs 素体（BakeMesh）穿透诊断：顶点 sd + 面内 N=10 采样 | `mw live round --cmd-json work/bridge/cmd_sock_diag2.json --dest out/scratch/sock_diag` 后跑 `gamepose_diag.py` | `out/scratch/sock_foot/gamepose_diag2.json` |

（桥接 round 每条 cmd 必须带 `shot:1` 与 `out`；其余入参键见 `python -m mw live keys`）

`geo_util.py` 是两个脚本共用的小工具（沿顶点路径切 UV 缝 `cut_path`、重合顶点焊接 `weld_local`）。

```powershell
$py = "python"   # 仓库根
& $py tools/sock_shell/shell_geo.py
& $py tools/sock_shell/shell_uv.py
& $py tools/sock_shell/lattice_fit.py
& $py tools/sock_shell/lattice_poly.py
& $py tools/sock_shell/shell_tex.py
& $py tools/sock_shell/shell_pack.py
& $py tools/ab/hc_write_mesh.py D:/game_copy/HC/abdata/chara/co_socks_010_00.unity3d o_cf_socks_tundere00 out/scratch/sock_foot/sock_mesh.json out/scratch/sock_foot/mesh.unity3d
& $py tools/ab/hc_package.py bundle --in-bundle out/scratch/sock_foot/mesh.unity3d --keep-prefab p_cf_socks_tundere00 `
    --ab-name 'chara/MOD/hanabi/cloth/hanabi_socks.unity3d' --png-tex "t_cf_socks_tundere00=out/scratch/sock_foot/tex_new.png" `
    --solid-tex 't_cf_socks_tundere00mc=000000' --solid-tex 't_cf_socks_tundere00nm=8080FF' --new-cab --rebuild-ress `
    --out dist/Sparkle_Socks/abdata/chara/MOD/hanabi/cloth/hanabi_socks.unity3d
```

口径与判据见 [`docs/parts/23-腿部-袜子.md`](../../docs/parts/23-腿部-袜子.md)、[`docs/common/13-制作期缺陷预防与交付一致性.md`](../../docs/common/13-制作期缺陷预防与交付一致性.md) §5/§6。
