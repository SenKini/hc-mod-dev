# -*- coding: utf-8 -*-
"""HC game MCP server (stdio, newline-delimited JSON-RPC 2.0).

Wraps the HeadBridge plugin's cmd.json / result.json protocol as MCP tools so an
agent can drive the running game: launch/kill, character cards (new/save/load/
edit/info), scene entry (maker/freeh/title), free-H start with a card, and
screenshots. NSFW renderer filtering is on by default and forced in H scenes.

Transport: MCP stdio (one JSON message per line). Run:  py hc_mcp.py
Game-side contract: docs/preview/13-桥接API.md  (cmd.json keys, result.json).
"""
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
GAME = os.environ.get("HC_ROOT", r"D:\game_copy\HC")
OUTDIR = os.path.join(GAME, "BepInEx", "plugins", "HeadBridge_out")
CMD = os.path.join(OUTDIR, "cmd.json")
RESULT = os.path.join(OUTDIR, "result.json")
LOG = os.path.join(OUTDIR, "bridge.log")
FLAG = os.path.join(OUTDIR, "enable.flag")
EXE = os.path.join(GAME, "HoneyCome.exe")
BRIDGE_DIR = os.path.join(REPO, "out", "bridge")


def log(msg):
    sys.stderr.write("[hc-mcp] %s\n" % msg)
    sys.stderr.flush()


def proc_count():
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq HoneyCome.exe", "/NH"],
                             capture_output=True, text=True).stdout
        return out.count("HoneyCome.exe")
    except Exception:
        return -1


def kill_game():
    subprocess.run(["taskkill", "/F", "/IM", "HoneyCome.exe"], capture_output=True)
    time.sleep(1.0)
    if os.path.exists(FLAG):
        try:
            os.remove(FLAG)  # never leave the bridge armed for a normal launch
        except Exception:
            pass
    return proc_count()


def read_result():
    try:
        with open(RESULT, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def tail_log(n=25):
    try:
        with open(LOG, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        return lines[-n:]
    except Exception:
        return []


def write_cmd(commands):
    os.makedirs(OUTDIR, exist_ok=True)
    data = json.dumps(commands, ensure_ascii=False)
    with open(CMD, "w", encoding="utf-8", newline="\n") as f:
        f.write(data)


def wait_seq(target, timeout):
    """Accumulate every result whose seq advances past the baseline (one per command)."""
    t0 = time.time()
    seen = []
    last_seq = target - len(_pending_cmds) if _pending_cmds else target - 1
    while time.time() - t0 < timeout:
        r = read_result()
        if r and r.get("seq", 0) > last_seq:
            last_seq = r["seq"]
            seen.append(r)
            if last_seq >= target:
                return seen
        time.sleep(0.4)
    return seen or [{"ok": False, "errors": ["timeout waiting result seq>=%d" % target],
                     "log": tail_log(15)}]


_pending_cmds = []


def wait_pngs(names, timeout):
    t0 = time.time()
    pending = set(names)
    while pending and time.time() - t0 < timeout:
        for nm in list(pending):
            if os.path.exists(os.path.join(OUTDIR, nm)):
                pending.discard(nm)
        if pending:
            time.sleep(0.5)
    return [nm for nm in names if os.path.exists(os.path.join(OUTDIR, nm))]


def game_alive():
    return proc_count() > 0


def do_launch(timeout=150):
    if game_alive():
        return {"ok": True, "already_running": True, "log": tail_log(5)}
    kill_game()
    os.makedirs(OUTDIR, exist_ok=True)
    if os.path.exists(FLAG):
        os.remove(FLAG)
    if os.path.exists(RESULT):
        os.remove(RESULT)  # seq restarts at 1 each process; stale file would break baselines
    write_cmd([])  # empty queue -> maker idles at step 99, ready for hot commands
    with open(FLAG, "w") as f:
        f.write("1")
    # baseline the log so a stale ALL DONE from a previous round cannot fake success
    try:
        with open(LOG, "r", encoding="utf-8", errors="replace") as f:
            base_lines = len(f.read().splitlines())
    except Exception:
        base_lines = 0
    subprocess.run(["explorer.exe", EXE], capture_output=True)
    t0 = time.time()
    while time.time() - t0 < timeout:
        lines = tail_log(100000)
        new = lines[base_lines:]
        txt = "\n".join(new)
        if "ALL DONE" in txt or "seq start" in txt:
            time.sleep(2)
            return {"ok": True, "running": True, "log": tail_log(8)}
        if proc_count() == 0 and time.time() - t0 > 20:
            return {"ok": False, "errors": ["game process vanished"], "log": tail_log(30)}
        time.sleep(1)
    return {"ok": False, "errors": ["launch timeout"], "log": tail_log(30)}


def do_send(commands, timeout=240):
    if not game_alive():
        return {"ok": False, "errors": ["game not running; call game_launch first"]}
    global _pending_cmds
    base = read_result()
    base_seq = base.get("seq", 0) if base else 0
    _pending_cmds = commands
    write_cmd(commands)
    target = base_seq + len(commands)
    seen = wait_seq(target, timeout)
    _pending_cmds = []
    outs = [c.get("out") for c in commands if c.get("shot", 1) != 0 and c.get("out")]
    pngs = wait_pngs(outs, 30) if outs else []
    ok = len(seen) >= len(commands) and all(s.get("ok", False) for s in seen)
    return {"ok": ok, "results": seen, "result": seen[-1] if seen else None,
            "pngs": [os.path.join(OUTDIR, p) for p in pngs], "log": tail_log(12)}


def do_round(commands, dest="mcp_round", timeout=420):
    os.makedirs(BRIDGE_DIR, exist_ok=True)
    name = "cmd_mcp.json"
    with open(os.path.join(BRIDGE_DIR, name), "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(commands, ensure_ascii=False))
    p = subprocess.run([sys.executable, os.path.join(BRIDGE_DIR, "run_round.py"),
                        "--cmd-name", name, "--dest-name", dest, "--via-shell",
                        "--timeout", str(timeout)], capture_output=True, text=True)
    dest_dir = os.path.join(BRIDGE_DIR, dest)
    r = None
    rp = os.path.join(dest_dir, "result.json")
    if os.path.exists(rp):
        try:
            with open(rp, "r", encoding="utf-8") as f:
                r = json.load(f)
        except Exception:
            pass
    pngs = [os.path.join(dest_dir, x) for x in os.listdir(dest_dir)] if os.path.isdir(dest_dir) else []
    return {"ok": p.returncode == 0, "returncode": p.returncode, "dest": dest_dir,
            "result": r, "files": pngs, "stdout": (p.stdout or "")[-1500:],
            "stderr": (p.stderr or "")[-800:]}


# ---- tool table -------------------------------------------------------------

TOOLS = [
    {"name": "game_status", "description": "Game process count, last result.json, bridge.log tail.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "game_launch", "description": "Launch HoneyCome with the bridge armed; wait until maker idles.",
     "inputSchema": {"type": "object", "properties": {"timeout": {"type": "number"}}}},
    {"name": "game_kill", "description": "Force-kill HoneyCome and verify process count is 0.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "game_send", "description": "Send raw cmd.json command objects to the running game (hot reload); wait for result.json.",
     "inputSchema": {"type": "object", "properties": {
         "commands": {"type": "array", "items": {"type": "object"}},
         "timeout": {"type": "number"}}, "required": ["commands"]}},
    {"name": "game_round", "description": "Full lifecycle round: launch -> commands -> collect PNGs to out/bridge/<dest> -> kill.",
     "inputSchema": {"type": "object", "properties": {
         "commands": {"type": "array", "items": {"type": "object"}},
         "dest": {"type": "string"}, "timeout": {"type": "number"}}, "required": ["commands"]}},
    {"name": "card_new", "description": "Reset the maker character to a fresh default (new card).",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "card_save", "description": "Save current maker character as a card PNG (name or full path).",
     "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "card_load", "description": "Load a character card into the maker (name or full path).",
     "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "card_info", "description": "Read current character info (name/personality/headId/...) into result.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "card_edit", "description": "Edit character info: 'lastname=..;firstname=..;personality=..;birthMonth=..;birthDay=..;bloodType=..'.",
     "inputSchema": {"type": "object", "properties": {"spec": {"type": "string"}}, "required": ["spec"]}},
    {"name": "scene_enter", "description": "Enter a scene: maker | freeh | title.",
     "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "freeh_start", "description": "Start free H with a character card (enters the H scene, male partner auto-filled so the game places the characters). NSFW filtering forced on. result.json carries pos + hstate.",
     "inputSchema": {"type": "object", "properties": {
         "card": {"type": "string"}, "map": {"type": "integer"},
         "male": {"type": "string", "description": "male card name under UserData/chara/male (default: first male card)"},
         "shot": {"type": "boolean"}, "out": {"type": "string"}}, "required": ["card"]}},
    {"name": "screenshot", "description": "Take a screenshot with arbitrary cmd.json keys (subject/part/dir/expr/head/...).",
     "inputSchema": {"type": "object", "properties": {"params": {"type": "object"}}, "required": ["params"]}},
]


def call_tool(name, args):
    if name == "game_status":
        return {"running": game_alive(), "processes": proc_count(),
                "result": read_result(), "log": tail_log(25)}
    if name == "game_launch":
        return do_launch(args.get("timeout", 150))
    if name == "game_kill":
        n = kill_game()
        return {"ok": n == 0, "processes": n}
    if name == "game_send":
        return do_send(args["commands"], args.get("timeout", 240))
    if name == "game_round":
        return do_round(args["commands"], args.get("dest", "mcp_round"), args.get("timeout", 420))
    if name == "card_new":
        return do_send([{"cardNew": 1, "cardInfo": 1, "shot": 0}])
    if name == "card_save":
        return do_send([{"cardSave": args["name"], "cardInfo": 1, "shot": 0}])
    if name == "card_load":
        return do_send([{"cardLoad": args["name"], "cardInfo": 1, "shot": 0}])
    if name == "card_info":
        return do_send([{"cardInfo": 1, "shot": 0}])
    if name == "card_edit":
        return do_send([{"cardEdit": args["spec"], "cardInfo": 1, "shot": 0}])
    if name == "scene_enter":
        return do_send([{"scene": args["name"], "shot": 0}])
    if name == "freeh_start":
        cur = read_result() or {}
        cmds = []
        if cur.get("scene") not in ("freeh", "hscene"):
            cmds.append({"scene": "freeh", "shot": 0})   # avoid a redundant FreeH reload (race)
        cmds.append({"hstart": args["card"], "hmap": args.get("map", 0),
                     "hmale": args.get("male") or "", "shot": 0})
        if args.get("shot", True):
            cmds.append({"subject": "full", "frame": 0, "out": args.get("out", "freeh.png"),
                         "size": [1280, 720]})
        return do_send(cmds, 300)
    if name == "screenshot":
        p = dict(args.get("params", {}))
        p.setdefault("out", "shot.png")
        return do_send([p])
    return {"ok": False, "errors": ["unknown tool " + name]}


def main():
    # MCP stdio is UTF-8; Windows locale (cp936) would otherwise mangle non-ASCII payloads
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    log("server up; game=%s out=%s" % (GAME, OUTDIR))
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception as e:
            log("bad json: %s" % e)
            continue
        mid = msg.get("id")
        method = msg.get("method", "")
        if method == "initialize":
            resp = {"protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "hc-game-mcp", "version": "1.0.0"}}
        elif method == "notifications/initialized":
            continue
        elif method == "ping":
            resp = {}
        elif method == "tools/list":
            resp = {"tools": TOOLS}
        elif method == "tools/call":
            pn = msg.get("params", {})
            try:
                out = call_tool(pn.get("name", ""), pn.get("arguments", {}) or {})
                resp = {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                        "isError": not out.get("ok", True)}
            except Exception as e:
                resp = {"content": [{"type": "text", "text": json.dumps({"ok": False, "errors": [str(e)]})}],
                        "isError": True}
        else:
            if mid is None:
                continue
            resp = {"error": {"code": -32601, "message": "method not found: " + method}}
        if mid is not None:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": resp}, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()