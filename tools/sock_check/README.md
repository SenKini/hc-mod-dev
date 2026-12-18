# 贴皮衣物件的离线预检脚本

按顺序跑（都在仓库根目录执行，产物落在脚本内固定的过程目录；预检图落在 `out/acceptance/`，过程产物不入库）。本目录只产出离线预检图与读数，最终视觉验收走游戏内桥接实拍（`python -m mw live round`）：

| 脚本 | 作用 | 产出（相对过程目录） |
| --- | --- | --- |
| `pose_render.py` | 用真值 `boneLocalToWorld` 把素体与袜子摆成游戏姿态，再逐像素渲染双腿 | `socks/pose_body.npz`、`view/legs/pose_*.png` |
| `skin_leak.py` | 把素体沿法线外扩 0 / 0.5 / 1.0 / 1.5 / 2.0 / 3.0 mm，统计露皮像素 | 逐档 `socks/pose_body_XXXX.npz` 与百分比读数 |
| `leak_map.py` | 把露皮像素标色成热图，定位空在哪一段 | `view/legs/leak_*_map.png` |
| `audit_trims.py` | 逐连通件出：顶点数、半径、到宿主的 min/中位/max 间隙、角向覆盖 | 终端表 |
| `seat_rings.py` | 把跑到宿主外的环件投影到宿主面 +1.0 mm（姿态空间投影 → 每顶点蒙皮矩阵求逆回静止空间） | 改写 `socks/trim_*.npz` |
| `acceptance_images.py` | 出离线预检图：整腿游戏姿态、袜口正/侧特写、旧包与终稿并排 | `out/acceptance/r5_legs.png`、`r5_cuff.png`、`r5_ring.png` |

依赖仓库内的 `tools/tex_render.py`、`tools/cloth_pose.py`、中间件的 `mw.core.mesh`，以及一份游戏内真值（`on/845620.json`）与素体缓存 `body.npz`。

判据与口径见 [`docs/common/04-贴皮与残件补全通则.md`](../../docs/common/04-贴皮与残件补全通则.md)。