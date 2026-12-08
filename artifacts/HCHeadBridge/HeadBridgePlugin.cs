using System;
using System.IO;
using System.Reflection;
using System.Collections.Generic;
using System.Globalization;
using BepInEx;
using BepInEx.Logging;
using BepInEx.Unity.IL2CPP;
using HarmonyLib;
using UnityEngine;
using Character;
using CharacterCreation;

// v15 bridge: full-face framing via head bounding-box auto-fit + cmd.json command interface.
// tick reads cmd.json (list of {head,yaw,pitch,dist,fov,target,bg,out,preset}); not limited to 3 views.
// front/side/back presets kept. Falls back to built-in demo (default+hanabi) when no cmd.json.
[BepInPlugin("senkini.hc.headbridge", "HC HeadBridge", "0.17.0")]
[BepInProcess("HoneyCome.exe")]
public class HeadBridgePlugin : BasePlugin
{
    public static ManualLogSource L;
    public static string OutDir;
    public static string CmdPath;
    public static bool enteredMaker;
    public static float bootAt = -1f;
    public static readonly string[] HeadKeep =
    {
        "cf_O_face","cf_O_mayuge","cf_O_hitomi","cf_O_eyelash","cf_O_eyelid",
        "cf_O_namida","cf_O_tooth","cf_O_canine","cf_O_tang","cf_O_tango","cf_O_nose"
    };

    public override void Load()
    {
        L = Log;
        OutDir = Path.Combine(Paths.PluginPath, "HeadBridge_out");
        Directory.CreateDirectory(OutDir);
        CmdPath = Path.Combine(OutDir, "cmd.json");
        Append("Load ok v17 cmd=" + CmdPath);
        try
        {
            var h = new Harmony("senkini.hc.headbridge");
            var hcT = Type.GetType("CharacterCreation.HumanCustom, Assembly-CSharp");
            var upd = hcT?.GetMethod("Update", BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public);
            if (upd != null) { h.Patch(upd, null, new HarmonyMethod(typeof(HeadBridgePlugin).GetMethod(nameof(PostHuman)))); Append("patched HumanCustom.Update"); }
            else Append("ERR no HumanCustom.Update");
            var sndT = Type.GetType("Manager.Sound, Assembly-CSharp");
            var sndUpd = sndT?.GetMethod("Update", BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public);
            if (sndUpd != null) { h.Patch(sndUpd, null, new HarmonyMethod(typeof(HeadBridgePlugin).GetMethod(nameof(PostSound)))); Append("patched Manager.Sound.Update"); }
            else Append("ERR no Manager.Sound.Update");
        }
        catch (Exception e) { Append("patch fail " + e.Message); }
    }

    public static void PostSound() { try { EnterMaker(); } catch (Exception e) { Append("PostSound " + e.Message); } }
    public static void PostHuman(object __instance) { try { Run((HumanCustom)__instance); } catch (Exception e) { Append("PostHuman " + e.Message); } }

    static void EnterMaker()
    {
        if (enteredMaker) return;
        float now = Time.realtimeSinceStartup;
        if (bootAt < 0) bootAt = now;
        if (now - bootAt < 12f) return;
        var g = UnityEngine.Object.FindObjectOfType<Manager.Game>();
        if (g == null) return;
        g.LoadSceneAsync(HC.Scenes.CharaCustom, false, null, null);
        enteredMaker = true;
        Append("enter CharaCustom @+" + (int)(now - bootAt) + "s");
    }

    // ---- command model ----
    class Cmd
    {
        public string head = "default";
        public float yaw = 0f, pitch = 0f;
        public float dist = 0f, fov = 0f;         // 0 = auto from bbox
        public Vector3 targetOff;                 // added to bbox center
        public Color bg = new Color(0.5f, 0.5f, 0.5f, 1f);
        public string outName = "shot.png";
    }

    static int step = -1;
    static float stepAt = -1f;
    static volatile bool pending = false;
    static Human human;
    static int headLayerMask = -1;
    static string curHead = null;
    static List<Cmd> queue;
    static int qi = 0;
    static Cmd cur;
    static DateTime cmdStamp = DateTime.MinValue;

    static void Run(HumanCustom hc)
    {
        human = hc.Human;
        if (human == null) return;
        if (step < 0) { step = 0; stepAt = Time.realtimeSinceStartup; Append("seq start"); return; }

        float now = Time.realtimeSinceStartup;
        if (pending) return;
        switch (step)
        {
            case 0: // settle maker, freeze rig, hide body, then load queue (cmd.json or built-in demo)
                if (now - stepAt < 6f) return;
                try { hc.CamCtrl.enabled = false; } catch { }
                DoHide();
                LoadQueue();
                step = 1; stepAt = now; break;
            case 1:
                if (queue == null || qi >= queue.Count) { Append("ALL DONE"); step = 99; stepAt = now; break; }
                cur = queue[qi];
                ApplyHead(hc, cur.head);
                DoHide();
                step = 2; stepAt = now; Append("shot[" + qi + "] head=" + cur.head + " out=" + cur.outName); break;
            case 2: // settle redraw then frame+capture
                if (now - stepAt < 3f) return;
                FrameShot(hc, cur);
                Shoot(cur.outName);
                qi++; step = 1; stepAt = now; break;
            case 99: // idle: live-reload cmd.json when it changes
                if (!File.Exists(CmdPath)) return;
                try
                {
                    var st = File.GetLastWriteTimeUtc(CmdPath);
                    if (st != cmdStamp) { cmdStamp = st; LoadQueue(); if (queue != null && queue.Count > 0) { step = 1; stepAt = now; Append("cmd reload " + queue.Count + " shots"); } }
                }
                catch (Exception e) { Append("cmd read " + e.Message); }
                break;
        }
    }

    static void LoadQueue()
    {
        if (File.Exists(CmdPath))
        {
            try { cmdStamp = File.GetLastWriteTimeUtc(CmdPath); queue = ParseCmdFile(CmdPath); qi = 0; Append("cmd.json loaded " + queue.Count + " shots"); return; }
            catch (Exception e) { Append("cmd parse " + e.Message); }
        }
        queue = BuildDemo(); qi = 0; Append("no cmd.json -> built-in demo " + queue.Count + " shots");
    }

    static List<Cmd> BuildDemo()
    {
        var l = new List<Cmd>();
        foreach (var head in new[] { "default", "hanabi" })
            foreach (var v in new[] { "front", "side", "back" })
            {
                var c = new Cmd { head = head, outName = head + "_" + v + ".png" };
                ApplyPreset(c, v);
                l.Add(c);
            }
        return l;
    }

    static void ApplyPreset(Cmd c, string preset)
    {
        // face is +Z in HC maker; front camera sits on +Z side
        if (preset == "front") { c.yaw = 0f; c.pitch = 5f; }
        else if (preset == "side") { c.yaw = 90f; c.pitch = 0f; }
        else if (preset == "back") { c.yaw = 180f; c.pitch = 5f; }
    }

    static void ApplyHead(HumanCustom hc, string head)
    {
        if (head == curHead) return;
        try
        {
            int id;
            if (head == "default") id = 0;
            else if (head == "hanabi") { RegisterHanabi(); id = 845050; }
            else if (!int.TryParse(head, NumberStyles.Integer, CultureInfo.InvariantCulture, out id)) { Append("bad head " + head); return; }
            hc.Human.face.ChangeHead(id, true);
            hc.Human.fileFace.headId = id;
            hc.Human.ReloadHead();
            curHead = head;
            var ih = hc.Human.face.infoHead;
            Append("head=" + head + " id=" + id + " infoHead=" + (ih != null ? ih.Name : "null"));
        }
        catch (Exception e) { Append("ApplyHead " + e.Message); }
    }

    // Head box anchored at the head bone (cf_J_Head / objHeadBone) world position.
    // NOTE: objHeadBone's transform SUBTREE spans the whole body (sy~1.52) and Renderer.bounds
    // returns the full-body box for skinned meshes -> both useless. The bone POSITION alone is a
    // reliable head anchor (v14 proved face framing from it); use a nominal head box above it,
    // sized to include the chin (head spans ~hr.y .. hr.y+0.24; center hr+0.11, height 0.30).
    static void HeadBounds(HumanCustom hc, out Vector3 center, out Vector3 size)
    {
        Vector3 hr = new Vector3(0f, 1.4f, 0f);
        try
        {
            if (hc.Human.face.objHeadBone != null) hr = hc.Human.face.objHeadBone.transform.position;
        }
        catch (Exception e) { Append("HeadBounds " + e.Message); }
        center = hr + new Vector3(0f, 0.11f, 0f);
        size = new Vector3(0.20f, 0.30f, 0.22f);   // height 0.30 -> bottom = hr-0.04, clears chin
    }

    static void FrameShot(HumanCustom hc, Cmd c)
    {
        try
        {
            var cam = hc.MainCamera;
            if (cam == null) { Append("FrameShot no cam"); return; }
            cam.clearFlags = CameraClearFlags.SolidColor;
            cam.backgroundColor = c.bg;
            if (headLayerMask != -1) cam.cullingMask = headLayerMask;
            cam.orthographic = false;

            Vector3 center, size; HeadBounds(hc, out center, out size);
            Vector3 target = center + c.targetOff;

            float fov = c.fov > 0f ? c.fov : 24f;
            float margin = 1.2f;
            float aspect = (float)Screen.width / Mathf.Max(1, Screen.height);
            float halfV = size.y * margin * 0.5f;
            float halfH = size.x * margin * 0.5f;
            float tanV = Mathf.Tan(fov * 0.5f * Mathf.Deg2Rad);
            float fovH = 2f * Mathf.Atan(tanV * aspect) * Mathf.Rad2Deg;
            float tanH = Mathf.Tan(fovH * 0.5f * Mathf.Deg2Rad);
            float dist = c.dist > 0f ? c.dist : Mathf.Max(halfV / tanV, halfH / tanH);
            cam.fieldOfView = fov;

            float ry = c.yaw * Mathf.Deg2Rad, rp = c.pitch * Mathf.Deg2Rad;
            Vector3 pos = target + new Vector3(
                dist * Mathf.Cos(rp) * Mathf.Sin(ry),
                dist * Mathf.Sin(rp),
                dist * Mathf.Cos(rp) * Mathf.Cos(ry));
            cam.transform.position = pos;
            cam.transform.LookAt(target);
            Append("frame center=" + center + " size=" + size + " dist=" + dist.ToString("0.###") + " fov=" + fov + " pos=" + pos);
        }
        catch (Exception e) { Append("FrameShot " + e.Message); }
    }

    // ---- tiny flat JSON parser for cmd.json (object or array of objects) ----
    static List<Cmd> ParseCmdFile(string path)
    {
        string s = File.ReadAllText(path);
        var list = new List<Cmd>();
        int i = 0;
        while (i < s.Length)
        {
            while (i < s.Length && s[i] != '{') i++;
            if (i >= s.Length) break;
            int end = s.IndexOf('}', i);
            if (end < 0) break;
            string obj = s.Substring(i + 1, end - i - 1);
            i = end + 1;
            list.Add(ParseObj(obj));
        }
        return list;
    }

    static Cmd ParseObj(string body)
    {
        var c = new Cmd();
        foreach (var pair in SplitTop(body))
        {
            int colon = pair.IndexOf(':');
            if (colon < 0) continue;
            string k = pair.Substring(0, colon).Trim().Trim('"');
            string v = pair.Substring(colon + 1).Trim();
            switch (k)
            {
                case "head": c.head = Unquote(v); break;
                case "out": c.outName = Unquote(v); break;
                case "preset": ApplyPreset(c, Unquote(v)); break;
                case "yaw": c.yaw = F(v); break;
                case "pitch": c.pitch = F(v); break;
                case "dist": c.dist = F(v); break;
                case "fov": c.fov = F(v); break;
                case "target": { var a = Arr(v); if (a.Length >= 3) c.targetOff = new Vector3(a[0], a[1], a[2]); break; }
                case "bg": { var a = Arr(v); if (a.Length >= 3) c.bg = new Color(a[0], a[1], a[2], a.Length >= 4 ? a[3] : 1f); break; }
            }
        }
        return c;
    }

    static IEnumerable<string> SplitTop(string s)
    {
        int depth = 0; int start = 0;
        for (int i = 0; i < s.Length; i++)
        {
            char ch = s[i];
            if (ch == '[') depth++;
            else if (ch == ']') depth--;
            else if (ch == ',' && depth == 0) { yield return s.Substring(start, i - start); start = i + 1; }
        }
        if (start < s.Length) yield return s.Substring(start);
    }
    static string Unquote(string v) { v = v.Trim(); if (v.Length >= 2 && v[0] == '"') { int e = v.IndexOf('"', 1); return e > 0 ? v.Substring(1, e - 1) : v.Trim('"'); } return v.Trim('"'); }
    static float F(string v) { float.TryParse(v.Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out float r); return r; }
    static float[] Arr(string v)
    {
        v = v.Trim(); if (v.StartsWith("[")) v = v.Substring(1); if (v.EndsWith("]")) v = v.Substring(0, v.Length - 1);
        var parts = v.Split(','); var a = new float[parts.Length];
        for (int i = 0; i < parts.Length; i++) float.TryParse(parts[i].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out a[i]);
        return a;
    }

    // ---- hanabi head registration (unchanged, proven) ----
    static bool registered = false;
    static bool RegisterHanabi()
    {
        if (registered) return true;
        try
        {
            const string ANAME = "bo_head[845_050]";
            var listPath = Path.Combine(Paths.GameRootPath, @"abdata\list\characustom\000_845050_hanabi_head01.unity3d");
            if (!File.Exists(listPath)) { Append("ERR hanabi list missing"); return false; }
            var ab = AssetBundle.LoadFromFile(listPath);
            if (ab == null) { Append("ERR raw AB null"); return false; }
            var ob = ab.LoadAsset(ANAME, Il2CppInterop.Runtime.Il2CppType.Of<UnityEngine.TextAsset>());
            TextAsset ta = null;
            if (ob != null) { try { ta = ob.Cast<TextAsset>(); } catch { ta = ob as TextAsset; } }
            if (ta == null) { Append("ERR no TextAsset"); return false; }
            var cc = HumanManager.chaListCtrl;
            var live = cc._table[ChaListDefine.CategoryNo.bo_head];
            bool ok = cc.LoadListInfo(live, ta);
            Append("RegisterHanabi LoadListInfo ok=" + ok);
            registered = true; return ok;
        }
        catch (Exception e) { Append("register " + e.Message); return false; }
    }

    static void DoHide()
    {
        int keep = 0, hidden = 0, mask = 0;
        var rends = human.gameObject.GetComponentsInChildren<Renderer>(true);
        foreach (var r in rends)
        {
            if (r == null) continue;
            string nm = r.name ?? "";
            bool isHead = false;
            foreach (var k in HeadKeep) if (nm.StartsWith(k, StringComparison.OrdinalIgnoreCase)) { isHead = true; break; }
            r.enabled = isHead;
            if (isHead) { keep++; mask |= (1 << r.gameObject.layer); } else hidden++;
        }
        if (mask != 0) headLayerMask = mask;
        Append("hide keep=" + keep + " hidden=" + hidden + " headLayerMask=" + headLayerMask);
    }

    static void Shoot(string fname)
    {
        try
        {
            var sh = UnityEngine.Object.FindObjectOfType<ScreenshotHandlerBase>();
            if (sh == null) { Append("ERR no SH"); pending = false; return; }
            var outPath = Path.Combine(OutDir, fname);
            pending = true;
            Action<Texture2D> cb = tex =>
            {
                try
                {
                    if (tex == null) Append("ERR null " + fname);
                    else { byte[] png = tex.EncodeToPNG(); File.WriteAllBytes(outPath, png); Append("WROTE " + fname + " " + tex.width + "x" + tex.height + " " + png.Length + "B"); }
                }
                catch (Exception e) { Append("cb " + fname + " " + e.Message); }
                finally { pending = false; }
            };
            bool ret = sh.TakeScreenshot(512, 512, (Il2CppSystem.Action<Texture2D>)cb);
            Append("Shoot " + fname + " ret=" + ret);
            if (!ret) pending = false;
        }
        catch (Exception e) { Append("shoot " + e.Message); pending = false; }
    }

    static void Append(string s)
    {
        try { File.AppendAllText(Path.Combine(OutDir, "bridge.log"), DateTime.Now.ToString("HH:mm:ss") + " " + s + "\n"); } catch { }
        L?.LogInfo(s);
    }
}


