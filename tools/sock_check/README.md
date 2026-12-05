# 贴皮衣物件的验收脚本

按顺序跑（都在仓库根目录执行，输出落在 `work/` 与 `docs/img/`）：

| 脚本 | 作用 | 产出 |
| --- | --- | --- |
| `pose_render.py` | 用真值 `boneLocalToWorld` 把素体与袜子摆成游戏姿态，再逐像素渲染双腿 | `work/socks/pose_body.npz`、`work/view/legs/pose_*.png` |
| `skin_leak.py` | 把素体沿法线外扩 0 / 0.5 / 1.0 / 1.5 / 2.0 / 3.0 mm，统计露皮像素 | 逐档 `work/socks/pose_body_XXXX.npz` 与百分比读数 |
| `leak_map.py` | 把露皮像素标色成热图，定位空在哪一段 | `work/view/legs/leak_*_map.png` |
| `audit_trims.py` | 逐连通件出：顶点数、半径、到宿主的 min/中位/max 间隙、角向覆盖 | 终端表 |
| `seat_rings.py` | 把跑到宿主外的环件投影到宿主面 +1.0 mm（姿态空间投影 → 每顶点蒙皮矩阵求逆回静止空间） | 改写 `work/socks/trim_*.npz` |
| `acceptance_images.py` | 出交付图：整腿游戏姿态、袜口正/侧特写、旧包与终稿并排 | `docs/img/socks_legs.png`、`socks_cuff.png`、`socks_ring.png` |

依赖仓库内的 `tools/tex_render.py`、`tools/cloth_pose.py`、`tools/hcmesh.py`，以及 `work/probe/on/845620.json`（游戏内真值）与 `work/verify/body.npz`。

判据与口径见 [`docs/26-经验-衣物件补全通则.md`](../../docs/26-经验-衣物件补全通则.md)。
