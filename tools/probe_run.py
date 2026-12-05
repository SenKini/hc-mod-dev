"""T02 真值采集：一条命令完成 装插件 → 启动游戏 → 进捏人 → 逐件应用 → 落运行时真值 → 退出 → 校验。

用法::

    python tools/probe_run.py --items 22:cloth:105
    python tools/probe_run.py --items 22:cloth:105,Hanabi_845050:accessory:122:0,...
    python tools/probe_run.py --items ... --timeout 900 --keep-open      # 调试：采完不关游戏

产出（work/probe/）：
    on/<item>.json  on/<item>_on.png     穿上时的运行时快照 + 同机位截图
    off/<item>.json off/<item>_off.png   不穿时的运行时快照 + 同机位截图
    on/<item>_solo_on.png                 solo 态（只留该件 + 素体 o_body + 头部基础网格）的穿上截图
    off/<item>_solo_off.png               solo 态的不穿截图（只留素体 + 头部基础网格）
    run/<id>/report.json                 本次运行报告（耗时、进程清理、LogOutput 摘录）
    index.md                             样本表

四张 PNG 全部是件区裁剪图：裁剪框 = solo on/off 差分包围盒每边外扩 48 px 后 clamp 到画布，
每份 JSON 的 `crop:{x,y,w,h,w0,h0}` 记裁剪框与原画布尺寸；整帧不落盘。

`solo` 两套图与 `_on/_off` 同机位；每份 JSON 的 `solo` 段记 `hiddenCount` / `keptRenderers` /
`itemRendererCount` / `baseMissing`，据此把默认内衣、默认刘海、其它件、指甲排除在差分之外。

依赖只有 Python 标准库；插件由本脚本调 dotnet 现编，或用 --no-build 复用上次产物。
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GAME = Path(r"D:\game_copy\HC")
TOOLCHAIN = Path(r"C:\Users\SenKini\文件\dsh_workspace\game-mod-dev\tools")
SRC = ROOT / "src" / "HC_Probe"
BUILD = ROOT / "work" / "probe_build"
PROBE = ROOT / "work" / "probe"
PLUGIN_DIR = GAME / "BepInEx" / "plugins" / "HC_Probe"
LOG = GAME / "BepInEx" / "LogOutput.log"
CMD = PLUGIN_DIR / "probe_cmd.json"
TICK = PLUGIN_DIR / "probe_tick.txt"
RESULT = PLUGIN_DIR / "probe_result.json"
PLUGIN_LOG = PLUGIN_DIR / "probe_plugin.log"
PLUGIN_OUT = PLUGIN_DIR / "out"
LOG_FILE = ROOT / "work" / "probe" / "probe_run.log"

EXIT_ON_NORMAL = 0
EXIT_ON_TIMEOUT = 2
EXIT_ON_ERROR = 3

# 采完到游戏自己退出的窗口；插件落完 probe_result.json 后倒计时这么久关闭游戏
QUIT_AFTER_SEC = 20.0

# 派生给游戏/子进程的句柄（stdout/stderr 管道、msbuild 节点）不继承，否则游戏会攥着我们的管道把父进程卡死
DETACHED_PROCESS = 0x00000008
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


# ---------------------------------------------------------------- 基础

def log(msg: str) -> None:
    text = time.strftime("%H:%M:%S") + " " + msg
    print(text, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- 进程环境

GUARD_MUTEX = "Local\\HCProbeRun"


def gu_guard(loop_sec: float = 0.5) -> None:
    """采集进程独占一个命名互斥体，并顶掉上一个卡住的实例（否则旧 game 句柄会把输出管道攥死、自己挂住）。"""
    k32 = ctypes.windll.kernel32
    owner = _ps(f"(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
                f"Where-Object {{ $_.CommandLine -like '*probe_run.py*' -and $_.ProcessId -ne {os.getpid()} }}).ProcessId")
    h = k32.CreateMutexW(None, True, GUARD_MUTEX)
    if k32.WaitForSingleObject(h, 0) not in (0, 0x80):
        log(f"上一个采集实例仍在（{owner.strip() or '未知'}），先结束")
        kill_pids(owner.split())
        time.sleep(1.5)
        h = k32.CreateMutexW(None, True, GUARD_MUTEX)
        k32.WaitForSingleObject(h, 0)
    t = threading.Thread(target=_hold_mutex, args=(h, loop_sec), daemon=True)
    t.start()
    _GUARD.append(h)


_GUARD: list = []


def _hold_mutex(handle, loop_sec: float) -> None:
    k32 = ctypes.windll.kernel32
    while True:
        k32.WaitForSingleObject(handle, int(loop_sec * 1000))


def kill_pids(pids: list[str]) -> None:
    pids = [p for p in pids if p.strip().isdigit()]
    if pids:
        subprocess.run(["taskkill", "/F", "/T", "/PID"] + pids,
                       capture_output=True, stdin=subprocess.DEVNULL, timeout=60)


def _ps(cmd: str) -> str:
    try:
        return subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                              capture_output=True, stdin=subprocess.DEVNULL, text=True,
                              timeout=60).stdout
    except Exception:
        return ""


def game_pids() -> list[int]:
    # 不用 Get-Process / Get-CimInstance：任务管理器枚举要挨个 OpenProcess 探测，
    # 会被 BepInEx 的调试器枚举卡死，直接用 tasklist 只读快照
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq HoneyCome.exe"],
                             capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=60).stdout
    except Exception:
        return []
    pids = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) > 1 and parts[0].lower().startswith("honeycome.exe") and parts[1].isdigit():
            pids.append(int(parts[1]))
    return pids


def kill_stale_msbuild() -> None:
    """上一轮遗留的 MSBuild 节点会继续攥住管道句柄，编前先清掉（超过 30 分钟的才算遗留）。"""
    out = _ps("[System.Management.Automation.PSObject[]]$p = @(); foreach ($n in 'MSBuild','VBCSCompiler','dotnet') "
              "{ try { $p += Get-Process $n -ErrorAction Stop } catch {} }; "
              "($p | Where-Object { $_.StartTime -lt (Get-Date).AddMinutes(-30) }).Id")
    kill_pids(out.split())


def kill_game() -> bool:
    """三条退出路径共用：进程存在就结束，返回是否已清空。"""
    if not game_pids():
        return True
    subprocess.run(["taskkill", "/F", "/T", "/IM", "HoneyCome.exe"],
                   capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
    for _ in range(40):
        if not game_pids():
            return True
        time.sleep(0.25)
    return not game_pids()


def build(clean: bool = True) -> Path:
    """编 HC_Probe.dll。工具链只读引用主检出的 dotnet-sdk / nuget / dotnet-home。"""
    kill_stale_msbuild()
    dotnet = TOOLCHAIN / "dotnet-sdk" / "dotnet.exe"
    env = dict(os.environ)
    tmp = ROOT / "work" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env.update({
        "TMP": str(tmp),
        "TEMP": str(tmp),
        "DOTNET_CLI_HOME": str(TOOLCHAIN / "dotnet-home"),
        "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        "DOTNET_NOLOGO": "1",
        "NUGET_PACKAGES": str(TOOLCHAIN / "nuget"),
    })
    if clean:
        for d in (SRC / "obj", SRC / "bin"):
            if d.exists():
                shutil.rmtree(d)
    BUILD.mkdir(parents=True, exist_ok=True)
    # 日志全部落文件、不接管道：dotnet 与 msbuild 的常驻节点会攥着管道句柄
    log_path = BUILD / "build.log"
    with open(log_path, "w", encoding="utf-8") as f:
        code = subprocess.call([str(dotnet), "build", "-c", "Release", "-o", str(BUILD), str(SRC)],
                               stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
                               env=env, timeout=600)
    dll = BUILD / "HC_Probe.dll"
    if code != 0 or not dll.exists():
        raise RuntimeError("插件编译失败（见 " + str(log_path) + "）:\n"
                           + log_path.read_text(encoding="utf-8", errors="replace")[-4000:])
    return dll


def install(dll: Path) -> None:
    PLUGIN_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(dll, PLUGIN_DIR / "HC_Probe.dll")
    # 上一轮的命令/结果/产出先清掉，避免旧结果被当成这一轮
    for p in (CMD, RESULT, TICK):
        if p.exists():
            p.unlink()
    if PLUGIN_OUT.exists():
        shutil.rmtree(PLUGIN_OUT)
    if PLUGIN_LOG.exists():
        PLUGIN_LOG.unlink()


def uninstall() -> bool:
    """整目录删掉：残留的插件 + 待执行命令会让玩家自己启动游戏时被误触发。"""
    try:
        if PLUGIN_DIR.exists():
            shutil.rmtree(PLUGIN_DIR)
        return not PLUGIN_DIR.exists()
    except Exception:
        return False


# ---------------------------------------------------------------- 游戏侧交互

def launch(extra: list[str], timeout: float = 120.0) -> None:
    argv = [str(GAME / "HoneyCome.exe")] + list(extra)
    flags = DETACHED_PROCESS
    try:
        subprocess.Popen(argv, cwd=str(GAME),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True,
                         creationflags=flags | CREATE_BREAKAWAY_FROM_JOB)
    except OSError:
        subprocess.Popen(argv, cwd=str(GAME),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if game_pids():
            return
        time.sleep(0.5)
    raise RuntimeError("游戏进程未起来")


def resize_client(hwnd: int, w: int, h: int) -> bool:
    """把客户区改到 w×h（界面坐标表都是 1920×1080 实测的，窗口型号变了会整体错位）。"""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    wr = wintypes.RECT()
    cr = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(wr)) or not user32.GetClientRect(hwnd, ctypes.byref(cr)):
        return False
    if cr.right == w and cr.bottom == h:
        return True
    fw = (wr.right - wr.left) - cr.right
    fh = (wr.bottom - wr.top) - cr.bottom
    ok = bool(user32.MoveWindow(hwnd, wr.left, wr.top, w + fw, h + fh, True))
    time.sleep(1.5)
    return ok


def wait_game_ready(timeout: float = 420.0) -> float:
    """等游戏真正起帧：tick 里的 frame 号在 2 s 内明显递增（启动期会停在很小/不动的帧号上装资源）。

    只读 tick 文件，不碰游戏进程。判据不用「帧号稳定」——标题画面帧号一直在涨，那种判据永远不成立。
    """
    t0 = time.time()
    while time.time() - t0 < timeout:
        tick = read_tick()
        m = re.search(r"frame=(\d+)", tick or "")
        if m:
            f0 = int(m.group(1))
            time.sleep(2.0)
            m2 = re.search(r"frame=(\d+)", read_tick() or "")
            if m2:
                f1 = int(m2.group(1))
                if f1 > 600 and f1 > f0 + 30:
                    log(f"游戏起帧 ({f0} -> {f1})")
                    return round(time.time() - t0, 1)
            continue
        time.sleep(1.0)
    raise RuntimeError(f"等游戏起帧超时，最后 tick={read_tick()!r}")


def tick_scene() -> str:
    m = re.search(r"scene=(\S+)", read_tick() or "")
    return m.group(1) if m else ""


def enter_creator() -> dict:
    """标题 → 创建角色 → 女角色。界面导航全部复用 tools/hc_ops.py 的库。

    是否「已在捏人界面」以插件 tick 里的 scene=CustomScene 为准，顶栏金色像素只作辅助：
    标题画面顶栏也会被误判成捏人界面，光看像素会跳过导航。
    """
    sys.path.insert(0, str(ROOT / "tools"))
    import hc_ops  # noqa: F401  （确保 hc_cc/hc_ui 在 sys.path 上）
    from hc_cc import CC

    dbg = PROBE / "run" / "nav_debug"
    dbg.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    last_err = None
    cc = None
    while time.time() - t0 < 360:
        try:
            if cc is None:
                cc = CC()
            cc.activate()
            resize_client(cc.hwnd, 1920, 1080)
            if tick_scene() == "CustomScene":
                cc.guard()
                return {"already": True, "sec": round(time.time() - t0, 1)}
            cc.guard()
            if not cc.in_creator():
                cc.enter_female_creator(timeout=60)
            # 像素判据可能误判，以插件上报的场景为准（载入捏人场景约 20–60 s）
            for _ in range(90):
                if tick_scene() == "CustomScene":
                    cc.guard()
                    return {"already": False, "entered": True, "sec": round(time.time() - t0, 1)}
                time.sleep(1.0)
            last_err = "点了女角色但 90 s 内 tick 未到 CustomScene"
            log("  导航未进捏人，存证截图 nav_debug.png")
            cc.shot(str(dbg / "nav_debug"))
            log(f"  tick={read_tick()!r}")
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
            log(f"  导航异常（重试）: {last_err}")
            cc = None
        time.sleep(5.0)
    raise RuntimeError("进捏人界面超时，最后一次: " + str(last_err))


def write_cmd(items: list[str], slot: int, args) -> None:
    payload = {
        "mode": "capture",
        "items": items,
        "accessorySlot": slot,
        "waitHumanSec": 120,
        "warmFrames": args.warm_frames,
        "itemTimeoutSec": args.item_timeout,
        "shotTimeoutSec": args.shot_timeout,
        "quitAfterSec": QUIT_AFTER_SEC,
    }
    PLUGIN_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CMD.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CMD)


def read_tick() -> str:
    try:
        return TICK.read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        return ""


def wait_result(timeout: float, poll: float = 1.0) -> dict:
    t0 = time.time()
    seen_running = False
    while time.time() - t0 < timeout:
        tick = read_tick()
        if "mode=running" in tick:
            seen_running = True
        if RESULT.exists():
            try:
                data = json.loads(RESULT.read_text(encoding="utf-8"))
                if seen_running or data.get("ok") is not None:
                    return data
            except Exception:
                pass
        if not game_pids() and not RESULT.exists():
            time.sleep(2.0)
            if RESULT.exists():
                try:
                    return json.loads(RESULT.read_text(encoding="utf-8"))
                except Exception:
                    pass
            raise RuntimeError(f"游戏进程在采集完成前退出（无 probe_result.json）: tick={tick!r}")
        time.sleep(poll)
    raise TimeoutError("等待 probe_result.json 超时")


def collect(out_dir: Path) -> dict:
    """把插件写出的 on/off 拉到 work/probe/。"""
    files = {"json": 0, "png": 0}
    for sub in ("on", "off"):
        src = PLUGIN_OUT / sub
        dst = out_dir / sub
        dst.mkdir(parents=True, exist_ok=True)
        for old in dst.iterdir():
            if old.is_file():
                old.unlink()
        if not src.exists():
            continue
        for f in sorted(src.iterdir()):
            if f.suffix.lower() == ".json":
                files["json"] += 1
            elif f.suffix.lower() == ".png":
                files["png"] += 1
            shutil.copy2(f, dst / f.name)
    return files


def png_size(path: Path):
    """只读 PNG 头（IHDR）拿宽高，不引入第三方图像库。"""
    try:
        head = path.read_bytes()[:24]
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


FULL_FRAME = (1920, 1080)


def check_crops() -> dict:
    """裁剪自检：每张 PNG 尺寸等于同件 JSON 的 crop.w/h，且不再有 1920×1080 整帧。"""
    sizes, problems = {}, []
    for j in sorted((PROBE / "on").glob("*.json")):
        iid = j.stem
        try:
            on = json.loads(j.read_text(encoding="utf-8"))
            off = json.loads((PROBE / "off" / f"{iid}.json").read_text(encoding="utf-8"))
        except Exception as e:
            problems.append(f"{iid}: JSON 读不了（{type(e).__name__}: {e}）")
            continue
        crop = on.get("crop")
        if not isinstance(crop, dict):
            problems.append(f"{iid}: JSON 缺 crop")
            continue
        if crop != off.get("crop"):
            problems.append(f"{iid}: on / off 的 crop 不一致")
            continue
        want = (int(crop["w"]), int(crop["h"]))
        sizes[iid] = f"{want[0]}x{want[1]}"
        for name in (f"{iid}_on.png", f"{iid}_off.png", f"{iid}_solo_on.png", f"{iid}_solo_off.png"):
            sub = "on" if name.endswith("_on.png") else "off"
            p = PROBE / sub / name
            if not p.is_file():
                problems.append(f"{name}: 缺图")
                continue
            got = png_size(p)
            if got != want:
                problems.append(f"{name}: 尺寸 {got} 与 crop {want} 不符")
            if got == FULL_FRAME:
                problems.append(f"{name}: 仍是 {FULL_FRAME[0]}x{FULL_FRAME[1]} 整帧")
    return {"sizes": sizes, "problems": problems}


def wait_log_ready(timeout: float = 900.0) -> None:
    """等游戏把 LogOutput.log 写完（BepInEx 启动时覆盖），再取基线长度。

    只做文件读取，不碰游戏进程（任务管理器枚举在这台机器上会被 BepInEx 的调试器枚举拖死）。
    """
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if LOG.exists() and "BepInEx" in LOG.read_text(encoding="utf-8", errors="replace"):
                return
        except Exception:
            pass
        time.sleep(1.0)


def log_tail(marker: int) -> dict:
    """LogOutput.log 自 marker 起的新增内容，摘出异常行。"""
    if not LOG.exists():
        return {"exists": False}
    raw = LOG.read_bytes()
    chunk = raw[marker:].decode("utf-8", errors="replace") if marker < len(raw) else ""
    lines = chunk.splitlines()
    bad = [l for l in lines if ("Exception" in l or "Error" in l or "error" in l)
           and "0Harmony" not in l and "BepInEx.Preloader" not in l
           and "XUnity" not in l and "BGM Loader" not in l]
    probe_err = [l for l in lines if "[Error  :" in l and "HC_Probe" in l]
    return {"exists": True, "newBytes": len(raw) - marker, "lines": len(lines),
            "suspicious": bad[:40], "suspiciousCount": len(bad), "probeErrors": probe_err[:20]}


# ---------------------------------------------------------------- 样本表

# 原版件的 MainAB 一律是 chara/<类>_<名>_<序>.unity3d（名里带下划线）；带子目录的都是 mod
VANILLA_AB = re.compile(r"^chara/(co|bo|ao|mt|ex)_[a-z0-9_]+_\d+\.unity3d$", re.I)


def is_mod(item: dict) -> bool:
    keys = ((item.get("listInfo") or {}).get("keys") or [])
    main = next((k.get("value") for k in keys if k.get("key") == "MainAB"), None)
    return not (main and VANILLA_AB.match(str(main)))


def has_skinned(snap: dict) -> bool:
    for n in snap.get("nodes") or []:
        for r in [n.get("renderer")] + list(n.get("childRenderers") or []):
            if isinstance(r, dict) and r.get("skinnedVerticesWorld"):
                return True
    return False


def solo_cell(iid: str, on: dict, off: dict) -> str:
    """solo 列：两套图是否都在 + 两侧各关掉多少渲染器；基础网格缺项也写出来。"""
    onpng = PROBE / "on" / f"{iid}_solo_on.png"
    offpng = PROBE / "off" / f"{iid}_solo_off.png"
    on_solo = on.get("solo") or {}
    off_solo = off.get("solo") or {}
    cell = f"{'on' if onpng.exists() else '缺'} / {'off' if offpng.exists() else '缺'}"
    if on_solo or off_solo:
        cell += f"（hidden {on_solo.get('hiddenCount', '?')}/{off_solo.get('hiddenCount', '?')}"
        cell += f"；件渲染器 {on_solo.get('itemRendererCount', '?')}）"
    notes = []
    for tag, solo in (("on", on_solo), ("off", off_solo)):
        if solo.get("baseMissing"):
            notes.append(f"{tag} 缺基础网格 {'、'.join(solo['baseMissing'])}")
        if solo.get("shotOk") is False:
            notes.append(f"{tag} 截图失败 {solo.get('screenshotError')}")
        if solo.get("warning"):
            notes.append(f"{tag} {solo['warning']}")
    return cell + ("；" + "；".join(notes) if notes else "")


def index_rows() -> list[str]:
    rows = ["| 件 id | 类别 | 是否 mod | JSON（on / off） | PNG（on / off） | 裁剪（w×h @x,y / 原画布） | solo（on / off） | 蒙皮顶点 | missing |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for j in sorted((PROBE / "on").glob("*.json")):
        iid = j.stem
        try:
            on = json.loads(j.read_text(encoding="utf-8"))
            off = json.loads((PROBE / "off" / f"{iid}.json").read_text(encoding="utf-8"))
        except Exception:
            continue
        miss = list(on.get("missing") or [])
        skinned = "有" if has_skinned(on) else ("无（原因见 JSON missing / 该件无蒙皮渲染器）")
        kind = on.get("item") or {}
        onpng = PROBE / "on" / f"{iid}_on.png"
        offpng = PROBE / "off" / f"{iid}_off.png"
        png_cell = f"{'on' if onpng.exists() else '缺'} / {'off' if offpng.exists() else '缺'}"
        crop = on.get("crop") or {}
        crop_cell = (f"{crop.get('w')}×{crop.get('h')} @{crop.get('x')},{crop.get('y')} / "
                     f"{crop.get('w0')}×{crop.get('h0')}") if crop else "缺"
        rows.append(
            f"| {iid} | {kind.get('class')} / {kind.get('categoryName')}({kind.get('category')}) | "
            f"{'是' if is_mod(kind) else '否'} | on/{iid}.json / off/{iid}.json | {png_cell} | "
            f"{crop_cell} | "
            f"{solo_cell(iid, on, off)} | {skinned} | "
            f"{'; '.join(miss) if miss else '-'} |")
    return rows


def write_index() -> None:
    header = [
        "# 运行时真值样本表",
        "",
        "相机参数、截图路径与缺失字段都写在每件 JSON 的 `camera` / `screenshotPath` / `missing` 段；",
        "同一件的 `_on.png` 与 `_off.png` 用同一相机（`CustomScene/MainCamera`）、同一机位，两次之间不动相机。",
        "四张 PNG 都是件区裁剪图：裁剪框 = solo on/off 差分包围盒每边外扩 48 px 后 clamp 到画布，",
        "整帧不落盘；`crop` 段记 `x,y,w,h` 与 `w0,h0`（原画布），离线比对按原画布还原坐标。",
        "`_solo_on/_solo_off` 是 solo 态同机位图：拍前把该件（solo_on 才留）与素体 `o_body`、头部基础网格之外的",
        "渲染器全部 `enabled=false`，所以 `solo_on - solo_off` 的差分只剩目标件；每份 JSON 的 `solo` 段记关闭数与被保留的渲染器。",
        "",
    ]
    (PROBE / "index.md").write_text("\n".join(header + index_rows()) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="HoneyCome 运行时真值采集（单命令）")
    ap.add_argument("--items", required=True,
                    help="逗号分隔：<id>:<class>:<category>[:<roots+roots>[:<slot>]]；class ∈ cloth/hair/accessory")
    ap.add_argument("--id-run", default=time.strftime("%Y%m%d-%H%M%S"),
                    help="本次运行 id（落在 work/probe/run/<id>/）")
    ap.add_argument("--accessory-slot", type=int, default=0)
    ap.add_argument("--timeout", type=float, default=1200, help="采集总超时（秒）")
    ap.add_argument("--item-timeout", type=float, default=120, help="单件超时（秒）")
    ap.add_argument("--shot-timeout", type=float, default=6, help="单次截图超时（秒）")
    ap.add_argument("--warm-frames", type=int, default=6)
    ap.add_argument("--no-build", action="store_true", help="复用上次编译产物")
    ap.add_argument("--extra-arg", action="append", default=[], help="透传给 HoneyCome.exe 的参数")
    ap.add_argument("--keep-open", action="store_true", help="采完不关游戏（调试用）")
    args = ap.parse_args()

    items = [s.strip() for s in args.items.split(",") if s.strip()]
    run_dir = PROBE / "run" / args.id_run
    run_dir.mkdir(parents=True, exist_ok=True)
    report = {"runId": args.id_run, "items": items, "startedAt": time.strftime("%Y-%m-%dT%H:%M:%S")}
    t_start = time.time()

    gu_guard()
    report["pidsBefore"] = game_pids()
    if report["pidsBefore"]:
        log(f"发现残留进程 {report['pidsBefore']}，先结束")
        kill_game()
    wait_log_ready()
    log_bytes = LOG.stat().st_size if LOG.exists() else 0

    exit_path = "none"
    try:
        dll = BUILD / "HC_Probe.dll" if args.no_build else build()
        install(dll)
        log(f"插件就位: {dll.name} -> {PLUGIN_DIR}")

        launch(args.extra_arg or [])
        log("游戏已启动，等起帧")
        report["readySec"] = wait_game_ready()
        log("进捏人界面")
        nav = enter_creator()
        report["navigate"] = nav
        log(f"已在捏人界面 {nav}")

        write_cmd(items, args.accessory_slot, args)
        log(f"已下发 {len(items)} 件的采集命令")
        result = wait_result(args.timeout)
        report["probe"] = result
        bad = [e for e in (result.get("errors") or []) if e.get("error")]
        log(f"采集完成 ok={result.get('ok')} 用时 {result.get('elapsedSec')}s 错误 {len(bad)} 条")
        for e in bad[:10]:
            log("  ! " + str(e.get("where")) + ": " + str(e.get("error"))[:200])

        files = collect(PROBE)
        report["files"] = files
        write_index()
        report["crops"] = check_crops()
        log(f"已收集 json={files['json']} png={files['png']}，样本表已更新")
        log("裁剪自检：" + ("全部为件区裁剪图，无整帧"
                            if not report["crops"]["problems"]
                            else "；".join(report["crops"]["problems"])))
        exit_path = "normal" if not bad else "probe-errors"
    except TimeoutError as e:
        report["error"] = f"{type(e).__name__}: {e}"
        exit_path = "timeout"
        log("超时: " + str(e))
    except Exception as e:
        import traceback
        report["error"] = f"{type(e).__name__}: {e}"
        report["trace"] = traceback.format_exc()
        exit_path = "error"
        log("失败: " + str(e))
    finally:
        # 三条退出路径都在这里关游戏
        if args.keep_open:
            report["processCleared"] = not game_pids()
        else:
            report["processCleared"] = kill_game()
        report["exitPath"] = exit_path
        report["elapsedSec"] = round(time.time() - t_start, 1)
        report["pidsAfter"] = game_pids()
        report["logOutput"] = log_tail(log_bytes)
        try:
            report["probeLog"] = PLUGIN_LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-80:]
        except Exception:
            report["probeLog"] = []
        # 收尾卸载：留着插件和待执行命令，下次玩家自己启动游戏会被误触发（改外观 + 定时退出）
        report["pluginRemoved"] = uninstall()
        (run_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                             encoding="utf-8")

    cleared = report.get("processCleared", False)
    ok = (exit_path == "normal" and cleared)
    log(f"退出路径={exit_path} 进程已清空={cleared} 总用时={report['elapsedSec']}s "
        f"结论={'PASS' if ok else 'FAIL'}")
    if exit_path == "timeout":
        return EXIT_ON_TIMEOUT
    if exit_path in ("error", "probe-errors") or not cleared:
        return EXIT_ON_ERROR
    return EXIT_ON_NORMAL if ok else EXIT_ON_ERROR


if __name__ == "__main__":
    sys.exit(main())