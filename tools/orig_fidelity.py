# -*- coding: utf-8 -*-
"""orig_fidelity.py -- 「mod 产物 vs 原版/源模型」的精确差异验收工具（M0..M8）。

与 cloth_orig_diff.py 的分工：那个工具给的是「位移 / 拉伸 / 边界 / 贴图」四层粗读数，
**没有形状差异**（它只看同源点的位移，产物多长出来的面积、少掉的面积都看不见）。
本工具补上形状层，并把「视觉对照」改成**不塞素体的独立渲染**（原来把源塞进素体里，
源几乎全被身体遮住，等于没有基准）。

八个度量
--------
M0 对应      UV 键（round 到 1e-4）建 源↔产物 顶点对应，产物对不上的记 added；
             对匹配点做相似拟合 s/R/t，把源变换到产物空间 src_g = s*R*src + t。
M1 形状      **双向点到三角面最近距离**（精确点-面，不是点到顶点）。采样集 = 全部顶点 +
             全部三角重心 + 全部边中点。d_src2prod 大 = 源有的形状产物丢了；
             d_prod2src 大 = 产物长出了源没有的形状。另出对称 Hausdorff 与覆盖率。
M2 法向      匹配点上 源法向经 R 旋转 与 产物法向 的夹角（度）。
M3 度量畸变  逐源边长度比 len_prod/(s*len_src)、逐源三角面积比；
             **纹素密度比 = 面积比 / UV 面积比**（>1 = 贴图被拉伸，判「拉伸原模型来覆盖」的关键量）。
M4 边界裂缝  产物开放边界边里「两端都对不上源边界顶点」的 = 新增边界，聚成 crack 链；
             另报「位置重合但分属不同连通件」的 split。
M5 贴图      (a) 逐产物三角同 UV 采样源贴图 vs 产物图集；
             (b) 把产物图集**重投影回源 UV 画布**再与源贴图逐像素比（tex_reproj*）；
             (c) UV 覆盖比。
M6 覆盖      脚底带 / 趾端带（沿用 cloth_orig_diff 口径）+ 源脚部开口环被产物朝下面覆盖的比例
             （后者 = 门禁 `sole_coverage`，下限 0.95）。
M7 配件      逐连通件 顶点数 / 到素体最小有符号距离 / 相对源对应件质心偏移。
M8 视觉      **solo_（不渲素体，源与产物同一组相机，形状/贴图对照基准）** +
             **asm_（产物 + 素体装配态）**；每个视角出 源 / 产物 / 差异 / 三图横排拼图，
             并给剪影 IoU、平均像素差、差>16 热点占比。
M9 自交/翻面 **三角-三角自交对**（AABB 网格广播 + 严格穿越，排共享顶点/边，容差 1e-5 m），
             给 产物对 / 源对 / 新增对（对应源三角对在源上不自交者）与 y 分带；
             **三角级翻面**（源法向经 R 旋转 vs 产物对应三角法向，点乘<0）与 y 分带。
M10 穿模域   **两态（tpose + 高跟）**，算子来自 `fidelity_ops.py`（本仪器自己的读数算子层）：
             顶点级 sink（ray-parity）/ **面级弦切（每三角 N=10 重心采样）** / 像素 poke（四视角）/
             float（最大连续块 cm²）/ split（缝合点漂移）/ strain（逐姿势边长应变，**短边单列**）。
             判决取两态更紧的一态；没有 skin weights 时高跟列记 UNVERIFIABLE。

M2 / M5(b) 口径要点
-------------------
M2  按连通件分组：薄壳附件两面法向相反，会把顶点级 p95 拉成 157°，所以判决**只看主壳**，
    并额外给 `|dot|` 对齐度（转向无关）区分“真反”与“朝向不同”。
M5b 重投影时**已配对的源三角用自身 UV**（源与产物同一套 UV 布局），免得把产物 UV 的
    ~1/2048 量化算成贴图不符；raw（用产物自身 UV）另存作对照。两侧必须**同位置双线性**
    采样后再比（否则“双线性 vs 最近像素”会凭空造出 ~9% 不符像素）。

门禁：文件顶部 TH 常量表，超表中值 = REVIEW，超表中值的 2 倍（IoU 用 -0.05）= HARD，
总判决取最坏；退出码 0=PASS / 1=REVIEW / 2=HARD。
`--calibrate self|pair|transform|all` 三档标定（写 calibration.json）：self = 自比噪声地板；
  pair = 两个原版同族件（原版自然差异，只报 M1/M9）；transform = 已知相似变换自比（验 M1/M3）。
  derived_thresholds = 噪声地板 × 3（不足绝对下限 1 µm 取 1 µm）。
`--th-from calibration.json` 把上述阈值装进 TH，并在 REPORT 里逐条写出处。
`--selftest` 用 SurfaceQuery 对已知三角形+已知点断言距离，与朴素逐三角暴力解对拍，
并验 M9（球面/立方体=0 对、折叠贴片>0 对、共边相邻不算）。

用法
----
    python tools/orig_fidelity.py --name sock \
        --src-blend "blender/花火1.0/花火1.0_Tpose_袜子.blend" --src-tex <png> \
        --prod-bundle dist/Sparkle_Socks/abdata/chara/MOD/hanabi/cloth/hanabi_socks.unity3d \
        --prod-tex-name t_cf_socks_tundere00 \
        --body work/verify/body.npz --out out/scratch/fidelity/sock

    # 也可以喂已有导出（跳过 blender / 包）
    python tools/orig_fidelity.py --name top --src-npz <src.npz> --prod-npz <prod.npz> ...

    python tools/orig_fidelity.py --name sock --calibrate \
        --cal-a work/verify/o_cm_socks_00.npz --cal-b work/verify/o_cm_socks_01.npz \
        --out out/scratch/fidelity/calib_sock

约定：源坐标原样使用（缩放/手性由相似拟合吸收）；过程产物全在 --out 目录下，不入库。
"""
import argparse
import json
import os
import sys
from collections import defaultdict

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "tools", "ab"))
sys.path.insert(0, HERE)

import cloth_orig_diff as cod          # noqa: E402  复用导出 / 回读 / 配准 / 渲染小工具
import fidelity_geom as fg             # noqa: E402  精确点-面最近点等几何核
import tex_render as tr                # noqa: E402  同一套透视 + z-buffer + UV 采样光栅器
import fidelity_ops as fo             # noqa: E402  M10 穿模域算子 / 阈值表 / dump_bundle
import cloth_pose as cp                # noqa: E402  静置 / 高跟鞋两态
from mw.core import mesh as hm         # noqa: E402  网格算子（分块、面积、法向、SurfaceQuery）

# ---------------------------------------------------------------- 门禁阈值（TOL = 容差，判决用）
# **语义（本轮修）**：TH 是**容差**（tolerance = 容许偏差），不是仪器灵敏度。
#   仪器灵敏度 = mcd（最小可检量），只作注记（TH_MCD），**不进判决**。
#   旧做法把门禁线写成 mcd×2：shape_p95_mm 变 0.040 mm（必要适配全超线，荒谬地严）、
#   new_boundary_mm 变 27.046 mm（20 mm 裂缝反而 PASS，荒谬地松）—— 把「看得见」当成了
#   「可以容忍」，而且 new_boundary 的 mcd=13.523 mm 本身只是**网格粒度**（一个三角的周长），
#   连灵敏度极限都不是。
#
# 四类取值规则（逐项在 TH_CLASS；REPORT C4 表里与 mcd 分两栏列出）：
#   count   计数/长度：TOL = 0（任何**新增**都是缺陷，与灵敏度无关）
#   shape   形状距离：TOL = 验收机位下 **1 像素** 的世界尺寸（REVIEW）/ 2 像素（HARD）
#   ratio   比值/强度：TOL = 策略参数（显式给依据，不用 mcd）
#   texture 贴图：TOL = 源 artwork 自身内容下限（common/06 §20.8）
TH = dict(
    # ---- shape：None = 按 group/机位现算（见下方 shape_tol；CAMERAS 定义后补填）
    shape_p95_mm=None,         # 双向最近距离 p95
    shape_max_mm=None,         # 双向最近距离 max（= Hausdorff）
    shape_hausdorff_mm=None,
    # ---- ratio / 强度类（策略参数）
    normal_p95_deg=15.0,       # 法向夹角 p95（合同值 common/04 §7）
    stretch_hi=1.15,           # 边长比上限
    stretch_lo=0.85,           # 边长比下限
    stretch_max=1.15,          # 边长比绝对偏离 max 的线（门禁按 |比值−1| 比）
    stretch_frac=0.05,         # 边长比越界占比（合同：≤5% PASS / >10% HARD）
    texel_hi=1.30,             # 纹素密度比上限
    texel_max=1.30,
    texel_frac=0.03,           # 纹素密度比越界占比（≤3% PASS / >6% HARD）
    stretch_patch_cm2=4.0,     # 越界连续块面积
    texel_patch_cm2=4.0,
    sink_mm=-0.5,              # 到素体最小有符号距离（负 = 陷入）
    sink_max_mm=-0.5,
    sink_patch_cm2=4.0,
    # ---- texture（源 artwork 内容下限，§20.8）
    tex_p95=8.0,               # 贴图差 p95（0..255）：合同「差>8」
    tex_frac=0.01,             # 差>8 的三角占比
    reproj_frac=0.01,          # 重投影不符像素占比
    # ---- count / length：TOL = 0
    new_boundary_mm=0.0,       # 新增边界总长：>0 即缺陷
    new_boundary_edges=0,      # 新增边界边数：>0 即缺陷
    seam_tear_mm=0.0,          # 缝合撕裂总长：>0 即缺陷
    seam_tear_pairs=0,         # 缝合撕裂对数：>0 即缺陷
    new_selfint_pairs=0,       # intra 自交新增对
    new_flip_tris=0,           # 翻面三角
    # ---- 口径参数（既不是容差也不是灵敏度，集中管理）
    seam_tear_gap_mm=0.5,      # 单对拉开量 >0.5 mm 才计为「撕裂」（可检下限，非容差）
    solo_iou_min=0.95,
    sole_coverage_min=0.95,
    flip_ratio_hard=0.10,
    flip_coverage_min=0.95,
    unpaired_frac=0.05,
    weld_tol_m=1.0e-6,
    corr_gap_mm=0.05,
    amb_harmless_mm=0.25,
)

TH_CLASS = {
    "shape_p95_mm": "shape", "shape_max_mm": "shape", "shape_hausdorff_mm": "shape",
    "normal_p95_deg": "ratio",
    "stretch_hi": "ratio", "stretch_lo": "ratio", "stretch_max": "ratio",
    "stretch_frac": "ratio", "stretch_patch_cm2": "ratio",
    "texel_hi": "ratio", "texel_max": "ratio", "texel_frac": "ratio",
    "texel_patch_cm2": "ratio",
    "sink_mm": "ratio", "sink_max_mm": "ratio", "sink_patch_cm2": "ratio",
    "tex_p95": "texture", "tex_frac": "texture", "reproj_frac": "texture",
    "new_boundary_mm": "count", "new_boundary_edges": "count",
    "seam_tear_mm": "count", "seam_tear_pairs": "count",
    "new_selfint_pairs": "count", "new_flip_tris": "count",
    "solo_iou_min": "ratio", "sole_coverage_min": "ratio",
    "flip_ratio_hard": "ratio", "flip_coverage_min": "ratio", "unpaired_frac": "ratio",
    "seam_tear_gap_mm": "param", "weld_tol_m": "param", "corr_gap_mm": "param",
    "amb_harmless_mm": "param",
}
CLS_DESC = {
    "count": "计数/长度类：TOL = 0（任何**新增**都是缺陷；mcd 只说明「能不能看见」，"
             "不说明「允许多少」）",
    "shape": "形状距离类：TOL = 验收机位下 1 像素的世界尺寸（REVIEW）/ 2 像素（HARD）；"
             "依据 AGENTS 约束3「验收以视觉为主」",
    "ratio": "比值/强度类：TOL = 策略参数（比值/角度的 mcd 与容许偏差无关，不用 mcd）",
    "texture": "贴图类：TOL = 源 artwork 自身内容下限（common/06 §20.8）",
    "param": "口径参数（既不是容差也不是灵敏度）：只集中管理，不进判决",
}
TH_SRC_EXTRA = {
    "shape_p95_mm": "换算式：mm/px = 1000·2·d·tan(fov/2)/size（d = 相机到目标距离）；"
                    "取该组默认验收机位中最粗的一个",
    "shape_hausdorff_mm": "同 shape_p95_mm（同一类，同一 TOL）",
    "shape_max_mm": "同 shape_p95_mm（同一类，同一 TOL）",
    "normal_p95_deg": "15° = 合同值（common/04 §7）；mcd 1.617° 只说明「旋 0.5° 可检出」",
    "new_boundary_mm": "新增边界总长（已减源开边界/设计开口）；任何 >0 都是缺陷 → HARD",
    "new_boundary_edges": "新增边界边数；任何 >0 都是缺陷 → HARD",
    "seam_tear_mm": "缝合撕裂总长；单对拉开量 >seam_tear_gap_mm=0.5 mm（可检下限）才计入",
    "seam_tear_pairs": "源侧重合顶点对（缝合双份）被拉开的对数；>0 → HARD",
    "new_selfint_pairs": "intra_component 新增自交对；源基准 = 0，计数精确（1 对即可报）",
    "new_flip_tris": "三角级翻面；源基准 = 0（占比 >10% 另判 HARD 的旧逻辑保留在 note 里）",
    "tex_p95": "合同「差>8」；mcd 1.0/255 只说明 1 级亮度差可检出",
    "sink_mm": "合同「≥−0.5 mm PASS」（负 = 陷入）；mcd 0.491 mm 只说明可检出深度",
    "stretch_frac": "合同：越界边占比 ≤5% PASS / >10% HARD",
    "texel_frac": "合同：比 >1.30 的面 ≤3% PASS / >6% HARD",
    "stretch_max": "门禁按 |比值−1| 比：1.15 ⇒ 偏离线 0.15",
    "texel_max": "门禁按 |比值−1| 比：1.30 ⇒ 偏离线 0.30",
}

# 阈值出处：**容差**（TOL）的出处。mcd 是另一回事，见 TH_MCD / REPORT C4 第二栏。
TH_SRC = {}
for _k in TH:
    if _k.startswith("shape_"):
        TH_SRC[_k] = "待填（shape_tol 按 group 现算）"
    else:
        TH_SRC[_k] = CLS_DESC[TH_CLASS.get(_k, "ratio")]
    if _k in TH_SRC_EXTRA:
        TH_SRC[_k] = TH_SRC_EXTRA[_k] + "；" + TH_SRC[_k]

# ---------------------------------------------------------------- 仪器灵敏度（mcd，仅注记）
# **不参与判决**。规则：mcd = 连续 3 档注入都稳定检出且定位正确的最小注入量。
#   标 censored=True 的 = 测试档位下限已经检出，真实 mcd 可能更低（**测试档位下限已检出，
#   非灵敏度极限**）。读数 < mcd 时该量无分辨力（不可据此判 PASS）。
#   自然差异（同族 pair）不作阈值来源。
TH_MCD = dict(
    shape_p95_mm=dict(mcd=0.02, unit="mm", censored=True,
                      how="成片沿素体法向外移 0.02/0.05/0.1/0.2/0.5/1/2/4 mm；p95 响应 1:1（0.02→0.020）"),
    shape_max_mm=dict(mcd=0.024, unit="mm", censored=True,
                      how="同上注入；max 响应 = 注入量 ×1.18（0.02→0.024）"),
    normal_p95_deg=dict(mcd=1.617, unit="deg", censored=True,
                        how="成片绕轴旋 0.5/1/2/5/10/20/40°；p95 响应 = 注入 ×3.2（0.5°→1.617°）"),
    stretch_max=dict(mcd=0.2377, unit="ratio-1", censored=True,
                     how="成片缩放 1.02/1.05/1.10/1.20/1.43；边长比 max 偏离 = 0.2377"),
    texel_max=dict(mcd=0.2357, unit="ratio-1", censored=True,
                   how="同上注入；纹素密度比 max 偏离 = 0.2357"),
    stretch_frac=dict(mcd=0.0125, unit="ratio", censored=True,
                      how="同上注入；越界边占比 1.25 %"),
    texel_frac=dict(mcd=0.0343, unit="ratio", censored=False,
                    how="同上注入；越界面占比 3.43 %（1.02 档为 0）"),
    tex_p95=dict(mcd=1.0, unit="0..255", censored=True,
                 how="贴图整体加亮 1/2/4/8/16；p95 响应 1:1"),
    tex_frac=dict(mcd=0.0894, unit="ratio", censored=False,
                  how="同上注入；>8 的三角占比 8.94 %（0/2/4 档为 0）"),
    sink_mm=dict(mcd=0.491, unit="mm", censored=False,
                 how="成片沿法向推入素体 0.25/0.5/1/2/4/8 mm；0.25~1 mm 无读数，2 mm 起 0.491"),
    sink_patch_cm2=dict(mcd=15.1244, unit="cm2", censored=False,
                        how="同上注入；陷入连续块最大面积 15.12 cm²（2 mm 档）"),
    stretch_patch_cm2=dict(mcd=21.2855, unit="cm2", censored=True,
                           how="缩放注入；边长比越界连续块 21.29 cm²（1.02 档）"),
    texel_patch_cm2=dict(mcd=29.1863, unit="cm2", censored=False,
                         how="缩放注入；纹素比越界连续块 29.19 cm²（1.05 档，1.02 档为 0）"),
    new_boundary_mm=dict(mcd=13.523, unit="mm", censored=False,
                         how="挖掉 1/2/4/10/20 个「三边全内部且顶点不在源开边界上」的三角；"
                             "读数与解析周长逐位相符（13.52/15.23/17.69/92.79/163.72）。"
                             "mcd 受网格粒度限制（最小 = 1 个三角的周长），不是灵敏度极限"),
    new_flip_tris=dict(mcd=2, unit="tri", censored=False,
                       how="镜面折叠一片（解析翻面数 2/10/58），仪器逐个三角对上；计数单位 = 1 三角"),
    new_selfint_pairs=dict(mcd=136, unit="pair", censored=True,
                           how="镜面折叠 58/120/200 三角 → 136/150/306 对新增；小折叠不与自身相交"
                               "（注入方法限制，非仪器限制：pair 计数是精确的）"),
    seam_tear_mm=dict(mcd=0.5, unit="mm", censored=False,
                      how="产物侧把与源某一焊接组对应的整片件平移 K=0.5/1/2/4/8 mm；"
                          "M4 新判据读数 = K（逐位），M13 断口 = 同一 K（对照见 H2 表）"),
)
TH_SRC_EXTRA_UNUSED = None

# ---------------- D1（本轮标定）：float 「源相对」口径的阈值
# 出处：out/scratch/fid_wire/d1_thresholds.json（注入扫描 + 源件 d_src 直方图），标定脚本 d1_calib.py。
#  * review_mm = 10.0 = 稳定检出的最小注入量 5 mm × 2
#  * hard_mm   = 20.0 = 同上 × 4
#  * hug_mm    = 23.5 =（废弃）初版拍的；标定后改用 12.03，见 TH_FLOAT_DEFECT
#  “稳定检出”判据：注入后 defect 增量 ≥ 3σ_noise（σ=1.146 mm，贴合块零注入的 MAD），
#  且 100% 顶点超 σ；1/2/3 mm 不满足，5 mm 起才满足。
#  * hug_mm    = 12.03 = 源件 d_src 直方图贴合峰之后**第一个**局部极小 bin 中心（8–60 mm 段）
#  注：hug 取值不敏感（d1_hug_sens.json：12.03/25.5/54.24 三档下 top 与 socks 读数完全一致，
#  rebuilt 面积只差 1.1%），所以不必在它上面死磕。
#  “稳定检出”判据：注入后 defect **增量** ≥ 3σ_noise（σ=1.146 mm，贴合块零注入的 MAD），
#  且 80% 顶点超 3σ；1/2/3 mm 不满足，5 mm 起才满足（1 mm 增量 0.85σ、2 mm 1.7σ、
#  3 mm 2.56σ、5 mm 4.28σ）。旧判据要求 |med/inject−1|≤0.2，被本底 +2.1 mm 系统偏置带歪，
#  把 5 mm 算成 1.405 误判不稳、拖到 12 mm 才“稳定”，阈值因此虚高，已改。
TH_FLOAT_DEFECT = dict(review_mm=10.0, hard_mm=20.0, hug_mm=12.03,
                       noise_sigma_mm=1.146, min_detectable_mm=5.0,
                       clearance_mm=1.2,
                       src="注入扫描 1/2/3/5/8/12 mm；5 mm=最小稳定检出（增量 4.28σ），"
                           "×2=REVIEW、×4=HARD；hug 取源件 d_src 直方图贴合峰后第一个局部极小（12.03 mm）；"
                           "clearance=1.2 mm 是「必要适配」的净空目标：源件穿入基线时产物只须外移到"
                           "净空（不是越远越好），超出部分才叫浮空",
                       sens_src="clearance 敏感性 0.6/1.2/2.0 mm 三档读数见 REPORT §E1")

# ---------------------------------------------------------------- 门禁契约（R6）
# 把每项的判决口径钉死：线 / 判定口径 / 依据文档章节。REPORT 原样输出这张表。
# **数值一律由 TH / TH_MCD 现算**（不再手写数字）：手写过的后果就是散文写 ≤2.0 而门禁读 0.040。
# 特殊情形不是放过，是换成另一条计量。
def gate_contract():
    _stp, _sts = shape_tol("top"), shape_tol("sock")
    return [
    dict(key="shape_p95_mm",
         line="TOL = 验收机位 1 px（REVIEW）/ 2 px（HARD）：top %.4f / %.4f mm；"
              "sock %.4f / %.4f mm（mm/px = 1000·2·d·tan(fov/2)/size，取最粗机位）"
              % (_stp["review_mm"], _stp["hard_mm"], _sts["review_mm"], _sts["hard_mm"]),
         exempt="姿态改变（踬脚/回平足）与体型差引起的整体位移 → REVIEW + 理由，不当 HARD",
         doc="common/06 §2·§3；common/13 §6；AGENTS 约束3（验收以视觉为主）"),
    dict(key="shape_hausdorff_mm",
         line="同 shape_p95_mm 一类（形状距离）：top %.4f / %.4f mm；sock %.4f / %.4f mm"
              % (_stp["review_mm"], _stp["hard_mm"], _sts["review_mm"], _sts["hard_mm"]),
         exempt="同上；单点孤立尖尖只算 REVIEW", doc="common/06 §3"),
    dict(key="normal_p95_deg", line="≤%.1f° PASS；>%.1f° HARD（强度类，策略值）"
              % (TH["normal_p95_deg"], TH["normal_p95_deg"] * 2),
         exempt="薄壳配件两面法向相反（设计），不计入；看 |dot| 对齐度而非带符号夹角",
         doc="common/04 §7；common/06 §6"),
    dict(key="stretch_frac",
         line="越界边占比 ≤%.0f%% PASS；>%.0f%% HARD（策略值）"
              % (TH["stretch_frac"] * 100, TH["stretch_frac"] * 200),
         exempt="**必要区（陷体处）放开边长比门禁**，只保留折叠/自交门禁（否则陷体修复被边长比卡死）",
         doc="common/13 §6（必要区净空优先）；§7（不得按轴缩比丢剖面幅度）"),
    dict(key="texel_frac / texel_p95",
         line="比 >%.2f 的面 ≤%.0f%% PASS；>%.0f%% HARD（策略值）"
              % (TH["texel_hi"], TH["texel_frac"] * 100, TH["texel_frac"] * 200),
         exempt="同上（必要区）；UV 不变而几何被拉大才计入", doc="common/06 §20.9"),
    dict(key="new_boundary_mm / new_boundary_edges",
         line="计数/长度类 TOL = 0：总长 >0 或新边数 >0 即 HARD（任何新增都是缺陷，与灵敏度无关）",
         exempt="源设计开口不动（脚底开口环/趾端开口/下摆扇贝）；只认「对不上源边界」的新边",
         doc="common/06 §20.2；common/13 §6"),
    dict(key="seam_tear_mm / seam_tear_pairs",
         line="计数/长度类 TOL = 0：撕裂总长 >0 或对数 >0 即 HARD"
              "（单对拉开量 >%.1f mm 才计入，那是可检下限，不是容差）"
              % TH["seam_tear_gap_mm"],
         exempt="源侧位置重合顶点对本来就是缝合线两侧（设计）；只判「产物把它们拉开」的部分。"
                "未配上对应关系的组不计（judged_pairs 单列）；不与 new_boundary_mm 重复计数",
         doc="M4 第二判据；test: H2 注入 0.5/1/2/4/8 mm（读数=K，与 M13 断口一致）"),
    dict(key="tex_p95 / tex_frac / reproj_frac",
         line="源 artwork 内容下限：差>%.0f 的三角 ≤%.0f%%；重投影不符像素 ≤%.0f%%"
              % (TH["tex_p95"], TH["tex_frac"] * 100, TH["reproj_frac"] * 100),
         exempt="padding/mip 色差不算（只算岛内）；重投影判决用 snap 后的口径",
         doc="common/06 §20.6·§20.8"),
    dict(key="sink_mm", line="到素体最小有符号距离 ≥%.1f mm PASS；<%.1f mm HARD（策略值）"
              % (TH["sink_mm"], TH["sink_mm"] * 2),
         exempt="**内壁在肉里 = 设计**（法线朝内 + 半径贴近体轴，被同件外壁包住，任何视角不可见）不算陷体；"
               "须给可见性结论", doc="common/04 §6·§7；common/06 §6"),
    dict(key="sole_coverage", line="源脚底开口环被朝下面覆盖 ≥0.95 PASS",
         exempt="源件本来无袜底/闭口 → 交付保留开口，sole_coverage 记 N/A 而非 0；"
               "不得 invent 源件没有的封闭结构来刷这个数", doc="common/13 §6；common/06 §20.2"),
    dict(key="new_selfint_pairs", line="intra_component 新增 =0 PASS；>0 HARD",
         exempt="件间设计性交叉（吊带跨衣身、蝴蝶结跨袜筒）单列 inter_component，"
               "只在「源无、产物有」时定罪，并必须列出是哪两件", doc="common/06 §7（假阴性）；§20.4"),
    dict(key="new_flip_tris", line="=0 PASS；占比 >10% HARD",
         exempt="源基准本身就是 0，无特殊口径；翻转必须用产物自身绕向测",
         doc="common/06 §3"),
    dict(key="solo_iou_min", line="≥0.95 PASS", exempt="无（形状硬指标）", doc="common/06 §20.2"),
    dict(key="m10_*", line="顶点级与**面级弦切**必须都过；面级由 N=10 重心采样决定",
         exempt="面级 inside_ratio=0 优先于顶点最小值（顶点干净≠面干净）", doc="common/04 §3"),
    dict(key="m11_ring_amp_ratio", line="幅度比∈[0.9,1.1] PASS；[0.7,1.3] REVIEW；否则 HARD",
         exempt="环配不上（周长/环心不匹配）→ 标 `?`，不猜；源无齿形/荷叶边的环不比",
         doc="common/04 §13；common/13 §6·§7"),
    dict(key="m11_attach_rigid_mm", line="飘带/蝴蝶结/散件 件内两两距离变化 ≤0.05 mm PASS",
         exempt="环件（角向覆盖 ≥10/12 且平均半径 ≥宿主 0.6 倍）允许逐顶点径向贴体，不按刚体判",
         doc="common/04 §14"),
    dict(key="m11_pattern_period_ratio", line="∈[0.95,1.05] PASS，否则 REVIEW",
         exempt="岛内图案非周期（自相关无显著峰）→ N/A", doc="common/13 §6·§7（菱格图案是设计特征）"),
    # ---------------- C1 / C2（覆盖率不足 → 降级 REVIEW）
    dict(key="unpaired_frac", line=">0.05 REVIEW（逐点量覆盖率不足，M1/M2/M3/M11 结论降级）",
         exempt="无：这是**覆盖率**线，不是量值线。歧义判据 = UV 候选差 < uv_tol×0.1 且"
                "空间间隙 < corr_gap_mm；只有空间分得开才配对", doc="common/06 §20.2；common/13 §6"),
    dict(key="flip_coverage", line="<0.95 REVIEW（翻面数不可作结论）",
         exempt="unjudged 分 4 类（nomap/notri/degenerate/coincident）逐一列；不得把"
                "「配不上」当成「没翻面」", doc="common/06 §3（假阴性）"),
    # ---------------- C3（稀疏缺陷看 max / patch）
    dict(key="shape_max_mm / sink_p95_mm / stretch_max / texel_max / *_patch_cm2",
         line="分布型量**同时**报 p50/p95/p99/max + 超阈连续块面积；门禁取 max 与 patch 中更紧者"
              "（shape_max 类同 shape_p95；stretch_max/texel_max 的 TOL = |比值−1| 的偏离线）",
         exempt="单点尖刺：patch=0 只进 max；成片缺陷：max 与 patch 同时报。p95=0 不代表没缺陷",
         doc="common/06 §3·§6"),
    # ---------------- C4（阈值语义）
    dict(key="全部量值线",
         line="**TOL（容差，判决用）≠ MCD（灵敏度，仅注记）**：计数/长度类 TOL=0；"
              "形状类 TOL=验收机位 1 px（HARD 2 px）；比值/强度类 TOL=策略参数；"
              "贴图类 TOL=源 artwork 内容下限。mcd 只回答「能不能看见」，"
              "不回答「允许多少」",
         exempt="mcd 由「连续 3 档注入稳定检出且定位正确」的最小档给出；censored 档如实标"
                "「测试档位下限已检出，非灵敏度极限」。自然差异（同族 pair）不作阈值来源",
         doc="common/13 §6·§7；common/14 §阈值语义"),
    # ---------------- C5（判决权 / 适配声明）
    dict(key="adaptation 声明", line="--declare-adaptation 显式给出区域与理由；区内不计 HARD，区外照旧 HARD",
         exempt="没有声明文件 → 一处都不计入。声明必须能划范围（y 带或 box），否则拒收",
         doc="common/13 §6"),
    dict(key="必要区（陷体处）", line="允许拉伸，但**须无折叠、无自交**；量值如实报，不另计",
         exempt="stretch_frac/texel_frac 在必要区放开，new_flip_tris/new_selfint_pairs 一处不放",
         doc="common/13 §6"),
    dict(key="内壁在肉里", line="法线朝内 + 半径贴近体轴 + 被同件外壁包住（任何视角不可见）→ 设计",
         exempt="必须给可见性结论；不可见才不计 sink 线", doc="common/04 §6·§7"),
    dict(key="源设计开口", line="源件本就有的开口（脚底环/趾端/下摆）不因「没封口」定罪",
         exempt="不得 invent 源件没有的封闭结构来刷覆盖率/边界线", doc="common/06 §20.2"),
    dict(key="件间设计性交叉", line="只看 intra_component；inter_component 单列并列出是哪两件",
         exempt="吊带跨衣身、蝴蝶结跨袜筒等设计性交叉，只在「源无且分量列绝」时定罪",
         doc="common/06 §20.4"),
    dict(key="设计性悬空", line="以**源相对**口径判（源件对应处也悬空则不算新增）",
         exempt="float 的量值由 V 侧口径改，本工具只写契约、只报数", doc="common/04 §3；common/13 §6"),
    dict(key="判决权",
         line="剪影（素体 / 整衣 / 单件）= **VERIFIED**；穿模域**已不再「待素体基线对齐」**，"
              "但其中 sink 深度 / float 间隙 / split 漂移 / strain / 衣物色差 / 露皮质心仍 = **UNVERIFIABLE**。"
              "本工具只出读数与门禁状态，不出「通过 / 不通过」的最终结论",
         exempt="读数与判决权分开：读数可以是 HARD，但「这个 HARD 算不算交付不过」只有 VERIFIED 的类能定。"
                "口径来源见下方「判决权」表（authority.json）",
         doc="authority.json:verdict; fid_body/B_REPORT.md §B1; fid_wire/D_REPORT.md §D3"),
    dict(key="剪影机位下限 piece_min_px",
         line="单件剪影只在**件像素 ≥ %d px** 的机位判决；低于该档不判该件（读数照出，判决标「不判」）"
              % 54000,
         exempt="素体剪影 / 整衣剪影不受此限（整衣像素恒 > 该档）",
         doc="authority.json:contract.piece_min_px_note；D3：socks 7 档最小 IoU 0.9149、5.4e4 px 档 0.9577"
             "（torso 机位 1.6e4 px 的 0.6955 是遮挡/共边，不是件形错）"),
    dict(key="基线尺寸（baked / bind）",
         line="**不许用常数 0.92**：baked_over_bind = 0.160·slider0 + 0.840（R² = 1.000000，5 档实测）；"
              "取法 = 直接量 BakeMesh 身高 ÷ sharedMesh 身高，按角色各自取",
         exempt="Umeyama 相似拟合（s = 1.084462）只作交叉核对，不作定标来源",
         doc="authority.json:d5_bake_scale；D5（滑条 0 → 0.840/0.880/0.920/0.960/1.000）"),
    ]

# ---------------------------------------------------------------- 判决权（E2 并入：authority.json + B1 + D3/D5）
# 只做「读数 → 判决权」的翻译，不新增读数。数字全部抄自：
#   out/scratch/fid_authority/authority.json（verdict / contract / b1_realign / d3_socks / d5_bake_scale）
#   out/scratch/fid_body/B_REPORT.md（B1 两态 IoU 表）；out/scratch/fid_wire/D_REPORT.md（D3/D5）
AUTHORITY = dict(
    src=["fid_authority/authority.json", "fid_body/B_REPORT.md", "fid_wire/D_REPORT.md"],
    contract=dict(iou_body_verified=0.95, iou_cloth_verified=0.90, iou_piece_verified=0.90,
                  piece_min_px=54000, skin_front_iou_verified=0.50,
                  skin_front_centroid_px_verified=20.0, color_mean_abs_verified=32.0),
    measured=dict(iou_body_min=0.9718, iou_body_max=0.9945,
                  iou_cloth_default=0.9254, iou_cloth_custom=0.9093,
                  iou_cloth_raw_min_default=0.9021,
                  iou_piece_top=0.9235, iou_piece_socks_min=0.9149, iou_piece_socks_max=0.9615,
                  iou_piece_socks_px_at_min=54000,
                  skin_front_iou_max=0.9066, centroid_dist_px_max=106.9,
                  color_mean_abs_cloth_min=43.51,
                  bind_height_m=1.458658, baked_height_m=1.341967,
                  baked_over_bind=0.920002, umeyama_s=1.084462),
    verdict=dict(silhouette_body="VERIFIED", silhouette_cloth="VERIFIED",
                 silhouette_piece_top="VERIFIED", silhouette_piece_socks="VERIFIED",
                 silhouette_cloth_no_calib="VERIFIED",
                 sink_depth_mm="UNVERIFIABLE", float_gap_mm="UNVERIFIABLE",
                 split_drift_mm="UNVERIFIABLE", strain_ratio="UNVERIFIABLE",
                 cloth_color_under_game_light="UNVERIFIABLE",
                 skin_front_position="UNVERIFIABLE"),
    verdict_reason=dict(
        sink_depth_mm="像素通道只有遮挡关系，没有深度；剪影对到 0.97 只说明「看得见的轮廓」一致",
        float_gap_mm="浮空间隙两端都在衣物背面/内部，像素上看不到",
        split_drift_mm="缝合点漂移在 UV 上不产生可辨像素差",
        strain_ratio="应变是边长比，单张图无尺度基准",
        skin_front_position="露皮只剩躯干机位手臂/颈，离线是绑定姿势与实拍 tpose 差 ≤10.7 mm",
        cloth_color_under_game_light="game 光照未知，增益/仿射后仍 43.2 > 32"),
    bake_scale=dict(law="baked_over_bind = 0.160000·slider0 + 0.840001", r2=1.000000,
                    points=[[0.0, 0.840001], [0.25, 0.880001], [0.5, 0.920001],
                            [0.75, 0.960001], [1.0, 1.000001]],
                    how="直接量 BakeMesh 身高 ÷ sharedMesh 身高，按角色取；不是常数，不许用 0.92",
                    crosscheck_umeyama_s=1.084462,
                    note="hanabi 卡 slider0=0.62 读自卡片文件；第二角色实测重量未拿到（换卡 meshDump NRE）"),
)

# ---------------------------------------------------------------- 相机表（与 tex_render.VIEWS 同名同值）
# tex_render 的 VIEWS 定义在它的 main() 里（不可改），这里按名字取同值，保证同机位。
CAMERAS = {
    "sock": {
        "legs": ((0.0, 0.45, 0.95), (0.0, 0.28, 0.0), 30.0),
        "footF": ((0.10, 0.13, 0.55), (0.09, 0.05, 0.03), 26.0),
        "ankleL": ((-0.42, 0.42, 0.52), (-0.085, 0.17, 0.0), 26.0),
        "footFL": ((-0.10, 0.13, 0.55), (-0.09, 0.05, 0.03), 26.0),
        "legL": ((-0.95, 0.62, 0.55), (-0.06, 0.45, 0.0), 30.0),
    },
    "top": {
        "torsoF": ((0.0, 1.15, 1.55), (0.0, 1.02, 0.0), 26.0),
        "torso3Q": ((0.85, 1.20, 1.30), (0.0, 1.05, 0.0), 26.0),
        "torsoL": ((-0.90, 1.10, 0.55), (-0.05, 1.05, 0.0), 26.0),
        "hipF": ((0.0, 0.90, 1.05), (0.0, 0.86, 0.0), 26.0),
    },
}
DEFAULT_VIEWS = {"sock": "legs,footF,ankleL", "top": "torsoF,torso3Q,hipF"}

# ---------------------------------------------------------------- 形状类 TOL（按验收机位现算）
# 为什么用像素：AGENTS 约束3「验收以视觉为主」。形状偏差能不能被看见，取决于验收图里
# 占几个像素；用 mm 拍一个绝对数既不可比（近距离机位与远景机位差 3 倍），也容易被历史值带偏。
# 换算式：mm_per_px = 1000 · 2·d·tan(fov/2) / size（d = |eye−target|，size 取 --size 默认 760）。
# 取该组**默认验收机位中最粗的一个**（mm/px 最大）→ 不把「近景才看得见」当成硬线；
# 逐机位数值在 REPORT C4 表里全部列出。
TH_RENDER_SIZE = 760

def mm_per_px_of(cam, size=None):
    eye, target, fov = cam
    d = float(np.linalg.norm(np.asarray(eye, float) - np.asarray(target, float)))
    return 1000.0 * 2.0 * d * float(np.tan(np.radians(float(fov) / 2.0))) / float(
        size or TH_RENDER_SIZE)

def shape_tol(group="top", views=None, size=None):
    """形状距离类的 TOL = 验收机位 1 像素（REVIEW）/ 2 像素（HARD）的世界尺寸。"""
    size = int(float(size or TH_RENDER_SIZE))
    vs = views if isinstance(views, (list, tuple)) else \
        [v.strip() for v in str(views or DEFAULT_VIEWS.get(group, "torsoF")).split(",")]
    cam = CAMERAS.get(group, CAMERAS["top"])
    per = {v: round(mm_per_px_of(cam[v], size), 4) for v in vs if v in cam}
    if not per:
        per = {"torsoF": round(mm_per_px_of(CAMERAS["top"]["torsoF"], size), 4)}
    mmpp = max(per.values())
    return dict(group=group, size=size, views=list(per.keys()), mm_per_px=per,
                review_mm=round(mmpp, 4), hard_mm=round(2.0 * mmpp, 4),
                rule="REVIEW = 1 px（最粗验收机位）/ HARD = 2 px",
                formula="mm/px = 1000·2·d·tan(fov/2)/size；d = |eye−target|")

for _g in ("top", "sock"):
    _st = shape_tol(_g)
    for _k in ("shape_p95_mm", "shape_max_mm", "shape_hausdorff_mm"):
        TH[_k] = _st["review_mm"]
        TH_SRC[_k] = ("%s（%s：REVIEW %.4f mm = 1 px / HARD %.4f mm = 2 px；逐机位 %s）"
                      % (TH_SRC_EXTRA.get(_k, CLS_DESC["shape"]), _g, _st["review_mm"],
                         _st["hard_mm"],
                         "、".join("%s %.4f" % (k, v) for k, v in _st["mm_per_px"].items())))
# 模块默认值取 top 组；**每件的实际生效值由 build_gate 按 group/机位重算**（rep["thresholds"]）
_st = shape_tol("top")
for _k in ("shape_p95_mm", "shape_max_mm", "shape_hausdorff_mm"):
    TH[_k] = _st["review_mm"]
    TH_SRC[_k] = ("%s（默认 top：REVIEW %.4f mm = 1 px / HARD %.4f mm = 2 px；逐机位 %s；"
                  "build_gate 按 group 重算）"
                  % (TH_SRC_EXTRA.get(_k, CLS_DESC["shape"]), _st["review_mm"],
                     _st["hard_mm"],
                     "、".join("%s %.4f" % (k, v) for k, v in _st["mm_per_px"].items())))

# ---------------------------------------------------------------- 小工具
def group_of(name):
    n = (name or "").lower()
    return "top" if ("top" in n or "cloth" in n or "shirt" in n) else "sock"

def pct(v, keys=("p50", "p95", "p99", "max"), scale=1.0, nd=3):
    v = np.asarray(v, np.float64)
    if v.size == 0:
        return {k: None for k in keys}
    d = {"p50": np.percentile(v, 50), "p95": np.percentile(v, 95), "p99": np.percentile(v, 99),
         "max": v.max(), "min": v.min(), "mean": v.mean()}
    return {k: round(float(d[k]) * scale, nd) for k in keys}

def load_npz_generic(path):
    """读源导出 / 产物导出（兼容 pos/positions、uv/uv0、tri/triangles 两套键名）。"""
    d = np.load(path, allow_pickle=True)
    pos = np.asarray(d["positions"] if "positions" in d.files else d["pos"], np.float64)
    if "uv0" in d.files:
        uv = np.asarray(d["uv0"], np.float64)
    elif "uv" in d.files:
        uv = np.asarray(d["uv"], np.float64)
    else:
        uv = np.zeros((len(pos), 2), np.float64)
    t = np.asarray(d["triangles"] if "triangles" in d.files else d["tri"], np.int64)
    tex = None
    if "tex" in d.files:
        tex = np.asarray(d["tex"], np.uint8)
    return dict(pos=pos, uv=uv, tri=t.reshape(-1, 3), tex=tex)

# ---------------------------------------------------------------- M0 对应
def pos_weld_groups(pos, tol=1.0e-6):
    """按位置焊接：距离 ≤ tol 的顶点归为同一组，返回 gid（0..g-1）。

    C1 用：UV 缝两侧的双份顶点位置完全重合（同一 3D 点、两份 UV），它们之间的
    「对应歧义」不是真歧义。焊接后同组只算一个代表，歧义自然归零。
    """
    from scipy.spatial import cKDTree
    pos = np.asarray(pos, np.float64)
    n = len(pos)
    par = np.arange(n)

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    if n > 1:
        pr = cKDTree(pos).query_pairs(r=float(tol), output_type="ndarray")
        for a, b in pr:
            ra, rb = find(int(a)), find(int(b))
            if ra != rb:
                par[ra] = rb
    root = np.array([find(i) for i in range(n)], np.int64)
    _u, inv = np.unique(root, return_inverse=True)
    return inv.reshape(-1).astype(np.int64)

def weld_representatives(pos, tol=1.0e-6):
    """返回 (gid, rep)：rep[i] = i 所在焊接组的最小下标（组代表）。"""
    gid = pos_weld_groups(pos, tol)
    rep = np.full(len(gid), -1, np.int64)
    first = {}
    for i, g in enumerate(gid.tolist()):
        if g not in first:
            first[g] = i
        rep[i] = first[g]
    return gid, rep

def build_correspondence(S_pos, S_uv, P_pos, P_uv, digits=4, fit_min_y=0.0, uv_tol=1.0e-3,
                         weld_tol=1.0e-6, corr_gap_mm=0.05):
    """UV 键（round 到 1e-4）建源↔产物顶点对应；返回对应数组与相似拟合结果。

    两段：
      1) 严格键相等（round 到 1e-4 的键完全相同）—— 这是口径要求的对应方式；
      2) 键不相等但 UV 距离 ≤ uv_tol 的，按 UV 最近邻补上（产物图集 UV 有量化/重排，
         严格键相等的命中率往往不到一半，只靠它就等于把大半产物顶点当 added，
         会把 M0~M7 全部带偏）；两段命中数分开记在读数里。

    C1（歧义对处理）：
      a) 源侧先按**位置**焊接（tol = weld_tol），同组只留一个代表 —— UV 缝双份顶点的
         候选塌缩成一个，这类「歧义」应归零；塌缩掉的个数记 `amb_seam_dup`。
      b) 塌缩后仍多候选 = **真歧义**（不同位置的点 UV 相近）。用粗配准 s/R/t 算候选
         的空间距离，只有「次小 − 最小 > corr_gap_mm」才算可信；否则标 `unpaired`
         （pp2s 置 −1，**不参与任何逐点量**），并报 `unpaired_frac`。
    """
    from scipy.spatial import cKDTree
    S_pos = np.asarray(S_pos, np.float64)
    P_pos = np.asarray(P_pos, np.float64)
    ks = np.round(np.asarray(S_uv, np.float64), digits)
    kp = np.round(np.asarray(P_uv, np.float64), digits)
    gid_s, rep_s = weld_representatives(S_pos, weld_tol)
    n_sgroups = (int(gid_s.max()) + 1) if len(gid_s) else 0
    ds, dp = defaultdict(set), defaultdict(list)
    for i in range(len(ks)):
        ds[tuple(ks[i])].add(int(rep_s[i]))       # 焊接组代表：同组只算一个候选
    for i in range(len(kp)):
        dp[tuple(kp[i])].append(i)
    raw_s = defaultdict(int)                      # 焊接前一个 UV 键上有几个源顶点
    for i in range(len(ks)):
        raw_s[tuple(ks[i])] += 1

    one, multi, miss = [], [], []
    for k, pl in dp.items():
        sl = ds.get(k)
        if not sl:
            miss.extend(pl)
            continue
        sl = sorted(sl)
        if len(pl) == 1 and len(sl) == 1:
            one.append((pl[0], sl[0]))
        else:
            multi.append((pl, sl))

    pairs = list(one)
    if len(pairs) >= 3:
        A = np.array([S_pos[s] for _p, s in pairs])
        B = np.array([P_pos[p] for p, _s in pairs])
        sel = B[:, 1] >= fit_min_y
        if sel.sum() >= 3:
            A, B = A[sel], B[sel]
        s, R, t, _m = cod.fit_similarity(A, B)
    elif len(multi) > 0:
        # C1 查出：全部键都是多对多时（UV 拆份网格常见），上面这条 1:1 拟合拿不到初值，
        # AS 停在 s=1/R=I/t=0，之后的空间消歧就是在**没配准的坐标系**里做的 —— 相似变换
        # 注入实测 54/596 个顶点因此被误判成「歧义分不开」。这里先用**位置最近**做 3 轮
        # ICP 只为求 s/R/t（对应关系仍然只认 UV，位置只服务于「配准初值」与「消歧」）。
        s, R, t = 1.0, np.eye(3), np.zeros(3)
        _Aall = np.asarray(S_pos, np.float64)
        for _it in range(3):
            _AS = (s * (R @ _Aall.T)).T + t
            _d, _i = cKDTree(_AS).query(np.asarray(P_pos, np.float64), k=1)
            _i = np.asarray(_i, np.int64)
            _sel = np.asarray(P_pos, np.float64)[:, 1] >= fit_min_y
            if _sel.sum() >= 3:
                s, R, t, _m = cod.fit_similarity(_Aall[_i[_sel]],
                                                 np.asarray(P_pos, np.float64)[_sel])
            else:
                s, R, t, _m = cod.fit_similarity(_Aall[_i], np.asarray(P_pos, np.float64))
    else:
        s, R, t = 1.0, np.eye(3), np.zeros(3)
    AS = (s * (R @ np.asarray(S_pos, np.float64).T)).T + t

    n_amb_raw = 0
    ws = dict(amb_seam_dup=0, amb_true=0, amb_space_resolved=0, unpaired=0,
              amb_key_multi=0, amb_worst=0.0)
    gap_hist = []
    amb_by_p = {}
    corr_gap_m = float(corr_gap_mm) * 1e-3
    harmon_m = float(TH["amb_harmless_mm"]) * 1e-3

    # 多对多键：候选 >1 时进入空间一致性判定（候选里同焊接组的已塌缩）
    for pl, sl in multi:
        sl = np.asarray(sl, np.int64)
        d = np.linalg.norm(P_pos[pl][:, None, :] - AS[sl][None, :, :], axis=2)
        order = np.argsort(d, 1)
        for row, p in enumerate(pl):
            if len(sl) == 1:
                pairs.append((int(p), int(sl[0])))
                continue
            o = order[row]
            dd = d[row, o]
            gap_sp = float(dd[1] - dd[0])
            gap_hist.append(gap_sp * 1000.0)
            # 两个候选**位置重合**（<0.1 mm）时选谁都一样，逐点量不可能受影响 -> 直接取近，
            # 记成类 A（源同位置双份），不算未配对。C1 注入（相似变换 P01）查出：
            # 缺这一条时，位置孪生对会被判成「歧义分不开」而整片掉出逐点量。
            _coinc_sp = float(np.linalg.norm(AS[sl[o[0]]] - AS[sl[o[1]]])) < harmon_m
            n_amb_raw += 1                       # 读数口径：候选可交换 <=> 算一次歧义
            if gap_sp > corr_gap_m or _coinc_sp:
                pairs.append((int(p), int(sl[o[0]])))
                if _coinc_sp and gap_sp <= corr_gap_m:
                    ws["amb_seam_dup"] += 1
                else:
                    ws["amb_space_resolved"] += 1
            else:
                ws["amb_key_multi"] += 1
                ws["amb_true"] += 1
                ws["unpaired"] += 1
                amb_by_p[int(p)] = dict(kind="key_multi",
                                        space_gap_mm=round(gap_sp * 1000, 6),
                                        cand=[int(x) for x in sl[o[:4]]])
    n_exact = len(pairs)

    # 补：严格键没命中但 UV 距离 ≤ uv_tol 的产物顶点，按 UV 最近邻配
    # C1：候选先按**原始全顶点**查询（不焊接）用于**分类计数**，再按焊接组代表去重用于配对。
    #   类 A = 候选对彼此位置重合（UV 缝双份顶点）→ 焊接后塌缩，不该算歧义；
    #   类 B = 不同位置的点 UV 相近 → 真歧义，靠空间一致性判，判不了就 unpaired。
    amb_tol = uv_tol * 0.1
    n_near = 0
    if miss:
        kk = min(16, len(ks))
        stree_all = cKDTree(ks)
        d_uv, idx_uv = stree_all.query(np.asarray(P_uv, np.float64)[miss], k=kk)
        d_uv = np.asarray(d_uv, np.float64).reshape(len(miss), kk)
        idx_uv = np.asarray(idx_uv, np.int64).reshape(len(miss), kk)
        for row, p in enumerate(miss):
            raw = [(float(d_uv[row, j]), int(idx_uv[row, j])) for j in range(kk)
                   if d_uv[row, j] <= uv_tol]
            if not raw:
                continue
            # 按焊接组代表去重（同组只留 UV 距离最小的那份）
            best = {}
            for du, sv in raw:
                r0 = int(rep_s[sv])
                if r0 not in best or du < best[r0][0]:
                    best[r0] = (du, sv)
            cand = [best[k0] for k0 in sorted(best, key=lambda k0: best[k0][0])]
            dd = np.array([max(a[0], 1e-12) for a in cand])
            dv = np.array([np.linalg.norm(P_pos[p] - AS[sv]) for _du, sv in cand])
            o = np.lexsort((dv, dd))
            gap_uv = float(dd.min() - np.sort(dd)[1]) if len(cand) > 1 else None
            if len(cand) > 1 and gap_uv is not None and gap_uv < amb_tol:
                n_amb_raw += 1
                ws["amb_worst"] = max(ws["amb_worst"], -gap_uv)
                # 分类：原始候选的前两位是否同一焊接组
                g0 = int(gid_s[raw[0][1]])
                g1 = int(gid_s[raw[1][1]]) if len(raw) > 1 else -1
                if len(cand) == 1 or g0 == g1:
                    ws["amb_seam_dup"] += 1        # 类 A：UV 缝双份，焊接后已无歧义
                else:
                    ws["amb_true"] += 1             # 类 B：真歧义
                    gap_sp = float(np.sort(dv)[1] - np.sort(dv)[0])
                    gap_hist.append(gap_sp * 1000.0)
                    _o2 = np.argsort(dv)
                    _coinc_sp = float(np.linalg.norm(AS[cand[_o2[0]][1]]
                                                     - AS[cand[_o2[1]][1]])) < harmon_m
                    if _coinc_sp and gap_sp <= corr_gap_m:
                        ws["amb_seam_dup"] += 1      # 类 A（位置差在缝合精度内）
                    elif gap_sp > corr_gap_m:
                        ws["amb_space_resolved"] += 1
                    else:
                        ws["unpaired"] += 1
                        amb_by_p[int(p)] = dict(kind="uv_near",
                                                uv_gap=round(gap_uv, 9),
                                                space_gap_mm=round(gap_sp * 1000, 6),
                                                cand=[int(c[1]) for c in cand[:4]])
                        continue          # 不进 pairs -> pp2s 保持 −1
            pairs.append((int(p), int(cand[o[0]][1])))
            n_near += 1

    pp2s = np.full(len(P_pos), -1, np.int64)
    ps2p = np.full(len(S_pos), -1, np.int64)
    for p, sv in pairs:
        if pp2s[p] >= 0:
            continue
        pp2s[p] = sv
        if ps2p[sv] < 0:
            ps2p[sv] = p
    m = pp2s >= 0
    if m.any():
        A = np.asarray(S_pos, np.float64)[pp2s[m]]
        B = np.asarray(P_pos, np.float64)[m]
        if len(A) >= 3:
            sel = B[:, 1] >= fit_min_y
            if sel.sum() >= 3:
                s, R, t, mask = cod.fit_similarity(A[sel], B[sel])
            else:
                s, R, t, mask = cod.fit_similarity(A, B)
        res = np.linalg.norm((s * (R @ A.T)).T + t - B, axis=1)
    else:
        res = np.zeros(0)
    return dict(pp2s=pp2s, ps2p=ps2p, s=float(s), R=R, t=t, residual=res,
                uv_one_to_one=len(one), uv_multi_keys=len(multi), uv_key_digits=digits,
                uv_exact_key_pairs=n_exact, uv_tol_pairs=n_near, uv_tol=uv_tol,
                uv_amb_pairs=int(n_amb_raw + ws["amb_key_multi"]),
                uv_amb_tol=amb_tol,
                uv_amb_worst_gap=(-ws["amb_worst"] if n_amb_raw else None),
                amb_seam_dup=int(ws["amb_seam_dup"]), amb_true=int(ws["amb_true"]),
                amb_key_multi=int(ws["amb_key_multi"]),
                amb_space_resolved=int(ws["amb_space_resolved"]),
                unpaired=int(ws["unpaired"]),
                unpaired_frac=round(float(ws["unpaired"]) / max(len(P_pos), 1), 6),
                corr_gap_mm=float(corr_gap_mm), weld_tol_m=float(weld_tol),
                space_gap_mm_pct=dict(n=int(len(gap_hist)),
                                      p05=None if not gap_hist else round(float(
                                          np.percentile(gap_hist, 5)), 6),
                                      p50=None if not gap_hist else round(float(
                                          np.percentile(gap_hist, 50)), 6)),
                src_weld_groups=int(n_sgroups),
                uv_amb_examples=[dict(prod_vert=int(p), **v)
                                 for p, v in list(amb_by_p.items())[:8]])

# ---------------------------------------------------------------- 渲染（M8）
def _silhouette(img):
    return np.asarray(img.convert("RGB")).min(axis=2) < 245

def render_one(pieces, cam, W, H, atlas):
    eye, target, fov = cam
    return tr.render(pieces, np.asarray(eye, float), np.asarray(target, float), float(fov),
                     W, H, atlas=atlas)

def render_visual_sets(src, src_g, prod, a, out_dir):
    """solo_（无素体，源/产物同机位）+ asm_（产物+素体装配态）。"""
    views = [v.strip() for v in a.views.split(",") if v.strip()]
    W = int(a.size)
    H = int(a.size)
    cam = CAMERAS[group_of(a.name)]
    S_V, S_T = src_g["V"], src_g["T"]
    S_UV, S_N = src_g["uv"], src_g["nrm"]
    P_V, P_T, P_UV, P_N = prod["V"], prod["T"], prod["uv"], prod["nrm"]
    src_atlas = src["tex"] if src.get("tex") is not None else None
    prod_atlas = prod["tex"]
    body = None
    if os.path.exists(a.body):
        bd = np.load(a.body, allow_pickle=True)
        body = (np.asarray(bd["positions"], np.float64), np.asarray(bd["triangles"], np.int64).reshape(-1, 3))
    out = {}
    for view in views:
        if view not in cam:
            out[view] = dict(error="相机表里没有该视角 %r" % view)
            continue
        c = cam[view]
        ps = [(S_V, S_T, S_UV if src_atlas is not None else None, np.array([200, 200, 200], float), S_N)]
        pp = [(P_V, P_T, P_UV if prod_atlas is not None else None, np.array([150, 60, 70], float), P_N)]
        A = render_one(ps, c, W, H, src_atlas)
        B = render_one(pp, c, W, H, prod_atlas)
        Image.fromarray(A).save(os.path.join(out_dir, "solo_src_%s.png" % view))
        Image.fromarray(B).save(os.path.join(out_dir, "solo_prod_%s.png" % view))
        na, nb = A.astype(np.int16), B.astype(np.int16)
        d = np.abs(na - nb).mean(2)
        hot = d > 16
        diff = A.copy()
        diff[hot] = [255, 0, 0]
        Image.fromarray(diff).save(os.path.join(out_dir, "solo_diff_%s.png" % view))
        # 三图横排：源 | 产物 | 差异
        sheet = Image.new("RGB", (W * 3 + 12, H + 22), (255, 255, 255))
        for i, im in enumerate((Image.fromarray(A), Image.fromarray(B), Image.fromarray(diff))):
            sheet.paste(im, (i * (W + 6), 22))
        dr = ImageDraw.Draw(sheet)
        dr.text((6, 6), "%s  solo: 左=源(配准后)  中=产物  右=差异(红>16)" % view, fill=(20, 20, 20))
        sheet.save(os.path.join(out_dir, "solo_sheet_%s.png" % view))
        sa, sb = _silhouette(Image.fromarray(A)), _silhouette(Image.fromarray(B))
        iou = float((sa & sb).sum() / max((sa | sb).sum(), 1))
        out[view] = dict(iou=round(iou, 4), pix_diff_mean=round(float(d.mean()), 3),
                         hot_px=int(hot.sum()), hot_ratio=round(float(hot.mean()), 5),
                         src_px=int(sa.sum()), prod_px=int(sb.sum()))
        # 装配态：产物 + 素体，只看产物
        if body is not None:
            pins = [(body[0], body[1], None, tr.SKIN, None)] + pp
            C = render_one(pins, c, W, H, prod_atlas)
            Image.fromarray(C).save(os.path.join(out_dir, "asm_prod_%s.png" % view))
    return out

# ---------------------------------------------------------------- M5 重投影
def _raster_reproj(src_img, prod_img, S_uv, S_tri, P_uv, ps2p, tol=8.0, snap=True):
    """对每个源三角：用对应产物三角的 UV 采样产物图集，填进源 UV 区域。

    snap=True（判决口径）：已配上对应关系的源三角，**直接用源三角自己的 UV** 采样产物图集。
    理由：源与产物是同一套 UV 布局，产物 UV 被量化到 ~1/2048（~0.5 px），在高频区域
    （蕾丝/菱格）会把量化噪声算成“贴图不符”。snap 后 (b) 真正度量的是
    “源贴图里哪些内容没有被产物复现”。只有“产物新增/对不上源”的三角才用自身 UV。
    snap=False 保留原口径（raw），仅作为对照读数。

    两侧都在**同一采样位置**做双线性采样（产物图集 / 源图集各一份），否则“双线性重采样 vs
    最近像素”会凭空造出 9% 量级的不符像素（实测过：两图完全相同也会报 9.07%）。
    """
    Hs, Ws = src_img.shape[0], src_img.shape[1]
    canvas = np.zeros((Hs, Ws, 3), np.float64)
    canvas_s = np.zeros((Hs, Ws, 3), np.float64)
    cmask = np.zeros((Hs, Ws), bool)
    smask = np.zeros((Hs, Ws), np.uint8)
    n_done = 0
    n_skip = 0
    for t in range(len(S_tri)):
        s3 = S_tri[t]
        p3 = ps2p[s3]
        if (p3 < 0).any() or len(set(p3.tolist())) < 3:
            n_skip += 1
            continue
        su = S_uv[s3]
        pu = su if snap else P_uv[p3]
        # 源 UV 像素坐标
        sx = su[:, 0] * (Ws - 1)
        sy = (1.0 - su[:, 1]) * (Hs - 1)
        x0 = max(0, int(np.floor(sx.min())))
        x1 = min(Ws - 1, int(np.ceil(sx.max())))
        y0 = max(0, int(np.floor(sy.min())))
        y1 = min(Hs - 1, int(np.ceil(sy.max())))
        if x1 <= x0 or y1 <= y0:
            n_skip += 1
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        ax, bx, cx = sx[0], sx[1], sx[2]
        ay, by, cy = sy[0], sy[1], sy[2]
        den = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(den) < 1e-12:
            n_skip += 1
            continue
        w0 = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) / den
        w1 = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) / den
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
        if not inside.any():
            continue
        uu = w0[inside] * pu[0, 0] + w1[inside] * pu[1, 0] + w2[inside] * pu[2, 0]
        vv = w0[inside] * pu[0, 1] + w1[inside] * pu[1, 1] + w2[inside] * pu[2, 1]
        col = cod.sample_bilinear(prod_img, np.stack([uu, vv], 1))
        col_s = cod.sample_bilinear(src_img, np.stack([uu, vv], 1))
        yy, xx = np.where(inside)
        canvas[y0 + yy, x0 + xx] = col
        canvas_s[y0 + yy, x0 + xx] = col_s
        cmask[y0 + yy, x0 + xx] = True
        n_done += 1
    # 源三角在 UV 画布上的覆盖（缺失贴图区的分母）
    import cv2
    sm = np.zeros((Hs, Ws), np.uint8)
    for t in range(len(S_tri)):
        su = S_uv[S_tri[t]]
        pts = np.stack([su[:, 0] * (Ws - 1), (1.0 - su[:, 1]) * (Hs - 1)], 1)
        cv2.fillPoly(sm, [np.round(pts).astype(np.int32).reshape(-1, 1, 2)], 1)
    smask[:] = sm
    return canvas, canvas_s, cmask, smask, n_done, n_skip

# ---------------------------------------------------------------- M4 第二判据（缝合被拉开）
def m4_seam_tear(S_pos, P_pos, pp2s, gap_thr_mm=None, top=10, S_tri=None):
    """M4 **第二判据**：源侧位置重合的顶点对（同一焊接组内的双份顶点 = 缝合线两侧）在产物里被拉开。

    为什么需要：旧判据「端点对不上源边界顶点」对**缝合被拉开**型断裂完全失明 ——
    refit 把重合双份顶点拉开后，断口两端全是**源已有顶点**（且不在源开边界上），
    产物开边界反而更少，于是 M4 报 0。

    口径：源按 weld_tol 焊接分组（组内 ≥ 2 个源顶点 = 一条缝合双份对）；把**产物顶点**按对应表
    （pp2s：产物 → 源）归到组，组内产物顶点两两最大距离 dmax；
      dmax > gap_thr_mm  ⇒ 该组「撕裂」，长度就是 dmax（= M13 的断口宽度，同一量纲/同一断口）。
    必须用 pp2s：源侧同组顶点在 ps2p 里只留一个代表（UV 键按焊接组塌缩），
    只有**逐产物顶点**的 pp2s 才能看到「同一个源点被拉开成几份」。

    **两层（与 M4 旧判据的判定口径一致）**：
      interior = 源成员**不在源开边界**上的焊接组 → 真「缝合撕裂」，进 `seam_tear_mm` 门禁；
      design   = 源成员全在源开边界上（下摆/袖口/须口的双面折边，源本就开口）→ 只报读数，
                 当 INFO 列在门禁表里，不定罪（同 GATE_CONTRACT「源设计开口」）。
    """
    if gap_thr_mm is None:
        gap_thr_mm = TH["seam_tear_gap_mm"]
    S_pos = np.asarray(S_pos, np.float64)
    P_pos = np.asarray(P_pos, np.float64)
    gid, _rep = weld_representatives(S_pos, TH["weld_tol_m"])
    n_members = np.bincount(gid, minlength=(int(gid.max()) + 1) if len(gid) else 0)
    gprod = defaultdict(list)
    _pp = np.asarray(pp2s, np.int64).reshape(-1)
    # 越界守卫：pp2s 必须指向**传进来的这一份 S_pos**（子集/已配准坐标混用会 IndexError）
    for p, s in enumerate(_pp.tolist()):
        if 0 <= s < len(gid):
            gprod[int(gid[s])].append(int(p))
    _sbv = set()
    if S_tri is not None and len(S_pos):
        _Si = np.asarray(S_tri, np.int64)
        _Si = _Si[( _Si >= 0).all(1) & (_Si < len(S_pos)).all(1)]   # 越界三角剔除
        if len(_Si):
            _Tg = gid[_Si]
            _ok = ((_Tg[:, 0] != _Tg[:, 1]) & (_Tg[:, 1] != _Tg[:, 2]) & (_Tg[:, 0] != _Tg[:, 2]))
            if _ok.any():
                _be = np.asarray(cod.boundary_edges(_Tg[_ok]), np.int64).reshape(-1, 2)
                _sbv = set(int(v) for v in _be.reshape(-1))
    mem = defaultdict(list)
    for i, g in enumerate(gid.tolist()):
        mem[int(g)].append(int(i))
    n_pairs = n_judged = 0
    items, items_d = [], []
    for g, pv in gprod.items():
        if int(n_members[g]) < 2:
            continue                       # 源侧本来就不是缝合双份顶点
        n_pairs += 1
        pv = sorted(set(pv))
        if len(pv) < 2:
            continue
        n_judged += 1
        Q = P_pos[np.asarray(pv, np.int64)]
        d = np.linalg.norm(Q[:, None, :] - Q[None, :, :], axis=2)
        dmax_mm = float(d.max()) * 1000.0
        if dmax_mm <= float(gap_thr_mm):
            continue
        k = np.unravel_index(int(np.argmax(d)), d.shape)
        at = 0.5 * (Q[k[0]] + Q[k[1]])
        _des = bool(_sbv) and all(int(x) in _sbv for x in mem[g])
        _it = dict(gap_mm=round(dmax_mm, 3),
                   at_prod=[round(float(x), 4) for x in Q[k[0]]],
                   at_other=[round(float(x), 4) for x in Q[k[1]]],
                   at=[round(float(x), 4) for x in at],
                   region=cod.region_of(at),
                   src_group=int(g), on_src_boundary=_des,
                   prod_verts=[int(x) for x in pv[:6]])
        (items_d if _des else items).append(_it)
    for L in (items, items_d):
        L.sort(key=lambda d: -d["gap_mm"])
    tot = float(sum(d["gap_mm"] for d in items))
    tot_d = float(sum(d["gap_mm"] for d in items_d))
    return dict(rule="源侧位置重合顶点对（同一焊接组内）在产物里被拉开 >%.3f mm = 缝合撕裂"
                     % float(gap_thr_mm),
                gap_thr_mm=float(gap_thr_mm),
                src_weld_pairs=int(n_pairs), judged_pairs=int(n_judged),
                torn=int(len(items)), tear_total_mm=round(tot, 3),
                tear_max_mm=(round(items[0]["gap_mm"], 3) if items else 0.0),
                items=items[:int(top)],
                torn_design=int(len(items_d)), tear_design_total_mm=round(tot_d, 3),
                tear_design_max_mm=(round(items_d[0]["gap_mm"], 3) if items_d else 0.0),
                items_design=items_d[:int(top)],
                design_note="源成员全在源开边界上（双面折边）= 设计开口，只报读数不定罪")

# ---------------------------------------------------------------- M9 自交 / 翻面
def _aabb_pairs(V, T, tol=1e-5):
    """均匀网格（三角 AABB 占格）求候选对；返回 (M,2) 三角下标对，a<b。

    用网格而不是「重心 + 半径」：薄壳件的三角形 AABB 尺寸差异极大（袜筒一个三角能横跨
    15 cm），按最大半径取邻域会退化成全对全。
    """
    A = np.asarray(V, np.float64)[np.asarray(T, np.int64).reshape(-1, 3)]
    lo, hi = A.min(1), A.max(1)
    ext = hi - lo
    base = lo.min(0)
    cell = max(float(np.median(ext.max(1))), 2.0 * tol, 1e-6)
    i0 = np.floor((lo - base) / cell).astype(np.int64)
    i1 = np.floor((hi - base) / cell).astype(np.int64)
    keep = (i1 - i0 + 1).max(1) <= 64
    buckets = defaultdict(list)
    for t in np.where(keep)[0]:
        for cx in range(i0[t, 0], i1[t, 0] + 1):
            for cy in range(i0[t, 1], i1[t, 1] + 1):
                for cz in range(i0[t, 2], i1[t, 2] + 1):
                    buckets[(cx, cy, cz)].append(int(t))
    pairs = set()
    for b in buckets.values():
        if len(b) < 2:
            continue
        arr = np.asarray(b, np.int64)
        ii, jj = np.triu_indices(len(arr), 1)
        for u, w in zip(arr[ii].tolist(), arr[jj].tolist()):
            pairs.add((u, w) if u < w else (w, u))
    if not pairs:
        return np.zeros((0, 2), np.int64)
    pr = np.array(sorted(pairs), np.int64)
    ok = ((lo[pr[:, 0]] <= hi[pr[:, 1]] + tol).all(1) &
          (lo[pr[:, 1]] <= hi[pr[:, 0]] + tol).all(1))
    return pr[ok]

def _seg_tri_hit(p0, p1, a, b, c, tol):
    """线段 p0p1 是否严格穿过三角 abc（Möller–Trumbore，容差 tol 以米给）。"""
    d = p1 - p0
    e1 = b - a
    e2 = c - a
    h = np.cross(d, e2)
    det = (e1 * h).sum(1)
    scale = np.maximum(np.linalg.norm(e1, axis=1) * np.linalg.norm(e2, axis=1), 1e-18)
    ok = np.abs(det) > 1e-9 * scale
    f = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    s = p0 - a
    u = f * (s * h).sum(1)
    q = np.cross(s, e1)
    v = f * (d * q).sum(1)
    t = f * (e2 * q).sum(1)
    elen = np.maximum(np.linalg.norm(e1, axis=1) + np.linalg.norm(e2, axis=1), 1e-18)
    dlen = np.maximum(np.linalg.norm(d, axis=1), 1e-18)
    eu = tol / elen           # 重心坐标容差（对应 tol 米）
    tt = tol / dlen
    return (ok & (u > eu) & (v > eu) & (u + v < 1.0 - eu) &
            (t > tt) & (t < 1.0 - tt))

def _coplanar_overlap(A1, B1, C1, A2, B2, C2, tol):
    """共面两三角是否重叠（2D SAT）。"""
    n = np.cross(B1 - A1, C1 - A1)
    nn = np.linalg.norm(n)
    if nn < 1e-18:
        return False
    n = n / nn
    ax = int(np.argmin(np.abs(n)))
    keep = [i for i in range(3) if i != ax]
    t1 = np.array([A1, B1, C1])[:, keep]
    t2 = np.array([A2, B2, C2])[:, keep]
    for tri in (t1, t2):
        for i in range(3):
            e = tri[(i + 1) % 3] - tri[i]
            axis = np.array([-e[1], e[0]])
            na = np.linalg.norm(axis)
            if na < 1e-18:
                continue
            axis = axis / na
            p1, p2 = t1 @ axis, t2 @ axis
            if p1.max() < p2.min() - tol or p2.max() < p1.min() - tol:
                return False
    return True

def self_intersections(V, T, tol=1e-5):
    """三角-三角自交对（排除共享顶点/边的相邻对）；返回 (M,2) 三角下标对。

    判据：存在一条边**严格**穿过另一三角内部（重心/参数容差 = tol 米），或两三角共面且
    投影重叠（SAT）；仅“贴在一起”不算。
    """
    V = np.asarray(V, np.float64)
    T = np.asarray(T, np.int64).reshape(-1, 3)
    pr = _aabb_pairs(V, T, tol)
    if len(pr) == 0:
        return np.zeros((0, 2), np.int64)
    a, b = pr[:, 0], pr[:, 1]
    shared = (T[a][:, :, None] == T[b][:, None, :]).any(1).any(1)
    pr = pr[~shared]
    if len(pr) == 0:
        return pr
    a, b = pr[:, 0], pr[:, 1]
    TA, TB = V[T[a]], V[T[b]]
    nA = np.cross(TA[:, 1] - TA[:, 0], TA[:, 2] - TA[:, 0])
    nB = np.cross(TB[:, 1] - TB[:, 0], TB[:, 2] - TB[:, 0])
    nA = nA / np.maximum(np.linalg.norm(nA, axis=1), 1e-18)[:, None]
    nB = nB / np.maximum(np.linalg.norm(nB, axis=1), 1e-18)[:, None]
    cop = (np.abs((nA * nB).sum(1)) > 1.0 - 1e-6) & \
          (np.abs(((TA[:, 0] - TB[:, 0]) * nA).sum(1)) < tol)
    hit = np.zeros(len(pr), bool)
    for k in range(3):
        hit |= _seg_tri_hit(TA[:, k], TA[:, (k + 1) % 3], TB[:, 0], TB[:, 1], TB[:, 2], tol)
    for k in range(3):
        hit |= _seg_tri_hit(TB[:, k], TB[:, (k + 1) % 3], TA[:, 0], TA[:, 1], TA[:, 2], tol)
    for i in np.where(cop & ~hit)[0]:
        hit[i] = _coplanar_overlap(TA[i, 0], TA[i, 1], TA[i, 2],
                                   TB[i, 0], TB[i, 1], TB[i, 2], tol)
    return pr[hit]

# ---------------------------------------------------------------- M10 穿模域
# 所有算子来自 tools/fidelity_ops.py，本文件只做组织与两态。
_PARITY_CACHE = {}

def parity_cached(sq, P):
    """ray-parity 去重：同一（查询器 id, 点数组内容）只算一次。

    背景（性能实测）：`mesh.one` 射线判内是全场热点（180 s / 44 %），而一次 M10
    对同一个 Vp 会重复查 2–3 次（`sd` / `sd_consensus` / `float_design_check`）。
    缓存键 = (id(sq), 点数, 坐标字节 blake2b)，**不跨姿态**（不同姿态的点不同，哈希自然不同）。
    同时把 sq 本身存进缓存值（强引用）：否则查询器被 GC 后 id 会被新对象复用，
    会导致「拿另一个素体的距离」——fidelity_probe P08 就这样被污染过（-3.22 → -6.47）。
    """
    import hashlib
    arr = np.ascontiguousarray(np.asarray(P, np.float64))
    key = (id(sq), arr.shape,
           hashlib.blake2b(arr.tobytes(), digest_size=8).hexdigest())
    hit = _PARITY_CACHE.get(key)
    if hit is not None and hit[0] is sq:
        return hit[1]
    sd = np.asarray(sq.signed_parity(arr)[0], np.float64)
    if len(_PARITY_CACHE) > 16:          # 只留最近若干批，不涨内存
        _PARITY_CACHE.clear()
    _PARITY_CACHE[key] = (sq, sd)        # 强引用 sq：防 id 复用
    return sd

def body_sd(P, B_pos, B_tri, cache={}):
    """点到素体**三角面**的有符号距离（负 = 在体内）。

    口径修正（R1 P08 查出）：以前用 `cod.sgn_dist_to_body`，那是 k=1 的
    **最近顶点**距离——三角形内部点到面的真实距离比到最近顶点小，最多差半个
    素体边长（实测 1.48 mm）。后果：M6 sink / M7 min_sd 把「贴体」误算成「陷体」，
    门禁 sink_mm 系统性偏深。这里改用 SurfaceQuery.signed_parity（最近点查三角面 +
    射线奇偶定号）。素体查询器按 (id(B_pos), id(B_tri)) 缓存，M6/M7 共用。
    """
    from mw.core import mesh as hm
    key = (id(B_pos), id(B_tri))
    sq = cache.get(key)
    if sq is None:
        sq = hm.SurfaceQuery(np.asarray(B_pos, np.float64),
                             np.asarray(B_tri, np.int64).reshape(-1, 3))
        cache[key] = sq
    sd, _cp, _nr, _ti = sq.signed_parity(np.asarray(P, np.float64))
    return sd

def sd_consensus(P, B_pos, B_nrm, B_tri, sq=None, sd_p=None):
    """A2 定号共识：ray-parity（面级最近点 + 奇偶）与 k=1 最近顶点法线两种定号**求同**。

    口径（唯一）：
      * 两种定号同号 -> 取 parity 的**幅值**（面级最近点，比最近顶点准），进 `sd`；
      * 两种定号异号 -> 该顶点进 `disputed`，`sd` 置 NaN，**不参与任何门禁**；
        只计数 + 报位置（最深的那几个），门禁状态封顶 REVIEW，不判 HARD。
      * k=1 法线口径的读数降级为 `sink_normal_hint`，只作提示，不进判决。

    parity 侧复用 hm.SurfaceQuery.signed_parity（传 sq 可共享缓存），k=1 侧直接
    import 既有算子 `cloth_orig_diff.sgn_dist_to_body`（不重写）。
    """
    P = np.asarray(P, np.float64)
    if sq is None:
        from mw.core import mesh as hm
        sq = hm.SurfaceQuery(np.asarray(B_pos, np.float64),
                             np.asarray(B_tri, np.int64).reshape(-1, 3))
    sd_p = (np.asarray(sd_p, np.float64) if sd_p is not None
            else parity_cached(sq, P))
    sd_n, idx_n = cod.sgn_dist_to_body(P, np.asarray(B_pos, np.float64),
                                       np.asarray(B_nrm, np.float64),
                                       np.asarray(B_tri, np.int64), k=1)
    sd_n = np.asarray(sd_n, np.float64)
    same = (sd_p >= 0) == (sd_n >= 0)
    sd = np.where(same, sd_p, np.nan)
    return dict(sd=sd, disputed=~same, sd_parity=sd_p, sd_normal=sd_n,
                nearest=idx_n,
                n_disputed=int((~same).sum()), n=int(len(P)))

def disputed_report(P, disputed, band=0.10, top=8):
    """分歧顶点的分布：总数 / 占比 / 按 y 分带的计数 / 最深几个的位置与两口径读数。"""
    P = np.asarray(P, np.float64)
    idx = np.nonzero(disputed)[0]
    if idx.size == 0:
        return dict(n=0, ratio=0.0, bands=[], worst=[])
    ys = P[idx, 1]
    bands = []
    lo = float(np.floor(ys.min() / band) * band)
    hi = float(ys.max())
    y0 = lo
    while y0 <= hi + 1e-9:
        m = (ys >= y0) & (ys < y0 + band)
        if m.any():
            bands.append(dict(y=[round(y0, 2), round(y0 + band, 2)], n=int(m.sum())))
        y0 += band
    worst = sorted(idx.tolist(), key=lambda i: -abs(P[i, 1]))[:top]
    return dict(n=int(idx.size), ratio=round(float(idx.size) / max(len(P), 1), 5),
                bands=bands,
                worst=[dict(i=int(i), pos=[round(float(x), 4) for x in P[i]]) for i in worst])

def flip_metric(S_pos, S_uv, S_tri, P_pos, P_uv, P_tri, uv_digits=4, weld_tol=1e-5,
                dot_min=0.5, vmap=None):
    """翻面（三角折叠）的唯一口径 —— 全工程只用这一个，别处不得另立一套。

    口径定死如下（A3）：
      1. 对应：UV 键 1:1（round %d）。**三点全对应**：产物三角三个顶点都得对上源顶点；
        且这三个源顶点正好构成一个源三角（同键集合）。“UV 一致”就是 UV 键相同。
        **不做「UV 键候选里取最对齐那个」的挑拣** —— 那个做法会把真翻面配给邻居三角,
        系统性低估翻面数（R 轮实测：top 从 58 降到 0）。
      2. 法向：两侧都用**面积加权**三角法向（叉积，模 = 2×面积）。重合顶点（位置 %.0e m）
        先归组；三角三角归组后不足 3 个不同组的先剔除（UV 接缝重复顶点造成的退化三角，
        写进 `degenerate`，不进判决）。
      3. 判据：dot < 0 且 |dot| > %.1f -> 翻面；|dot| ≤ %.1f（60°..120° 鞍部/退化）
        单列 `grazing`，不计翻面。**全局绕向按多数票归一**：整件反向存储不是缺陷
        （源对照渲染看不出），`winding_dom` 记归一方向。
      4. 源侧同口径算基线：flip_metric(S,...,S,...) 必须 == 0，写进 `src_baseline` 核对。
      5. coincident（同一位置双面片）：dot<0 但**产物自己另有一份同位置（质心距 < min(2 mm,
         0.2×平均边长)）、朝向与源一致（dot>0.5）的孪生三角**的，不计翻面 —— 那是 UV 重复键
         造成的正反两份面片，真折叠没有这份孪生。**只按质心距放行是不够的**：一个被推到源位置
         附近、但产物里只有一份的三角，法向反了就是真翻面（B3 注入 K=58 漏的 2 个即此）。

    返回 dict(flips, matched, grazing, degenerate, unmatched, src_baseline, idx).
    """
    from scipy.spatial import cKDTree  # noqa: F401  焊接用 np.unique，保留导入不动下游

    def weld_ids(P):
        key = np.round(np.asarray(P, np.float64) / weld_tol).astype(np.int64)
        _, inv = np.unique(key, axis=0, return_inverse=True)
        return inv

    def tri_normals_welded(P, T, gid):
        n = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
        keep = ((gid[T[:, 1]] != gid[T[:, 0]]) & (gid[T[:, 2]] != gid[T[:, 0]])
                & (gid[T[:, 2]] != gid[T[:, 1]]))
        return n, keep

    S_pos, S_uv = np.asarray(S_pos, float), np.asarray(S_uv, float)
    P_pos, P_uv = np.asarray(P_pos, float), np.asarray(P_uv, float)
    S_tri = np.asarray(S_tri, np.int64).reshape(-1, 3)
    P_tri = np.asarray(P_tri, np.int64).reshape(-1, 3)
    p_by_key = {}
    for i, k in enumerate(np.round(P_uv, int(uv_digits)).tolist()):
        p_by_key.setdefault(tuple(k), []).append(i)
    # 顶点级对应：优用外部给的 vmap（build_correspondence 的 ps2p）；否则按 UV 键自建，
    # 一个键对上多个产物顶点时取**位置最近**的那个（只做单点取近，不跨三角挑拣）。
    vmap = np.full(len(S_pos), -1, np.int64) if vmap is None else np.asarray(vmap, np.int64).copy()
    amb_v = 0
    if True:
        need = np.flatnonzero(vmap < 0)
        for i in need:
            c = p_by_key.get(tuple(np.round(S_uv[i], int(uv_digits)).tolist()), [])
            if not c:
                continue
            if len(c) == 1:
                vmap[i] = c[0]
            else:
                amb_v += 1
                dd = [float(np.linalg.norm(P_pos[j] - S_pos[i])) for j in c]
                vmap[i] = c[int(np.argmin(dd))]
    p_tri_by_set = {}
    for ti, t in enumerate(P_tri):
        p_tri_by_set.setdefault(tuple(sorted(t.tolist())), ti)

    gs = weld_ids(S_pos)
    gp = weld_ids(P_pos)
    nS, keepS = tri_normals_welded(S_pos, S_tri, gs)
    nP, keepP = tri_normals_welded(P_pos, P_tri, gp)
    # C2：产物三角按**焊接组三元组**建索引 —— 顶点索引与源不同（UV 缝拆份）时，
    # 只要 3 个位置焊接组一致就仍是同一个三角面，把 1:1 索引对应漏掉的那部分补回来。
    p_tri_by_weld = {}
    for ti, t in enumerate(P_tri):
        p_tri_by_weld.setdefault(tuple(sorted(gp[t].tolist())), []).append(ti)

    # C2：源焊接组 -> 产物焊接组 的组级对应（顶点级：多票取多数）
    _gvote = defaultdict(lambda: defaultdict(int))
    for _sv in range(len(S_pos)):
        _pv = int(vmap[_sv])
        if _pv >= 0:
            _gvote[int(gs[_sv])][int(gp[_pv])] += 1
    gmap = {}
    for _g, _d in _gvote.items():
        gmap[_g] = max(_d.items(), key=lambda kv: kv[1])[0]

    def _dot_of(si, pi):
        a = nS[si]
        b = nP[pi]
        return float(a @ b) / max(float(np.linalg.norm(a) * np.linalg.norm(b)), 1e-30)

    # B3 收窄：coincident 只认「产物自己另有一份同位置、朝向与源一致的双面片」。
    # 旧口径只看「质心距 < min(2 mm, 0.2×边长)」就放行，于是「被推/折到源位置附近、但产物里
    # 并没有第二份面片」的真翻面也被一并放行（注入验证 K=58 漏的 2 个就属这一类：逐顶点离源
    # 0.6–2.1 mm，却没有孪生面片）。没有孪生面片 = 该处表面只有一份，法向反了就是真翻面。
    _pcent = P_pos[P_tri].mean(1)

    def _twin_of(pj, ns):
        el = float(np.linalg.norm(P_pos[P_tri[pj][0]] - P_pos[P_tri[pj][1]])
                   + np.linalg.norm(P_pos[P_tri[pj][1]] - P_pos[P_tri[pj][2]])
                   + np.linalg.norm(P_pos[P_tri[pj][2]] - P_pos[P_tri[pj][0]])) / 3.0
        tol = min(2.0e-3, 0.2 * max(el, 1e-6))          # 搜索半径（找候选）
        pos_tol = min(5.0e-4, 0.2 * max(el, 1e-6))       # “同一位置”的容差（逐顶点）
        dd = np.linalg.norm(_pcent - _pcent[pj], axis=1)
        Vp = P_pos[P_tri[pj]]
        for i in np.flatnonzero(dd <= tol):
            if int(i) == int(pj):
                continue
            den = float(np.linalg.norm(nP[i]) * np.linalg.norm(ns))
            if not (den > 0 and float(nP[i] @ ns) / den > 0.5):
                continue
            # 孪生必须是**逐顶点一一对应重合**（同一份面被存了两遍）：
            # 只比质心会把邻三角当孪生；只比“每个顶点各自最近”也不行 —— 共享一条边的邻三角
            # 会有两个顶点天然重合，几何折叠（绕对边镜像）就被错放行（实测 25->24 就卡在这）。
            Vi = P_pos[P_tri[i]]
            mm = np.linalg.norm(Vi[:, None, :] - Vp[None, :, :], axis=2)
            best = min(max(mm[0, p0], mm[1, p1], mm[2, p2])
                       for p0, p1, p2 in ((0, 1, 2), (0, 2, 1), (1, 0, 2),
                                          (1, 2, 0), (2, 0, 1), (2, 1, 0)))
            if float(best) <= pos_tol:
                return dict(twin_tri=int(i), twin_dist_mm=round(float(dd[i]) * 1000, 3),
                            twin_vtx_max_mm=round(float(best) * 1000, 3),
                            twin_dot=round(float(nP[i] @ ns) / den, 4))
        return None

    matched, grazing, degen, unmatched = [], [], [], []
    ti2pj = {}                 # 源三角 -> 产物三角（含焊接组三元组补配的）
    coincident = []            # 同位置双面片配对（产物里有朝向与源一致的孪生面片）：不是翻面
    coincident_twin = {}       # 源三角 -> 孪生面片证据（tri / 距离 / dot）
    unres = dict(nomap=0, notri=0, weldmul=0, degen=0, coincident=0)
    dots = []
    flip_src = []
    for ti, t in enumerate(S_tri):
        mv = [int(vmap[v]) for v in t]
        pj = None
        if min(mv) >= 0 and len(set(mv)) == 3:
            pj = p_tri_by_set.get(tuple(sorted(mv)))
            if pj is None:
                _c = p_tri_by_weld.get(tuple(sorted(gp[np.asarray(mv, np.int64)].tolist())), [])
                if _c:
                    if len(_c) > 1:
                        unres["weldmul"] += 1
                    pj = int(sorted(_c, key=lambda pi: (not keepP[pi],
                                                        -abs(_dot_of(ti, pi))))[0])
        if pj is None:
            # 组级对应兜底：源三顶点所属焊接组 -> 产物焊接组三元组
            gk = [gmap.get(int(gs[v])) for v in t]
            if any(g is None for g in gk) or len(set(gk)) < 3:
                unmatched.append(ti)
                unres["nomap"] += 1
                continue
            cand = p_tri_by_weld.get(tuple(sorted(gk)), [])
            if not cand:
                unmatched.append(ti)
                unres["notri"] += 1
                continue
            if len(cand) > 1:
                unres["weldmul"] += 1
            pj = int(sorted(cand, key=lambda pi: (not keepP[pi], -abs(_dot_of(ti, pi))))[0])
        if not (keepS[ti] and keepP[pj]):
            degen.append(ti)
            unres["degen"] += 1
            continue
        a = float(nS[ti] @ nP[pj]) / max(np.linalg.norm(nS[ti]) * np.linalg.norm(nP[pj]), 1e-30)
        # R1 P01 查出：UV 有重复键时（顶点 292/297/309 这类同位置双份顶点），源三角会被映到
        # 它**背面那份**（法向恰好 −1、配准质心只差 0.21 mm、三角边长 9 mm = 2.3 %）。
        # 真折叠是**挪了位置**的翻面，不会与源三角重合到 2 % 边长以内。
        if a < 0.0:
            _el = float(np.linalg.norm(P_pos[P_tri[pj][0]] - P_pos[P_tri[pj][1]])
                        + np.linalg.norm(P_pos[P_tri[pj][1]] - P_pos[P_tri[pj][2]])
                        + np.linalg.norm(P_pos[P_tri[pj][2]] - P_pos[P_tri[pj][0]])) / 3.0
            _dd = float(np.linalg.norm(S_pos[S_tri[ti]].mean(0) - P_pos[P_tri[pj]].mean(0)))
            _tw = _twin_of(pj, nS[ti])
            if _tw is not None:
                coincident.append(ti)
                coincident_twin[int(ti)] = dict(_tw, centroid_dist_mm=round(_dd * 1000, 3),
                                                edge_mean_mm=round(_el * 1000, 3))
                unres["coincident"] += 1
                continue
        matched.append(ti)
        ti2pj[int(ti)] = int(pj)
        dots.append(a)
        flip_src.append(ti)
    # 全局绕向归一：整件反向存储不是缺陷（源对照渲染看不出），按多数票定符号
    dots = np.array(dots, np.float64)
    dom = 1.0 if (dots.size == 0 or float((dots > 0).mean()) >= 0.5) else -1.0
    flips, grazing = [], []
    for ti, a in zip(flip_src, dots * dom):
        if abs(a) <= dot_min:
            grazing.append(ti)
        elif a < 0:
            flips.append(ti)
    nflip = len(flips)
    flip_prod = [int(ti2pj.get(ti, -1)) for ti in flips]
    matched_prod = [int(ti2pj.get(ti, -1)) for ti in matched]
    n_src = int(len(S_tri))
    n_unjudged = int(unres["nomap"] + unres["notri"] + unres["degen"] + unres["coincident"])
    return dict(flips=nflip, flip_tris=int(nflip), idx=np.array(flips, np.int64),
                idx_prod=np.array(flip_prod, np.int64),
                coincident_idx=np.array(coincident, np.int64),
                coincident_twin=coincident_twin,
                grazing_idx=np.array(grazing, np.int64),
                unmatched_idx=np.array(unmatched, np.int64),
                matched_idx=np.array(matched, np.int64),
                matched_prod=np.array(matched_prod, np.int64),
                matched=len(matched), matched_tris=int(len(matched)),
                grazing=len(grazing), degenerate=len(degen), unmatched=len(unmatched),
                coincident=len(coincident),
                src_tris=n_src,
                # C2：可判覆盖率 = 1 − 未被判的占比；unjudged 分类单独列
                flip_unjudged=dict(total=n_unjudged,
                                   frac=round(float(n_unjudged) / max(n_src, 1), 6),
                                   nomap=int(unres["nomap"]), notri=int(unres["notri"]),
                                   degenerate=int(unres["degen"]),
                                   coincident=int(unres["coincident"]),
                                   weldmul=int(unres["weldmul"])),
                flip_coverage=round(float(n_src - n_unjudged) / max(n_src, 1), 6),
                ambiguous_verts=int(amb_v), winding_dom=int(dom),
                flip_ratio=round(float(nflip) / max(len(matched), 1), 6),
                criterion=dict(uv_digits=int(uv_digits), weld_tol_m=float(weld_tol),
                               dot_min=float(dot_min),
                               match="顶点索引优先，不中再按位置焊接组三元组补配",
                               note="三点全对应；面积权叉积法向；多数票归一全局绕向；"
                                    "|dot|<=%.1f 入 grazing" % dot_min))

def flip_metric_self(S_pos, S_uv, S_tri, uv_digits=4, weld_tol=1e-5, dot_min=0.5):
    """源侧同口径基线：源自己批自己，必须为 0。"""
    return flip_metric(S_pos, S_uv, S_tri, S_pos, S_uv, S_tri,
                       uv_digits=uv_digits, weld_tol=weld_tol, dot_min=dot_min)["flips"]

def load_adaptation(path):
    """A4 适配区声明的**显式文件**。区内不计 HARD，区外照旧 HARD。

    格式（json）：
      {"keys": ["shape_p95_mm", "shape_hausdorff_mm"],
       "regions": [{"name": "踬脚带", "reason": "跟高 34 mm 改变了脚背高度",
                    "y": [0.00, 0.12],          # 米，闭区间；与 box 二选一或并用
                    "box": [[x0,x1],[y0,y1],[z0,z1]]}]}
    没有 `y` 也没有 `box` 的区间不合法（必须能把范围说清楚，否则等于全件范围）。
    """
    d = json.load(open(path, encoding="utf-8"))
    regs = []
    for r in d.get("regions", []):
        if "y" not in r and "box" not in r:
            raise SystemExit("declare-adaptation: 区域 %r 既没 y 也没 box（不允许覆盖全件）"
                             % r.get("name", "?"))
        regs.append(r)
    return dict(keys=list(d.get("keys") or ["shape_p95_mm", "shape_hausdorff_mm"]),
                regions=regs, src=path)

def adaptation_mask(P, dec):
    """哪些顶点落在已声明适配区内（用作掩码）。"""
    m = np.zeros(len(P), bool)
    for r in dec["regions"]:
        sub = np.ones(len(P), bool)
        if "y" in r:
            sub &= (P[:, 1] >= r["y"][0]) & (P[:, 1] <= r["y"][1])
        if "box" in r:
            for ax in range(3):
                lo, hi = r["box"][ax]
                sub &= (P[:, ax] >= lo) & (P[:, ax] <= hi)
        m |= sub
    return m

def apply_adaptation(rep, dec, P_pos):
    """把已声明适配区从 shape_p95 / shape_hausdorff 里扣除，并留下区内外两份读数。"""
    m1 = rep.get("M1")
    if not m1:
        return None
    m = adaptation_mask(P_pos, dec)
    out = dict(src=dec["src"], keys=dec["keys"],
               regions=[dict(name=r.get("name", ""), reason=r.get("reason", ""),
                             y=r.get("y"), box=r.get("box")) for r in dec["regions"]],
               exempt_verts=int(m.sum()), verts=int(len(P_pos)))
    for key, field in (("shape_p95_mm", "d_prod2src"), ("shape_hausdorff_mm", "hausdorff_mm")):
        if key not in dec["keys"]:
            continue
        if field == "hausdorff_mm":
            out[key] = dict(all=m1["hausdorff_mm"],
                            note="Hausdorff 是单点极值，区内顶点被扣除后需重算；"
                                 "这里只报受影响顶点数，不重算极值（避免把极值搬来搬去）")
            continue
        d = np.asarray(m1["dist_prod_vert_mm"], float) if "dist_prod_vert_mm" in m1 else None
        if d is None or len(d) != len(P_pos):
            out[key] = dict(note="M1 未保存逐顶点距离，无法扣除区内部分")
            continue
        keep = ~m
        out[key] = dict(
            all=round(float(np.percentile(d, 95)), 3),
            outside=round(float(np.percentile(d[keep], 95)) if keep.any() else 0.0, 3),
            inside=round(float(np.percentile(d[m], 95)) if m.any() else 0.0, 3),
            exempt_verts=int(m.sum()))
    rep["adaptation"] = out
    return out

def float_design_check(Vp, T, bsqp, lab=None, hug_mat=None, auto_float=True,
                       clr=None, excess_tol=0.008, loose=0.025, bnd_tol_mm=3.0):
    """A4 float 判定：fo.float_mask 给出的浮空块是否**连到自由边界环**。

    连到边界 = 那块浮空是“边自由地飞起来”（下摆/袖口/领口），属设计；不连 = 从中间
    鼓起来的孤立浮空，才是缺陷。浮空掩码直接用 fo.float_mask。
    """
    sd = parity_cached(bsqp, Vp)
    T2 = np.asarray(T, np.int64).reshape(-1, 3)
    if lab is None:
        lab, _ = hm.components(len(Vp), T2)
    if hug_mat is None:
        hug_mat = np.zeros(len(Vp), bool)
    fm = fo.float_mask(sd, lab, hug_mat, auto_float=auto_float, clr=clr,
                       excess_tol=excess_tol, loose=loose)
    m = np.asarray(fm["fl_mask"], bool)
    if not m.any():
        return dict(design=False, patch_cm2=0.0, touches_boundary=False, comps=0, largest_cm2=0.0,
                    rule="无浮空顶点（fo.float_mask = 空）")
    tri_ok = m[T2].all(axis=1)
    if not tri_ok.any():
        return dict(design=False, patch_cm2=0.0, touches_boundary=False, comps=0, largest_cm2=0.0,
                    rule="无三顶点均浮空的三角")
    sub = T2[tri_ok]
    areas = hm.triangle_areas(Vp, T2)[tri_ok]
    lab, _ = hm.components(len(Vp), sub)
    comp = lab[sub[:, 0]]
    bnd_v = np.unique(hm.boundary_edges(T2))
    best = dict(area=0.0, touch=False)
    ncomp = 0
    for c in np.unique(comp):
        sel = comp == c
        a = float(areas[sel].sum())
        vs = np.unique(sub[sel])
        ncomp += 1
        if bnd_v.size:
            dmin = np.min(np.linalg.norm(Vp[vs][:, None, :] - Vp[bnd_v][None, :, :], axis=2))
        else:
            dmin = 1e9
        touch = bool(dmin * 1000.0 <= bnd_tol_mm)
        if a > best["area"]:
            best = dict(area=a, touch=touch, comp=int(c))
    return dict(design=bool(best.get("touch", False)),
                patch_cm2=round(best.get("area", 0.0) * 1e4, 3),
                touches_boundary=bool(best.get("touch", False)),
                comps=int(ncomp), largest_cm2=round(best.get("area", 0.0) * 1e4, 3),
                rule="浮空块（fo.float_mask）里面积最大的一块；其顶点距产物自由边界边 "
                     "≤%.0f mm = 连边界 = design_float，否则进门禁" % bnd_tol_mm)

def float_defect_src(P_pos, P_tri, bsqp, S_pos, S_tri, vmap, th_defect=None, th_hug=None,
                     probe_verts=None):
    """D1：float 改「源相对」口径（替掉旧的自/中位绝对口径）。

    d_prod = 产物顶点到基线素体的有符号距离（外正，ray-parity）
    d_src  = 源件对应顶点到**同一**基线的有符号距离（源已用 build_correspondence 配准到产物空间）
    defect = d_prod − d_src
    判据：defect > review_mm **且** d_src < hug_mm（源本来就贴合）才算浮空缺陷；
          d_src ≥ hug_mm = 源本已离体（裙摆/荷叶边/飘带）→ 设计，不算。
    阈值出自注入标定，见 TH_FLOAT_DEFECT 注释。
    """
    th_defect = TH_FLOAT_DEFECT["review_mm"] / 1000.0 if th_defect is None else th_defect
    th_hug = TH_FLOAT_DEFECT["hug_mm"] / 1000.0 if th_hug is None else th_hug
    clr = TH_FLOAT_DEFECT["clearance_mm"] / 1000.0
    vmap = np.asarray(vmap, np.int64)
    mapped = vmap >= 0
    sd_p = np.asarray(bsqp.signed_parity(P_pos)[0], float)
    sd_s = np.asarray(bsqp.signed_parity(np.asarray(S_pos, float)[mapped])[0], float)
    # 源 -> 产物 汇聚（一个产物顶点可对多个源顶点：取中位）
    acc = defaultdict(list)
    for sv, pj in enumerate(vmap[mapped]):
        acc[int(pj)].append(float(sd_s[sv]))
    d_src = np.full(len(P_pos), np.nan)
    for pj, vals in acc.items():
        d_src[pj] = float(np.median(vals))
    ok = ~np.isnan(d_src)
    # E1：目标间隙 = max(源件间隙, 净空)。源件**穿入**基线时 d_src<0，产物只须移到净空，
    # 不是「必须离源 d_src 那么远」—— 旧式 defect = sd_p − d_src 把这段必要适配算成浮空。
    expected = np.maximum(d_src, clr)
    defect = np.where(ok, sd_p - expected, np.nan)
    mask = ok & (d_src < th_hug) & (defect > th_defect)
    # 必要适配区：源件穿入（d_src<0）且产物已移到净空（defect 未超线）—— 单列，不进门禁
    na_mask = ok & (d_src < 0.0) & (defect <= th_defect)
    A = hm.triangle_areas(P_pos, P_tri)
    tri_ok = mask[np.asarray(P_tri, np.int64)].all(1)
    na_tri = na_mask[np.asarray(P_tri, np.int64)].all(1)
    res = dict(criterion="float_defect = d_prod − max(d_src, clearance %.2f mm)（同一基线），"
                         "defect>%.2f mm 且 d_src<%.2f mm"
                         % (clr * 1000, th_defect * 1000, th_hug * 1000),
               th_defect_mm=th_defect * 1000, th_hug_mm=th_hug * 1000,
               clearance_mm=clr * 1000,
               necessary_adaptation=dict(
                   verts=int(na_mask.sum()),
                   area_cm2=round(float(A[na_tri].sum()) * 1e4, 3) if na_tri.any() else 0.0,
                   d_src_med_mm=(round(float(np.median(d_src[na_mask]) * 1000), 3)
                                 if na_mask.any() else None),
                   d_prod_med_mm=(round(float(np.median(sd_p[na_mask]) * 1000), 3)
                                  if na_mask.any() else None),
                   note="源件穿入基线（d_src<0）而产物已移到净空 → 必要适配，不是浮空"),
               matched_verts=int(ok.sum()), matched_frac=round(float(ok.mean()), 4),
               hug_verts=int((ok & (d_src < th_hug)).sum()),
               defect_verts=int(mask.sum()),
               defect_area_cm2=round(float(A[tri_ok].sum()) * 1e4, 3) if tri_ok.any() else 0.0,
               d_src_med_mm=round(float(np.median(d_src[ok]) * 1000), 3) if ok.any() else None,
               defect_p95_mm=round(float(np.nanpercentile(defect, 95) * 1000), 3)
               if ok.any() else None,
               defect_max_mm=round(float(np.nanmax(defect) * 1000), 3) if ok.any() else None)
    blocks = []
    if tri_ok.any():
        sub = np.asarray(P_tri, np.int64)[tri_ok]
        lab2, _sz = hm.components(len(P_pos), sub)
        comp = lab2[sub[:, 0]]
        ar = A[tri_ok]
        for cid in np.unique(comp):
            sel = comp == cid
            vs = np.unique(sub[sel])
            blocks.append(dict(n_tris=int(sel.sum()), n_verts=int(vs.size),
                               area_cm2=round(float(ar[sel].sum()) * 1e4, 3),
                               d_src_med_mm=round(float(np.median(d_src[vs]) * 1000), 3),
                               expected_med_mm=round(float(np.median(expected[vs]) * 1000), 3),
                               d_prod_med_mm=round(float(np.median(sd_p[vs]) * 1000), 3),
                               defect_med_mm=round(float(np.nanmedian(defect[vs]) * 1000), 3),
                               defect_max_mm=round(float(np.nanmax(defect[vs]) * 1000), 3),
                               y_range_m=[round(float(P_pos[vs, 1].min()), 3),
                                          round(float(P_pos[vs, 1].max()), 3)]))
        blocks.sort(key=lambda r: -r["area_cm2"])
    res["blocks"] = blocks[:8]
    res["block_count"] = len(blocks)
    res["patch_cm2"] = blocks[0]["area_cm2"] if blocks else 0.0
    res["defect_med_mm"] = blocks[0]["defect_med_mm"] if blocks else 0.0
    # 判决用的聚合：**最大块的中位**会漏掉“面积小但鼓得很高”的块，所以另给
    #   defect_med_worst_mm = 面积 ≥1 cm² 的块里最差的中位（没有则退回全块）
    #   defect_area_cm2    = 中位超 REVIEW 的块面积合计（幅值×面积的定罪面）
    # 注：这两个才是门禁读数；patch_cm2/defect_med_mm 是最块记录项。
    big = [b for b in blocks if b["area_cm2"] >= 1.0] or blocks
    res["defect_med_worst_mm"] = (max(b["defect_med_mm"] for b in big) if big else 0.0)
    res["defect_area_cm2"] = round(sum(b["area_cm2"] for b in blocks
                                       if b["defect_med_mm"] >= th_defect * 1000), 3)
    if probe_verts is not None:
        pv = np.asarray(probe_verts, np.int64)
        pv = pv[np.isfinite(defect[pv])]
        res["probe_defect_med_mm"] = (round(float(np.median(defect[pv]) * 1000), 3)
                                      if pv.size else None)
    return res

def m10_edges(V0, T):
    edges = np.unique(np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1), axis=0)
    rest_len = np.linalg.norm(V0[edges[:, 0]] - V0[edges[:, 1]], axis=1)
    return edges, rest_len

def prod_weights(path, P_pos, bundle_cache, want_mesh=""):
    """取产物的 weights4（包 → dump_bundle 的 fit json；npz + --prod-weights-from）。"""
    rows = None
    mats = []
    if path.endswith(".json"):
        fit = json.load(open(path, encoding="utf-8"))
        if len(fit["positions"]) != len(P_pos):
            return None, [], "顶点数 %d ≠ 产物 %d" % (len(fit["positions"]), len(P_pos))
        return fit.get("weights4") or None, fit.get("mats") or [], None
    slots = fo.dump_bundle(path, bundle_cache, 200, want_mesh or None, tag="m10")
    cand = [s for s in slots if s.get("fit") and not s.get("skip")]
    best = None
    for s in cand:
        fit = json.load(open(s["fit"], encoding="utf-8"))
        if len(fit["positions"]) == len(P_pos):
            best = fit
            break
    if best is None:
        return None, [], "包内没有顶点数 = %d 的 SMR" % len(P_pos)
    return best.get("weights4") or None, best.get("mats") or [], None

def run_m10(P_pos, P_tri, weights4, body_npz, skel_path, heel=(0.034, 21.2, 0.0),
            n_chord=10, auto_float=True, excess_tol=0.008, loose=0.025, log=print,
            src_ref=None):
    """M10 穿模域：顶点 sink / 面级弦切 / 像素 poke / float / split / strain + 短边单列。

    两态：tpose + 高跟（heel=(height, angle, toe)）。没有 weights4 时只能跑 tpose。
    src_ref：D1 的源相对 float 口径需要源件几何（`dict(S_pos=Sg, S_tri=ST, vmap=ps2p)`，
             Sg 已在产物空间）。不给时 float_defect 为 None，旧绝对口径照旧当记录项。
    """
    a = __import__("argparse").Namespace(auto_float=auto_float, excess_tol=excess_tol, loose=loose)
    V0 = np.asarray(P_pos, np.float64)
    T = np.asarray(P_tri, np.int64).reshape(-1, 3)
    b = np.load(body_npz, allow_pickle=True)
    bV = np.asarray(b["positions"] if "positions" in b.files else b["V"], float)
    bT = np.asarray(b["triangles"] if "triangles" in b.files else b["T"], np.int64).reshape(-1, 3)
    bW = np.asarray(b["weights"] if "weights" in b.files else b["W"], float)
    bI = np.asarray(b["bone_indices"] if "bone_indices" in b.files else b["I"], np.int64)
    skd = json.load(open(skel_path, encoding="utf-8"))
    sk = cp.Skeleton(skel_path, prefer_pids=skd["bone_pid"])
    sk.set_anchors(skd["bone_pid"])
    edges, rest_len = m10_edges(V0, T)
    rest_area = hm.triangle_areas(V0, T)
    pairs = fo.seam_pairs(V0, T)
    lab, _sz = hm.components(len(V0), T)
    bones = sorted({nm for ws in (weights4 or []) for _w, nm in ws})
    Wl1 = fo.weight_l1_vector(weights4, bones) if weights4 else None
    clr = np.full(len(V0), 0.002)
    hug_mat = np.zeros(len(V0), bool)

    # D1：源件顶点的权重（由 ps2p 从产物顶点借），用于把源也摆到同一姿势再比距离。
    # 只保留有对应的源顶点，位置与 vmap 子集一一对应（float_defect_src 的入参约定）。
    src_prep = None
    if src_ref is not None:
        vm_all = np.asarray(src_ref["vmap"], np.int64)
        keep = vm_all >= 0
        src_prep = dict(S_sub=np.asarray(src_ref["S_pos"], float)[keep],
                        vmap_sub=vm_all[keep], keep=keep, S_tri=src_ref["S_tri"],
                        weights=[weights4[int(p)] for p in vm_all[keep]] if weights4 else None)

    out = {}
    for pose in (("tpose", "heel") if weights4 else ("tpose",)):
        sk.clear_pose()
        sk.clear_heel()
        if pose == "heel":
            sk.set_heel(*heel)
        if weights4:
            Vp = sk.skin_named(V0, weights4)
            bVp = sk.skin_indexed(bV, bW, bI, skd["bones"])
        else:
            Vp, bVp = V0.copy(), bV.copy()
        bsqp = hm.SurfaceQuery(bVp, bT)
        entry, aux = fo.measure_pose(V0, T, Vp, bsqp, bVp, bT, edges, rest_len, rest_area,
                                     pairs, lab, clr, hug_mat, auto_float=a.auto_float,
                                     excess_tol=a.excess_tol, loose=a.loose)
        chord = fo.chord_metrics(Vp, T, bsqp, n=n_chord)
        short = fo.short_edge_metrics(V0, Vp, T, edges, rest_len, Wl1)
        flt = float_design_check(Vp, T, bsqp, lab=lab, hug_mat=hug_mat,
                                 auto_float=a.auto_float, clr=clr,
                                 excess_tol=a.excess_tol, loose=a.loose)
        _sdp = parity_cached(bsqp, Vp)          # 同一批点只查一次（M10 热点：重复 2–3 次）
        sd = np.clip(-_sdp, 0, None)            # 逐顶点 sink（ray-parity）
        cons = sd_consensus(Vp, bVp, hm.vertex_normals(bVp, bT), bT, sq=bsqp, sd_p=_sdp)
        sink_p = np.clip(-cons["sd_parity"], 0, None)
        sink_n = np.clip(-cons["sd_normal"], 0, None)
        sink_c = np.clip(-cons["sd"], 0, None)
        sd = np.where(np.isnan(sink_c), 0.0, sink_c)
        dr = disputed_report(Vp, cons["disputed"])
        fd = None
        if src_prep is not None:
            S_pose = (sk.skin_named(src_prep["S_sub"], src_prep["weights"])
                      if (weights4 and src_prep["weights"]) else src_prep["S_sub"])
            fd = float_defect_src(Vp, T, bsqp, S_pose, src_prep["S_tri"], src_prep["vmap_sub"])
            log("M10 %-5s float(源相对) defect>%.1fmm&d_src<%.1fmm(effort:max(d_src,%.1fmm)): "
                "%d 块 %d v / 最大块 %.3f cm²（defect 中位 %.2f mm）；必要适配区 %.3f cm²；"
                "旧绝对口径（记录项）%.2f cm²"
                % (pose, fd["th_defect_mm"], fd["th_hug_mm"], fd["clearance_mm"],
                   fd["block_count"], fd["defect_verts"], fd["patch_cm2"], fd["defect_med_mm"],
                   fd["necessary_adaptation"]["area_cm2"], entry["float"]["patch_cm2"]))
        out[pose] = dict(sink=entry["sink"], chord=chord, poke=entry["poke_through"],
                         floats=entry["float"], split=entry["split"],
                         strain=entry["distortion"], short_edge=short, flags=entry["flags"],
                         sink_vertex=dict(verts=int((sd > 0).sum()), ratio=float((sd > 0).mean()),
                                          p95_mm=round(float(np.percentile(sd, 95) * 1000), 3),
                                          max_mm=round(float(sd.max() * 1000), 3)),
                         sink_parity=dict(verts=int((sink_p > 0).sum()),
                                          p95_mm=round(float(np.percentile(sink_p, 95) * 1000), 3),
                                          max_mm=round(float(sink_p.max() * 1000), 3)),
                         sink_normal_hint=dict(verts=int((sink_n > 0).sum()),
                                               p95_mm=round(float(np.percentile(sink_n, 95) * 1000), 3),
                                               max_mm=round(float(sink_n.max() * 1000), 3)),
                         sink_disputed=dict(n=dr["n"], ratio=dr["ratio"], bands=dr["bands"],
                                            worst=dr["worst"]),
                         float_defect=fd,
                         float_design=flt)
        log("M10 %-5s sink(共识) %4d p95 %5.2f max %6.2f | disputed %d | "
            "parity/hint max %6.2f/%6.2f | face min_sd %6.2f inside %.3f%% (%d tri) | "
            "poke %5.2f%% %5.1fmm | float %5.2fcm2 | split %d | strain p99 %.3f | short %d"
            % (pose, out[pose]["sink_vertex"]["verts"], out[pose]["sink_vertex"]["p95_mm"],
               out[pose]["sink_vertex"]["max_mm"], dr["n"],
               out[pose]["sink_parity"]["max_mm"], out[pose]["sink_normal_hint"]["max_mm"],
               chord["min_sd_mm"], chord["inside_ratio"] * 100,
               chord["tris_centroid_inside"], entry["poke_through"]["fraction"] * 100,
               entry["poke_through"]["depth_max_mm"], entry["float"]["patch_cm2"],
               entry["split"]["separated"], entry["distortion"]["strain_p99"], short["n"]))

    # 判决取最紧（两态里更差的一态）
    keys = list(out)

    def worst(fn, mode="max"):
        vs = [fn(out[p]) for p in keys if out[p] is not None]
        return (max(vs) if mode == "max" else min(vs)) if vs else None

    out["worst"] = dict(
        pose_list=keys,
        sink_verts=worst(lambda e: e["sink_vertex"]["verts"]),
        sink_p95_mm=worst(lambda e: e["sink_vertex"]["p95_mm"]),
        sink_max_mm=worst(lambda e: e["sink_vertex"]["max_mm"]),
        sink_parity_max_mm=worst(lambda e: e["sink_parity"]["max_mm"]),
        sink_normal_hint_max_mm=worst(lambda e: e["sink_normal_hint"]["max_mm"]),
        sink_disputed=worst(lambda e: e["sink_disputed"]["n"]),
        sink_disputed_ratio=worst(lambda e: e["sink_disputed"]["ratio"]),
        sink_patch_cm2=worst(lambda e: e["sink"]["patch_cm2"]),
        face_min_sd_mm=worst(lambda e: e["chord"]["min_sd_mm"], "min"),
        face_inside_ratio=worst(lambda e: e["chord"]["inside_ratio"]),
        face_tris_inside=worst(lambda e: e["chord"]["tris_centroid_inside"]),
        poke_fraction=worst(lambda e: e["poke"]["fraction"]),
        poke_pixels=worst(lambda e: e["poke"]["pixels"]),
        poke_depth_max_mm=worst(lambda e: e["poke"]["depth_max_mm"]),
        float_patch_cm2=worst(lambda e: e["floats"]["patch_cm2"]),
        float_absolute_hint=dict(patch_cm2=worst(lambda e: e["floats"]["patch_cm2"]),
                                 max_mm=worst(lambda e: e["floats"]["max_mm"]),
                                 rule="fo.float_mask(auto_float)：以件自身中位间隙为基准的旧绝对口径，"
                                      "只做记录、不进判决（易把下摆/荷叶边算成缺陷）"),
        float_defect=(None if any(out[p]["float_defect"] is None for p in keys) else dict(
            patch_cm2=worst(lambda e: e["float_defect"]["patch_cm2"]),
            defect_med_mm=worst(lambda e: e["float_defect"]["defect_med_mm"]),
            defect_med_worst_mm=worst(lambda e: e["float_defect"]["defect_med_worst_mm"]),
            defect_area_cm2=worst(lambda e: e["float_defect"]["defect_area_cm2"]),
            block_count=worst(lambda e: e["float_defect"]["block_count"]),
            defect_p95_mm=worst(lambda e: e["float_defect"]["defect_p95_mm"]),
            defect_max_mm=worst(lambda e: e["float_defect"]["defect_max_mm"]),
            defect_verts=worst(lambda e: e["float_defect"]["defect_verts"]),
            clearance_mm=TH_FLOAT_DEFECT["clearance_mm"],
            necessary_adaptation_cm2=worst(
                lambda e: e["float_defect"]["necessary_adaptation"]["area_cm2"]),
            necessary_adaptation_verts=worst(
                lambda e: e["float_defect"]["necessary_adaptation"]["verts"]),
            matched_frac=min(out[p]["float_defect"]["matched_frac"] for p in keys),
            by_pose={p: out[p]["float_defect"] for p in keys},
            thresholds=dict(TH_FLOAT_DEFECT))),
        float_design=dict(
            design=any(bool(out[p]["float_design"]["design"]) for p in keys),
            patch_cm2=worst(lambda e: e["float_design"]["patch_cm2"]),
            touches_boundary=any(bool(out[p]["float_design"]["touches_boundary"]) for p in keys),
            by_pose={p: out[p]["float_design"] for p in keys}),
        float_max_mm=worst(lambda e: e["floats"]["max_mm"]),
        split_pairs=worst(lambda e: e["split"]["separated"]),
        split_gap_max_mm=worst(lambda e: e["split"]["max_gap_mm"]),
        strain_p99=worst(lambda e: e["strain"]["strain_p99"]),
        short_edge_strain_max=worst(lambda e: e["short_edge"]["strain_max"]),
        short_edge_weight_l1_max=worst(lambda e: e["short_edge"]["weight_l1_max"]),
        short_edge_n=worst(lambda e: e["short_edge"]["n"]))
    # 把嵌套的 float_defect 摊成扁平键（REPORT 的「判词取紧」列按扁平键取；缺键会 KeyError）
    _fd = out["worst"].get("float_defect")
    out["worst"]["float_defect_med_mm"] = None if not _fd else _fd["defect_med_mm"]
    out["worst"]["float_defect_cm2"] = None if not _fd else _fd["patch_cm2"]
    out["worst"]["float_defect_blocks"] = None if not _fd else _fd["block_count"]
    out["worst"]["float_necessary_adaptation_cm2"] = None if not _fd else _fd[
        "necessary_adaptation_cm2"]
    out["heel_params"] = dict(height=heel[0], angle=heel[1], toe=heel[2])
    out["posed"] = bool(weights4)
    return out

# ---------------------------------------------------------------- 门禁
def grade(value, thr, kind="hi"):
    """hi = 越大越坏（thr 为上限）；lo = 越小越坏（thr 为下限，HARD 用 thr-0.05）。"""
    if value is None:
        return "N/A"
    if kind == "lo":
        if value < thr - 0.05:
            return "HARD"
        return "REVIEW" if value < thr else "PASS"
    hard = thr * 2.0
    if value > hard:
        return "HARD"
    return "REVIEW" if value > thr else "PASS"

def _TAG(key):
    """fidelity_tear 门禁项 → 层标（REPORT 里分组用）。"""
    if key.startswith("tear"):
        return "M12"
    if key.startswith("component"):
        return "M13"
    return "G3"

def build_gate(rep):
    items = []
    # 形状距离类的 TOL 按 group / 验收机位现算（其余直接读 TH）
    _inp = rep.get("inputs") or {}
    _stol = shape_tol(group_of(rep.get("name")), _inp.get("views"), _inp.get("size"))
    _th = dict(TH)
    _src = dict(TH_SRC)
    for _k in ("shape_p95_mm", "shape_max_mm", "shape_hausdorff_mm"):
        _th[_k] = _stol["review_mm"]
        _src[_k] = ("%s（%s：REVIEW %.4f mm = 1 px / HARD %.4f mm = 2 px；逐机位 %s）"
                    % (TH_SRC_EXTRA.get(_k, CLS_DESC["shape"]), _stol["group"],
                       _stol["review_mm"], _stol["hard_mm"],
                       "、".join("%s %.4f" % (k, v) for k, v in _stol["mm_per_px"].items())))

    def add(key, value, thr, kind="hi", unit="mm", note="", status=None):
        hard = ((thr - 0.05) if kind == "lo" else thr * 2.0) \
            if isinstance(thr, (int, float)) else "-"
        items.append(dict(key=key, value=value, thr=thr,
                          hard=(round(hard, 4) if isinstance(hard, float) else hard),
                          status=status or grade(value, thr, kind), unit=unit, note=note))

    m1 = rep.get("M1") or {}
    if rep.get("M0"):
        m0 = rep["M0"]
        uf = m0.get("unpaired_frac")
        add("unpaired_frac", uf, TH["unpaired_frac"], unit="ratio",
            status=("N/A" if uf is None else ("REVIEW" if uf > TH["unpaired_frac"] else "PASS")),
            note="对应歧义且空间也分不开 → 不进逐点量（%d 点）；>%.0f%% = 逐点量覆盖率不足"
                 % (m0.get("unpaired", 0), TH["unpaired_frac"] * 100))
    if m1:
        p95 = max(m1["d_src2prod"]["p95"], m1["d_prod2src"]["p95"])
        ad = (rep.get("adaptation") or {}).get("shape_p95_mm") or {}
        if ad.get("outside") is not None:
            add("shape_p95_mm", round(ad["outside"], 3), _th["shape_p95_mm"],
                note="已声明适配区 %d 顶点不计入：全读数 %.3f → 区外 %.3f（区外仍 HARD）"
                     % (ad.get("exempt_verts", 0), p95, ad["outside"]))
        else:
            add("shape_p95_mm", round(p95, 3), _th["shape_p95_mm"],
                note="TOL = %.4f mm（验收机位 %s 的 1 px；%s）"
                     % (_stol["review_mm"], _stol["group"], _stol["rule"]))
        add("shape_hausdorff_mm", m1["hausdorff_mm"], _th["shape_hausdorff_mm"])
    if rep.get("M2"):
        add("normal_p95_deg", rep["M2"]["main"]["p95"], TH["normal_p95_deg"], unit="deg",
            note="只取主壳（配件薄壳两面法向相反，不计）")
    if rep.get("M3"):
        add("stretch_frac", rep["M3"]["edge"]["out_of_range_ratio"], TH["stretch_frac"], unit="ratio")
        add("texel_frac", rep["M3"]["texel"]["over_hi_ratio"], TH["texel_frac"], unit="ratio")
        add("texel_p95", rep["M3"]["texel"]["ratio_p95"], TH["texel_hi"], unit="ratio")
        # C3：稀疏局部缺陷（p95 看不见的）必须另看 max 与越界连续块面积
        smax = rep["M3"]["edge"].get("ratio_max")
        if smax is not None:
            dev = max(float(smax), 1.0 / max(float(smax), 1e-9)) - 1.0
            add("stretch_max", round(dev, 6), round(TH["stretch_max"] - 1.0, 6), unit="ratio-1",
                note="边长比 max 的绝对偏离（拉伸/压缩都算）；p95 对稀疏缺陷不敏感")
        tmax = rep["M3"]["texel"].get("ratio_max")
        if tmax is not None:
            add("texel_max", round(abs(float(tmax) - 1.0), 6), round(TH["texel_max"] - 1.0, 6),
                unit="ratio-1", note="纹素密度比 max 的绝对偏离")
        for k_, v_ in (("stretch_patch_cm2", rep["M3"]["edge"].get("over_patch_cm2")),
                       ("texel_patch_cm2", rep["M3"]["texel"].get("over_patch_cm2"))):
            if v_ is not None:
                add(k_, v_, TH[k_], unit="cm2",
                    note="越界三角的连续块最大面积（稀疏局部缺陷的定罪面）")
    if rep.get("M4"):
        add("new_boundary_mm", rep["M4"]["new_boundary_length_mm"], TH["new_boundary_mm"],
            note="新增边界总长（已减源开边界/设计开口）；**计数/长度类 TOL = 0**：>0 即 HARD"
                 "（不是 mcd×2：mcd 13.523 mm 只是网格粒度，一个三角的周长）")
        _nbe = rep["M4"].get("new_boundary_edges")
        add("new_boundary_edges", _nbe, TH["new_boundary_edges"], unit="edge",
            status=(None if _nbe is None else ("PASS" if int(_nbe) == 0 else "HARD")),
            note="新增边界边数（源开边界 %s 条 / 设计开口 %s 条已减）；>0 即 HARD"
                 % (rep["M4"].get("src_boundary_edges"), rep["M4"].get("source_design_edges")))
        # B（语义澄清）：只增 INFO 级读数，new_boundary_mm / new_boundary_edges
        # 的数值、阈值与判级表达式一律不动；INFO 在 total 汇总里计 -1（不影响 gate.total）。
        add("new_boundary_prod_only_edges", rep["M4"].get("new_boundary_prod_only_edges"),
            None, unit="edge", status="INFO",
            note="真·产物独有开口：两端都已配对、但映射回源的边不是源自由边（边级判据）；"
                 "只记录不定罪")
        add("new_boundary_prod_only_mm", rep["M4"].get("new_boundary_prod_only_mm"),
            None, unit="mm", status="INFO",
            note="上述产物独有开口的边总长；只记录不定罪")
        add("new_boundary_unpaired_edges", rep["M4"].get("new_boundary_unpaired_edges"),
            None, unit="edge", status="INFO",
            note="配对失败造成的假新增边界：至少一端 pp2s == -1（不是真开口，是**对应关系**问题）；"
                 "只记录不定罪")
        add("new_boundary_unpaired_mm", rep["M4"].get("new_boundary_unpaired_mm"),
            None, unit="mm", status="INFO",
            note="上述配对失败边的边总长；只记录不定罪")
        st = rep["M4"].get("seam_tear")
        if st:
            add("seam_tear_mm", st["tear_total_mm"], TH["seam_tear_mm"],
                note="源侧位置重合顶点对在产物里被拉开的总长（>%.2f mm/对才计，那是可检下限）；"
                     "**TOL = 0**：>0 即 HARD；与 new_boundary_mm 分列、同进门禁："
                     "%d 对 / %d 组已判（共 %d 组）"
                     % (st["gap_thr_mm"], st["torn"], st["judged_pairs"],
                        st["src_weld_pairs"]))
            add("seam_tear_pairs", st["torn"], TH["seam_tear_pairs"], unit="pair",
                status=("PASS" if st["torn"] == 0 else "HARD"),
                note="缝合撕裂对数；**TOL = 0**：>0 即 HARD（旧口径只 REVIEW 保底，与「任何新增"
                     "都是缺陷」不一致，已改）；仅算源侧内缝（不在源开边界上）的焊接组")
            add("seam_tear_design_mm", st.get("tear_design_total_mm"), None, unit="mm",
                status="INFO",
                note="源开边界折边（下摆/袖口/须口）双面顶点被拉开的读数：%d 对 / %.3f mm"
                     "（最大 %.3f），**只记录不定罪**（同 GATE_CONTRACT「源设计开口」）；"
                     "这些组两端在源里就在开边界上，不是新增断裂"
                     % (st.get("torn_design", 0), st.get("tear_design_total_mm", 0.0),
                        st.get("tear_design_max_mm", 0.0)))
    if rep.get("M5"):
        add("tex_p95", rep["M5"]["a_diff"]["p95"], TH["tex_p95"], unit="0..255")
        add("tex_frac", rep["M5"]["a_diff"]["bad_ratio"], TH["tex_frac"], unit="ratio")
        add("reproj_frac", rep["M5"]["b_reproj"]["bad_pixel_ratio"], TH["reproj_frac"], unit="ratio")
    if rep.get("M6"):
        add("sink_mm", rep["M6"]["sink_depth_mm"], -TH["sink_mm"])
        # C3：sink 的 p95 / max / 连续块面积三条一起看
        #   sink_mm 本身就是 max 口径（全体顶点最小有符号距离），p95 对稀疏深陷不敏感
        add("sink_p95_mm", rep["M6"].get("sink_p95_mm"), -TH["sink_max_mm"], unit="mm",
            note="陷入深度 p95（= 0 但 max 深 = 稀疏局部陷体，看 sink_mm / sink_patch_cm2）")
        add("sink_patch_cm2", rep["M6"].get("sink_patch_cm2"), TH["sink_patch_cm2"], unit="cm2",
            note="陷入顶点所在三角的连续块最大面积；单点深陷 patch=0")
        fl = (rep["M6"].get("src_foot_loop") or {})
        cov = fl.get("cover_ratio")
        add("sole_coverage", cov if cov is not None else "N/A", TH["sole_coverage_min"], kind="lo",
            unit="ratio", note="源脚底开口环被产物朝下面覆盖的比例",
            status=None if cov is not None else "N/A")
    if rep.get("M9"):
        m9 = rep["M9"]
        npair = m9["selfint"].get("intra_component", {}).get("new_pairs",
                                                             m9["selfint"]["new_pairs"])
        add("new_selfint_pairs", npair, 0, unit="pair",
            status=("PASS" if npair == 0 else "HARD"),
            note="**intra_component** 新增自交对（同件内部）；>0 = HARD；inter 另列")
        nflip = m9["flips"]["flip_tris"]
        st = "PASS" if nflip == 0 else (
            "HARD" if m9["flips"]["flip_ratio"] > TH["flip_ratio_hard"] else "REVIEW")
        add("new_flip_tris", nflip, 0, unit="tri", status=st,
            note="三角级翻面（源基准 = 0）；占比 >%.0f%% = HARD" % (TH["flip_ratio_hard"] * 100))
        cov = m9["flips"].get("flip_coverage")
        if cov is not None:
            add("flip_coverage", cov, TH["flip_coverage_min"], kind="lo", unit="ratio",
                status=("PASS" if cov >= TH["flip_coverage_min"] else "REVIEW"),
                note="翻面可判三角覆盖率（1 − unjudged）；**只封顶 REVIEW**（覆盖率低 = 仪器没判到，"
                     "不是产物缺陷，不许定 HARD）；<%.0f%% = 翻面数不可作结论"
                     % (TH["flip_coverage_min"] * 100))
    if rep.get("M11") and "error" not in rep["M11"]:
        m11 = rep["M11"]
        amp = m11["summary"].get("ring_amp_ratio_worst")
        if amp is None:
            add("m11_ring_amp_ratio", "N/A", 1.0, unit="ratio", status="N/A",
                note="无可配对的环（全部 ? ）")
        else:
            dev = abs(float(amp) - 1.0)
            st = "PASS" if dev <= 0.10 else ("REVIEW" if dev <= 0.30 else "HARD")
            add("m11_ring_amp_ratio", round(float(amp), 4), 1.10, unit="ratio", status=st,
                note="齿形/荷叶边幅度比（产物/源）；[0.9,1.1] PASS / [0.7,1.3] REVIEW")
        rmax = m11["summary"].get("attach_rigid_max_mm")
        if rmax is None:
            add("m11_attach_rigid_mm", "N/A", 0.05, unit="mm", status="N/A",
                note="无刚体附件可判（全为环件或无法对应）")
        else:
            add("m11_attach_rigid_mm", rmax, 0.05, unit="mm",
                status=("PASS" if rmax <= 0.05 else "HARD"),
                note="飘带/蝴蝶结/散件 件内两两距离变化 max；环件已排除 %d 件"
                     % m11["summary"].get("attach_ring_exempt", 0))
        per = m11["summary"].get("pattern_period_ratio_worst")
        if per is None:
            add("m11_pattern_period_ratio", "N/A", 1.0, unit="ratio", status="N/A",
                note="无可比周期岛")
        else:
            dev = abs(float(per) - 1.0)
            add("m11_pattern_period_ratio", round(float(per), 4), 1.05, unit="ratio",
                status=("PASS" if dev <= 0.05 else "REVIEW"),
                note="岛内图案自相关周期比（产物/源）；拉伸的独立证据")
    if rep.get("M8"):
        ious = [v["iou"] for v in rep["M8"].values() if isinstance(v, dict) and "iou" in v]
        if ious:
            add("solo_iou_min", round(min(ious), 4), TH["solo_iou_min"], kind="lo", unit="IoU")
    if rep.get("M10"):
        w = rep["M10"]["worst"]
        add("m10_sink_p95_mm", round(float(w["sink_p95_mm"]), 3), fo.TH["visible_mm"],
            note="顶点级有符号距离，**共识口径**（parity 与 k=1 法线同号才计；两态取紧）")
        add("m10_sink_disputed", int(w["sink_disputed"]), 0, unit="vert",
            status="PASS" if w["sink_disputed"] == 0 else "REVIEW",
            note="两态更差态的定号分歧顶点数（不参与 m10_sink_* 读数，只封顶 REVIEW）")
        add("m10_sink_normal_hint_mm", round(float(w["sink_normal_hint_max_mm"]), 3),
            fo.TH["visible_mm"], status="HINT",
            note="旧 k=1 最近顶点法线口径的最大陷入深度（提示，不进判决）")
        add("m10_sink_patch_cm2", round(float(w["sink_patch_cm2"]), 3), fo.TH["sink_patch_cm2"],
            unit="cm2")
        add("m10_face_min_sd_mm", round(float(w["face_min_sd_mm"]), 3), fo.TH["visible_mm"],
            unit="mm", note="面级弦切：N=10 重心采样最小有符号距离（负=面心已穿体）",
            status=("PASS" if w["face_min_sd_mm"] >= -fo.TH["visible_mm"] else
                    ("HARD" if w["face_tris_inside"] > 0 else "REVIEW")))
        add("m10_face_inside_ratio", round(float(w["face_inside_ratio"]), 5), 0.0, unit="ratio",
            status=("PASS" if w["face_tris_inside"] == 0 else "HARD"),
            note="弦切采样落入体内的比例；重心在体内的三角 %d 个" % int(w["face_tris_inside"]))
        add("m10_poke_fraction", round(float(w["poke_fraction"]), 5), fo.TH["poke_fraction"],
            unit="ratio", note="四视角像素 poke（两态取紧）")
        add("m10_float_defect_mm",
            (None if w.get("float_defect") is None else
             round(float(w["float_defect"]["defect_med_worst_mm"]), 3)),
            TH_FLOAT_DEFECT["review_mm"], unit="mm",
            status=("N/A" if w.get("float_defect") is None else
                    ("HARD" if w["float_defect"]["defect_med_worst_mm"] > TH_FLOAT_DEFECT["hard_mm"]
                     else ("REVIEW" if w["float_defect"]["defect_med_worst_mm"]
                           > TH_FLOAT_DEFECT["review_mm"] else "PASS"))),
            note="float 源相对口径：defect = d_prod − max(d_src, 净空 %.1f mm)，缺陷块的 defect "
                 "中位取**最差块**（面积≥1 cm²）；REVIEW %.0f mm = 最小稳定检出 5 mm×2，HARD %.0f mm"
                 " = ×4（出处 d1_thresholds.json）；只算 d_src<%.1f mm 的贴合源区"
                 "（离体裙摆/荷叶边不计）。E1 修正：源件穿入基线时产物移到净空属**必要适配**，"
                 "不计浮空（旧式 defect=sd_p−d_src 会把这段算成 10 mm 以上）"
                 % (TH_FLOAT_DEFECT["clearance_mm"],
                    TH_FLOAT_DEFECT["review_mm"], TH_FLOAT_DEFECT["hard_mm"],
                    TH_FLOAT_DEFECT["hug_mm"]))
        add("m10_float_defect_cm2",
            (None if w.get("float_defect") is None else
             round(float(w["float_defect"]["defect_area_cm2"]), 3)),
            fo.TH["float_patch_cm2"], unit="cm2",
            status=("N/A" if w.get("float_defect") is None else
                    ("PASS" if w["float_defect"]["defect_area_cm2"] <= fo.TH["float_patch_cm2"]
                     else ("HARD" if w["float_defect"]["defect_med_worst_mm"]
                           > TH_FLOAT_DEFECT["hard_mm"] else "REVIEW"))),
            note="源相对口径下「中位超 REVIEW 线」的缺陷块面积合计（阈值沿用 fo.TH.float_patch_cm2=%.1f cm²；"
                 "幅值判定看 m10_float_defect_mm）" % fo.TH["float_patch_cm2"])
        add("m10_float_absolute_hint_cm2", round(float(w["float_patch_cm2"]), 3),
            fo.TH["float_patch_cm2"], unit="cm2", status="HINT",
            note="旧绝对口径（fo.float_mask，件自身中位基准）的浮空块面积，**只记录不判**；"
                 "它会把源本已离体的下摆/荷叶边算成缺陷（下摆那 71.99 cm² 即此）")
        add("m10_split_pairs", int(w["split_pairs"]), fo.TH["split_pairs"], unit="pair",
            status=("PASS" if w["split_pairs"] == 0 else "HARD"))
        add("m10_strain_p99", round(float(w["strain_p99"]), 4), fo.TH["strain_p99"], unit="ratio")
        add("m10_short_edge_strain_max", round(float(w["short_edge_strain_max"]), 4),
            fo.TH_STRAIN_P99, unit="ratio",
            note="rest<2 mm 的短边单列（两端权重 L1 最大 %.3f）" % w["short_edge_weight_l1_max"])
        add("m10_short_edge_weight_l1", round(float(w["short_edge_weight_l1_max"]), 4),
            fo.TH_SPLIT_W, unit="L1",
            status=("PASS" if w["short_edge_weight_l1_max"] <= fo.TH_SPLIT_W else "REVIEW"))
    # ---- H1：并入 M12 / M13 / G3（fidelity_tear）六条新门禁
    tear = rep.get("tear") or {}
    if tear and not tear.get("error"):
        # A：layer 改成**证据合并**（几何证据 M9 intra 自交 / M9 翻面 / M13 分裂 / G3 折痕链 /
        # M4 缝合撕裂 / M12 flatΔ 任一条超线 ⇒ 几何层），这里拿完整 rep 重算一次盖掉 run_mesh
        # 时的初步值（那时只有 M12/M13/G3，M9/M4 还没算）。门禁 items 本身不变。
        try:
            import fidelity_tear as _ft
            tear["gate"] = _ft.tear_gate(tear, rep)
        except Exception as _exc:
            tear["gate_note"] = "证据合并重算失败，沿用初算：%s" % _exc
        tg = tear.get("gate") or {}
        for it in tg.get("items") or []:
            if it["status"] == "INFO":
                continue
            items.append(dict(key=it["key"], value=it["value"], thr=it["thr"],
                              hard=("-" if it["thr"] is None else it["thr"]),
                              status=it["status"], unit=it.get("unit"),
                              note="[%s] %s" % (_TAG(it["key"]), it.get("note", ""))))
        rep.setdefault("tear_gate_summary", dict(
            layer=tg.get("layer"), layer_text=tg.get("layer_text"),
            worst=tg.get("worst"), evidence_triggered=tg.get("evidence_triggered"),
            thresholds=tg.get("thresholds"), th_src=tg.get("th_src")))
    order = {"HARD": 2, "REVIEW": 1, "PASS": 0, "N/A": -1, "HINT": -1,
             "INFO": -1, "UNVERIFIABLE": -1}
    total = "PASS"
    for it in items:
        if order[it["status"]] > order[total]:
            total = it["status"]
    # 生效阈值回写（json / REPORT 读的是这一份，不再读模块全局 TH）
    rep["thresholds"] = _th
    rep["threshold_sources"] = _src
    rep["shape_tol"] = _stol
    rep["threshold_semantics"] = dict(
        tol="TH = 容差（判决用）", mcd="TH_MCD = 仪器灵敏度（仅注记，不进判决）",
        classes=CLS_DESC, key_class=TH_CLASS,
        shape_tol=_stol,
        note="旧口径把门禁线写成 mcd×2（shape_p95_mm 0.040 mm / new_boundary_mm 27.046 mm），"
             "把「看得见」当成「可以容忍」；本轮按四类取值重定")
    return dict(items=items, total=total)

# ---------------------------------------------------------------- M11 设计特征保源（R5）
def ring_profile(pts, nbin=24, sigma=2.0):
    """边界环齿形剖面，口径 = common/04 §13：

    极心取该环边界点的截面重心；15° 分 24 格，逐格取最高 y；空格用相邻非空线性插值；
    σ≈2 格环向高斯圆滑；各减自身均值；最高格旋到 0°。
    返回 (prof, center, amp)，prof 已对齐到最高格在 index 0。
    """
    from scipy.ndimage import gaussian_filter1d
    pts = np.asarray(pts, np.float64)
    c = pts.mean(0)
    ang = np.arctan2(pts[:, 2] - c[2], pts[:, 0] - c[0])
    idx = np.floor((ang + np.pi) / (2.0 * np.pi) * nbin).astype(np.int64) % nbin
    prof = np.full(nbin, np.nan)
    for b in range(nbin):
        m = idx == b
        if m.any():
            prof[b] = float(pts[m, 1].max())
    ok = np.isfinite(prof)
    if ok.sum() < 3:
        return None, c, None
    if not ok.all():                      # 循环线性插值
        k = np.arange(nbin)
        kk = np.concatenate([k[ok] - nbin, k[ok], k[ok] + nbin])
        vv = np.concatenate([prof[ok], prof[ok], prof[ok]])
        prof = np.interp(k, kk, vv)
    sm = gaussian_filter1d(prof, sigma, mode="wrap")
    sm = sm - sm.mean()
    r = int(np.argmax(sm))
    sm = np.roll(sm, -r)
    return sm, c, float(sm.max() - sm.min())

def _uv_islands(P_uv, P_tri, min_tris=8):
    """UV 岛 = UV 缝切开的连通块（按 UV 位置焊接后）分组件；返回列表 [{tris, bbox}]。"""
    key = np.round(np.asarray(P_uv, np.float64) * 1e5).astype(np.int64)
    _u, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    par = np.arange(inv.max() + 1)

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    T = inv[np.asarray(P_tri, np.int64).reshape(-1, 3)]
    for a, b, c in T:
        for u, v in ((a, b), (b, c), (c, a)):
            ru, rv = find(int(u)), find(int(v))
            if ru != rv:
                par[ru] = rv
    lab = np.array([find(int(t[0])) for t in T], np.int64)
    out = []
    uv = np.asarray(P_uv, np.float64)
    for r in np.unique(lab):
        ts = np.where(lab == r)[0]
        if len(ts) < min_tris:
            continue
        pts = uv[P_tri[ts]].reshape(-1, 2)
        lo, hi = pts.min(0), pts.max(0)
        out.append(dict(tris=ts, bbox=[float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1])],
                        n_tris=int(len(ts))))
    out.sort(key=lambda d: -d["n_tris"])
    return out

def pattern_period(img, uv, tri, bbox, max_px=256, scale=None):
    """岛内图案的二维周期（自相关最强非零峰的最短格向量长度，px）。

    无显著峰（峰值比 < 1.5）=> None（非周期岛，报 N/A）。
    `scale`：两岛互比时必须传**同一个**整数缩放（各自按裁块尺寸挑会差整数倍）。
    """
    import cv2
    H, W = img.shape[:2]
    x0 = int(np.floor(bbox[0] * W))
    x1 = int(np.ceil(bbox[2] * W))
    y0 = int(np.floor((1.0 - bbox[3]) * H))
    y1 = int(np.ceil((1.0 - bbox[1]) * H))
    x0, y0 = max(x0, 0), max(y0, 0)
    x1, y1 = min(x1, W), min(y1, H)
    if x1 - x0 < 24 or y1 - y0 < 24:
        return None
    crop = img[y0:y1, x0:x1]
    if crop.ndim == 3:
        crop = crop.mean(2)
    if scale is None:
        scale = max(1, int(np.ceil(max(crop.shape) / float(max_px))))
    if scale > 1:
        crop = cv2.resize(crop, (crop.shape[1] // scale, crop.shape[0] // scale),
                          interpolation=cv2.INTER_AREA)
    msk = np.zeros(crop.shape, np.uint8)
    vv = np.stack([(uv[tri].reshape(-1, 2)[:, 0] * W - x0) / scale,
                   ((1.0 - uv[tri].reshape(-1, 2)[:, 1]) * H - y0) / scale], 1)
    vv = vv.reshape(-1, 3, 2)
    for q in vv:
        cv2.fillPoly(msk, [np.round(q).astype(np.int32)], 1)
    if msk.sum() < 200:
        return None
    a = np.where(msk > 0, crop - crop[msk > 0].mean(), 0.0)
    n = a.shape
    F = np.fft.rfft2(a, s=(2 * n[0], 2 * n[1]))
    ac = np.fft.irfft2(F * np.conj(F), s=(2 * n[0], 2 * n[1]))
    ac = np.fft.fftshift(ac / max(ac[0, 0], 1e-12))
    cy, cx = np.array(ac.shape) // 2
    win = ac[cy - 40:cy + 41, cx - 40:cx + 41].copy()
    if win.size == 0 or min(win.shape) < 9:      # 岛太小，窗口截不出来
        return None
    h2, w2 = win.shape[0] // 2, win.shape[1] // 2
    yy, xx = np.mgrid[0:win.shape[0], 0:win.shape[1]]
    yy = yy - h2
    xx = xx - w2
    r = np.hypot(yy, xx)
    win[r < 3] = -np.inf
    # 只取半个平面（避开对称峰重复）
    win[(yy < 0) | ((yy == 0) & (xx < 0))] = -np.inf
    pk = float(np.nanmax(win))
    if not np.isfinite(pk) or pk < 0.25:
        return None
    # 取最强峰的 85% 以上的局部极大，按长度排序；找最短线性无关的两向量
    cand = []
    for iy in range(1, win.shape[0] - 1):
        for ix in range(1, win.shape[1] - 1):
            v = win[iy, ix]
            if not np.isfinite(v) or v < pk * 0.85:
                continue
            if v < win[iy - 1, ix] or v < win[iy + 1, ix] or v < win[iy, ix - 1] or v < win[iy, ix + 1]:
                continue
            cand.append((float(np.hypot(iy - h2, ix - w2)), ix - w2, iy - h2, v))
    cand.sort()
    if not cand:
        return None
    v1 = np.array([cand[0][1], cand[0][2]], float)
    v2 = None
    for _L, dx, dy, _v in cand[1:]:
        w = np.array([dx, dy], float)
        if abs(v1[0] * w[1] - v1[1] * w[0]) / max(np.linalg.norm(v1) * np.linalg.norm(w), 1e-9) > 0.25:
            v2 = w
            break
    return dict(period_px=round(float(np.linalg.norm(v1) * scale), 3), v1_px=[int(v1[0]), int(v1[1])],
                v2_px=None if v2 is None else [int(v2[0]), int(v2[1])], peak=round(pk, 4),
                n_peaks=len(cand), scale=int(scale), crop=[int(x0), int(y0), int(x1 - x0), int(y1 - y0)])

def m11_design(rep, src, prod, S_pos, S_uv, S_tri, Sg, P_pos, P_uv, P_tri, s, pp2s):
    """M11 设计特征保源：环剖面幅度比 / 附件刚体性 / 图案尺度比。"""
    from scipy.spatial import cKDTree
    out = {}
    # ---- (1) 逐边界环剖面幅度比
    S_be = cod.boundary_edges(S_tri)
    P_be = cod.boundary_edges(P_tri)
    s_ch = fg.edge_chains(S_be)
    p_ch = fg.edge_chains(P_be)
    s_rings = []
    for ch in s_ch:
        pts = Sg[np.asarray(ch, np.int64)]
        if len(pts) < 6:
            continue
        per = float(np.linalg.norm(np.diff(np.vstack([pts, pts[:1]]), axis=0), axis=1).sum())
        s_rings.append(dict(pts=pts, per=per * 1000.0, cen=pts.mean(0)))
    p_rings = []
    for ch in p_ch:
        pts = P_pos[np.asarray(ch, np.int64)]
        if len(pts) < 6:
            continue
        per = float(np.linalg.norm(np.diff(np.vstack([pts, pts[:1]]), axis=0), axis=1).sum())
        p_rings.append(dict(pts=pts, per=per * 1000.0, cen=pts.mean(0)))
    used = set()
    pairs = []
    for pr in p_rings:
        best, bi = None, -1
        for i, sr in enumerate(s_rings):
            if i in used:
                continue
            cost = abs(pr["per"] - sr["per"]) / max(pr["per"], sr["per"], 1e-6) + \
                float(np.linalg.norm(pr["cen"] - sr["cen"])) / 0.03
            if best is None or cost < best:
                best, bi = cost, i
        if bi >= 0 and best is not None and best < 1.5:
            used.add(bi)
            pairs.append((pr, s_rings[bi], best))
        else:
            pairs.append((pr, None, None))
    ring_rows = []
    for pr, sr, cost in pairs:
        pp, pcen, pamp = ring_profile(pr["pts"])
        if sr is None or pamp is None:
            ring_rows.append(dict(perim_mm=round(pr["per"], 2),
                                  centroid=[round(float(x), 4) for x in pr["cen"]],
                                  amplitude_ratio=None, note="配不上源环 -> ?",
                                  prod_amp_mm=None, src_amp_mm=None))
            continue
        sp_, scen, samp = ring_profile(sr["pts"])
        if samp is None or samp < 1e-6:
            ring_rows.append(dict(perim_mm=round(pr["per"], 2),
                                  centroid=[round(float(x), 4) for x in pr["cen"]],
                                  amplitude_ratio=None, note="源环无齿形幅度 -> 不比",
                                  prod_amp_mm=round(pamp * 1000, 3), src_amp_mm=None))
            continue
        rmse = float(np.sqrt(np.mean((pp - sp_) ** 2)))
        mx = float(np.max(np.abs(pp - sp_)))
        ring_rows.append(dict(perim_mm=round(pr["per"], 2),
                              centroid=[round(float(x), 4) for x in pr["cen"]],
                              match_cost=round(float(cost), 4),
                              pair_dist_mm=round(float(np.linalg.norm(pcen - scen)) * 1000, 2),
                              prod_amp_mm=round(pamp * 1000, 3), src_amp_mm=round(samp * 1000, 3),
                              amplitude_ratio=round(pamp / samp, 4),
                              profile_rmse_mm=round(rmse * 1000, 3),
                              profile_max_dev_mm=round(mx * 1000, 3),
                              prod_profile_mm=[round(float(x) * 1000, 2) for x in pp],
                              src_profile_mm=[round(float(x) * 1000, 2) for x in sp_]))
    out["rings"] = ring_rows

    # ---- (2) 附件刚体性
    proots = cod.components(len(P_pos), P_tri)
    sizes = sorted(((int((proots == r).sum()), int(r)) for r in np.unique(proots)), reverse=True)
    main_r = sizes[0][1] if sizes else None
    host_r = None
    if main_r is not None:
        hv = np.where(proots == main_r)[0]
        host_r = float(np.linalg.norm(P_pos[hv][:, [0, 2]] - P_pos[hv][:, [0, 2]].mean(0), axis=1).mean())
    att_rows = []
    for n_v, r in sizes[1:]:
        if n_v < 4:
            continue
        vids = np.where(proots == r)[0]
        mv = [int(v) for v in vids if pp2s[v] >= 0]
        cen = P_pos[vids].mean(0)
        rad = float(np.linalg.norm(P_pos[vids][:, [0, 2]] - cen[[0, 2]], axis=1).mean())
        ang = np.arctan2(P_pos[vids][:, 2] - cen[2], P_pos[vids][:, 0] - cen[0])
        sec = len(np.unique(np.floor((ang + np.pi) / (2 * np.pi) * 12).astype(int) % 12))
        is_ring = (sec >= 10) and (host_r is None or rad >= 0.6 * host_r)
        rigid_max = None
        if len(mv) >= 4:
            idx = np.array(mv, np.int64)
            if len(idx) > 60:
                idx = idx[np.linspace(0, len(idx) - 1, 60).astype(int)]
            sv = pp2s[idx]
            Ps = P_pos[idx]
            Ss = Sg[sv]
            dp = np.linalg.norm(Ps[:, None] - Ps[None], axis=2)
            ds = np.linalg.norm(Ss[:, None] - Ss[None], axis=2)
            iu = np.triu_indices(len(idx), 1)
            rigid_max = float(np.abs(dp[iu] - ds[iu]).max())
        att_rows.append(dict(component=int(r), verts=int(n_v), matched=int(len(mv)),
                             angular_sectors=int(sec), mean_radius_mm=round(rad * 1000, 2),
                             host_radius_mm=None if host_r is None else round(host_r * 1000, 2),
                             kind="ring" if is_ring else "rigid",
                             centroid=[round(float(x), 4) for x in cen],
                             region=cod.region_of(cen),
                             rigid_max_mm=None if rigid_max is None else round(rigid_max * 1000, 3)))
    att_rows.sort(key=lambda d: -(d["rigid_max_mm"] or 0.0))
    out["attachments"] = att_rows

    # ---- (3) 图案尺度比（逐岛自相关周期）
    pat_rows = []
    if src.get("tex") is not None and prod.get("tex") is not None:
        si = _uv_islands(S_uv, S_tri)
        pi = _uv_islands(P_uv, P_tri)
        for isl in pi[:8]:
            # 配对：UV bbox 中心最近 + 面积最近的源岛
            c0 = np.array([(isl["bbox"][0] + isl["bbox"][2]) / 2, (isl["bbox"][1] + isl["bbox"][3]) / 2])
            best, bj = None, None
            for j, sj in enumerate(si[:12]):
                c1 = np.array([(sj["bbox"][0] + sj["bbox"][2]) / 2, (sj["bbox"][1] + sj["bbox"][3]) / 2])
                cost = float(np.linalg.norm(c0 - c1)) + abs(np.log(max(isl["n_tris"], 1) /
                                                                 max(sj["n_tris"], 1)))
                if best is None or cost < best:
                    best, bj = cost, j
            if bj is None:
                continue
            sj = si[bj]
            # 两个岛必须用同一个缩放倍率：各自按裁块高度挑倍率会让周期恰好差整数倍
            _Hs, _Ws = np.asarray(src["tex"]).shape[:2]
            _Hp, _Wp = np.asarray(prod["tex"]).shape[:2]
            _dims = []
            for (bx, H, W) in ((isl["bbox"], _Hp, _Wp), (sj["bbox"], _Hs, _Ws)):
                _x0 = max(int(np.floor(bx[0] * W)), 0); _x1 = min(int(np.ceil(bx[2] * W)), W)
                _y0 = max(int(np.floor((1.0 - bx[3]) * H)), 0); _y1 = min(int(np.ceil((1.0 - bx[1]) * H)), H)
                _dims += [_x1 - _x0, _y1 - _y0]
            _sc = max(1, int(np.ceil(max(_dims) / 256.0)))
            pp = pattern_period(np.asarray(prod["tex"], np.float64), P_uv, P_tri[isl["tris"]], isl["bbox"],
                                scale=_sc)
            sp = pattern_period(np.asarray(src["tex"], np.float64), S_uv, S_tri[sj["tris"]], sj["bbox"],
                                scale=_sc)
            row = dict(prod_island=dict(bbox=[round(float(x), 4) for x in isl["bbox"]],
                                        n_tris=isl["n_tris"]),
                       src_island=dict(bbox=[round(float(x), 4) for x in sj["bbox"]],
                                       n_tris=sj["n_tris"]),
                       pair_cost=round(float(best), 4),
                       prod_period=pp, src_period=sp)
            if pp and sp:
                row["period_ratio"] = round(float(pp["period_px"] / sp["period_px"]), 4)
                row["v1_ratio"] = [round(float(a) / max(b, 1e-9), 4) for a, b in
                                   zip(pp["v1_px"], sp["v1_px"])]
            else:
                row["period_ratio"] = None
                row["note"] = "非周期岛 / 岛太小 -> N/A"
            pat_rows.append(row)
    out["patterns"] = pat_rows

    # ---- 汇总
    amps = [r["amplitude_ratio"] for r in ring_rows if r.get("amplitude_ratio") is not None]
    rigid = [r["rigid_max_mm"] for r in att_rows
             if r["kind"] == "rigid" and r.get("rigid_max_mm") is not None]
    pers = [r["period_ratio"] for r in pat_rows if r.get("period_ratio") is not None]
    out["summary"] = dict(
        ring_pairs=len(amps), ring_unpaired=sum(1 for r in ring_rows if r.get("amplitude_ratio") is None),
        ring_amp_ratio_worst=None if not amps else round(float(max(amps, key=lambda x: abs(np.log(x)))), 4),
        ring_profile_rmse_worst_mm=None if not ring_rows else
        round(max([r["profile_rmse_mm"] for r in ring_rows if "profile_rmse_mm" in r], default=0.0), 3),
        attach_rigid_checked=len(rigid), attach_rigid_max_mm=None if not rigid else round(max(rigid), 3),
        attach_ring_exempt=sum(1 for r in att_rows if r["kind"] == "ring"),
        pattern_islands_compared=len(pers),
        pattern_period_ratio_worst=None if not pers else round(float(max(pers, key=lambda x: abs(np.log(x)))), 4),
    )
    return out

# ---------------------------------------------------------------- 主流程
def patch_stats(P_pos, T, mask, area_cm2=None):
    """C3：把「逐三角是否越界」聚成**连续块**，返回块数 / 最大块面积 / 总面积。

    为什么要它：p95 对稀疏局部缺陷不敏感（4 % 顶点深陷，p95 仍是 0）。分布型量改成
    「p50/p95/p99/max + 超阈连续块面积」双口径后：`max` 管「有多深」，`patch` 管
    「多大一片」——单点尖刺 patch=0 只进 max，成片缺陷 max 与 patch 同时报。
    相邻 = 共用一条边。
    """
    P_pos = np.asarray(P_pos, np.float64)
    T = np.asarray(T, np.int64).reshape(-1, 3)
    mask = np.asarray(mask, bool)
    ntri = len(T)
    if area_cm2 is None:
        area_cm2 = fg.tri_areas(P_pos, T) * 1.0e4
    area_cm2 = np.asarray(area_cm2, np.float64)
    n_bad = int(mask.sum())
    if n_bad == 0 or ntri == 0:
        return dict(n_tris=n_bad, n_components=0, max_area_cm2=0.0, total_area_cm2=0.0,
                    max_centroid=None)
    emap = defaultdict(list)
    for ti in range(ntri):
        for a, b in ((0, 1), (1, 2), (2, 0)):
            emap[tuple(sorted((int(T[ti, a]), int(T[ti, b]))))].append(ti)
    par = np.arange(ntri)

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    for _e, ts in emap.items():
        for j in range(1, len(ts)):
            ra, rb = find(ts[0]), find(ts[j])
            if ra != rb:
                par[ra] = rb
    roots = defaultdict(list)
    for ti in np.flatnonzero(mask):
        roots[find(int(ti))].append(int(ti))
    best, best_a = None, 0.0
    for _r, ts in roots.items():
        a = float(area_cm2[ts].sum())
        if a > best_a:
            best, best_a = ts, a
    cen = P_pos[np.unique(T[best])].mean(0) if best else None
    return dict(n_tris=n_bad, n_components=int(len(roots)),
                max_area_cm2=round(best_a, 4),
                total_area_cm2=round(float(area_cm2[mask].sum()), 4),
                max_centroid=None if cen is None else [round(float(x), 4) for x in cen])

def umeyama_all(A, B):
    """全点 Umeyama（不放外点、不反射）：求 A -> B 的 s / R / t。"""
    A = np.asarray(A, np.float64)
    B = np.asarray(B, np.float64)
    if A.shape != B.shape:
        raise ValueError("shape %s vs %s" % (A.shape, B.shape))
    ma, mb = A.mean(0), B.mean(0)
    Ac, Bc = A - ma, B - mb
    C = (Bc.T @ Ac) / float(len(A))
    U, S, Vt = np.linalg.svd(C)
    D = np.eye(3)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        D[2, 2] = -1.0
    R = U @ D @ Vt
    var_a = float((Ac * Ac).sum() / len(A))
    s = float(np.trace(np.diag(S) @ D) / var_a) if var_a > 1e-18 else 1.0
    t = mb - s * (R @ ma)
    return s, R, t

def fit_report(A, B, s, R, t):
    """拟合残差 + 逐轴缩放（判「是不是纯均匀缩放」）。"""
    Ar = (R @ np.asarray(A, np.float64).T).T
    Bn = np.asarray(B, np.float64)
    res = np.linalg.norm((s * Ar.T).T + t - Bn, axis=1) * 1000.0
    ax = []
    for k in range(3):
        d = float(Ar[:, k] @ Ar[:, k])
        ax.append(float(Ar[:, k] @ Bn[:, k]) / d if d > 1e-18 else float('nan'))
    return dict(s=round(float(s), 8),
                resid_mm=dict(mean=round(float(res.mean()), 4),
                              p95=round(float(np.percentile(res, 95)), 4),
                              max=round(float(res.max()), 4)),
                axis_scale=[round(float(x), 6) for x in ax],
                axis_spread=round(float((max(ax) - min(ax)) / max(abs(np.mean(ax)), 1e-12)), 6))

def resolve_base(a, out_dir):
    """判定/解析验收基线，返回 (a, provenance)。

    权威基线 = 运行时默认体型滑条下的 o_body BakeMesh（游戏里实际穿的那副身子）。
    `work/verify/body.npz` 是 sharedMesh（绑定姿势）—— 差一个相似变换：
    实测 s = 0.92208334，但**不是**纯均匀缩放（逐轴 0.9284/0.9198/0.9292，轴间差 1.01%，
    残差 mean 1.92 / p95 7.61 / max 9.88 mm，来自体型滑条对网格的形态改动）。
    所以默认基线取**直接 dump 的那副**，body.npz 降级为绑定姿势参考。
    """
    bind = os.path.join(REPO, "work", "verify", "body.npz")
    rtb = os.path.join(REPO, "work", "verify", "base_runtime.npz")
    base_mesh = getattr(a, "base_mesh", "") or ""
    body_arg = getattr(a, "body", "") or ""
    explicit_base = bool(base_mesh) and os.path.abspath(base_mesh) != os.path.abspath(rtb)
    fallback_note = ""
    if base_mesh and os.path.exists(base_mesh):
        path = base_mesh
    elif explicit_base:
        raise SystemExit("基线 npz 不存在（--base-mesh 显式指定）：%s" % base_mesh)
    else:
        cand = []
        if body_arg and os.path.exists(body_arg):
            cand.append(("--body", body_arg))
        if os.path.exists(bind):
            cand.append(("body.npz", bind))
        if not cand:
            raise SystemExit("基线 npz 不存在：%s（且无 --body / body.npz 可降级）" % rtb)
        src_name, path = cand[0]
        fallback_note = ("默认运行时基线不存在（%s）；降级为 %s（%s）。"
                         "降级读数只作绑定姿势参考，不能作为运行时贴合最终判决；"
                         "运行时贴合须用桥接 meshDump（meshBaked:1）复核"
                         % (rtb, src_name, path))
    prov = dict(path=os.path.abspath(path), bind_path=os.path.abspath(bind),
                space="authored", resolved_from=os.path.abspath(path),
                fallback=bool(fallback_note), fallback_note=fallback_note)
    # 只有「运行时基线」（base_runtime.npz，含形态差）才需要映回绑定姿势空间；
    # 其它传入的基线（body.npz / 自定义 npz）原样使用，不做任何变换。
    if os.path.basename(path) != "base_runtime.npz":
        prov.update(is_runtime=False, s_to_bind=1.0,
                    note="基线原样使用（绑定姿势参考或自定义 npz）；读数即该 npz 的标度")
        if fallback_note:
            prov["note"] = fallback_note
            print("BASE> WARN " + fallback_note)
        a.body = path
        print("BASE> %s（原样使用；无标度换算）" % prov["path"])
        return a, prov

    bd = np.load(path, allow_pickle=True)
    bb = np.load(bind, allow_pickle=True)
    Bn = np.asarray(bd["positions"], np.float64)
    Bb = np.asarray(bb["positions"], np.float64)
    if Bn.shape != Bb.shape:
        raise SystemExit("基线顶点数与 body.npz 不同（%s vs %s）" % (Bn.shape, Bb.shape))
    _s = float(getattr(a, "base_scale", 0.0) or 0.0)
    s, R, t = umeyama_all(Bn, Bb)          # 运行时基线 -> 绑定姿势空间
    if _s:
        s = _s
    fr = fit_report(Bn, Bb, s, R, t)
    prov.update(is_runtime=True, s_to_bind=round(float(s), 8),
                fit=fr, fits_pure_uniform=bool(fr["axis_spread"] < 2e-3 and
                                               fr["resid_mm"]["max"] < 1.0),
                scale_overridden=bool(_s))
    # 映回绑定姿势空间的基线：位置 (1/s)·R^T·(p - t)，法向 R^T·n（均匀缩放不改法向）
    out = {}
    for k in bb.files:
        out[k] = np.asarray(bb[k])
    # 基线（运行时空间）-> 绑定姿势空间 = 相似变换的**正方向** s·R·p + t
    pos = s * (R @ Bn.T).T + t
    out["positions"] = pos
    if "normals" in bd.files:
        out["normals"] = (R @ np.asarray(bd["normals"], np.float64).T).T
    tgt = os.path.join(out_dir, "_base_authored.npz")
    np.savez(tgt, **out)
    a.body = tgt
    prov["resolved"] = os.path.abspath(tgt)
    print("BASE> %s（运行时 BakeMesh）s=%.8f 逐轴 %s 残差 p95 %.4f / max %.4f mm -> %s 空间 %s"
          % (prov["path"], prov["s_to_bind"], fr["axis_scale"], fr["resid_mm"]["p95"],
             fr["resid_mm"]["max"], prov["space"], prov["resolved"]))
    if not prov["fits_pure_uniform"]:
        print("BASE> 注意：不是纯均匀缩放（轴间差 %.3f%%），形态差按几何如实保留"
              % (fr["axis_spread"] * 100.0))
    return a, prov

def run_core(src, prod, a, out_dir, do_visual=True):
    """src/prod 都是 dict(pos, uv, tri, tex)。返回读数 dict（不含门禁）。"""
    S_pos, S_uv, S_tri = src["pos"], src["uv"], src["tri"]
    P_pos, P_uv, P_tri = prod["pos"], prod["uv"], prod["tri"]
    rep = {}

    # ---------------- M0 对应
    c = build_correspondence(S_pos, S_uv, P_pos, P_uv, digits=a.uv_digits, fit_min_y=a.fit_min_y,
                             uv_tol=a.uv_tol, weld_tol=TH["weld_tol_m"],
                             corr_gap_mm=TH["corr_gap_mm"])
    pp2s, ps2p, s, R, t = c["pp2s"], c["ps2p"], c["s"], c["R"], c["t"]
    m = pp2s >= 0
    rep["M0"] = dict(
        matched_verts=int(m.sum()), added_verts=int((~m).sum()),
        matched_ratio=round(float(m.mean()), 6), added_ratio=round(float((~m).mean()), 6),
        src_total=int(len(S_pos)), src_matched=int((ps2p >= 0).sum()),
        src_unmatched=int((ps2p < 0).sum()),
        uv_one_to_one_keys=c["uv_one_to_one"], uv_multi_keys=c["uv_multi_keys"],
        uv_key_digits=c["uv_key_digits"], uv_exact_key_pairs=c["uv_exact_key_pairs"],
        uv_tol_pairs=c["uv_tol_pairs"], uv_tol=c["uv_tol"],
        uv_amb_pairs=c["uv_amb_pairs"], uv_amb_tol=c["uv_amb_tol"],
        uv_amb_worst_gap=c["uv_amb_worst_gap"],
        uv_amb_examples=c["uv_amb_examples"],
        scale=round(s, 6), R=[[round(float(x), 6) for x in row] for row in R],
        amb_seam_dup=c["amb_seam_dup"], amb_true=c["amb_true"],
        amb_key_multi=c["amb_key_multi"], amb_space_resolved=c["amb_space_resolved"],
        unpaired=c["unpaired"], unpaired_frac=c["unpaired_frac"],
        corr_gap_mm=c["corr_gap_mm"], weld_tol_m=c["weld_tol_m"],
        src_weld_groups=c["src_weld_groups"], space_gap_mm_pct=c["space_gap_mm_pct"],
        t=[round(float(x), 6) for x in t],
        residual_mm=pct(c["residual"], scale=1000.0),
        fit_min_y=a.fit_min_y,
    )

    Sg = (s * (R @ np.asarray(S_pos, np.float64).T)).T + t      # 源配准到产物空间
    S_nrm = fg.vertex_normals(S_pos, S_tri)
    P_nrm = fg.vertex_normals(P_pos, P_tri)
    S_nrm_g = (R @ S_nrm.T).T

    # ---------------- M1 形状（双向点到三角面最近距离）
    Ssamp = fg.sample_surface(S_pos, S_tri)
    Ssamp_g = (s * (R @ Ssamp.T)).T + t
    Psamp = fg.sample_surface(P_pos, P_tri)
    d_s2p, cp_s2p, tri_s2p, nexp1 = fg.query_closest(Ssamp_g, P_pos, P_tri)
    d_p2s, cp_p2s, tri_p2s, nexp2 = fg.query_closest(Psamp, Sg, S_tri)
    cov = {}
    for th_mm in (0.5, 1.0, 2.0, 5.0):
        cov["%.1f" % th_mm] = dict(src2prod=round(float((d_s2p * 1000 <= th_mm).mean()), 4),
                                   prod2src=round(float((d_p2s * 1000 <= th_mm).mean()), 4))
    w1 = np.argsort(-d_s2p)[:10]
    w2 = np.argsort(-d_p2s)[:10]
    rep["M1"] = dict(
        samples=dict(src=int(len(Ssamp)), prod=int(len(Psamp))),
        d_src2prod=pct(d_s2p, scale=1000.0),
        d_prod2src=pct(d_p2s, scale=1000.0),
        hausdorff_mm=round(float(max(d_s2p.max(), d_p2s.max()) * 1000), 3),
        coverage=cov,
        window_expanded_points=dict(src2prod=nexp1, prod2src=nexp2),
        worst_src2prod=[dict(at=[round(float(x), 4) for x in Ssamp_g[i]],
                             region=cod.region_of(Ssamp_g[i]),
                             mm=round(float(d_s2p[i] * 1000), 3)) for i in w1],
        worst_prod2src=[dict(at=[round(float(x), 4) for x in Psamp[i]],
                             region=cod.region_of(Psamp[i]),
                             mm=round(float(d_p2s[i] * 1000), 3)) for i in w2],
        note="d_src2prod 大 = 源有的形状产物丢了；d_prod2src 大 = 产物长出了源没有的形状",
    )
    # 逐产物顶点 d_prod2src（热图用；也留给 A4 适配区扣除区内部分）
    dv_p2s, _cpv, _tv, _e = fg.query_closest(P_pos, Sg, S_tri)
    rep["M1"]["dist_prod_vert_mm"] = [round(float(x), 4) for x in (dv_p2s * 1000.0)]
    if not a.json_only:
        cod.raster_views(P_pos, P_tri, dv_p2s * 1000.0,
                         os.path.join(out_dir, "shape_heat.png"),
                         "d_prod2src (mm)  产物到源(配准后)面的精确距离")

    # ---------------- M2 法向偏差（按连通件分组：主壳 / 配件）
    # 薄壳附件（蝴蜾/棕边）两面法向相反，顶点级 p95 会被附件拉成 157°；所以判决只看主壳，
    # 另给「|dot| 对齐度」把「真翻面」与「朝向不同」分开。
    if m.sum() >= 3:
        # 位置双份顶点（UV 缝孪生）的法向**在同一 3D 点上是多值的**：两份各有自己的半边扇
        # （实测最大差 82.2°），而对应只认 UV、同位置孪生之间是任意配的 —— 这时逐顶点法向
        # 比较没有定义。这类顶点（源焊接组 > 1）单列 normal_ambiguous，不进 M2 的 p50/p95
        # （否则同件自比也会报 38.7°，把整条 normal_p95 门禁变成噪声）。
        gs_n, _rep_n = weld_representatives(S_pos, TH["weld_tol_m"])
        _g2v = defaultdict(list)
        for _i, _g in enumerate(gs_n.tolist()):
            _g2v[_g].append(_i)
        amb_n = np.zeros(len(S_pos), bool)
        for _g, _v in _g2v.items():
            if len(_v) < 2:
                continue
            amb_n[np.asarray(_v, np.int64)] = True      # 位置重合双份：法向多值，逐顶点不可比
        idx_m = np.where(m & ~amb_n[pp2s])[0]
        dot = (S_nrm_g[pp2s[idx_m]] * P_nrm[idx_m]).sum(1)
        ang = np.degrees(np.arccos(np.clip(dot, -1.0, 1.0)))
        align = np.degrees(np.arccos(np.clip(np.abs(dot), 0.0, 1.0)))
        proots = cod.components(len(P_pos), P_tri)
        grp = defaultdict(list)
        for k, i in enumerate(idx_m):
            grp[int(proots[i])].append(k)
        sizes = sorted(((len(v), r) for r, v in grp.items()), reverse=True)
        main_r = sizes[0][1] if sizes else None

        def _stat(ks):
            ks = np.asarray(ks, np.int64)
            if len(ks) < 3:
                return dict(n=int(len(ks)), p50=None, p95=None, max=None,
                            align_p95=None, flip_gt90=int((ang[ks] > 90).sum()))
            wo = ks[np.argsort(-ang[ks])[:5]]
            return dict(n=int(len(ks)),
                        p50=round(float(np.percentile(ang[ks], 50)), 3),
                        p95=round(float(np.percentile(ang[ks], 95)), 3),
                        max=round(float(ang[ks].max()), 3),
                        align_p50=round(float(np.percentile(align[ks], 50)), 3),
                        align_p95=round(float(np.percentile(align[ks], 95)), 3),
                        flip_gt90=int((ang[ks] > 90).sum()),
                        worst=[dict(at=[round(float(x), 4) for x in P_pos[idx_m[i]]],
                                    region=cod.region_of(P_pos[idx_m[i]]),
                                    deg=round(float(ang[i]), 3),
                                    align_deg=round(float(align[i]), 3)) for i in wo])

        main_ks = grp[main_r] if main_r is not None else []
        att = []
        for n_sz, r in sizes[1:]:
            st = _stat(grp[r])
            st["component"] = int(r)
            att.append(st)
        rep["M2"] = dict(
            matched=int(m.sum()), method="按产物连通件分组；判决只看主壳",
            normal_ambiguous=int((m & amb_n[pp2s]).sum()),
            main=_stat(main_ks), main_component=int(main_r) if main_r is not None else None,
            attachments=att, all=_stat(np.arange(len(ang))),
            p95=None,
            note="flip_gt90 = 源法向经 R 旋转后与产物法向夹角>90° 的顶点数；"
                 "align_p95 = acos(|dot|) 的 p95（转向无关，只看是否同轴）",
        )
        rep["M2"]["p95"] = rep["M2"]["main"]["p95"]
    else:
        rep["M2"] = None

    # ---------------- M3 度量畸变 / 纹素密度
    E_s = np.unique(np.sort(np.concatenate(
        [S_tri[:, [0, 1]], S_tri[:, [1, 2]], S_tri[:, [2, 0]]]), 1), axis=0)
    keep = (ps2p[E_s[:, 0]] >= 0) & (ps2p[E_s[:, 1]] >= 0)
    Es = E_s[keep]
    Ep = np.stack([ps2p[Es[:, 0]], ps2p[Es[:, 1]]], 1)
    dis = Ep[:, 0] != Ep[:, 1]
    Es, Ep = Es[dis], Ep[dis]
    l_s = cod.edge_len(S_pos, Es) * s
    l_p = cod.edge_len(P_pos, Ep)
    ok = (l_s > 1e-9) & (l_p > 1e-9)
    eratio = l_p[ok] / l_s[ok]
    Es_ok, Ep_ok = Es[ok], Ep[ok]
    # 逐源三角（三个顶点都配上且互不相同）
    mt = (ps2p[S_tri] >= 0).all(1)
    Tsel = np.where(mt)[0]
    Tsel = np.array([i for i in Tsel if len(set(ps2p[S_tri[i]].tolist())) == 3], np.int64)
    Ptri_c = ps2p[S_tri[Tsel]]
    as_s = fg.tri_areas(S_pos, S_tri[Tsel]) * s * s
    as_p = fg.tri_areas(P_pos, Ptri_c)
    a_ok = (as_s > 1e-14) & (as_p > 1e-14)
    aratio = as_p[a_ok] / as_s[a_ok]
    uv_s = fg.uv_areas(S_uv, S_tri[Tsel])[a_ok]
    uv_p = fg.uv_areas(P_uv, Ptri_c)[a_ok]
    uv_ok = (uv_s > 1e-14) & (uv_p > 1e-14)
    texel = np.full(len(aratio), np.nan)
    texel[uv_ok] = aratio[uv_ok] / (uv_p[uv_ok] / uv_s[uv_ok])
    tx_ok = np.isfinite(texel)
    texel_v = texel[tx_ok]
    hot_t = np.argsort(-texel_v)[:10]
    cen_t = P_pos[Ptri_c[a_ok][tx_ok]].mean(1)
    # C3：边长比越界 -> 源三角级掩码 -> 连续块面积（相邻三角共用一条源边）
    def _edge_patch(Es_ok_v, erat, Ptri_v, Sts_v):
        bad = set(map(tuple, np.sort(Es_ok_v[(erat > TH["stretch_hi"]) |
                                             (erat < TH["stretch_lo"])], 1).tolist()))
        tm = np.zeros(len(Sts_v), bool)
        for i, t in enumerate(np.asarray(Sts_v, np.int64)):
            tt = [int(x) for x in t]
            if (tuple(sorted((tt[0], tt[1]))) in bad or tuple(sorted((tt[1], tt[2]))) in bad
                    or tuple(sorted((tt[2], tt[0]))) in bad):
                tm[i] = True
        return patch_stats(P_pos, Ptri_v, tm)["max_area_cm2"]

    rep["M3"] = dict(
        edge=dict(count=int(ok.sum()),
                  ratio_p50=round(float(np.percentile(eratio, 50)), 4),
                  ratio_p95=round(float(np.percentile(eratio, 95)), 4),
                  ratio_max=round(float(eratio.max()), 4),
                  ratio_min=round(float(eratio.min()), 4),
                  over_hi=int((eratio > TH["stretch_hi"]).sum()),
                  under_lo=int((eratio < TH["stretch_lo"]).sum()),
                  ratio_p99=round(float(np.percentile(eratio, 99)), 4),
                  out_of_range_ratio=round(float(((eratio > TH["stretch_hi"]) |
                                                  (eratio < TH["stretch_lo"])).mean()), 4),
                  over_patch_cm2=_edge_patch(Es_ok, eratio, Ptri_c[a_ok], S_tri[Tsel[a_ok]])),
        area=dict(count=int(len(aratio)),
                  ratio_p50=round(float(np.percentile(aratio, 50)), 4),
                  ratio_p95=round(float(np.percentile(aratio, 95)), 4),
                  ratio_max=round(float(aratio.max()), 4),
                  ratio_min=round(float(aratio.min()), 4)),
        texel=dict(count=int(tx_ok.sum()),
                   ratio_p50=round(float(np.percentile(texel_v, 50)), 4),
                   ratio_p95=round(float(np.percentile(texel_v, 95)), 4),
                   ratio_max=round(float(texel_v.max()), 4),
                   over_hi=int((texel_v > TH["texel_hi"]).sum()),
                   over_hi_ratio=round(float((texel_v > TH["texel_hi"]).mean()), 4),
                   ratio_p99=round(float(np.percentile(texel_v, 99)), 4),
                   over_patch_cm2=patch_stats(P_pos, Ptri_c[a_ok][tx_ok],
                                              texel_v > TH["texel_hi"])["max_area_cm2"],
                   hotspots=[dict(at=[round(float(x), 4) for x in cen_t[i]],
                                  region=cod.region_of(cen_t[i]),
                                  texel=round(float(texel_v[i]), 4),
                                  area_ratio=round(float(aratio[tx_ok][i]), 4),
                                  uv_area_ratio=round(float((uv_p / np.maximum(uv_s, 1e-12))[tx_ok][i]), 4))
                             for i in hot_t]),
        note="纹素密度比 = 面积比 / UV 面积比；UV 不变而几何被拉大 → 比值 >1 = 贴图被拉伸")

    # ---------------- M4 边界与裂缝
    _mb = m4_boundary(S_tri, P_pos, P_tri, pp2s)
    S_be = cod.boundary_edges(S_tri)
    P_be = cod.boundary_edges(P_tri)
    is_design = _mb["is_design"]
    new_be = _mb["new_be"]
    # B：新增边界拆分（unpaired = 配对失败；prod_only = 真·产物独有开口）
    _unp = _mb["is_unpaired"]
    _po = _mb["is_prod_only"]
    src_bv = set(int(v) for v in S_be.reshape(-1))
    chains = fg.edge_chains(new_be)
    crack = []
    for ch in chains:
        pts = P_pos[np.asarray(ch, np.int64)]
        seg = np.linalg.norm(np.diff(pts, axis=0), axis=1) if len(pts) > 1 else np.zeros(1)
        cen = pts.mean(0)
        crack.append(dict(edges=int(max(len(ch) - 1, 1)), length_mm=round(float(seg.sum() * 1000), 3),
                          centroid=[round(float(x), 4) for x in cen],
                          region=cod.region_of(cen),
                          bbox=[[round(float(x), 4) for x in pts.min(0)],
                                [round(float(x), 4) for x in pts.max(0)]]))
    crack.sort(key=lambda d: -d["length_mm"])
    # split：位置重合却分属不同连通件
    from scipy.spatial import cKDTree
    roots = cod.components(len(P_pos), P_tri)
    pairs_split = cKDTree(P_pos).query_pairs(r=1e-6, output_type="ndarray")
    n_split = n_same_src = 0
    split_added = 0
    for u, v in pairs_split:
        if roots[int(u)] == roots[int(v)]:
            continue
        n_split += 1
        su, sv = pp2s[int(u)], pp2s[int(v)]
        if su < 0 or sv < 0:
            split_added += 1
        elif np.linalg.norm(S_pos[su] - S_pos[sv]) < 1e-6:
            n_same_src += 1
    rep["M4"] = dict(
        src_boundary_edges=int(len(S_be)),
        src_boundary_length_mm=round(float(cod.edge_len(S_pos, S_be).sum() * s * 1000), 3),
        prod_boundary_edges=int(len(P_be)),
        prod_boundary_length_mm=round(float(cod.edge_len(P_pos, P_be).sum() * 1000), 3),
        source_design_edges=int(is_design.sum()),
        source_design_length_mm=round(float(cod.edge_len(P_pos, P_be[is_design]).sum() * 1000)
                                      if is_design.any() else 0.0, 3),
        new_boundary_edges=int(len(new_be)),
        new_boundary_length_mm=round(float(cod.edge_len(P_pos, new_be).sum() * 1000)
                                     if len(new_be) else 0.0, 3),
        # B：语义拆分（INFO 级读数，不改 new_boundary_* 的数值与判级）
        new_boundary_prod_only_edges=int(_po.sum()),
        new_boundary_prod_only_mm=round(float(cod.edge_len(P_pos, P_be[_po]).sum() * 1000)
                                        if _po.any() else 0.0, 3),
        new_boundary_unpaired_edges=int(_unp.sum()),
        new_boundary_unpaired_mm=round(float(cod.edge_len(P_pos, P_be[_unp]).sum() * 1000)
                                       if _unp.any() else 0.0, 3),
        cracks=crack,
        split=dict(collocated_pairs=int(n_split), src_same_point=int(n_same_src),
                   has_added_vertex=int(split_added)),
        seam_tear=m4_seam_tear(S_pos, P_pos, pp2s, S_tri=S_tri),
    )
    if not a.json_only:
        bval = np.full(len(P_pos), 0.0)
        for u, v in P_be[is_design]:
            bval[[int(u), int(v)]] = 0.5
        for u, v in new_be:
            bval[[int(u), int(v)]] = 1.0
        cod.raster_views(P_pos, P_tri, bval, os.path.join(out_dir, "crack_heat.png"),
                         "0=无边界  0.5=源设计开口(灰绿)  1=新增边界(红)")

    # ---------------- M9 自交 / 翻面
    T_eps = 1e-5
    si_p = self_intersections(P_pos, P_tri, tol=T_eps)
    si_s = self_intersections(S_pos, S_tri, tol=T_eps)
    # 产物三角 → 源三角（三顶点都配上且互不相同）
    mt_t = (ps2p[S_tri] >= 0).all(1)
    tri_map = np.full(len(P_tri), -1, np.int64)
    Tsel0 = np.where(mt_t)[0]
    Tsel0 = np.array([i for i in Tsel0 if len(set(ps2p[S_tri[i]].tolist())) == 3], np.int64)
    if len(Tsel0):
        # 反向：产物三角 → 源三角
        pkey = defaultdict(list)
        for i in Tsel0:
            pkey[tuple(sorted(ps2p[S_tri[i]].tolist()))].append(int(i))
        for t in range(len(P_tri)):
            k = tuple(sorted(P_tri[t].tolist()))
            for i in pkey.get(k, []):
                tri_map[t] = int(i)
                break
    src_pair_set = set(map(tuple, np.sort(si_s, 1).tolist()))
    # R2：件间设计性交叉（吐带跳衣身、蝴蝶结跳袜筒）不是缺陷，必须单列 inter 一栅。
    # 判据：自己连的三角 = intra；不同连通件 = inter，且要报是哪两件。
    comp = cod.components(len(P_pos), P_tri)
    new_pr, iers = [], 0
    for u, v in si_p.tolist():
        su, sv = int(tri_map[u]), int(tri_map[v])
        if su >= 0 and sv >= 0 and tuple(sorted((su, sv))) in src_pair_set:
            iers += 1
            continue
        new_pr.append((u, v))
    # 源侧同口径分栅，供 inter / intra 各自的基线
    si_s_intra = si_s_intra_only = None
    if len(si_s):
        sc = cod.components(len(S_pos), S_tri)
        # si_s 存的是三角下标对，要比“两个三角所属连通件”就得先过一层 S_tri（修 R3：
        # 旧写法 sc[si_s[:,0]] 把三角下标当顶点下标用，源自身有自交时直接 IndexError）
        intra_s = sc[S_tri[si_s[:, 0]]] == sc[S_tri[si_s[:, 1]]]
        si_s_intra_only = int(intra_s.sum())
    intra_pr = [(u, v) for u, v in new_pr if comp[P_tri[u, 0]] == comp[P_tri[v, 0]]]
    inter_pr = [(u, v) for u, v in new_pr if comp[P_tri[u, 0]] != comp[P_tri[v, 0]]]
    inter_comps = defaultdict(int)
    for u, v in inter_pr:
        a_, b_ = int(comp[P_tri[u, 0]]), int(comp[P_tri[v, 0]])
        inter_comps[tuple(sorted((a_, b_)))] += 1

    def _ybin(cens):
        b = defaultdict(int)
        for c in np.asarray(cens, np.float64).reshape(-1, 3):
            b["%.2f-%.2f" % (np.floor(c[1] / 0.02) * 0.02, np.floor(c[1] / 0.02) * 0.02 + 0.02)] += 1
        return dict(sorted(b.items()))

    pc_p = P_pos[P_tri].mean(1)
    pc_s = S_pos[S_tri].mean(1)
    pair_list = []
    if new_pr:
        na = np.array([pc_p[u] for u, _v in new_pr])
        pair_list = [dict(tris=[int(u), int(v)],
                          centroid=[round(float(x), 4) for x in (pc_p[u] + pc_p[v]) / 2.0],
                          region=cod.region_of((pc_p[u] + pc_p[v]) / 2.0),
                          src_tris=[int(tri_map[u]), int(tri_map[v])]) for u, v in new_pr[:200]]
        pair_list.sort(key=lambda d: (d["centroid"][1], d["region"]))
    # 三角级翻面：必须用**产物三角自己的绕向**（用源绕向重建产物三角会把“顶点存储顺序不同”
    # 全部误判成翻面——实测会报 98.9%）。
    # 三角对应（R1 P01/P04 + sock 真产物三轮查出）：
    #   a) 只按「循环序（绕向保持）」配 → sock 真产物只有 103/1972 配上（存储绕向普遍不同），
    #      覆盖率 5%，翻面比例被小样本放大；
    #   b) 只按「顶点集」配 + 两三角法向点乘 → 源件里同顶点集、**反序存储**的双份三角
    #      照样会把几何相同的面报成翻面（P01 相似变换报 54 个）。
    # 终版三项并存：
    #   1) 候选 = 顶点集相同的源三角（能用上 83%+ 的三角）；
    #   2) 候选内取 **dot 最大**（源件里同面反序存储不算翻面）；
    #   3) 候选间 dot **跨零**（源件本身正反两面贴在同一顶点集上，双面重合）→ 不可判，
    #      单列 `ambiguous_pairs` 并跳过（不猜）。
    #   4) 全局多数票归一：整件反向存储不是缺陷；只把与多数相反且 |dot|>0.5 的算翻面。
    sby = defaultdict(list)
    for _i in range(len(S_tri)):
        sby[tuple(sorted(int(x) for x in S_tri[_i]))].append(_i)
    nA_all = (R @ fg.tri_normals(S_pos, S_tri).T).T
    nB_all = fg.tri_normals(P_pos, P_tri)
    TF, TF_untrusted, TF_amb, TF_revstore = [], 0, 0, 0
    cyc_of = {}
    for _i in range(len(S_tri)):
        t3 = [int(x) for x in S_tri[_i]]
        j = t3.index(min(t3))
        cyc_of[_i] = tuple(t3[j:] + t3[:j])
    dots = []
    for t in range(len(P_tri)):
        s3 = [int(pp2s[v]) for v in P_tri[t]]
        if min(s3) < 0:
            TF_untrusted += 1
            continue
        cand = sby.get(tuple(sorted(s3)))
        if not cand:
            TF_untrusted += 1
            continue
        ds = [float(nA_all[_i] @ nB_all[t]) for _i in cand]
        if len(ds) > 1 and min(ds) < 0.0 < max(ds):
            TF_amb += 1               # 源件正反两面共用同一顶点集：判不了
            continue
        k = int(np.argmax(ds))
        best = int(cand[k])
        # 重合双面（R1 P01 查出）：UV 有重复键时 292/297/309 这类“同一位置的双份顶点”会把
        # 三角映到它**背面那份**（法向恰好 −1、质心只差 0.2 mm）。那不是翻面，是双面重合片。
        # 判据：对应三角的配准质心距 < 本三角自己的 20 % 边长（且 <2 mm）→ 算双面，不定罪。
        _el = float(np.linalg.norm(P_pos[P_tri[t][0]] - P_pos[P_tri[t][1]]) +
                    np.linalg.norm(P_pos[P_tri[t][1]] - P_pos[P_tri[t][2]]) +
                    np.linalg.norm(P_pos[P_tri[t][2]] - P_pos[P_tri[t][0]])) / 3.0
        _dd = float(np.linalg.norm(Sg[S_tri[best]].mean(0) - P_pos[P_tri[t]].mean(0)))
        if ds[k] < 0.0 and _dd < min(2.0e-3, 0.2 * max(_el, 1e-6)):
            TF_amb += 1
            continue
        p3 = [int(x) for x in s3]
        j = p3.index(min(p3))
        if cyc_of[best] != tuple(p3[j:] + p3[:j]):
            TF_revstore += 1
        TF.append((t, best))
        dots.append(ds[k])
    if TF:
        p_ids = np.array([t for t, _s in TF], np.int64)
        d2 = np.array(dots, np.float64)
        dom = 1.0 if float((d2 > 0).mean()) >= 0.5 else -1.0
        fl = (d2 * dom < 0.0) & (np.abs(d2) > 0.5)
        Tflip_legacy = int(fl.sum())
        flip_cens = P_pos[P_tri[p_ids[fl]]].mean(1) if fl.any() else np.zeros((0, 3))
        flip_ratio_legacy = float(fl.mean())
        flip_dom = bool(dom < 0)
    else:
        Tflip_legacy, flip_ratio_legacy, flip_dom = 0, 0.0, None
        flip_cens = np.zeros((0, 3))
    # A3：改用唯一口径 flip_metric（严格 1:1 三点对应，不做候选取最对齐）。旧算式另存为 legacy。
    fm = flip_metric(Sg, S_uv, S_tri, P_pos, P_uv, P_tri,
                     uv_digits=a.uv_digits, dot_min=0.5, vmap=ps2p)
    fm["src_baseline"] = flip_metric_self(Sg, S_uv, S_tri, uv_digits=a.uv_digits)
    Tflip = fm["flip_tris"]
    flip_ratio = fm["flip_ratio"]
    flip_cens = P_pos[P_tri[fm["idx"]]].mean(1) if fm["flips"] else np.zeros((0, 3))
    fm["flip_ybin"] = _ybin(flip_cens)
    rep["M9"] = dict(
        tol_m=T_eps,
        selfint=dict(prod_pairs=int(len(si_p)), src_pairs=int(len(si_s)),
                     new_pairs=int(len(new_pr)), inherited_pairs=int(iers),
                     prod_pairs_ybin=_ybin(pc_p[si_p] if len(si_p) else []),
                     src_pairs_ybin=_ybin(pc_s[si_s] if len(si_s) else []),
                     new_pairs_ybin=_ybin([(pc_p[u] + pc_p[v]) / 2.0 for u, v in new_pr]),
                     new_pair_list=pair_list[:60],
                     intra_component=dict(new_pairs=int(len(intra_pr)),
                                          src_baseline=si_s_intra_only,
                                          ybin=_ybin([(pc_p[u] + pc_p[v]) / 2.0 for u, v in intra_pr])),
                     inter_component=dict(
                         new_pairs=int(len(inter_pr)),
                         by_pair=[dict(components=[int(a_), int(b_)], pairs=int(n))
                                  for (a_, b_), n in sorted(inter_comps.items(),
                                                           key=lambda kv: -kv[1])[:12]],
                         ybin=_ybin([(pc_p[u] + pc_p[v]) / 2.0 for u, v in inter_pr]))),
        flips=dict(matched_tris=fm["matched_tris"], flip_tris=Tflip,
                   flip_ratio=round(float(flip_ratio), 6), src_baseline=int(fm["src_baseline"]),
                   grazing=int(fm["grazing"]), degenerate=int(fm["degenerate"]),
                   unmatched_keys=int(fm["unmatched"]),
                   coincident=int(fm.get("coincident", 0)),
                   ambiguous_verts=int(fm.get("ambiguous_verts", 0)),
                   winding_dom=int(fm.get("winding_dom", 1)),
                   src_tris=int(fm.get("src_tris", 0)),
                   flip_coverage=float(fm.get("flip_coverage", 0.0)),
                   flip_unjudged=fm.get("flip_unjudged"),
                   criterion=fm["criterion"], flip_ybin=fm["flip_ybin"],
                   legacy_argmax=dict(matched_tris=int(len(TF)), flip_tris=Tflip_legacy,
                                      flip_ratio=round(flip_ratio_legacy, 4),
                                      note="旧口径：UV 键候选里取最对齐那个，会把真翻面配给邻居")),
                   # 注：flip_ybin 已在上面作为 fm["flip_ybin"] 写入（新口径）
        note="自交 = 三角-三角严格穿越（非共享顶点/边的对，容差 1e-5 m）；"
             "new_pairs = 产物有、而对应源三角对在源上不自交的对；"
             "intra_component = 同一连通件内部（缺陷栅，>0 = HARD）；"
             "inter_component = 不同件之间（设计性交叉栅，只在源无且分量列绝时定罪）；"
             "flip = 源三角法向经 R 旋转后与产物对应三角法向点乘<0（三角级，非顶点级）",
    )

    # ---------------- M5 贴图
    rep["M5"] = None
    if src.get("tex") is not None and prod.get("tex") is not None:
        src_img = np.asarray(src["tex"], np.float64)
        prod_img = np.asarray(prod["tex"], np.float64)
        tri_uv = P_uv[P_tri].mean(1)
        a_s = cod.sample_bilinear(src_img, tri_uv)
        a_p = cod.sample_bilinear(prod_img, tri_uv)
        diff = np.abs(a_s - a_p).mean(1)
        bad = diff > TH["tex_p95"]
        rep["M5"] = dict(
            src_tex_size=[int(src_img.shape[1]), int(src_img.shape[0])],
            prod_tex_size=[int(prod_img.shape[1]), int(prod_img.shape[0])],
            a_diff=dict(p50=round(float(np.percentile(diff, 50)), 3),
                        p95=round(float(np.percentile(diff, 95)), 3),
                        max=round(float(diff.max()), 3),
                        bad_tris=int(bad.sum()), bad_ratio=round(float(bad.mean()), 4),
                        tol=TH["tex_p95"]),
            a_hotspots=[dict(uv=[round(float(x), 5) for x in tri_uv[i]],
                             region=cod.region_of(P_pos[P_tri[i]].mean(0)),
                             diff=round(float(diff[i]), 3))
                        for i in np.argsort(-diff)[:10]],
        )
        # (b) 产物图集重投影回源 UV 画布（判决 = snap 后；raw 仅对照）
        canvas, canvas_s, cmask, smask, n_done, n_skip = _raster_reproj(
            src_img, prod_img, S_uv, S_tri, P_uv, ps2p, tol=TH["tex_p95"], snap=True)
        _c2, _c2s, cm2, _sm2, _d2, _s2 = _raster_reproj(
            src_img, prod_img, S_uv, S_tri, P_uv, ps2p, tol=TH["tex_p95"], snap=False)
        Hs, Ws = src_img.shape[:2]
        dd = np.abs(canvas - canvas_s).mean(2)
        badp = (dd > TH["tex_p95"]) & cmask
        cov = cmask & (smask > 0)
        dd_raw = np.abs(_c2 - _c2s).mean(2)
        bad_raw = (dd_raw > TH["tex_p95"]) & cm2
        cov_raw = cm2 & (smask > 0)
        rep["M5"]["b_reproj"] = dict(
            tris_done=int(n_done), tris_skipped=int(n_skip),
            covered_pixels=int(cmask.sum()),
            bad_pixels=int(badp.sum()),
            bad_pixel_ratio=round(float(badp.sum() / max(int(cov.sum()), 1)), 4),
            mean_abs_diff=round(float(dd[cmask].mean()) if cmask.any() else 0.0, 3),
            snap_uv=True,
            raw_bad_pixel_ratio=round(float(bad_raw.sum() / max(int(cov_raw.sum()), 1)), 4),
            raw_mean_abs_diff=round(float(dd_raw[cm2].mean()) if cm2.any() else 0.0, 3),
            note="snap_uv=True：已配对的源三角用自身 UV 采样产物图集（排除产物 UV 量化噪声）；"
                 "raw_* = 用产物自身 UV 的原口径读数",
            regions=[],
        )
        import cv2
        ncc, lab, stats, _cent = cv2.connectedComponentsWithStats(badp.astype(np.uint8), 8)
        blocks = []
        for i in range(1, ncc):
            x, y, w2, h2, area = stats[i]
            if area < 4:
                continue
            msk = lab == i
            blocks.append(dict(bbox=[int(x), int(y), int(w2), int(h2)], area_px=int(area),
                               mean_diff=round(float(dd[msk].mean()), 3)))
        blocks.sort(key=lambda d: -d["area_px"])
        rep["M5"]["b_reproj"]["regions"] = blocks[:10]
        # (c) UV 覆盖（缺失贴图区）
        uv_src_fill = int((smask > 0).sum())
        rep["M5"]["c_uv_coverage"] = dict(
            src_uv_fill_px=uv_src_fill, covered_px=int(cov.sum()),
            missing_ratio=round(1.0 - float(cov.sum()) / max(uv_src_fill, 1), 4),
            prod_uv_area_ratio=round(float(fg.uv_areas(P_uv, P_tri).sum() /
                                           max(fg.uv_areas(S_uv, S_tri).sum(), 1e-12)), 4),
        )
        if not a.json_only:
            Image.fromarray(np.clip(canvas, 0, 255).astype(np.uint8)).save(
                os.path.join(out_dir, "tex_reproj.png"))
            viz = (canvas_s * 0.25).astype(np.uint8)
            ramp = np.clip(dd / max(TH["tex_p95"] * 4.0, 1e-6), 0, 1)
            viz[..., 0] = np.clip(viz[..., 0].astype(np.float64) + ramp * 255, 0, 255).astype(np.uint8)
            viz[badp] = [255, 0, 0]
            Image.fromarray(viz).save(os.path.join(out_dir, "tex_reproj_diff.png"))
            cod.raster_views(P_pos, P_tri, cod.to_vertex(P_pos, P_tri, diff),
                             os.path.join(out_dir, "texdiff_heat.png"),
                             "texture diff (0..255), tol=%.1f" % TH["tex_p95"])

    # ---------------- M6 覆盖（脚底 / 趾端）
    rep["M6"] = None
    if os.path.exists(a.body):
        bd = np.load(a.body, allow_pickle=True)
        B_pos = np.asarray(bd["positions"], np.float64)
        ymin = float(B_pos[:, 1].min())
        band = ymin + 0.030
        tri_y = P_pos[P_tri][:, :, 1]
        fn = fg.tri_normals(P_pos, P_tri)
        area_t = fg.tri_areas(P_pos, P_tri)
        sole = (tri_y < band).all(1)
        down = sole & (fn[:, 1] < -0.5)
        zmax = float(P_pos[:, 2].max())
        toe = ((tri_y < band + 0.02).all(1)) & ((P_pos[P_tri][:, :, 2] > zmax - 0.03).all(1))
        sd_all = None
        cons6 = None
        if "normals" in bd.files:
            B_tri6 = np.asarray(bd["triangles"], np.int64)
            sd_all = body_sd(P_pos, B_pos, B_tri6)
            cons6 = sd_consensus(P_pos, B_pos, np.asarray(bd["normals"], np.float64), B_tri6)
        cov6 = dict(body_sole_y=round(ymin, 4), band_y_below=round(band, 4),
                    prod_band_faces=int(sole.sum()),
                    prod_band_area_cm2=round(float(area_t[sole].sum() * 1e4), 3),
                    prod_downward_faces=int(down.sum()),
                    prod_downward_area_cm2=round(float(area_t[down].sum() * 1e4), 3),
                    prod_min_y=round(float(P_pos[:, 1].min()), 4),
                    src_min_y_registered=round(float(Sg[:, 1].min()), 4),
                    prod_toe_faces=int(toe.sum()),
                    prod_toe_area_cm2=round(float(area_t[toe].sum() * 1e4), 3),
                    sink_depth_mm=round(float(max(0.0, -sd_all.min() * 1000)) if sd_all is not None else 0.0, 3))
        if cons6 is not None:
            sd_ok = cons6["sd"][~cons6["disputed"]]
            cov6.update(
                sink_depth_mm=round(float(max(0.0, -np.nanmin(sd_ok) * 1000)) if sd_ok.size else 0.0, 3),
                sink_depth_parity_mm=cov6["sink_depth_mm"],
                sink_normal_hint_mm=round(float(max(0.0, -cons6["sd_normal"].min() * 1000)), 3),
                sink_disputed=disputed_report(P_pos, cons6["disputed"]))
            # C3：p95 / max / 连续块面积三条一起看（p95=0 但 max 深 = 稀疏局部陷体）
            dep = np.maximum(0.0, -np.nan_to_num(sd_ok, nan=1.0) * 1000.0)
            cov6["sink_p95_mm"] = round(float(np.percentile(dep, 95)) if dep.size else 0.0, 3)
            cov6["sink_above_half_mm"] = int((dep > 0.5).sum())
            cov6["sink_above_half_ratio"] = round(float((dep > 0.5).mean()) if dep.size else 0.0, 5)
            vmask = np.zeros(len(P_pos), bool)
            vmask[np.flatnonzero(~cons6["disputed"] & (np.nan_to_num(cons6["sd"], nan=1.0) < 0.0))] = True
            tmask = vmask[P_tri].any(1)
            cov6["sink_patch"] = patch_stats(P_pos, P_tri, tmask)
            cov6["sink_patch_cm2"] = cov6["sink_patch"]["max_area_cm2"]
        # 源脚部开口环（边界链里 y 最低的那条）投影到水平面，被产物朝下面覆盖的比例
        sch = fg.edge_chains(S_be)
        if sch:
            sch_sorted = sorted(sch, key=lambda ch: float(np.mean(Sg[np.asarray(ch, np.int64), 1])))
            loop = sch_sorted[0]
            loop_pts = Sg[np.asarray(loop, np.int64)]
            if float(loop_pts[:, 1].mean()) < ymin + 0.10:      # 只对“脚部”开口环有意义
                poly_loop = [loop_pts[:, [0, 2]]]
                dn_idx = np.where(fn[:, 1] < -0.5)[0]
                polys_dn = [np.asarray(P_pos)[P_tri[i]][:, [0, 2]] for i in dn_idx]
                ov = fg.poly_overlap(poly_loop, polys_dn, res=2.0e-4)
                cov6["src_foot_loop"] = dict(n_verts=int(len(loop)),
                                            mean_y=round(float(loop_pts[:, 1].mean()), 4),
                                            area_cm2=ov["area_a_cm2"],
                                            covered_by_downward_cm2=ov["inter_cm2"],
                                            cover_ratio=ov["cover_ratio"])
            else:
                cov6["src_foot_loop"] = dict(n_verts=int(len(loop)),
                                            mean_y=round(float(loop_pts[:, 1].mean()), 4),
                                            note="最低开口环不在脚部（y 远高于脚底带），本件不适用",
                                            area_cm2=None, cover_ratio=None)
        rep["M6"] = cov6

    # ---------------- M7 配件（逐连通件）
    rep["M7"] = None
    if os.path.exists(a.body):
        bd = np.load(a.body, allow_pickle=True)
        B_pos = np.asarray(bd["positions"], np.float64)
        sd = body_sd(P_pos, B_pos, np.asarray(bd["triangles"], np.int64))
        roots = cod.components(len(P_pos), P_tri)
        S_roots = cod.components(len(S_pos), S_tri)
        comps = []
        for r in np.unique(roots):
            vids = np.where(roots == r)[0]
            if len(vids) < 4:
                continue
            sv = [int(pp2s[i]) for i in vids if pp2s[i] >= 0]
            off = None
            if len(sv) >= 3:
                sroot = np.bincount(S_roots[np.asarray(sv)]).argmax()
                svids = np.where(S_roots == sroot)[0]
                off = round(float(np.linalg.norm(P_pos[vids].mean(0) -
                                                 Sg[svids].mean(0)) * 1000), 3)
            comps.append(dict(verts=int(len(vids)),
                              tris=int((np.isin(P_tri, vids).all(1)).sum()),
                              min_sd_mm=round(float(sd[vids].min() * 1000), 3),
                              centroid=[round(float(x), 4) for x in P_pos[vids].mean(0)],
                              region=cod.region_of(P_pos[vids].mean(0)),
                              src_centroid_offset_mm=off,
                              added=len(sv) < 3))
        comps.sort(key=lambda d: d["min_sd_mm"])
        rep["M7"] = dict(components=len(comps),
                         below_zero=sum(1 for d in comps if d["min_sd_mm"] < 0),
                         verts_below_zero=int((sd < 0).sum()),
                         min_sd_mm=round(float(sd.min() * 1000), 3),
                         items=comps)
        if not a.json_only:
            cod.raster_views(P_pos, P_tri, np.clip(sd * 1000.0, -3.0, 3.0),
                             os.path.join(out_dir, "sink_heat.png"),
                             "sd to body (mm), <0 = inside")

    # ---------------- M11 设计特征保源（R5）
    try:
        rep["M11"] = m11_design(rep, src, prod, S_pos, S_uv, S_tri, Sg,
                                P_pos, P_uv, P_tri, s, pp2s)
    except Exception as exc:                      # 不拖死主流程；如实报（带落点行号）
        import traceback
        tb = traceback.extract_tb(exc.__traceback__)
        where = "%s:%d %s" % (os.path.basename(tb[-1].filename), tb[-1].lineno, tb[-1].line)
        rep["M11"] = dict(error="%s: %s" % (type(exc).__name__, exc), at=where,
                          trace=["%s:%d" % (os.path.basename(f.filename), f.lineno) for f in tb[-4:]])

    # ---------------- M8 视觉
    rep["M8"] = None
    if do_visual and not a.json_only:
        src_g = dict(V=Sg, T=S_tri, uv=S_uv, nrm=S_nrm_g)
        prod_g = dict(V=P_pos, T=P_tri, uv=P_uv, tex=prod.get("tex"), nrm=P_nrm)
        rep["M8"] = render_visual_sets(src, src_g, prod_g, a, out_dir)
    # D1：M10 的源相对 float 需要源件几何；不进 JSON（数组），main() 取走后弹出
    rep["_corr"] = dict(S_pos=Sg, S_tri=S_tri, vmap=ps2p, vmap_p2s=pp2s)
    return rep

# ---------------------------------------------------------------- 报告
def write_report(rep, gate, out):
    L = []
    L.append("# 产物 vs 源模型 精确差异验收 —— %s\n" % rep["name"])
    L.append("基准 = 源件（配准后）+ 素体；测量对象 = 产物包回读。所有数字取自 `fidelity.json`。\n")
    L.append("- 源：%d 顶点 / %d 三角；产物：%d 顶点 / %d 三角"
             % (rep["src"]["verts"], rep["src"]["tris"], rep["prod"]["verts"], rep["prod"]["tris"]))
    L.append("- 相机视角：%s；solo_* = 不渲素体的源/产物对照（形状基准），asm_* = 装配态\n"
             % rep["inputs"]["views"])
    _quv = (rep.get("inputs") or {}).get("prod_uv_quant", "none") or "none"
    L.append("- 产物 UV 精度口径：**%s**%s"
             % (_quv, "（float16 往返：与部署包回读同口径）" if _quv == "half"
                else "（原样，未做量化；与历史读数同口径）"))
    _bp = rep.get("base") or {}
    if _bp:
        _fs = _bp.get("fit") or {}
        _ss = float(_bp.get("s_to_bind") or 1.0)
        L.append("### 基线出处（provenance）")
        L.append("")
        L.append("| 项 | 值 |")
        L.append("|---|---|")
        L.append("| 基线文件 | `%s` |" % _bp.get("path"))
        L.append("| 是否运行时基线 | **%s** |" % ("是（默认滑条 BakeMesh）"
                                                if _bp.get("is_runtime") else "否（绑定姿势参考）"))
        if _bp.get("fallback"):
            L.append("| 基线降级 | **是（非权威）**：%s |" % _bp.get("fallback_note"))
        L.append("| 读数空间 | %s（%s） |" % (_bp.get("space"),
                                          "基线映回绑定姿势空间，阈值不动"
                                          if _bp.get("is_runtime") else "基线原样使用"))
        L.append("| 基线→绑定姿势 相似 s | %.8f |" % _ss)
        if _fs:
            L.append("| 逐轴缩放（x/y/z） | %s（轴间差 %.2f%%） |"
                     % (_fs["axis_scale"], _fs["axis_spread"] * 100))
            L.append("| 相似拟合残差 | mean %.4f / p95 %.4f / max %.4f mm |"
                     % (_fs["resid_mm"]["mean"], _fs["resid_mm"]["p95"],
                        _fs["resid_mm"]["max"]))
            L.append("| 是否纯均匀缩放 | %s |"
                     % ("是" if _bp.get("fits_pure_uniform") else
                        "**否**（含体型滑条形态差，按几何如实保留）"))
        L.append("| 实际参与测距的素体 | `%s` |" % _bp.get("resolved"))
        L.append("")
        _k = (1.0 / _ss) if _ss else 1.0
        L.append("**标度换算（F4 裁定）**：本表 mm 类读数 × %.6f = 运行时（玩家看到）的值；"
                 "cm² 类 × %.6f；比值 / 角度 / 计数类 **不换算**（均匀缩放不变）。"
                 "所以阈值继续定义在**绑定姿势标度**上（不必重标定），"
                 "运行时等价阈值 = 本表阈值 × %.6f（mm）/ × %.6f（cm²）。"
                 % (_k, _k * _k, _k, _k * _k))

    L.append("## 门禁总判决：**%s**\n" % gate["total"])
    _prov = dict(rep.get("threshold_sources") or {})
    _prov.update({k: v for k, v in TH_SRC.items() if k not in _prov})
    L.append("### C4 阈值语义（TOL = 容差，判决用｜MCD = 仪器灵敏度，**仅注记**不信判）")
    L.append("")
    L.append("读数 < mcd 时该量**无分辨力**（不可据此判 PASS）；mcd 小不等于「允许这么小」——"
             "旧口径把门禁线写成 mcd×2（shape_p95_mm 0.040 mm / new_boundary_mm 27.046 mm），"
             "把「看得见」当成了「可以容忍」，本轮已拆开。")
    L.append("")
    L.append("| 项 | 类 | TOL（REVIEW） | HARD | 容差出处 | 可检下限 mcd（仅注记） |")
    L.append("|---|---|---|---|---|---|")
    _eff = dict(rep.get("thresholds") or TH)
    for _k in sorted(_eff):
        _thr = _eff[_k]
        _hard = (round(float(_thr) * 2.0, 6) if isinstance(_thr, (int, float)) else "—")
        _m = TH_MCD.get(_k) or {}
        _mcd = ("%s %s%s" % (_m["mcd"], _m["unit"],
                             "（**censored：测试档位下限已检出，非灵敏度极限**）"
                             if _m.get("censored") else "")) if _m else "—"
        L.append("| %s | %s | %s | %s | %s | %s |"
                 % (_k, TH_CLASS.get(_k, "—"), _thr, _hard, _prov.get(_k, ""), _mcd))
    L.append("")
    _st = rep.get("shape_tol") or shape_tol(group_of(rep.get("name")))
    L.append("形状类换算式：%s｜组 %s｜size %d px｜逐机位 mm/px：%s"
             % (_st["formula"], _st["group"], _st["size"],
                "、".join("%s %.4f" % (k, v) for k, v in _st["mm_per_px"].items())))
    L.append("")
    _tm = (((rep.get("tear") or {}).get("gate") or {}).get("mcd_note") or {})
    if _tm:
        L.append("破裂四层 / 折痕链的 TOL 与 mcd（长度/计数类 TOL=0，mcd 仅注记）："
                 "%s" % json.dumps({k: dict(mcd=v["mcd"], unit=v["unit"],
                                          censored=v["censored"]) for k, v in _tm.items()},
                                    ensure_ascii=False))
        L.append("")
    L.append("### 门禁契约（GATE_CONTRACT：判决线 + 判定口径 + 依据）")
    L.append("")
    L.append("| 项 | 线 | 判定口径 | 依据 |")
    L.append("|---|---|---|---|")
    for ct in gate_contract():
        L.append("| `%s` | %s | %s | %s |" % (ct["key"], ct["line"], ct["exempt"], ct["doc"]))
    L.append("")
    # ---- E2：判决权（读数判了 HARD，也未必等于交付不过；只有 VERIFIED 的类能定）
    _au = AUTHORITY
    _ct, _me, _vd = _au["contract"], _au["measured"], _au["verdict"]
    L.append("### 判决权（authority.json；E2 并入 —— 读数 ≠ 交付结论）")
    L.append("")
    L.append("| 类 | 契约线 | 实测 | 判决 |")
    L.append("|---|---|---|---|")
    L.append("| 素体剪影 IoU | ≥%.2f | **%.4f–%.4f** | **%s** |"
             % (_ct["iou_body_verified"], _me["iou_body_min"], _me["iou_body_max"],
                _vd["silhouette_body"]))
    L.append("| 整衣剪影 IoU（套定标：默认 / 自定义） | ≥%.2f | %.4f / %.4f | **%s** |"
             % (_ct["iou_cloth_verified"], _me["iou_cloth_default"],
                _me["iou_cloth_custom"], _vd["silhouette_cloth"]))
    L.append("| 整衣剪影 IoU（不 2D 定标：默认 / 自定义） | ≥%.2f | %.4f / **%.4f（未过）** | **%s**（仅默认态成立） |"
             % (_ct["iou_cloth_verified"], _me["iou_cloth_raw_min_default"], 0.8962,
                _vd["silhouette_cloth_no_calib"]))
    L.append("| 单件剪影 IoU（top） | ≥%.2f | %.4f | **%s** |"
             % (_ct["iou_piece_verified"], _me["iou_piece_top"], _vd["silhouette_piece_top"]))
    L.append("| 单件剪影 IoU（socks，限件像素 ≥%d px） | ≥%.2f | %.4f–%.4f | **%s** |"
             % (_ct["piece_min_px"], _ct["iou_piece_verified"], _me["iou_piece_socks_min"],
                _me["iou_piece_socks_max"], _vd["silhouette_piece_socks"]))
    for _k in ("sink_depth_mm", "float_gap_mm", "split_drift_mm", "strain_ratio",
               "skin_front_position", "cloth_color_under_game_light"):
        L.append("| %s | — | 无真值通道 | **%s**（%s） |"
                 % (_k, _vd[_k], _au["verdict_reason"][_k]))
    L.append("")
    L.append("- 基线尺寸：**%s**，R² = %.6f；实测 bake %s m / bind %s m → 比 %.6f；"
             "取法 = %s"
             % (_au["bake_scale"]["law"], _au["bake_scale"]["r2"],
                _me["baked_height_m"], _me["bind_height_m"],
                _me["baked_over_bind"], _au["bake_scale"]["how"]))
    L.append("- 交叉核对：Umeyama s = %.6f（只作核对，不作定标来源）"
             % _au["bake_scale"]["crosscheck_umeyama_s"])
    L.append("- 来源：%s" % "、".join("`%s`" % x for x in _au["src"]))
    L.append("")
    L.append("| 度量 | 读数 | 表中值 | HARD 线 | 判决 | 备注 |")
    L.append("|---|---|---|---|---|---|")
    for it in gate["items"]:
        L.append("| %s | %s | %s | %s | **%s** | %s |"
                 % (it["key"], it["value"], it["thr"], it["hard"], it["status"], it.get("note", "")))
    L.append("")

    m0 = rep["M0"]
    L.append("## M0 对应与配准")
    L.append("- 产物对上源点 **%d / %d（%.2f%%）**，新增 **%d（%.2f%%）**；源未对上 %d"
             % (m0["matched_verts"], rep["prod"]["verts"], m0["matched_ratio"] * 100,
                m0["added_verts"], m0["added_ratio"] * 100, m0["src_unmatched"]))
    L.append("- 拟合 s=%.6f，残差 p50 %.3f / p95 %.3f / max %.3f mm（UV 键 round %.0e，1:1 键 %d，多对多键 %d）"
             % (m0["scale"], m0["residual_mm"]["p50"], m0["residual_mm"]["p95"],
                m0["residual_mm"]["max"], 10 ** (-m0["uv_key_digits"]), m0["uv_one_to_one_keys"],
                m0["uv_multi_keys"]))
    L.append("- 严格键 %d 个；容差补配 %d 个" % (m0["uv_exact_key_pairs"], m0["uv_tol_pairs"]))
    L.append("- **C1 歧义对归一**（UV 键上有 >1 个不同位置的源候选 = 可交换，计 %d 个产物顶点）："
             "类A（候选位置差 ≤ %.2f mm，缝合精度内，任取）%d / "
             "类B（不同位置 UV 相近）%d，其中空间一致性定下 %d（间隙 > %.3f mm）；"
             "**真歧义未配对 %d（%.2f%%）**；源焊接 tol %.0e m，焊接组 %d 个"
             % (m0["uv_amb_pairs"], TH["amb_harmless_mm"], m0["amb_seam_dup"],
                m0["amb_true"], m0["amb_space_resolved"], m0["corr_gap_mm"],
                m0["unpaired"], m0["unpaired_frac"] * 100,
                m0["weld_tol_m"], m0["src_weld_groups"]))
    L.append("- 歧义候选空间间隙（第2近距离 − 第1近距离）p05 %s mm / p50 %s mm（n=%s）"
             % (m0["space_gap_mm_pct"]["p05"], m0["space_gap_mm_pct"]["p50"],
                m0["space_gap_mm_pct"]["n"]))
    if m0["uv_amb_examples"]:
        L.append("  - 未配对示例：" + "；".join(
            "产物 v%d 候选 %s（空间间隙 %s mm）"
            % (e["prod_vert"], e.get("cand"), e.get("space_gap_mm"))
            for e in m0["uv_amb_examples"][:5]))
    L.append("")

    m1 = rep["M1"]
    L.append("## M1 形状（双向精确点到面，采样 %d 源 / %d 产物点）" % (m1["samples"]["src"], m1["samples"]["prod"]))
    for k in ("d_src2prod", "d_prod2src"):
        d = m1[k]
        L.append("- %s：p50 **%.3f** / p95 **%.3f** / p99 %.3f / max **%.3f** mm"
                 % (k, d["p50"], d["p95"], d["p99"], d["max"]))
    L.append("- 对称 Hausdorff **%.3f mm**" % m1["hausdorff_mm"])
    L.append("- 覆盖率：" + "；".join("%smm 源→产物 %.1f%% / 产物→源 %.1f%%"
                                   % (k, v["src2prod"] * 100, v["prod2src"] * 100)
                                   for k, v in m1["coverage"].items()))
    L.append("- 最差源→产物：" + "；".join("%.2fmm@%s" % (d["mm"], d["region"])
                                        for d in m1["worst_src2prod"][:5]))
    L.append("- 最差产物→源：" + "；".join("%.2fmm@%s" % (d["mm"], d["region"])
                                        for d in m1["worst_prod2src"][:5]))
    L.append("")

    if rep.get("M2"):
        m2 = rep["M2"]
        L.append("## M2 法向偏差（按连通件分组；判决只看主壳）")
        mn, al = m2["main"], m2["all"]
        L.append("- 主壳 comp %s：%d 点，p50 %.3f° / p95 **%.3f°** / max %.3f°；"
                 "`|dot|` 对齐 p95 **%.3f°**；>90°（真反）%d 点"
                 % (m2.get("main_component"), mn["n"], mn["p50"], mn["p95"], mn["max"],
                    mn["align_p95"], mn["flip_gt90"]))
        L.append("- 全部匹配点 %d：p95 %.3f°、|dot| 对齐 p95 %.3f°（含配件）"
                 % (al["n"], al["p95"], al["align_p95"]))
        for st in m2["attachments"][:6]:
            L.append("  - 配件 comp %d：%d 点，p95 %.3f°、|dot| 对齐 p95 %.3f°、>90° %d 点"
                     % (st["component"], st["n"], st["p95"], st["align_p95"], st["flip_gt90"]))
        L.append("- 最差（主壳）：" + "；".join("%.1f°@%s" % (d["deg"], d["region"])
                                        for d in mn["worst"][:5]))
        L.append("")

    if rep.get("M9"):
        m9 = rep["M9"]
        si, fl = m9["selfint"], m9["flips"]
        L.append("## M9 自交与翻面")
        L.append("- 三角自交对：产物 **%d** / 源 %d；**新增 %d**（继承自源 %d），容差 %.0e m"
                 % (si["prod_pairs"], si["src_pairs"], si["new_pairs"], si["inherited_pairs"],
                    m9["tol_m"]))
        if si["new_pairs_ybin"]:
            L.append("- 新增对对 y 分带（0.02 m）：" + "，".join("%s: %d" % (k, v)
                                                       for k, v in si["new_pairs_ybin"].items()))
        for pr in si["new_pair_list"][:8]:
            L.append("  - 三角 %s @ %s %s（源三角 %s）" % (pr["tris"], pr["region"], pr["centroid"],
                                                    pr["src_tris"]))
        L.append("- 三角级翻面（唯一口径；可判 %d 个三角；跳无对应 %d / 退化 %d / 重合双面 %d / 磨边 %d；"
                 "模糊顶点 %d，全局绕向归一 %s）：**%d** 个（%.2f%%）；源基准 %s"
                 % (fl["matched_tris"], fl.get("unmatched_keys", 0), fl.get("degenerate", 0),
                    fl.get("coincident", 0), fl.get("grazing", 0), fl.get("ambiguous_verts", 0),
                    fl.get("winding_dom"), fl["flip_tris"], fl["flip_ratio"] * 100,
                    fl.get("src_baseline")))
        if fl["flip_ybin"]:
            L.append("- 翻面 y 分带：" + "，".join("%s: %d" % (k, v) for k, v in fl["flip_ybin"].items()))
        ic = si.get("intra_component") or {}
        ie = si.get("inter_component") or {}
        L.append("- **分栅**：intra_component **%s 对**（源基线 %s）｜ inter_component %s 对"
                 % (ic.get("new_pairs"), ic.get("src_baseline"), ie.get("new_pairs")))
        L.append("  - 判决只看 intra 新增（>0 = HARD）；inter 为设计性交叉（吊带/蝴蝶结跨件），"
                 "只在「源无且分量列绝」时定罪")
        if ie.get("by_pair"):
            L.append("  - inter 涉及件对：" + "；".join("comp %s ↔ comp %s：%d 对"
                                                 % (d["components"][0], d["components"][1], d["pairs"])
                                                 for d in ie["by_pair"][:6]))
        L.append("")

    m3 = rep["M3"]
    L.append("## M3 度量畸变 / 纹素密度")
    e, ar, tx = m3["edge"], m3["area"], m3["texel"]
    L.append("- 边长比（%d 条）：p50 %.4f / p95 %.4f / max %.4f / min %.4f；>%.2f %d 条，<%.2f %d 条（越界 %.2f%%）"
             % (e["count"], e["ratio_p50"], e["ratio_p95"], e["ratio_max"], e["ratio_min"],
                TH["stretch_hi"], e["over_hi"], TH["stretch_lo"], e["under_lo"],
                e["out_of_range_ratio"] * 100))
    L.append("- 面积比（%d 面）：p50 %.4f / p95 %.4f / max %.4f / min %.4f"
             % (ar["count"], ar["ratio_p50"], ar["ratio_p95"], ar["ratio_max"], ar["ratio_min"]))
    L.append("- **纹素密度比**（%d 面）：p50 **%.4f** / p95 **%.4f** / max **%.4f**；>%.2f 的 %d 面（%.2f%%）"
             % (tx["count"], tx["ratio_p50"], tx["ratio_p95"], tx["ratio_max"],
                TH["texel_hi"], tx["over_hi"], tx["over_hi_ratio"] * 100))
    L.append("- 最热纹素：" + "；".join("%.3f@%s" % (d["texel"], d["region"]) for d in tx["hotspots"][:5]))
    L.append("")

    m4 = rep["M4"]
    L.append("## M4 边界与裂缝")
    L.append("- 源开放边界 %d 条 / %.2f mm；产物 %d 条 / %.2f mm；其中对得上源边界（设计开口）%d 条 / %.2f mm"
             % (m4["src_boundary_edges"], m4["src_boundary_length_mm"], m4["prod_boundary_edges"],
                m4["prod_boundary_length_mm"], m4["source_design_edges"],
                m4["source_design_length_mm"]))
    L.append("- **新增边界 %d 条 / %.2f mm**，聚成 %d 条 crack："
             % (m4["new_boundary_edges"], m4["new_boundary_length_mm"], len(m4["cracks"])))
    for cr in m4["cracks"]:
        L.append("  - %d 边 / %.2f mm @ %s %s" % (cr["edges"], cr["length_mm"], cr["region"], cr["centroid"]))
    sp = m4["split"]
    L.append("- split：位置重合但分属不同连通件 **%d 对**，其中源侧本应同点 %d 对、含新增顶点 %d 对"
             % (sp["collocated_pairs"], sp["src_same_point"], sp["has_added_vertex"]))
    _st = m4.get("seam_tear") or {}
    if _st:
        L.append("- **缝合撕裂（M4 第二判据）**：源侧位置重合顶点对 %d 组，可判 %d 组，"
                 "拉开 >%.2f mm 的 **%d 对**，合计 **%.2f mm**（最大 %.2f mm）"
                 % (_st["src_weld_pairs"], _st["judged_pairs"], _st["gap_thr_mm"],
                    _st["torn"], _st["tear_total_mm"], _st["tear_max_mm"]))
        L.append("  - 口径：%s。与「新增边界」**分列、同进门禁**；这是旧判据看不见的"
                 "「缝合被拉开」型断裂（端点全是源已有顶点）" % _st["rule"])
        for _it in _st["items"][:6]:
            L.append("  - %.2f mm @ %s %s ↔ %s"
                     % (_it["gap_mm"], _it["region"], _it["at_prod"], _it["at_other"]))
        L.append("  - **源设计开口折边（只记录、不定罪）**：%d 对 / %.2f mm（最大 %.2f mm）；%s"
                 % (_st.get("torn_design", 0), _st.get("tear_design_total_mm", 0.0),
                    _st.get("tear_design_max_mm", 0.0), _st.get("design_note", "")))
        for _it in (_st.get("items_design") or [])[:4]:
            L.append("  - (design) %.2f mm @ %s %s ↔ %s"
                     % (_it["gap_mm"], _it["region"], _it["at_prod"], _it["at_other"]))
    L.append("")

    # ---------------- H1：M12 / M13 / G3（数字全部来自 fidelity.json:tear）
    _tp = rep.get("tear") or {}
    if _tp and not _tp.get("error"):
        _g = _tp.get("gate") or {}
        _cv = ((_tp.get("map") or {}).get("coverage") or {})
        _lg = ((_tp.get("map") or {}).get("legacy") or {})
        L.append("## M12 可见裂痕（渲染层，产物 − 源 的增量）")
        L.append("- 分流结论：**%s**（集合 `%s`；flat = 几何层的可见证据，tex = 贴图层；"
                 "几何证据任一条越线即含 geometry）"
                 % (_g.get("layer_text", _g.get("layer")), _g.get("layer")))
        for _e in (_g.get("evidence") or []):
            L.append("  - 证据 %s = %s %s（线 %s）→ %s"
                     % (_e["evidence"], _e["value"], _e.get("unit") or "",
                        _e["thr"], _e["status"]))
        L.append("| 视角 | texΔthin(core) | texΔblock(core) | flatΔ(bg缝+洞) | raw texΔ |")
        L.append("|---|---|---|---|---|")
        for _v, _row in (_tp["M12"]["tpose"] or {}).items():
            if not isinstance(_row, dict) or "tex" not in _row:
                continue
            L.append("| %s | %d | %d | %d | %d |"
                     % (_v, _row["tex"]["delta"]["c_px_thin"],
                        _row["tex"]["delta"]["c_px_block"], _row["flat_delta_px"],
                        _row["tex_delta_px_raw"]))
        L.append("- 高跟态：%s（%s）" % (_tp["M12"]["heel"].get("status"),
                                    _tp["M12"]["heel"].get("why")))
        L.append("- 门禁线（注入标定）：%s" % json.dumps(
            {k: v for k, v in (_g.get("thresholds") or {}).items() if k.startswith("tear_")},
            ensure_ascii=False))
        L.append("")
        _m13 = _tp["M13"]
        L.append("## M13 连通件分裂")
        L.append("- 映射覆盖率（源焊接组）：**前 %s/%s = %s** → **后 %s/%s = %s**（组签名回退 %s，"
                 "unmapped %s）"
                 % (_lg.get("hit"), _lg.get("total"), _lg.get("coverage"),
                    _cv.get("src_groups_vertex"), _cv.get("src_groups_total"),
                    _cv.get("coverage"), _cv.get("src_groups_fallback"),
                    _cv.get("src_groups_unmapped")))
        L.append("- 口径：%s；逐顶点对应 %d 对（严格键 %d / 多候选 %d / UV 近邻 %d），配准 s=%s"
                 % (_cv.get("method"), _tp["register"]["pair_prod"],
                    _tp["register"].get("n_exact"), _tp["register"].get("n_multi"),
                    _tp["register"].get("n_near"), _tp["register"].get("s")))
        L.append("- 源件 %d / 产物件 %d；**分裂 %d 件**（另亚阈 %d）/ **误焊 %d 件**（另 %d）；断口门限 %g mm"
                 % (_m13["src_pieces"], _m13["prod_pieces"], len(_m13["split"]),
                    len(_m13["split_subtol"]), len(_m13["merge"]),
                    len(_m13["merge_subtol"]), _m13["gap_tol_mm"]))
        for _s in _m13["split"][:6]:
            _gg = _s["gap"] or {}
            L.append("  - split 源件%d(%dv) → 产物 %s%s，断口 **%s mm** @ %s ↔ %s"
                     % (_s["src_piece"], _s["src_verts"], _s["prod_pieces"],
                        _s["prod_piece_verts"], _gg.get("d_mm"), _gg.get("at_prod"),
                        _gg.get("at_other")))
        for _s in _m13["merge"][:4]:
            L.append("  - merge 产物件%d ← 源 %s，源侧相距 %s mm"
                     % (_s["prod_piece"], _s["src_pieces"], (_s["gap"] or {}).get("d_mm")))
        if _cv.get("unmapped_components"):
            L.append("- unmapped 组（不参与判决）：%d 条，前几条：%s"
                     % (len(_cv["unmapped_components"]),
                        json.dumps(_cv["unmapped_components"][:3], ensure_ascii=False)))
        L.append("")
        _g3 = _tp["G3"]
        L.append("## G3 折痕链")
        L.append("- 产物内部边两侧法向夹角 − 源同对应边夹角，>%g° 的边按共顶点连链" % _g3["deg_thr"])
        L.append("- 越阈边 %d；**折痕链 %d 条 / 总长 %.2f mm**；最长 %s；最大单边增量 %s°"
                 % (_g3["edges_over"], _g3["chain_count"], _g3["total_length_mm"],
                    (_g3["longest"][0]["length_mm"] if _g3["longest"] else None),
                    (_g3["top_edges"][0]["delta_deg"] if _g3["top_edges"] else None)))
        for _c in _g3["longest"][:5]:
            L.append("  - %.3f mm / %d 边 / 最大 %s° @ %s %s"
                     % (_c["length_mm"], _c["edges"], _c["max_delta_deg"], _c["region"],
                        _c["at"]))
        L.append("- 产物组映射覆盖：%s/%s" % (_g3["map_edges"]["prod_groups_mapped"],
                                          _g3["map_edges"]["prod_groups_total"]))
        L.append("")
    else:
        L.append("## M12 / M13 / G3（fidelity_tear）")
        L.append("- 未跑或失败：%s" % ((_tp or {}).get("error") or "未启用（--no-tear）"))
        L.append("")

    if rep.get("M5"):
        m5 = rep["M5"]
        a5 = m5["a_diff"]
        L.append("## M5 贴图")
        L.append("- (a) 同 UV 采样差：p50 %.3f / p95 %.3f / max %.3f；>%.1f 的三角 %d 个（%.2f%%）"
                 % (a5["p50"], a5["p95"], a5["max"], a5["tol"], a5["bad_tris"], a5["bad_ratio"] * 100))
        L.append("- (a) 最差：" + "；".join("%.2f@%s" % (d["diff"], d["region"]) for d in m5["a_hotspots"][:5]))
        b5 = m5["b_reproj"]
        L.append("- (b) 重投影回源 UV（%d 三角成功 / %d 跳过；**已把配对三角的 UV 对齐到源 UV**）："
                 "不符像素 **%.3f%%**，平均差 %.3f；原口径（用产物自身 UV）不符 %.3f%%"
                 % (b5["tris_done"], b5["tris_skipped"], b5["bad_pixel_ratio"] * 100,
                    b5["mean_abs_diff"], b5["raw_bad_pixel_ratio"] * 100))
        for rg in b5["regions"][:5]:
            L.append("  - bbox %s，%d px，平均差 %.2f" % (rg["bbox"], rg["area_px"], rg["mean_diff"]))
        c5 = m5["c_uv_coverage"]
        L.append("- (c) UV 覆盖：源 UV 占 %d px，产物覆盖 %d px，缺失 **%.3f%%**（产物 UV 面积/源 UV 面积 %.4f）"
                 % (c5["src_uv_fill_px"], c5["covered_px"], c5["missing_ratio"] * 100,
                    c5["prod_uv_area_ratio"]))
        L.append("")

    if rep.get("M6"):
        m6 = rep["M6"]
        L.append("## M6 覆盖（脚底 / 趾端）")
        L.append("- 素体脚底 y=%.4f，判定带 y<%.4f" % (m6["body_sole_y"], m6["band_y_below"]))
        L.append("- 带内产物面 %d / %.3f cm²；法线朝下（补底片）**%d 面 / %.3f cm²**"
                 % (m6["prod_band_faces"], m6["prod_band_area_cm2"],
                    m6["prod_downward_faces"], m6["prod_downward_area_cm2"]))
        L.append("- 产物最低 y=%.4f；源（配准后）最低 y=%.4f；趾端带 %d 面 / %.3f cm²；到素体最深 %.3f mm"
                 % (m6["prod_min_y"], m6["src_min_y_registered"], m6["prod_toe_faces"],
                    m6["prod_toe_area_cm2"], m6["sink_depth_mm"]))
        if "src_foot_loop" in m6:
            fl = m6["src_foot_loop"]
            if fl.get("cover_ratio") is None:
                L.append("- 源脚部开口环：%s（y≈%.4f）" % (fl.get("note", "不适用"), fl["mean_y"]))
            else:
                L.append("- 源脚部开口环（%d 顶点，y≈%.4f）：投影面积 %.3f cm²，被产物朝下面覆盖 **%.2f%%**"
                         % (fl["n_verts"], fl["mean_y"], fl["area_cm2"], fl["cover_ratio"] * 100))
        L.append("")

    if rep.get("M7"):
        m7 = rep["M7"]
        L.append("## M7 配件（逐连通件 %d 个）" % m7["components"])
        L.append("- min sd < 0 的 **%d 个**；陷入顶点 %d 个；全件最小 sd **%.3f mm**"
                 % (m7["below_zero"], m7["verts_below_zero"], m7["min_sd_mm"]))
        neg = [cc for cc in m7["items"] if cc["min_sd_mm"] < 0]
        for cc in neg + [cc for cc in m7["items"][:6] if cc["min_sd_mm"] >= 0]:
            L.append("  - %s %d 顶点 / %d 面，min sd %.3f mm，相对源质心偏移 %s mm%s"
                     % (cc["region"], cc["verts"], cc["tris"], cc["min_sd_mm"],
                        "-" if cc["src_centroid_offset_mm"] is None else cc["src_centroid_offset_mm"],
                        "（新增件）" if cc["added"] else ""))
        L.append("")

    if rep.get("M8"):
        L.append("## M8 视觉（solo = 无素体同机位对照，基准就看这组）")
        for k, v in rep["M8"].items():
            if "error" in v:
                L.append("- %s：%s" % (k, v["error"]))
            else:
                _px = v.get("prod_px", 0)
                _pmin = AUTHORITY["contract"]["piece_min_px"]
                _judge = ("件像素 %d ≥ %d → 可判" % (_px, _pmin) if _px >= _pmin
                          else "件像素 %d < %d → **不判该件**（读数保留）" % (_px, _pmin))
                L.append("- %s：剪影 IoU **%.4f**，平均像素差 %.3f，差>16 热点 %.3f%%（%d px）；%s"
                         % (k, v["iou"], v["pix_diff_mean"], v["hot_ratio"] * 100, v["hot_px"],
                            _judge))
        L.append("")

    if rep.get("M10"):
        m10 = rep["M10"]
        L.append("## M10 穿模域（两态；算子来自 fidelity_ops）")
        if not m10.get("worst"):
            L.append("- 未跑成：%s" % m10.get("error", "?"))
        else:
            L.append("- 权重：%s；姿态列：%s；高跟 = height %.3f m / angle %.1f° / toe %.1f°"
                     % (m10.get("weights"), "、".join(m10["worst"]["pose_list"]),
                        m10["heel_params"]["height"], m10["heel_params"]["angle"],
                        m10["heel_params"]["toe"]))
            L.append("")
            L.append("| 量 | " + " | ".join(m10["worst"]["pose_list"]) + " | 判词取紧 |")
            L.append("|---|" + "---|" * (len(m10["worst"]["pose_list"]) + 1))
            rows = [
                ("顶点 sink 顶点数", lambda e: e["sink_vertex"]["verts"]),
                ("顶点 sink p95 mm", lambda e: e["sink_vertex"]["p95_mm"]),
                ("顶点 sink max mm", lambda e: e["sink_vertex"]["max_mm"]),
                ("sink 整块 cm²", lambda e: round(e["sink"]["patch_cm2"], 2)),
                ("面级弦切 min_sd mm", lambda e: e["chord"]["min_sd_mm"]),
                ("弦切落入体内比例", lambda e: round(e["chord"]["inside_ratio"], 5)),
                ("重心在体内的三角", lambda e: e["chord"]["tris_centroid_inside"]),
                ("像素 poke %", lambda e: round(e["poke"]["fraction"] * 100, 3)),
                ("poke 像素数", lambda e: e["poke"]["pixels"]),
                ("poke 最深 mm", lambda e: round(e["poke"]["depth_max_mm"], 2)),
                ("float 最大连续块 cm²（旧绝对·记录）", lambda e: round(e["floats"]["patch_cm2"], 2)),
                ("float 源相对 defect 中位 mm",
                 lambda e: (None if e.get("float_defect") is None
                            else round(e["float_defect"]["defect_med_mm"], 2))),
                ("float 源相对缺陷块 cm²",
                 lambda e: (None if e.get("float_defect") is None
                            else round(e["float_defect"]["patch_cm2"], 2))),
                ("float 源相对缺陷块数",
                 lambda e: (None if e.get("float_defect") is None
                            else e["float_defect"]["block_count"])),
                ("split 分离对", lambda e: e["split"]["separated"]),
                ("split 最大间隙 mm", lambda e: round(e["split"]["max_gap_mm"], 3)),
                ("strain p99", lambda e: round(e["strain"]["strain_p99"], 4)),
                ("短边数 (rest<2mm)", lambda e: e["short_edge"]["n"]),
                ("短边 strain max", lambda e: round(e["short_edge"]["strain_max"], 4)),
                ("短边两端权重 L1 max", lambda e: round(e["short_edge"]["weight_l1_max"], 4)),
            ]
            wkey = {"顶点 sink 顶点数": "sink_verts", "顶点 sink p95 mm": "sink_p95_mm",
                    "顶点 sink max mm": "sink_max_mm", "sink 整块 cm²": "sink_patch_cm2",
                    "面级弦切 min_sd mm": "face_min_sd_mm",
                    "弦切落入体内比例": "face_inside_ratio",
                    "重心在体内的三角": "face_tris_inside", "像素 poke %": "poke_fraction",
                    "poke 像素数": "poke_pixels", "poke 最深 mm": "poke_depth_max_mm",
                    "float 最大连续块 cm²（旧绝对·记录）": "float_patch_cm2", "split 分离对": "split_pairs",
                    "split 最大间隙 mm": "split_gap_max_mm", "strain p99": "strain_p99",
                    "短边数 (rest<2mm)": "short_edge_n",
                    "短边 strain max": "short_edge_strain_max",
                    "短边两端权重 L1 max": "short_edge_weight_l1_max",
                    "float 源相对 defect 中位 mm": "float_defect_med_mm",
                    "float 源相对缺陷块 cm²": "float_defect_cm2",
                    "float 源相对缺陷块数": "float_defect_blocks"}
            for label, fn in rows:
                vals = [str(fn(m10[p])) for p in m10["worst"]["pose_list"]]
                L.append("| %s | %s | %s |" % (label, " | ".join(vals),
                                              m10["worst"].get(wkey[label], "—")))
            L.append("")
            if not m10.get("posed"):
                L.append("- 无 skin weights：高跟列 **UNVERIFIABLE**（只有 tpose 一列）。")

    if rep.get("M11"):
        m11 = rep["M11"]
        L.append("## M11 设计特征保源（R5）")
        if "error" in m11:
            L.append("- 未跑成：%s" % m11["error"])
        else:
            sm = m11["summary"]
            L.append("- (1) 环剖面幅度比：配对上 %d 条，未配上（?）%d 条；最差幅度比 **%s**；"
                     "逐格 rmse 最大 %s mm"
                     % (sm["ring_pairs"], sm["ring_unpaired"], sm["ring_amp_ratio_worst"],
                        sm["ring_profile_rmse_worst_mm"]))
            for r in m11["rings"][:6]:
                if r.get("amplitude_ratio") is None:
                    L.append("  - 环 周长 %.1f mm @ %s：%s"
                             % (r["perim_mm"], r["centroid"], r.get("note", "?")))
                else:
                    L.append("  - 环 周长 %.1f mm @ %s：幅度 产物 %.3f / 源 %.3f mm → 比 **%.4f**；"
                             "逐格 rmse %.3f / 最大偏差 %.3f mm"
                             % (r["perim_mm"], r["centroid"], r["prod_amp_mm"], r["src_amp_mm"],
                                r["amplitude_ratio"], r["profile_rmse_mm"],
                                r["profile_max_dev_mm"]))
            L.append("- (2) 附件刚体性：刚体件 %d 个，max 两两距离变化 **%s mm**；环件不计 %d 个"
                     % (sm["attach_rigid_checked"], sm["attach_rigid_max_mm"], sm["attach_ring_exempt"]))
            for r in m11["attachments"][:6]:
                L.append("  - comp %d %s：%d 顶点（对上 %d），角向 %d/12 扇区，均半径 %.2f mm"
                         "（宿主 %s）→ %s，刚体 max %s mm"
                         % (r["component"], r["region"], r["verts"], r["matched"],
                            r["angular_sectors"], r["mean_radius_mm"], r["host_radius_mm"],
                            r["kind"], r["rigid_max_mm"]))
            L.append("- (3) 图案尺度比：可比岛 %d 个；最差周期比 **%s**"
                     % (sm["pattern_islands_compared"], sm["pattern_period_ratio_worst"]))
            for r in m11["patterns"][:5]:
                if r.get("period_ratio") is None:
                    L.append("  - 岛 %s：%s" % (r["prod_island"]["bbox"], r.get("note", "N/A")))
                else:
                    L.append("  - 岛 产物 %s / 源 %s：周期 %.2f / %.2f px → 比 **%.4f**"
                             "（v1 %s，峰 %.3f）"
                             % (r["prod_island"]["bbox"], r["src_island"]["bbox"],
                                r["prod_period"]["period_px"], r["src_period"]["period_px"],
                                r["period_ratio"], r["prod_period"]["v1_px"],
                                r["src_period"]["peak"]))
        L.append("")

    L.append("## 输出文件")
    for f2 in sorted(os.listdir(out)):
        if f2.endswith((".png", ".json", ".md")):
            L.append("- `%s`" % f2)
    with open(os.path.join(out, "REPORT.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")

# ---------------------------------------------------------------- selftest
# ---------------------------------------------------------------- 阈值语义注入（TOL vs MCD）
def _inj_plate(n=31, step=4.0e-4):
    """n×n 平板网格（xz 平面，法向 +y，**以原点为中心**），返回 (P, T)。"""
    xs = (np.arange(n) - 0.5 * (n - 1)) * step
    P = np.array([[x, 0.0, z] for z in xs for x in xs], np.float64)
    T = []
    for j in range(n - 1):
        for i in range(n - 1):
            a = j * n + i
            T.append([a, a + 1, a + n + 1])
            T.append([a, a + n + 1, a + n])
    return P, np.array(T, np.int64)

def inject_new_boundary(a_mm=5.0, n=41, step=5.0e-4):
    """注入一条**已知周长**的新增边界：挖掉中心正方形（边长 a，a 是步长整数倍）内的三角。

    为什么用方形而不用圆形：直角多边形环的周长 = 2(W+H)，与阶梯离散**无关**（精确可对账）；
    圆环的数字周长会比 2πr 长 20–30%，那就无法判定「仪器读数对不对」。
    a=5 mm ⇒ 周长 20 mm 的分析值。
    """
    P, T = _inj_plate(n, step)
    cen = P[T].mean(1)
    half = a_mm / 2000.0
    keep = ~((np.abs(cen[:, 0]) < half) & (np.abs(cen[:, 2]) < half))
    Tk = T[keep]
    pp2s = np.arange(len(P), dtype=np.int64)          # 源 = 同一顶点数组
    r = m4_new_boundary_mm(P, T, Tk, pp2s)
    L = float(r["new_boundary_length_mm"])
    analytic = 4.0 * a_mm
    return dict(analytic_mm=round(analytic, 3), measured_mm=L,
                edges=r["new_boundary_edges"],
                mcd_mm=TH_MCD["new_boundary_mm"]["mcd"], tol_mm=TH["new_boundary_mm"],
                hard_mm=float(TH["new_boundary_mm"]) * 2,
                detected=bool(L > 0 and abs(L - analytic) <= 0.02 * analytic),
                verdict=grade(L, TH["new_boundary_mm"]))

def inject_shape(offset_mm=0.5, n=41, step=1.0e-3):
    """注入整片法向偏移：产物测值 p95 应 = 注入量（检出）；再用 TOL 判是否超容差。"""
    P, T = _inj_plate(n, step)
    Q = P.copy()
    Q[:, 1] += offset_mm / 1000.0
    d = fg.nearest_dist(Q, P, T)                      # 产物点 → 源面距离
    p95 = float(np.percentile(d, 95) * 1000.0)
    return dict(inject_mm=offset_mm, p95_mm=round(p95, 4),
                mcd_mm=TH_MCD["shape_p95_mm"]["mcd"],
                tol_mm=TH["shape_p95_mm"], hard_mm=2.0 * TH["shape_p95_mm"],
                detected=bool(abs(p95 - offset_mm) <= max(0.05, 0.10 * offset_mm)),
                verdict=grade(p95, TH["shape_p95_mm"]))

def selftest():
    from mw.core import mesh as hm
    ok = True
    a = np.array([0.0, 0.0, 0.0])
    b = np.array([1.0, 0.0, 0.0])
    c = np.array([0.0, 1.0, 0.0])
    V = np.array([a, b, c])
    T = np.array([[0, 1, 2]])
    sq = hm.SurfaceQuery(V, T)
    cases = [((0.25, 0.25, 0.3), 0.3, "面内"),
             ((-1.0, -1.0, 0.0), 2 ** 0.5, "顶点 a 区"),
             ((2.0, -1.0, 0.0), 2 ** 0.5, "顶点 b 区"),
             ((0.0, 1.0, 0.0), 0.0, "顶点 c 本身"),
             ((0.5, -1.0, 0.0), 1.0, "边 ab 区"),
             ((-1.0, 0.5, 0.0), 1.0, "边 ac 区"),
             ((1.5, 1.5, 0.0), 2 ** 0.5, "边 bc 区"),
             ((0.2, 0.2, -5.0), 5.0, "面外正下方")]
    print("== selftest: 已知三角形 + 已知点")
    for p, exp, name in cases:
        d = sq.closest(np.array([p], np.float64))[0][0]
        good = abs(d - exp) < 1e-9
        ok &= good
        print("   %-12s p=%-22s d=%.12f 期望 %.12f  %s"
              % (name, np.round(p, 3), d, exp, "OK" if good else "FAIL"))
    # 与朴素逐三角暴力解对拍（SurfaceQuery 内的 closest_on_triangles 逐三角全扫）
    print("== selftest: 随机小网格 vs 逐三角暴力解（100 点）")
    rng = np.random.default_rng(0)
    for trial in range(3):
        V2 = rng.normal(size=(60, 3))
        T2 = rng.integers(0, 60, size=(90, 3))
        T2 = T2[~((T2[:, 0] == T2[:, 1]) | (T2[:, 1] == T2[:, 2]) | (T2[:, 0] == T2[:, 2]))]
        P = rng.normal(size=(100, 3)) * 1.5
        A, B, C = V2[T2[:, 0]], V2[T2[:, 1]], V2[T2[:, 2]]
        dbrute = np.array([np.min(np.linalg.norm(
            hm.closest_on_triangles(np.tile(p, (len(T2), 1)), A, B, C)[0] - p, axis=1)) for p in P])
        dkd = fg.nearest_dist(P, V2, T2)
        err = float(np.abs(dbrute - dkd).max())
        good = err < 1e-9
        ok &= good
        print("   trial %d: max|Δ|=%.3e  %s" % (trial, err, "OK" if good else "FAIL"))
    # ---- M9 自测：球面 / 立方体应 0 对，故意折叠的贴片应 >0 对
    print("== selftest: M9 自交（球面 / 立方体 / 折叠贴片）")

    def _uv_sphere(nlat=12, nlon=24, r=1.0):
        V, T = [], []
        for i in range(1, nlat):
            th = np.pi * i / nlat
            for j in range(nlon):
                ph = 2 * np.pi * j / nlon
                V.append([r * np.sin(th) * np.cos(ph), r * np.cos(th), r * np.sin(th) * np.sin(ph)])
        top, bot = len(V), len(V) + 1
        V.append([0.0, r, 0.0])
        V.append([0.0, -r, 0.0])
        ring = nlat - 1
        for j in range(nlon):
            a0, a1 = j, (j + 1) % nlon
            T.append([top, a0, a1])
            b0 = (ring - 1) * nlon + j
            b1 = (ring - 1) * nlon + (j + 1) % nlon
            T.append([bot, b1, b0])
        for i in range(ring - 1):
            for j in range(nlon):
                a = i * nlon + j
                b = i * nlon + (j + 1) % nlon
                c = (i + 1) * nlon + j
                d = (i + 1) * nlon + (j + 1) % nlon
                T.append([a, b, d])
                T.append([a, d, c])
        return np.array(V, np.float64), np.array(T, np.int64)

    Vs, Ts = _uv_sphere()
    n_si = len(self_intersections(Vs, Ts))
    good = n_si == 0
    ok &= good
    print("   UV 球面 %dv/%dt: 自交对 %d（期望 0） %s" % (len(Vs), len(Ts), n_si,
                                                     "OK" if good else "FAIL"))
    Vc = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
                   [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], np.float64)
    Tc = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
                   [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                   [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]], np.int64)
    n_si = len(self_intersections(Vc, Tc))
    good = n_si == 0
    ok &= good
    print("   立方体 8v/12t: 自交对 %d（期望 0） %s" % (n_si, "OK" if good else "FAIL"))
    Vf = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0],
                   [0.25, -0.50, 0.50], [0.25, 0.50, -0.50], [0.30, 0.0, 0.50]], np.float64)
    Tf = np.array([[0, 1, 2], [3, 4, 5]], np.int64)
    si_f = self_intersections(Vf, Tf)
    good = len(si_f) >= 1
    ok &= good
    print("   折叠贴片 6v/2t: 自交对 %d（期望 ≥1） %s" % (len(si_f), "OK" if good else "FAIL"))
    # 相邻但不相交的两三角（共边）必须不算
    Vn = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], np.float64)
    Tn = np.array([[0, 1, 2], [1, 0, 3]], np.int64)
    n_si = len(self_intersections(Vn, Tn))
    good = n_si == 0
    ok &= good
    print("   相邻（共边）2t: 自交对 %d（期望 0） %s" % (n_si, "OK" if good else "FAIL"))

    # ---- 阈值语义：TOL（容差，判决用）vs MCD（灵敏度，仅注记）
    print("== selftest: 阈值语义（TOL ≠ MCD）")
    _st = shape_tol("top")
    _chk_tol = [
        ("计数/长度类 TOL = 0", all(float(TH[k]) == 0.0 for k in
                              ("new_boundary_mm", "new_boundary_edges", "seam_tear_mm",
                               "seam_tear_pairs", "new_selfint_pairs", "new_flip_tris"))),
        ("形状类 TOL = 最粗验收机位 1 px（top %.4f mm）/ HARD 2 px" % _st["review_mm"],
         abs(TH["shape_p95_mm"] - _st["review_mm"]) < 1e-9 and
         abs(TH["shape_hausdorff_mm"] - _st["review_mm"]) < 1e-9),
        ("比值类 TOL = 策略值（texel_hi 1.30 / stretch 1.15 / tex_p95 8.0）",
         abs(TH["texel_hi"] - 1.30) < 1e-9 and abs(TH["stretch_max"] - 1.15) < 1e-9 and
         abs(TH["tex_p95"] - 8.0) < 1e-9),
        ("形状 TOL 远大于 mcd（%.4f mm vs %.2f mm）——灵敏度不等于容差"
         % (TH["shape_p95_mm"], TH_MCD["shape_p95_mm"]["mcd"]),
         TH["shape_p95_mm"] > 10.0 * TH_MCD["shape_p95_mm"]["mcd"]),
        ("new_boundary TOL=0 而非 mcd×2=%.3f mm" % (2 * TH_MCD["new_boundary_mm"]["mcd"]),
         float(TH["new_boundary_mm"]) == 0.0),
    ]
    # 散文与实值逐行对拍（散文数字全部由 TH 现算，这里验接线接对了）
    _ct = "\n".join(c["line"] for c in gate_contract())
    for _k, _s in (("shape_p95_mm", "%.4f" % TH["shape_p95_mm"]),
                   ("shape_hausdorff_mm", "%.4f" % TH["shape_hausdorff_mm"]),
                   ("normal_p95_deg", "%.1f°" % TH["normal_p95_deg"]),
                   ("stretch_frac", "%.0f%%" % (TH["stretch_frac"] * 100)),
                   ("texel_hi", "%.2f" % TH["texel_hi"]),
                   ("texel_frac", "%.0f%%" % (TH["texel_frac"] * 100)),
                   ("tex_p95", "差>%.0f" % TH["tex_p95"]),
                   ("tex_frac", "%.0f%%" % (TH["tex_frac"] * 100)),
                   ("sink_mm", "%.1f" % TH["sink_mm"]),
                   ("seam_tear_gap_mm", "%.1f" % TH["seam_tear_gap_mm"])):
        _chk_tol.append(("散文行含实值 %s=%s" % (_k, _s), _s in _ct))
    for _n, _r in _chk_tol:
        ok &= bool(_r)
        print("   %-56s %s" % (_n, "OK" if _r else "FAIL"))

    print("== selftest: 注入（能否检出 | 是否超容差 — 两套分开断言）")
    _ib = inject_new_boundary()
    _good = (_ib["detected"] and _ib["verdict"] == "HARD")
    ok &= _good
    print("   新增边界 %.1f mm（解析 %.2f，%d 边，mcd %s mm）→ 读数 %.3f mm，"
          "TOL %.1f mm，判决 %s  %s"
          % (_ib["analytic_mm"], _ib["analytic_mm"], _ib["edges"], _ib["mcd_mm"],
             _ib["measured_mm"], _ib["tol_mm"], _ib["verdict"], "OK" if _good else "FAIL"))
    for _off, _want in ((0.5, ("PASS", "REVIEW")), (3.0, ("HARD",))):
        _is = inject_shape(_off)
        _good = _is["detected"] and _is["verdict"] in _want
        ok &= _good
        print("   形状偏差 %.1f mm → 读数 p95 %.4f mm（mcd %.2f mm），TOL %.4f mm，判决 %s"
              "  %s" % (_off, _is["p95_mm"], _is["mcd_mm"], _is["tol_mm"],
                       _is["verdict"], "OK" if _good else "FAIL"))

    print("== selftest 结果：%s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1

# ---------------------------------------------------------------- M4 新增边界（单一口径，供 run_core 与 selftest 共用）
def m4_boundary(S_tri, P_pos, P_tri, pp2s):
    """新增边界 = 产物自由边里**两端不都是源开边界顶点**的那些（扣除源设计开口）。

    设计开口判据偏宽（产物在两源边界顶点间新拉一条长边也会被放掉），所以注入挖洞时
    必须挑「三顶点都不在源开边界上」的三角，否则会少报（C4 扫边界量时实测少报 15–38 %）。

    B（语义澄清，只增不改）：
      is_design   两端都配上且都在源自由边顶点集（设计开口，判据与旧版逐字一致）
      is_unpaired 至少一端 pp2s == -1（**配对失败**造出的假新增边界）
      is_prod_only 两端都配上，但映射回源的边 (su, sv) 本身**不是**源自由边
                   （边级判据）——这才是「产物独有开口」
    is_unpaired / is_prod_only 互斥且与 is_design 互斥；new_be 仍 = ~is_design（数值不变）。
    """
    S_be = cod.boundary_edges(S_tri)
    P_be = cod.boundary_edges(P_tri)
    src_bv = set(int(v) for v in S_be.reshape(-1))
    src_free_edge_set = set(tuple(int(x) for x in e) for e in
                            np.sort(np.asarray(S_be, np.int64), 1).tolist())
    is_design = np.zeros(len(P_be), bool)
    is_unpaired = np.zeros(len(P_be), bool)
    is_prod_only = np.zeros(len(P_be), bool)
    for k in range(len(P_be)):
        u, v = int(P_be[k, 0]), int(P_be[k, 1])
        su, sv = pp2s[u], pp2s[v]
        if su < 0 or sv < 0:
            is_unpaired[k] = True
            continue
        su, sv = int(su), int(sv)
        if su in src_bv and sv in src_bv:
            is_design[k] = True
        elif tuple(sorted((su, sv))) not in src_free_edge_set:
            is_prod_only[k] = True
    return dict(src_boundary_edges=int(len(S_be)), prod_boundary_edges=int(len(P_be)),
                is_design=is_design, is_unpaired=is_unpaired, is_prod_only=is_prod_only,
                new_be=P_be[~is_design])

def m4_new_boundary_mm(P_pos, S_tri, P_tri, pp2s):
    b = m4_boundary(S_tri, P_pos, P_tri, pp2s)
    nan = len(b["new_be"])
    return dict(b, new_boundary_edges=int(nan),
                new_boundary_length_mm=round(float(cod.edge_len(P_pos, b["new_be"]).sum() * 1000)
                                             if nan else 0.0, 3))

# ---------------------------------------------------------------- 标定（三档）
def _rot_y(deg):
    c, s = np.cos(np.radians(deg)), np.sin(np.radians(deg))
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], np.float64)

def _known_transform(pos, s=1.05, deg=3.0, t=(0.002, 0.0, 0.0)):
    """已知相似变换：s=1.05、绕 y 轴 3°、平移 2 mm。"""
    return (s * (_rot_y(deg) @ np.asarray(pos, np.float64).T)).T + np.asarray(t, np.float64)

def _cal_args(a):
    """标定档专用参数：不渲染、不出图。"""
    import copy
    b = copy.copy(a)
    b.json_only = True
    b.views = ""
    b.size = "320"
    return b

def calibrate(a, out_dir):
    """三档标定：self（自比）/ pair（两个原版同族件）/ transform（已知相似变换后自比）。

    self  → 数值噪声地板（理论应全 0）
    pair  → 原版自然差异基准（只报 M1/M9 这种与 UV 无关的量，其余 N/A）
    transform → M1/M3 正确性（应 M1≈0、M3 边长比≈1）
    然后给 shape_p95_mm / shape_hausdorff_mm 建议值 = 噪声地板 × 3。
    """
    ca = _cal_args(a)
    tiers = {}
    which = ["self", "pair", "transform"] if a.calibrate == "all" else [a.calibrate]
    for tier in which:
        if tier == "self":
            src = load_npz_generic(a.cal_a)
            prod = load_npz_generic(a.cal_a)
        elif tier == "pair":
            src = load_npz_generic(a.cal_a)
            prod = load_npz_generic(a.cal_b)
        elif tier == "transform":
            src = load_npz_generic(a.cal_a)
            prod = dict(pos=_known_transform(src["pos"]), uv=src["uv"].copy(),
                        tri=src["tri"].copy(), tex=None)
        else:
            raise SystemExit("未知标定档 %r（可选 self/pair/transform/all）" % tier)
        rep = run_core(src, prod, ca, out_dir, do_visual=False)
        if tier == "pair":
            keep = ("M0", "M1", "M9")
            rep = {k: (v if k in keep else None) for k, v in rep.items()}
        m1 = rep["M1"]
        m9 = rep.get("M9") or {}
        item = dict(tier=tier, a=os.path.basename(a.cal_a),
                    b=None if tier != "pair" else os.path.basename(a.cal_b),
                    src=dict(verts=int(len(src["pos"])), tris=int(len(src["tri"]))),
                    prod=dict(verts=int(len(prod["pos"])), tris=int(len(prod["tri"]))),
                    matched_ratio=rep["M0"]["matched_ratio"],
                    fit_scale=rep["M0"]["scale"],
                    m1_src2prod_p95=m1["d_src2prod"]["p95"],
                    m1_prod2src_p95=m1["d_prod2src"]["p95"],
                    m1_hausdorff_mm=m1["hausdorff_mm"],
                    m3_edge_p95=(rep["M3"]["edge"]["ratio_p95"] if rep.get("M3") else None),
                    m9_selfint_pairs=(m9.get("selfint", {}) or {}).get("prod_pairs"),
                    m9_new_pairs=(m9.get("selfint", {}) or {}).get("new_pairs"),
                    m9_flip_tris=(m9.get("flips", {}) or {}).get("flip_tris"),
                    readings=rep)
        tiers[tier] = item
        print("CALIB[%s]> %s" % (tier, os.path.basename(a.cal_a) +
                                (" vs " + os.path.basename(a.cal_b) if tier == "pair"
                                 else (" (x已知变换)" if tier == "transform" else " vs 自身"))))
        print("  M0 matched %.4f%%  fit s=%.6f" % (item["matched_ratio"] * 100, item["fit_scale"]))
        print("  M1 p95 s→p %.4f / p→s %.4f / Hausdorff %.4f mm"
              % (item["m1_src2prod_p95"], item["m1_prod2src_p95"], item["m1_hausdorff_mm"]))
        print("  M3 edge p95 %s | M9 selfint %s new %s flip %s"
              % (item["m3_edge_p95"], item["m9_selfint_pairs"], item["m9_new_pairs"],
                 item["m9_flip_tris"]))

    # ---- 阈值建议：噪声地板 × 安全系数
    floors = []
    for t in ("self", "transform"):
        it = tiers.get(t)
        if it:
            floors.append(max(it["m1_src2prod_p95"], it["m1_prod2src_p95"]))
    hfl = [tiers[t]["m1_hausdorff_mm"] for t in ("self", "transform") if t in tiers]
    safety = 3.0
    abs_floor = 1.0e-3          # 绝对下限 1 µm：避免 floor=0 时阈值为 0
    floor = max(floors) if floors else None
    hfloor = max(hfl) if hfl else None
    pair_ref = None
    if "pair" in tiers:
        pair_ref = max(tiers["pair"]["m1_src2prod_p95"], tiers["pair"]["m1_prod2src_p95"])
    derived = dict(
        safety_factor=safety,
        noise_floor_mm=floor,
        noise_floor_hausdorff_mm=hfloor,
        absolute_floor_mm=abs_floor,
        shape_p95_mm=None if floor is None else round(max(floor * safety, abs_floor), 6),
        shape_hausdorff_mm=None if hfloor is None else round(max(hfloor * safety, abs_floor), 6),
        provenance={
            "shape_p95_mm": "噪声地板 max(self,transform) M1 p95 = %s mm × %.1f = %s mm（不足绝对下限 %g mm 时取下限）"
                            % (None if floor is None else round(floor, 6), safety,
                               None if floor is None else round(floor * safety, 6), abs_floor),
            "shape_hausdorff_mm": "噪声地板 max(self,transform) Hausdorff = %s mm × %.1f（不足下限取 %g mm）"
                                  % (None if hfloor is None else round(hfloor, 6), safety, abs_floor),
        },
        pair_natural_difference=(None if pair_ref is None else
                                 dict(m1_p95_mm=pair_ref,
                                      matched_ratio=tiers["pair"]["matched_ratio"],
                                      note="原版同族件自然差异（参考读数，按指示**不**当阈值）")),
        warning=("self/transform 两档地板均为 0 ⇒ 测量链完全确定性（同一网格逐位相等、"
                 "相似拟合可精确还原已知变换），地板×3 仍为 0，实际阈值只能落于绝对下限"
                 if (floor == 0.0) else None),
    )

    path = os.path.join(out_dir, "calibration.json")
    old = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                old = json.load(f)
        except Exception:
            old = {}
    merged = dict(name=a.name, mode="calibrate",
                  cal_a=os.path.abspath(a.cal_a), cal_b=os.path.abspath(a.cal_b),
                  tiers=dict(old.get("tiers") or {}, **tiers),
                  derived_thresholds=derived, thresholds_before=TH)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=1)
    print("CALIB> 建议阈值：shape_p95_mm=%s  shape_hausdorff_mm=%s（%s）"
          % (derived["shape_p95_mm"], derived["shape_hausdorff_mm"],
             derived["provenance"]["shape_p95_mm"]))
    print("CALIB> %s" % path)
    return 0

def apply_thresholds(path):
    """--th-from：只读入 **mcd 注记**（仪器灵敏度），**不改 TH（容差）**。

    旧版拿 calibration.json:derived_thresholds 覆盖 shape 阈值 = 又把 mcd 当容差（本轮已废）：
    容差由 TOL 规则定（计数/长度=0、形状=1 px、比值=策略、贴图=源内容下限）。
    """
    with open(path, encoding="utf-8") as f:
        cal = json.load(f)
    d = cal.get("derived_thresholds") or {}
    for k, v in (d.get("provenance") or {}).items():
        TH_SRC[k] = (TH_SRC.get(k, "") +
                     "｜mcd 注记：%s（**不进判决**；旧版曾用它当门禁线，已废）" % v)
    cal["applied"] = "mcd 注记 only（TH 容差未改）"
    print("TH> --th-from 只记 mcd 注记；容差不改（计数/长度=0、形状=1px、比值=策略、贴图=源下限）")
    return cal

# ---------------------------------------------------------------- 输入组装
def load_src(a, out_dir):
    if a.src_npz:
        d = load_npz_generic(a.src_npz)
        d["npz"] = os.path.abspath(a.src_npz)
        if d["tex"] is None and a.src_tex and os.path.exists(a.src_tex):
            d["tex"] = np.asarray(Image.open(a.src_tex).convert("RGB"))
        return d
    if not a.src_blend:
        raise SystemExit("需要 --src-blend 或 --src-npz")
    npz = os.path.join(out_dir, "%s_src.npz" % a.name)
    print("SRC> blender 导出 %s" % a.src_blend)
    cod.export_src_blend(a.src_blend, a.src_objs, npz, a.blender)
    d = load_npz_generic(npz)
    d["npz"] = os.path.abspath(npz)
    if a.src_tex and os.path.exists(a.src_tex):
        d["tex"] = np.asarray(Image.open(a.src_tex).convert("RGB"))
    return d

def load_prod_any(a):
    if a.prod_npz:
        d = load_npz_generic(a.prod_npz)
        d["mesh_name"] = os.path.basename(a.prod_npz)
        # 方案 A（口径对齐，默认关）：--prod-uv-quant half 时把产物 UV 做一次 float16 往返，
        # 使几何 npz 路子与部署包回读（包里 UV 存 float16）同口径；pos/tri/tex 不动。
        if (getattr(a, "prod_uv_quant", "none") or "none") == "half":
            d["uv"] = np.asarray(d["uv"], np.float64).astype(np.float16).astype(np.float64)
            print("PROD> UV 口径 = half（float16 往返，与部署包回读同口径）")
        if a.prod_tex and os.path.exists(a.prod_tex):
            d["tex"] = np.asarray(Image.open(a.prod_tex).convert("RGB"))
        return d
    p = cod.load_prod(a)
    tex = p["tex"]
    return dict(pos=p["pos"], uv=p["uv"], tri=p["tri"], mesh_name=p["mesh_name"],
                tex=None if tex is None else np.asarray(tex.convert("RGB")))

def main():
    ap = argparse.ArgumentParser(description="mod 产物 vs 源模型 精确差异验收（M0..M9）")
    ap.add_argument("--name", default="", help="sock / top（决定默认相机视角组）")
    ap.add_argument("--src-blend")
    ap.add_argument("--src-objs", default="")
    ap.add_argument("--src-npz")
    ap.add_argument("--src-tex")
    ap.add_argument("--prod-bundle")
    ap.add_argument("--prod-mesh", default="")
    ap.add_argument("--prod-tex-name", default="")
    ap.add_argument("--prod-npz")
    ap.add_argument("--prod-tex")
    ap.add_argument("--prod-uv-quant", choices=("none", "half"), default="none",
                    help="产物 UV 精度口径（仅 --prod-npz）：none = 原样（默认，历史读数可比）；"
                         "half = 先做一次 float16 往返，与部署包回读同口径。不自动读包判断。")
    ap.add_argument("--body", default=os.path.join(REPO, "work", "verify", "body.npz"))
    ap.add_argument("--base-mesh", default=os.path.join(REPO, "work", "verify", "base_runtime.npz"),
                    help="验收基线 npz（默认 = 运行时默认滑条下的 BakeMesh；"
                         "显式路径不存在则报错；默认缺失时降级到 --body 或绑定姿势参考并标警告；"
                         "传 work/verify/body.npz 回到绑定姿势参考）")
    ap.add_argument("--base-scale", type=float, default=0.0,
                    help="覆盖自动量到的基线相似 s（0 = 自动）")
    ap.add_argument("--out", default="", help="过程产物目录（不入库）")
    ap.add_argument("--views", default="", help="视角名，逗号分隔；空 = 按 --name 取 sock/top 默认组")
    ap.add_argument("--size", default="760")
    ap.add_argument("--uv-digits", type=int, default=4, help="UV 对应键的小数位（4 => 1e-4）")
    ap.add_argument("--uv-tol", type=float, default=1.0e-3,
                    help="严格 UV 键没命中时的最近邻补配容差（归一化）；0 = 只用严格键")
    ap.add_argument("--fit-min-y", type=float, default=0.0,
                    help="相似拟合只用的最小高度（米）；源件踬脚/姿态不同时可抬到 0.15")
    ap.add_argument("--no-visual", action="store_true")
    ap.add_argument("--json-only", action="store_true", help="只写 fidelity.json（不渲图、不写 REPORT）")
    ap.add_argument("--blender", default=cod.BLENDER_DEFAULT)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--calibrate", nargs="?", const="pair", default=None,
                    help="标定档：self / pair / transform / all（不给值 = pair）；只出读数不判决")
    ap.add_argument("--th-from", default="",
                    help="从 calibration.json 取 derived_thresholds 覆盖形状阈值（并记出处）")
    ap.add_argument("--declare-adaptation", default="",
                    help="A4：显式声明适配区（json，见 load_adaptation docstring）。"
                         "区内不计 HARD，区外照旧 HARD")
    ap.add_argument("--cal-a", default=os.path.join(REPO, "work", "verify", "o_cm_socks_00.npz"))
    ap.add_argument("--cal-b", default=os.path.join(REPO, "work", "verify", "o_cm_socks_01.npz"))
    ap.add_argument("--skel", default=os.path.join(REPO, "work", "verify", "body_skel.json"),
                    help="M10 两态姿态需要的骨架 json")
    ap.add_argument("--heel", default="0.034,21.2,0.0",
                    help="M10 高跟态的 height,angle,toe（HC 高跟插件语义；默认 0.034,21.2,0）")
    ap.add_argument("--chord-samples", type=int, default=10,
                    help="M10 面级弦切：每三角重心采样点数（默认 10）")
    ap.add_argument("--prod-weights-from", default="",
                    help="M10 用的 weights4 来源 fit json（--prod-npz 且要靠姿态时）")
    ap.add_argument("--no-m10", action="store_true", help="不跑 M10 穿模域")
    ap.add_argument("--no-tear", action="store_true",
                    help="不跑 M12/M13/G3（fidelity_tear）；默认跑并并入 build_gate 总分")
    a = ap.parse_args()

    if a.selftest:
        raise SystemExit(selftest())

    if not a.out:
        raise SystemExit("需要 --out（除非 --selftest）")
    if not a.views:
        a.views = DEFAULT_VIEWS[group_of(a.name)]
    out_dir = a.out
    os.makedirs(out_dir, exist_ok=True)

    # ---------------- 标定档（三档：self / pair / transform）
    if a.calibrate:
        return calibrate(a, out_dir)

    if a.th_from:
        apply_thresholds(a.th_from)

    a, base_prov = resolve_base(a, out_dir)
    src = load_src(a, out_dir)
    prod = load_prod_any(a)
    print("SRC> verts %d tris %d tex %s" % (len(src["pos"]), len(src["tri"]),
                                            None if src.get("tex") is None else src["tex"].shape))
    print("PROD> verts %d tris %d mesh=%s tex %s" % (len(prod["pos"]), len(prod["tri"]),
                                                     prod.get("mesh_name"),
                                                     None if prod.get("tex") is None else prod["tex"].shape))
    if len(src["pos"]) == 0:
        raise SystemExit("源导出为空：检查 --src-objs 子串（%r）" % a.src_objs)

    rep = run_core(src, prod, a, out_dir, do_visual=not (a.no_visual or a.json_only))
    corr = rep.pop("_corr", None)
    # ---------------- M10 穿模域（两态：tpose + 高跟）
    rep["M10"] = None
    if not a.no_m10 and os.path.exists(a.body) and os.path.exists(a.skel):
        w4, mats, why = None, [], a.prod_weights_from or ""
        try:
            if a.prod_weights_from:
                w4, mats, why = prod_weights(a.prod_weights_from, prod["pos"], None, "")
            elif a.prod_bundle:
                w4, mats, why = prod_weights(a.prod_bundle, prod["pos"],
                                             os.path.join(out_dir, "_m10cache"), a.prod_mesh)
        except Exception as exc:
            why = "取权重失败: %s" % exc
        if not w4 and not why:
            why = "无 skin weights（几何 npz）"
        heel = tuple(float(x) for x in a.heel.split(",")) if a.heel else (0.034, 21.2, 0.0)
        try:
            rep["M10"] = run_m10(prod["pos"], prod["tri"], w4, a.body, a.skel, heel=heel,
                                 n_chord=a.chord_samples, log=print, src_ref=corr)
            rep["M10"]["weights"] = "ok" if w4 else "N/A (%s)" % (why or "-")
            if not w4:
                rep["M10"]["note"] = "无权重 -> 只有 tpose 一列，高跟列 UNVERIFIABLE"
        except Exception as exc:
            rep["M10"] = {"error": str(exc), "weights": "N/A", "worst": None}
            print("M10> 未跑成：%s" % exc)
    elif not a.no_m10:
        print("M10> 跳过：--body / --skel 不存在")
    rep = dict(name=a.name, tool="orig_fidelity",
               inputs=dict(src_blend=a.src_blend, src_npz=a.src_npz, src_tex=a.src_tex,
                           prod_bundle=a.prod_bundle, prod_npz=a.prod_npz,
                           prod_tex_name=a.prod_tex_name, body=a.body, views=a.views,
                           base_mesh=base_prov["path"], base_space=base_prov["space"],
                           size=a.size, uv_digits=a.uv_digits, fit_min_y=a.fit_min_y,
                           prod_uv_quant=(getattr(a, "prod_uv_quant", "none") or "none"),
                           out=os.path.abspath(out_dir)),
               src=dict(npz=src.get("npz"), verts=int(len(src["pos"])), tris=int(len(src["tri"])),
                        bbox=[[round(float(x), 4) for x in src["pos"].min(0)],
                              [round(float(x), 4) for x in src["pos"].max(0)]]),
               prod=dict(mesh=prod.get("mesh_name"), verts=int(len(prod["pos"])),
                         tris=int(len(prod["tri"])),
                         tex_size=None if prod.get("tex") is None else
                         [int(prod["tex"].shape[1]), int(prod["tex"].shape[0])],
                         bbox=[[round(float(x), 4) for x in prod["pos"].min(0)],
                               [round(float(x), 4) for x in prod["pos"].max(0)]]),
               thresholds=TH, threshold_sources=dict(TH_SRC), base=base_prov, **rep)
    if getattr(a, "declare_adaptation", ""):
        apply_adaptation(rep, load_adaptation(a.declare_adaptation),
                         np.asarray(prod["pos"], float))
    # ---------------- H1：M12 可见裂痕 / M13 连通件分裂 / G3 折痕链（fidelity_tear）
    rep["tear"] = None
    if not getattr(a, "no_tear", False):
        try:
            import fidelity_tear as ft
            atlas_s = src.get("tex")
            # corr["vmap"] 是 **源→产物** 下标表（ps2p）且 S_pos 已配准到产物空间；
            # fidelity_tear 吃的是 **产物→源**（pp2s）与同一套已配准源坐标，这里翻转后直传。
            _ps2p = (corr or {}).get("vmap")
            _pp2s = (corr or {}).get("vmap_p2s")
            # 源坐标一律传**源自身坐标系**（src["pos"]）：焊接/连通件必须在原空间算
            # （相似变换会把 1 µm 焊接对分开或合并，分组数一变分裂/误焊读数就变）。
            _S = src["pos"]
            if _pp2s is not None:
                _pp2s = np.asarray(_pp2s, np.int64)
            elif _ps2p is not None:
                _pp2s = np.full(len(prod["pos"]), -1, np.int64)
                for _s, _p in enumerate(np.asarray(_ps2p, np.int64).tolist()):
                    if _p >= 0 and _pp2s[_p] < 0:
                        _pp2s[_p] = _s
            rep["tear"] = ft.run_mesh(
                _S, src["uv"], src["tri"],
                (None if atlas_s is None else np.asarray(atlas_s, float)),
                prod["pos"], prod["uv"], prod["tri"],
                (None if prod.get("tex") is None else np.asarray(prod["tex"], float)),
                out_dir, a.views, size=int(float(a.size)), name=a.name,
                group=group_of(a.name), pp2s=_pp2s,
                uv_digits=a.uv_digits, do_calib=True,
                save_png=not (a.json_only or a.no_visual))
            print("TEAR> M12 %s（集合 %s）/ M13 split %d merge %d / G3 %.2f mm / map cov %.3f"
                  % (rep["tear"]["gate"].get("layer_text"), rep["tear"]["gate"]["layer"],
                     len(rep["tear"]["M13"]["split"]),
                     len(rep["tear"]["M13"]["merge"]),
                     rep["tear"]["G3"]["total_length_mm"],
                     rep["tear"]["map"]["coverage"]["coverage"]))
        except Exception as exc:      # 仪器层失败不隐瞺：写进 json，门禁不并入
            import traceback
            traceback.print_exc()
            rep["tear"] = dict(error=str(exc))
            print("TEAR> 未跑成：%s" % exc)
    gate = build_gate(rep)
    rep["gate"] = gate
    with open(os.path.join(out_dir, "fidelity.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    if not a.json_only:
        write_report(rep, gate, out_dir)
    print("GATE> %s" % gate["total"])
    for it in gate["items"]:
        print("  %-22s %10s  thr %-8s  %s" % (it["key"], it["value"], it["thr"], it["status"]))
    print("OUT> %s" % os.path.join(out_dir, "fidelity.json"))
    return {"PASS": 0, "REVIEW": 1, "HARD": 2}.get(gate["total"], 1)

if __name__ == "__main__":
    sys.exit(main())
