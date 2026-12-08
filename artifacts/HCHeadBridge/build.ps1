$ErrorActionPreference='Continue'
$csc='C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\MSBuild\Current\Bin\Roslyn\csc.exe'
$dn='D:\game_copy\HC\dotnet'          # game-bundled .NET 6 BCL (correct corelib for il2cpp interop)
$core='D:\game_copy\HC\BepInEx\core'
$inter='D:\game_copy\HC\BepInEx\interop'
$here=Split-Path -Parent $MyInvocation.MyCommand.Path
$src=Join-Path $here 'HeadBridgePlugin.cs'
$out=Join-Path $here 'HC_HeadBridge.dll'
$refs=@(
  "$dn\System.Private.CoreLib.dll","$dn\System.Runtime.dll","$dn\netstandard.dll","$dn\System.dll","$dn\System.Collections.dll","$dn\mscorlib.dll",
  "$inter\Il2Cppmscorlib.dll","$inter\Il2CppSystem.dll","$inter\Il2CppSystem.Core.dll",
  "$core\0Harmony.dll","$core\BepInEx.Core.dll","$core\BepInEx.Unity.IL2CPP.dll","$core\BepInEx.Unity.Common.dll",
  "$core\Il2CppInterop.Runtime.dll","$core\Il2CppInterop.HarmonySupport.dll",
  "$inter\UnityEngine.CoreModule.dll","$inter\UnityEngine.dll","$inter\UnityEngine.ImageConversionModule.dll","$inter\UnityEngine.AssetBundleModule.dll",
  "$inter\Assembly-CSharp.dll","$inter\IL.dll","$inter\UniTask.dll"
) | ForEach-Object { "/r:$_" }
& $csc /nologo /noconfig /nostdlib+ /unsafe /target:library /out:$out $refs $src 2>&1 | Select-Object -First 30
Write-Output ("EXIT=" + $LASTEXITCODE + " DLL=" + (Test-Path $out))
if(Test-Path $out){ Write-Output ("SIZE=" + (Get-Item $out).Length) }
