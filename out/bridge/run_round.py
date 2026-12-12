# -*- coding: utf-8 -*-
"""One bridge round: clean -> arm -> launch -> wait for shots -> collect -> kill.

Flow (docs/preview/13-桥接API.md §9):
  a) make sure no HoneyCome.exe is left over (taskkill /F /IM, then verify 0)
  b) delete old PNGs in HeadBridge_out (bridge.log / cmd.json / facts.txt kept)
  c) copy out/bridge/<cmd-name> over HeadBridge_out\\cmd.json
  d) write HeadBridge_out\\enable.flag (arming)
  e) launch through explorer.exe (shell) so the child does not inherit the host's tsbx.dll;
     the bridge reads enable.flag instead of a command line switch
  f) poll HeadBridge_out until every "out" name from the cmd json exists (default 300s),
     tailing bridge.log while waiting
  g) copy the shots into out/bridge/<dest-name>/
  h) taskkill /F /IM HoneyCome.exe and verify the process count is 0
  i) delete enable.flag
Every exit path (success, timeout, Ctrl-C, exception) still removes the flag and kills the game.

Usage
-----
  python out/bridge/run_round.py --cmd-name cmd_round185.json --dest-name round185
  python out/bridge/run_round.py --cmd-name cmd_round185.json --dest-name round185 --no-via-shell
  python out/bridge/run_round.py --cmd-name cmd_round185.json --dest-name round185 --timeout 420
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import time

PROC = "HoneyCome.exe"
GAME_DIR = r"D:\game_copy\HC"
GAME_EXE = os.path.join(GAME_DIR, PROC)
OUT_DIR = os.path.join(GAME_DIR, r"BepInEx\plugins\HeadBridge_out")
CMD_DST = os.path.join(OUT_DIR, "cmd.json")
FLAG = os.path.join(OUT_DIR, "enable.flag")
LOG = os.path.join(OUT_DIR, "bridge.log")

OUT_RE = re.compile(r'"out"\s*:\s*"([^"]+)"')
KEEP = {"bridge.log", "cmd.json", "facts.txt"}

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BRIDGE = os.path.join(ROOT, "out", "bridge")


def say(msg):
    print("ROUND> " + msg, flush=True)


# ---------------------------------------------------------------- process helpers
def proc_count():
    """Number of running HoneyCome.exe (0 if tasklist says so)."""
    try:
        p = subprocess.run(["tasklist", "/FI", "IMAGENAME eq " + PROC, "/NH"],
                           capture_output=True, text=True, errors="replace")
    except Exception as e:  # tasklist missing -> assume unknown, report -1
        say("tasklist failed: %s" % e)
        return -1
    n = 0
    for line in p.stdout.splitlines():
        if line.lower().startswith(PROC.lower()):
            n += 1
    return n


def kill_game(wait=20.0):
    """taskkill /F /IM and verify the count reaches 0."""
    n = proc_count()
    if n == 0:
        return True
    say("%d x %s running -> taskkill /F /IM %s" % (n, PROC, PROC))
    subprocess.run(["taskkill", "/F", "/IM", PROC], capture_output=True, text=True, errors="replace")
    t0 = time.time()
    while time.time() - t0 < wait:
        time.sleep(0.5)
        if proc_count() == 0:
            say("process count now 0")
            return True
    say("WARNING: %s still alive after taskkill (%s)" % (PROC, proc_count()))
    return False


# ---------------------------------------------------------------- folder helpers
def clear_pngs():
    """Delete stale PNGs; keep bridge.log / cmd.json / facts.txt."""
    if not os.path.isdir(OUT_DIR):
        os.makedirs(OUT_DIR, exist_ok=True)
        say("created %s" % OUT_DIR)
        return 0
    n = 0
    for fn in sorted(os.listdir(OUT_DIR)):
        p = os.path.join(OUT_DIR, fn)
        if not os.path.isfile(p) or fn in KEEP:
            continue
        if fn.lower().endswith(".png"):
            try:
                os.remove(p)
                n += 1
            except Exception as e:
                say("could not delete %s: %s" % (fn, e))
    say("cleared %d old PNG(s), kept %s" % (n, sorted(KEEP)))
    return n


def out_names(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return OUT_RE.findall(f.read())


def tail(path, state):
    """Print new lines of the bridge log since the last call."""
    if not os.path.exists(path):
        return state
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except Exception:
        return state
    for line in lines[state:]:
        print("LOG>   " + line, flush=True)
    return len(lines)


def remove_flag():
    try:
        if os.path.exists(FLAG):
            os.remove(FLAG)
            say("removed enable.flag")
    except Exception as e:
        say("could not remove enable.flag: %s" % e)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="one HC head-bridge round")
    ap.add_argument("--cmd-name", required=True, help="cmd json file name under out/bridge/")
    ap.add_argument("--dest-name", required=True, help="collect the shots into out/bridge/<dest-name>/")
    ap.add_argument("--via-shell", dest="via_shell", action="store_true", default=True,
                    help="launch through explorer.exe + enable.flag (default)")
    ap.add_argument("--no-via-shell", dest="via_shell", action="store_false",
                    help="spawn HoneyCome.exe -hcbridge directly (only outside an injected shell)")
    ap.add_argument("--timeout", type=int, default=300, help="seconds to wait for all shots")
    ap.add_argument("--settle", type=int, default=15, help="extra seconds to keep the game alive before killing")
    a = ap.parse_args()

    src_cmd = os.path.join(BRIDGE, a.cmd_name)
    dest = os.path.join(BRIDGE, a.dest_name)
    if not os.path.exists(src_cmd):
        say("MISSING cmd json: %s" % src_cmd)
        return 2
    if not os.path.exists(GAME_EXE):
        say("MISSING game exe: %s" % GAME_EXE)
        return 2

    names = out_names(src_cmd)
    say("cmd=%s shots=%d dest=%s via_shell=%s timeout=%ds" % (a.cmd_name, len(names), a.dest_name, a.via_shell, a.timeout))

    tailpos = 0
    ok = False
    missing = list(names)
    try:
        # a) no leftover process
        remove_flag()                       # stale arming from an earlier round
        if not kill_game():
            say("abort: could not clear leftover %s" % PROC)
            return 4
        say("step a: no %s running" % PROC)

        # b) clean old shots + stale result (seq restarts at 1 each process)
        clear_pngs()
        try:
            if os.path.exists(os.path.join(OUT_DIR, "result.json")):
                os.remove(os.path.join(OUT_DIR, "result.json"))
        except Exception:
            pass

        # c) drop cmd.json
        os.makedirs(OUT_DIR, exist_ok=True)
        shutil.copyfile(src_cmd, CMD_DST)
        say("step c: cmd.json written (%d bytes)" % os.path.getsize(CMD_DST))

        # d) arm
        if a.via_shell:
            with open(FLAG, "w", encoding="utf-8") as f:
                f.write("run_round %s\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
            say("step d: enable.flag armed")

        # e) launch
        tailpos = tail(LOG, tailpos)
        if a.via_shell:
            subprocess.Popen(["explorer.exe", GAME_EXE], cwd=GAME_DIR)
            say("step e: launched via explorer.exe (no argv, armed by enable.flag)")
        else:
            subprocess.Popen([GAME_EXE, "-hcbridge"], cwd=GAME_DIR)
            say("step e: launched directly with -hcbridge")
        t_launch = time.time()

        # f) poll
        deadline = t_launch + a.timeout
        last_report = 0.0
        seen_proc = False
        while time.time() < deadline:
            got = [n for n in names if os.path.exists(os.path.join(OUT_DIR, n))]
            if names and len(got) == len(names):
                ok = True
                break
            if not names:
                # action-only round: completion is the plugin's ALL DONE (or a result write)
                try:
                    with open(LOG, "r", encoding="utf-8", errors="replace") as lf:
                        if "ALL DONE" in lf.read():
                            ok = True
                            break
                except Exception:
                    pass
            tailpos = tail(LOG, tailpos)
            nproc = proc_count()
            if nproc > 0:
                seen_proc = True
            elif seen_proc and time.time() - t_launch > 20:
                say("game process gone before all shots appeared (%d/%d)" % (len(got), len(names)))
                break
            now = time.time()
            if now - last_report > 15:
                last_report = now
                say("waiting ... %d/%d shots, proc=%s, %.0fs elapsed" % (
                    len(got), len(names), nproc, now - t_launch))
            time.sleep(2)
        tailpos = tail(LOG, tailpos)

        # g) collect
        os.makedirs(dest, exist_ok=True)
        missing = [n for n in names if not os.path.exists(os.path.join(OUT_DIR, n))]
        for n in names:
            s = os.path.join(OUT_DIR, n)
            if os.path.exists(s):
                shutil.copyfile(s, os.path.join(dest, n))
        got = len(names) - len(missing)
        say("step g: collected %d/%d shots -> %s" % (got, len(names), dest))
        if missing:
            say("MISSING shots: %s" % missing)
        for extra in ("bridge.log", "facts.txt", "result.json", "types.txt", "live.txt", "type_scan.txt"):
            s = os.path.join(OUT_DIR, extra)
            if os.path.exists(s):
                try:
                    shutil.copyfile(s, os.path.join(dest, extra))
                except Exception:
                    pass

        if not ok:
            time.sleep(min(a.settle, 2))
            return 1
        say("ALL SHOTS PRESENT in %.0fs" % (time.time() - t_launch))
        return 0
    finally:
        # h) kill, i) disarm - on every path
        kill_game()
        remove_flag()
        n = proc_count()
        say("finally: proc=%s flag=%s" % (n, "present" if os.path.exists(FLAG) else "absent"))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("interrupted")
        sys.exit(130)