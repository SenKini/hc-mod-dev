# -*- coding: utf-8 -*-
"""源忠实门禁 → 可执行修复工单（fixlist）。

读 `<out>/fidelity.json`（`tools/orig_fidelity.py` 的产物），把每条非 PASS 的门禁读数翻成
「指哪改哪」的工单：定位（bbox / y 带 / 左右 / 连通件 / 顶点三角数）+ 推荐算子 + 豁免判定 +
判决权 + 验收目标与回归护栏 + 优先级。

产物：
  <out>/fixlist.json   机器可读
  <out>/FIXLIST.md     人读（表格 + 每条一段）
  终端摘要：HARD 工单 N / REVIEW M / EXEMPT K / UNVERIFIABLE J

原则（与仓库文档一致，改映射前先改这里的依据）：
  * 只读 discipline：本工具不改任何网格、不跑修复，只出清单。
  * 豁免不是放过，是换成另一条计量；每条豁免必须带依据字符串。
  * UNVERIFIABLE 的项只标「需视觉裁决」，不计入硬工单。
  * 算子映射见 docs/common/01 §5–§6 的工具地图、docs/common/13 §7（保源剖面）、
    docs/common/06 §20.3/§20.4/§20.7（接缝三模式 / 件间 pair 豁免 / 裂痕定罪顺序）。

usage:
  python tools/fidelity_fixlist.py --fid out/scratch/fid_wire/gate_top/fidelity.json \
      --fid out/scratch/fid_wire/gate_socks/fidelity.json \
      --fid out/scratch/fid_wire/gate_rebuilt/fidelity.json \
      --out-dir out/scratch/fid_wire --authority out/scratch/fid_authority/authority.json
  python tools/fidelity_fixlist.py --selftest      # 三条自测（必跑）
"""
import argparse
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ---------------------------------------------------------------------------
# 缺陷类 → 算子映射。basis = 文档依据；forbidden = 明确禁止的做法
# ---------------------------------------------------------------------------
SPEC = {
    # ---- 几何整体/局部偏离
    "shape_p95_mm": dict(
        label="形状偏离（逐点距离 p95）",
        op="tools/cloth_align.py（重定相似变换 s/A/t，损失只由穿透驱动）",
        alt="局部仍超线时接 tools/cloth_deform.py（笼形约束，--only 只动真穿模件）",
        basis="docs/common/01 §5；docs/common/13 §6（源忠实 vs 零陷体的取舍）",
        forbidden="逐点硬压到素体（会丢源形状）"),
    "shape_hausdorff_mm": dict(
        label="形状偏离（Hausdorff）",
        op="tools/cloth_align.py（同上；Hausdorff 由最差点定，先看定位点是不是同一处）",
        alt="单点孤立尖尖按 docs/common/06 只算 REVIEW",
        basis="docs/common/01 §5；docs/common/06 §3",
        forbidden="为压单点尖尖而动整片"),
    "normal_p95_deg": dict(
        label="法向偏离（主壳）",
        op="tools/cloth_align.py / tools/cloth_refit.py（位移沿素体法向、按重合顶点组，避免缝处各自为政）",
        alt="薄壳配件两面法向相反属设计，不看带符号夹角只看 |dot|",
        basis="tools/cloth_refit.py 文档头（按重合顶点组做位移）；docs/common/13 §1",
        forbidden="按索引平滑法线（UV 缝会被重新拉开）"),
    # ---- 拉伸 / 纹素
    "stretch_max": dict(
        label="拉伸（边长比 max 偏离）",
        op="按弧长重采样搬源剖面（保形状幅度）",
        alt="无独立 CLI：位移场由 tools/cloth_deform.py --apply-only 承载；诊断 tools/cloth_crack_view.py density",
        basis="docs/common/13 §7「禁按轴缩比压缩剖面，要把源剖面按弧长重采样搬回」（案例：按 y 缩比 k=0.7074 把 30.53→21.05 mm）",
        forbidden="按轴缩比（会丢形状幅度）"),
    "stretch_frac": dict(
        label="拉伸（边长比越界占比）",
        op="同 stretch_max：弧长重采样搬源剖面",
        basis="docs/common/13 §7",
        forbidden="按轴缩比"),
    "stretch_patch_cm2": dict(
        label="拉伸（越界连续块面积）",
        op="同 stretch_max：弧长重采样搬源剖面（先按定位块逐块搬）",
        basis="docs/common/13 §7",
        forbidden="按轴缩比"),
    "texel_max": dict(
        label="纹素密度比越界",
        op="UV 重排 / 重烘：tools/cloth_crack_view.py density 先判是否等周不可达，再 tools/tex_bake_transfer.py bake",
        alt="等周上限内的问题也可先 tex_pad；但密度问题 padding 修不了",
        basis="docs/common/01 §5（tex_bake_transfer 只能修颜色/图案，密度与 UV 折叠是布局问题）；docs/common/06 §20.9",
        forbidden="靠 padding 掩盖密度不足（该度量有内容下限）"),
    "texel_frac": dict(
        label="纹素密度比越界（占比）",
        op="同上（UV 重排 / 重烘）",
        basis="docs/common/06 §20.9",
        forbidden="同上"),
    "texel_p95": dict(
        label="纹素密度比 p95",
        op="同上（UV 重排 / 重烘）",
        basis="docs/common/06 §20.9",
        forbidden="同上"),
    "texel_patch_cm2": dict(
        label="纹素密度比越界（连续块面积）",
        op="同上（UV 重排 / 重烘）",
        basis="docs/common/06 §20.9",
        forbidden="同上"),
    # ---- 自交 / 翻面
    "new_selfint_pairs": dict(
        label="intra 自交（同一连通件内部新增三角对）",
        op="tools/cloth_refit.py（定标先验→重合顶点组→最小净空贴合→折叠门禁；--fold-zip 回焊镜像对）",
        alt="仅贴图层问题时不动几何（先按 docs/common/06 §20.7 定罪顺序分流）",
        basis="docs/common/01 §5；tools/cloth_refit.py 文档头（58 翻转三角 / 12 自交的根因）；docs/common/06 §20.7",
        forbidden="用位移硬压（会把翻面/自交换个位置复现）"),
    "new_flip_tris": dict(
        label="翻面（三角级绕向/法向反向）",
        op="tools/cloth_refit.py（重合顶点组 + 折叠门禁；--fold-zip 焊镜像对）",
        alt="先排除 coincident 孪生面片（仪器已收窄判据）",
        basis="tools/cloth_refit.py；docs/common/13 §1",
        forbidden="按顶点索引判孪生（UV 缝会误判）"),
    "flip_coverage": dict(
        label="翻面判定覆盖率不足",
        op="仪器侧：补上未判定三角的对应关系（不是几何修复）",
        basis="tools/orig_fidelity.py flip_metric；docs/common/06",
        forbidden="把未判定当通过"),
    # ---- 边界 / 接缝 / 贴图
    "seam_tear_mm": dict(
        label="缝合被拉开（源侧位置重合顶点对在产物里分离）",
        op="tools/cloth_refit.py（按**重合顶点组**回焊：同组内产物顶点拉回同一个位置再重新求解位移）",
        alt="单条缝要单独处理时用 tools/cloth_seam_zip.py fold（重合焊）；先确认不是「源就有的双面折边」",
        basis="tools/orig_fidelity.py m4_seam_tear（M4 第二判据）；docs/common/06 §20.3（接缝三模式）；"
              "注入标定见 out/scratch/fid_tear2/h2_inject.json",
        forbidden="逐顶点平滑拉近（会把缝合线上的双面结构拌匀，丢掉源剖面）"),
    "seam_tear_pairs": dict(
        label="缝合被拉开（对数）",
        op="同上：tools/cloth_refit.py 按重合顶点组回焊（一次把整条缝的组都拉回）",
        basis="tools/orig_fidelity.py m4_seam_tear",
        forbidden="只回焊最差那一对（会留台阶）"),
    "tear_flat_delta_px": dict(
        label="可见裂痕（几何层，flat 渲染像素增量）",
        op="先按 tear.gate.layer **集合**分流：含 geometry → tools/cloth_refit.py / "
           "tools/cloth_seam_zip.py（几何层）",
        alt="同时含 texture 时另出贴图层工单（不是二选一）",
        basis="tools/fidelity_tear.py M12 + tear_gate.geom_evidence（证据合并）；"
              "docs/common/06 §20.7（先几何还是先贴图）",
        forbidden="没分流就重烘贴图（几何层的缝永远盖不住）"),
    "tear_geometry": dict(
        label="可见裂痕/内部几何缺陷（tear.gate.layer 含 geometry）",
        op="tools/cloth_refit.py（定标先验→重合顶点组→最小净空贴合→折叠门禁）/ "
           "tools/cloth_seam_zip.py（profile→zip：fold 重合焊 / bridge 桥接 / back 回焊）",
        alt="触发证据逐条列在 evidence（M9 intra 自交 / M9 翻面 / M13 分裂 / G3 折痕链 / "
            "M4 缝合撕裂 / M12 flatΔ），按最高优先级那条先动",
        basis="fidelity_tear.tear_gate（A：证据合并）——flat 只反映**轮廓**，内部折叠不改轮廓，"
              "单靠 flat/tex 分流会把几何缺陷误路由到贴图；docs/common/06 §20.3 / §20.7；"
              "docs/common/13 §1",
        forbidden="先去重烘贴图 / 只靠 padding 盖缝（几何层的缝永远盖不住）；"
                  "也不许逐顶点推（按重合顶点组，组内位移必须相同）"),
    "tear_texture": dict(
        label="可见裂痕（贴图层，tex 渲染内部暗细线/暗块增量）",
        op="tools/tex_bake_transfer.py bake（跨网格图集重烘，逐三角重采样）/ "
           "tools/tex_pad.py pad（岛外渗色）",
        alt="若 layer 同时含 geometry，先修几何再重烘（几何层的缝重烘盖不住）",
        basis="fidelity_tear.tear_gate（A：证据合并）；docs/common/06 §20.8",
        forbidden="用几何位移去盖贴图层的暗线；只靠 padding 盖缝（内容下限之外不算修好）"),
    "tear_thin_delta_px": dict(
        label="可见裂痕（贴图层，暗细线像素增量）",
        op="按 tear.gate.layer 分流：贴图层 → tools/tex_bake_transfer.py bake / tools/tex_pad.py pad",
        alt="若 layer=几何层（flat 也越线）→ tools/cloth_refit.py，不是贴图问题",
        basis="tools/fidelity_tear.py M12；docs/common/06 §20.8",
        forbidden="只靠 padding 盖缝（内容下限之外不算修好）"),
    "tear_block_delta_px": dict(
        label="可见裂痕（贴图层，暗块像素增量）",
        op="同 tear_thin_delta_px（贴图层：重烘 / pad；几何层：cloth_refit）",
        basis="tools/fidelity_tear.py M12；docs/common/06 §20.8",
        forbidden="同上"),
    "component_split": dict(
        label="连通件分裂（源一件 → 产物多件）",
        op="tools/cloth_seam_zip.py profile → zip（fold 重合焊 / bridge 桥接 / back 回焊）",
        alt="成片整体被拉开时 tools/cloth_refit.py 按重合顶点组回焊；断口位置见 locate.points",
        basis="tools/fidelity_tear.py M13；docs/common/06 §20.3（接缝三模式）",
        forbidden="添面填坑（会 invent 源没有的结构）；也不许把未判定当通过"),
    "component_merge": dict(
        label="连通件误焊（源多件 → 产物一件）",
        op="tools/cloth_seam_zip.py（把源本来就分开的件回退成不连接：remove bridge / 重分岛）",
        basis="tools/fidelity_tear.py M13；docs/common/06 §20.3",
        forbidden="把源设计开口焊死后再拿它当「已封闭」",),
    "component_map_coverage": dict(
        label="连通件映射覆盖率不足",
        op="仪器侧：补对应关系（不是几何修复）；先看 fidelity.json:tear.map.coverage.unmapped_components",
        basis="tools/fidelity_tear.py group_maps（H3：焊接组级映射 + 组签名回退）",
        forbidden="把未映射的件当「没分裂」"),
    "crease_new_length_mm": dict(
        label="折痕链（产物比源多折出来的总长）",
        op="tools/cloth_refit.py（折叠门禁）：按重合顶点组重解位移，压平超阈折角",
        alt="局部小片用 tools/cloth_deform.py --only 只动该片；对照读数 tools/cloth_crack_view.py",
        basis="tools/fidelity_tear.py G3；docs/common/13 §1（按重合顶点组做位移）",
        forbidden="按索引平滑法线/顶点（UV 缝会被重新拉开，折痕换位置复现）"),
    "crease_max_delta_deg": dict(
        label="折痕（单边最大折角增量）",
        op="tools/cloth_refit.py（折叠门禁，逐链压平）",
        basis="tools/fidelity_tear.py G3；docs/common/13 §1",
        forbidden="只压最折的一条边（相邻边会马上超过阈值）"),
    "new_boundary_edges": dict(
        label="新增边界边数（产物有、源没有的自由边）",
        op="tools/cloth_seam_zip.py profile → zip（fold 重合焊 / bridge 桥接 / back 回焊）",
        alt="计数/长度类 TOL=0：一条新边也是缺陷；先看 new_boundary_mm 的裂缝清单",
        basis="计数类 TOL = 0（任何新增都是缺陷，不甩 mcd）；M4.cracks",
        forbidden="添面填坑 / 把源设计开口算成新增"),
    "new_boundary_mm": dict(
        label="新增边界（产物有、源没有的自由边界）",
        op="tools/cloth_seam_zip.py profile → zip（fold 重合焊 / bridge 桥接 / back 回焊）",
        alt="先按 docs/common/06 §20.7 四步定罪：flat/texture 两模式 → 4 变体槽 → 图集内容 → 才动几何",
        basis="docs/common/06 §20.3（三模式验收口径）、§20.7（先几何还是先贴图）",
        forbidden="设计开口一个顶点不动"),
    "tex_p95": dict(
        label="贴图不符（逐三角色差）",
        op="tools/tex_bake_transfer.py bake（跨网格图集重烘，逐三角重采样）",
        alt="岛外渗色用 tools/tex_pad.py pad",
        basis="docs/common/01 §5；docs/common/06 §20.8",
        forbidden="逐顶点搬 UV（会把源 UV 缝拼错）"),
    "tex_frac": dict(
        label="贴图不符（坏三角占比）",
        op="同上",
        basis="docs/common/06 §20.8",
        forbidden="同上"),
    "reproj_frac": dict(
        label="贴图重投影不符",
        op="tools/tex_bake_transfer.py bake / tools/tex_pad.py pad",
        basis="docs/common/06 §20.8",
        forbidden="同上"),
    # ---- 负间隙
    "sink_mm": dict(
        label="负间隙（陷入素体）",
        op="面级回推：tools/cloth_chord.py（顶点读数为 0 但凹面大三角跨过体面时采面内点沿法向推回）",
        alt="顶点级仍陷时 tools/cloth_fix.py（细分 + 三角形级弦切/poke + 硬投影收尾）",
        basis="docs/common/01 §5；docs/common/06",
        forbidden="只按顶点读数判（大三角弦切会漏）"),
    "sink_p95_mm": dict(
        label="负间隙 p95",
        op="同上（面级）",
        basis="docs/common/01 §5",
        forbidden="同上"),
    "sink_patch_cm2": dict(
        label="负间隙（陷入连续块面积）",
        op="同上（面级）",
        basis="docs/common/01 §5",
        forbidden="同上"),
    "m10_sink_p95_mm": dict(
        label="负间隙 p95（M10 面级复核）",
        op="同上（面级）",
        basis="docs/common/01 §5",
        forbidden="同上"),
    "m10_sink_patch_cm2": dict(
        label="负间隙（M10 面级连续块）",
        op="同上（面级）",
        basis="docs/common/01 §5",
        forbidden="同上"),
    "m10_face_min_sd_mm": dict(
        label="面内最小净空为负（大三角跨越体面）",
        op="tools/cloth_chord.py（面内采样后沿法向推回）",
        basis="docs/common/01 §5（cloth_chord：顶点读数全 0 但凹面大三角跨过体面）",
        forbidden="只推顶点"),
    "m10_face_inside_ratio": dict(
        label="面内点落在素体内（比例）",
        op="tools/cloth_chord.py / tools/cloth_fix.py",
        basis="docs/common/01 §5",
        forbidden="同上"),
    "m10_poke_fraction": dict(
        label="像素级穿模（poke）",
        op="tools/cloth_fix.py（三角形级 poke + 硬投影收尾）",
        basis="docs/common/01 §5；docs/common/06",
        forbidden="只按顶点判"),
    "m10_sink_disputed": dict(
        label="陷入争议点（射线奇偶与法向提示不一致）",
        op="先仪器复核（换符号口径 tools/cloth_check.py TriQuery.signed），再决定是否动几何",
        basis="docs/common/01 §6（符号用 TriQuery.signed，射线奇偶在未焊合边界上不可靠）",
        forbidden="按争议点直接推几何"),
    # ---- 浮空
    "m10_float_defect_mm": dict(
        label="源相对浮空（产物比源离体更多，mm）",
        op="tools/cloth_snap.py（悬空件回贴 + 端头回接 + 层叠让位）",
        alt="整片系统性外移优先 tools/cloth_align.py 重定变换",
        basis="docs/common/01 §5；docs/common/06",
        forbidden="把源本来就悬垂的面（荷叶边/裙摆）当缺陷压回去"),
    "m10_float_defect_cm2": dict(
        label="源相对浮空（缺陷块面积合计）",
        op="tools/cloth_snap.py（按块回贴；整片系统性外移先 tools/cloth_align.py 重定变换）",
        basis="docs/common/01 §5；docs/common/06",
        forbidden="把源本来就悬垂的面（荷叶边/裙摆）当缺陷压回去"),
    "m10_float_absolute_hint_cm2": dict(
        label="绝对浮空（旧口径，仅提示）",
        op="不排工单：判决已改用源相对口径 m10_float_defect_*",
        basis="tools/orig_fidelity.py TH_FLOAT_DEFECT；authority.json:d1_float_source_relative",
        forbidden="用旧绝对口径重新定罪"),
    # ---- 脚底 / 剖面 / 附件 / 图案
    "sole_coverage": dict(
        label="脚底覆盖不足",
        op="延续式补全：新增几何 + UV + 图案周期延拓（按源剖面延续到脚底环）",
        alt="无现成 CLI（tools/ 下没有脚底补全脚本）",
        basis="docs/common/13 §7（保源剖面幅度）；docs/parts/23（袜部）",
        forbidden="拉伸现有面片去盖（禁拉伸）"),
    "m11_ring_amp_ratio": dict(
        label="剖面幅度出带",
        op="按弧长重采样搬源剖面（保幅度，不缩比）",
        alt="无独立 CLI：位移场由 tools/cloth_deform.py --apply-only 承载；对照用 tools/cloth_seam_zip.py profile --step0",
        basis="docs/common/13 §7（案例：按 y 缩比把袜口齿幅 30.53→21.05 mm，后按弧长搬回 30.38 mm）",
        forbidden="按轴缩比"),
    "m11_attach_rigid_mm": dict(
        label="附件刚体性出带（件内形状被拉歪）",
        op="刚体复位：tools/cloth_deform.py --rigid（件内刚体化，只动该件）",
        alt="环状件（kind=ring）不适用刚体性，按豁免处理",
        basis="docs/common/01 §5（cloth_deform --rigid/--cyl*）；M11 attach_ring_exempt",
        forbidden="把环状件当刚体硬掰"),
    "m11_pattern_period_ratio": dict(
        label="图案周期比出带",
        op="tools/tex_bake_transfer.py profile（高度→颜色剖面）重烘对齐周期",
        basis="docs/common/01 §5（tex_bake_transfer profile）；docs/common/06 §20.8",
        forbidden="在 UV 上缩放图案（周期会跟着变）"),
    # ---- 权重 / 应变
    "m10_strain_p99": dict(
        label="姿势应变（p99）",
        op="tools/cloth_weights.py（体表最近三角形重心插值；短边权重连续化）",
        basis="docs/common/06 §20.5（短边权重连续化是姿势应变的隐形爆点）",
        forbidden="只调权重和不为 1（会引入新的应变）"),
    "m10_short_edge_strain_max": dict(
        label="短边应变",
        op="tools/cloth_weights.py",
        basis="docs/common/06 §20.5",
        forbidden="同上"),
    "m10_short_edge_weight_l1": dict(
        label="短边权重 L1 差",
        op="tools/cloth_weights.py（位置重合组内权重一致）",
        basis="docs/common/06 §20.5；tools/cloth_refit.py（按重合顶点组）",
        forbidden="按索引平滑权重"),
    "unpaired_frac": dict(
        label="配对覆盖率不足（逐点量被稀释）",
        op="仪器侧：补对应关系，不是几何修复",
        basis="tools/orig_fidelity.py build_correspondence",
        forbidden="把未配对当通过"),
}

# 判决权：真值 = 源网格 + 素体，离线可判 → VERIFIED；需实拍/视觉 → UNVERIFIABLE
UNVERIFIABLE_KEYS = set()

# 回归护栏：修某类时禁止劣化的项
GUARD = {
    "HARD_GEOM": ["new_selfint_pairs", "new_flip_tris", "m10_face_inside_ratio", "sink_mm"],
    "STRETCH": ["new_selfint_pairs", "new_flip_tris", "shape_p95_mm"],
    "TEXEL": ["tex_p95", "reproj_frac"],
    "SEAM": ["new_selfint_pairs", "m10_face_inside_ratio"],
    "SINK": ["shape_p95_mm", "new_flip_tris"],
    "FLOAT": ["sink_mm", "shape_p95_mm"],
    "RING": ["new_selfint_pairs", "shape_p95_mm"],
}

PART_BY_REGION = {"脚/趾": "脚部", "踝/脚背": "脚部", "小腿": "小腿", "膝": "膝",
                  "大腿/袜口": "大腿", "髋/腰": "髋/腰部", "躯干": "躯干",
                  "上胸/肩颈": "上胸", "头/颈": "头颈"}
RING_CAP = 6      # 每件最多列多少个出带的剖面环（其余同算子同验收）
ATT_CAP = 6       # 每件最多列多少个刚体性出带的附件
PART_BANDS = [(0.13, "脚部"), (0.25, "踝部"), (0.45, "小腿"), (0.56, "膝"),
              (0.75, "大腿"), (0.95, "髋/腰部"), (1.12, "躯干"), (99.0, "上胸")]


def part_of(y=None, region=""):
    if region and region in PART_BY_REGION:
        return PART_BY_REGION[region]
    if y is None:
        return "未定位"
    for lim, name in PART_BANDS:
        if float(y) < lim:
            return name
    return "全身"


def side_of(xs):
    xs = [float(x) for x in xs if x is not None]
    if not xs:
        return "未定"
    lo, hi = min(xs), max(xs)
    if lo < -0.01 and hi > 0.01:
        return "双侧"
    return "左(L)" if hi <= 0.01 else "右(R)"


def bbox_of(pts):
    pts = [p for p in pts if p and len(p) >= 3]
    if not pts:
        return None, None, None
    lo = [min(float(p[i]) for p in pts) for i in range(3)]
    hi = [max(float(p[i]) for p in pts) for i in range(3)]
    c = [round((lo[i] + hi[i]) / 2.0, 4) for i in range(3)]
    return [[round(v, 4) for v in lo], [round(v, 4) for v in hi]], c, \
           [round(lo[1], 3), round(hi[1], 3)]


def load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def gate_map(fid):
    return {it["key"]: it for it in fid.get("gate", {}).get("items", [])}


def _f(v, nd=3):
    try:
        return round(float(v), nd)
    except (TypeError, ValueError):
        return v


# ---------------------------------------------------------------------------
# 定位取数：每个缺陷类从对应 M 段拿最差点 / 块
# ---------------------------------------------------------------------------
def loc_shape(fid, key):
    m1, m2 = fid.get("M1", {}), fid.get("M2", {})
    pts, regions = [], []
    if key in ("shape_p95_mm", "shape_hausdorff_mm"):
        for tag in ("worst_src2prod", "worst_prod2src"):
            for w in m1.get(tag, [])[:10]:
                pts.append(w.get("at"))
                regions.append(w.get("region", ""))
        d = m1.get("d_src2prod") if key == "shape_p95_mm" else {"max": m1.get("hausdorff_mm")}
        detail = dict(table="M1", d_src2prod=m1.get("d_src2prod"),
                      d_prod2src=m1.get("d_prod2src"), hausdorff_mm=m1.get("hausdorff_mm"))
    else:
        main = m2.get("main", {}) or {}
        for w in main.get("worst", [])[:10]:
            pts.append(w.get("at"))
            regions.append(w.get("region", ""))
        detail = dict(table="M2", main_p95=main.get("p95"), attach_p95=[
            a.get("p95") for a in (m2.get("attachments") or [])][:5])
    return pts, regions, detail


def loc_stretch(fid, key):
    m3 = fid.get("M3", {})
    band = (float(fid.get("thresholds", {}).get("stretch_lo", 0.85)),
            float(fid.get("thresholds", {}).get("stretch_hi", 1.15)))
    hot = m3.get("texel", {}).get("hotspots", []) or []
    pts, regions = [], []
    for h in hot:
        ar = h.get("area_ratio")
        if ar is not None and not (band[0] <= float(ar) <= band[1]):
            pts.append(h.get("at"))
            regions.append(h.get("region", ""))
    return pts, regions, dict(table="M3", edge=m3.get("edge"), area=m3.get("area"),
                              band=list(band),
                              note="位置取自 M3.texel.hotspots（同一批三角的 area_ratio），"
                                   "M3.edge 未给热点列表")


def loc_texel(fid, key):
    m3 = fid.get("M3", {})
    hot = m3.get("texel", {}).get("hotspots", []) or []
    band = (float(fid.get("thresholds", {}).get("texel_lo", 1 / 1.3)),
            float(fid.get("thresholds", {}).get("texel_hi", 1.3)))
    pts = [h.get("at") for h in hot if h.get("texel") is not None
           and not (band[0] <= float(h["texel"]) <= band[1])]
    regs = [h.get("region", "") for h in hot if h.get("texel") is not None
            and not (band[0] <= float(h["texel"]) <= band[1])]
    return pts, regs, dict(table="M3.texel", band=list(band), hotspots=hot[:10],
                           count=m3.get("texel", {}).get("count"))


def loc_selfint(fid, key):
    si = fid.get("M9", {}).get("selfint", {}) or {}
    intra = si.get("intra_component", {}) or {}
    yb = intra.get("ybin", {}) or {}
    pts, regs = [], []
    for lo_hi, n in yb.items():
        lo, hi = [float(t) for t in lo_hi.split("-")]
        pts.append([0.0, (lo + hi) / 2.0, 0.0])
        regs.append("")
    return pts, regs, dict(table="M9.selfint.intra_component", ybin=yb,
                           new_pairs=intra.get("new_pairs"),
                           src_baseline=intra.get("src_baseline"),
                           note="intra = 同一连通件内部（缺陷栅）；inter = 不同件之间（设计性交叉栅，见豁免）")


def loc_flip(fid, key):
    fl = fid.get("M9", {}).get("flips", {}) or {}
    yb = fl.get("flip_ybin", {}) or {}
    pts = [[0.0, (float(k.split("-")[0]) + float(k.split("-")[1])) / 2.0, 0.0] for k in yb]
    return pts, ["" for _ in yb], dict(table="M9.flips", flip_ybin=yb,
                                       flip_tris=fl.get("flip_tris"),
                                       grazing=fl.get("grazing"),
                                       coincident=fl.get("coincident"),
                                       flip_coverage=fl.get("flip_coverage"))


def loc_crack(fid, key):
    m4 = fid.get("M4", {}) or {}
    return [], [], dict(table="M4", new_boundary_edges=m4.get("new_boundary_edges"),
                        new_boundary_length_mm=m4.get("new_boundary_length_mm"),
                        src_boundary_edges=m4.get("src_boundary_edges"),
                        source_design_edges=m4.get("source_design_edges"),
                        # B（语义澄清）：新增边界拆成「配对失败」与「真·产物独有开口」
                        unpaired_edges=m4.get("new_boundary_unpaired_edges"),
                        unpaired_mm=m4.get("new_boundary_unpaired_mm"),
                        prod_only_edges=m4.get("new_boundary_prod_only_edges"),
                        prod_only_mm=m4.get("new_boundary_prod_only_mm"),
                        split=m4.get("split"))


def loc_tex(fid, key):
    m5 = fid.get("M5", {}) or {}
    hot = m5.get("a_hotspots", []) or []
    pts = []
    for h in hot[:10]:
        pts.append(None)          # 贴图热点只有 UV，没有世界坐标
    return [], [h.get("region", "") for h in hot[:10]], dict(
        table="M5", a_diff=m5.get("a_diff"), b_reproj=m5.get("b_reproj"),
        a_hotspots_uv=[[h.get("uv"), h.get("diff"), h.get("region")] for h in hot[:6]],
        note="贴图热点只有 UV 坐标（无世界坐标），定位用 UV + 区域")


def loc_sink(fid, key):
    m10 = fid.get("M10", {}).get("tpose", {}) or {}
    m6 = fid.get("M6", {}) or {}
    pts, regs = [], []
    for k in ("sink_disputed", "sink_normal_hint"):
        for w in (m10.get(k, {}) or {}).get("worst", []) or []:
            pts.append(w.get("pos"))
    for w in (m6.get("sink_disputed", {}) or {}).get("worst", []) or []:
        pts.append(w.get("pos"))
    return pts, regs, dict(table="M10.tpose/M6", sink=m10.get("sink"),
                           sink_patch=m10.get("sink_patch"),
                           sink_vertex=m10.get("sink_vertex"),
                           face_min_sd_mm=m10.get("chord", {}).get("min_sd_mm"),
                           chord=m10.get("chord"), poke=m10.get("poke"),
                           sink_disputed=m10.get("sink_disputed"))


def loc_float(fid, key):
    m10 = fid.get("M10", {}).get("tpose", {}) or {}
    fd = m10.get("float_defect", {}) or {}
    return [], [], dict(table="M10.tpose.float_defect", criterion=fd.get("criterion"),
                        defect_med_worst_mm=fd.get("defect_med_worst_mm"),
                        defect_area_cm2=fd.get("defect_area_cm2"),
                        d_src_med_mm=fd.get("d_src_med_mm"),
                        defect_max_mm=fd.get("defect_max_mm"),
                        matched_frac=fd.get("matched_frac"),
                        block_count=fd.get("block_count"),
                        blocks=fd.get("blocks", [])[:8],
                        floats=m10.get("floats"), float_design=m10.get("float_design"))


def loc_ring(fid, key):
    return [], [], dict(table="M11.rings", rings=fid.get("M11", {}).get("rings", []),
                        summary=fid.get("M11", {}).get("summary"))


def loc_attach(fid, key):
    return [], [], dict(table="M11.attachments",
                        attachments=fid.get("M11", {}).get("attachments", []) or [],
                        summary=fid.get("M11", {}).get("summary"))


def loc_sole(fid, key):
    m6 = fid.get("M6", {}) or {}
    loop = m6.get("src_foot_loop", {}) or {}
    return [], [], dict(table="M6.src_foot_loop", cover_ratio=loop.get("cover_ratio"),
                        loop_area_cm2=loop.get("area_cm2"),
                        band_y_below=m6.get("band_y_below"),
                        prod_band_faces=m6.get("prod_band_faces"),
                        prod_downward_area_cm2=m6.get("prod_downward_area_cm2"),
                        prod_min_y=m6.get("prod_min_y"),
                        body_sole_y=m6.get("body_sole_y"), note=loop.get("note"))


def loc_weights(fid, key):
    m10 = fid.get("M10", {}).get("tpose", {}) or {}
    se = m10.get("short_edge", {}) or {}
    return [], [], dict(table="M10.tpose.short_edge/strain", short_edge=se,
                        strain=m10.get("strain"))


def loc_tear(fid, key):
    """H1：M12 可见裂痕（渲染层，无世界坐标；给逐视角增量与分流结论）。"""
    t = fid.get("tear") or {}
    g = t.get("gate") or {}
    views = (t.get("M12") or {}).get("tpose") or {}
    rows = {}
    for v, row in views.items():
        if isinstance(row, dict) and "tex" in row:
            rows[v] = dict(tex_delta_thin=row["tex"]["delta"]["c_px_thin"],
                           tex_delta_block=row["tex"]["delta"]["c_px_block"],
                           flat_delta=row["flat_delta_px"],
                           raw=row["tex_delta_px_raw"])
    return [], [], dict(table="tear.M12.tpose", layer=g.get("layer"), views=rows,
                        thresholds=g.get("thresholds"),
                        note="渲染层读数没有世界坐标，定位只能到视角/像素；先看 layer 分流")


def loc_split(fid, key):
    t = fid.get("tear") or {}
    m = t.get("M13") or {}
    pts, regs = [], []
    for s in (m.get("split") or []) + (m.get("merge") or []):
        g = s.get("gap") or {}
        p = g.get("at_prod") or g.get("at_src")
        if p:
            pts.append(p)
            regs.append("")
    return pts, regs, dict(table="tear.M13", split=m.get("split"),
                           split_subtol=m.get("split_subtol"), merge=m.get("merge"),
                           merge_subtol=m.get("merge_subtol"),
                           cov=(t.get("map") or {}).get("coverage"),
                           note="gap.d_mm = 两件之间的最小点对距离（断口宽度）；"
                                "subtol = 断口 < gap_tol_mm，不进 HARD")


def loc_crease(fid, key):
    t = fid.get("tear") or {}
    g3 = t.get("G3") or {}
    pts = [c.get("at") for c in (g3.get("longest") or []) if c.get("at")]
    pts += [e.get("at") for e in (g3.get("top_edges") or []) if e.get("at")]
    return pts, [], dict(table="tear.G3", deg_thr=g3.get("deg_thr"),
                         chain_count=g3.get("chain_count"),
                         total_length_mm=g3.get("total_length_mm"),
                         longest=g3.get("longest"), top_edges=g3.get("top_edges"),
                         map_edges=g3.get("map_edges"))


def loc_seam(fid, key):
    st = ((fid.get("M4") or {}).get("seam_tear") or {})
    pts = [it.get("at") for it in (st.get("items") or []) if it.get("at")]
    return pts, [it.get("region", "") for it in (st.get("items") or [])], dict(
        table="M4.seam_tear", rule=st.get("rule"), gap_thr_mm=st.get("gap_thr_mm"),
        src_weld_pairs=st.get("src_weld_pairs"), judged_pairs=st.get("judged_pairs"),
        torn=st.get("torn"), tear_total_mm=st.get("tear_total_mm"),
        tear_max_mm=st.get("tear_max_mm"), items=st.get("items"),
        torn_design=st.get("torn_design"),
        tear_design_total_mm=st.get("tear_design_total_mm"),
        note="每一对 = 一个源焊接组（缝合双份顶点）在产物里被拉开的量；"
             "design 层（两端在源开边界上）只记录不定罪")


def loc_default(fid, key):
    return [], [], dict(table="gate", note="无专用定位段，取门禁读数")


LOCATORS = {
    "shape_p95_mm": loc_shape, "shape_hausdorff_mm": loc_shape, "normal_p95_deg": loc_shape,
    "stretch_max": loc_stretch, "stretch_frac": loc_stretch, "stretch_patch_cm2": loc_stretch,
    "texel_max": loc_texel, "texel_frac": loc_texel, "texel_p95": loc_texel,
    "texel_patch_cm2": loc_texel,
    "new_selfint_pairs": loc_selfint, "new_flip_tris": loc_flip, "flip_coverage": loc_flip,
    "new_boundary_mm": loc_crack, "new_boundary_edges": loc_crack,
    "tex_p95": loc_tex, "tex_frac": loc_tex, "reproj_frac": loc_tex,
    "sink_mm": loc_sink, "sink_p95_mm": loc_sink, "sink_patch_cm2": loc_sink,
    "m10_sink_p95_mm": loc_sink, "m10_sink_patch_cm2": loc_sink,
    "m10_face_min_sd_mm": loc_sink, "m10_face_inside_ratio": loc_sink,
    "m10_poke_fraction": loc_sink, "m10_sink_disputed": loc_sink,
    "m10_float_defect_mm": loc_float, "m10_float_defect_cm2": loc_float,
    "m10_float_absolute_hint_cm2": loc_float,
    "m11_ring_amp_ratio": loc_ring, "m11_attach_rigid_mm": loc_attach,
    "m11_pattern_period_ratio": loc_ring,
    "sole_coverage": loc_sole,
    "m10_strain_p99": loc_weights, "m10_short_edge_strain_max": loc_weights,
    "m10_short_edge_weight_l1": loc_weights,
    "tear_flat_delta_px": loc_tear, "tear_thin_delta_px": loc_tear,
    "tear_block_delta_px": loc_tear, "tear_tex_delta_raw_px": loc_tear,
    "tear_geometry": loc_tear, "tear_texture": loc_tear,
    "component_split": loc_split, "component_merge": loc_split,
    "component_map_coverage": loc_split,
    "crease_new_length_mm": loc_crease, "crease_max_delta_deg": loc_crease,
    "seam_tear_mm": loc_seam, "seam_tear_pairs": loc_seam,
}

GUARD_GROUP = {
    "shape_p95_mm": "HARD_GEOM", "shape_hausdorff_mm": "HARD_GEOM",
    "normal_p95_deg": "HARD_GEOM", "new_selfint_pairs": "HARD_GEOM",
    "new_flip_tris": "HARD_GEOM", "flip_coverage": "HARD_GEOM",
    "stretch_max": "STRETCH", "stretch_frac": "STRETCH", "stretch_patch_cm2": "STRETCH",
    "texel_max": "TEXEL", "texel_frac": "TEXEL", "texel_p95": "TEXEL",
    "texel_patch_cm2": "TEXEL", "tex_p95": "TEXEL", "tex_frac": "TEXEL",
    "reproj_frac": "TEXEL", "m11_pattern_period_ratio": "TEXEL",
    "new_boundary_mm": "SEAM", "new_boundary_edges": "SEAM",
    "sink_mm": "SINK", "sink_p95_mm": "SINK", "sink_patch_cm2": "SINK",
    "m10_sink_p95_mm": "SINK", "m10_sink_patch_cm2": "SINK",
    "m10_face_min_sd_mm": "SINK", "m10_face_inside_ratio": "SINK",
    "m10_poke_fraction": "SINK",
    "m10_float_defect_mm": "FLOAT", "m10_float_defect_cm2": "FLOAT",
    "m11_ring_amp_ratio": "RING", "m11_attach_rigid_mm": "RING",
    "seam_tear_mm": "SEAM", "seam_tear_pairs": "SEAM",
    "component_split": "SEAM", "component_merge": "SEAM",
    "tear_flat_delta_px": "SEAM", "tear_thin_delta_px": "SEAM",
    "tear_block_delta_px": "SEAM", "tear_geometry": "SEAM", "tear_texture": "TEXEL",
    "crease_new_length_mm": "HARD_GEOM", "crease_max_delta_deg": "HARD_GEOM",
}


# ---------------------------------------------------------------------------
# 豁免判定
# ---------------------------------------------------------------------------
def exemptions(fid, gate, auth, ev=None):
    """返回 (exempt 列表, 豁免掉的 key 集合)。每条带依据字符串。ev = 外部证据文件（key=文件名）。"""
    out, killed = [], set()
    ev = ev or {}
    m10 = fid.get("M10", {}).get("tpose", {}) or {}
    name = fid.get("name", "?")

    # E1 设计性悬空：浮空块连到产物自由边界（a4_exempt 的 design_float 规则）
    fd_design = m10.get("float_design") or {}
    if fd_design.get("design"):
        killed.add("m10_float_absolute_hint_cm2")
        out.append(dict(kind="设计性悬空", key="m10_float_absolute_hint_cm2",
                        title="绝对浮空块连自由边界（design_float）",
                        measure=fd_design.get("patch_cm2"),
                        basis="M10.tpose.float_design.design=True（浮空块顶点距产物自由边界边 ≤3 mm）；"
                              "规则见 a4_exempt.json:float[*].rule"))

    # E2 源同处本已离体 → 绝对浮空口径不成立（证据取 B 轮源相对口径的逐块表）
    it = gate.get("m10_float_absolute_hint_cm2") or {}
    b2 = ev.get("b2_float_src.json") or {}
    old = (b2.get("old_blocks") or []) if isinstance(b2, dict) else []
    hug = None
    fd = m10.get("float_defect") or {}
    if fd.get("th_hug_mm"):
        hug = float(fd["th_hug_mm"])
    if old and it.get("value") and float(it.get("value") or 0) > 0:
        dsrc = old[0].get("d_src_med_mm")
        a0 = old[0].get("area_cm2", old[0].get("patch_cm2"))
        same = a0 is not None and abs(float(a0) - float(it.get("value") or 0)) < 0.5
        if dsrc is not None and same and (hug is None or float(dsrc) >= hug):
            killed.add("m10_float_absolute_hint_cm2")
            out.append(dict(kind="源同处本已离体（绝对浮空口径不成立）",
                            key="m10_float_absolute_hint_cm2",
                            title="绝对浮空 %.3f cm²（旧口径）" % float(it["value"]),
                            measure=it["value"],
                            basis="同面积块的源侧对应点 d_src 中位 %.3f mm ≥ hug %.2f mm"
                                  "（源本就悬垂，非缺陷）；证据 b2_float_src.json:old_blocks[0]；"
                                  "判决改用源相对口径 m10_float_defect_*（已单列工单）"
                                  % (float(dsrc), hug or -1)))

    # E3 件间设计交叉：自交对数里 inter_component 的部分只作栅栏，不定罪
    si = fid.get("M9", {}).get("selfint", {}).get("inter_component") or {}
    if si.get("new_pairs"):
        yb = si.get("ybin", {}) or {}
        out.append(dict(kind="件间设计交叉", key="new_selfint_pairs",
                        title="件间交叉 %d 对（不计入 intra 工单）" % si["new_pairs"],
                        measure=si["new_pairs"],
                        basis="M9.selfint.inter_component=%d 属**不同连通件之间**；M9.note 规定"
                              "intra_component 才定罪、inter_component 是设计性交叉栅；"
                              "y 分布 %s（叠层位置）" % (si["new_pairs"],
                                                        "、".join("%s:%d" % kv for kv in
                                                                 list(yb.items())[:6]))))

    # E4 环状附件不做刚体性判定（attach_ring_exempt）
    atts = fid.get("M11", {}).get("attachments", []) or []
    rings = [a for a in atts if a.get("kind") == "ring"]
    if rings:
        out.append(dict(kind="环状件不适用刚体性", key="m11_attach_rigid_mm",
                        title="%d 个 kind=ring 附件豁免刚体性" % len(rings),
                        measure=len(rings),
                        basis="M11.summary.attach_ring_exempt=%s；环状件（袖口/袜口环）沿周向连续，"
                              "刚体性判据不适用" % (fid.get("M11", {}).get("summary", {})
                                                   .get("attach_ring_exempt"))))

    # E5 已声明的必要适配区（authority.json 的 adaptation 掩码，按 y 带）
    adapt = ((auth or {}).get("adaptation") or {}).get("mask", {}) or {}
    for r in adapt.get("regions", []) or []:
        out.append(dict(kind="已声明的必要适配区", key="*", title=r.get("name", "适配区"),
                        measure=r.get("y"), basis="authority.json:adaptation.mask.regions；"
                                                  + str(r.get("reason", ""))))
    return out, killed


def adapt_bands(auth):
    bands = []
    for r in (((auth or {}).get("adaptation") or {}).get("mask", {}) or {}).get("regions", []):
        y = r.get("y")
        if y and len(y) == 2:
            bands.append((float(y[0]), float(y[1]), r.get("name", "适配区")))
    return bands


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def make_orders(fid, auth, ev=None):
    name = fid.get("name", "?")
    gate = gate_map(fid)
    exempt, killed = exemptions(fid, gate, auth, ev)
    bands = adapt_bands(auth)
    orders = []

    def add(key, it, extra=None, locate=None, title_prefix="", severity=None,
            priority_hint=None):
        spec = SPEC.get(key, dict(label=key, op="未映射", basis="未登记", forbidden="未登记"))
        st = severity or it.get("status")
        verdict = "UNVERIFIABLE" if key in UNVERIFIABLE_KEYS else "VERIFIED"
        grp = GUARD_GROUP.get(key)
        guard = list(GUARD.get(grp, [])) if grp else []
        guard = [g for g in guard if g != key and g in gate]
        o = dict(
            piece=name, key=key, defect=spec["label"], severity=st,
            verdict_power=verdict,
            reading=it.get("value"), target=it.get("thr"), gap=None,
            hard=it.get("hard"), unit=it.get("unit"),
            operator=dict(tool=spec["op"], alternative=spec.get("alt", ""),
                          basis=spec["basis"], forbidden=spec["forbidden"],
                          available=("none" if "无独立 CLI" in spec["op"] or
                                     "无现成 CLI" in spec.get("alt", "") or
                                     "不排工单" in spec["op"] else "yes")),
            accept=dict(line="%s 达到 %s（%s）" % (key, it.get("thr"), it.get("unit")),
                        must_not_worsen=["%s=%s" % (g, gate[g].get("value")) for g in guard]),
            priority=None,
        )
        val, thr = it.get("value"), it.get("thr")
        if isinstance(val, (int, float)) and isinstance(thr, (int, float)):
            o["gap"] = round(float(val) - float(thr), 4)
        if extra:
            o.update(extra)
        if locate:
            o["locate"] = locate
        o["title"] = title_prefix or ("%s（读数 %s，线 %s）" % (spec["label"], val, thr))
        # 适配区豁免
        y = (locate or {}).get("y")
        if y and bands:
            for lo, hi, nm in bands:
                if float(y[0]) < hi and float(y[1]) > lo:
                    o["exempt"] = dict(kind="已声明的必要适配区", name=nm,
                                       basis="authority.json:adaptation.mask（y %.3f–%.3f 与声明带 "
                                             "%.3f–%.3f 相交）" % (y[0], y[1], lo, hi))
                    break
        pri = 1 if st == "HARD" and verdict == "VERIFIED" else (
            2 if st == "HARD" else 3)
        if priority_hint is not None:
            pri = priority_hint
        o["priority"] = pri
        size = ((locate or {}).get("tris") or 0, (locate or {}).get("verts") or 0,
                float((extra or {}).get("area_cm2") or 0.0))
        orders.append((o, size))
        return o

    # ---- 1) 逐块工单：源相对浮空（+ 一条面积汇总）
    m10 = fid.get("M10", {}).get("tpose", {}) or {}
    fd = m10.get("float_defect") or {}
    for bi, b in enumerate(fd.get("blocks", []) or []):
        k = "m10_float_defect_mm"
        it = gate.get(k) or {}
        yr = b.get("y_range_m") or [None, None]
        pts = [[0.0, float(yr[0]), 0.0], [0.0, float(yr[1]), 0.0]] if yr[0] is not None else []
        bb, c, y = bbox_of(pts)
        lo = dict(table="M10.tpose.float_defect.blocks[%d]" % bi, bbox=bb, y=y,
                  side="双侧" if b.get("avg_x") is None else side_of([b.get("avg_x")]),
                  components=None, verts=b.get("n_verts"), tris=b.get("n_tris"),
                  points=pts, detail=dict(area_cm2=b.get("area_cm2"),
                                          defect_med_mm=b.get("defect_med_mm"),
                                          defect_max_mm=b.get("defect_max_mm"),
                                          d_src_med_mm=b.get("d_src_med_mm"),
                                          d_prod_med_mm=b.get("d_prod_med_mm")))
        part = part_of(y[0] if y else None, "")
        med = float(b.get("defect_med_mm") or 0)
        hard_mm = float(fid.get("thresholds", {}).get("float_defect_hard", 20.0))
        sev = "HARD" if med > hard_mm else ("REVIEW" if med > 10.0 else "PASS")
        o = add(k, it, extra=dict(area_cm2=b.get("area_cm2"), block_index=bi),
                locate=lo, severity=sev,
                title_prefix="%s源相对浮空（块%d：%.2f cm² / %d v，defect 中位 %.2f mm，"
                             "源 d_src %.2f → 产物 %.2f mm）"
                             % (part, bi, float(b.get("area_cm2") or 0), int(b.get("n_verts") or 0),
                                med, float(b.get("d_src_med_mm") or 0),
                                float(b.get("d_prod_med_mm") or 0)))
        o["reading"], o["unit"] = round(med, 3), "mm"
        o["target"] = 10.0
        o["gap"] = round(med - 10.0, 3)
        o["accept"]["line"] = ("该块 defect 中位 ≤10.0 mm（当前 %.2f；源 d_src %.2f mm → 产物应落回"
                                " %.2f mm 附近）；块面积 %.2f cm²"
                                % (med, float(b.get("d_src_med_mm") or 0),
                                   float(b.get("d_src_med_mm") or 0) + 10.0,
                                   float(b.get("area_cm2") or 0)))
    if fd and (gate.get("m10_float_defect_cm2", {}).get("status") in ("HARD", "REVIEW")):
        it2 = gate["m10_float_defect_cm2"]
        blocks = fd.get("blocks") or []
        lo = dict(table="M10.tpose.float_defect（汇总）", bbox=None, y=None, side="—",
                  components=None, verts=fd.get("defect_verts"), tris=None, points=[],
                  detail=dict(block_count=fd.get("block_count"),
                              defect_area_cm2=fd.get("defect_area_cm2"),
                              blocks=[[b.get("n_tris"), b.get("n_verts"), b.get("area_cm2"),
                                       b.get("defect_med_mm"), b.get("y_range_m")] for b in blocks]))
        o = add("m10_float_defect_cm2", it2, extra=dict(area_cm2=fd.get("defect_area_cm2")),
                locate=lo,
                title_prefix="源相对浮空（面积汇总：%d 块 / %.2f cm²，最大块 %.2f cm²）"
                             % (int(fd.get("block_count") or 0),
                                float(fd.get("defect_area_cm2") or 0),
                                float(fd.get("patch_cm2") or 0)))

    # ---- 2) 逐环工单：剖面幅度（只列最差的若干环，其余同算子同验收）
    rings = fid.get("M11", {}).get("rings", []) or []
    rr = [r for r in rings if r.get("amplitude_ratio") is not None]
    top_ring = max(rr, key=lambda r: r["centroid"][1]) if rr else None
    band_lo, band_hi = 1.0 / 1.1, 1.1
    bad = [r for r in rr
           if not (band_lo <= float(r["amplitude_ratio"]) <= band_hi)]
    bad.sort(key=lambda r: -abs(float(r["amplitude_ratio"]) - 1.0))
    keep = bad[:RING_CAP]
    if top_ring is not None and top_ring in bad and top_ring not in keep:
        keep = keep[:RING_CAP - 1] + [top_ring]
    dropped_rings = len(bad) - len(keep)
    for r in keep:
        ratio = float(r["amplitude_ratio"])
        is_cuff = (top_ring is r)
        if is_cuff and "sock" in name.lower():
            part = "袜口"
        elif is_cuff:
            part = "领口" if r["centroid"][1] > 1.1 else "下摆"
        else:
            part = part_of(r["centroid"][1], "")
        p = r["centroid"]
        bb, c, y = bbox_of([p, p])
        lo = dict(table="M11.rings", bbox=bb, y=y, side=side_of([p[0]]), components=None,
                  verts=None, tris=None, points=[p],
                  detail=dict(perim_mm=r.get("perim_mm"), amplitude_ratio=ratio,
                              prod_amp_mm=r.get("prod_amp_mm"), src_amp_mm=r.get("src_amp_mm"),
                              match_cost=r.get("match_cost"), pair_dist_mm=r.get("pair_dist_mm")))
        it = gate.get("m11_ring_amp_ratio", {})
        thr_b = float(it.get("thr") or 1.1)
        hard_b = float(it.get("hard") or 2.2)
        sev = ("HARD" if (ratio > hard_b or ratio < 1.0 / hard_b)
               else ("REVIEW" if (ratio > thr_b or ratio < 1.0 / thr_b) else "PASS"))
        o = add("m11_ring_amp_ratio", it, extra=dict(area_cm2=0.0), locate=lo, severity=sev,
                title_prefix="%s剖面幅度出带（幅度比 %.4f，源 %.2f mm → 产物 %.2f mm，周长 %.0f mm）"
                             % (part, ratio, float(r.get("src_amp_mm") or 0),
                                float(r.get("prod_amp_mm") or 0),
                                float(r.get("perim_mm") or 0)))
        o["reading"], o["unit"] = round(ratio, 4), "ratio"
        o["target"] = "%.4f–%.4f" % (band_lo, band_hi)
        o["gap"] = round(ratio - 1.0, 4)
        o["accept"]["line"] = "该环 amplitude_ratio 回到 %.3f–%.3f（源 %.2f mm → 产物 %.2f mm）" % (
            band_lo, band_hi, float(r.get("src_amp_mm") or 0), float(r.get("src_amp_mm") or 0))
        o["ring_centroid"] = [round(float(v), 4) for v in p]

    # ---- 3) 逐附件工单：刚体性（环状件豁免；只列最差的若干件）
    atts_bad = [a for a in fid.get("M11", {}).get("attachments", []) or []
                if a.get("kind") != "ring"
                and float(a.get("rigid_max_mm") or 0) > float(
                    gate.get("m11_attach_rigid_mm", {}).get("thr") or 0.05)]
    atts_bad.sort(key=lambda a: -float(a.get("rigid_max_mm") or 0))
    dropped_atts = max(0, len(atts_bad) - ATT_CAP)
    for a in atts_bad[:ATT_CAP]:
        p = a.get("centroid") or [0, 0, 0]
        bb, c, y = bbox_of([p, p])
        lo = dict(table="M11.attachments", bbox=bb, y=y, side=side_of([p[0]]),
                  components=[a.get("component")], verts=a.get("verts"), tris=None,
                  points=[p], detail=dict(rigid_max_mm=a.get("rigid_max_mm"), kind=a.get("kind")))
        part = part_of(p[1], a.get("region", ""))
        o = add("m11_attach_rigid_mm", gate.get("m11_attach_rigid_mm", {}),
                extra=dict(area_cm2=0.0), locate=lo,
                severity=("HARD" if float(a.get("rigid_max_mm") or 0) >
                          float(gate.get("m11_attach_rigid_mm", {}).get("hard") or 0.1)
                          else "REVIEW"),
                title_prefix="%s附件刚体性出带（件 %s：%.2f mm，%d v）"
                             % (part, a.get("component"), float(a.get("rigid_max_mm") or 0),
                                int(a.get("verts") or 0)))
        o["component"] = a.get("component")
        o["reading"] = round(float(a.get("rigid_max_mm") or 0), 3)
        o["unit"] = "mm"
        o["target"] = gate.get("m11_attach_rigid_mm", {}).get("thr", 0.05)
        o["gap"] = round(o["reading"] - float(o["target"] or 0.05), 3)
        o["accept"]["line"] = "该件 rigid_max_mm ≤ %s mm（当前 %.3f）" % (o["target"], o["reading"])

    # ---- 4) 新增边界：门禁按总长判，所以只出一条汇总工单，裂缝清单进定位
    m4 = fid.get("M4", {}) or {}
    cracks = m4.get("cracks", []) or []
    if gate.get("new_boundary_mm", {}).get("status") in ("HARD", "REVIEW") and cracks:
        pts = [c.get("centroid") for c in cracks if c.get("centroid")]
        bb, c0, y = bbox_of(pts)
        lo = dict(table="M4.cracks", bbox=bb, y=y,
                  side=side_of([(p or [0])[0] for p in pts]), components=None,
                  verts=None, tris=None, points=pts,
                  detail=dict(cracks=[dict(edges=c.get("edges"), length_mm=c.get("length_mm"),
                                           region=c.get("region"), bbox=c.get("bbox"))
                                      for c in cracks],
                              new_boundary_edges=m4.get("new_boundary_edges"),
                              # B：区分「配对失败」（unpaired，对应关系问题）与「真开口」（prod_only）
                              unpaired_edges=m4.get("new_boundary_unpaired_edges"),
                              unpaired_mm=m4.get("new_boundary_unpaired_mm"),
                              prod_only_edges=m4.get("new_boundary_prod_only_edges"),
                              prod_only_mm=m4.get("new_boundary_prod_only_mm"),
                              source_design_edges=m4.get("source_design_edges")))
        part = part_of(y[0] if y else None, (cracks[0].get("region") or ""))
        # B：区分「配对失败」（unpaired，对应关系问题）与「真开口」（prod_only）；
        # 旧 fidelity.json 没有这两个 key 时写 —，不写 None
        _uq = m4.get("new_boundary_unpaired_edges")
        _po = m4.get("new_boundary_prod_only_edges")
        add("new_boundary_mm", gate.get("new_boundary_mm", {}), extra=dict(area_cm2=0.0),
            locate=lo,
            title_prefix="%s新增边界（%d 处裂缝：%s；合计 %.2f mm；"
                         "配对失败 %s 条 / 产物独有开口 %s 条）"
                         % (part, len(cracks),
                            "、".join("%s 条边/%.2f mm" % (c.get("edges"),
                                                          float(c.get("length_mm") or 0))
                                     for c in cracks),
                            float(m4.get("new_boundary_length_mm") or 0),
                            "—" if _uq is None else _uq,
                            "—" if _po is None else _po))

    # ---- 4b) 可见裂痕：按 tear.gate.layer **集合**出工单
    # 旧口径「flatΔ vs texΔ 二选一」已废：内部折叠不改轮廓（flatΔ≈0）但带自交/分裂/折痕/缝合撕裂，
    # 会被误路由去修贴图。现在 geometry / texture 各出一条，两层都有就**两条**（不许二选一）。
    _tg = ((fid.get("tear") or {}).get("gate") or {})
    _lay = _tg.get("layer")
    if isinstance(_lay, str):            # 旧 json（单值）兼容
        _lay = (["geometry"] if _lay.startswith("几何") else
                ["texture"] if _lay.startswith("贴图") else [])
    _lay = [str(x) for x in (_lay or [])]
    _tev = _tg.get("evidence") or []

    def _sev_of(keys):
        st = "PASS"
        for k in keys:
            s = (gate.get(k) or {}).get("status")
            if s == "HARD":
                return "HARD"
            if s == "REVIEW":
                st = "REVIEW"
        return st

    if "geometry" in _lay:
        _trig = [e for e in _tev if e.get("triggered") is True]
        if not _trig:                    # 旧 json 没有 evidence：退回 gate 状态
            _trig = [dict(evidence=k, gate_key=k, value=gate[k].get("value"),
                          thr=gate[k].get("thr"), unit=gate[k].get("unit"))
                     for k in ("tear_flat_delta_px", "new_selfint_pairs", "new_flip_tris",
                               "component_split", "crease_new_length_mm", "seam_tear_mm")
                     if (gate.get(k) or {}).get("status") in ("HARD", "REVIEW")]
        # 严重度：**以完整门禁表（gate）为准**（tear.gate 自算的 layer_severity 只看得见 M12/M13/G3
        # 那几条 items，M9/M4 的状态在 fidelity.json:gate 里，不能拿它定级）
        _sg = _sev_of([e.get("gate_key") for e in _trig if e.get("gate_key")])
        if _sg == "PASS":
            _sg = ((_tg.get("layer_severity") or {}).get("geometry") or "REVIEW")
        if _sg == "PASS":
            _sg = "REVIEW"
        _prim = next((e for e in _trig if e.get("gate_key") == "tear_flat_delta_px"),
                     _trig[0] if _trig else dict(value=None, thr=None, unit="px"))
        _pts, _regs, _dett = loc_tear(fid, "tear_geometry")
        _bb, _cy, _y = bbox_of(_pts)
        _lo = dict(table="tear（M12/M9/M13/G3/M4 证据合并）", bbox=_bb, y=_y, side="—",
                   components=None, verts=None, tris=None, points=_pts[:10],
                   detail=dict(layer=_lay, layer_text=_tg.get("layer_text"),
                               evidence=_trig, tear=_dett))
        _o = add("tear_geometry",
                 dict(value=_prim.get("value"), thr=_prim.get("thr"), status=_sg,
                      unit=_prim.get("unit"), hard=None),
                 locate=_lo, severity=_sg, extra=dict(evidence=_trig, area_cm2=0.0),
                 title_prefix="可见裂痕 → **几何层**（触发证据 %d 条：%s）"
                              % (len(_trig), "；".join(
                                  "%s=%s%s（线 %s）" % (e.get("evidence"), e.get("value"),
                                                      e.get("unit") or "", e.get("thr"))
                                  for e in _trig) or "无（旧 json 回退）"))
        _o["tear_layer"] = _lay
        _o["evidence"] = _trig

    if "texture" in _lay:
        _thin = gate.get("tear_thin_delta_px") or {}
        _blk = gate.get("tear_block_delta_px") or {}
        _st = _sev_of(["tear_thin_delta_px", "tear_block_delta_px"])
        if _st == "PASS":
            _st = "REVIEW"
        _prim = (_thin if float(_thin.get("value") or 0) >= float(_blk.get("value") or 0)
                 else _blk)
        _pts, _regs, _dett = loc_tear(fid, "tear_texture")
        _bb, _cy, _y = bbox_of(_pts)
        _lo = dict(table="tear.M12.tpose（tex 版增量）", bbox=_bb, y=_y, side="—",
                   components=None, verts=None, tris=None, points=_pts[:10],
                   detail=dict(layer=_lay, thin_delta_px=_thin.get("value"),
                               thin_thr=_thin.get("thr"),
                               block_delta_px=_blk.get("value"),
                               block_thr=_blk.get("thr"), tear=_dett))
        _o = add("tear_texture",
                 dict(value=_prim.get("value"), thr=_prim.get("thr"), status=_st,
                      unit="px", hard=None),
                 locate=_lo, severity=_st,
                 extra=dict(thin_delta_px=_thin.get("value"), block_delta_px=_blk.get("value"),
                            area_cm2=0.0),
                 title_prefix="可见裂痕 → **贴图层**（texΔthin %s px / 线 %s；"
                              "texΔblock %s px / 线 %s）"
                              % (_thin.get("value"), _thin.get("thr"),
                                 _blk.get("value"), _blk.get("thr")))
        _o["tear_layer"] = _lay

    # ---- 5) 其余门禁项：每条一个汇总工单（含热点清单）
    handled = {"m10_float_defect_mm", "m10_float_defect_cm2", "m11_ring_amp_ratio",
               "m11_attach_rigid_mm", "new_boundary_mm",
               "tear_flat_delta_px", "tear_thin_delta_px", "tear_block_delta_px"}
    for key, it in gate.items():
        if key in handled or key in killed:
            continue
        if it.get("status") not in ("HARD", "REVIEW"):
            continue
        fn = LOCATORS.get(key, loc_default)
        pts, regs, detail = fn(fid, key)
        bb, c, y = bbox_of(pts)
        # 区域 → 主体部位（取最频繁的一个）
        part = "全身"
        if regs:
            from collections import Counter
            part = part_of(y[0] if y else None, Counter(regs).most_common(1)[0][0])
        elif y:
            part = part_of(y[0], "")
        if key == "sole_coverage":
            part = "脚部"
        lo = dict(table=detail.get("table"), bbox=bb, y=y,
                  side=side_of([p[0] for p in pts if p]), components=None,
                  verts=None, tris=None, points=pts[:10], detail=detail)
        extra = dict(area_cm2=detail.get("edge", {}).get("over_patch_cm2")
                     if isinstance(detail.get("edge"), dict) else None)
        spec = SPEC.get(key, {})
        o = add(key, it, extra=extra, locate=lo,
                title_prefix="%s%s（读数 %s %s，线 %s%s）"
                             % (part, spec.get("label", key), it.get("value"),
                                it.get("unit") or "", it.get("thr"),
                                "，HARD 线 %s" % it.get("hard") if it.get("hard") is not None else ""))
        # H1：可见裂痕类已改为按 layer 集合出工单（见 4b），此处不再逐键分流

    # ---- 6) UNVERIFIABLE 项（需视觉裁决，不算硬工单）
    unv = []
    v = (auth or {}).get("verdict", {}) or {}
    agg = (auth or {}).get("aggregate", {}) or {}
    # 读数按类映射到 authority.aggregate 的实际字段（读不到就如实写 None）
    AGG_OF = {"skin_front_position": ["skin_front_iou_min", "skin_front_iou_max",
                                      "centroid_dist_px_max"],
              "cloth_color_under_game_light": ["color_mean_abs_cloth_min"],
              "sink_depth_mm": [], "float_gap_mm": [], "split_drift_mm": [],
              "strain_ratio": []}
    for k, val in v.items():
        if str(val).upper() != "UNVERIFIABLE":
            continue
        reading = {f: agg.get(f) for f in AGG_OF.get(k, [])} or None
        unv.append(dict(piece=name, key=k, verdict_power="UNVERIFIABLE",
                        title="%s（authority 判决 UNVERIFIABLE）" % k,
                        reading=reading, reason=(auth or {}).get("reason", {}).get(k, ""),
                        action="需视觉裁决：不进硬工单",
                        basis="authority.json:verdict / reason / aggregate"))

    # ---- 排序 + 去豁免
    live, dead = [], list(exempt)
    for o, size in orders:
        if o.get("exempt"):
            dead.append(dict(kind=o["exempt"]["kind"], key=o["key"], piece=name,
                             title=o["title"], measure=o.get("reading"),
                             basis=o["exempt"]["basis"]))
            continue
        live.append((o, size))
    live.sort(key=lambda t: (t[0]["priority"], -float(t[0].get("area_cm2") or 0),
                             -(t[1][1] or 0), t[0]["key"], t[0]["title"]))
    for i, (o, _sz) in enumerate(live, 1):
        o["id"] = "%s-%02d" % (name, i)
        o["rank"] = i
    notes = []
    if dropped_rings:
        notes.append("另有 %d 个剖面幅度出带的环未列（同算子同验收，仅按 |幅度比−1| 取前 %d；另强制保留口沿环）"
                     % (dropped_rings, RING_CAP))
    if dropped_atts:
        notes.append("另有 %d 个刚体性出带的附件未列（同算子同验收，按 rigid_max 取前 %d）"
                     % (dropped_atts, ATT_CAP))
    return [o for o, _ in live], dead, unv, notes


def summarize(orders, dead, unv):
    hard = [o for o in orders if o["severity"] == "HARD"]
    rev = [o for o in orders if o["severity"] == "REVIEW"]
    return dict(hard=len(hard), review=len(rev), exempt=len(dead), unverifiable=len(unv),
                total=len(orders))


def write_md(res, path):
    L = ["# 修复工单（由 tools/fidelity_fixlist.py 从 fidelity.json 生成）", ""]
    L.append("优先级：1 = HARD 且 VERIFIED > 2 = HARD 且 UNVERIFIABLE > 3 = REVIEW；同级按面积/顶点数降序。")
    L.append("")
    for piece, d in res["pieces"].items():
        s = d["summary"]
        L += ["## %s" % piece, "",
              "HARD %d / REVIEW %d / EXEMPT %d / UNVERIFIABLE %d" %
              (s["hard"], s["review"], s["exempt"], s["unverifiable"]), "",
              "| # | 优先级 | 缺陷类 | 读数 → 目标 | 定位 | 算子 |",
              "|---|---|---|---|---|---|"]
        for o in d["orders"]:
            lo = o.get("locate") or {}
            y = lo.get("y") or ["?", "?"]
            bbx = lo.get("bbox")
            loc = "y %s–%s" % (y[0], y[1]) if y[0] is not None else "—"
            loc += "；%s" % lo.get("side", "")
            if bbx:
                loc += "；bbox %s" % ("×".join("%.2f" % (bbx[1][i] - bbx[0][i]) for i in range(3)))
            if lo.get("verts"):
                loc += "；%sv/%st" % (lo.get("verts"), lo.get("tris") if lo.get("tris") else "—")
            if lo.get("components"):
                loc += "；件 %s" % lo.get("components")
            L.append("| %s | %d | %s | %s %s → %s | %s | %s |"
                     % (o["id"], o["priority"], o["defect"], o["reading"], o.get("unit") or "",
                        o.get("target"), loc, o["operator"]["tool"]))
        L.append("")
        for n in d.get("notes") or []:
            L.append("> %s" % n)
        if d.get("notes"):
            L.append("")
            L += ["**%s（%s，优先级 %d，%s）**" % (o["id"], o["severity"], o["priority"],
                                                  o["verdict_power"]),
                  "- 工单：%s" % o["title"],
                  "- 读数/线/差距：%s / %s / %s %s" % (o["reading"], o.get("target"),
                                                      o.get("gap"), o.get("unit") or ""),
                  "- 定位：%s" % json.dumps(o.get("locate"), ensure_ascii=False)[:600],
                  "- 算子：%s%s" % (o["operator"]["tool"],
                                   ("；替代：" + o["operator"]["alternative"])
                                   if o["operator"]["alternative"] else ""),
                  "- 依据：%s｜禁止：%s" % (o["operator"]["basis"], o["operator"]["forbidden"]),
                  "- 验收：%s；不得劣化：%s" % (o["accept"]["line"],
                                              "、".join(o["accept"]["must_not_worsen"]) or "—"),
                  ""]
        if d["exempt"]:
            L += ["### EXEMPT（不进工单，附依据）", "",
                  "| 类 | 项 | 量 | 依据 |", "|---|---|---|---|"]
            for e in d["exempt"]:
                L.append("| %s | %s | %s | %s |" % (e["kind"], e.get("title"),
                                                    e.get("measure"), e["basis"]))
            L.append("")
        if d["unverifiable"]:
            L += ["### UNVERIFIABLE（需视觉裁决，不进硬工单）", "",
                  "| 项 | 读数（authority.aggregate） | 为何不可判 |", "|---|---|---|"]
            for u in d["unverifiable"]:
                L.append("| %s | %s | %s |" % (u["key"],
                                                json.dumps(u.get("reading"),
                                                           ensure_ascii=False),
                                                (u.get("reason") or "")[:150]))
            L.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


def build(paths, auth_path, out_dir, evidence=None):
    auth = load(auth_path) if (auth_path and os.path.exists(auth_path)) else {}
    ev = {}
    for p in (evidence or []):
        if p and os.path.exists(p):
            try:
                ev[os.path.basename(p)] = load(p)
            except (ValueError, OSError):
                pass
    res = dict(generated_by="tools/fidelity_fixlist.py", inputs=list(paths),
               evidence=sorted(ev), pieces={},
               totals=dict(hard=0, review=0, exempt=0, unverifiable=0, total=0))
    for p in paths:
        fid = load(p)
        name = fid.get("name", os.path.basename(os.path.dirname(p)))
        orders, dead, unv, notes = make_orders(fid, auth, ev)
        # 同名（top / top_rebuilt 都是 "top"）用目录名区分
        key = name
        if key in res["pieces"]:
            key = "%s@%s" % (name, os.path.basename(os.path.dirname(p)))
        for o in orders:
            o["piece"] = key
            o["id"] = o["id"].replace(name, key, 1)
        for e in dead:
            e["piece"] = key
        for u in unv:
            u["piece"] = key
        s = summarize(orders, dead, unv)
        res["pieces"][key] = dict(fid=os.path.abspath(p), summary=s,
                                  orders=orders, exempt=dead, unverifiable=unv,
                                  notes=notes)
        for k in res["totals"]:
            res["totals"][k] += s[k]
    os.makedirs(out_dir, exist_ok=True)
    jp = os.path.join(out_dir, "fixlist.json")
    mp = os.path.join(out_dir, "FIXLIST.md")
    with open(jp, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    write_md(res, mp)
    return res, jp, mp


# ---------------------------------------------------------------------------
# 自测
# ---------------------------------------------------------------------------
def selftest(auth_path, out_dir):
    base = os.path.join(ROOT, "out", "scratch")
    ev = default_evidence()
    cand = [os.path.join(base, "fid_wire", "gate_top", "fidelity.json"),
            os.path.join(base, "fid_wire", "gate_socks", "fidelity.json"),
            os.path.join(base, "fid_wire", "gate_rebuilt", "fidelity.json")]
    cand = [p for p in cand if os.path.exists(p)]
    if len(cand) < 2:
        pat = os.path.join(base, "**", "fidelity.json")
        allf = sorted(glob.glob(pat, recursive=True), key=os.path.getmtime)
        cand = allf[-3:]
    ok = True
    res, jp, mp = build(cand, auth_path, out_dir, ev)
    titles = {}
    for piece, d in res["pieces"].items():
        titles[piece] = [o["title"] for o in d["orders"]]

    def has(piece_kw, sub):
        for k, ts in titles.items():
            if piece_kw in k.lower():
                return any(sub in t for t in ts)
        return False

    chk = []
    for sub in ("脚部拉伸", "脚底覆盖不足", "袜口剖面幅度出带"):
        r = has("sock", sub)
        chk.append((("袜子工单含「%s」" % sub), r))
        ok &= r
    r = has("top", "intra 自交")
    chk.append(("上衣工单含「intra 自交」", r))
    ok &= r

    # 豁免：上衣绝对浮空 71.994 不进工单
    top = next((d for k, d in res["pieces"].items() if k.lower().startswith("top")), None)
    ex_keys = [e.get("key") for e in (top or {}).get("exempt", [])]
    r = ("m10_float_absolute_hint_cm2" in ex_keys and
         not any(o["key"] == "m10_float_absolute_hint_cm2" for o in (top or {}).get("orders", [])))
    chk.append(("上衣绝对浮空 71.994 标 EXEMPT 不进工单", r))
    ok &= r
    sock = next((d for k, d in res["pieces"].items() if "sock" in k.lower()), None)
    inter = [e for e in (sock or {}).get("exempt", []) if e.get("kind") == "件间设计交叉"]
    r = bool(inter) and int(inter[0].get("measure") or 0) == 297
    chk.append(("袜子件间 297 对交叉标 EXEMPT", r))
    ok &= r

    # 反例：把 intra 自交改成 0，工单应消失
    if top is not None:
        src = top["fid"]
        d = load(src)
        d["M9"]["selfint"]["intra_component"]["new_pairs"] = 0
        g = gate_map(d)
        if "new_selfint_pairs" in g:
            g["new_selfint_pairs"]["value"] = 0
            g["new_selfint_pairs"]["status"] = "PASS"
        tmp = os.path.join(out_dir, "_neg_fid.json")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        res2, _, _ = build([tmp], auth_path, os.path.join(out_dir, "_neg"), ev)
        gone = not any(o["key"] == "new_selfint_pairs"
                       for d2 in res2["pieces"].values() for o in d2["orders"])
        chk.append(("反例：intra 自交改 0 后该工单消失", gone))
        ok &= gone

    print("\n== 自测 ==")
    for n, r in chk:
        print("  [%s] %s" % ("OK" if r else "FAIL", n))
    print("  => %s" % ("PASS" if ok else "FAIL"))
    return ok, res, jp, mp


def default_evidence():
    return [os.path.join(ROOT, "out", "scratch", "fid_body", "b2_float_src.json")]


def main():
    ap = argparse.ArgumentParser(description="源忠实门禁 → 修复工单")
    ap.add_argument("--fid", action="append", default=[], help="fidelity.json（可多次）")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--authority", default="out/scratch/fid_authority/authority.json")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--evidence", action="append", default=[],
                    help="豁免判定用外部证据 json（默认 b2_float_src.json）")
    a = ap.parse_args()
    auth = a.authority if os.path.isabs(a.authority) else os.path.join(ROOT, a.authority)
    if a.selftest:
        od = a.out_dir or os.path.join(ROOT, "out", "scratch", "fid_wire", "fixlist_selftest")
        od = od if os.path.isabs(od) else os.path.join(ROOT, od)
        ok, res, jp, mp = selftest(auth, od)
        print("OUT>", jp)
        print("OUT>", mp)
        sys.exit(0 if ok else 1)
    if not a.fid:
        ap.error("需要 --fid 或 --selftest")
    paths = [p if os.path.isabs(p) else os.path.join(ROOT, p) for p in a.fid]
    out_dir = a.out_dir or os.path.dirname(paths[0])
    out_dir = out_dir if os.path.isabs(out_dir) else os.path.join(ROOT, out_dir)
    res, jp, mp = build(paths, auth, out_dir,
                        [x if os.path.isabs(x) else os.path.join(ROOT, x)
                         for x in (a.evidence or default_evidence())])
    t = res["totals"]
    for piece, d in res["pieces"].items():
        s = d["summary"]
        print("%-14s HARD %d / REVIEW %d / EXEMPT %d / UNVERIFIABLE %d"
              % (piece, s["hard"], s["review"], s["exempt"], s["unverifiable"]))
    print("合计：HARD 工单 %d 条 / REVIEW %d 条 / EXEMPT %d 条 / UNVERIFIABLE %d 条"
          % (t["hard"], t["review"], t["exempt"], t["unverifiable"]))
    print("OUT>", jp)
    print("OUT>", mp)


if __name__ == "__main__":
    main()
