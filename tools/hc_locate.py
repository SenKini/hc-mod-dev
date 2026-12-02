"""UI 元素定位：橙色 chip（按钮/图标）检测 + 模板匹配 + 点击校验。

坐标口径与 hc_ui 一致：游戏客户区像素，1920x1080。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "assets" / "ui"


@dataclass
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2

    @property
    def box(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.x + self.w, self.y + self.h

    def as_dict(self) -> dict:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}

    @classmethod
    def from_seq(cls, seq) -> "Rect":
        return cls(int(seq[0]), int(seq[1]), int(seq[2]), int(seq[3]))


def chips(img: Image.Image, region: tuple[int, int, int, int] | None = None,
          min_w: int = 25, min_h: int = 18, mask: str = "orange",
          fill_min: float = 0.35) -> list[Rect]:
    """找橙色圆角 chip 的外框（含边框）。

    mask='orange'  浅金填充+橙边（主按钮/图标）
    mask='panel'   深棕半透明面板
    """
    a = np.asarray(img.convert("RGB")).astype(np.int16)
    if region:
        x0, y0, x1, y1 = region
        a = a[y0:y1, x0:x1]
    else:
        x0 = y0 = 0
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    if mask == "orange":
        m = (r > 215) & (g > 150) & (b < 205) & (r - b > 45)
    elif mask == "panel":
        m = (r > 25) & (r < 120) & (g > 15) & (b < 90)
    else:
        raise ValueError(mask)
    m = ndimage.binary_closing(m, np.ones((3, 3)))
    lab, n = ndimage.label(m)
    out: list[Rect] = []
    for i, sl in enumerate(ndimage.find_objects(lab), start=1):
        if sl is None:
            continue
        h = sl[0].stop - sl[0].start
        w = sl[1].stop - sl[1].start
        if w < min_w or h < min_h:
            continue
        fill = float((lab[sl] == i).mean())
        if fill < fill_min:
            continue
        out.append(Rect(sl[1].start + x0, sl[0].start + y0, w, h))
    out.sort(key=lambda r_: (r_.y // 12, r_.x))
    return out


def match(img: Image.Image, tpl: Image.Image, region=None, thresh: float = 0.82) -> list[tuple[float, int, int]]:
    """归一化互相关模板匹配（scipy FFT）。返回 [(score, x, y)]，坐标是模板左上角。"""
    a = np.asarray(img.convert("L")).astype(np.float32)
    t = np.asarray(tpl.convert("L")).astype(np.float32)
    ox = oy = 0
    if region:
        x0, y0, x1, y1 = region
        a = a[y0:y1, x0:x1]
        ox, oy = x0, y0
    if t.shape[0] > a.shape[0] or t.shape[1] > a.shape[1]:
        return []
    t = t - t.mean()
    tn = float(np.sqrt((t * t).sum())) or 1.0
    from scipy.signal import fftconvolve

    ones = np.ones_like(t)
    s = fftconvolve(a, t[::-1, ::-1], mode="valid")
    s1 = fftconvolve(a, ones[::-1, ::-1], mode="valid")
    s2 = fftconvolve(a * a, ones[::-1, ::-1], mode="valid")
    n = t.size
    var = s2 - s1 * s1 / n
    var[var < 1e-6] = 1e-6
    ncc = s / (np.sqrt(var) * tn)
    out = [(float(ncc[y, x]), x + ox, y + oy) for y, x in zip(*np.nonzero(ncc >= thresh))]
    out.sort(reverse=True)
    return out


def save_crop(img: Image.Image, rect: Rect, name: str) -> Path:
    UI_DIR.mkdir(parents=True, exist_ok=True)
    p = UI_DIR / f"{name}.png"
    img.crop(rect.box).save(p)
    return p


def load_map(name: str) -> dict:
    p = UI_DIR / f"{name}.json"
    return json.loads(p.read_text(encoding="utf-8"))


def save_map(name: str, data: dict) -> Path:
    UI_DIR.mkdir(parents=True, exist_ok=True)
    p = UI_DIR / f"{name}.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return p
