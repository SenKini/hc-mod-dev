using System;
using SysPath = System.IO.Path;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using BepInEx;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace HCProbe
{
    /// <summary>插件元数据（与 HC_Heelz 相同的声明方式）。</summary>
    [BepInPlugin(PluginInfo.PluginGuid, PluginInfo.PluginName, PluginInfo.PluginVersion)]
    public static class PluginInfo
    {
        public const string PluginGuid = "com.hc.probe";
        public const string PluginName = "HC Probe";
        public const string PluginVersion = "1.0.0";
    }

    /// <summary>
    /// 采集运行器。由 RuntimeUnityEditor 的脚本控制台注入并调用 Run()，
    /// 常驻 unity 主线程，负责把采集会话跑成协程。
    /// </summary>
    public class ProbeRunner : MonoBehaviour
    {
        public static readonly string Root =
            SysPath.Combine(Paths.GameRootPath, "BepInEx", "plugins", "HC_Probe");

        public static readonly string CmdPath = SysPath.Combine(Root, "probe_cmd.json");
        public static readonly string ManualPath = SysPath.Combine(Root, "probe_manual.json");
        public static readonly string ResultPath = SysPath.Combine(Root, "probe_result.json");
        public static readonly string TickPath = SysPath.Combine(Root, "probe_tick.txt");
        public static readonly string LogPath = SysPath.Combine(Root, "probe_plugin.log");

        public static string Mode = "idle";
        public static int HumanCount;
        public static bool Busy;

        private static ProbeRunner _instance;
        private readonly Dictionary<string, string> _lastFileState = new Dictionary<string, string>();

        /// <summary>注入入口：建 Runner（幂等）。类型只在第一次实例化前注册一次，重复建 GameObject 只会多一个空跑。</summary>
        public static bool Run()
        {
            if (_instance != null) return true;
            try
            {
                if (!Registered)
                {
                    try
                    {
                        Il2CppInterop.Runtime.Injection.ClassInjector.RegisterTypeInIl2Cpp<ProbeRunner>();
                        Registered = true;
                    }
                    catch (Exception e) { Log("inject skip: " + e.GetType().Name); Registered = true; }
                }
                var go = new GameObject("HC_Probe_Runner");
                UnityEngine.Object.DontDestroyOnLoad(go);
                _instance = go.AddComponent<ProbeRunner>();
                _ownerId = _instance.GetInstanceID();
                Log("Runner created");
                return true;
            }
            catch (Exception e)
            {
                Log("Runner create failed: " + e);
                return false;
            }
        }

        public static bool Registered;

        /// <summary>只有持有该实例 id 的 Runner 才驱动会话，场景切换后多出来的空跑实例不会重复推进同一份协程。</summary>
        private static int _ownerId;

        /// <summary>场景切换后补建：Load() 期建的常驻物体可能被首个场景清掉。</summary>
        public static void Ensure()
        {
            if (!Registered || _instance == null || !_instance) Run();
        }

        public static readonly Encoding Utf8NoBom = new UTF8Encoding(false);

        public static void Log(string msg)
        {
            try
            {
                Directory.CreateDirectory(Root);
                File.AppendAllText(LogPath, DateTime.Now.ToString("HH:mm:ss") + " [" + Thread.CurrentThread.ManagedThreadId
                    + "] " + msg + Environment.NewLine, Utf8NoBom);
            }
            catch { }
        }

        private void Update()
        {
            if (_ownerId != 0 && GetInstanceID() != _ownerId) return;
            Tick();
            WatchFiles();
            try
            {
                if (CaptureSession.Tick()) Busy = true;
            }
            catch (Exception e)
            {
                Log("tick failed: " + e);
            }
            QuitIfDone();
        }

        private static int _dumpedFrame = -9999;
        private static string _dumpedScene = "";
        private static float _doneAt = -1f;
        private static bool _quitRequested;

        /// <summary>
        /// 采集完成后自动退出：落完结果文件后立刻开始倒计时（默认 2.5 s），
        /// 给外部脚本一个读到结果的窗口；外部脚本没连上也会自己关，不会留下孤儿进程。
        /// </summary>
        private void QuitIfDone()
        {
            if (!Done()) return;
            if (_doneAt < 0f)
            {
                _doneAt = Time.realtimeSinceStartup;
                Log("done observed, quit in " + QuitDelaySec + "s");
            }
            if (_quitRequested) return;
            if (Time.realtimeSinceStartup - _doneAt < QuitDelaySec) return;
            _quitRequested = true;
            Log("quitting");
            try { Application.Quit(); } catch (Exception e) { Log("Application.Quit failed: " + e.Message); }
            _quitThread = new System.Threading.Thread(() =>
            {
                System.Threading.Thread.Sleep(5000);
                try { System.Diagnostics.Process.GetCurrentProcess().Kill(); } catch { }
            });
            _quitThread.IsBackground = true;
            _quitThread.Start();
        }

        private static System.Threading.Thread _quitThread;

        public static float QuitDelaySec = 2.5f;

        /// <summary>会话跑完且 probe_result.json 已写完。</summary>
        private static bool Done()
        {
            if (Busy || CaptureSession.Running) return false;
            if (Mode != "done" && Mode != "error") return false;
            try { return File.Exists(ResultPath); } catch { return false; }
        }

        private static int SceneGoCount()
        {
            try
            {
                // 只数场景里的组件，不做 GameObject 层枚举（枚举会触发窗口枚举，启动期极慢）
                int n = 0;
                for (int i = 0; i < SceneManager.sceneCount; i++)
                {
                    var sc = SceneManager.GetSceneAt(i);
                    if (!sc.isLoaded) continue;
                    foreach (var root in sc.GetRootGameObjects())
                    {
                        if (root == null) continue;
                        n += 1 + root.transform.childCount;
                    }
                }
                return n;
            }
            catch { return -1; }
        }

        /// <summary>第一次进 CustomScene 时把场景里的组件挂在哪些对象上落盘，用于定位角色根。</summary>
        private void DumpSceneOnce(string scene)
        {
            if (scene != "CustomScene") return;
            if (_dumpedScene == scene && Time.frameCount - _dumpedFrame < 600) return;
            _dumpedScene = scene;
            _dumpedFrame = Time.frameCount;
            try
            {
                var sb = new StringBuilder(8000);
                for (int i = 0; i < SceneManager.sceneCount; i++)
                {
                    var sc = SceneManager.GetSceneAt(i);
                    if (!sc.isLoaded) continue;
                    foreach (var root in sc.GetRootGameObjects())
                    {
                        if (root == null) continue;
                        foreach (var t in root.GetComponentsInChildren<Transform>(true))
                        {
                            if (t == null) continue;
                            var comps = t.GetComponents<UnityEngine.Component>();
                            var names = new StringBuilder();
                            if (comps != null)
                                foreach (var c in comps)
                                    if (c != null) names.Append(c.GetIl2CppType().Name).Append(',');
                            if (names.Length == 0) continue;
                            sb.Append(t.name).Append(" [").Append(names).Append("]\n");
                        }
                    }
                }
                File.WriteAllText(SysPath.Combine(Root, "probe_scene.txt"), sb.ToString(), Utf8NoBom);
            }
            catch (Exception e) { Log("dump scene failed: " + e.Message); }
        }

        private void Tick()
        {
            string scene = "";
            try
            {
                try { scene = SceneManager.GetActiveScene().name; } catch { }
                var lst = Character.Human.list;
                HumanCount = lst != null ? ListAccess.CountOf(lst) : 0;
                int found = 0;
                string err = "";
                try
                {
                    for (int i = 0; i < SceneManager.sceneCount; i++)
                    {
                        var sc = SceneManager.GetSceneAt(i);
                        if (!sc.isLoaded) continue;
                        foreach (var root in sc.GetRootGameObjects())
                        {
                            if (root == null) continue;
                            foreach (var hc in root.GetComponentsInChildren<Character.HumanComponent>(true))
                                if (hc != null && hc.Human != null) found++;
                        }
                    }
                }
                catch (Exception e) { found = -1; err = " | scanERR=" + e.GetType().Name + ":" + e.Message; }
                var sb = new StringBuilder(160);
                sb.Append("mode=").Append(Mode);
                sb.Append(" busy=").Append(Busy ? "1" : "0");
                sb.Append(" humans=").Append(HumanCount);
                sb.Append(" found=").Append(found);
                sb.Append(" go=").Append(SceneGoCount());
                sb.Append(" scene=").Append(scene);
                sb.Append(" frame=").Append(Time.frameCount);
                sb.Append(err);
                File.WriteAllText(TickPath, sb.ToString(), Utf8NoBom);
                DumpSceneOnce(scene);
            }
            catch (Exception e)
            {
                try
                {
                    File.WriteAllText(TickPath,
                        "mode=" + Mode + " scene=" + scene + " ERR " + e.GetType().Name + ": " + e.Message);
                }
                catch { }
            }
        }

        /// <summary>命令通道：脚本改写 probe_cmd.json 即触发（内容变化才重跑）。</summary>
        private void WatchFiles()
        {
            ServeFile(CmdPath);
            ServeFile(ManualPath);
        }

        private void ServeFile(string path)
        {
            string text;
            try
            {
                if (!File.Exists(path)) return;
                text = File.ReadAllText(path);
            }
            catch { return; }
            if (_lastFileState.TryGetValue(path, out var prev) && prev == text) return;
            if (CaptureSession.Running)
            {
                // 会话进行中又收到新命令：不静默丢弃，标记打断，会话下一帧收尾写 report
                Log("command changed while running, interrupt");
                CaptureSession.RequestInterrupt("command changed while running");
                _lastFileState[path] = text;
                return;
            }
            _lastFileState[path] = text;
            try
            {
                var root = MiniJson.ParseObject(text);
                Mode = Convert.ToString(root.TryGetValue("mode", out var m) && m != null ? m : "capture");
                var outDir = SysPath.Combine(Root, SysPath.GetFileName(path) == "probe_manual.json" ? "manual" : "out");
                if (SysPath.GetFileName(path) == "probe_manual.json") outDir = Root;
                if (root.TryGetValue("quitAfterSec", out var q) && q != null)
                    QuitDelaySec = (float)Convert.ToDouble(q, System.Globalization.CultureInfo.InvariantCulture);
                var state = CaptureSession.Run(root, outDir);
                Busy = state == "running";
                Log("start " + SysPath.GetFileName(path) + " -> " + state);
            }
            catch (Exception e)
            {
                Mode = "error";
                Log("command failed: " + e);
                CaptureSession.WriteError(e, SysPath.GetFileName(path));
            }
            finally
            {
                // 一次性消费：命令文件读完就删。留着的话玩家下次自己启动游戏会被再次触发（改外观 + 定时退出）
                if (string.Equals(path, CmdPath, StringComparison.OrdinalIgnoreCase))
                {
                    try { if (File.Exists(path)) File.Delete(path); } catch { }
                }
            }
        }

        public static void OnCaptureFinished()
        {
            Busy = false;
            Mode = "done";
        }
    }
}