# -*- coding: utf-8 -*-
"""桥接诊断机位清单：游戏姿态下 dump 交付袜 + 素体（BakeMesh 已蒙皮），各带一张占位 shot
（bridge round 要求每条 cmd 至少出一张 PNG 才算完成）。

用法：python tools/sock_shell/live_diag_cmd.py
输出 work/bridge/cmd_sock_diag2.json；再跑
  python -m mw live round --cmd-json work/bridge/cmd_sock_diag2.json --dest out/scratch/sock_diag --timeout 600
  python tools/sock_shell/gamepose_diag.py
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
OUT = os.path.join(REPO, 'work', 'bridge', 'cmd_sock_diag2.json')

BASE = {
    "subject": "full",
    "pose": "default",
    "cstate": "all:clothing",
    "cloth": "top:-1,bot:-1,panst:-1,gloves:-1,socks:845620,shoes:-1",
    "clothPath": "reload",
    "fov": 24,
    "margin": 1.15,
    "size": [640, 360],
    "shot": 1,
    "part": "torso",
    "yaw": 0,
    "pitch": 5,
    "meshBaked": 1,
}


def main():
    cmds = []
    for nm, fn, out in (("o_cf_socks", "dbg2_socks_pose.txt", "diag_socks.png"),
                        ("o_body", "dbg2_body_pose.txt", "diag_body.png")):
        c = dict(BASE)
        c.update({"meshDump": nm, "meshFile": fn, "out": out})
        cmds.append(c)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(cmds, f, ensure_ascii=False, indent=1)
    print('wrote %s (%d commands)' % (OUT, len(cmds)))


if __name__ == '__main__':
    main()
