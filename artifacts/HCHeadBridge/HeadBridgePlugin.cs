using System;
using System.IO;
using System.Reflection;
using System.Collections;
using BepInEx;
using BepInEx.Logging;
using BepInEx.Unity.IL2CPP;
using HarmonyLib;
using UnityEngine;
using Character;
using CharacterCreation;

// v5 bridge: default-head compare + hanabi head swap + tight head framing + front/side/back crops.
// All APIs are DIRECT interop types; head enum = ChaListDefine.CategoryNo.bo_head; swap = HumanFace.ChangeHead.
[BepInPlugin("senkini.hc.headbridge", "HC HeadBridge", "0.5.0")]
[BepInProcess("HoneyCome.exe")]
public class HeadBridgePlugin : BasePlugin
{
    public static ManualLogSource L;
    public static string OutDir;
    public static string ListPath;
    public static bool enteredMaker, started;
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
        ListPath = Path.Combine(Paths.GameRootPath, @"abdata\list\characustom\000_845050_hanabi_head01.unity3d");
        Append("Load ok v14 list=" + ListPath + " exists=" + File.Exists(ListPath));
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

    // sequenced steps driven from HumanCustom.Update; advances only when previous capture finished
    static int step = -1;
    static float stepAt = -1f;
    static volatile bool pending = false;
    static Human human;
    static int headLayerMask = -1;

    static void Run(HumanCustom hc)
    {
        human = hc.Human;
        if (human == null) return;
        if (step < 0) { step = 0; stepAt = Time.realtimeSinceStartup; Append("seq start scene=" + UnityEngine.SceneManagement.SceneManager.GetActiveScene().name); return; }
        float now = Time.realtimeSinceStartup;
        if (pending) return;
        switch (step)
        {
            case 0: // settle, freeze camera rig + solid bg + head-layer cull, hide body, default head
                if (now - stepAt < 6f) return;
                SetupCamera(hc);
                DoHide();
                SetupCamera(hc);   // re-apply culling now that headLayerMask known
                LogHead(hc, "default");
                step = 1; stepAt = now; Append("step1 default front"); break;
            case 1:
                SetView(hc, "front"); Shoot("view_default_front.png"); step = 2; stepAt = now; break;
            case 2: // swap to hanabi head
                SwapHanabi(hc); DoHide(); SetupCamera(hc); LogHead(hc, "after-swap");
                step = 3; stepAt = now; Append("step3 wait redraw"); break;
            case 3:
                if (now - stepAt < 4f) return;
                SetView(hc, "front"); Shoot("hanabi_front.png"); step = 4; stepAt = now; break;
            case 4:
                if (now - stepAt < 1.5f) return;
                SetView(hc, "side"); Shoot("hanabi_side.png"); step = 5; stepAt = now; break;
            case 5:
                if (now - stepAt < 1.5f) return;
                SetView(hc, "back"); Shoot("hanabi_back.png"); step = 6; stepAt = now; break;
            case 6: Append("ALL DONE"); step = 99; break;
        }
    }

    static void SetupCamera(HumanCustom hc)
    {
        try
        {
            if (hc.CamCtrl != null) hc.CamCtrl.enabled = false;   // stop orbital rig overriding our framing
            var cam = hc.MainCamera;
            if (cam == null) { Append("SetupCamera no MainCamera"); return; }
            cam.clearFlags = CameraClearFlags.SolidColor;
            cam.backgroundColor = new Color(0.5f, 0.5f, 0.5f, 1f);
            cam.orthographic = false;
            cam.fieldOfView = 24f;
            cam.nearClipPlane = 0.01f;
            cam.farClipPlane = 100f;
            if (headLayerMask != -1) cam.cullingMask = headLayerMask;
            Append("SetupCamera fov=" + cam.fieldOfView + " clear=" + cam.clearFlags + " cull=" + cam.cullingMask);
        }
        catch (Exception e) { Append("SetupCamera " + e.GetType().Name + ": " + e.Message); }
    }

    static void SetView(HumanCustom hc, string view)
    {
        try
        {
            var cam = hc.MainCamera;
            if (cam == null) { Append("SetView no cam"); return; }
            var ht = hc.Human.face.objHeadBone.transform;
            Vector3 t = ht.position; t.y += 0.10f;
            Vector3 fwd = ht.forward; fwd.y = 0f; fwd.Normalize();   // head facing (horizontal)
            Vector3 right = ht.right; right.y = 0f; right.Normalize();
            float d = 0.62f;
            Vector3 pos = view == "front" ? t + fwd * d
                        : view == "back"  ? t - fwd * d
                                          : t + right * d;          // side
            cam.transform.position = pos;
            cam.transform.LookAt(t);
            Append("SetView " + view + " fwd=" + fwd + " camPos=" + cam.transform.position);
        }
        catch (Exception e) { Append("SetView " + e.Message); }
    }

    static void LogHead(HumanCustom hc, string tag)
    {
        try
        {
            int ord = hc.Human.fileFace.headId;
            var info = HumanManager.chaListCtrl.GetListInfo(ChaListDefine.CategoryNo.bo_head, ord);
            Append(tag + " headId=" + ord + " name=" + (info != null ? info.Name : "null"));
        }
        catch (Exception e) { Append(tag + " log " + e.Message); }
    }

    static bool registered = false;
    static bool RegisterHanabi()
    {
        if (registered) return true;
        try
        {
            const string BKEY = "list/characustom/000_845050_hanabi_head01";
            const string ANAME = "bo_head[845_050]";
            TextAsset ta = null;
            // A) game's loader with filename-derived key (manifests register by FILE name, e.g. list/characustom/000_00)
            try
            {
                var lab = AssetBundleManager.LoadAssetBundle(BKEY, null);
                if (lab == null) lab = AssetBundleManager.GetLoadedAssetBundle(BKEY, null);
                Append("ABM.LoadAssetBundle(" + BKEY + ") -> " + (lab == null ? "null" : ("Bundle=" + (lab.Bundle != null ? "ok" : "null"))));
                if (lab != null && lab.Bundle != null)
                {
                    var ob = lab.Bundle.LoadAsset(ANAME, Il2CppInterop.Runtime.Il2CppType.Of<UnityEngine.TextAsset>());
                    if (ob != null) { try { ta = ob.Cast<TextAsset>(); } catch { ta = ob as TextAsset; } }
                    if (ta == null) { var a = lab.Bundle.LoadAssetWithSubAssets(ANAME); if (a != null && a.Length > 0) { try { ta = a[0].Cast<TextAsset>(); } catch { ta = a[0] as TextAsset; } } }
                    Append("ABM TextAsset -> " + (ta == null ? "null" : ("'" + ta.name + "' bytes=" + ta.bytes.Length)));
                }
            }
            catch (Exception e) { Append("ABM path err " + e.GetType().Name + ": " + e.Message); }
            // B) raw AssetBundle fallback (only if file present)
            if (ta == null && File.Exists(ListPath))
            {
                try
                {
                    var ab = AssetBundle.LoadFromFile(ListPath);
                    if (ab != null)
                    {
                        var ob = ab.LoadAsset(ANAME, Il2CppInterop.Runtime.Il2CppType.Of<UnityEngine.TextAsset>());
                        if (ob != null) { try { ta = ob.Cast<TextAsset>(); } catch { ta = ob as TextAsset; } }
                        Append("raw AB TextAsset -> " + (ta == null ? "null" : ta.name));
                    }
                }
                catch (Exception e) { Append("raw AB err " + e.GetType().Name + ": " + e.Message); }
            }
            if (ta == null) { Append("ERR no TextAsset via ABM or raw AB"); return false; }
            var cc = HumanManager.chaListCtrl;
            int before = cc.CountInfo(ChaListDefine.CategoryNo.bo_head);
            // inject into the LIVE inner dict (table[bo_head]); GetCategoryInfo returns a copy -> must use live table
            Il2CppSystem.Collections.Generic.Dictionary<int, ListInfoBase> live = null;
            try { live = cc._table[ChaListDefine.CategoryNo.bo_head]; } catch (Exception e) { Append("_table[bo_head] err " + e.Message); }
            Append("live dict? " + (live != null) + " (count from GetCat was copy)");
            bool ok;
            if (live != null) ok = cc.LoadListInfo(live, ta);
            else ok = cc.LoadListInfo(cc.GetCategoryInfo(ChaListDefine.CategoryNo.bo_head), ta);
            int after = cc.CountInfo(ChaListDefine.CategoryNo.bo_head);
            Append("LoadListInfo(live) ok=" + ok + " count " + before + "->" + after);
            registered = true;
            return after > before || ok;
        }
        catch (Exception e) { Append("register fail " + e.GetType().Name + ": " + e.Message); return false; }
    }

    static void SwapHanabi(HumanCustom hc)
    {
        try
        {
            RegisterHanabi();
            var cc = HumanManager.chaListCtrl;
            int n = cc.CountInfo(ChaListDefine.CategoryNo.bo_head);
            int pick = -1;
            for (int i = 0; i < n; i++)
            {
                var info = cc.GetListInfo(ChaListDefine.CategoryNo.bo_head, i);
                if (info == null) continue;
                string nm = info.Name ?? "";
                bool hit = nm.IndexOf("hanabi", StringComparison.OrdinalIgnoreCase) >= 0 || info.Id == 845050;
                if (hit) { pick = i; Append("hanabi@idx" + i + " id=" + info.Id + " name=" + nm); break; }
            }
            Append("bo_head count=" + n + " pick=" + pick);
            if (pick >= 0)
            {
                hc.Human.face.ChangeHead(pick, true);
                hc.Human.fileFace.headId = pick;
                hc.Human.ReloadHead();
                Append("ChangeHead(ordinal " + pick + ",true)+ReloadHead");
            }
            else
            {
                // ID-based attempt: mod head id is 845050 directly
                hc.Human.face.ChangeHead(845050, true);
                hc.Human.fileFace.headId = 845050;
                hc.Human.ReloadHead();
                Append("ChangeHead(ID 845050,true)+ReloadHead");
            }
            // confirm
            try
            {
                var ih = hc.Human.face.infoHead;
                Append("CONFIRM headId=" + hc.Human.fileFace.headId + " infoHead.id=" + (ih != null ? ih.Id.ToString() : "null") + " infoHead.name=" + (ih != null ? ih.Name : "null"));
            }
            catch (Exception e) { Append("confirm " + e.Message); }
        }
        catch (Exception e) { Append("swap " + e.GetType().Name + ": " + e.Message); }
    }

    static void DoHide()
    {
        int keep = 0, hidden = 0;
        int mask = 0;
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
        Append("hide keep=" + keep + " hidden=" + hidden + " total=" + rends.Length + " headLayerMask=" + headLayerMask);
    }

    static void Shoot(string fname)
    {
        try
        {
            var sh = UnityEngine.Object.FindObjectOfType<ScreenshotHandlerBase>();
            if (sh == null) { Append("ERR no SH"); pending = true; return; }
            var outPath = Path.Combine(OutDir, fname);
            pending = true;
            Action<Texture2D> cb = tex =>
            {
                try
                {
                    if (tex == null) { Append("ERR null " + fname); }
                    else { byte[] png = tex.EncodeToPNG(); File.WriteAllBytes(outPath, png); Append("WROTE " + fname + " " + tex.width + "x" + tex.height + " " + png.Length + "B"); }
                }
                catch (Exception e) { Append("cb " + fname + " " + e.Message); }
                finally { pending = false; }
            };
            bool ret = sh.TakeScreenshot(512, 512, (Il2CppSystem.Action<Texture2D>)cb);
            Append("Shoot " + fname + " ret=" + ret);
            if (!ret) pending = false;   // handler refused -> advance anyway
        }
        catch (Exception e) { Append("shoot err " + e.Message); pending = false; }
    }

    static void Append(string s)
    {
        try { File.AppendAllText(Path.Combine(OutDir, "bridge.log"), DateTime.Now.ToString("HH:mm:ss") + " " + s + "\n"); } catch { }
        L?.LogInfo(s);
    }
}







