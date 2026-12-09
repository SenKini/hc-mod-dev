# -*- coding: utf-8 -*-
"""Drop a cmd.json into the game's bridge out folder and wait for the PNGs.

The game must already be running with the bridge armed (-hcbridge / HCBRIDGE=1 / enable.flag);
this only talks to the folder, it never starts or stops anything. For a full round use
out/bridge/run_round.py instead.

Usage
-----
  python artifacts/HCHeadBridge/headbridge-client.py --cmd-json .\\cmd.sample.json
  python artifacts/HCHeadBridge/headbridge-client.py --inline '[{"subject":"head","part":"head","dir":"front","out":"x.png"}]'
"""
import argparse
import os
import re
import shutil
import sys
import time

OUT_RE = re.compile(r'"out"\s*:\s*"([^"]+)"')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cmd-json', default=None, help='cmd json file to drop')
    ap.add_argument('--inline', default=None, help='cmd json given on the command line instead')
    ap.add_argument('--out-dir', default=r'D:\game_copy\HC\BepInEx\plugins\HeadBridge_out')
    ap.add_argument('--timeout', type=int, default=180, help='seconds to wait for all shots')
    a = ap.parse_args()

    if not a.cmd_json and not a.inline:
        print('pass --cmd-json <file> or --inline <json>')
        return 2

    os.makedirs(a.out_dir, exist_ok=True)
    dst = os.path.join(a.out_dir, 'cmd.json')

    if a.inline:
        with open(dst, 'w', encoding='utf-8') as f:
            f.write(a.inline)
    else:
        if not os.path.exists(a.cmd_json):
            print('MISSING ' + a.cmd_json)
            return 3
        shutil.copyfile(a.cmd_json, dst)

    # expected outputs = every "out" field in the json
    with open(dst, 'r', encoding='utf-8', errors='replace') as f:
        names = OUT_RE.findall(f.read())
    print('queued %d shots; watching %s' % (len(names), a.out_dir))

    deadline = time.time() + a.timeout
    while time.time() < deadline:
        if all(os.path.exists(os.path.join(a.out_dir, n)) for n in names):
            print('ALL SHOTS PRESENT')
            break
        time.sleep(2)

    for n in names:
        p = os.path.join(a.out_dir, n)
        if os.path.exists(p):
            print('%s %dB' % (n, os.path.getsize(p)))
        else:
            print(n + ' MISSING')

    print('--- tail bridge.log ---')
    log = os.path.join(a.out_dir, 'bridge.log')
    if os.path.exists(log):
        with open(log, 'r', encoding='utf-8', errors='replace') as f:
            for line in f.read().splitlines()[-12:]:
                print(line)
    return 0


if __name__ == '__main__':
    sys.exit(main())
