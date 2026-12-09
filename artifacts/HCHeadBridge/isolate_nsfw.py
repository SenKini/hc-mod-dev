# -*- coding: utf-8 -*-
"""Move the three adult-scene plugins out of the load path, and put them back.

Nothing is deleted: a file only ever moves between
  BepInEx\\plugins\\  <->  BepInEx\\plugins_NSFW_disabled\\
  BepInEx\\config\\   <->  BepInEx\\config_NSFW_disabled\\
so a normal launch is never permanently changed. The bridge itself does not need this (it stays in
the maker and filters at render level); use it when you want the hard guarantee.

Usage
-----
  python artifacts/HCHeadBridge/isolate_nsfw.py --on
  python artifacts/HCHeadBridge/isolate_nsfw.py --off
  python artifacts/HCHeadBridge/isolate_nsfw.py            # same as --status
"""
import argparse
import os
import shutil
import sys

BEP = r'D:\game_copy\HC\BepInEx'

PAIRS = [
    ('HC_Ahegao.dll', 'plugins', 'plugins_NSFW_disabled'),
    ('HC_HSceneBreastJiggle.dll', 'plugins', 'plugins_NSFW_disabled'),
    ('HC_PovX.dll', 'plugins', 'plugins_NSFW_disabled'),
    ('HC_Ahegao.cfg', 'config', 'config_NSFW_disabled'),
    ('HC_HSceneBreastJiggle.cfg', 'config', 'config_NSFW_disabled'),
    ('jp.illgames.hc_povx.cfg', 'config', 'config_NSFW_disabled'),
]


def show_state():
    for name, live, dead in PAIRS:
        live_path = os.path.join(BEP, live, name)
        dead_path = os.path.join(BEP, dead, name)
        if os.path.exists(live_path):
            where = 'LIVE (loads on every launch)'
        elif os.path.exists(dead_path):
            where = 'ISOLATED'
        else:
            where = 'MISSING'
        print('  ' + name.ljust(28) + where)


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--on', action='store_true', help='move them out of the load path')
    g.add_argument('--off', action='store_true', help='move them back')
    g.add_argument('--status', action='store_true', help='where they are now (default)')
    a = ap.parse_args()

    if a.status or not (a.on or a.off):
        print('NSFW plugin state:')
        show_state()
        return 0

    for name, live, dead in PAIRS:
        # --on means "out of the load path": live -> dead. --off walks it back.
        src = os.path.join(BEP, live if a.on else dead, name)
        if not os.path.exists(src):
            continue
        dst_dir = os.path.join(BEP, dead if a.on else live)
        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, name)
        if os.path.exists(dst):
            print('SKIP (target exists): ' + dst)
            continue
        shutil.move(src, dst)
        print('MOVED %s -> %s' % (name, 'isolated' if a.on else 'live'))

    print('')
    show_state()
    return 0


if __name__ == '__main__':
    sys.exit(main())
