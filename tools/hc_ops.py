"""HoneyCome 女角色创建界面 —— 命令行操作脚本。

覆盖「启动游戏 → 标题 → 创建角色 → 女角色」这一段界面，按手册的操作逐条给出子命令。

示例::

    py tools/hc_ops.py calibrate
    py tools/hc_ops.py enter
    py tools/hc_ops.py cat 1
    py tools/hc_ops.py rows 1
    py tools/hc_ops.py sub 1 0                # 身体 → 全身（返回面板框）
    py tools/hc_ops.py slider 0 70            # 第 0 个滑块（身高）设成 70
    py tools/hc_ops.py grid 6                 # 类型网格第 6 格
    py tools/hc_ops.py camera orbit 120 0
    py tools/hc_ops.py camera zoom -3
    py tools/hc_ops.py dialog no
    py tools/hc_ops.py btn save-new
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import hc_ui as u  # noqa: E402
from hc_cc import CATEGORY_NAMES, CC  # noqa: E402

BUTTONS = {
    "delete": CC.BTN_DELETE,
    "overwrite": CC.BTN_OVERWRITE,
    "save-new": CC.BTN_SAVE_NEW,
}


def _panel(cc: CC, cat: int, row: int):
    panel = cc.select(cat, row)
    if panel is None:
        print(json.dumps({"panel": None, "category": cat, "row": row,
                          "note": "该子分类没有独立面板"}, ensure_ascii=False))
        return None
    cc.shot(f"panel_{cat}_{row}")
    print(json.dumps({"panel": list(panel.bbox),
                      "category": CATEGORY_NAMES[cat], "row": row}, ensure_ascii=False))
    return panel


def main() -> None:
    ap = argparse.ArgumentParser(description="HoneyCome 女角色创建界面操作")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("calibrate", help="反推并补偿鼠标注入偏移")
    sub.add_parser("enter", help="标题画面 → 创建角色 → 女角色，等待载入")
    sub.add_parser("state", help="打印当前状态（是否在捏人 / 列表 / 弹窗）")

    sp = sub.add_parser("cat", help="切换主菜单分类")
    sp.add_argument("index", type=int, help="0面部 1身体 2头发 3服装 4配件 5简易生成 6服饰搭配复制 7角色设定 8系统")

    sp = sub.add_parser("rows", help="实测该分类的子分类行（并缓存）")
    sp.add_argument("cat", type=int)
    sp.add_argument("--refresh", action="store_true")

    sp = sub.add_parser("sub", help="选子分类，打开面板")
    sp.add_argument("cat", type=int)
    sp.add_argument("row", type=int)

    sp = sub.add_parser("slider", help="设面板里第 N 个滑块的值")
    sp.add_argument("index", type=int)
    sp.add_argument("value", type=int)
    sp.add_argument("--cat", type=int, default=None)
    sp.add_argument("--row", type=int, default=None)

    sp = sub.add_parser("sliders", help="列出面板里的滑块")
    sp.add_argument("--cat", type=int, default=None)
    sp.add_argument("--row", type=int, default=None)

    sp = sub.add_parser("grid", help="点类型/颜色网格的第 N 格")
    sp.add_argument("index", type=int, nargs="?", default=0)
    sp.add_argument("--list", action="store_true", help="只列出格子，不点")

    sp = sub.add_parser("dialog", help="处理弹窗")
    sp.add_argument("answer", choices=["yes", "no", "x", "auto"])

    sp = sub.add_parser("btn", help="右侧面板底部按钮（删除/覆盖保存/新建保存）")
    sp.add_argument("name", choices=sorted(BUTTONS))

    sp = sub.add_parser("camera", help="相机：orbit 旋转 / zoom 缩放")
    sp.add_argument("action", choices=["orbit", "zoom"])
    sp.add_argument("a", type=float)
    sp.add_argument("b", type=float, nargs="?", default=0.0)

    sp = sub.add_parser("dump", help="截屏并保存到 work/shots")
    sp.add_argument("name")

    args = ap.parse_args()
    cc = CC()
    cc.activate()

    if args.cmd == "calibrate":
        print(json.dumps(cc.calibrate(), ensure_ascii=False))
    elif args.cmd == "enter":
        cc.guard()
        ok = cc.enter_female_creator()
        print(json.dumps({"in_creator": ok}, ensure_ascii=False))
    elif args.cmd == "state":
        print(json.dumps({"in_creator": cc.in_creator(), "list_open": cc.list_open(),
                          "dialog_open": cc.dialog_open()}, ensure_ascii=False))
    elif args.cmd == "cat":
        cc.guard()
        cc.open_category(args.index)
        print(json.dumps({"category": args.index, "name": CATEGORY_NAMES[args.index],
                          "list_open": cc.list_open()}, ensure_ascii=False))
    elif args.cmd == "rows":
        cc.guard()
        geo = cc.list_geometry(args.cat, refresh=args.refresh)
        print(json.dumps(geo, ensure_ascii=False))
    elif args.cmd == "sub":
        cc.guard()
        _panel(cc, args.cat, args.row)
    elif args.cmd == "sliders":
        cc.guard()
        if args.cat is not None and args.row is not None:
            _panel(cc, args.cat, args.row)
        rows = cc.slider_rows()
        def enc(v):
            if isinstance(v, tuple):
                return [int(x) for x in v]
            if hasattr(v, "as_dict"):
                return v.as_dict()
            return int(v) if hasattr(v, "item") else v
        print(json.dumps([{k: enc(v) for k, v in r.items()} for r in rows], ensure_ascii=False))
    elif args.cmd == "slider":
        cc.guard()
        if args.cat is not None and args.row is not None:
            _panel(cc, args.cat, args.row)
        before = int(cc.slider_thumb_x(args.index))
        ok = cc.set_slider(args.index, args.value)
        after = int(cc.slider_thumb_x(args.index))
        print(json.dumps({"index": args.index, "value": args.value, "changed": bool(ok),
                          "thumb_x": [before, after]}, ensure_ascii=False))
    elif args.cmd == "grid":
        cc.guard()
        lay = cc.grid_layout()
        if args.list:
            print(json.dumps({k: v for k, v in lay.items() if k != "cells"},
                             ensure_ascii=False))
        elif not lay["cols"]:
            print(json.dumps({"grid": None, "note": "当前面板没有类型网格"}, ensure_ascii=False))
        else:
            x, y = cc.grid_center(args.index)
            ok = cc.click_grid(args.index)
            print(json.dumps({"index": args.index, "xy": [x, y],
                              "cols": lay["cols"], "changed": bool(ok)}, ensure_ascii=False))
    elif args.cmd == "dialog":
        if args.answer == "auto":
            print(json.dumps({"cleared": cc.guard()}, ensure_ascii=False))
        elif args.answer == "x":
            print(json.dumps({"closed": cc.close_dialog()}, ensure_ascii=False))
        else:
            print(json.dumps({"answered": cc.dialog_answer(yes=args.answer == "yes")},
                             ensure_ascii=False))
    elif args.cmd == "btn":
        xy = BUTTONS[args.name]
        cc.click(xy[0], xy[1])
        time.sleep(0.8)
        print(json.dumps({"button": args.name, "xy": list(xy),
                          "dialog": cc.dialog_open()}, ensure_ascii=False))
    elif args.cmd == "camera":
        if args.action == "orbit":
            cc.camera_orbit(int(args.a), int(args.b))
        else:
            cc.camera_zoom(int(args.a))
        print(json.dumps({"camera": args.action}, ensure_ascii=False))
    elif args.cmd == "dump":
        p = cc.shot(args.name)
        print(str(p) if p else "saved")


if __name__ == "__main__":
    main()
