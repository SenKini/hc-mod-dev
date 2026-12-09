# -*- coding: utf-8 -*-
"""One-shot bridge capture round: clean outputs, start the game, feed cmd.json, wait, kill.

Only file moves plus process control; no screen capture of any kind. Self-locating: repo root is two
levels above this script (out\\bridge\\ -> repo).

Usage
-----
  python out/bridge/run_round.py --cmd-name cmd_round194.json --dest-name round194
  python out/bridge/run_round.py --cmd-name cmd_round194.json --dest-name round194 --via-shell

--via-shell launches through the user's shell (explorer.exe) instead of as our child process. Needed
when the caller is a sandboxed host: a child process there inherits an injected DLL the game crashes
on. The shell cannot pass arguments, so the arming flag file is written first.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
OUT_DIR = r'D:\game_copy\HC\BepInEx\plugins\HeadBridge_out'
GAME = r'D:\game_copy\HC\HoneyCome.exe'

OUT_RE = re.compile(r'"out"\s*:\s*"([^"]+)"')
EXE_TAG = '"honeycome.exe"'


def log(msg):
    print(msg)
    sys.stdout.flush()


def game_procs():
    """How many HoneyCome processes are alive. tasklist prints a localised 'no tasks' line when the
    filter matches nothing, so count rows that actually start with the image name."""
    try:
        p = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq HoneyCome.exe', '/NH', '/FO', 'CSV'],
                           capture_output=True)
    except Exception as e:
        log('TASKLIST_ERR ' + str(e))
        return -1
    text = (p.stdout or b'').decode('utf-8', 'replace')
    return sum(1 for line in text.splitlines() if line.strip().lower().startswith(EXE_TAG))


def kill_game():
    try:
        subprocess.run(['taskkill', '/F', '/IM', 'HoneyCome.exe'], capture_output=True)
    except Exception as e:
        log('TASKKILL_ERR ' + str(e))


def read_text(path):
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        return f.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cmd-name', default='cmd_round1.json')
    ap.add_argument('--dest-name', default='round1')
    ap.add_argument('--boot-timeout', type=int, default=300)
    ap.add_argument('--shot-timeout', type=int, default=300)
    ap.add_argument('--via-shell', action='store_true')
    a = ap.parse_args()

    cmd_json = os.path.join(HERE, a.cmd_name)
    dest = os.path.join(HERE, a.dest_name)
    flag = os.path.join(OUT_DIR, 'enable.flag')
    log_path = os.path.join(OUT_DIR, 'bridge.log')

    log('ROOT ' + ROOT)
    if not os.path.exists(cmd_json):
        log('CMD %s exists=False' % cmd_json)
        return 2
    log('CMD %s exists=True' % cmd_json)
    wanted = OUT_RE.findall(read_text(cmd_json))
    log('WANTED ' + ', '.join(wanted))

    os.makedirs(OUT_DIR, exist_ok=True)
    for n in wanted:
        p = os.path.join(OUT_DIR, n)
        if os.path.exists(p):
            os.remove(p)
    before = 0
    if os.path.exists(log_path):
        before = len(read_text(log_path).splitlines())
        os.remove(log_path)
    log('LOG_LINES_BEFORE %d' % before)

    running = game_procs()
    if running > 0:
        log('GAME_ALREADY_RUNNING')
        return 3

    # -hcbridge is the only thing that arms the plugin: a plain double-click launch stays inert.
    if a.via_shell:
        with open(flag, 'w', encoding='ascii') as f:
            f.write('arm')
        subprocess.Popen(['explorer.exe', GAME])
        log('LAUNCHED (shell + enable.flag)')
    else:
        subprocess.Popen([GAME, '-hcbridge'], cwd=os.path.dirname(GAME))
        log('LAUNCHED (-hcbridge)')

    entered = False
    t0 = time.time()
    while time.time() - t0 < a.boot_timeout:
        if os.path.exists(log_path):
            txt = read_text(log_path)
            if 'enter CharaCustom' in txt:
                entered = True
                break
            if 'ERR ' in txt:
                errs = [ln for ln in txt.splitlines() if 'ERR ' in ln][-3:]
                log('BRIDGE_ERR ' + ' | '.join(errs))
        time.sleep(3)
    log('ENTERED %s after %ds' % (entered, int(time.time() - t0)))

    # the plugin reads the flag once, in Load: drop it now so the next normal launch stays inert
    if a.via_shell and os.path.exists(flag):
        os.remove(flag)
    if not entered:
        kill_game()
        log('PROC_AFTER_KILL %d' % game_procs())
        return 4

    time.sleep(5)
    shutil.copyfile(cmd_json, os.path.join(OUT_DIR, 'cmd.json'))
    log('CMD_DROPPED ' + time.strftime('%H:%M:%S', time.localtime(os.path.getmtime(os.path.join(OUT_DIR, 'cmd.json')))))

    t1 = time.time()
    while time.time() - t1 < a.shot_timeout:
        if all(os.path.exists(os.path.join(OUT_DIR, n)) for n in wanted):
            break
        time.sleep(3)

    os.makedirs(dest, exist_ok=True)
    for n in wanted:
        src = os.path.join(OUT_DIR, n)
        if os.path.exists(src):
            shutil.copyfile(src, os.path.join(dest, n))
            log('SHOT %s %dB %s' % (n, os.path.getsize(src),
                                    time.strftime('%H:%M:%S', time.localtime(os.path.getmtime(src)))))
        else:
            log('MISSING ' + n)

    if os.path.exists(log_path):
        log('--- bridge.log tail ---')
        for line in read_text(log_path).splitlines()[-30:]:
            log(line)

    kill_game()
    time.sleep(5)
    log('PROC_AFTER_KILL %d' % game_procs())
    # belt and braces: never leave the arming flag behind, whatever path got us here
    if a.via_shell and os.path.exists(flag):
        os.remove(flag)
    log('FLAG_LEFT %s' % os.path.exists(flag))
    return 0


if __name__ == '__main__':
    sys.exit(main())
