using System;
using SysPath = System.IO.Path;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Linq;
using Character;
using CharacterCreation;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace HCProbe
{
    /// <summary>
    /// 外层调度器：挂在 ProbeRunner 上，用 Update 逐周期驱动采集协程。
    /// 采集协程本身不挂在 MonoBehaviour 上，避免宿主程序集里协程启动签名差异。
    /// </summary>
    public class CaptureSession
    {
        private static CaptureSession _current;
        private static Dictionary<string, object> _lastCmd;
        private static Camera _cam;

        private Dictionary<string, object> _cmd;
        private string _outDir;
        private int _warmFrames;
        private int _accessorySlot;

        /// <summary>图形界面直连：按上次参数把全部件清空（异步，下一帧起执行）。</summary>
        public static void ResetNow()
        {
            if (_lastCmd == null) return;
            var cmd = new Dictionary<string, object>(_lastCmd) { ["mode"] = "reset" };
            cmd.Remove("items");
            Run(cmd, ProbeRunner.Root);
        }

        public static bool Running => _current != null;

        private static string _interrupt;

        /// <summary>外部请求中止当前会话（命令被改写）：下一帧收尾并写 report，保证 ok=false 有据可查。</summary>
        public static void RequestInterrupt(string why) => _interrupt = why ?? "interrupt";

        public static void WriteError(Exception e)
        {
            WriteError(e, null);
        }

        public static void WriteError(Exception e, string where)
        {
            try
            {
                var payload = new Dictionary<string, object>
                {
                    ["ok"] = false,
                    ["errors"] = new List<object>
                    {
                        new Dictionary<string, object>
                        {
                            ["where"] = where ?? "command",
                            ["error"] = e.GetType().Name + ": " + e.Message,
                            ["stack"] = e.StackTrace,
                        },
                    },
                };
                File.WriteAllText(ProbeRunner.ResultPath, ProbeJson.Write(payload), ProbeRunner.Utf8NoBom);
                ProbeRunner.Log("WriteError " + where + ": " + e);
            }
            catch { }
        }

        public static string Run(Dictionary<string, object> cmd, string outDir)
        {
            if (_current != null) return "busy";
            _lastCmd = cmd;
            try { Directory.CreateDirectory(outDir); } catch { }
            var s = new CaptureSession { _cmd = cmd, _outDir = outDir };
            s._warmFrames = s.Int("warmFrames", 6);
            s._accessorySlot = s.Int("accessorySlot", 0);
            s.AddErrorf("session", "start mode=" + s.Str("mode", "capture"));
            s._stack.Push(s.RunSession());
            _current = s;
            return "running";
        }

        /// <summary>由 ProbeRunner 每帧调用：推进一层协程（嵌套 IEnumerator 用栈展开）。</summary>
        public static bool Tick()
        {
            var s = _current;
            if (s == null) return false;
            if (_interrupt != null)
            {
                var why = _interrupt;
                _interrupt = null;
                ProbeRunner.Log("interrupted: " + why);
                s.Fail(why);
                return false;
            }
            try
            {
                while (s._stack.Count > 0)
                {
                    var top = s._stack.Peek();
                    if (top == null) { s._stack.Pop(); continue; }
                    bool more;
                    try
                    {
                        more = top.MoveNext();
                    }
                    catch (Exception e)
                    {
                        // 协程体内抛出的异常在这里兜底：进 errors、落日志、写 report，然后结束会话
                        s.AddError("session", e.GetType().Name + ": " + e.Message, e.StackTrace);
                        Debug.LogError("[HC_Probe] coroutine threw: " + e);
                        s._stack.Clear();
                        s.Fail(e);
                        return false;
                    }
                    if (!more)
                    {
                        // 协程自己可能已经调 Finish()（那时栈已被清空、_current 已置 null）
                        if (s._stack.Count > 0) s._stack.Pop();
                        if (_current == null) return false;
                        continue;
                    }
                    if (top.Current is IEnumerator inner)
                    {
                        s._stack.Push(inner);
                    }
                    return true;
                }
                s.FinishPending();
                return false;
            }
            catch (Exception e)
            {
                Debug.LogError("[HC_Probe] session crashed: " + e);
                s.Fail(e);
                return false;
            }
        }

        /// <summary>采集期冻结时间：角色有呼吸/物理动画，不冻结则 _on/_off 不是同一姿势，差分出假象。</summary>
        private static void FreezeTime()
        {
            if (_timeScaleFrozen) return;
            _prevTimeScale = Time.timeScale;
            Time.timeScale = 0f;
            _timeScaleFrozen = true;
            ProbeRunner.Log("time frozen (was " + _prevTimeScale + ")");
        }

        private static void RestoreTime()
        {
            if (!_timeScaleFrozen) return;
            Time.timeScale = _prevTimeScale;
            _timeScaleFrozen = false;
            ProbeRunner.Log("time restored to " + _prevTimeScale);
        }

        /// <summary>把身体动画钉到当前 clip 的 t=0：只冻结时间还不够，冻结那一刻的呼吸相位每次 run 都不同。</summary>
        private static void RewindPose(Human human)
        {
            try
            {
                var body = human.body;
                var anim = body != null ? body.animBody : null;
                if (anim == null)
                {
                    ProbeRunner.Log("pose rewind skipped: animBody null");
                    return;
                }
                var st = anim.GetCurrentAnimatorStateInfo(0);
                anim.Play(st.shortNameHash, 0, 0f);
                anim.Update(0f);
                ProbeRunner.Log("pose rewound to " + st.shortNameHash + " t=0");
            }
            catch (Exception e)
            {
                ProbeRunner.Log("pose rewind failed: " + e.GetType().Name + ": " + e.Message);
            }
        }

        private static bool _timeScaleFrozen;
        private static float _prevTimeScale = 1f;

        private void Fail(Exception e) => Fail(e.GetType().Name + ": " + e.Message, e.StackTrace);

        /// <summary>中止会话：写 ok=false 的 report（含中止原因），清栈，通知 Runner。</summary>
        public void Fail(string message, string stack = null)
        {
            RestoreTime();
            AddError("session", message, stack);
            try
            {
                var report = new Dictionary<string, object>
                {
                    ["ok"] = false,
                    ["items"] = new List<object>(),
                    ["errors"] = _errors,
                    ["fatal"] = message,
                    ["fatalStack"] = stack,
                };
                File.WriteAllText(ProbeRunner.ResultPath, ProbeJson.Write(report), ProbeRunner.Utf8NoBom);
            }
            catch { }
            _stack.Clear();
            _current = null;
            ProbeRunner.OnCaptureFinished();
        }

        private readonly Stack<IEnumerator> _stack = new Stack<IEnumerator>();
        private readonly List<object> _errors = new List<object>();

        /// <summary>错误一律进 errors（最终写进 probe_result.json）并落到 probe_plugin.log。</summary>
        private Dictionary<string, object> AddError(string where, string error, string stack = null)
        {
            var d = new Dictionary<string, object>
            {
                ["where"] = where,
                ["error"] = error,
            };
            if (stack != null) d["stack"] = stack;
            _errors.Add(d);
            ProbeRunner.Log("ERROR " + where + ": " + error);
            return d;
        }

        private Dictionary<string, object> AddErrorf(string where, string message)
        {
            var d = new Dictionary<string, object> { ["where"] = where, ["info"] = message };
            ProbeRunner.Log("INFO " + where + ": " + message);
            return d;
        }

        /// <summary>栈空但会话对象还在时的收尾（正常路径由 Finish 走掉）。</summary>
        private void FinishPending()
        {
            _stack.Clear();
            _current = null;
            ProbeRunner.OnCaptureFinished();
        }

        private string Str(string key, string def)
        {
            if (_cmd != null && _cmd.TryGetValue(key, out var v) && v != null)
                return Convert.ToString(v, CultureInfo.InvariantCulture);
            return def;
        }

        private int Int(string key, int def)
        {
            if (_cmd != null && _cmd.TryGetValue(key, out var v) && v != null)
                return (int)Convert.ToDouble(v, CultureInfo.InvariantCulture);
            return def;
        }

        private float Float(string key, float def)
        {
            if (_cmd != null && _cmd.TryGetValue(key, out var v) && v != null)
                return (float)Convert.ToDouble(v, CultureInfo.InvariantCulture);
            return def;
        }


        // ------------------------------------------------------------------ 会话

        private IEnumerator RunSession()
        {
            var report = new Dictionary<string, object>
            {
                ["ok"] = false,
                ["items"] = new List<object>(),
                ["errors"] = _errors,
            };
            var itemsOut = (List<object>)report["items"];
            var errors = _errors;
            Human human = null;
            var t0 = DateTime.Now;
            int itemTimeout = Int("itemTimeoutSec", 120);

            // 1) 等角色
            float waited = 0;
            float timeout = Int("waitHumanSec", 600);
            while (waited < timeout)
            {
                human = PickHuman();
                if (human != null) break;
                yield return null;
                waited += Time.unscaledDeltaTime;
            }
            report["waitHumanSec"] = Math.Round(waited, 2);
            if (human == null)
            {
                AddError("waitHuman", "timeout after " + timeout + "s");
                Finish(report, t0);
                yield break;
            }
            ProbeRunner.Log("human picked: " + human.name + " hiPoly=" + human.hiPoly);

            _cam = PickCamera();
            report["camera"] = _cam != null ? Snapshot.CameraInfo(_cam) : null;
            ProbeRunner.Log("camera picked: " + (_cam != null ? TransformPath.Of(_cam.transform) + " cullingMask=0x" + _cam.cullingMask.ToString("X") : "null"));
            if (_cam == null) AddError("camera", "no camera picked");
            report["human"] = Snapshot.HumanMeta(human);

            for (int i = 0; i < _warmFrames; i++)
            {
                if (i == 0) ProbeRunner.Log("warm i=0 thread=" + System.Threading.Thread.CurrentThread.ManagedThreadId);
                yield return null;
            }
            ProbeRunner.Log("warm frames done, scene=" + SceneManager.GetActiveScene().name
                + " humans=" + ListAccess.CountOf(Character.Human.list));
            FreezeTime();
            RewindPose(human);

            // 2) 复位模式
            if (Str("mode", "capture") == "reset")
            {
                ResetAll(human);
                yield return null;
                yield return new WaitForEndOfFrame();
                report["ok"] = true;
                Finish(report, t0);
                yield break;
            }

            // 3) 逐件
            var specs = new List<string>();
            if (_cmd.TryGetValue("items", out var iv) && iv is List<object> list)
                foreach (var o in list) specs.Add(Convert.ToString(o, CultureInfo.InvariantCulture));

            foreach (var raw in specs)
            {
                var spec = ParseSpec(raw);
                var entry = new Dictionary<string, object>
                {
                    ["id"] = spec.id,
                    ["class"] = spec.cls,
                    ["category"] = spec.cat,
                    ["changes"] = new List<object>(),
                    ["shots"] = new List<object>(),
                };
                itemsOut.Add(entry);
                // 单件硬超时：超过就放弃这一件（错误入 report），继续后面的件，不卡整个会话
                float itemWaited = 0;
                var it = CaptureOne(human, spec, entry, errors);
                while (itemWaited < itemTimeout)
                {
                    bool more;
                    try { more = it.MoveNext(); }
                    catch (Exception e)
                    {
                        AddError("item:" + spec.id, e.GetType().Name + ": " + e.Message, e.StackTrace);
                        break;
                    }
                    if (!more) break;
                    yield return it.Current;
                    itemWaited += Time.unscaledDeltaTime;
                }
                if (itemWaited >= itemTimeout) AddError("item:" + spec.id, "item timeout after " + itemTimeout + "s");
            }

            // 4) 复位
            yield return Settle();
            try { ResetAll(human); }
            catch (Exception e)
            {
                AddError("resetAll", e.GetType().Name + ": " + e.Message, e.StackTrace);
                Debug.LogWarning("[HC_Probe] reset failed: " + e.Message);
            }
            report["ok"] = !errors.Any(o => ((Dictionary<string, object>)o).ContainsKey("error"));
            Finish(report, t0);
        }

        private void Finish(Dictionary<string, object> report, DateTime t0)
        {
            RestoreTime();
            report["elapsedSec"] = Math.Round((DateTime.Now - t0).TotalSeconds, 2);
            try
            {
                File.WriteAllText(ProbeRunner.ResultPath, ProbeJson.Write(report), ProbeRunner.Utf8NoBom);
                ProbeRunner.Log("result written ok=" + report["ok"] + " errors=" + _errors.Count);
            }
            catch (Exception e) { Debug.LogError("[HC_Probe] write result failed: " + e.Message); }
            _stack.Clear();
            _current = null;
            ProbeRunner.OnCaptureFinished();
        }

        // ------------------------------------------------------------------ 单件

        private struct ItemSpec
        {
            public string id;
            public string cls;
            public int cat;
            public List<string> roots;
            public int slot;
        }

        private ItemSpec ParseSpec(string raw)
        {
            var parts = raw.Split(':');
            return new ItemSpec
            {
                id = parts[0],
                cls = parts.Length > 1 && parts[1].Length > 0 ? parts[1] : "auto",
                cat = parts.Length > 2 && parts[2].Length > 0 ? int.Parse(parts[2], CultureInfo.InvariantCulture) : -1,
                roots = parts.Length > 3 && parts[3].Length > 0
                    ? new List<string>(parts[3].Split('+')) : new List<string>(),
                slot = parts.Length > 4 && parts[4].Length > 0
                    ? int.Parse(parts[4], CultureInfo.InvariantCulture) : _accessorySlot,
            };
        }

        private string Rel(string path)
        {
            var root = _outDir.Replace('\\', '/');
            var p = path.Replace('\\', '/');
            return p.StartsWith(root + "/", StringComparison.Ordinal) ? p.Substring(root.Length + 1) : p;
        }

        /// <summary>件区外扩像素：solo 差分包围盒每边再放 48 px 再裁。</summary>
        private const int CropMarginPx = 48;

        /// <summary>与 hcr_iou 的 DIFF_THRESHOLD 一致：三通道差的最大值超过它才算件区。</summary>
        private const int CropDiffThreshold = 8;

        private IEnumerator CaptureOne(Human human, ItemSpec spec, Dictionary<string, object> entry,
            List<object> errors)
        {
            var changes = (List<object>)entry["changes"];
            var t0 = DateTime.Now;
            ProbeRunner.Log("item start " + spec.id + " " + spec.cls + " cat=" + spec.cat);

            var soloOnRel = "on/" + spec.id + "_solo_on.png";
            var soloOffRel = "off/" + spec.id + "_solo_off.png";
            var offPng = SysPath.Combine(_outDir, "off", spec.id + "_off.png");
            var offJson = SysPath.Combine(_outDir, "off", spec.id + ".json");
            var soloOffPng = SysPath.Combine(_outDir, "off", spec.id + "_solo_off.png");
            var onPng = SysPath.Combine(_outDir, "on", spec.id + "_on.png");
            var onJson = SysPath.Combine(_outDir, "on", spec.id + ".json");
            var soloOnPng = SysPath.Combine(_outDir, "on", spec.id + "_solo_on.png");

            var offShot = new ShotTex();
            var soloOffShot = new ShotTex();
            var onShot = new ShotTex();
            var soloOnShot = new ShotTex();
            var offSnap = (Dictionary<string, object>)null;
            var onSnap = (Dictionary<string, object>)null;
            var onGathered = (Snapshot.Gathered)null;
            var soloOffInfo = new Dictionary<string, object>();
            var soloOnInfo = new Dictionary<string, object>();
            string errOff = null, errOn = null, errSoloOff = null, errSoloOn = null;
            bool okOff = false, okOn = false, okSoloOff = false, okSoloOn = false;
            try
            {
                // ---- 不穿
                ChangeState offChange = null;
                yield return Apply(human, spec, false, changes, errors, c => offChange = c);
                yield return Settle();
                var offRoots = RootsOf(changes, spec.roots);
                offShot = RenderShot();
                // 不穿态的 solo：件不在场，只留素体 + 头部基础网格
                yield return SoloCapture(human, null, null, soloOffShot, soloOffPng,
                    soloOnRel, soloOffRel, soloOffInfo);
                var offGathered = GatherNodes(human, offRoots, offChange);
                offSnap = BuildSnap(human, spec, offRoots, offGathered, offPng, offShot.Ok, offShot.Error);
                offSnap["apply"] = ApplyInfo(offChange);
                offSnap["solo"] = soloOffInfo;

                // ---- 穿
                ChangeState onChange = null;
                yield return Apply(human, spec, true, changes, errors, c => onChange = c);
                yield return Settle();
                var onRoots = RootsOf(changes, spec.roots);
                onShot = RenderShot();
                // 穿态的 solo：只留该件 + 素体 + 头部基础网格，差分只剩件本身
                yield return SoloCapture(human, onRoots, onChange != null ? onChange.GameObjects : null,
                    soloOnShot, soloOnPng, soloOnRel, soloOffRel, soloOnInfo);
                onGathered = GatherNodes(human, onRoots, onChange);
                onSnap = BuildSnap(human, spec, onRoots, onGathered, onPng, onShot.Ok, onShot.Error);
                onSnap["apply"] = ApplyInfo(onChange);
                onSnap["solo"] = soloOnInfo;

                // ---- 件区裁剪：solo on/off 差分包围盒外扩 48 px，四张图统一按这个框落盘
                var crop = ComputeCrop(soloOnShot, soloOffShot);
                ProbeRunner.Log("crop " + spec.id + " x=" + crop.x + " y=" + crop.y
                    + " w=" + crop.w + " h=" + crop.h + " canvas=" + crop.w0 + "x" + crop.h0
                    + (string.IsNullOrEmpty(crop.note) ? "" : " note=" + crop.note));

                okOff = WriteShot(offPng, offShot, crop, out errOff);
                okOn = WriteShot(onPng, onShot, crop, out errOn);
                okSoloOff = WriteShot(soloOffPng, soloOffShot, crop, out errSoloOff);
                okSoloOn = WriteShot(soloOnPng, soloOnShot, crop, out errSoloOn);

                offSnap["crop"] = crop.ToDict();
                onSnap["crop"] = crop.ToDict();
                PatchShot(offSnap, okOff, errOff);
                PatchShot(onSnap, okOn, errOn);
                PatchSoloShot(soloOffInfo, okSoloOff, errSoloOff);
                PatchSoloShot(soloOnInfo, okSoloOn, errSoloOn);
                if (!okOff) AddError("shot:" + spec.id + ":off", errOff);
                if (!okOn) AddError("shot:" + spec.id + ":on", errOn);
                if (!okSoloOff) AddError("shot:solo_off:" + spec.id, errSoloOff);
                if (!okSoloOn) AddError("shot:solo_on:" + spec.id, errSoloOn);

                WriteJson(offJson, offSnap);
                WriteJson(onJson, onSnap);
                entry["offJson"] = Rel(offJson);
                entry["onJson"] = Rel(onJson);

                entry["roots"] = onRoots;
                entry["nodeCount"] = onGathered.Nodes.Count;
                entry["materialCount"] = onGathered.Materials.Count;
                entry["textureCount"] = onGathered.Textures.Count;
                entry["missing"] = new List<string>(Snapshot.Missing);
                entry["crop"] = crop.ToDict();
                entry["sec"] = Math.Round((DateTime.Now - t0).TotalSeconds, 2);
                ((List<object>)entry["shots"]).Add(new Dictionary<string, object>
                    { ["kind"] = "off", ["path"] = Rel(offPng), ["ok"] = okOff, ["error"] = errOff });
                ((List<object>)entry["shots"]).Add(new Dictionary<string, object>
                    { ["kind"] = "on", ["path"] = Rel(onPng), ["ok"] = okOn, ["error"] = errOn });
                ProbeRunner.Log("item done " + spec.id + " nodes=" + onGathered.Nodes.Count
                    + " mats=" + onGathered.Materials.Count + " tex=" + onGathered.Textures.Count
                    + " png=" + crop.w + "x" + crop.h);
            }
            finally
            {
                DestroyTex(offShot.Tex);
                DestroyTex(soloOffShot.Tex);
                DestroyTex(onShot.Tex);
                DestroyTex(soloOnShot.Tex);
            }
        }

        private static void DestroyTex(Texture2D tex)
        {
            if (tex != null) UnityEngine.Object.Destroy(tex);
        }

        /// <summary>截图落盘失败时把 JSON 里的截图字段改回 null，缺失项同步。</summary>
        private static void PatchShot(Dictionary<string, object> snap, bool ok, string error)
        {
            if (ok || snap == null) return;
            snap["screenshotPath"] = null;
            snap["screenshotError"] = error;
            Snapshot.AddMissing("screenshotPath");
            snap["missing"] = new List<string>(Snapshot.Missing);
        }

        private static void PatchSoloShot(Dictionary<string, object> info, bool ok, string error)
        {
            if (ok || info == null) return;
            info["shotOk"] = false;
            info["png"] = null;
            info["screenshotError"] = error;
        }

        /// <summary>changed 记下这一次换装落地的东西，用于定位真正新增的渲染根。</summary>
        private class ChangeState
        {
            public List<GameObject> GameObjects = new List<GameObject>();
            public List<Transform> ExtraRoots = new List<Transform>();
            public Dictionary<string, object> Info = new Dictionary<string, object>();
            public int AccessoryCategory = 122;
        }

        /// <summary>这一次换装实际落地的对象与列表信息，写进 JSON 方便逐件核对（不参与 schema）。</summary>
        private static Dictionary<string, object> ApplyInfo(ChangeState state)
        {
            if (state == null) return null;
            return new Dictionary<string, object>
            {
                ["info"] = state.Info,
                ["roots"] = state.ExtraRoots.Select(TransformPath.Of).Cast<object>().ToList(),
                ["objects"] = state.GameObjects.Select(g => g != null ? TransformPath.Of(g.transform) : null).Cast<object>().ToList(),
            };
        }

        private Dictionary<string, object> BuildSnap(Human human, ItemSpec spec, List<string> roots,
            Snapshot.Gathered gathered, string shotPath, bool shotOk, string shotError)
        {
            var snap = Snapshot.Build(human, spec.id, spec.cls, spec.cat, roots);
            Snapshot.Finish(snap, gathered, _cam, shotOk ? shotPath : null,
                shotOk ? "Camera.Render+RenderTexture+ReadPixels" : null);
            if (!shotOk)
            {
                snap["screenshotError"] = shotError;
                Snapshot.AddMissing("screenshotPath");
                snap["missing"] = new List<string>(Snapshot.Missing);
            }
            return snap;
        }

        private IEnumerator Apply(Human human, ItemSpec spec, bool on, List<object> changes,
            List<object> errors, Action<ChangeState> capture)
        {
            var state = new ChangeState();
            IEnumerator it;
            try
            {
                it = ApplyCore(human, spec, on, state);
            }
            catch (Exception e)
            {
                OnApplyError(spec, on, e, errors);
                capture(state);
                yield break;
            }
            while (true)
            {
                object cur;
                try
                {
                    if (!it.MoveNext()) break;
                    cur = it.Current;
                }
                catch (Exception e)
                {
                    OnApplyError(spec, on, e, errors);
                    break;
                }
                yield return cur;
            }
            changes.Add(new Dictionary<string, object>
            {
                ["kind"] = spec.cls,
                ["category"] = spec.cat,
                ["categoryName"] = Snapshot.CategoryName(spec.cat),
                ["id"] = on ? Snapshot.ParseId(spec.id) : 0,
                ["on"] = on,
                ["roots"] = state.ExtraRoots.Select(TransformPath.Of).Where(p => p != null).Cast<object>().ToList(),
                ["info"] = state.Info,
            });
            capture(state);
        }

        private void OnApplyError(ItemSpec spec, bool on, Exception e, List<object> errors)
        {
            errors.Add(new Dictionary<string, object>
            {
                ["where"] = "apply:" + spec.id + ":on=" + on,
                ["error"] = e.GetType().Name + ": " + e.Message,
                ["stack"] = e.StackTrace,
            });
            Debug.LogError("[HC_Probe] apply failed: " + spec.id + " on=" + on + " -> " + e);
            ProbeRunner.Log("apply failed: " + spec.id + " on=" + on + " -> " + e.GetType().Name + ": " + e.Message);
        }

        // ------------------------------------------------------------------ 应用

        private IEnumerator ApplyCore(Human human, ItemSpec spec, bool on, ChangeState state)
        {
            int numId = Snapshot.ParseId(spec.id);
            switch (spec.cls)
            {
                case "cloth":
                    Cloth(human, spec.cat, on ? numId : 0, on, state);
                    return WaitCloth();
                case "hair":
                    Hair(human, human.hair.ClothKind(spec.cat), on ? numId : 0, on, state);
                    return WaitFrames(2);
                case "accessory":
                    state.AccessoryCategory = spec.cat > 0 ? spec.cat : (int)ChaListDefine.CategoryNo.ao_head;
                    Accessory(human, on ? numId : 0, spec.slot, on, state);
                    return WaitFrames(2);
                default:
                    throw new ArgumentException("unknown class " + spec.cls);
            }
        }

        private static IEnumerator Settle()
        {
            yield return null;
            yield return new WaitForEndOfFrame();
            yield return null;
            yield return new WaitForEndOfFrame();
        }

        private static IEnumerator WaitCloth()
        {
            yield return null;
            yield return new WaitForEndOfFrame();
            yield return null;
        }

        private static IEnumerator WaitFrames(int n)
        {
            for (int i = 0; i < n; i++)
            {
                yield return null;
                yield return new WaitForEndOfFrame();
            }
        }

        /// <summary>换装前拍快照：之后凡是新出现且不在快照里的渲染器对象就是这件带来的。</summary>
        private static HashSet<GameObject> RendererObjects(Human human)
        {
            var set = new HashSet<GameObject>();
            foreach (var t in AllTransforms(human.transform))
            {
                var r = t.GetComponent<Renderer>();
                if (r != null) set.Add(r.gameObject);
            }
            return set;
        }

        /// <summary>件根：组件节点优先；饰品退到 ca_slotNN 下的那一层对象；都没有才用渲染器自身。</summary>
        private static Transform ItemRoot(Human human, Transform t)
        {
            var owner = ComponentOwner(human, t);
            if (owner != null) return owner;
            var cur = t;
            int guard = 0;
            while (cur != null && cur != human.transform && guard++ < 256)
            {
                if (cur.parent != null && cur.parent.name.StartsWith("ca_slot", StringComparison.Ordinal)) return cur;
                cur = cur.parent;
            }
            return t;
        }

        private static List<Transform> AddedRoots(Human human, HashSet<GameObject> before,
            ChangeState state)
        {
            var roots = new List<Transform>();
            foreach (var t in AllTransforms(human.transform))
            {
                var r = t.GetComponent<Renderer>();
                if (r == null || before.Contains(r.gameObject)) continue;
                state.GameObjects.Add(r.gameObject);
                // 根取「组件所在节点」（ct_clothesTop / 头发根 / 饰品根）；退化为角色根下最上层祖先
                // 会把 BodyTop 整段（身体和其它部件）都卷进来，所以不用它。
                var top = ItemRoot(human, t);
                if (top != null && !roots.Contains(top)) roots.Add(top);
            }
            return roots;
        }

        private void Cloth(Human human, int cat, int id, bool on, ChangeState state)
        {
            if (cat < 105 || cat > 112) throw new ArgumentException("cloth category must be 105..112");
            var cloth = human.cloth;
            if (cloth == null) throw new NullReferenceException("human.cloth");
            var before = RendererObjects(human);
            ClothChange(cloth, cat, id);
            state.ExtraRoots.AddRange(AddedRoots(human, before, state));
            state.Info["category"] = cat;
            state.Info["id"] = id;
        }

        private static void ClothChange(HumanCloth cloth, int cat, int id)
        {
            // 实参按 interop 签名：Top 是 (id, sub1, sub2, sub3, forceChange, updateClothesState)，其余是 (id, forceChange, updateClothesState)
            switch (cat)
            {
                case 105: cloth.ChangeClothesTop(id, -1, -1, -1, true, true); break;
                case 106: cloth.ChangeClothesBot(id, true, true); break;
                case 107: cloth.ChangeClothesBra(id, true, true); break;
                case 108: cloth.ChangeClothesShorts(id, true, true); break;
                case 109: cloth.ChangeClothesGloves(id, true, true); break;
                case 110: cloth.ChangeClothesPanst(id, true, true); break;
                case 111: cloth.ChangeClothesSocks(id, true, true); break;
                case 112: cloth.ChangeClothesShoes(id, true, true); break;
                default: throw new ArgumentException("cloth category " + cat);
            }
        }

        private void Hair(Human human, int kind, int id, bool on, ChangeState state)
        {
            var hair = human.hair;
            if (hair == null) throw new NullReferenceException("human.hair");
            var before = RendererObjects(human);
            hair.ChangeHair(kind, id, true);
            state.ExtraRoots.AddRange(AddedRoots(human, before, state));
            var slot = hair.Hairs != null && kind >= 0 && kind < hair.Hairs.Length ? hair.Hairs[kind] : null;
            state.Info["kindIndex"] = kind;
            state.Info["id"] = id;
            state.Info["infoId"] = slot?.infoHair != null ? slot.infoHair.Id : -1;
            state.Info["objHair"] = slot?.objHair != null ? TransformPath.Of(slot.objHair.transform) : null;
        }

        private void Accessory(Human human, int id, int slot, bool on, ChangeState state)
        {
            var acs = human.acs;
            if (acs == null) throw new NullReferenceException("human.acs");
            var before = RendererObjects(human);
            // 实参按 interop 签名 ChangeAccessory(slotNo, type, id, parentKey, forceChange)：
            // type 是 ao_* 的 category（不是 kind），清空槽位是 (120=ao_none, id=-1, none)。
            int type = on ? state.AccessoryCategory : (int)ChaListDefine.CategoryNo.ao_none;
            int argId = on ? id : -1;
            var parent = on ? ParentOf(id) : ChaAccessoryDefine.AccessoryParentKey.none;
            string parentError = null;
            try { parent = ParentOf(id); }
            catch (Exception e) { parentError = e.GetType().Name + ": " + e.Message; }
            if (!on) parent = ChaAccessoryDefine.AccessoryParentKey.none;
            acs.ChangeAccessory(slot, type, argId, parent, on);
            var added = AddedRoots(human, before, state);
            var info = state.Info;
            info["slot"] = slot;
            info["id"] = id;
            info["parentKey"] = parent.ToString();
            info["parentKeyRaw"] = (int)parent;
            if (parentError != null) info["parentLookupError"] = parentError;
            try
            {
                var arr = acs.Accessories;
                var acc = arr != null && slot < arr.Length ? arr[slot] : null;
                if (acc != null)
                {
                    if (acc.objAccessory != null)
                    {
                        state.GameObjects.Add(acc.objAccessory);
                        var top = acc.objAccessory.transform;
                        if (top != null && !added.Contains(top)) added.Add(top);
                    }
                    info["objAccessory"] = acc.objAccessory != null ? TransformPath.Of(acc.objAccessory.transform) : null;
                    info["infoId"] = acc.infoAccessory != null ? acc.infoAccessory.Id : -1;
                    info["hasCusAcsCmp"] = acc.cusAcsCmp != null;
                    if (acc.cusAcsCmp != null) info["fkSize"] = (int)acc.cusAcsCmp.FKSize;
                }
            }
            catch (Exception e)
            {
                info["error"] = e.GetType().Name + ": " + e.Message;
            }
            state.ExtraRoots.AddRange(added);
        }

        /// <summary>从 ao_* 列表行的 Parent(57) 列解析饰品挂点；解析失败退回 none（与游戏内 Enum.TryParse 语义一致）。</summary>
        private static ChaAccessoryDefine.AccessoryParentKey ParentOf(int id)
        {
            var ctrl = Character.Human.lstCtrl;
            if (ctrl == null) return ChaAccessoryDefine.AccessoryParentKey.none;
            var lib = ctrl.GetListInfo(ChaListDefine.CategoryNo.ao_head, id);
            if (lib == null) return ChaAccessoryDefine.AccessoryParentKey.none;
            var raw = lib.GetInfo(ChaListDefine.KeyType.Parent);
            if (string.IsNullOrEmpty(raw) || raw == ListInfoBase.FAILED_STR) return ChaAccessoryDefine.AccessoryParentKey.none;
            ChaAccessoryDefine.AccessoryParentKey parent;
            if (Enum.TryParse(raw, out parent)) return parent;
            return ChaAccessoryDefine.AccessoryParentKey.none;
        }

        private static void ResetAll(Human human)
        {
            var cloth = human.cloth;
            if (cloth != null)
                for (int c = 105; c <= 112; c++) ClothChange(cloth, c, 0);
            var hair = human.hair;
            if (hair != null)
            {
                int n = HumanHair.HairKinds != null ? HumanHair.HairKinds.Length : 0;
                for (int k = 0; k < n; k++) hair.ChangeHair(k, 0, true);
            }
            var acs = human.acs;
            if (acs != null && acs.Accessories != null)
                for (int s = 0; s < acs.Accessories.Length; s++)
                    acs.ChangeAccessory(s, (int)ChaListDefine.CategoryNo.ao_none, -1,
                        ChaAccessoryDefine.AccessoryParentKey.none, false);
        }

        // ------------------------------------------------------------------ solo 掩膜

        /// <summary>
        /// 素体 + 头部基础网格的 GameObject 名。solo 态只留这些和目标件本身，其余 Renderer 一律 enabled=false：
        /// 默认内衣、默认刘海、其它件、指甲都不进图，on/off 差分就只剩目标件。
        /// 名字取游戏内实测的网格名（与 AB 预置体一致），不猜层级。
        /// </summary>
        private static readonly HashSet<string> SoloBaseNames = new HashSet<string>(StringComparer.Ordinal)
        {
            "o_body",
            "cf_O_face", "cf_O_mayuge", "cf_O_eyelash_up", "cf_O_eyelid",
            "cf_O_hitomi_L", "cf_O_hitomi_R",
            "cf_O_namida_L", "cf_O_namida_M", "cf_O_namida_S",
            "cf_O_tooth", "cf_O_canine", "cf_O_gag_eye_00",
        };

        /// <summary>一次 solo 隐藏的现场：被关的渲染器与它们原来的 enabled，用于拍完原样恢复。</summary>
        private class SoloHidden
        {
            public readonly List<Renderer> Renderers = new List<Renderer>();
            public readonly List<bool> Enabled = new List<bool>();
            public int HiddenTotal;
            public int HiddenCount;
        }

        /// <summary>
        /// solo 态拍一张：关掉非保留渲染器 → 渲染落图 → 恢复原状。
        /// itemRootPaths / itemObjects 为 null 时不保留件（不穿态只剩素体+头）。
        /// 件归属按 Transform 路径前缀比对：IL2CPP 每次取组件都换一层托管壳，引用相等靠不住。
        /// </summary>
        private IEnumerator SoloCapture(Human human, List<string> itemRootPaths, List<GameObject> itemObjects,
            ShotTex shot, string png, string soloOnRel, string soloOffRel, Dictionary<string, object> info)
        {
            SoloHidden hidden = null;
            var err = (string)null;
            var shotOk = false;
            try
            {
                hidden = SoloHide(human, itemRootPaths, itemObjects, info);
                if (Equals(info["itemRendererMissing"], true))
                    info["warning"] = "件根路径下没匹配到任何渲染器：该件在 solo 态被误关，solo 差分为 0";
                yield return null;
                yield return new WaitForEndOfFrame();
                var rendered = RenderShot();
                shot.Tex = rendered.Tex;
                shot.Error = rendered.Error;
                shot.W = rendered.W;
                shot.H = rendered.H;
                shotOk = shot.Ok;
                err = shot.Error;
            }
            finally
            {
                if (hidden != null) SoloRestore(hidden);
            }
            info["restored"] = true;
            info["shotOk"] = shotOk;
            info["png"] = shotOk ? Rel(png) : null;
            info["soloOnPng"] = soloOnRel;
            info["soloOffPng"] = soloOffRel;
            if (!shotOk)
            {
                info["screenshotError"] = err;
                AddError("shot:" + SysPath.GetFileName(png), err);
            }
            ProbeRunner.Log("solo " + SysPath.GetFileName(png) + " hidden=" + (hidden != null ? hidden.HiddenCount : -1)
                + " kept=" + info["keptCount"] + " shot=" + (shotOk ? "ok" : err));
        }

        /// <summary>把目标件之外的所有渲染器关掉（只动 Renderer.enabled，不动 GameObject，避免关掉件依赖的父节点）。</summary>
        private static SoloHidden SoloHide(Human human, List<string> itemRootPaths, List<GameObject> itemObjects,
            Dictionary<string, object> info)
        {
            var st = new SoloHidden();
            var itemPaths = new List<string>();
            if (itemRootPaths != null)
                foreach (var p in itemRootPaths)
                    if (!string.IsNullOrEmpty(p) && !itemPaths.Contains(p)) itemPaths.Add(p);
            if (itemObjects != null)
                foreach (var go in itemObjects)
                {
                    if (go == null) continue;
                    var p = TransformPath.Of(go.transform);
                    if (!string.IsNullOrEmpty(p) && !itemPaths.Contains(p)) itemPaths.Add(p);
                }

            var keptPaths = new List<object>();
            var hiddenNames = new List<object>();
            var allRenderers = new List<object>();
            var foundBase = new HashSet<string>(StringComparer.Ordinal);
            int keptBase = 0;
            int itemKept = 0;

            foreach (var r in human.transform.GetComponentsInChildren<Renderer>(true))
            {
                if (r == null) continue;
                var goName = r.gameObject != null ? r.gameObject.name : "";
                var path = TransformPath.Of(r.transform);
                var isBase = SoloBaseNames.Contains(goName);
                if (isBase) foundBase.Add(goName);
                var isItem = !isBase && UnderAnyPath(path, itemPaths);
                if (!isBase && allRenderers.Count < 400)
                    allRenderers.Add(new Dictionary<string, object>
                    {
                        ["name"] = goName,
                        ["path"] = path,
                        ["kind"] = isItem ? "item" : "hidden",
                        ["enabled"] = r.enabled,
                    });
                if (isBase || isItem)
                {
                    if (keptPaths.Count < 200) keptPaths.Add(path);
                    if (isBase) keptBase++; else itemKept++;
                    continue;
                }
                st.Renderers.Add(r);
                st.Enabled.Add(r.enabled);
                st.HiddenTotal++;
                if (r.enabled)
                {
                    r.enabled = false;
                    st.HiddenCount++;
                }
                if (hiddenNames.Count < 40) hiddenNames.Add(goName);
            }

            var baseMissing = SoloBaseNames.Where(n => !foundBase.Contains(n)).OrderBy(n => n).ToList();
            info["mode"] = itemPaths.Count > 0 ? "item+body+head" : "body+head";
            info["hiddenCount"] = st.HiddenCount;
            info["hiddenTotal"] = st.HiddenTotal;
            info["hiddenSample"] = hiddenNames;
            info["keptCount"] = keptPaths.Count;
            info["keptRenderers"] = keptPaths;
            info["itemRoots"] = itemPaths.Cast<object>().ToList();
            info["itemRendererCount"] = itemKept;
            info["itemRendererMissing"] = itemPaths.Count > 0 && itemKept == 0;
            info["keptBaseCount"] = keptBase;
            info["baseMissing"] = baseMissing.Cast<object>().ToList();
            info["renderers"] = allRenderers;
            return st;
        }

        /// <summary>路径等于某个根，或在该根之下。</summary>
        private static bool UnderAnyPath(string path, List<string> roots)
        {
            if (string.IsNullOrEmpty(path)) return false;
            foreach (var root in roots)
            {
                if (string.IsNullOrEmpty(root)) continue;
                if (path == root || path.StartsWith(root + "/", StringComparison.Ordinal)) return true;
            }
            return false;
        }

        private static void SoloRestore(SoloHidden st)
        {
            for (int i = 0; i < st.Renderers.Count; i++)
            {
                try
                {
                    if (st.Renderers[i] != null) st.Renderers[i].enabled = st.Enabled[i];
                }
                catch { }
            }
        }

        // ------------------------------------------------------------------ 截图与裁剪

        private sealed class ShotTex
        {
            public Texture2D Tex;
            public string Error;
            public int W;
            public int H;
            public bool Ok => Tex != null;
        }

        /// <summary>件区裁剪框：x/y 左上原点，w0/h0 是原画布尺寸（写进 JSON 供 hcr_iou 还原整幅坐标）。</summary>
        private struct CropBox
        {
            public int x;
            public int y;
            public int w;
            public int h;
            public int w0;
            public int h0;
            public string note;

            public Dictionary<string, object> ToDict()
            {
                return new Dictionary<string, object>
                {
                    ["x"] = x, ["y"] = y, ["w"] = w, ["h"] = h, ["w0"] = w0, ["h0"] = h0,
                };
            }
        }

        /// <summary>
        /// 对选中的相机做一次显式渲染到 RenderTexture，再 ReadPixels 到 Texture2D（不落盘）。
        /// 不走 ScreenCapture（Update 阶段拿不到当前帧，会死等）；整体带超时，失败把原因写进 Error。
        /// </summary>
        private ShotTex RenderShot()
        {
            var res = new ShotTex();
            if (_cam == null)
            {
                res.Error = "no camera";
                return res;
            }
            RenderTexture rt = null;
            Texture2D tex = null;
            var prevActive = RenderTexture.active;
            var prevTarget = _cam.targetTexture;
            try
            {
                float timeout = Float("shotTimeoutSec", 6f);
                var deadline = DateTime.Now.AddSeconds(timeout);
                int w = Mathf.Max(1, Screen.width);
                int h = Mathf.Max(1, Screen.height);
                rt = new RenderTexture(w, h, 24, RenderTextureFormat.ARGB32);
                if (!rt.Create())
                {
                    res.Error = "RenderTexture.Create failed";
                    return res;
                }
                if (DateTime.Now > deadline) { res.Error = "timeout before Render"; return res; }

                _cam.targetTexture = rt;
                _cam.Render();
                _cam.targetTexture = prevTarget;
                if (DateTime.Now > deadline) { res.Error = "timeout after Render"; return res; }

                RenderTexture.active = rt;
                tex = new Texture2D(w, h, TextureFormat.RGBA32, false);
                tex.ReadPixels(new Rect(0, 0, w, h), 0, 0);
                tex.Apply(false);
                RenderTexture.active = prevActive;
                if (DateTime.Now > deadline) { res.Error = "timeout after ReadPixels"; return res; }

                res.Tex = tex;
                res.W = w;
                res.H = h;
                tex = null;
                return res;
            }
            catch (Exception e)
            {
                res.Error = e.GetType().Name + ": " + e.Message;
                return res;
            }
            finally
            {
                try { _cam.targetTexture = prevTarget; } catch { }
                try { RenderTexture.active = prevActive; } catch { }
                if (tex != null) UnityEngine.Object.Destroy(tex);
                if (rt != null)
                {
                    rt.Release();
                    UnityEngine.Object.Destroy(rt);
                }
            }
        }

        /// <summary>
        /// solo on/off 差分包围盒：逐像素三通道差的最大值 &gt; 8，向外各扩 48 px 后 clamp 到画布。
        /// GetPixels32 行序是左下原点，这里换回左上原点写 crop。差分空或有一侧渲染失败时退回整幅。
        /// </summary>
        private static CropBox ComputeCrop(ShotTex on, ShotTex off)
        {
            int w = on.Ok ? on.W : (off.Ok ? off.W : Mathf.Max(1, Screen.width));
            int h = on.Ok ? on.H : (off.Ok ? off.H : Mathf.Max(1, Screen.height));
            if (!on.Ok || !off.Ok)
                return new CropBox { w = w, h = h, w0 = w, h0 = h, note = "solo 截图缺失，退回整幅" };
            if (on.W != off.W || on.H != off.H)
                return new CropBox { w = w, h = h, w0 = w, h0 = h, note = "solo on/off 尺寸不同，退回整幅" };

            var a = on.Tex.GetPixels32();
            var b = off.Tex.GetPixels32();
            int minX = w, minY = h, maxX = -1, maxY = -1;
            for (int y = 0; y < h; y++)
            {
                int row = y * w;
                for (int x = 0; x < w; x++)
                {
                    Color32 pa = a[row + x];
                    Color32 pb = b[row + x];
                    int d = Math.Abs(pa.r - pb.r);
                    int dg = Math.Abs(pa.g - pb.g);
                    int db = Math.Abs(pa.b - pb.b);
                    if (d < dg) d = dg;
                    if (d < db) d = db;
                    if (d <= CropDiffThreshold) continue;
                    if (x < minX) minX = x;
                    if (x > maxX) maxX = x;
                    if (y < minY) minY = y;
                    if (y > maxY) maxY = y;
                }
            }
            if (maxX < 0)
                return new CropBox { w = w, h = h, w0 = w, h0 = h, note = "solo 差分为空，退回整幅" };

            int x0 = Math.Max(0, minX - CropMarginPx);
            int yb0 = Math.Max(0, minY - CropMarginPx);
            int x1 = Math.Min(w - 1, maxX + CropMarginPx);
            int yb1 = Math.Min(h - 1, maxY + CropMarginPx);
            int cw = x1 - x0 + 1;
            int ch = yb1 - yb0 + 1;
            return new CropBox { x = x0, y = h - (yb0 + ch), w = cw, h = ch, w0 = w, h0 = h };
        }

        /// <summary>按裁剪框切出新的 Texture2D；调用方负责销毁。</summary>
        private static Texture2D Cut(Texture2D src, CropBox crop)
        {
            int yBottom = crop.h0 - (crop.y + crop.h);
            var tex = new Texture2D(crop.w, crop.h, TextureFormat.RGBA32, false);
            tex.SetPixels(src.GetPixels(crop.x, yBottom, crop.w, crop.h));
            tex.Apply(false);
            return tex;
        }

        /// <summary>把整幅截图按 crop 裁完再落 PNG；不再写整帧。</summary>
        private bool WriteShot(string path, ShotTex shot, CropBox crop, out string error)
        {
            error = shot.Error;
            if (!shot.Ok) return false;
            Texture2D cut = null;
            try
            {
                var dir = SysPath.GetDirectoryName(path);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                cut = Cut(shot.Tex, crop);
                var png = cut.EncodeToPNG();
                if (png == null || png.Length == 0)
                {
                    error = "EncodeToPNG empty";
                    return false;
                }
                File.WriteAllBytes(path, png);
                error = null;
                Debug.Log("[HC_Probe] shot ok " + path + " crop=" + crop.w + "x" + crop.h);
                ProbeRunner.Log("shot ok " + SysPath.GetFileName(path) + " " + crop.w + "x" + crop.h
                    + " @" + crop.x + "," + crop.y);
                return true;
            }
            catch (Exception e)
            {
                error = e.GetType().Name + ": " + e.Message;
                ProbeRunner.Log("shot failed " + SysPath.GetFileName(path) + " " + error);
                return false;
            }
            finally
            {
                if (cut != null) UnityEngine.Object.Destroy(cut);
            }
        }

        private static void WriteJson(string path, Dictionary<string, object> snap)
        {
            var dir = SysPath.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(path, ProbeJson.Write(snap), ProbeRunner.Utf8NoBom);
        }

        // ------------------------------------------------------------------ 选取

        private static Human PickHuman()
        {
            try
            {
                var lst = Character.Human.list;
                var n = ListAccess.CountOf(lst);
                for (int i = 0; i < n; i++)
                {
                    var h = lst[i];
                    if (h == null || h.transform == null) continue;
                    if (h.transform.gameObject.activeInHierarchy) return h;
                }
                for (int i = 0; i < n; i++)
                    if (lst[i] != null && lst[i].transform != null) return lst[i];
            }
            catch { }

            try
            {
                // Human.list 不可用时退化为按 HumanComponent 找；只走 Component 查找，不做 GameObject 层枚举
                for (int si = 0; si < SceneManager.sceneCount; si++)
                {
                    var sc = SceneManager.GetSceneAt(si);
                    if (!sc.isLoaded) continue;
                    foreach (var root in sc.GetRootGameObjects())
                    {
                        if (root == null) continue;
                        foreach (var hc in root.GetComponentsInChildren<Character.HumanComponent>(true))
                        {
                            var h = hc != null ? hc.Human : null;
                            if (h != null && h.transform != null) return h;
                        }
                    }
                }
            }
            catch { }
            return null;
        }

        /// <summary>
        /// 相机选择：优先 CustomScene 里的 MainCamera（名字含 MainCamera、能看见角色 layer、cullingMask 非 0），
        /// 同分时 depth 大者、再按 path 短的；Manager 下 cullingMask=0 的相机只能兜底。
        /// 只做 Transform/MonoBehaviour 查找，不做 GameObject 层枚举（那会逐个 OpenProcess 枚举窗口，卡死启动期）。
        /// </summary>
        private static Camera PickCamera()
        {
            try
            {
                int humanLayer = 0;
                var h = PickHuman();
                if (h != null && h.transform != null && h.gameObject != null) humanLayer = h.gameObject.layer;
                var found = new List<Camera>();
                var scenes = new List<Scene>();
                for (int i = 0; i < SceneManager.sceneCount; i++)
                {
                    var s = SceneManager.GetSceneAt(i);
                    if (!s.isLoaded) continue;
                    scenes.Add(s);
                    foreach (var r in s.GetRootGameObjects())
                    {
                        if (r == null) continue;
                        AddCameras(r.transform, found);
                    }
                }
                if (found.Count == 0 && h != null && h.transform != null) AddCameras(h.transform.root, found);

                Camera best = null;
                string bestPath = null;
                int bestScore = int.MinValue;
                foreach (var c in found)
                {
                    if (c == null || !c.isActiveAndEnabled) continue;
                    var path = c.transform != null ? TransformPath.Of(c.transform) : null;
                    int score = 0;
                    bool seesHuman = humanLayer > 0 && (c.cullingMask & (1 << humanLayer)) != 0;
                    if (seesHuman) score += 100;
                    if (c.name.IndexOf("MainCamera", StringComparison.OrdinalIgnoreCase) >= 0) score += 50;
                    if (path != null && path.IndexOf("CustomScene", StringComparison.OrdinalIgnoreCase) >= 0) score += 20;
                    if (c.cullingMask != 0) score += 10;
                    // Manager(Clone)/Camera 是 cullingMask=0 的后期相机，渲染不到角色，明确排除
                    if (path != null && path.IndexOf("Manager(Clone)", StringComparison.OrdinalIgnoreCase) >= 0) score -= 500;
                    if (c.targetTexture != null) score -= 100;
                    if (c.depth > 0) score += (int)c.depth;
                    ProbeRunner.Log("camera cand " + path + " cullingMask=0x" + c.cullingMask.ToString("X")
                        + " depth=" + c.depth + " humanLayer=" + humanLayer + " seesHuman=" + seesHuman
                        + " score=" + score);
                    if (score > bestScore)
                    {
                        best = c;
                        bestPath = path;
                        bestScore = score;
                    }
                }
                ProbeRunner.Log("camera chosen " + bestPath + " score=" + bestScore
                    + " (scenes=" + scenes.Count + " cams=" + found.Count + ")");
                return best;
            }
            catch (Exception e)
            {
                ProbeRunner.Log("pick camera failed: " + e.Message);
                return null;
            }
        }

        private static void AddCameras(Transform t, List<Camera> into)
        {
            if (t == null || into.Count > 64) return;
            var cams = t.GetComponentsInChildren<Camera>(false);
            if (cams != null)
                foreach (var c in cams)
                    if (c != null && !into.Contains(c)) into.Add(c);
        }

        // ------------------------------------------------------------------ 节点收集

        private static List<Transform> AllTransforms(Transform root)
        {
            var result = new List<Transform>();
            if (root == null) return result;
            var stack = new Stack<Transform>();
            stack.Push(root);
            int guard = 0;
            while (stack.Count > 0 && guard++ < 50000)
            {
                var t = stack.Pop();
                if (t == null) continue;
                result.Add(t);
                int n = t.childCount;
                for (int i = n - 1; i >= 0; i--) stack.Push(t.GetChild(i));
            }
            return result;
        }

        private static List<string> RootsOf(List<object> changes, List<string> declared)
        {
            var outList = new List<string>(declared);
            foreach (var c in changes)
            {
                var d = c as Dictionary<string, object>;
                if (d == null) continue;
                if (!d.TryGetValue("roots", out var rs)) continue;
                var list = rs as List<object>;
                if (list == null) continue;
                foreach (var r in list)
                {
                    var s = Convert.ToString(r, CultureInfo.InvariantCulture);
                    if (!string.IsNullOrEmpty(s) && !outList.Contains(s)) outList.Add(s);
                }
            }
            return outList;
        }

        private static Snapshot.Gathered GatherNodes(Human human, List<string> roots, ChangeState state)
        {
            var gathered = new Snapshot.Gathered();
            var seenRoots = new HashSet<Transform>();
            Snapshot.ResetMissing();
            Snapshot.ResetDedup();

            // 1) 变换根：渲染器在根或根下
            foreach (var rp in roots)
            {
                if (string.IsNullOrEmpty(rp)) continue;
                var t = FindByPath(human.transform, rp) ?? FindBySuffix(human.transform, rp);
                if (t == null)
                {
                    Snapshot.AddMissing("roots[" + rp + "]");
                    continue;
                }
                if (!seenRoots.Add(t)) continue;
                AddNode(gathered, t);
                foreach (var r in t.GetComponentsInChildren<Renderer>(true))
                {
                    if (r == null) continue;
                    var o = r.gameObject;
                    if (o != t.gameObject) AddNode(gathered, r.transform);
                }
            }

            // 2) 换装直接产出的对象：渲染器可能在根的上层（如 chaF_00/BodyTop 下的组件节点）
            if (state != null)
            {
                foreach (var go in state.GameObjects)
                {
                    if (go == null) continue;
                    var r = go.GetComponent<Renderer>();
                    if (r == null || !r.enabled) continue;
                    if (r.isVisible == false && r.bounds.size == Vector3.zero) continue;
                    var owner = ComponentOwner(human, go.transform);
                    if (owner != null) AddNode(gathered, owner);
                    AddNode(gathered, go.transform);
                }
            }

            var seen = new HashSet<string>();
            var uniq = new List<Dictionary<string, object>>();
            foreach (var n in gathered.Nodes)
            {
                var key = Convert.ToString(n["path"]);
                if (seen.Add(key)) uniq.Add(n);
            }
            gathered.Nodes = uniq;
            return gathered;
        }

        private static void AddNode(Snapshot.Gathered g, Transform t)
        {
            if (t == null) return;
            g.Nodes.Add(Snapshot.Node(t));
            var r = t.GetComponent<Renderer>();
            if (r != null) Snapshot.CollectMaterials(r, g.Materials, g.Textures);
        }

        /// <summary>渲染器归属的组件节点（ChaClothesComponent / ChaAccessoryComponent / ChaCustomHairComponent 所在 Transform）。</summary>
        private static Transform ComponentOwner(Human human, Transform t)
        {
            var cur = t;
            int guard = 0;
            while (cur != null && cur != human.transform && guard++ < 256)
            {
                var comps = cur.GetComponents<Component>();
                foreach (var c in comps)
                {
                    if (c == null) continue;
                    var n = c.GetIl2CppType().Name;
                    if (n.StartsWith("ChaClothesComponent") || n.StartsWith("ChaAccessoryComponent")
                        || n.StartsWith("ChaCustomHairComponent")) return cur;
                }
                cur = cur.parent;
            }
            return null;
        }

        private static Transform FindByPath(Transform root, string path)
        {
            var cur = root;
            foreach (var seg in path.Split('/'))
            {
                if (cur == null) return null;
                if (cur.name == seg) continue;
                Transform next = null;
                for (int i = 0; i < cur.childCount; i++)
                {
                    var c = cur.GetChild(i);
                    if (c.name == seg) { next = c; break; }
                }
                if (next == null) return null;
                cur = next;
            }
            return cur;
        }

        private static Transform FindBySuffix(Transform root, string path)
        {
            foreach (var t in AllTransforms(root))
            {
                var p = TransformPath.Of(t);
                if (p != null && p.EndsWith(path, StringComparison.Ordinal)) return t;
            }
            return null;
        }
    }

    /// <summary>头发 category（101..104）到 HumanHair.ChangeHair 的 kind 下标。</summary>
    public static class HairKindMap
    {
        public static int ClothKind(this HumanHair hair, int category)
        {
            if (category >= 101 && category <= 104) return category - 101;
            throw new ArgumentException("hair category must be 101..104, got " + category);
        }
    }
}