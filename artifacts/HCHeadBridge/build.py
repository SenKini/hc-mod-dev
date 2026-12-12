# -*- coding: utf-8 -*-
"""Compile HeadBridgePlugin.cs into HC_HeadBridge.dll.

csc is called with /noconfig /nostdlib+ so the reference list below is the whole world: the game's
own .NET 6 BCL (its corelib is the one Il2CppInterop's type identity is built against), the interop
assemblies, and BepInEx / 0Harmony. No msbuild, no NuGet, no project file.

Usage
-----
  python artifacts/HCHeadBridge/build.py
"""
import argparse
import os
import subprocess
import sys

CSC = r'C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\MSBuild\Current\Bin\Roslyn\csc.exe'
GAME = r'D:\game_copy\HC'
DN = os.path.join(GAME, 'dotnet')
CORE = os.path.join(GAME, 'BepInEx', 'core')
INTER = os.path.join(GAME, 'BepInEx', 'interop')

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'HeadBridgePlugin.cs')
OUT = os.path.join(HERE, 'HC_HeadBridge.dll')

REFS = [
    os.path.join(DN, 'System.Private.CoreLib.dll'),
    os.path.join(DN, 'System.Runtime.dll'),
    os.path.join(DN, 'netstandard.dll'),
    os.path.join(DN, 'System.dll'),
    os.path.join(DN, 'System.Collections.dll'),
    os.path.join(DN, 'mscorlib.dll'),

    os.path.join(INTER, 'Il2Cppmscorlib.dll'),
    os.path.join(INTER, 'Il2CppSystem.dll'),
    os.path.join(INTER, 'Il2CppSystem.Core.dll'),

    os.path.join(CORE, '0Harmony.dll'),
    os.path.join(CORE, 'BepInEx.Core.dll'),
    os.path.join(CORE, 'BepInEx.Unity.IL2CPP.dll'),
    os.path.join(CORE, 'BepInEx.Unity.Common.dll'),
    os.path.join(CORE, 'Il2CppInterop.Runtime.dll'),
    os.path.join(CORE, 'Il2CppInterop.HarmonySupport.dll'),

    os.path.join(INTER, 'UnityEngine.CoreModule.dll'),
    os.path.join(INTER, 'UnityEngine.dll'),
    os.path.join(INTER, 'UnityEngine.ImageConversionModule.dll'),
    os.path.join(INTER, 'UnityEngine.AssetBundleModule.dll'),
    os.path.join(INTER, 'UnityEngine.AnimationModule.dll'),
    os.path.join(INTER, 'UnityEngine.UI.dll'),
    os.path.join(INTER, 'UnityEngine.ScreenCaptureModule.dll'),
    os.path.join(INTER, 'Assembly-CSharp.dll'),
    os.path.join(INTER, 'IL.dll'),
    os.path.join(INTER, 'UniTask.dll'),
]


def main():
    ap = argparse.ArgumentParser(description='Compile HeadBridgePlugin.cs into HC_HeadBridge.dll.')
    ap.add_argument('--deploy', action='store_true', help='also copy the DLL into <HC>/BepInEx/plugins/')
    opt = ap.parse_args()

    # a missing reference otherwise shows up as a wall of CS0006; name the file instead
    for p in [CSC, SRC] + REFS:
        if not os.path.exists(p):
            print('MISSING ' + p)
            return 2

    args = [CSC, '/nologo', '/noconfig', '/nostdlib+', '/unsafe', '/target:library', '/deterministic+',
            '/out:' + OUT]
    args += ['/r:' + r for r in REFS]
    args.append(SRC)

    p = subprocess.run(args, capture_output=True)
    text = (p.stdout or b'').decode('utf-8', 'replace') + (p.stderr or b'').decode('utf-8', 'replace')
    for line in text.splitlines()[:30]:
        print(line)
    ok = p.returncode == 0 and os.path.exists(OUT)
    print('EXIT=%d DLL=%s' % (p.returncode, ok))
    if os.path.exists(OUT):
        print('SIZE=%d' % os.path.getsize(OUT))
    if ok and opt.deploy:
        import shutil
        dst = os.path.join(GAME, 'BepInEx', 'plugins', 'HC_HeadBridge.dll')
        shutil.copyfile(OUT, dst)
        print('DEPLOYED=%s' % dst)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
