# -*- coding: utf-8 -*-
"""桥接实拍机位清单：游戏内穿交付袜（行 845620），整袜 8 方位 + 左右脚 8 向 + 袜口近景。

用法：python tools/sock_shell/live_shots_cmd.py
输出 work/bridge/cmd_socks_live.json；再跑
  python -m mw live round --cmd-json work/bridge/cmd_socks_live.json --dest out/scratch/sock_live --timeout 900
  python tools/sock_shell/live_sheets.py out/scratch/sock_live
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
OUT = os.path.join(REPO, 'work', 'bridge', 'cmd_socks_live.json')

BASE = {
    "subject": "full",
    "pose": "default",
    "cstate": "all:clothing",
    "cloth": "top:-1,bot:-1,panst:-1,gloves:-1,socks:845620,shoes:-1",
    "clothPath": "reload",
    "fov": 24,
    "margin": 1.15,
    "size": [1280, 720],
}
cmds = []

# A 整袜 8 方位（竖构图：full 锚点 + 收紧的盒，覆盖两腿与吊袜带）
for yaw in (0, 45, 90, 135, 180, 225, 270, 315):
    c = dict(BASE)
    c.update({"part": "full", "box": [0.36, 0.86, 0.36], "target": [0, -0.42, 0],
              "yaw": yaw, "pitch": 8, "out": "live_whole_%03d.png" % yaw})
    cmds.append(c)

# B 左右脚 8 向（foot 锚点，盒加高到 0.16 以带进踝口与袜口）
for side in ("L", "R"):
    for tag, yaw, pitch in (("000", 0, 5), ("045", 45, 10), ("090", 90, 5), ("135", 135, 5),
                            ("180", 180, 5), ("270", 270, 5), ("top", 0, 72),
                            ("bot", 0, -55)):
        c = dict(BASE)
        c.update({"part": "foot", "side": side, "box": [0, 0.16, 0],
                  "yaw": yaw, "pitch": pitch, "out": "live_foot_%s_%s.png" % (side, tag)})
        cmds.append(c)

# C 袜口近景：左腿膝（短袜口/边带）、右腿大腿（长袜口）
for side, part, tag in (("L", "knee", "knee"), ("R", "leg", "thigh")):
    for nm, yaw in (("front", 0), ("side", 90 if side == "L" else 270), ("back", 180)):
        c = dict(BASE)
        c.update({"part": part, "side": side, "yaw": yaw, "pitch": 5,
                  "out": "live_cuff_%s_%s.png" % (tag, nm)})
        cmds.append(c)


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(cmds, f, ensure_ascii=False, indent=1)
    print('wrote %s (%d shots)' % (OUT, len(cmds)))


if __name__ == '__main__':
    main()
