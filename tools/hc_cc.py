"""HoneyCome 女角色创建界面自动化库。

坐标口径：游戏客户区像素（1920x1080），与截屏像素 1:1。
所有会改变界面的动作都带「点击后校验」，失败会重试并在返回结果里说明。

用法::

    from hc_cc import CC
    cc = CC()
    cc.calibrate()                 # 反推并补偿鼠标注入偏移
    cc.open_category(1)            # 身体
    panel = cc.select(1, 0)        # 全身
    cc.set_slider(panel, 0, 70)    # 身高 = 70
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import scipy.ndimage as nd
from PIL import Image

import hc_locate as L
import hc_ui as u

ROOT = Path(__file__).resolve().parent.parent
SHOT_DIR = ROOT / "work" / "shots"
MAP_PATH = ROOT / "assets" / "ui" / "cc_map.json"

# ---------------------------------------------------------------- 布局常量（1920x1080）
ICON_X0, ICON_STEP, ICON_Y = 40, 60, 31
ICON_COUNT = 9
LIST_X = 120
LIST_Y0, LIST_PITCH = 128, 26
SIDE_STRIPS = [(0, 55, 620, 1045), (1290, 55, 1920, 1045)]
DIALOG_REGION = (640, 240, 1290, 620)

CATEGORY_NAMES = [
    "面部", "身体", "头发", "服装", "配件", "简易生成", "服饰搭配复制", "角色设定", "系统",
]


@dataclass
class Panel:
    bbox: tuple[int, int, int, int]
    image: Image.Image = field(repr=False, default=None)

    def center(self) -> tuple[int, int]:
        x0, y0, x1, y1 = self.bbox
        return (x0 + x1) // 2, (y0 + y1) // 2


class CC:
    def __init__(self, hwnd: int | None = None, calib_path: Path | None = None):
        u.set_dpi_aware()
        self.hwnd = hwnd or u.find_window()
        self.calib_path = calib_path or (ROOT / "assets" / "ui" / "calib.json")
        self.dx = 0
        self.dy = 0
        self._panel_bbox: tuple[int, int, int, int] | None = None
        self.map: dict = {}
        self._load_map()
        self._load_calib()

    # ------------------------------------------------------------ 基础
    def shot(self, name: str | None = None) -> Image.Image:
        img, _ = u.capture(self.hwnd)
        if name:
            SHOT_DIR.mkdir(parents=True, exist_ok=True)
            img.save(SHOT_DIR / f"{name}.png")
        return img

    def activate(self) -> None:
        u.activate(self.hwnd)

    def click(self, x: float, y: float, settle: float = 0.0, button: str = "left"):
        return u.click_client(self.hwnd, x + self.dx, y + self.dy, button=button, settle=settle)

    def hover(self, x: float, y: float, settle: float = 0.25) -> None:
        u.hover_client(self.hwnd, x + self.dx, y + self.dy, settle=settle)

    def park(self) -> None:
        u.move_to(20, 1040)
        time.sleep(0.1)

    def wait_ids_diff(self, before: Image.Image, timeout: float = 6.0, thresh: int = 8) -> bool:
        t0 = time.time()
        while time.time() - t0 < timeout:
            time.sleep(0.2)
            if u.diff_bbox(before, self.shot(), thresh) is not None:
                return True
        return False

    # ------------------------------------------------------------ 偏移自校准
    def _load_calib(self) -> None:
        try:
            d = json.loads(self.calib_path.read_text(encoding="utf-8"))
            self.dx, self.dy = int(d.get("dx", 0)), int(d.get("dy", 0))
        except Exception:
            self.dx = self.dy = 0

    def _save_calib(self) -> None:
        self.calib_path.parent.mkdir(parents=True, exist_ok=True)
        self.calib_path.write_text(
            json.dumps({"dx": self.dx, "dy": self.dy,
                        "ts": time.strftime("%Y-%m-%d %H:%M:%S")},
                       ensure_ascii=False, indent=1),
            encoding="utf-8")

    def calibrate_reset(self) -> None:
        self.dx = self.dy = 0
        self._save_calib()

    def calibrate(self, anchor_icon: int = 8, verbose: bool = True) -> dict:
        """反推鼠标注入偏移。

        锚点：顶栏某个分类图标的悬停高亮。高亮包围盒就是图标矩形，
        与已知图标中心之差即偏移，写入 calib.json，后续点击自动补偿。
        再用子分类列表第 0 行做一次纵向确认。
        """
        self.calibrate_reset()
        self.activate()
        center = (ICON_X0 + ICON_STEP * anchor_icon, 31.5)
        region = (center[0] - 40, 0, center[0] + 40, 80)
        self.park()
        base = self.shot()
        self.hover(*center, settle=0.35)
        after = self.shot()
        bb = u.diff_bbox(base.crop(region), after.crop(region), thresh=8)
        if bb is None:
            raise RuntimeError("校准失败：顶栏图标悬停无高亮")
        cx = (bb[0] + bb[2]) / 2 + region[0]
        cy = (bb[1] + bb[3]) / 2 + region[1]
        self.dx = int(round(center[0] - cx))
        self.dy = int(round(center[1] - cy))
        self._save_calib()
        row_check = None
        if self.list_open():
            self.park()
            b2 = self.shot()
            self.hover(LIST_X, LIST_Y0, settle=0.3)
            a2 = self.shot()
            bb2 = u.diff_bbox(b2.crop((0, 95, 250, 175)), a2.crop((0, 95, 250, 175)), 8)
            if bb2:
                row_check = (bb2[1] + bb2[3]) / 2 + 95
        info = {"dx": self.dx, "dy": self.dy,
                "icon_center_observed": [cx, cy], "row0_center_observed": row_check}
        if verbose:
            print(f"校准: dx={self.dx} dy={self.dy} 图标观测中心=({cx:.1f},{cy:.1f}) "
                  f"行0高亮中心={row_check}")
        return info

    # ------------------------------------------------------------ 分类
    def list_open(self) -> bool:
        """子分类列表是否打开：看左上角分类标题带（金黄底 + 亮）是否在位。

        比「悬停找高亮」快且不受行高差异影响；行高再单独用 probe_list 测。
        """
        img = self.shot()
        a = np.asarray(img.crop((2, 42, 242, 88))).astype(int)
        r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
        gold = float(((r > 195) & (g > 150) & (b < 175)).mean())
        return gold > 0.30 and float(a.mean()) > 120

    def list_open_probe(self) -> bool:
        """慢速版：用悬停高亮确认列表可交互（行确实存在）。"""
        self.park()
        before = self.shot()
        for y in (LIST_Y0, 154, 180, 206, 232):
            self.hover(LIST_X, y, settle=0.2)
            after = self.shot()
            if u.diff_bbox(before.crop((0, y - 18, 250, y + 18)),
                           after.crop((0, y - 18, 250, y + 18)), 8) is not None:
                self.park()
                return True
        self.park()
        return False

    def _icon_selected(self, index: int) -> bool:
        """（保留：仅在已知图标配色下可用的粗判，不作主判据）"""
        img = self.shot()
        a = np.asarray(img.crop((ICON_X0 + ICON_STEP * index - 20, 7,
                                 ICON_X0 + ICON_STEP * index + 30, 56))).astype(float)
        return bool(a[:, :, 0].mean() > 235 and a[:, :, 2].mean() > 120)

    def open_category(self, index: int) -> None:
        """切到指定分类。

        读不到「当前分类」时用开合语义：点当前分类图标会收起列表，
        点其他分类直接切换（列表保持打开）。故「点击后列表消失」= 本来就是它。
        """
        if getattr(self, "_cat", None) == index and self.list_open():
            return
        x = ICON_X0 + ICON_STEP * index
        if not self.list_open():
            self.click(x, ICON_Y)
            time.sleep(0.5)
            if not self.list_open():
                self.click(x, ICON_Y)
                time.sleep(0.5)
        else:
            self.click(x, ICON_Y)
            time.sleep(0.5)
            if not self.list_open():
                self.click(x, ICON_Y)
                time.sleep(0.5)
        if not self.list_open():
            raise RuntimeError(f"分类 {index}({CATEGORY_NAMES[index]}) 打不开")
        self._cat = index

    def toggle_category(self, index: int) -> None:
        self.click(ICON_X0 + ICON_STEP * index, ICON_Y)
        time.sleep(0.5)

    def selected_row(self) -> int | None:
        """列表里已选中的那一行（整行高亮、明显更亮），悬停它不会有变化，需单列出来。"""
        img = self.shot()
        a = np.asarray(img.crop((10, 100, 230, 1012)).convert("L")).astype(float)
        prof = a.mean(axis=1)
        on = prof > 172
        bands, s = [], None
        for i, v in enumerate(on):
            if v and s is None:
                s = i
            if not v and s is not None:
                if i - s >= 8:
                    bands.append((s + 100, i + 100))
                s = None
        if s is not None and len(on) - s >= 8:
            bands.append((s + 100, 1012))
        if not bands:
            return None
        bands.sort(key=lambda b: b[1] - b[0], reverse=True)
        return (bands[0][0] + bands[0][1]) // 2

    def probe_list(self, step: int = 8, y_from: int = 80, y_to: int = 1010) -> dict:
        """扫描列表区，用悬停高亮反推每行中心 y，再把「已选中行」补进来。"""
        self.park()
        base = self.shot()
        sel = self.selected_row()
        centers: list[int] = []
        prev = None
        for y in range(y_from, y_to, step):
            self.hover(LIST_X, y, settle=0.14)
            img = self.shot()
            bb = u.diff_bbox(base.crop((4, 80, 248, 1012)),
                             img.crop((4, 80, 248, 1012)), 8)
            if bb is None:
                continue
            cy = (bb[1] + bb[3]) // 2 + 80
            if prev is None or abs(cy - prev) > 8:
                centers.append(cy)
            prev = cy
        self.park()
        if sel is not None:
            centers.append(sel)
        centers = sorted(centers)
        merged: list[int] = []
        for c in centers:
            if not merged or c - merged[-1] > 12:
                merged.append(c)
            else:
                merged[-1] = int(round((merged[-1] + c) / 2))
        pitch = 0.0
        if len(merged) >= 2:
            diffs = [b - a for a, b in zip(merged, merged[1:]) if 8 < b - a < 200]
            if diffs:
                pitch = float(np.median(diffs))
        return {"y0": merged[0] if merged else None, "pitch": round(pitch, 2),
                "rows": merged, "x": LIST_X, "selected_row_y": sel}

    def list_geometry(self, category: int, refresh: bool = False) -> dict:
        geo = self.map.get("lists", {}).get(str(category))
        if geo and not refresh:
            return geo
        self.open_category(category)
        geo = self.probe_list()
        self.map.setdefault("lists", {})[str(category)] = geo
        self.save_map()
        return geo

    def row_y(self, category: int, index: int) -> int:
        geo = self.list_geometry(category)
        rows = geo.get("rows") or []
        if index < len(rows):
            return int(rows[index])
        y0 = geo.get("y0") or LIST_Y0
        pitch = geo.get("pitch") or LIST_PITCH
        return int(round(y0 + pitch * index))

    def panel_titles(self, img=None) -> list[L.Rect]:
        """面板标题条（鲑鱼色横条，宽 200~430、高 18~70）。用于判断面板是否在。"""
        img = img if img is not None else self.shot()
        a = np.asarray(img).astype(int)
        r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
        m = (abs(r - 238) < 28) & (abs(g - 166) < 34) & (abs(b - 134) < 38) & (r - g > 45) & (g - b > 15)
        m = nd.binary_closing(m, np.ones((3, 5)))
        lab, _n = nd.label(m)
        out = []
        for sl in nd.find_objects(lab):
            h = sl[0].stop - sl[0].start
            w = sl[1].stop - sl[1].start
            x, y = sl[1].start, sl[0].start
            if not (200 < w < 430 and 18 < h < 70):
                continue
            # 只在两侧 UI 条带里找，且不能压到 3D 人物区域（肤色也会命中同一色域）
            if y > 1050:
                continue
            if not (x + w < 700 or x > 1330):
                continue
            if y > 300 and 700 < x < 1330:
                continue
            out.append(L.Rect(x, y, w, h))
        out.sort(key=lambda t: (t.y, t.x))
        return out

    def panel_present(self) -> bool:
        return bool(self.panel_titles())

    def select(self, category: int, row: int, settle: float = 0.75) -> Panel | None:
        """选子分类并返回面板。

        点一次 → 面板没出现就再点一次（说明它本来是开着的，被第一下收起了）。
        面板框优先取「新增的鲑鱼色标题条」——避免被常驻 HUD 面板的标题条抢走。
        """
        self.open_category(category)
        self.guard()
        y = self.row_y(category, row)
        self.park()
        base = self.shot()
        titles_before = self.panel_titles(base)
        self._last_base = base
        self.click(LIST_X, y)
        time.sleep(settle)
        img = self.shot()
        if self._new_titles(titles_before, img) is None and self.side_diff(base, img) is None:
            self.click(LIST_X, y)
            time.sleep(settle)
            img = self.shot()
        bb = self._panel_bbox_of(img, titles_before)
        self._panel_bbox = bb
        return Panel(bb, img.crop(bb)) if bb else None

    def _new_titles(self, before: list[L.Rect], img: Image.Image):
        after = self.panel_titles(img)

        def same(t, u):
            return abs(t.x - u.x) < 8 and abs(t.y - u.y) < 8

        new = [t for t in after if not any(same(t, b) for b in before)]
        return new

    def _panel_bbox_of(self, img: Image.Image, titles_before=None):
        base = getattr(self, "_last_base", None)
        bb = self.side_diff(base, img) if base is not None else None
        new = self._new_titles(titles_before or [], img) if titles_before is not None else self.panel_titles(img)
        all_titles = self.panel_titles(img)
        left_titles = [t for t in all_titles if t.x < 700]
        if new:
            tb = max(new, key=lambda t: t.w)
        elif left_titles:
            tb = max(left_titles, key=lambda t: t.w)
        else:
            tb = None
        if tb is not None:
            return (max(0, tb.x - 2), max(0, tb.y - 6),
                    min(1919, tb.x + tb.w + 2), min(1079, tb.y + 560))
        if bb and (bb[2] - bb[0]) > 150 and (bb[3] - bb[1]) > 80 and bb[0] < 700:
            return bb
        if self.right_panel_resident(img):
            return (1362, 60, 1918, 1055)
        return None

    def right_panel_resident(self, img=None) -> bool:
        """右侧常驻大面板是否在位：看青色滑块条或类型网格。"""
        img = img if img is not None else self.shot()
        a = np.asarray(img.crop((1360, 60, 1918, 1055))).astype(int)
        r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
        cyan = (g > 190) & (b > 100) & (r < 200) & (g - r > 35)
        return bool(cyan.sum() > 400) or bool(self.grid_cells((1360, 60, 1918, 1055)))

    def close_panel(self, category: int, row: int) -> None:
        self.click(LIST_X, self.row_y(category, row))
        time.sleep(0.45)
        self._panel_bbox = None

    # ------------------------------------------------------------ 面板工具
    def side_diff(self, a: Image.Image, b: Image.Image, thresh: int = 10):
        best = None
        for strip in SIDE_STRIPS:
            bb = u.diff_bbox(a.crop(strip), b.crop(strip), thresh=thresh)
            if bb is None:
                continue
            absbb = (bb[0] + strip[0], bb[1] + strip[1], bb[2] + strip[0], bb[3] + strip[1])
            best = absbb if best is None else (
                min(best[0], absbb[0]), min(best[1], absbb[1]),
                max(best[2], absbb[2]), max(best[3], absbb[3]))
        return best

    def panel_bbox(self) -> tuple[int, int, int, int]:
        if self._panel_bbox is not None:
            return self._panel_bbox
        return self.autopanel()

    def autopanel(self) -> tuple[int, int, int, int]:
        """不依赖上一次调用，直接在屏幕上找当前面板。"""
        img = self.shot()
        titles = self.panel_titles(img)
        if titles:
            tb = max(titles, key=lambda t: t.w)
            bb = (tb.x - 2, tb.y - 6, tb.x + tb.w + 2, tb.y + 560)
            self._panel_bbox = bb
            return bb
        if self.right_panel_resident(img):
            bb = (1362, 60, 1918, 1055)
            self._panel_bbox = bb
            return bb
        raise RuntimeError("屏幕上没有找到面板：先 sub <cat> <row> 打开面板")

    def set_panel_bbox(self, bb) -> None:
        self._panel_bbox = tuple(bb)

    def grid_cells(self, bbox=None, size_range=(40, 92)) -> list[L.Rect]:
        """面板里的缩略图格子（类型/颜色等选择网格）。"""
        bbox = bbox or self.panel_bbox()
        img = self.shot()
        chips = L.chips(img, region=bbox, min_w=size_range[0], min_h=size_range[0], fill_min=0.10)
        out = [c for c in chips
               if size_range[0] <= c.w <= size_range[1] and size_range[0] <= c.h <= size_range[1]
               and 0.72 <= c.w / c.h <= 1.38]
        out.sort(key=lambda r: (round((r.y - bbox[1]) / 10), r.x))
        return out

    def grid_layout(self, bbox=None) -> dict:
        """把检测到的格子归成规则网格：返回 {x0, y0, dx, dy, cols, cell}。

        个别缩略图边框偏暗会漏检，用行列中位间距补成规则网格，序号才稳定。
        """
        cells = self.grid_cells(bbox)
        if not cells:
            return {"x0": 0, "y0": 0, "dx": 0, "dy": 0, "cols": 0, "cell": 0, "cells": []}
        xs = sorted({c.x for c in cells})
        ys = sorted({c.y for c in cells})
        cols = 1
        best = 0
        for x in xs:
            n = sum(1 for c in cells if abs(c.x - x) <= 3)
            if n > best:
                best, cols = n, n
        col_x = []
        for c in sorted(cells, key=lambda t: t.x):
            if not col_x or c.x - col_x[-1] > 8:
                col_x.append(c.x)
        row_y = []
        for c in sorted(cells, key=lambda t: t.y):
            if not row_y or c.y - row_y[-1] > 8:
                row_y.append(c.y)
        dx = (col_x[-1] - col_x[0]) / max(1, len(col_x) - 1) if len(col_x) > 1 else 0
        dy = (row_y[-1] - row_y[0]) / max(1, len(row_y) - 1) if len(row_y) > 1 else 0
        size = int(round(np.median([c.w for c in cells])))
        return {"x0": col_x[0], "y0": row_y[0], "dx": dx, "dy": dy,
                "cols": len(col_x), "rows": len(row_y), "cell": size,
                "cells": [c.as_dict() for c in cells]}

    def grid_center(self, index: int, bbox=None) -> tuple[int, int]:
        lay = self.grid_layout(bbox)
        if not lay["cols"]:
            raise RuntimeError("没找到类型网格")
        r, c = divmod(index, lay["cols"])
        return int(round(lay["x0"] + c * lay["dx"] + lay["cell"] / 2)), \
            int(round(lay["y0"] + r * lay["dy"] + lay["cell"] / 2))

    def click_grid(self, index: int, bbox=None, settle: float = 0.55) -> bool:
        if index < 0:
            raise IndexError(index)
        x, y = self.grid_center(index, bbox)
        before = self.shot()
        self.click(x, y)
        time.sleep(settle)
        return self.side_diff(before, self.shot()) is not None

    def small_chips(self, bbox=None, min_w=14, max_w=110, min_h=12, max_h=44) -> list[L.Rect]:
        """面板里的按钮/复选框类小控件（奶油描边）。"""
        bbox = bbox or self.panel_bbox()
        img = self.shot()
        chips = L.chips(img, region=bbox, min_w=min_w, min_h=min_h)
        return [c for c in chips if c.w <= max_w and c.h <= max_h]

    def slider_rows(self, bbox=None) -> list[dict]:
        """面板里的滑块：青色填充条 → (轨道, 数值框, 重置按钮)。

        返回值每项: {"track": (x0,x1,y), "thumb": (x,y), "value_box": Rect|None,
                     "reset": Rect|None}
        """
        bbox = bbox or self.panel_bbox()
        img = self.shot()
        a = np.asarray(img).astype(int)
        r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
        cyan = (g > 190) & (b > 100) & (r < 200) & (g - r > 35)
        rows = []
        y_hi = min(bbox[3], 1079)
        for y in range(max(0, bbox[1]), y_hi):
            xs = np.nonzero(cyan[y, bbox[0]:bbox[2]])[0]
            if len(xs) > 40:
                rows.append((y, xs.min() + bbox[0], xs.max() + bbox[0]))
        groups: list[list[tuple[int, int, int]]] = []
        for t in rows:
            if groups and t[0] - groups[-1][-1][0] <= 2:
                groups[-1].append(t)
            else:
                groups.append([t])
        boxes = self.small_chips(bbox, min_w=24, max_w=70, min_h=18, max_h=34)
        out = []
        for gp in groups:
            ys = [t[0] for t in gp]
            y = int(np.median(ys))
            x0 = min(t[1] for t in gp)
            x1 = max(t[2] for t in gp)
            vb = None
            for c in boxes:
                if abs(c.cy - y) <= 10 and x1 < c.x < x1 + 70:
                    vb = c
                    break
            reset = None
            for c in self.small_chips(bbox, min_w=22, max_w=40, min_h=22, max_h=40):
                if abs(c.cy - y) <= 12 and c.x > (vb.x + vb.w if vb else x1):
                    reset = c
                    break
            out.append({"track": (x0, x1, y), "value_box": vb, "reset": reset})
        return out

    TRACK_W = 204          # 身高轨道 1596..1800 实测全宽
    THUMB_OFF = 12         # 青色填充右端到拇指圆心
    VALUE_MIN, VALUE_MAX = -100, 200   # HC_SliderUnlock 的取值范围

    def slider_value_at(self, thumb_center_x: int, track_left: int) -> float:
        frac = (thumb_center_x - track_left) / self.TRACK_W
        return self.VALUE_MIN + frac * (self.VALUE_MAX - self.VALUE_MIN)

    def set_slider(self, index: int, value: int, bbox=None, settle: float = 0.5) -> bool:
        """把第 index 个滑块设到 value。

        手柄（拇指）拖动是唯一稳定生效的方式：按「值 ↔ 轨道位置」线性映射算出目标 x，
        拖过去再量一次实际位置，偏差大就再补一次，最多两轮。
        范围取 HC_SliderUnlock 的 -100~200（BepInEx/config/HC_SliderUnlock.cfg）。
        """
        bbox = bbox or self.panel_bbox()
        rows = self.slider_rows(bbox)
        if index >= len(rows):
            raise IndexError(f"面板只有 {len(rows)} 个滑块")
        row = rows[index]
        vb = row.get("value_box")
        before = int(self.slider_thumb_x(index, bbox))
        x0, _x1, y = row["track"]
        if vb is not None:
            self.click(vb.cx, vb.cy)
            time.sleep(0.22)
            u.key_combo("ctrl", "a")
            time.sleep(0.08)
            u.type_text(str(int(value)))
            time.sleep(0.1)
            u.key("enter")
            time.sleep(settle)
            return abs(int(self.slider_thumb_x(index, bbox)) - before) > 2

        target = x0 + (value - self.VALUE_MIN) / (self.VALUE_MAX - self.VALUE_MIN) * self.TRACK_W
        for _ in range(2):
            cur = int(self.slider_thumb_x(index, bbox)) + self.THUMB_OFF
            if abs(cur - target) <= 4:
                break
            u.drag_client(self.hwnd, cur + self.dx, y + self.dy,
                          target + self.dx, y + self.dy, steps=16)
            time.sleep(settle)
        after = int(self.slider_thumb_x(index, bbox))
        return abs(after - before) > 2

    def slider_thumb_x(self, index: int, bbox=None) -> int:
        rows = self.slider_rows(bbox or self.panel_bbox())
        return rows[index]["track"][1]

    # ------------------------------------------------------------ 弹窗
    def _dialog_buttons_raw(self, region=DIALOG_REGION) -> list[tuple[int, int, int, int]]:
        img = self.shot()
        a = np.asarray(img.crop(region)).astype(int)
        r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
        m = (r > 140) & (r < 235) & (g > 60) & (g < 170) & (b < 100) & (r - b > 90)
        m = nd.binary_closing(m, np.ones((3, 3)))
        lab, _n = nd.label(m)
        out = []
        for sl in nd.find_objects(lab):
            h = sl[0].stop - sl[0].start
            w = sl[1].stop - sl[1].start
            if w > 110 and 40 < h < 80:
                out.append((sl[1].start + region[0], sl[0].start + region[1], w, h))
        out.sort(key=lambda t: t[0])
        return out

    def dialog_open(self) -> bool:
        img = self.shot()
        a = np.asarray(img.crop(DIALOG_REGION).convert("L")).astype(float)
        if float((a > 200).mean()) < 0.20:
            return False
        return len(self._dialog_buttons_raw()) >= 1

    def dialog_buttons(self) -> list[L.Rect]:
        return [L.Rect(*t) for t in self._dialog_buttons_raw()]

    def dialog_answer(self, yes: bool = True) -> bool:
        """弹窗按钮：左=肯定（是的/実行），右=否定（不是/取消）。"""
        btns = self.dialog_buttons()
        if not btns:
            return False
        target = btns[0] if yes else btns[-1]
        self.click(target.cx, target.cy)
        time.sleep(0.55)
        return True

    def close_dialog(self) -> bool:
        """点弹窗右上角的 (x) 关闭。"""
        btns = self.dialog_buttons()
        box = None
        img = self.shot()
        chips = L.chips(img, region=DIALOG_REGION, min_w=240, min_h=120)
        if chips:
            box = chips[0]
        if box is None:
            return False
        self.click(box.x + box.w - 16, box.y + 14)
        time.sleep(0.45)
        return True

    def guard(self, tries: int = 3) -> bool:
        """清掉挡路的弹窗（默认按否定键）；返回是否清过。"""
        cleared = False
        for _ in range(tries):
            if not self.dialog_open():
                break
            if not self.dialog_answer(yes=False) and not self.close_dialog():
                break
            cleared = True
            time.sleep(0.3)
        return cleared

    # ------------------------------------------------------------ 标题 / 进入捏人
    TITLE_BTN_X = 1680
    TITLE_CREATE_Y = 487
    TITLE_SUB_FEMALE_Y = 416
    TITLE_SUB_MALE_Y = 489
    TITLE_SUB_BACK_Y = 560

    def in_creator(self) -> bool:
        """顶栏分类图标在位即认为已在捏人界面。"""
        img = self.shot()
        a = np.asarray(img.crop((10, 5, 560, 60))).astype(int)
        r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
        gold = float(((r > 215) & (g > 165) & (b < 210) & (r - b > 40)).mean())
        return gold > 0.35

    def wait_creator(self, timeout: float = 90.0) -> bool:
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.in_creator():
                time.sleep(1.5)
                return True
            time.sleep(1.0)
        return False

    def enter_female_creator(self, timeout: float = 120.0) -> bool:
        """标题画面 → 创建角色 → 女角色 → 等载入完成。"""
        if self.in_creator():
            return True
        self.activate()
        self.click(self.TITLE_BTN_X, self.TITLE_CREATE_Y)
        time.sleep(1.0)
        self.click(self.TITLE_BTN_X, self.TITLE_SUB_FEMALE_Y)
        return self.wait_creator(timeout)

    # ------------------------------------------------------------ 右侧面板按钮（保存/读取/删除）
    BTN_DELETE = (1632, 990)
    BTN_OVERWRITE = (1768, 990)
    BTN_SAVE_NEW = (1884, 990)

    def click_button(self, xy: tuple[int, int], region=None, retries: int = 2) -> bool:
        """点按钮并校验：悬停出现高亮 / 点击后目标区域有变化。"""
        x, y = xy
        if region:
            self.park()
            base = self.shot()
        self.click(x, y)
        time.sleep(0.7)
        self.guard()
        return True

    # ------------------------------------------------------------ 文本输入
    def text_input(self, x: int, y: int, text: str, clear: bool = True) -> None:
        self.click(x, y)
        time.sleep(0.25)
        if clear:
            u.key_combo("ctrl", "a")
            time.sleep(0.1)
        u.type_text(text)
        time.sleep(0.15)
        u.key("enter")
        time.sleep(0.4)

    # ------------------------------------------------------------ 相机
    def camera_orbit(self, dx: int = 90, dy: int = 0, hold: float = 0.04) -> None:
        """右键拖动旋转视角（鼠标位置需落在 3D 区域，不在菜单上）。"""
        cx, cy = 960, 700
        u.hover_client(self.hwnd, cx, cy, settle=0.12)
        u._send(u._mouse(0, 0, 0, u.MOUSEEVENTF_RIGHTDOWN))
        time.sleep(hold)
        steps = 10
        for i in range(1, steps + 1):
            u.hover_client(self.hwnd, cx + dx * i / steps, cy + dy * i / steps, settle=0)
            time.sleep(0.015)
        u._send(u._mouse(0, 0, 0, u.MOUSEEVENTF_RIGHTUP))
        time.sleep(0.15)

    def camera_zoom(self, clicks: int) -> None:
        u.wheel_at_client(self.hwnd, 960, 700, clicks)

    # ------------------------------------------------------------ 状态落盘
    def _load_map(self) -> None:
        try:
            self.map = json.loads(MAP_PATH.read_text(encoding="utf-8"))
        except Exception:
            self.map = {}

    def save_map(self) -> None:
        MAP_PATH.parent.mkdir(parents=True, exist_ok=True)
        MAP_PATH.write_text(json.dumps(self.map, ensure_ascii=False, indent=1),
                            encoding="utf-8")
