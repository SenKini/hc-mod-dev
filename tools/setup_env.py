# -*- coding: utf-8 -*-
"""用脚本重建并校验运行环境，仓库内不保留环境副本。

用法（仓库根执行，`$py` 见 docs/common/01）：
    python tools/setup_env.py                 安装/补齐环境并自检
    python tools/setup_env.py --check         只自检，不写文件
    python tools/setup_env.py build <csproj>  用本地 .NET SDK 构建插件（默认 Release）

做三件事：
    1. Python 依赖：按 docs/common/01 的清单逐个探测 import，缺失的用 pip --user 安装。
    2. 中间件接入：外部 ../hc-mw 的包名是 hc_gb，本仓库工具按 mw 导入。
       把 hc-mw/hc_gb 复制并改写包名到 work/_env/mw，在用户 site-packages 写
       mw.pth（指向 work/_env）与 hc_gb.pth（指向 hc-mw）。
    3. .NET SDK 6.0.428：缺失时下载解压到 work/_env/dotnet-sdk。

生成的运行环境与构建临时目录全部在 work/_env/ 下，tools/ 只放源码。
"""
import argparse
import importlib
import importlib.util
import os
import shutil
import site
import subprocess
import sys
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
HC_MW = os.path.abspath(os.path.join(REPO, "..", "hc-mw"))
HC_GB = os.path.join(HC_MW, "hc_gb")
ENV_DIR = os.path.join(REPO, "work", "_env")
MW_PKG = os.path.join(ENV_DIR, "mw")
TEMP_DIR = os.path.join(ENV_DIR, "temp")
DOTNET_HOME = os.path.join(ENV_DIR, "dotnet-home")
NUGET_DIR = os.path.join(ENV_DIR, "nuget")
DOTNET_DIR = os.path.join(ENV_DIR, "dotnet-sdk")
DOTNET_VERSION = "6.0.428"
DOTNET_URL = "https://builds.dotnet.microsoft.com/dotnet/Sdk/%s/dotnet-sdk-%s-win-x64.zip" % (
    DOTNET_VERSION, DOTNET_VERSION)
BLENDER_EXE = r"C:\Program Files\Blender Foundation\Blender 4.2\blender.exe"

# (import 名, pip 规格)
DEPS = [
    ("UnityPy", "UnityPy==1.25.4"),
    ("numpy", "numpy==2.5.5"),
    ("scipy", "scipy==1.18.1"),
    ("PIL", "Pillow==13.0.0"),
    ("cv2", "opencv-contrib-python-headless==5.1.0.95"),
    ("msgpack", "msgpack==1.2.4"),
    ("etcpak", "etcpak==0.9.15"),
    ("astc_encoder", "astc-encoder-py==0.1.12"),
    ("texture2ddecoder", "texture2ddecoder==1.0.6"),
    ("tpk_ar", "tpk_ar"),
    ("lz4", "lz4"),
    ("brotli", "brotli"),
    ("fmod_toolkit", "fmod-toolkit==0.1.3"),
    ("pyfmodex", "pyfmodex==0.7.2"),
    ("archspec", "archspec==0.2.9"),
]

TEXT_EXT = (".py", ".cs", ".json", ".md", ".txt", ".toml")


def _run(cmd, env=None):
    return subprocess.run(cmd, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def missing_deps():
    return [spec for mod, spec in DEPS if importlib.util.find_spec(mod) is None]


def install_deps():
    miss = missing_deps()
    if not miss:
        return True
    print("[pip] 安装缺失依赖:", " ".join(miss))
    r = subprocess.run([sys.executable, "-m", "pip", "install", "--user"] + miss)
    importlib.invalidate_caches()
    return r.returncode == 0 and not missing_deps()


def _rewrite(text):
    return (text.replace("hc-gamebridge", "hc-mw")
                .replace("hc_gb", "mw")
                .replace("HC_GB", "HC_MW")
                .replace("hc-gb", "mw"))


def build_mw_shim():
    if not os.path.isdir(HC_GB):
        raise SystemExit("找不到中间件包目录: %s" % HC_GB)
    if os.path.isdir(MW_PKG):
        shutil.rmtree(MW_PKG)
    os.makedirs(ENV_DIR, exist_ok=True)
    shutil.copytree(HC_GB, MW_PKG,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for root, _, files in os.walk(MW_PKG):
        for name in files:
            if not name.endswith(TEXT_EXT):
                continue
            path = os.path.join(root, name)
            with open(path, "r", encoding="utf-8") as f:
                src = f.read()
            dst = _rewrite(src)
            if dst != src:
                with open(path, "w", encoding="utf-8", newline="") as f:
                    f.write(dst)
    user_site = site.getusersitepackages()
    os.makedirs(user_site, exist_ok=True)
    for name, target in (("mw.pth", ENV_DIR), ("hc_gb.pth", HC_MW)):
        with open(os.path.join(user_site, name), "w", encoding="utf-8") as f:
            f.write(target + "\n")
    print("[mw] 已生成 %s，并写入 %s" % (MW_PKG, os.path.join(user_site, "mw.pth")))


def dotnet_exe():
    return os.path.join(DOTNET_DIR, "dotnet.exe")


def dotnet_ok():
    exe = dotnet_exe()
    if not os.path.isfile(exe):
        return False
    r = _run([exe, "--version"])
    return r.returncode == 0


def install_dotnet():
    if dotnet_ok():
        return True
    os.makedirs(TEMP_DIR, exist_ok=True)
    archive = os.path.join(TEMP_DIR, "dotnet-sdk-%s-win-x64.zip" % DOTNET_VERSION)
    print("[dotnet] 下载 .NET SDK %s ..." % DOTNET_VERSION)
    with urllib.request.urlopen(DOTNET_URL) as resp, open(archive, "wb") as out:
        shutil.copyfileobj(resp, out)
    if os.path.isdir(DOTNET_DIR):
        shutil.rmtree(DOTNET_DIR)
    os.makedirs(DOTNET_DIR, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        zf.extractall(DOTNET_DIR)
    os.remove(archive)
    if not dotnet_ok():
        raise SystemExit("dotnet 安装后自检失败: %s" % dotnet_exe())
    print("[dotnet] 已解压到 %s" % DOTNET_DIR)
    return True


def build_plugin(proj, config="Release"):
    proj = proj if os.path.isabs(proj) else os.path.join(REPO, proj)
    if not os.path.isfile(proj):
        raise SystemExit("找不到工程文件: %s" % proj)
    install_dotnet()
    dirs = {
        "TMP": TEMP_DIR,
        "TEMP": TEMP_DIR,
        "DOTNET_CLI_HOME": DOTNET_HOME,
        "NUGET_PACKAGES": NUGET_DIR,
    }
    for d in dirs.values():
        os.makedirs(d, exist_ok=True)
    env = os.environ.copy()
    env.update(dirs)
    env["DOTNET_CLI_TELEMETRY_OPTOUT"] = "1"
    env["DOTNET_NOLOGO"] = "1"
    return subprocess.call([dotnet_exe(), "build", proj, "-c", config], env=env)


def mw_import_ok():
    r = _run([sys.executable, "-c", "import mw; print(mw.__version__)"])
    return r.returncode == 0, (r.stdout or r.stderr).strip()


def report():
    print("Python   :", sys.executable, sys.version.split()[0])
    miss = missing_deps()
    print("依赖     :", "全部就绪 (%d 项)" % len(DEPS) if not miss else "缺失: " + ", ".join(miss))
    if os.path.isdir(MW_PKG):
        ok, out = mw_import_ok()
        print("mw 接入  :", "OK (%s)" % out if ok else "FAIL (%s)" % out)
    else:
        print("mw 接入  : 未生成 -> python tools/setup_env.py")
    print(".NET SDK :", "OK (%s)" % dotnet_exe() if dotnet_ok()
          else "未安装 -> python tools/setup_env.py")
    hc = os.environ.get("HC_ROOT") or r"D:\game_copy\HC"
    print("游戏目录 :", "OK" if os.path.isdir(hc) else "缺失", hc)
    print("Blender  :", "OK" if os.path.isfile(BLENDER_EXE) else "缺失", BLENDER_EXE)
    return not miss and mw_import_ok()[0]


def main():
    ap = argparse.ArgumentParser(add_help=True, description="重建并校验工作区运行环境")
    ap.add_argument("--check", action="store_true", help="只自检，不写文件")
    ap.add_argument("build", nargs="?", help="build：构建插件工程")
    ap.add_argument("csproj", nargs="?", help="build 的 csproj 路径")
    ap.add_argument("-c", "--configuration", default="Release")
    a = ap.parse_args()
    if a.build == "build":
        if not a.csproj:
            raise SystemExit("用法: python tools/setup_env.py build <csproj>")
        sys.exit(build_plugin(a.csproj, a.configuration))
    if a.build:
        raise SystemExit("未知子命令: %s（仅支持 build）" % a.build)
    if a.check:
        sys.exit(0 if report() else 1)
    ok = install_deps()
    install_dotnet()
    build_mw_shim()
    ok = report() and ok
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
