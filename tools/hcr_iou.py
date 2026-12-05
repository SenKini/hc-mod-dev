# -*- coding: utf-8 -*-
"""轮廓对表（位置 / 形状 / 贴图 三判据）：游戏内 solo（缺则 on/off）差分掩膜 与 离线按真值件出图的件掩膜 逐件比。

  python tools/hcr_iou.py check --truth work/probe --kernel work/kernel --out work/iou

真值侧（work/probe）：
  on/<id>.json / off/<id>.json                  运行时快照（相机矩阵、逐 renderer 的 skinnedVerticesWorld）
  on/<id>_solo_on.png / off/<id>_solo_off.png   差分优先用这套：只留目标件+素体+头部基础网格，
                                                默认内衣/刘海全关，消除同色件与遮挡层污染
  on/<id>_on.png / off/<id>_off.png             solo 缺任一张时退回这套
  以上 PNG 都是件区裁剪图，尺寸见 JSON 的 `crop:{x,y,w,h,w0,h0}`；读图后按 `crop` 贴回原画布，
  坐标判据与离线渲染仍按原画布（w0×h0）算。

离线侧：
  <kernel>/truth-<id>.json           按 (bundle, prefab) 对齐到该真值件的内核快照
  出图走 `tools.preview_truth.render_item`：快照缺的三角形/顶点按 `source.bundle` 补齐；几何优先用
  探针 on 的 `skinnedVerticesWorld`（角色空间、与截图同一帧）；相机用真值
  `worldToCameraMatrix / projectionMatrix / pixelRect`；画布用原画布尺寸（`crop.w0/h0`，无 crop 时即截图尺寸）。
  贴图对比再按 `source.bundle` 补 uv0 与贴图像素，出同一机位的 albedo 图。

差分掩膜：on/off 三通道差的最大值 > --threshold（默认 8/255）。用 RGB 最大值而不是灰度，
因为白上衣与皮肤的亮度几乎相同，灰度差会把大片件像素丢掉。

验收口径（用户口径：只认位置、形状、贴图三项一致；渲染风格——描边宽度、光照、AA、BodyMask
挖空身体——不算不合格）。逐件输出三项各自的读数与 PASS/FAIL/UNVERIFIABLE，三项都 PASS 才 PASS：

  position  |dx|,|dy| <= 3 px 且 w/w_t、h/h_t ∈ [0.97,1.03]；dx,dy 是离线掩膜包围盒中心
            减真值包围盒中心。硬判据，抓挂点/整体偏移。
  shape     描边归一（两边各膨胀 1 px）后 IoU_stroke >= 0.95，且对称边界距离 p95 <= 2 px
            （两侧掩膜各取 1 px 轮廓点，逐点量到对方轮廓的欧氏距离，合并取 p95；用轮廓而不是
            "缺失/多出像素"，是因为后者把成片缺块的深度算成形状差）。BodyMask 挖空/素体遮挡造成
            的缺/多块不算形状错：标 `--allow-hidden-body <ids>` 的件，把"实心缺/多块"（厚 >=
            3 px 且面积 >= 0.2% 件面积）连同两侧 3 px 环带从两边一并剔除后重算，剔除清单写进
            `hiddenBody` 字段留证；未标注的件不剔除。
  texture   材质槽名→贴图槽名映射、贴图名与尺寸 必须一致（颜色槽不一致直接 FAIL 并列出差异槽），
            交集内逐件色度差 RMS <= 12/255。色度 = 每像素 (R,G,B)/(R+G+B)，先按件取均值再按
            像素加权；用户口径明确"光照不限"，游戏截图带 toon 光照/AO/描边，逐像素 RGB 差主要
            来自光照，比色度等于去掉逐像素亮度、只留贴图落点与色相。光照槽（`_Lamp`/材质帽/
            法线）与描边材质（`*_line*`/`*outline*`）只记 `annotated` 不判。离线 albedo 只拿到
            颜色掩膜（`_*mask`/`_md_*` 槽）的件，最终颜色由运行时合成，颜色项记 UNVERIFIABLE。
            运行时 RenderTexture 槽（名称为空）只比尺寸、记 runtimeComposed；kernel 记
            `<missing>` 的槽是包内没有的外部共享贴图，记 externalShared、不计入不一致。

三项通用的降噪（都写进 report 的 `cleanup`）：低于噪点门限（max(30 px, 0.1% 件面积)）的
孤立缺失/多出连通域记抖动/AA 噪点，从对应掩膜剔除后再算位置与形状；原始（未清理）读数同时
保留在 `raw` 里备复核。

头发件（`DYNAMIC_SITES`）：静置位形（内核快照 source.pos=rest 的出图）与游戏位形最佳对齐残差
> REST_ALIGN_PX 时，位置按探针当帧几何照判，形状与贴图记 UNVERIFIABLE，证据写 `dynamicBone`。

诊断（`report.json` 的 `diagnosis`）：把偏差拆成整体平移 / 1–3 px 外扩腐蚀 / 结构残差，
分别量化 IoU 与像素占比（保留原口径）。

退出码：0 全部 PASS / 1 有 FAIL / 2 无真值（或没有 FAIL 但存在 UNVERIFIABLE）。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys

import numpy as np
from PIL import Image

try:  # 平移搜索与形态学用；缺 scipy 时退回纯 numpy 实现（精度相同，速度慢）
    from scipy.signal import fftconvolve
    from scipy.ndimage import binary_dilation as _dilate, binary_erosion as _erode
    from scipy.ndimage import distance_transform_edt as _edt, label as _label
except Exception:  # pragma: no cover - 环境里通常有 scipy
    fftconvolve = _dilate = _erode = _edt = _label = None

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# --------------------------------------------------------------------------- 判据常量
POS_SHIFT_PX = 3.0        # |dx|,|dy| 上限：包围盒中心差（px）
POS_SIZE_MIN = 0.97       # w/w_t、h/h_t 下限
POS_SIZE_MAX = 1.03       # 上限
STROKE_NORM_PX = 1        # 描边归一：两边各膨胀 1 px 后再求交并
SHAPE_IOU_MIN = 0.95      # IoU_stroke 下限
SHAPE_EDGE_P95_PX = 2.0   # 对称边界距离 p95 上限（px）
TEX_RMS_MAX = 12.0        # 交集内颜色 RMS 上限（0–255 刻度，即 12/255）
TEX_EDGE_ERODE_PX = 1     # 颜色 RMS 排除边缘 1 px
NOISE_MIN_PX = 30         # 噪点门限下限（连通域面积，px）
NOISE_AREA_FRAC = 0.001   # 噪点门限：件面积的 0.1%
CHUNK_THICK_PX = 3        # 实心缺/多块的最小厚度（px）
CHUNK_AREA_FRAC = 0.002   # 实心缺/多块的最小面积：件面积的 0.2%
CHUNK_BAND_PX = 3         # 剔除实心块时一并剔除的两侧环带（px）
REST_ALIGN_PX = 2         # 静置位形与游戏位形可比的最大对齐残差；超过即不可比
DYNAMIC_SITES = ("hair",)  # 动态骨（头发）件
DIFF_THRESHOLD = 8
SAMPLE = (200, 40, 40)
EXIT_PASS, EXIT_FAIL, EXIT_UNVERIFIABLE = 0, 1, 2

CLASS_SITE = {"cloth": "cloth", "accessory": "acc", "acc": "acc", "hair": "hair",
              "shoes": "shoes", "shoe": "shoes", "body": "body", "head": "head"}
CATEGORY_SITE = {"co_top": "cloth", "co_shoes": "shoes", "ao_head": "acc",
                 "bo_hair_f": "hair", "bo_hair_b": "hair", "bo_head": "body"}

RT_SUFFIX = " (Instance)"
KERNEL_MISSING = "<missing>"
# 贴图槽分类：颜色槽（严格比）/ 光照槽（比但不判，用户口径"光照不限"）/ 描边材质（渲染风格）
COLOR_SLOTS = {"_Main_texture", "_Create_main_texture", "_Create_jm_main_skin_head",
               "_Main_color_mask", "_Hair_color_mask", "_Detail_mask_01", "_Detail_mask_02",
               "_BaseMap", "_md_01", "_md_02", "_Texture2", "_liquidmask"}
LIGHT_SLOTS = {"_Lamp", "_Mat_cap_01", "_Mat_cap_02", "_Mat_cap_03", "_Matcap_mask",
               "_Highlight_texture", "_shadematcap", "_Normal", "_Normal_map",
               "_DetailNormal", "_texcoord", "unity_Lightmaps", "unity_LightmapsInd",
               "unity_ShadowMasks", "_AnimationMask"}


def _slot_class(material, prop):
    name = str(material or "").lower()
    if "line" in name or "outline" in name:
        return "outline"
    if prop in LIGHT_SLOTS:
        return "lighting"
    if prop in COLOR_SLOTS:
        return "color"
    return "aux"


def write_json(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    return path


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# --------------------------------------------------------------------------- 掩膜
def truth_crop(doc):
    """真值 JSON 的 `crop` -> (x, y, w, h, w0, h0)（左上原点）；没有就返回 None。

    x/y/w/h 是件区裁剪框，w0/h0 是原画布尺寸。坐标判据、渲染尺寸都按原画布算，
    所以裁剪图只影响读图，不影响算法。
    """
    c = doc.get("crop")
    if not isinstance(c, dict):
        return None
    try:
        x, y, w, h = [int(c[k]) for k in ("x", "y", "w", "h")]
        w0, h0 = [int(c[k]) for k in ("w0", "h0")]
    except (KeyError, TypeError, ValueError):
        raise ValueError("crop 字段不全或不是整数：%r" % (c,))
    if (w <= 0 or h <= 0 or w0 <= 0 or h0 <= 0
            or x < 0 or y < 0 or x + w > w0 or y + h > h0):
        raise ValueError("crop 越界：%r（画布 %dx%d）" % (c, w0, h0))
    return (x, y, w, h, w0, h0)


def truth_image(path, crop):
    """读真值截图 -> 原画布坐标系下的 RGB 数组（int16）。

    有 crop 时把裁剪图贴回 (x, y)，其余像素补 0：真值图的像素值原样保留，
    只是坐标回到原画布，位置与尺寸判据与裁剪前一致。
    """
    im = Image.open(path).convert("RGB")
    if crop is None:
        return np.asarray(im, np.int16)
    x, y, w, h, w0, h0 = crop
    if im.size != (w, h):
        raise ValueError("%s 尺寸 %dx%d 与 crop %dx%d 不符"
                         % (os.path.basename(path), im.size[0], im.size[1], w, h))
    full = np.zeros((h0, w0, 3), np.int16)
    full[y:y + h, x:x + w] = np.asarray(im, np.int16)
    return full


def truth_mask(on_png, off_png, threshold, crop=None):
    """游戏内差分掩膜：三通道 |Δ| 的最大值 > threshold；坐标按原画布。"""
    a = truth_image(on_png, crop)
    b = truth_image(off_png, crop)
    if a.shape != b.shape:
        raise ValueError("on/off 截图尺寸不同（%dx%d vs %dx%d）"
                         % (a.shape[1], a.shape[0], b.shape[1], b.shape[0]))
    diff = np.abs(a - b).max(axis=2)
    return diff > int(threshold), (a.shape[1], a.shape[0])


def bbox(mask):
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]


def bbox_center(box):
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def bbox_size(box):
    return (box[2] - box[0] + 1, box[3] - box[1] + 1)


def iou(a, b):
    union = int(np.logical_or(a, b).sum())
    return None if union == 0 else float(np.logical_and(a, b).sum()) / float(union)


def _shift(mask, dx, dy):
    """平移布尔掩膜；dx>0 右移、dy>0 下移，移出画布的部分丢弃。"""
    out = np.roll(np.roll(mask, int(dy), axis=0), int(dx), axis=1)
    h, w = mask.shape
    if dy > 0:
        out[:dy, :] = False
    elif dy < 0:
        out[dy:, :] = False
    if dx > 0:
        out[:, :dx] = False
    elif dx < 0:
        out[:, dx:] = False
    return out


def _iou_px(inter, na, nb):
    union = na + nb - inter
    return None if union == 0 else float(inter) / float(union)


def best_translation(a, b, radius=64):
    """在 ±radius px 内搜使 IoU 最大的平移 (dx,dy)：返回 (IoU, dx, dy)，dx>0 右移、dy>0 下移。"""
    na, nb = int(a.sum()), int(b.sum())
    if na == 0 or nb == 0:
        return None, 0, 0
    best = [int(np.logical_and(a, b).sum()), 0, 0]
    if fftconvolve is not None:
        corr = fftconvolve(a.astype(np.float32), b[::-1, ::-1].astype(np.float32), mode="full")
        h, w = a.shape
        cy, cx = h - 1, w - 1
        sub = corr[cy - radius:cy + radius + 1, cx - radius:cx + radius + 1]
        top = float(np.round(sub.max()))
        ties = np.argwhere(np.abs(sub - top) < 0.5)
        if ties.size:
            dy, dx = min(((int(t[0] - radius), int(t[1] - radius)) for t in ties),
                         key=lambda p: abs(p[0]) + abs(p[1]))
            best = [int(top), dx, dy]
    else:  # 先 4 px 粗搜再 ±4 px 细搜
        h, w = a.shape

        def inter_at(dy, dx):
            y0, y1 = max(0, dy), min(h, h + dy)
            x0, x1 = max(0, dx), min(w, w + dx)
            return int(np.logical_and(a[y0:y1, x0:x1],
                                      b[y0 - dy:y1 - dy, x0 - dx:x1 - dx]).sum())

        for dy in range(-radius, radius + 1, 4):
            for dx in range(-radius, radius + 1, 4):
                s = inter_at(dy, dx)
                if s > best[0]:
                    best = [s, dx, dy]
        bx, by = best[1], best[2]
        for dy in range(by - 4, by + 5):
            for dx in range(bx - 4, bx + 5):
                if abs(dx) > radius or abs(dy) > radius:
                    continue
                s = inter_at(dx, dy)
                if s > best[0]:
                    best = [s, dx, dy]
    # 用真实逻辑与复核 FFT 取整误差
    inter = int(np.logical_and(a, _shift(b, best[1], best[2])).sum())
    return _iou_px(inter, na, nb), best[1], best[2]


def _grow(mask, r):
    """r 次 4 邻域膨胀（纯 numpy 后备）。"""
    out = mask.copy()
    for _ in range(r):
        p = np.pad(out, 1)
        out = (p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:] | p[1:-1, 1:-1])
    return out


def _shrink(mask, r):
    out = mask.copy()
    for _ in range(r):
        p = np.pad(out, 1, constant_values=True)
        out = (p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:] & p[1:-1, 1:-1])
    return out


def dilate(mask, r):
    return _dilate(mask, iterations=r) if _dilate is not None else _grow(mask, r)


def erode(mask, r):
    return _erode(mask, iterations=r) if _erode is not None else _shrink(mask, r)


def _components(mask):
    """连通域：返回 (labels, [每块像素数]，下标 0 是背景)。"""
    if _label is None:
        return None, []
    lab, n = _label(mask)
    counts = np.bincount(lab.ravel(), minlength=n + 1)
    return lab, counts


def _thickness(comp):
    """连通域的"厚度"：域内到最近域外像素的最大欧氏距离（px）。"""
    if _edt is None:
        return 0.0
    return float(_edt(comp).max())


def mismatch_cleanup(tmask, vmask, allow_hidden_body, truth_px):
    """按判据口径清理两边的掩膜：实心缺/多块（仅标注件）+ 抖动/AA 噪点。

    返回 (t2, v2, info)。info 里记噪点门限、噪点面积、实心块清单与剔除面积，供 report 留证。
    """
    t = tmask.copy()
    v = vmask.copy()
    item_px = max(1, int(min(truth_px, int(vmask.sum()) or truth_px)))
    noise_floor = max(NOISE_MIN_PX, int(round(NOISE_AREA_FRAC * item_px)))
    chunk_area = max(NOISE_MIN_PX, int(round(CHUNK_AREA_FRAC * item_px)))
    info = {"noise": {"floorPx": noise_floor, "areaFrac": NOISE_AREA_FRAC,
                      "minPx": NOISE_MIN_PX, "removedPx": 0, "components": 0},
            "hiddenBody": {"allowed": bool(allow_hidden_body), "applied": False,
                           "chunkMinThicknessPx": CHUNK_THICK_PX,
                           "chunkMinAreaPx": chunk_area,
                           "bandPx": CHUNK_BAND_PX, "chunks": [], "removedPx": 0}}

    chunks = []
    chunk_union = np.zeros(t.shape, bool)
    for side, only in (("offlineMissing", t & ~v), ("offlineExtra", v & ~t)):
        lab, counts = _components(only)
        if lab is None:
            break
        for k in range(1, len(counts)):
            area = int(counts[k])
            if area < chunk_area:
                continue
            comp = lab == k
            thick = _thickness(comp)
            if thick < CHUNK_THICK_PX:
                continue
            box = bbox(comp)
            chunks.append({"side": side, "px": area, "thicknessPx": round(thick, 2),
                           "bbox": box, "center": [round(c, 1) for c in bbox_center(box)]})
            chunk_union |= comp
    info["hiddenBody"]["chunks"] = chunks
    if chunks and allow_hidden_body:
        band = dilate(chunk_union, CHUNK_BAND_PX)
        removed = int(np.logical_xor(t, t & ~band).sum()) + int(
            np.logical_xor(v, v & ~band).sum())
        t &= ~band
        v &= ~band
        info["hiddenBody"]["applied"] = True
        info["hiddenBody"]["removedPx"] = int(int(chunk_union.sum()) + removed)
        info["hiddenBody"]["removedBySidePx"] = {
            "offlineMissingOrExtra": int(chunk_union.sum()),
            "bandAroundChunks": int(removed)}

    nl, nc = _components(t & ~v)
    if nl is not None:
        drop = np.zeros(t.shape, bool)
        for k in range(1, len(nc)):
            if int(nc[k]) < noise_floor:
                drop |= nl == k
        info["noise"]["removedPx"] += int(drop.sum())
        info["noise"]["components"] += int(sum(1 for k in range(1, len(nc))
                                               if 0 < nc[k] < noise_floor))
        t &= ~drop
    nl, nc = _components(v & ~t)
    if nl is not None:
        drop = np.zeros(v.shape, bool)
        for k in range(1, len(nc)):
            if int(nc[k]) < noise_floor:
                drop |= nl == k
        info["noise"]["removedPx"] += int(drop.sum())
        info["noise"]["components"] += int(sum(1 for k in range(1, len(nc))
                                               if 0 < nc[k] < noise_floor))
        v &= ~drop
    return t, v, info


# --------------------------------------------------------------------------- 位置 / 形状
def position_metrics(tmask, vmask):
    """包围盒中心差与尺寸比；不判档。"""
    bt, bv = bbox(tmask), bbox(vmask)
    if bt is None or bv is None:
        return None
    ct, cv = bbox_center(bt), bbox_center(bv)
    wt, ht = bbox_size(bt)
    wv, hv = bbox_size(bv)
    return {"dxPx": round(cv[0] - ct[0], 2), "dyPx": round(cv[1] - ct[1], 2),
            "sizeRatio": {"w": round(wv / float(wt), 4), "h": round(hv / float(ht), 4)},
            "truthBbox": bt, "viewBbox": bv,
            "truthCenter": [round(c, 2) for c in ct],
            "viewCenter": [round(c, 2) for c in cv],
            "truthSize": [wt, ht], "viewSize": [wv, hv]}


def grade_position(rec):
    if rec is None:
        return "UNVERIFIABLE", "掩膜为空，包围盒算不出"
    dx, dy = abs(rec["dxPx"]), abs(rec["dyPx"])
    sw, sh = rec["sizeRatio"]["w"], rec["sizeRatio"]["h"]
    ok = (dx <= POS_SHIFT_PX and dy <= POS_SHIFT_PX
          and POS_SIZE_MIN <= sw <= POS_SIZE_MAX and POS_SIZE_MIN <= sh <= POS_SIZE_MAX)
    txt = ("包围盒中心差 (%+.1f,%+.1f) px（限 ≤%.1f），尺寸比 (%.4f,%.4f)（限 %.2f–%.2f）"
           % (rec["dxPx"], rec["dyPx"], POS_SHIFT_PX, sw, sh, POS_SIZE_MIN, POS_SIZE_MAX))
    return ("PASS" if ok else "FAIL"), txt


def residual_components(tmask, vmask, min_px):
    """清理后仍对不上的缺/多块（面积 >= 门限）：位置、厚度、最深距离，作为形状 FAIL 的证据。"""
    if _label is None:
        return []
    out = []
    for side, mask, other in (("gameOnly", tmask & ~vmask, vmask),
                              ("offlineOnly", vmask & ~tmask, tmask)):
        lab, counts = _components(mask)
        if lab is None:
            continue
        dist = _edt(~other) if _edt is not None else None
        for k in range(1, len(counts)):
            px = int(counts[k])
            if px < min_px:
                continue
            comp = lab == k
            box = bbox(comp)
            out.append({"side": side, "pixels": px,
                        "thicknessPx": round(_thickness(comp), 2),
                        "bbox": box,
                        "center": [round(c, 1) for c in bbox_center(box)],
                        "maxDistToOtherPx": None if dist is None else round(
                            float(dist[comp].max()), 2)})
    out.sort(key=lambda r: -r["pixels"])
    return out


def _boundary(mask):
    return mask & ~erode(mask, 1)


def shape_metrics(tmask, vmask):
    """描边归一后的 IoU 与对称边界距离 p95。

    对称边界距离：取两侧掩膜的 1 px 轮廓点，逐点量到对方轮廓的欧氏距离，合并取 p95（px）。
    用轮廓而不是"缺失/多出像素"：后者把成片缺块的深度当成形状差，而用户口径只关心轮廓。
    """
    if not tmask.any() or not vmask.any():
        return None
    iou_stroke = iou(dilate(tmask, STROKE_NORM_PX), dilate(vmask, STROKE_NORM_PX))
    if _edt is None:
        return {"iouStroke": None if iou_stroke is None else round(iou_stroke, 6),
                "edgeP95Px": None, "edgeP99Px": None, "edgeMaxPx": None,
                "edgeMeanPx": None, "mismatchPx": None,
                "reason": "缺 scipy.ndimage，边界距离算不出"}
    bt, bv = _boundary(tmask), _boundary(vmask)
    d = np.concatenate([_edt(~bv)[bt], _edt(~bt)[bv]])
    only_t = tmask & ~vmask
    only_v = vmask & ~tmask
    return {"iouStroke": None if iou_stroke is None else round(iou_stroke, 6),
            "edgeP95Px": 0.0 if len(d) == 0 else round(float(np.percentile(d, 95)), 2),
            "edgeP99Px": 0.0 if len(d) == 0 else round(float(np.percentile(d, 99)), 2),
            "edgeMaxPx": 0.0 if len(d) == 0 else round(float(d.max()), 2),
            "edgeMeanPx": 0.0 if len(d) == 0 else round(float(d.mean()), 2),
            "boundaryPx": int(len(d)),
            "mismatchPx": int(only_t.sum() + only_v.sum())}


def grade_shape(rec):
    if rec is None or rec.get("iouStroke") is None:
        return "UNVERIFIABLE", "掩膜为空或边界距离算不出"
    p95 = rec.get("edgeP95Px")
    if p95 is None:
        return "UNVERIFIABLE", "缺 scipy.ndimage，边界距离算不出"
    ok = rec["iouStroke"] >= SHAPE_IOU_MIN and p95 <= SHAPE_EDGE_P95_PX
    txt = ("描边归一（各膨胀 %d px）后 IoU_stroke %.4f（限 ≥%.2f），对称边界距离 p95 %.2f px"
           "（限 ≤%.1f）；缺失/多出 %d px、轮廓点 %d、最远 %.2f px"
           % (STROKE_NORM_PX, rec["iouStroke"], SHAPE_IOU_MIN, p95, SHAPE_EDGE_P95_PX,
              rec.get("mismatchPx") or 0, rec.get("boundaryPx") or 0,
              rec.get("edgeMaxPx") or 0.0))
    return ("PASS" if ok else "FAIL"), txt


# --------------------------------------------------------------------------- 贴图
def _norm_mat(name):
    return str(name or "").replace(RT_SUFFIX, "").strip()


def texture_tables(doc, runtime_side):
    """材质槽 → 贴图槽 → (贴图名, 宽, 高)。runtime_side 读 properties（type=Texture），
    kernel 侧读 properties.texenv（值可能是名字或 `<missing>`）。"""
    mats = {}
    for m in doc.get("materials") or []:
        name = _norm_mat(m.get("name"))
        props = {}
        if runtime_side:
            for k, v in (m.get("properties") or {}).items():
                if isinstance(v, dict) and str(v.get("type") or "").lower() == "texture":
                    props[k] = v.get("value")
        else:
            for k, v in ((m.get("properties") or {}).get("texenv") or {}).items():
                props[k] = v if isinstance(v, str) else None
        mats.setdefault(name, {}).update(
            {k: v for k, v in props.items() if v or k not in mats.get(name, {})})
    tex = {}
    for t in doc.get("textures") or []:
        key = (_norm_mat(t.get("materialName")), t.get("property"))
        tex[key] = {"name": t.get("name"), "width": t.get("width"), "height": t.get("height"),
                    "class": t.get("class")}
    return mats, tex


def compare_textures(kernel_doc, runtime_doc):
    """比材质槽名→贴图槽名映射、贴图名、贴图尺寸。

    分类：颜色槽（严格比，不一致即 FAIL）、光照槽/描边材质（用户口径"渲染风格不限"，只记
    `annotated` 不判）、其余 aux 槽（只记）。运行时 RenderTexture 槽没有名字，只比尺寸，记
    `runtimeComposed`；kernel 记 `<missing>` 的是包内没有的外部共享贴图，记 `externalShared`。
    """
    kmats, ktex = texture_tables(kernel_doc, runtime_side=False)
    rmats, rtex = texture_tables(runtime_doc, runtime_side=True)
    out = {"slotMismatch": [], "nameMismatch": [], "sizeMismatch": [],
           "annotated": [], "externalShared": [], "runtimeComposed": [], "checked": [],
           "kernelSlots": sum(len(p) for p in kmats.values()),
           "runtimeSlots": sum(len(p) for p in rmats.values())}

    def record(kind, mat, prop, detail):
        cls = _slot_class(mat, prop)
        item = dict(detail, material=mat, property=prop, slotClass=cls)
        if cls == "color":
            out[kind].append(item)
        else:
            out["annotated"].append(dict(item, kind=kind,
                                         reason={"lighting": "光照/法线/材质帽槽，用户口径不限光照",
                                                 "outline": "描边材质（渲染风格）",
                                                 "aux": "非主色辅助槽"}[cls]))

    for mat in sorted(set(kmats) | set(rmats)):
        kp, rp = kmats.get(mat, {}), rmats.get(mat, {})
        for prop in sorted(set(kp) | set(rp)):
            kv, rv = kp.get(prop), rp.get(prop)
            khas = bool(kv) and kv != KERNEL_MISSING
            if kv == KERNEL_MISSING:
                if rv:
                    out["externalShared"].append(
                        {"material": mat, "property": prop, "kernel": KERNEL_MISSING,
                         "runtime": rv,
                         "note": "包内没有这张贴图（外部共享贴图），只记不计不一致"})
                continue
            if not khas and not rv:
                continue
            rt = rtex.get((mat, prop)) or {}
            if not khas or not rv:
                if str(rt.get("class") or "") == "RenderTexture":
                    kt0 = ktex.get((mat, prop)) or {}
                    out["runtimeComposed"].append({"material": mat, "property": prop,
                                                   "kernel": kv, "runtime": rv,
                                                   "runtimeSize": [rt.get("width"),
                                                                    rt.get("height")]})
                    kw0, kh0 = kt0.get("width"), kt0.get("height")
                    rw0, rh0 = rt.get("width"), rt.get("height")
                    if (kw0 is not None and rw0 is not None
                            and (int(kw0) != int(rw0) or int(kh0) != int(rh0))):
                        record("sizeMismatch", mat, prop,
                               {"kernel": kv, "runtime": rv, "kernelSize": [kw0, kh0],
                                "runtimeSize": [rw0, rh0],
                                "note": "运行时 RenderTexture 与包内贴图尺寸不同"})
                else:
                    record("slotMismatch", mat, prop, {"kernel": kv, "runtime": rv,
                                                       "kernelSize": None,
                                                       "runtimeSize": None})
                continue
            composed = (str(rt.get("class") or "") == "RenderTexture"
                        or not str(rt.get("name") or "").strip())
            if composed:
                out["runtimeComposed"].append({"material": mat, "property": prop,
                                               "kernel": kv, "runtime": rv,
                                               "runtimeClass": rt.get("class")})
            elif str(kv) != str(rv):
                record("nameMismatch", mat, prop, {"kernel": kv, "runtime": rv,
                                                   "kernelSize": None, "runtimeSize": None})
            kt = ktex.get((mat, prop)) or {}
            kw, kh = kt.get("width"), kt.get("height")
            rw, rh = rt.get("width"), rt.get("height")
            if kw is not None and rw is not None and (int(kw) != int(rw) or int(kh) != int(rh)):
                record("sizeMismatch", mat, prop, {"kernel": kv, "runtime": rv,
                                                   "kernelSize": [kw, kh],
                                                   "runtimeSize": [rw, rh]})
            out["checked"].append({"material": mat, "property": prop, "kernel": kv,
                                   "runtime": rv, "kernelSize": [kw, kh],
                                   "runtimeSize": [rw, rh],
                                   "runtimeClass": rt.get("class")})
    out["slotConsistent"] = not out["slotMismatch"]
    out["nameConsistent"] = not out["nameMismatch"]
    out["sizeConsistent"] = not out["sizeMismatch"]
    return out


def _mesh_uv0(env, tree):
    """从包内 Mesh 读 uv0（通道 4）；读不出给 (None, 原因)。与真值渲染后端同一套通道表。"""
    import geom_dump
    from tools.hcr import mesh as hcr_mesh
    from tools.preview_truth import _res_index

    vd = tree.get("m_VertexData") or {}
    n = int(vd.get("m_VertexCount") or 0)
    if n <= 0:
        return None, "m_VertexCount=0"
    data = bytes(vd.get("m_DataSize") or b"")
    if not data:
        data = hcr_mesh._external_buffer(env, tree, _res_index(env))
    ch = geom_dump.norm_channels(vd.get("m_Channels"), len(data), n)
    offs, strides, _t = geom_dump.layout(ch, n)
    raw = geom_dump.chan_val(ch, 4, offs, strides, data, n)
    if raw is None or not np.isfinite(raw).all():
        return None, "uv0 通道不可用"
    if float(raw.max()) <= 1.0001:
        return np.round(raw, 6), None
    fmt = (vd.get("m_Channels") or [{}])[4].get("format")
    return np.round(raw / 65535.0 if fmt == 0 else raw, 6), None


def _mesh_spans(tree, ntri):
    subs = tree.get("m_SubMeshes") or []
    width = 2 if int(tree.get("m_IndexFormat") or 0) == 0 else 4
    spans = [[int(s.get("firstByte", 0)) // width // 3, int(s.get("indexCount", 0)) // 3]
             for s in subs]
    if spans and sum(s[1] for s in spans) == ntri:
        return spans
    return None


def _prepare_offline_assets(view, snap, runtime, out_dir, slug):
    """补离线贴图出图要的两样东西：包内 uv0、包内贴图像素（按 pick_texture 会选到的那几张）。"""
    from tools.hcr import snapshot as snap_mod

    view.ensure_geometry(snap, runtime)
    src = snap.data.get("source") or {}
    bundle = src.get("bundle")
    if not bundle or not os.path.isfile(bundle):
        return {"ok": False, "reason": "内核快照没有可读的 source.bundle：%r" % bundle}
    try:
        host = snap_mod.Bundle(bundle)
    except Exception as e:  # noqa: BLE001 - UnityPy 的失败模式很杂，统一记账
        return {"ok": False, "reason": "打不开 source.bundle：%s" % e}

    meshes = {}
    for o in host.env.objects:
        if o.type.name == "Mesh":
            meshes.setdefault(o.read_typetree().get("m_Name"), o)
    uv_ok, uv_missing = [], []
    for n in snap.data.get("nodes") or []:
        r = n.get("renderer") or n.get("meshRenderer")
        if not r:
            continue
        name = view._mesh_name(n, r)
        if not name:
            continue
        if r.get("uv0"):
            uv_ok.append(name)
            continue
        o = meshes.get(name)
        if o is None:
            uv_missing.append({"mesh": name, "reason": "包内没有这个 Mesh"})
            continue
        tree = o.read_typetree()
        try:
            uv0, why = _mesh_uv0(host.env, tree)
        except Exception as e:  # noqa: BLE001
            uv0, why = None, "uv0 读不出：%s" % e
        verts = (r.get("skinnedVerticesWorld") or r.get("allVerticesWorld")
                 or r.get("verticesLocal"))
        if uv0 is None:
            uv_missing.append({"mesh": name, "reason": why or "uv0 为空"})
            continue
        if verts is not None and len(uv0) != len(verts):
            uv_missing.append({"mesh": name,
                               "reason": "uv0 %d 个顶点，几何 %d 个，不同源" % (len(uv0),
                                                                        len(verts))})
            continue
        r["uv0"] = uv0.tolist()
        if r.get("triangles") and not r.get("triSlots"):
            spans = _mesh_spans(tree, len(r["triangles"]) // 3)
            if spans:
                r["triSlots"] = [[i, a, n2] for i, (a, n2) in enumerate(spans)]
        uv_ok.append(name)

    need = set()
    for name, props in snap.materials.items():
        cand = {k: v.get("texture") for k, v in props.items()
                if isinstance(v, dict) and v.get("texture") and v.get("texture") != KERNEL_MISSING}
        _prop, pick = view.pick_texture(cand)
        if pick:
            need.add(pick)
    dumped, undecoded = {}, []
    tex_dir = os.path.join(out_dir, "tex")
    for o in host.env.objects:
        if o.type.name != "Texture2D":
            continue
        nm = o.read_typetree().get("m_Name")
        if nm not in need or nm in dumped:
            continue
        try:
            fname, ok = view._dump_texture(o, tex_dir, "%s_%s" % (slug, nm))
        except Exception as e:  # noqa: BLE001
            undecoded.append({"texture": nm, "reason": str(e)})
            continue
        if ok:
            dumped[nm] = os.path.join(tex_dir, fname)
        else:
            undecoded.append({"texture": nm, "reason": "UnityPy 解不出图像"})
    attached = 0
    for name, props in snap.materials.items():
        for prop, desc in props.items():
            if not isinstance(desc, dict):
                continue
            tn = desc.get("texture")
            if tn in dumped:
                desc["uri"] = dumped[tn]
                attached += 1
    return {"ok": bool(dumped), "bundle": bundle, "uv0Meshes": uv_ok,
            "uv0Missing": uv_missing, "texturesNeeded": sorted(need),
            "texturesDumped": sorted(dumped), "texturesUndecoded": undecoded,
            "textureUrisAttached": attached}


def _render_albedo(view, snap, runtime, site, camera, canvas, bones_dir):
    """按真值相机与同一套遮挡出一个 albedo 图（离线侧贴图采样），返回 (rgb, alpha, parts, occlusion)。"""
    parts = snap.parts(prefab=(snap.data.get("source") or {}).get("prefab"),
                       role="sample", tint=SAMPLE)
    if not parts:
        parts = snap.parts(role="sample", tint=SAMPLE)
    hidden = view._hidden_meshes(runtime)
    if hidden:
        parts = [p for p in parts if p.name.rsplit("/", 1)[-1] not in hidden]
    W, H = int(canvas[0]), int(canvas[1])
    camera.W, camera.H = W, H
    occ, occl = view.reference_occluders(site, snap, runtime, bones_dir)
    rb = view.raster_rect(parts + view.pull_back(occ, camera), camera, cull_back=True)
    img = np.full((H, W, 3), 0.0, np.float64)
    alpha = np.zeros((H, W), bool)
    picks = {"parts": parts, "props": {}, "textures": {}}
    for pi, part in enumerate(parts):
        m = rb["idbuf"] == pi
        if not m.any():
            continue
        if hasattr(camera, "clip"):
            sx, sy, _sz = camera.to_screen(camera.clip(part.verts))
        else:
            sx, sy, _sz = camera.project(part.verts, 1.0)
        X, Y = sx[part.tris], sy[part.tris]
        for slot in range(max(1, len(part.slots))):
            props = part.slots[slot][1] if slot < len(part.slots) else {}
            prop, tex_path = view.pick_texture(props)
            if not tex_path or part.uv is None:
                continue
            tex = snap.texture(tex_path)
            if tex is None:
                continue
            a, b = part.tri_range(slot)
            if b <= a:
                continue
            fi, ti, wt = view.covered(X[a:b], Y[a:b], rb["idbuf"], pi, W)
            if fi is None:
                continue
            uv = part.uv[part.tris[ti + a]]
            uu = np.clip(wt[:, 0:1] * uv[:, 0] + wt[:, 1:2] * uv[:, 1]
                         + wt[:, 2:3] * uv[:, 2], 0, 1)
            rgba = view._sample(tex, uu)
            yy, xx = np.divmod(fi, W)
            img[yy, xx] = rgba[:, :3]
            alpha[yy, xx] = rgba[:, 3] >= 8
            if pi not in picks["props"]:
                picks["props"][pi] = prop
                picks["textures"][pi] = os.path.splitext(os.path.basename(tex_path))[0]
    return img, alpha, rb["idbuf"], picks, occl


def _chrom(X):
    return X / (X.sum(axis=1, keepdims=True) + 1e-6)


def _is_mask_slot(prop):
    p = str(prop or "")
    return p.endswith("_mask") or p.startswith("_md") or "_mask_" in p


def color_check(albedo, game, inter, idbuf, picks):
    """交集内逐网格件的色度差 RMS（0–255 刻度）。

    色度 = 每像素 (R,G,B)/(R+G+B)：游戏侧有 toon 光照/AO/描边，按用户口径光照不计，比色度
    等价于去掉逐像素亮度；再按件取均值，抵消光照梯度。全部件都没像素时返回 None。
    若某个出像素的件用了颜色掩膜（`_*mask`/`_md_*`）当 albedo，该件的最终颜色由运行时合成，
    离线复现不了，`masked` 里记下来由上层判 UNVERIFIABLE。
    """
    rows, masked = [], []
    for pi, part in enumerate(picks["parts"]):
        m = inter & (idbuf == pi)
        px = int(m.sum())
        if px < 50:
            continue
        prop = picks["props"].get(pi)
        ca = _chrom(albedo[m]).mean(axis=0)
        cg = _chrom(game[m]).mean(axis=0)
        d = float(np.sqrt(((ca - cg) ** 2).mean())) * 255.0
        row = {"mesh": part.name.rsplit("/", 1)[-1], "pixels": px,
               "prop": prop, "texture": picks["textures"].get(pi),
               "chromaDelta": round(d, 2),
               "chroma": {"offline": [round(float(x), 4) for x in ca],
                          "game": [round(float(x), 4) for x in cg]}}
        rows.append(row)
        if _is_mask_slot(prop):
            masked.append(row)
    if not rows:
        return None
    w = np.array([r["pixels"] for r in rows], float)
    val = float(np.sqrt((w * np.array([r["chromaDelta"] for r in rows]) ** 2).sum() / w.sum()))
    return {"value": round(val, 2), "pixels": int(inter.sum()), "parts": rows,
            "maskedParts": [r["mesh"] for r in masked]}


def grade_texture(rec):
    if rec.get("slotMismatch") or rec.get("nameMismatch") or rec.get("sizeMismatch"):
        detail = []
        if rec["slotMismatch"]:
            detail.append("槽映射 %d 处不一致" % len(rec["slotMismatch"]))
        if rec["nameMismatch"]:
            detail.append("贴图名 %d 处不一致" % len(rec["nameMismatch"]))
        if rec["sizeMismatch"]:
            detail.append("贴图尺寸 %d 处不一致" % len(rec["sizeMismatch"]))
        return "FAIL", "颜色槽对不上：%s" % "、".join(detail)
    color = rec.get("color") or {}
    if color.get("value") is None:
        return "UNVERIFIABLE", ("颜色槽映射/贴图名/尺寸都一致，但交集颜色算不出：%s"
                                % color.get("reason"))
    if color.get("maskedParts"):
        return "UNVERIFIABLE", (
            "颜色槽映射/贴图名/尺寸都一致；但离线 albedo 对 %s 只有颜色掩膜（%s 槽），最终颜色"
            "由运行时着色/合成，色度读数 %.2f 不作判"
            % ("、".join(color["maskedParts"]),
               "、".join(sorted({p.get("prop") or "?" for p in color.get("parts", [])
                                if p.get("mesh") in color["maskedParts"]})),
               color["value"]))
    ok = color["value"] <= TEX_RMS_MAX
    parts = color.get("parts") or []
    worst = max(parts, key=lambda r: r["chromaDelta"]) if parts else None
    txt = ("颜色槽 %d 个一致（材质槽→贴图槽、贴图名、尺寸）；外部共享 %d 个、运行时合成 %d 个、"
           "光照/描边等不判 %d 个；交集 %d px 逐件色度差 RMS %.2f（限 ≤%.0f/255；最大 %s %.2f）%s"
           % (len(rec.get("checked") or []), len(rec.get("externalShared") or []),
              len(rec.get("runtimeComposed") or []), len(rec.get("annotated") or []),
              color["pixels"], color["value"], TEX_RMS_MAX,
              worst["mesh"] if worst else "-", worst["chromaDelta"] if worst else 0.0,
              "" if ok else "：颜色对不上"))
    return ("PASS" if ok else "FAIL"), txt


# --------------------------------------------------------------------------- 部位 / 路径
def site_of(doc, item_id):
    from tools.preview_truth import SITE

    item = doc.get("item") or {}
    cls = str(item.get("class") or "").strip().lower()
    if cls in CLASS_SITE and CLASS_SITE[cls] in SITE:
        return CLASS_SITE[cls], None
    cat = str(item.get("categoryName") or "").strip()
    for key, sid in CATEGORY_SITE.items():
        if cat.startswith(key):
            return sid, None
    for cls_name, sid in CLASS_SITE.items():
        if cls_name in item_id.lower():
            return sid, None
    if item.get("category") is not None:
        return None, ("`item.category=%r` 没有对应快照部位（只覆盖 body/head/cloth/shoes/"
                      "acc/hair）" % item.get("category"))
    return None, "认不出部位（item.class=%r、item.categoryName=%r、id=%r）" % (
        item.get("class"), item.get("categoryName"), item_id)


def find_pngs(truth, item_id):
    """优先 solo（目标件+素体+头部基础网格，默认内衣/刘海关），缺任一张退回普通 on/off。"""
    solo = (os.path.join(truth, "on", "%s_solo_on.png" % item_id),
            os.path.join(truth, "off", "%s_solo_off.png" % item_id))
    if all(os.path.isfile(p) for p in solo):
        return solo, "solo"
    return (os.path.join(truth, "on", "%s_on.png" % item_id),
            os.path.join(truth, "off", "%s_off.png" % item_id)), "plain"


def safe_name(item_id):
    return "".join(c if (c.isalnum() or c in "-_.") else "_" for c in item_id)


def _fmt(x):
    return "n/a" if x is None else "%.4f" % x


# --------------------------------------------------------------------------- 诊断（保留原口径）
def deviation(tmask, vmask, radius=64):
    """把偏差拆成整体平移、1–3 px 外扩/腐蚀、结构残差三类，返回可写进 report 的 dict。"""
    na, nb = int(tmask.sum()), int(vmask.sum())
    inter0 = int(np.logical_and(tmask, vmask).sum())
    union0 = na + nb - inter0
    xor0 = na + nb - 2 * inter0
    shift_iou, dx, dy = best_translation(tmask, vmask, radius)
    shifted = _shift(vmask, dx, dy)
    inter_s = int(np.logical_and(tmask, shifted).sum())
    xor_s = na + nb - 2 * inter_s

    morph = {"dilate": {}, "erode": {}}
    best_morph = {"op": None, "px": 0,
                  "iou": None if shift_iou is None else round(shift_iou, 6)}
    for r in (1, 2, 3):
        for op, fn in (("dilate", dilate), ("erode", erode)):
            cand = fn(shifted, r)
            nc = int(cand.sum())
            ic = int(np.logical_and(tmask, cand).sum())
            val = _iou_px(ic, na, nc)
            morph[op][str(r)] = None if val is None else round(val, 6)
            if val is not None and best_morph["iou"] is not None and val > best_morph["iou"]:
                best_morph = {"op": op, "px": r, "iou": round(val, 6)}

    band = dilate(tmask | shifted, 3) & ~erode(tmask | shifted, 3)
    xor_mask = np.logical_xor(tmask, shifted)
    edge_px = int(np.logical_and(xor_mask, band).sum())
    struct_px = int(xor_mask.sum()) - edge_px
    trans_px = xor0 - xor_s
    total = max(1, xor0)
    parts = {"translation": trans_px / total, "edge": edge_px / total,
             "structure": struct_px / total}
    main = max(parts, key=parts.get)
    if parts[main] >= 0.6:
        key = main
        label = {"translation": "整体平移为主",
                 "edge": "边缘为主（AA/描边）",
                 "structure": "结构性为主（遮挡/几何差；平移与 1–3 px 边缘都不能解释）"}[main]
    else:
        key = "mixed"
        label = ("多因素混合：结构 %.0f%%、边缘 %.0f%%、平移 %.0f%%"
                 % (100 * parts["structure"], 100 * parts["edge"],
                    100 * parts["translation"]))

    return {
        "rawIou": None if union0 == 0 else round(float(inter0) / union0, 6),
        "xorPx": xor0,
        "xorFracOfUnion": round(float(xor0) / max(1, union0), 6),
        "translation": {
            "searchRadiusPx": radius, "stepPx": 1, "dx": int(dx), "dy": int(dy),
            "iou": None if shift_iou is None else round(shift_iou, 6),
            "gain": None if shift_iou is None else round(shift_iou - float(inter0) / union0, 6),
            "xorAfterShiftPx": xor_s, "resolvedPx": trans_px,
            "share": round(parts["translation"], 6),
        },
        "morphology": {
            "appliedTo": "view", "atShiftPx": [int(dx), int(dy)],
            "dilate": morph["dilate"], "erode": morph["erode"],
            "best": best_morph,
            "gainVsShift": None if (best_morph["iou"] is None or shift_iou is None)
            else round(best_morph["iou"] - shift_iou, 6),
        },
        "structure": {
            "residualPx": struct_px, "share": round(parts["structure"], 6),
            "edgeBandPx": edge_px, "edgeShare": round(parts["edge"], 6),
            "bandPx": 3,
            "note": "残差 = 最佳平移后 xor 中、距合并轮廓 >3 px 的像素（成片缺失/多出，"
                    "不是描边或 AA）",
        },
        "main": key,
        "verdict": label,
    }


def _diagnose(cam, tmask, vmask, view, kernel_path, site, on_doc, bones_dir, canvas,
              shift_iou=None, shift_dx=0, shift_dy=0):
    """逐条排除：坐标空间（仅内核几何）、面剔除、透视手性（x 镜像）、像素 y 轴翻转、整体平移。"""
    out = {}
    try:
        off_info = view.render_item(kernel_path, site=site, camera=cam, runtime=on_doc,
                                    size=canvas, mode="flat", cull="off")
        out["cullOff"] = round(iou(tmask, off_info["_mask"]), 6)
    except (OSError, ValueError, SystemExit) as e:
        out["cullOff"] = None
        out["cullOffError"] = str(e)
    out["yFlip"] = round(iou(tmask, np.flipud(vmask)), 6)
    out["xMirror"] = round(iou(tmask, np.fliplr(vmask)), 6)
    rest = {"pos": None, "pixels": None, "bbox": None, "iouVsTruth": None,
            "bestShift": None,
            "kernelSnapshot": os.path.relpath(kernel_path, ROOT)}
    try:
        rest["pos"] = (load_json(kernel_path).get("source") or {}).get("pos")
    except (OSError, ValueError) as e:
        rest["posError"] = str(e)
    out["restPose"] = rest
    try:
        kinfo = view.render_item(kernel_path, site=site, camera=cam, runtime=None,
                                 size=canvas, bones_dir=bones_dir, mode="flat", cull="back")
        kmask = kinfo["_mask"]
        out["kernelOnly"] = round(iou(tmask, kmask), 6)
        out["kernelPx"] = int(kinfo["pixels"])
        out["kernelFrames"] = [
            {"mesh": h.get("mesh"), "framed": h.get("framed"),
             "how": h.get("how") or h.get("reason")}
            for h in ((kinfo.get("frames") or {}).get("parts") or [])]
        rs, rdx, rdy = best_translation(tmask, kmask)
        rest.update({"pixels": int(kmask.sum()), "bbox": bbox(kmask),
                     "truthBbox": bbox(tmask),
                     "iouVsTruth": None if rs is None else round(rs, 6),
                     "bestShift": {"dx": int(rdx), "dy": int(rdy),
                                   "iou": None if rs is None else round(rs, 6)}})
    except (OSError, ValueError, SystemExit) as e:
        out["kernelOnly"] = None
        out["kernelOnlyError"] = str(e)
    s, dx, dy = shift_iou, shift_dx, shift_dy
    out["bestShift"] = {"iou": None if s is None else round(s, 6), "dx": dx, "dy": dy}
    return out


def rest_pose_evidence(rest):
    """静置位形（内核快照 source.pos=rest）与游戏位形是否可比：返回 (不可比?, 证据句)。"""
    if not rest:
        return False, "无静置位形出图"
    sh = rest.get("bestShift") or {}
    if rest.get("iouVsTruth") is None or sh.get("dx") is None:
        return False, "静置位形掩膜不可用（未出图或为空）"
    dx, dy = int(sh["dx"]), int(sh["dy"])
    capped = abs(dx) >= 64 or abs(dy) >= 64
    edge = "，已到 ±64 px 搜索边界" if capped else ""
    txt = ("静置位形（内核快照 pos=%s）bbox %s vs 真值 bbox %s；最佳对齐 (%+d,%+d) px 后 "
           "IoU %s（残差 > %d px%s）"
           % (rest.get("pos"), rest.get("bbox"), rest.get("truthBbox", "n/a"), dx, dy,
              _fmt(rest.get("iouVsTruth")), REST_ALIGN_PX, edge))
    return abs(dx) > REST_ALIGN_PX or abs(dy) > REST_ALIGN_PX, txt


# --------------------------------------------------------------------------- 单件
def check_item(truth, kernel, item_id, args):
    allow_hidden = ("all" in args.allow_hidden_body) or (item_id in args.allow_hidden_body)
    rec = {"id": item_id, "status": "UNVERIFIABLE", "reason": None,
           "criteria": {"position": None, "shape": None, "texture": None},
           "iou": None, "iouDilate": None, "bestShift": None,
           "truthPx": None, "viewPx": None, "bbox": None, "viewBbox": None,
           "truthJson": None, "viewJson": None, "maskSource": None, "truthPng": None,
           "crop": None, "allowHiddenBody": allow_hidden}

    on_json = os.path.join(truth, "on", "%s.json" % item_id)
    off_json = os.path.join(truth, "off", "%s.json" % item_id)
    for p in (on_json, off_json):
        if not os.path.isfile(p):
            rec["reason"] = "缺 %s" % os.path.relpath(p, ROOT)
            return rec
    (on_png, off_png), mask_source = find_pngs(truth, item_id)
    rec["maskSource"] = mask_source
    rec["truthPng"] = [os.path.relpath(p, ROOT) for p in (on_png, off_png)]
    for p in (on_png, off_png):
        if not os.path.isfile(p):
            rec["reason"] = "缺 %s" % os.path.relpath(p, ROOT)
            return rec
    try:
        on_doc, off_doc = load_json(on_json), load_json(off_json)
    except (OSError, ValueError) as e:
        rec["reason"] = "真值 JSON 读不了：%s" % e
        return rec
    try:
        crop = truth_crop(on_doc)
        crop_off = truth_crop(off_doc)
        if crop != crop_off:
            rec["reason"] = "on / off 的 crop 不一致（同一件两次采集必须同一裁剪框）"
            return rec
        rec["crop"] = (None if crop is None else
                       {"x": crop[0], "y": crop[1], "w": crop[2], "h": crop[3],
                        "w0": crop[4], "h0": crop[5]})
        if crop is None:
            canvas = Image.open(on_png).size
        else:
            canvas = (crop[4], crop[5])
            for p in (on_png, off_png):
                if Image.open(p).size != (crop[2], crop[3]):
                    rec["reason"] = ("%s 尺寸 %dx%d 与 crop %dx%d 不符"
                                     % (os.path.relpath(p, ROOT),
                                        Image.open(p).size[0], Image.open(p).size[1],
                                        crop[2], crop[3]))
                    return rec
    except (OSError, ValueError) as e:
        rec["reason"] = "截图读不了：%s" % e
        return rec

    from tools import preview_truth as view

    cam, why = view.truth_camera(on_doc, canvas, args.views)
    if cam is None:
        rec["reason"] = "on/%s.json：%s" % (item_id, why)
        return rec
    cam_off, why_off = view.truth_camera(off_doc, canvas, args.views)
    if cam_off is None:
        rec["reason"] = "off/%s.json：%s" % (item_id, why_off)
        return rec
    for key, label in (("V", "worldToCameraMatrix"), ("P", "projectionMatrix")):
        if not np.allclose(getattr(cam, key), getattr(cam_off, key), atol=1e-6):
            rec["reason"] = "on / off 的 %s 不一致（同一件两次采集必须不动相机）" % label
            return rec
    if list((cam.px, cam.py, cam.pw, cam.ph)) != list((cam_off.px, cam_off.py,
                                                      cam_off.pw, cam_off.ph)):
        rec["reason"] = "on / off 的 pixelRect 不一致"
        return rec

    try:
        tmask, size = truth_mask(on_png, off_png, args.threshold, crop)
    except (OSError, ValueError) as e:
        rec["reason"] = "差分掩膜算不出：%s" % e
        return rec
    rec["truthPx"] = int(tmask.sum())
    rec["bbox"] = bbox(tmask)
    if rec["truthPx"] == 0:
        rec["reason"] = "差分掩膜为空（|on-off| 三通道差的最大值 > %d 的像素为 0）" % args.threshold
        return rec

    site_id, why_site = site_of(on_doc, item_id)
    if site_id is None:
        rec["reason"] = why_site
        return rec
    kernel_path = os.path.join(kernel, "truth-%s.json" % item_id)
    if not os.path.isfile(kernel_path):
        rec["reason"] = ("缺真值件的内核快照 %s（按 (bundle,prefab) 对齐后逐件一份）"
                         % os.path.relpath(kernel_path, ROOT))
        return rec

    site = view.SITE[site_id]
    try:
        info = view.render_item(kernel_path, site=site, camera=cam, runtime=on_doc,
                                size=canvas, mode="flat", cull=args.cull)
    except (OSError, ValueError, SystemExit, KeyError) as e:
        rec["reason"] = "离线出图失败：%s" % e
        return rec
    vmask = info["_mask"]
    rec["viewPx"] = int(vmask.sum())
    rec["viewBbox"] = bbox(vmask)
    rec["site"] = site_id
    rec["size"] = [int(canvas[0]), int(canvas[1])]
    rec["view"] = args.views
    rec["camera"] = cam.describe()
    rec["flatColors"] = {"sample": list(SAMPLE)}
    rec["meshes"] = info["meshes"]
    rec["geometry"] = info["geometry"]
    rec["frames"] = info["frames"]
    rec["occlusion"] = info.get("occlusion")
    rec["hiddenMeshes"] = info.get("hiddenMeshes")
    if rec["viewPx"] == 0:
        rec["reason"] = ("离线掩膜为空（%s 的快照在真值机位上看不见样本件；补到的三角形=%d、"
                         "缺件=%s）" % (site_id, sum(m["triangles"] for m in
                                                    info["geometry"]["meshes"]),
                                       info["geometry"]["missing"]))
        return rec

    # ---- 掩膜清理（噪点 / 标注件的遮挡缺块）与三项读数
    t2, v2, clean = mismatch_cleanup(tmask, vmask, allow_hidden, rec["truthPx"])
    rec["cleanup"] = clean
    rec["iou"] = round(iou(tmask, vmask), 6)
    rec["iouDilate"] = {str(r): (None if iou(tmask, dilate(vmask, r)) is None
                                 else round(iou(tmask, dilate(vmask, r)), 6))
                        for r in (1, 2, 3)}
    rec["iouStroke"] = round(iou(dilate(tmask, STROKE_NORM_PX),
                                 dilate(vmask, STROKE_NORM_PX)), 6)
    rec["iouStrokeClean"] = round(iou(dilate(t2, STROKE_NORM_PX),
                                      dilate(v2, STROKE_NORM_PX)), 6)
    rec["raw"] = {"position": position_metrics(tmask, vmask),
                  "shape": shape_metrics(tmask, vmask),
                  "truthPx": int(tmask.sum()), "viewPx": int(vmask.sum()),
                  "bbox": bbox(tmask), "viewBbox": bbox(vmask)}
    pos = position_metrics(t2, v2)
    rec["position"] = pos
    rec["shape"] = shape_metrics(t2, v2)
    rec["shapeResidual"] = residual_components(t2, v2, clean["noise"]["floorPx"])
    rec["maskPx"] = {"truth": int(t2.sum()), "view": int(v2.sum())}
    rec["interPx"] = int(np.logical_and(t2, v2).sum())
    rec["coverage"] = round(float(rec["interPx"]) / max(1, int(t2.sum())), 6)
    rec["changedFrac"] = round(float(rec["interPx"]) / max(1, int(v2.sum())), 6)

    dev = deviation(tmask, vmask)
    rec["bestShift"] = {"dx": int(dev["translation"]["dx"]),
                        "dy": int(dev["translation"]["dy"]),
                        "iou": dev["translation"]["iou"]}
    rec["iouDilateAtBestShift"] = dict(dev["morphology"]["dilate"])
    diag = _diagnose(cam, tmask, vmask, view, kernel_path, site, on_doc, args.bones,
                     canvas, dev["translation"]["iou"], dev["translation"]["dx"],
                     dev["translation"]["dy"])
    rec["diagnostics"] = diag
    os.makedirs(args.out, exist_ok=True)
    png = os.path.join(args.out, "%s_view.png" % safe_name(item_id))
    Image.fromarray(_flat_image(vmask, canvas)).save(png)
    mask_png = os.path.join(args.out, "%s_truth.png" % safe_name(item_id))
    Image.fromarray((tmask * 255).astype(np.uint8)).save(mask_png)
    rec["viewJson"] = os.path.abspath(png)
    rec["truthMask"] = os.path.abspath(mask_png)
    rec["truthJson"] = os.path.abspath(on_json)

    # ---- 贴图（槽映射 / 名称与尺寸 / 交集颜色）
    tex = compare_textures(load_json(kernel_path), on_doc)
    tex["status"], tex["evidence"] = grade_texture(tex)
    rec["criteria"]["texture"] = tex
    try:
        snap = view.Snapshot(kernel_path)
        assets = _prepare_offline_assets(view, snap, on_doc, args.out, safe_name(item_id))
        tex["assets"] = assets
        if not assets.get("ok"):
            tex["color"] = {"value": None, "pixels": 0,
                            "reason": "离线贴图像素取不到：%s" % assets.get("reason")}
        else:
            albedo, alpha, idbuf, picks, occl = _render_albedo(
                view, snap, on_doc, site, cam, canvas, args.bones)
            inter = t2 & v2 & alpha
            if TEX_EDGE_ERODE_PX:
                inter = erode(inter, TEX_EDGE_ERODE_PX)
            game = truth_image(on_png, crop).astype(np.float64)
            tex["color"] = color_check(albedo, game, inter, idbuf, picks)
            if tex["color"] is None:
                tex["color"] = {"value": None, "pixels": 0,
                                "reason": "交集内没有可比较的件像素（内缩 %d px 后为空）"
                                          % TEX_EDGE_ERODE_PX}
            else:
                tex["color"]["mask"] = ("清理后两侧掩膜交集 − 边缘 %d px − albedo alpha=0，"
                                        "逐件取色度均值再按像素加权 RMS" % TEX_EDGE_ERODE_PX)
                tex["color"]["occlusion"] = occl
            shot = np.clip(albedo, 0, 255).astype(np.uint8)
            shot[~alpha] = 0
            tex_png = os.path.join(args.out, "%s_albedo.png" % safe_name(item_id))
            Image.fromarray(shot).save(tex_png)
            tex["albedoPng"] = os.path.abspath(tex_png)
            tex["status"], tex["evidence"] = grade_texture(tex)
    except (OSError, ValueError, SystemExit, KeyError) as e:
        tex["status"] = "UNVERIFIABLE"
        tex["evidence"] = "离线贴图对比失败：%s" % e
        tex["color"] = {"value": None, "pixels": 0, "reason": str(e)}
    rec["criteria"]["texture"] = tex

    rec["criteria"]["position"] = {"reading": pos, "note": None}
    rec["criteria"]["position"]["status"], rec["criteria"]["position"]["evidence"] = (
        grade_position(pos))
    rec["criteria"]["shape"] = {"reading": rec["shape"], "note": None,
                                "residual": rec["shapeResidual"][:8]}
    rec["criteria"]["shape"]["status"], rec["criteria"]["shape"]["evidence"] = (
        grade_shape(rec["shape"]))
    if rec["criteria"]["position"]["status"] == "FAIL" and rec["raw"]["position"] != pos:
        rec["criteria"]["position"]["note"] = (
            "清理前（未剔遮挡块/噪点）读数：%s" % _pos_text(rec["raw"]["position"]))
    if rec["criteria"]["shape"]["status"] == "FAIL" and rec["raw"]["shape"]:
        rec["criteria"]["shape"]["note"] = (
            "清理前读数：%s" % _shape_text(rec["raw"]["shape"]))

    # ---- 动态骨（头发）件：位形不可比时只判位置，形状与贴图不判
    if site_id in DYNAMIC_SITES:
        unre, why = rest_pose_evidence(diag.get("restPose"))
        if unre:
            rec["dynamicBone"] = {"restPose": diag.get("restPose"), "evidence": why}
            rec["criteria"]["position"]["evidence"] += (
                "；静置位形与游戏位形不可比（%s），位置读数按探针当帧几何算，仍作判" % why)
            rec["criteria"]["shape"]["status"] = "UNVERIFIABLE"
            rec["criteria"]["shape"]["evidence"] = (
                "静置位形与游戏位形不可比（%s）：形状读数仅留证，不判" % why)
            rec["criteria"]["texture"]["status"] = "UNVERIFIABLE"
            rec["criteria"]["texture"]["evidence"] = (
                "%s；交集颜色在不可比位形上取样不可信" % rec["criteria"]["texture"]["evidence"])

    post = [rec["criteria"][k]["status"] for k in ("position", "shape", "texture")]
    if "FAIL" in post:
        rec["status"] = "FAIL"
    elif all(s == "PASS" for s in post):
        rec["status"] = "PASS"
    else:
        rec["status"] = "UNVERIFIABLE"
    rec["verdictBasis"] = {
        "position": rec["criteria"]["position"]["evidence"],
        "shape": rec["criteria"]["shape"]["evidence"],
        "texture": rec["criteria"]["texture"]["evidence"]}
    rec["reason"] = "%s；%s；%s" % (rec["verdictBasis"]["position"],
                                    rec["verdictBasis"]["shape"],
                                    rec["verdictBasis"]["texture"])
    return rec


def _pos_text(p):
    if not p:
        return "n/a"
    return "dx=%+.1f dy=%+.1f size=(%.4f,%.4f)" % (
        p["dxPx"], p["dyPx"], p["sizeRatio"]["w"], p["sizeRatio"]["h"])


def _shape_text(s):
    if not s:
        return "n/a"
    return "iouStroke=%s edgeP95=%s mismatchPx=%s" % (
        _fmt(s.get("iouStroke")), _fmt(s.get("edgeP95Px")), s.get("mismatchPx"))


def _flat_image(mask, canvas):
    img = np.full((canvas[1], canvas[0], 3), 255, np.uint8)
    img[mask] = SAMPLE
    return img


# --------------------------------------------------------------------------- 命令
CRITERIA = {
    "position": {
        "open": ["bboxCenterDeltaPx <= %g" % POS_SHIFT_PX,
                 "sizeRatioWH in [%.2f, %.2f]" % (POS_SIZE_MIN, POS_SIZE_MAX)],
        "reading": "离线掩膜包围盒中心 − 真值掩膜包围盒中心；尺寸比 = 离线边长 / 真值边长",
        "basis": "用户口径：位置必须一致（挂点/整体偏移由这一项抓），硬判据"},
    "shape": {
        "open": ["iouStroke >= %.2f" % SHAPE_IOU_MIN,
                 "edgeP95Px <= %g" % SHAPE_EDGE_P95_PX],
        "reading": ("描边归一 = 两边各膨胀 %d px 后求交并；对称边界距离 = 两侧 1 px 轮廓点逐点到"
                    "对方轮廓的欧氏距离合并取 p95（px）" % STROKE_NORM_PX),
        "basis": ("用户口径：形状一致即可，渲染风格（描边宽度、AA）不限；BodyMask 挖空/素体遮挡"
                  "造成的实心缺/多块用 --allow-hidden-body 标注后剔除，不算形状错")},
    "texture": {
        "open": ["materialSlotToTextureSlotConsistent", "textureNameAndSizeConsistent",
                 "chromaDeltaRmsInIntersection <= %.0f/255" % TEX_RMS_MAX],
        "reading": ("颜色槽（`_Main_texture`/`_Create_main_texture`/`_md_01` 等）的槽名映射、贴图名"
                    "与尺寸；交集（各边内缩 %d px、排除 alpha=0）内逐件取色度均值"
                    "（(R,G,B)/(R+G+B)）再按像素加权求 RMS。光照槽与描边材质只记 annotated；"
                    "kernel 记 <missing> 的槽是包内没有的外部共享贴图，记 externalShared；运行时 "
                    "RenderTexture 槽只比尺寸" % TEX_EDGE_ERODE_PX),
        "basis": ("用户口径：贴图一致即可、光照不限。游戏截图带 toon 光照/AO，逐像素 RGB 差主要是"
                  "光照，故比色度（去掉逐像素亮度）而不是比 RGB；离线 albedo 只是颜色掩膜的件，"
                  "最终颜色靠运行时合成，颜色项记 UNVERIFIABLE")},
}
CLEANUP_CRITERIA = {
    "noise": {"floorPx": "max(%d, %.1f%% × 件面积)" % (NOISE_MIN_PX, 100 * NOISE_AREA_FRAC),
              "basis": "抖动/AA 单像素噪点（连通域面积低于门限）从掩膜剔除，位置与形状都按剔除后算"},
    "hiddenBody": {"chunkMinThicknessPx": CHUNK_THICK_PX,
                   "chunkMinAreaPx": "max(%d, %.1f%% × 件面积)" % (NOISE_MIN_PX,
                                                                100 * CHUNK_AREA_FRAC),
                   "bandPx": CHUNK_BAND_PX,
                   "basis": ("--allow-hidden-body 标注的件：实心缺/多块（厚 ≥ %d px 且面积 ≥ "
                             "门限）连同两侧 %d px 环带从两边一起剔除后重算，清单写 hiddenBody；"
                             "未标注的件不剔除，差额照算" % (CHUNK_THICK_PX, CHUNK_BAND_PX))},
}


def cmd_check(args):
    truth = os.path.abspath(args.truth)
    kernel = os.path.abspath(args.kernel)
    out = os.path.abspath(args.out)
    args.truth, args.kernel, args.out = truth, kernel, out
    on_dir, off_dir = os.path.join(truth, "on"), os.path.join(truth, "off")

    ids = set()
    for d in (on_dir, off_dir):
        if os.path.isdir(d):
            ids |= {os.path.splitext(n)[0] for n in os.listdir(d) if n.endswith(".json")}
    ids = sorted(ids)

    report = {"generatedAt": datetime.datetime.now().astimezone().isoformat(
        timespec="seconds"), "truth": truth, "kernel": kernel,
        "threshold": int(args.threshold),
        "criteria": CRITERIA, "cleanup": CLEANUP_CRITERIA,
        "thresholds": {"posShiftPx": POS_SHIFT_PX, "posSize": [POS_SIZE_MIN, POS_SIZE_MAX],
                       "strokeNormPx": STROKE_NORM_PX, "shapeIouMin": SHAPE_IOU_MIN,
                       "shapeEdgeP95Px": SHAPE_EDGE_P95_PX, "texRmsMax": TEX_RMS_MAX,
                       "texEdgeErodePx": TEX_EDGE_ERODE_PX,
                       "noiseMinPx": NOISE_MIN_PX, "noiseAreaFrac": NOISE_AREA_FRAC,
                       "chunkThicknessPx": CHUNK_THICK_PX,
                       "chunkAreaFrac": CHUNK_AREA_FRAC, "chunkBandPx": CHUNK_BAND_PX,
                       "restAlignPx": REST_ALIGN_PX, "dynamicSites": list(DYNAMIC_SITES)},
        "allowHiddenBody": sorted(args.allow_hidden_body),
        "verdict": "位置、形状、贴图三项都 PASS 才 PASS；任一 FAIL 即 FAIL；"
                   "无法判读的项记 UNVERIFIABLE",
        "mask": ("优先 <id>_solo_on/_solo_off，缺失时退回 <id>_on/_off；差分 = RGB |Δ|max > "
                 "threshold 的像素 vs 真值件出图的件像素"),
        "maskPreference": ["solo", "plain"],
        "kernelSource": "<kernel>/truth-<id>.json",
        "items": []}

    if not ids:
        report["result"] = "UNVERIFIABLE"
        report["summary"] = {"total": 0, "pass": 0, "fail": 0, "unverifiable": 0}
        report["reason"] = ("无真值：%s 与 %s 下都没有 <id>.json"
                            % (os.path.relpath(on_dir, ROOT), os.path.relpath(off_dir, ROOT)))
        write_json(report, os.path.join(out, "report.json"))
        print("UNVERIFIABLE %s" % report["reason"])
        print("RESULT UNVERIFIABLE  total=0 pass=0 fail=0 unverifiable=0")
        return EXIT_UNVERIFIABLE

    for item_id in ids:
        rec = check_item(truth, kernel, item_id, args)
        report["items"].append(rec)
        if rec.get("criteria", {}).get("position") is None:
            print("%-13s %-10s reason=%s" % (rec["status"], item_id, rec["reason"]))
            continue
        c = rec["criteria"]
        print("%-13s %-10s pos=%s shape=%s tex=%s | %s" % (
            rec["status"], item_id, c["position"]["status"], c["shape"]["status"],
            c["texture"]["status"], rec["reason"]))
        if rec.get("iou") is not None:
            print("%-13s %-10s IoU=%s stroke=%s edgeP95=%s | %s" % (
                "", "", _fmt(rec.get("iou")), _fmt(rec.get("iouStrokeClean")),
                _fmt((rec.get("shape") or {}).get("edgeP95Px")),
                _pos_text(rec.get("position"))))
        if (rec.get("criteria") or {}).get("texture", {}).get("color", {}).get("value"):
            print("%-13s %-10s texChroma=%s px=%s externalShared=%d runtimeComposed=%d" % (
                "", "", rec["criteria"]["texture"]["color"]["value"],
                rec["criteria"]["texture"]["color"]["pixels"],
                len(rec["criteria"]["texture"].get("externalShared") or []),
                len(rec["criteria"]["texture"].get("runtimeComposed") or [])))

    fail = sum(1 for r in report["items"] if r["status"] == "FAIL")
    unv = sum(1 for r in report["items"] if r["status"] == "UNVERIFIABLE")
    ok = sum(1 for r in report["items"] if r["status"] == "PASS")
    report["summary"] = {
        "total": len(ids), "pass": ok, "fail": fail, "unverifiable": unv,
        "byCriterion": {key: {s: sum(1 for r in report["items"]
                                     if (r.get("criteria") or {}).get(key)
                                     and r["criteria"][key]["status"] == s)
                             for s in ("PASS", "FAIL", "UNVERIFIABLE")}
                        for key in ("position", "shape", "texture")},
        "maskSources": {s: sum(1 for r in report["items"] if r.get("maskSource") == s)
                        for s in ("solo", "plain")}}
    result = "FAIL" if fail else ("UNVERIFIABLE" if unv else "PASS")
    report["result"] = result
    write_json(report, os.path.join(out, "report.json"))
    print("RESULT %s  total=%d pass=%d fail=%d unverifiable=%d  position=%s shape=%s "
          "texture=%s" % (result, len(ids), ok, fail, unv,
                          report["summary"]["byCriterion"]["position"],
                          report["summary"]["byCriterion"]["shape"],
                          report["summary"]["byCriterion"]["texture"]))
    if fail:
        return EXIT_FAIL
    if unv:
        return EXIT_UNVERIFIABLE
    return EXIT_PASS


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="hcr_iou.py",
        description="轮廓对表：位置 / 形状 / 贴图 三判据，比游戏内差分掩膜与离线按真值件出图的件。",
        epilog=("例：python tools/hcr_iou.py check --truth work/probe --kernel work/kernel "
                "--out work/iou --allow-hidden-body 1,22\n"
                "判据：position = 包围盒中心差 <= %.1f px 且尺寸比 %.2f–%.2f；shape = 描边归一"
                "（各膨胀 %d px）后 IoU >= %.2f 且对称边界距离 p95 <= %g px；texture = 颜色槽→"
                "贴图槽映射、贴图名与尺寸一致，交集逐件色度差 RMS <= %.0f/255。三项都 PASS 才 PASS。"
                "退出码 0=全 PASS、1=有 FAIL、2=无真值或无 FAIL 但存在 UNVERIFIABLE。"
                % (POS_SHIFT_PX, POS_SIZE_MIN, POS_SIZE_MAX, STROKE_NORM_PX, SHAPE_IOU_MIN,
                   SHAPE_EDGE_P95_PX, TEX_RMS_MAX)))
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="逐件比三判据并写 <out>/report.json")
    c.add_argument("--truth", default=os.path.join(ROOT, "work", "probe"))
    c.add_argument("--kernel", default=os.path.join(ROOT, "work", "kernel"))
    c.add_argument("--out", default=os.path.join(ROOT, "work", "iou"))
    c.add_argument("--threshold", type=int, default=DIFF_THRESHOLD)
    c.add_argument("--views", default="front", help="只作报告里的机位标签；投影一律用真值相机")
    c.add_argument("--cull", default="back", choices=("back", "off"))
    c.add_argument("--bones", default=os.path.join(ROOT, "work", "view", "snap"),
                   help="骨架快照目录（内核几何做坐标空间对照时用）")
    c.add_argument("--allow-hidden-body", default="",
                   help=("标注件 id，逗号分隔（或 all）：这些件的 BodyMask 挖空/遮挡缺块从位置与"
                         "形状读数里剔除，剔除清单写 report 的 hiddenBody"))
    c.add_argument("--game", default=os.environ.get("HC_ROOT", r"D:\game_copy\HC"))
    c.set_defaults(func=cmd_check)
    args = ap.parse_args(argv)
    raw = str(getattr(args, "allow_hidden_body", "") or "").strip()
    if raw.lower() == "all":
        args.allow_hidden_body = {"all"}
    else:
        args.allow_hidden_body = {x.strip() for x in raw.split(",") if x.strip()}
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())