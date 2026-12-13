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

// v71 bridge: renderer isolation in the H scene - read-only 'rendlist' (every renderer with path,
//             mesh and enabled state) and hideRend/showRend actually applied by GlobalRun (it never did:
//             the H loop had no renderer stage, so a hide silently did nothing) + re-applied right
//             before capture (the H animation re-enables renderers every frame); hideRend logs its
//             candidate count and matched names. hideRend candidates come from the human hierarchy or
//             a whole-scene scan (the visible face pieces sit under the stashing object).
// v69 bridge: hair/expression evidence round - read-only probes 'listorder' (a category's live table
//             in load order, so an id can be compared against its position) and 'hairtrace' (postfix
//             trace of HumanHair.ChangeHair / HumanDataCoordinate.LoadBytes with a live parts
//             snapshot); 'hairslots' now walks properties as well (IL2CPP wrappers hide members
//             behind them) and prints every part with id+bundleId; exprDump/exprSet work in the H
//             scene too (GlobalRun dispatches the expr family, FaceRenderers falls back to a
//             whole-scene cf_O_* scan).
// v65 bridge: abprobe direct-evidence upgrade - LoadedAssetBundle -> real UnityEngine.AssetBundle ->
//             sync LoadAsset<TextAsset> per bundle (instance id, byte length, sha1 prefix: live MOD
//             vs oo_base byte compare); LoadAsset type arg now via Il2CppType.Of mirror (the
//             codebase's own idiom).
// v64 bridge: visibility head-mode fix (A/B round: the MOD-card H AV is caused by head mode
//             RE-ENABLING game-disabled renderers; new want = hVisInit && (face || HeadKeep),
//             HeadKeep extended with the real vanilla tongue names o_tang/o_tango read from
//             oo_base; maker ApplyVisibility gets the same init-guard; kept+initDisabledSkipped
//             logged). v59 FixLoadAssetManifest global rewrite REMOVED (abprobe proved
//             MAIN_MANIFEST_NAME=="abdata", so null->abdata was a no-op that polluted all loads).
// v61 bridge: read-only 'abprobe' command -> runtime evidence for the ILLGames TextAsset lookup
//             (ManifestBundlePack keys, _mainBundle.LoadedAssetBundles hits, AssetBundleData
//             isSimulation/IsFile/AllAssetNames, LoadAsset op state per manifest). A/B survival runs
//             (stock vs mod, subject=head vs body) use this to classify the TextAssetData-none cause.
// v60 bridge: InitShapeFace bundle-rewrite for shape tables -> chara/oo_base.unity3d (MOD copies are
//             invisible to HC's TextAssetData path; vanilla table is byte-identical); rebind fallback
//             scans the HumanCustom transform hierarchy when the Human gameObject is dead.
// v59 bridge: LoadAsset manifest-null -> 'abdata' rewrite (MOD-bundle TextAssets were invisible to
//             HC's shape-table lookup: "TextAssetData none"); rebind diagnostics + 900-try window.
// v58 bridge: LoadAsset postfix logs the RETURN value (null vs operation type) for watched assets -
//             proves/disproves the runtime shape-table load; rebind tries counter reset on arm.
// v57 bridge: card-rebind retry loop - a card op arms a pending rebind retried every tick until hc.Human
//             (or FindObjectOfType<Human>) has a real skeleton incl. cf_j_head; fixes bones=0 dead bindings.
// v56 bridge: card-load rebind - after cardNew/cardLoad the static human/boneCache/visRends are
//             re-pointed at the live hc.Human (previs + preshot boundaries, never per-frame);
//             fixes 'cf_j_head not found' / Transform.get_forward NRE on maker shots.
// v55 bridge: shape-pipeline patches fixed - generic object[] __args prefixes (name-bound params and
//             finalizers failed IL compile on this IL2CPP HarmonyX), LoadAsset watch = ShapeHead|hanabi|hz_hide.
// v54 bridge: game-MCP — scene control (maker/freeh/title), character cards (new/save/load/edit/info),
//             free-H entry (hstart), per-command result.json, action-only (shot:0) and keep-camera (frame:0).
// v52 bridge: head AND body framing from bone anchors + cmd.json command interface.
// tick reads cmd.json (list of objects); every key is per-shot and nothing leaks between shots.
// update: subject=head|body (body keeps hair/clothes/accessory, filters NSFW), part+dir camera presets
//         (head/face/chest/waist/torso/arm/forearm/hand/leg/knee/shin/foot/toes/full x front/back/left/right/up/down),
//         fine overrides (anchor/box/zoom/dist/fov/yaw/pitch/roll/target), expr/exprSet/exprDump (blendshapes),
//         pose=tpose|default|list|<index> (game pose list, last item is T-pose), facts dump on start.
// gate: patching and scene entry happen ONLY when the process was started with -hcbridge, HCBRIDGE=1, or
//       a "enable.flag" file sits next to cmd.json. A normal launch is therefore byte-for-byte untouched.
// v51 bridge: full-face framing via head bounding-box auto-fit + cmd.json command interface.
// tick reads cmd.json (list of {head,yaw,pitch,dist,fov,target,bg,out,preset}); not limited to 3 views.
// optional makeup keys write HumanCustom.fileFace (brow/lash/eye/pupil/white) and re-apply before each shot.
// material-side ink: matWhite / matR..matB / matProps / faceTexBlack drive rendFace + the 5 face renderers.
// inkTex=1 / inkTexBlack=1 rebind the brow+lash mask textures at runtime; bake dump proves which.
// matFloats="name=value;name=value" writes float props (_BrowWidth, _Ligjht_influence, _AlphaCutoff, _Dither).
// inkMpb=1 writes the ink into each renderer's MaterialPropertyBlock; 'mpb' lines dump every block.
[BepInPlugin("senkini.hc.headbridge", "HC HeadBridge", "0.76.0")]
[BepInProcess("HoneyCome.exe")]
public class HeadBridgePlugin : BasePlugin
{
    public static ManualLogSource L;
    public static string OutDir;
    public static string CmdPath;
    public static bool enteredMaker;
    public static bool Active;
    public static float bootAt = -1f;
    public static readonly string[] HeadKeep =
    {
        "cf_O_face","cf_O_mayuge","cf_O_hitomi","cf_O_eyelash","cf_O_eyelid",
        "cf_O_namida","cf_O_tooth","cf_O_canine","cf_O_tang","cf_O_tango","cf_O_nose",
        // vanilla H/oo_base renderer names read from the bundles themselves (UnityPy scan, not
        // guessed): the tongue pieces are literally named o_tang / o_tango (o_tang also matches
        // o_tango by prefix, both listed for clarity). HeadKeep without them re-enabled the
        // tongue renderer in head mode from a game-disabled state.
        "o_tang","o_tango"
    };

    // IL2CPP interop spreads game types over several assemblies; "Type, Assembly-CSharp" is not enough.
    static Type FindBridgeType(string full, string nsFree)
    {
        var t = FindType(full);
        if (t == null) t = FindType(nsFree);
        if (t != null) return t;
        // interop assemblies carry the game's namespace only in the .cs proxy layer; fall back to a
        // unique short-name scan across the loaded interop set.
        try
        {
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type[] ts;
                try { ts = asm.GetTypes(); } catch { continue; }
                foreach (var x in ts)
                    if (x.Name == nsFree) return x;
            }
        }
        catch { }
        return null;
    }

    static Type FindType(string fullName)
    {
        var t = Type.GetType(fullName);
        if (t != null) return t;
        try
        {
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                if (!asm.GetName().Name.StartsWith("Assembly-CSharp", StringComparison.OrdinalIgnoreCase)
                    && !asm.GetName().Name.StartsWith("IL", StringComparison.OrdinalIgnoreCase)
                    && !asm.GetName().Name.StartsWith("UnityEngine", StringComparison.OrdinalIgnoreCase)) continue;
                t = asm.GetType(fullName);
                if (t != null) return t;
            }
        }
        catch { }
        // fall back to a short-name scan: interop assemblies do not always keep the game's namespace
        try
        {
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type[] ts;
                try { ts = asm.GetTypes(); } catch { continue; }
                foreach (var x in ts) if (x != null && x.Name == fullName) return x;
            }
        }
        catch { }
        return null;
    }

    public override void Load()
    {
        L = Log;
        OutDir = Path.Combine(Paths.PluginPath, "HeadBridge_out");
        Directory.CreateDirectory(OutDir);
        CmdPath = Path.Combine(OutDir, "cmd.json");
        Active = HasBridgeFlag();
        Append("Load ok v83 active=" + Active + " cmd=" + CmdPath);;
        if (!Active)
        {
            Append("idle: not a bridge launch (need -hcbridge / HCBRIDGE=1 / enable.flag) -> game untouched");
            return;
        }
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
            var fbsT = FindType("ILLGames.Unity.FaceBlendShape");
            var fbsUpd = fbsT?.GetMethod("OnLateUpdate", BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public);
            if (fbsUpd != null) { h.Patch(fbsUpd, null, new HarmonyMethod(typeof(HeadBridgePlugin).GetMethod(nameof(PostFbs)))); Append("patched FaceBlendShape.OnLateUpdate"); }
            else Append("ERR no FaceBlendShape.OnLateUpdate");
            PatchShapeInit(h);
        }
        catch (Exception e) { Append("patch fail " + e.Message); }
    }

    // Instrument the shape pipeline so "the item's table is ignored" stops being a guess: every call
    // the game itself makes to InitShapeFace / InitShapeInfo / LoadAsset is logged with its real
    // arguments. v55: all three use the generic object[] __args prefix - binding by parameter name broke
    // (LoadAsset's real 4th param is manifestAssetBundleName, not 'manifest') and finalizers died in
    // IL compile on this IL2CPP HarmonyX, so the patches are prefix-only.
    static void PatchShapeInit(HarmonyLib.Harmony h)
    {
        var hfT = FindType("Character.HumanFace");
        var m1 = hfT?.GetMethod("InitShapeFace", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        if (m1 != null)
        {
            TryPatch(h, "HumanFace.InitShapeFace", m1,
                new HarmonyMethod(typeof(HeadBridgePlugin).GetMethod(nameof(PreInitShapeFace))), null, null);
        }
        else Append("ERR no HumanFace.InitShapeFace");

        var sbT = FindType("ShapeBodyInfoFemale");
        var m2 = sbT?.GetMethod("InitShapeInfo", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        if (m2 != null) TryPatch(h, "ShapeBodyInfoFemale.InitShapeInfo", m2,
            new HarmonyMethod(typeof(HeadBridgePlugin).GetMethod(nameof(PreInitShapeInfo))), null, null);
        else Append("ERR no ShapeBodyInfoFemale.InitShapeInfo");

        // LoadAsset(string,string,Type,string) is the single choke point for every asset the game reads.
        // v55: generic __args prefix (no name binding at all) + token filter + line budget so the
        // volume stays tiny: only ShapeHead / hanabi / hz_hide traffic is logged.
        var abT = FindType("ILLGames.AssetBundleManager") ?? FindType("AssetBundleManager");
        MethodInfo m4 = null;
        if (abT != null)
        {
            foreach (var m in abT.GetMethods(BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic))
            {
                if (m.Name != "LoadAsset") continue;
                var ps = m.GetParameters();
                if (ps.Length == 4 && ps[0].ParameterType == typeof(string) && ps[1].ParameterType == typeof(string)) { m4 = m; break; }
            }
        }
        if (m4 != null)
        {
            TryPatch(h, "AssetBundleManager.LoadAsset", m4,
                new HarmonyMethod(typeof(HeadBridgePlugin).GetMethod(nameof(PreLoadAsset))),
                new HarmonyMethod(typeof(HeadBridgePlugin).GetMethod(nameof(PostLoadAsset))), null);
            // v64: the v59 "null manifest -> abdata" rewrite is REMOVED. abprobe measured
            // MAIN_MANIFEST_NAME == "abdata", so routing null to abdata was a no-op on the happy
            // path and a global behaviour change on every other LoadAsset call; it is not a fix.
        }
        else Append("ERR no AssetBundleManager.LoadAsset (type=" + (abT == null ? "null" : abT.FullName) + ")");
    }

    static int loadAssetBudget = 400;

    // v58: postfix logs whether the game actually GOT the asset (null = load failure), not just the call.
    // The shape-table mystery hinges on this: container key resolves offline, but is the runtime result null?
    public static void PostLoadAsset(object[] __args, object __result)
    {
        try
        {
            if (loadAssetBudget <= 0) return;
            string b = ArgS(__args, 0);
            string a = ArgS(__args, 1);
            if (!WatchedAsset(a) && !WatchedAsset(b)) return;
            loadAssetBudget--;
            string rt = "null";
            if (__result != null)
            {
                try
                {
                    var pt = __result.GetType();
                    var prop = pt.GetProperty("IsDone");
                    string done = prop != null ? "=" + prop.GetValue(__result) : "";
                    rt = pt.Name + done;
                }
                catch { rt = "obj"; }
            }
            Append("LoadRet asset=" + a + " bundle=" + b + " -> " + rt);
        }
        catch { }
    }

    // Safe arg reader for the generic __args prefixes: never throws, never needs the game's
    // parameter names or exact IL2CPP types.
    static string ArgS(object[] a, int i)
    {
        try { return (a != null && i >= 0 && i < a.Length && a[i] != null) ? a[i].ToString() : "?"; }
        catch { return "?"; }
    }

    static bool WatchedAsset(string s)
    {
        if (string.IsNullOrEmpty(s) || s == "?") return false;
        return s.IndexOf("ShapeHead", StringComparison.OrdinalIgnoreCase) >= 0
            || s.IndexOf("hanabi", StringComparison.OrdinalIgnoreCase) >= 0
            || s.IndexOf("hz_hide", StringComparison.OrdinalIgnoreCase) >= 0;
    }

    // v63 probe: capture one real Il2CppSystem.Type instance from a game LoadAsset call so the
    // abprobe can invoke LoadAsset with the exact interop type the game uses.
    static Il2CppInterop.Runtime.InteropTypes.Il2CppObjectBase capturedType = null;

    public static void PreLoadAsset(object[] __args)
    {
        try
        {
            if (loadAssetBudget <= 0) return;
            if (capturedType == null && __args != null && __args.Length > 2)
                capturedType = __args[2] as Il2CppInterop.Runtime.InteropTypes.Il2CppObjectBase;
            string b = ArgS(__args, 0);
            string a = ArgS(__args, 1);
            if (!WatchedAsset(a) && !WatchedAsset(b)) return;
            loadAssetBudget--;
            Append("LoadAsset bundle=" + b + " asset=" + a + " type=" + ArgS(__args, 2) + " manifest=" + ArgS(__args, 3));
        }
        catch { }
    }

    // One failed patch must not hide the others: each is attempted on its own.
    static void TryPatch(HarmonyLib.Harmony h, string label, MethodBase target,
                         HarmonyMethod pre, HarmonyMethod post, HarmonyMethod final)
    {
        try
        {
            h.Patch(target, pre, post, final);
            Append("patched " + label + " " + Sig(target));
        }
        catch (Exception e) { Append("patch FAIL " + label + ": " + e.GetType().Name + " " + e.Message); }
    }

    static string Sig(MethodBase m)
    {
        var ps = m.GetParameters();
        var l = new List<string>();
        foreach (var p in ps) l.Add(p.ParameterType.Name + " " + p.Name);
        return "(" + string.Join(", ", l.ToArray()) + ")";
    }

    static string Tup(object v)
    {
        try { return v == null ? "null" : v.ToString(); } catch { return "?"; }
    }

    public static void PreInitShapeFace(object[] __args)
    {
        try
        {
            Append("ShpCall InitShapeFace bundle=" + ArgS(__args, 0) + " asset=" + ArgS(__args, 1)
                + " bone=" + ArgS(__args, 2) + " sex=" + ArgS(__args, 3));
        }
        catch (Exception e) { Append("ShpCall InitShapeFace logfail " + e.Message); }
    }

    public static void PreInitShapeInfo(object[] __args)
    {
        try
        {
            Append("ShpCall InitShapeInfo animKey=" + ArgS(__args, 0) + " category=" + ArgS(__args, 1)
                + " trf=" + ArgS(__args, 2) + " sex=" + ArgS(__args, 3));
        }
        catch (Exception e) { Append("ShpCall InitShapeInfo logfail " + e.Message); }
    }

    public static void PreLoadCategory(object[] __args)
    {
        try
        {
            string b = __args.Length > 1 ? ("" + __args[1]) : "?";
            string a = __args.Length > 2 ? ("" + __args[2]) : "?";
            string t = "?";
            if (__args.Length > 3 && __args[3] != null)
            {
                var c = __args[3] as System.Collections.ICollection;
                t = (c != null ? c.Count.ToString() : __args[3].GetType().Name);
            }
            Append("ShpCall LoadCategoryInfoList bundle=" + b + " asset=" + a + " table=" + t);
        }
        catch (Exception e) { Append("ShpCall LoadCategoryInfoList logfail " + e.Message); }
    }

    public static void PostLoadCategory(object __result)
    {
        Append("ShpRet LoadCategoryInfoList -> " + (__result == null ? "null" : __result.ToString()));
    }

    // v55: PostEx finalizer removed - finalizers failed IL compile on this HarmonyX/IL2CPP build
    // ("Parameter count mismatch" in ILManipulator); the patches above are prefix-only.

    // The bridge must not change a normal launch in any way. Only an explicit opt-in (a command line
    // switch, an env var, or a flag file) turns it on; everything else means "load and do nothing".
    static bool HasBridgeFlag()
    {
        try
        {
            foreach (var a in Environment.GetCommandLineArgs())
            {
                string s = (a ?? "").Trim().Trim('"');
                if (s.Equals("-hcbridge", StringComparison.OrdinalIgnoreCase)) return true;
                if (s.Equals("--hcbridge", StringComparison.OrdinalIgnoreCase)) return true;
                if (s.Equals("-hclive", StringComparison.OrdinalIgnoreCase)) return true;
            }
            if ((Environment.GetEnvironmentVariable("HCBRIDGE") ?? "") == "1") return true;
            if (File.Exists(Path.Combine(OutDir, "enable.flag"))) return true;
        }
        catch { }
        return false;
    }

    // FaceBlendShape.OnLateUpdate re-bakes every channel each frame, so a weight written earlier in the
    // frame is gone by render time. The postfix re-applies the sticky expression after it.
    public static void PostFbs() { try { ApplyStickyExpr(); ReapplyHideRend(); } catch { } }
    public static void PostGlobal() { try { GlobalTick(); } catch (Exception e) { Append("PostGlobal " + e.Message); } }

    public static void PostSound() { try { EnterMaker(); } catch (Exception e) { Append("PostSound " + e.Message); } try { GlobalTick(); } catch (Exception e) { Append("GlobalTick " + e.Message); } }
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
    // nullable makeup fields: null = key absent = leave the game's current value untouched, so a
    // cmd.json without them behaves exactly as it did before these keys existed.
    class Cmd
    {
        public string head = null; // omitted preserves current/card head
        public float yaw = 0f, pitch = 0f;
        public bool yawSet, pitchSet;             // distinguishes "explicit 0" from "unset" (dir preset fills)
        public float dist = 0f, fov = 0f;         // 0 = auto from bbox
        public Vector3 targetOff;                 // added to bbox center
        public Color bg = new Color(0.5f, 0.5f, 0.5f, 1f);
        public string outName = "shot.png";
        public int w = 512, h = 512;              // screenshot size

        // ---- v52 framing / body ----
        public string subject = "head";           // head | body | full
        public string part = "";                  // camera anchor part (empty = head, or torso for body)
        public string side = "L";                 // L | R for paired parts
        public string dir = "";                   // front | back | left | right | up | down | three | <yaw degrees>
        public string anchor = "";                // explicit bone name, wins over part
        public Vector3 box;                       // per-axis override of the nominal part box (0 = nominal)
        public float zoom = 1f;                   // multiplies the auto distance
        public float roll = 0f;                   // camera roll in degrees (portrait tilt)
        public float margin = 0f;                 // 0 = 1.2
        public int nsfw = 1;                      // 1 = hide genital/prop renderers in body mode
        public string hide = null, show = null;   // comma lists of renderer-name substrings (show wins)

        public int makeup = 1;                    // 0 = ignore every makeup key below
        public int reload;                        // 1 = Human.ReloadHead() after the re-apply chain

        public int? eyebrowId;                    // mt_eyebrow index (原版 0..19)
        public float? eyebrowW, eyebrowH;         // eyebrowWidth / eyebrowHeight
        public float? eyebrowR, eyebrowG, eyebrowB;   // -> eyebrowColor AND eyebrowColor2

        public int? eyelineUpId;                  // mt_eyeline_up index (原版 0..14)
        public int? eyelineDownId;                // mt_eyeline_down index (原版 0..15)
        public float? eyelineW;                   // eyelineUpWeight
        public float? eyelineR, eyelineG, eyelineB;    // -> eyelineColor
        public float? eyelineR2, eyelineG2, eyelineB2; // -> eyelineColor2
        public float? eyelineR3, eyelineG3, eyelineB3; // -> eyelineColor3

        public int? pupilId;                      // HumanDataFace.pupil[].id (mt_eyepipil)
        public int? whiteId;                      // mt_eye_white index

        public float? whiteBaseR, whiteBaseG, whiteBaseB;   // -> fileFace.whiteBaseColor
        public float? whiteSubR, whiteSubG, whiteSubB;      // -> fileFace.whiteSubColor

        // per pupil entry (written to EVERY element of fileFace.pupil)
        public int? pupilOverId;                  // pupil[].overId
        public float? pupilBaseR, pupilBaseG, pupilBaseB;   // -> pupil[].baseColor
        public float? pupilSubR, pupilSubG, pupilSubB;      // -> pupil[].subColor
        public float? eyeColor01R, eyeColor01G, eyeColor01B;      // -> pupil[].eye01Color
        public float? eyeColor02R, eyeColor02G, eyeColor02B;      // -> pupil[].eye02Color
        public float? eyeColor03R, eyeColor03G, eyeColor03B;      // -> pupil[].eye03Color
        public float? pupilColor01R, pupilColor01G, pupilColor01B; // -> pupil[].pupil01Color
        public float? pupilColor02R, pupilColor02G, pupilColor02B; // -> pupil[].pupil02Color
        public float? pupilColor03R, pupilColor03G, pupilColor03B; // -> pupil[].pupil03Color

        public int matWhite;                      // 1 = overwrite every colour-ish property of the 5 face renderer materials with white
        public float? matR, matG, matB;           // paint _Color of those same materials (keeps each material's alpha)
        public string matProps;                   // "name=r,g,b;name=r,g,b;..." explicit per-property setter
        public List<MatSet> matSets = new List<MatSet>();
        public int matBad;                        // malformed matProps entries
        public int faceTexBlack;                  // 1 = rebind rendFace makeup texture slots to the black placeholder
        public int rebake;                        // 1 = re-run the face/skin texture bake after the data writes

        public int inkTex;                        // 1 = bind runtime ink textures on the brow + lash renderers
        public float? inkR, inkG, inkB;           // brow ink 0..1 (default 75,60,60 / 255)
        public float? lashInkR, lashInkG, lashInkB; // lash ink 0..1 (default 40,11,21 / 255)
        public int inkTexBlack;                   // 1 = bind solid opaque black to the brow/lash texture slots

        public int inkMpb;                        // 1 = write the ink into each renderer's MaterialPropertyBlock

        public string matFloats;                  // "name=value;name=value" float properties
        public List<MatF> matFloatSets = new List<MatF>();
        public int matFloatBad;                   // malformed matFloats entries

        public int tintMaskValue;                 // scope from a Tag: prefix on matWhite/matR..matB (0 = unset)
        public int tintMaskTag;                   // scope from matWhiteTag (0 = unset, wins over tintMaskValue)
        public int faceBlackMask;                 // scope from a Tag: prefix on faceTexBlack (0 = unset)

        public int reloadHead;                    // 1 = reload AFTER the makeup writes (v29 order)
        public string skinSave;                   // "name.png" -> dump the face skin RenderTexture
        public int reloadFirst;                   // 1 = reload BEFORE the makeup writes (v30 order)
        public string shapeSet;                   // "i=v;i=v" -> HumanFace.SetShapeFaceValue(i, v)
        public int shapeDump;                     // 1 = write shape values + cf_O_face bone TRS to a file
        public int shapeProbe;                    // 1 = walk all 51 sliders x 5 values, dump bone TRS table
        public string shapeFile;                  // optional dump file name (default shape_<outName>.txt)
        public string shapeInit;                  // "bundle|asset" -> HumanFace.InitShapeFace(bundle, asset, headBone, 0)
        public int shapeInitReset;                // 1 = clear HumanFace.sibFace first (InitShapeFace is guarded)
        public int humanReload;                   // 1 = Human.Reload() after the head switch (rebuild whole human)
    public int faceRefl;                     // 1 = reflect-dump HumanFace / fileFace / infoHead (incl. dictionaries)
    public string createCharaId;             // "headId" -> set fileFace.headId then re-run the game's own char build
    public string hideRend;                  // comma name-substrings -> force-disable matching renderers (sticky)
    public string showRend;                  // comma name-substrings -> remove from the force-disable set
    public int rendList;                     // 1 = log every Renderer of the subject: path, name, mesh, enabled
    public string probeStr;                  // "bundle|asset;bundle|asset" -> ListInfoBase.IsSuccess + sibFace state
    public string abprobe;                   // v61: "bundle|asset;..." -> read-only ILLGames asset-bundle pipeline probe
    public string manifestreg;               // v66: "<manifestName>" -> manifest registry + game-side manifest load dump
    public string hairslots;
    public string listdump;                  // v67: "<id>,<id>,..." -> live cha-list tables + row membership dump
    public string listorder;                 // v69: "<cat>[#<id>,<id>];<cat>..." -> ORDERED id table of a category
    public string hairbytes;                 // v71: prefix byte dump of LoadBytes; value = ids to locate
    public string chalist;                   // v71: 1 = log ChaListControl lookups during the load window
    public int typeScan;                     // 1 = list every loaded type whose name looks like shape/list/assetbundle
        public int skinAlpha = -1;                // -1 keep, 0/1 = alpha to force on the two Alpha8 face masks
        public int[] skinAlphaRect;               // null = whole texture, else x0,y0,x1,y1 in pixels
        public int skinAlphaShot;                 // 1 = repeat the write right before the shot
        public float? skinR, skinG, skinB;         // skinRGB flat colour fill (alpha preserved)
        public int[] skinRgbRect;                 // null = whole texture, else x0,y0,x1,y1
        public int skinPaint;                     // 1 = blit the source face art into the RT
        public string skinPaintSrc;               // optional: force the paint source texture by name
        public string skinPaintFile;              // optional: PNG on disk used as the paint source
        public int eyeDump;                       // 1 = dump live eye renderers/materials/properties
        public List<EyeSet> eyeCols;              // eyeCol_<prop>=r,g,b[,a] sets, applied to live eye materials
        public string eyeColScope;                // hitomi (default) | eyes | all
        public List<EyeSet> lashCols;             // lashCol<...>=_Prop=r,g,b[,a]
        public List<LashFloat> lashFloats;         // lashFloat<...>=_Prop=v
        public List<TexSet> lashTexs;             // lashTex<...>=_Prop=<pngPath>
        public List<TexSet> faceTexs;             // faceTex<...>=_Prop=<pngPath>
        public List<EyeSet> faceCols;             // faceCol<...>=_Prop=r,g,b[,a]
        public List<LashFloat> faceFloats;        // faceFloat<...>=_Prop=v
        public string faceColScope;               // face (default) | all
        public int faceDump;                      // 1 = typed dump of every face material property
        public int faceNoop;                      // 1 = write each named property back to its current value
        public int faceRepaint;                   // 1 = re-apply the skin paint after the material writes
        public int faceTexRepaint;                // 1 = same, only when faceTex bound a texture
        public string faceDumpScope;              // face (default) | all
        public int skinDump;                      // 1 = dump live face renderers/materials/properties
        public int skinFlip = -1;                 // -1 = unset (default 1), 0/1 = horizontal flip of the painted art
        public float? skinMulR, skinMulG, skinMulB; // per-channel RGB multiplier applied after paint
        public int[] skinMulRect;                 // null = whole texture, else x0,y0,x1,y1
        public int skinRestore;                   // 0 = off, 1 = capture baseline, 2 = restore baseline
        public float? skinGainR, skinGainG, skinGainB; // integer per-channel gain
        public int[] skinGainRect;                // null = whole texture, else x0,y0,x1,y1

        // ---- v52 expressions / pose / diagnostics ----
        public string expr = null;                // preset: neutral|smile|angry|sad|surprise|close_eyes|wink
        public string exprSet = null;             // "channel=weight;channel=weight" (substring match on blendshape name)
        public int exprDump;                      // 1 = log every blendshape name + weight of the face meshes
        public int exprMap;                       // 1 = walk every eyes/brow/mouth pattern index and log what it drives
        public string pose = null;                // tpose | default | list | <index into the game pose list>
        public int poseDump;                      // 1 = log the pose list / candidate controllers
        public int probe;                         // 1 = write the full facts dump (renderers/bones/blendshapes/types)
        public int shaderDump;                    // 1 = dump worn cloth shader property table (names/values/textures/keywords)
        public string dumpTypes;                  // comma list of type-name substrings -> types.txt (enums include values)
        public string liveDump;                   // comma list of member-name substrings -> live Human field/property dump
        public int coordDump;                     // 1 = log the live + card coordinate slots (clothes/hair/accessory ids)
        public int fields;                        // 1 = dump the real member names of the live Human/cloth/hair objects
        public int recv;                          // 1 = route B: HumanCustom.SetReceiver(HumanData) + graphic/clothes refreshers
        public int hdump;                         // 1 = dump the H female's hair state + renderer name census
        public string anchorRend;                // camera framed from this renderer's world bounds
        public int hairtex;                      // 1 = dump hair material texture / colour bindings
        public int hfix;                          // 1 = ChangeHair(parts,id,force) | 2 = ChangeHairFront/Back | 3 = fileHair write + ChangeHair(true)
        public string cloth;                       // "top:845010,bot:845011" -> wear those list rows
        public string clothPath = "change";         // change = ChangeClothes* | reload = file data + ReloadCoordinate
        public string clothRend;                     // comma list of renderer-name substrings the clothMat/clothTex keys apply to
        public string cstate;                      // "top:half,all:clothing,shoes:2" -> cloth state per kind
        public List<LashFloat> clothMats = new List<LashFloat>();  // "_Smoothness=0.2;..." on the worn cloth materials
        public List<TexSet> clothTexs = new List<TexSet>();        // "_Normal_map=path.png" on the worn cloth materials
        public int clothTexLinear = -1;                              // -1 auto (normal maps linear), 0 sRGB, 1 linear

        // ---- v54 game-MCP: scene / character-card / free-H control ----
        public string scene = null;               // maker | freeh | title  -> LoadSceneAsync then continue queue
        public string hstart = null;              // card path -> start free H with that card (HSceneManager route)
        public int hmap = 0;                      // map id for hstart
        public string hprobe = null;              // free-H flow probe: freeh | hscene | anim | watch | types | state
        public string hprobe2 = null;             // type-dump tokens for hprobe=types
        public string hmale = null;               // male card for the direct start route (optional)
        public float hwatch = 0f;                 // seconds of live H-scene state sampling after this command
        public int cardNew;                       // 1 = reset maker to a fresh default character
        public string cardSave = null;            // file name (female dir) or full path -> HumanData.SaveCharaFile
        public string cardLoad = null;            // file name or full path -> HumanData.LoadCharaFile + LoadChara
        public string cardEdit = null;            // "lastname=..;firstname=..;personality=.." on HumanDataParameter
        public int cardInfo;                      // 1 = put character info into result.json
        public int shot = 1;                      // 0 = action-only command, no screenshot
        public int frame = 1;                     // 0 = keep the game's current camera (UI / H scene capture)
    }

    class MatF
    {
        public string name;
        public float v;
        public int scope;                         // 0 = all renderers, else BitFace/.. of one target
    }

    class MatSet
    {
        public string name;
        public float r, g, b;
        public int scope;                         // 0 = all renderers, else BitFace/.. of one target
    }

    static int step = -1;
    static float stepAt = -1f;
    static float extraSettle = 0f;              // extra seconds added to the step-2 settle after a card rebuild
    static int sceneWait = 0;                   // 1 = a scene transition owns the queue (step 97)
    static string sceneTarget = null;           // maker | freeh | hscene
    static volatile bool pending = false;
    static Human human;
    static Human boneOwner;                   // v56: the Human instance boneCache was built from
    static bool rebindPending;                // v56: a card op this command replaced the rig; rebind at use points
    static int headLayerMask = -1;
    static string curHead = null;
    static int coordPending = 0;              // v76: deferred coordinate apply (the card rebuild is async)
    static List<Cmd> queue;
    static int qi = 0;
    static Cmd cur;
    static DateTime cmdStamp = DateTime.MinValue;

    static void Run(HumanCustom hc)
    {
        if (sceneWait != 0 || SceneTag() != "maker") return; // non-maker scenes are driven by GlobalRun
        human = hc.Human;
        if (human == null) return;
        if (step < 0) { step = 0; stepAt = Time.realtimeSinceStartup; Append("seq start"); return; }

        float now = Time.realtimeSinceStartup;
        if (pending) return;
        switch (step)
        {
            case 0: // settle maker, freeze rig, set visibility, then load queue (cmd.json or built-in demo)
                if (now - stepAt < 6f) return;
                try { hc.CamCtrl.enabled = false; } catch { }
                RebuildBoneCache();
                ApplyVisibility(hc, null);
                if (queue == null) LoadQueue();     // re-entry from another scene keeps the live queue
                if (cur == null && queue != null && queue.Count > 0 && queue[0].probe == 1) WriteFacts(hc, queue[0]);
                step = 1; stepAt = now; break;
            case 1:
                if (queue == null || qi >= queue.Count) { Append("ALL DONE"); step = 99; stepAt = now; break; }
                cur = queue[qi];
                ClearCmdErrors();
                if (string.IsNullOrEmpty(cur.expr) && string.IsNullOrEmpty(cur.exprSet)) ClearStickyExpr();
                if (!string.IsNullOrEmpty(cur.scene)) { if (RequestScene(cur.scene)) { step = 97; stepAt = now; } else { WriteResult(cur); qi++; step = 1; } break; }
                if (!string.IsNullOrEmpty(cur.hprobe)) { DoProbe(cur); step = 2; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.hairslots)) { ProbeHairSlots(cur.hairslots); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.listdump)) { ProbeListDump(cur.listdump); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.listorder)) { ProbeListOrder(cur.listorder); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.hairbytes)) { HairBytesInstall(cur.hairbytes); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.chalist)) { ChaListInstall(); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.manifestreg)) { ProbeManifestReg(cur.manifestreg); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.abprobe)) { ProbeAB(cur.abprobe); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.hstart)) { if (DoHStart(cur)) { step = 97; stepAt = now; } else { WriteResult(cur); qi++; step = 1; } break; }
                ApplyCardOps(hc, cur);
                // v56: LoadChara can destroy and recreate the Human (and always its skeleton).
                // The static human/boneCache/visRends would stay bound to the dead instance:
                // "bone 'cf_j_head' not found" fallback framing + Transform.get_forward NRE in FrameShot.
                if (cur.cardNew != 0 || cur.cardLoad != null) { rebindPending = true; rebindTries = 0; Append("cardop: rebind armed"); }
                if (coordPending > 0 && cur.cardLoad == null)
                {
                    coordPending--;
                        }
                LogSkinInit(hc, cur, "pre");
                ApplyHead(hc, cur.head);
                ApplyCloth(hc, cur);
                ApplyPose(hc, cur);
                ApplyExpr(hc, cur);
                ApplyReloadFirst(hc, cur);
                ApplyMakeup(hc, cur);
                ApplyShape(hc, cur);
                ApplyCardSave(hc, cur);       // save after head/card edits, not the pre-command character
                ApplyReloadHead(hc, cur);
                RebuildFace(hc, cur);
                ApplyMatTint(hc, cur);
                ApplyMatProps(hc, cur);
                ApplyMatFloats(hc, cur);
                LogMatScope(cur);
                ApplyFaceTexBlack(hc, cur);
                ApplyInkTex(hc, cur);
                ApplyInkMpb(hc, cur);
                ApplySkinAlpha(hc, cur, "pre");
                ApplyEyeCol(hc, cur, "pre");
                ApplyLashProps(hc, cur, "pre");
                ApplyFaceProps(hc, cur, "pre");
                RebindHuman(hc, "previs");    // v56: caches must belong to the live instance before rescan
                RefreshVisCache();          // head / outfit swaps destroy renderers: re-scan before hiding
                ApplyVisibility(hc, cur);
                ApplyHideRend(hc, cur);
                ApplyClothState(hc, cur);
                ApplyClothMat(hc, cur);
                if (cur.shaderDump == 1) DumpClothShader(hc);
                if (cur.probe == 1) { WriteFacts(hc, cur); DumpFaceCtrl(hc); DumpAnimRoots(hc); }
                if (cur.exprDump == 1) DumpExpr(hc);
                if (cur.rendList == 1) DumpRenderers(hc);
                if (cur.coordDump == 1) { var _hu = LiveHuman(hc, "coordDump");
                    var _co = _hu == null ? null : MemberObj(_hu, "coorde", "Coordinate");
                    CoordSlotLine("coord slot live", MemberObj(_co, "Now", "nowCoordinate"));
                    CoordSlotLine("coord slot card", MemberObj(MemberObj(_hu, "data", "Data"), "coordinate", "Coordinate")); }
                if (cur.fields == 1) DumpLiveFields(hc);
                if (cur.recv == 1) ApplyCardViaReceiver(hc);
                if (cur.hdump == 1) DumpHHair("cmd" + qi);
                if (cur.hfix != 0) ApplyHairFixH(cur);
                if (cur.hairtex == 1) HairTexDump();
                if (cur.exprMap == 1) ExprMap(hc);
                if (cur.poseDump == 1) { DumpPoseCandidates(hc); DumpPoseRuntime(hc); }
                if (cur.poseDump >= 2) { DumpPoseCandidates(hc); DumpPoseDeep(hc); }
                if (cur.poseDump >= 3) DumpPoseApi(hc);
                RtRelease();
                step = 2; stepAt = now; Append("shot[" + qi + "] head=" + cur.head + " view=" + cur.subject + "/" + (cur.part.Length == 0 ? "auto" : cur.part) + "/" + cur.dir + " out=" + cur.outName); break;
            case 2: // settle redraw then frame+capture
                if (rebindPending) TryRebind(hc);   // v57: retry during the settle window, succeed or give up
                if (now - stepAt < 3f + extraSettle) return;
                LogSkinInit(hc, cur, "shot");
                LogFaceDiag(hc);
                LogHold(hc, cur);
                if (cur.shapeDump == 1) DumpShape(hc, cur);
                LogMatDiag(hc, cur);
                LogFaceSlots(hc);
                if (cur.eyeDump == 1) EyeDump(hc, cur);
                if (cur.skinDump == 1) SkinDump(hc, cur);
                LogAllTex(hc);
                LogSkinRegions(hc, cur);
                LogBakeTex(hc);
                if (!string.IsNullOrEmpty(cur.skinSave)) SaveSkinRt(hc, cur.skinSave);
                LogMpb(hc);
                if (!string.IsNullOrEmpty(cur.pose)) ApplyPose(hc, cur);   // re-sample: idle animation may overwrite bones
                if (!string.IsNullOrEmpty(cur.expr) || !string.IsNullOrEmpty(cur.exprSet)) ApplyExpr(hc, cur);  // face weights are re-driven every frame
                ApplySkinAlphaShot(hc, cur);
                if (cur.skinAlphaShot == 1) ApplyEyeCol(hc, cur, "shot");
                if (cur.skinAlphaShot == 1) ApplyLashProps(hc, cur, "shot");
                if (cur.skinAlphaShot == 1) ApplyFaceProps(hc, cur, "shot");
                if (cur.faceNoop == 1) FaceNoop(hc, cur);
                if (cur.faceRepaint == 1) FaceRepaint(hc, cur, "facerepaint");
                if (cur.faceTexRepaint == 1) FaceTexRepaint(hc, cur);
                if (cur.faceDump == 1) FaceDump(hc, cur);
                if (!string.IsNullOrEmpty(cur.pose)) Append("pose: probe@shot " + PoseProbe());
                if (cur.frame != 0) FrameShot(hc, cur);
                if (cur.shot != 0) Shoot(cur.w, cur.h, cur.outName); else Append("action-only (no shot)");
                WriteResult(cur);
                extraSettle = 0f;
                RtRelease();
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

    // ---- clothes: wear a list row by id and drive ClothesState (semi-undress) -----------------
    // The maker's clothes path is HumanCloth.ChangeClothes*(id, ...) plus SetClothesState(kind,
    // state, bool). Both are the game's own calls, so a shot taken after them is the real in-game
    // outfit, texture bake and all. "reload" instead writes the coordinate file data and calls
    // Human.ReloadCoordinate(ReloadFlags.Clothes); it exists as a fallback because which of the two
    // repaints an already-loaded outfit is a fact about this build, not an assumption.
    static readonly string[] ClothKindNames = { "top", "bot", "bra", "shorts", "gloves", "panst", "socks", "shoes" };

    static int ClothKindOf(string name)
    {
        string k = (name ?? "").Trim().ToLowerInvariant();
        for (int i = 0; i < ClothKindNames.Length; i++) if (ClothKindNames[i] == k) return i;
        return -1;
    }

    static string ClothKindRig(int kind) { return "cf_O_" + (kind >= 0 && kind < ClothKindNames.Length ? ClothKindNames[kind] : "?"); }

    // The list row lives in abdata\list\characustom\000_<id>_<anything>.unity3d; the asset inside is
    // <category>[<id with 3-digit groups>]. Load every TextAsset so a name mismatch cannot hide the row.
    // LoadFromFile returns null for a bundle that is already loaded, so the handle is cached: a round
    // that wears the same row twice (or re-wears it after another shot) must not report "AB null".
    static readonly Dictionary<string, AssetBundle> clothAbCache = new Dictionary<string, AssetBundle>();

    static bool RegisterClothRow(int kind, int id)
    {
        try
        {
            string dir = Path.Combine(Paths.GameRootPath, @"abdata\list\characustom");
            string[] files = Directory.GetFiles(dir, "000_" + id + "_*.unity3d");
            if (files.Length == 0) { Append("cloth: no list bundle for id " + id); return false; }
            AssetBundle ab;
            if (!clothAbCache.TryGetValue(files[0], out ab) || ab == null)
            {
                ab = AssetBundle.LoadFromFile(files[0]);
                if (ab == null) { Append("cloth: AB null " + files[0]); return false; }
                clothAbCache[files[0]] = ab;
            }
            var cat = (ChaListDefine.CategoryNo)(105 + kind);
            string want = ClothKindNames[kind] + "[" + (id / 1000) + "_" + (id % 1000).ToString("000") + "]";
            var names = new List<string>();
            names.Add(want);
            try { foreach (var an in ab.GetAllAssetNames()) { string bn = an.Substring(an.LastIndexOf('/') + 1); if (!names.Contains(bn)) names.Add(bn); } } catch { }
            bool ok = false;
            foreach (var an in names)
            {
                TextAsset ta = null;
                try { var ob = ab.LoadAsset(an, Il2CppInterop.Runtime.Il2CppType.Of<TextAsset>()); if (ob != null) ta = ob.Cast<TextAsset>(); } catch { }
                if (ta == null) continue;
                var cc = HumanManager.chaListCtrl;
                ok = cc.LoadListInfo(cc._table[cat], ta);
                Append("cloth: row id=" + id + " asset='" + an + "' cat=" + cat + " LoadListInfo ok=" + ok);
                if (ok) break;
            }
            if (!ok) Append("cloth: row id=" + id + " not registered (tried " + string.Join(",", names.ToArray()) + ")");
            return ok;
        }
        catch (Exception e) { Append("cloth: register " + e.Message); return false; }
    }

    static void ApplyCloth(HumanCustom hc, Cmd c)
    {
        if (string.IsNullOrEmpty(c.cloth)) return;
        try
        {
            var h = hc.Human;
            if (h == null) { Append("cloth: no Human"); return; }
            var cl = h.cloth;
            if (cl == null) { Append("cloth: no HumanCloth"); return; }
            var parts = cl.nowCoordinate.Clothes.parts;
            foreach (var raw in c.cloth.Split(','))
            {
                string spec = raw.Trim(); if (spec.Length == 0) continue;
                string[] kv = spec.Split(':');
                if (kv.Length < 2) { Append("cloth: bad spec " + spec); continue; }
                int kind = ClothKindOf(kv[0]);
                int id;
                if (kind < 0 || !int.TryParse(kv[1], NumberStyles.Integer, CultureInfo.InvariantCulture, out id)) { Append("cloth: bad spec " + spec); continue; }
                RegisterClothRow(kind, id);
                int before = -1; try { before = parts[kind].id; } catch { }
                parts[kind].id = id;
                Append("cloth: " + ClothKindNames[kind] + " id " + before + " -> " + id);
                if (c.clothPath == "reload")
                {
                    try { h.ReloadCoordinate(Human.ReloadFlags.Clothes); Append("cloth: ReloadCoordinate(Clothes) ok"); }
                    catch (Exception e) { Append("cloth: ReloadCoordinate FAIL " + e.Message); }
                }
                else if (kind == 0)
                {
                    try { cl.ChangeClothesTop(id, parts[0].sleevesType, 0, 0, true, true); Append("cloth: ChangeClothesTop ok"); }
                    catch (Exception e) { Append("cloth: ChangeClothesTop FAIL " + e.Message); }
                }
                else
                {
                    try
                    {
                        switch (kind)
                        {
                            case 1: cl.ChangeClothesBot(id, true, true); break;
                            case 2: cl.ChangeClothesBra(id, true, true); break;
                            case 3: cl.ChangeClothesShorts(id, true, true); break;
                            case 4: cl.ChangeClothesGloves(id, true, true); break;
                            case 5: cl.ChangeClothesPanst(id, true, true); break;
                            case 6: cl.ChangeClothesSocks(id, true, true); break;
                            case 7: cl.ChangeClothesShoes(id, true, true); break;
                        }
                        Append("cloth: ChangeClothes" + ClothKindNames[kind] + " ok");
                    }
                    catch (Exception e) { Append("cloth: ChangeClothes" + ClothKindNames[kind] + " FAIL " + e.Message); }
                }
                try
                {
                    var arr = cl.Clothess;
                    var info = arr[kind].infoClothes;
                    Append("cloth: now " + ClothKindNames[kind] + " info=" + (info != null ? info.Name : "null")
                        + " halfType=" + cl.GetHalfUndressType() + " state=" + cl.GetClothesStateType((ChaFileDefine.ClothesKind)kind));
                }
                catch (Exception e) { Append("cloth: readback " + e.Message); }
            }
        }
        catch (Exception e) { Append("cloth: FAIL " + e.Message); }
    }

    // Every renderer that the worn clothes brought in, so a material/txture override lands on the
    // mod's own meshes only (objClothes of each worn kind).
    // `only` narrows the set to renderer names containing one of the comma-separated substrings, so an
    // A/B on one garment cannot silently retune the other garments that happen to be worn.
    static List<Renderer> ClothRenderers(HumanCustom hc, string only = null)
    {
        var outList = new List<Renderer>();
        try
        {
            var cl = hc.Human != null ? hc.Human.cloth : null;
            if (cl == null) return outList;
            var arr = cl.Clothess;
            for (int i = 0; i < arr.Length; i++)
            {
                GameObject go = null;
                try { go = arr[i].objClothes; } catch { }
                if (go == null) continue;
                foreach (var r in go.GetComponentsInChildren<Renderer>(true))
                {
                    if (r == null || outList.Contains(r)) continue;
                    if (!string.IsNullOrEmpty(only) && !MatchList(r.name, only)) continue;
                    outList.Add(r);
                }
            }
        }
        catch (Exception e) { Append("ClothRenderers " + e.Message); }
        return outList;
    }

    static readonly Dictionary<string, Texture2D> clothTexCache = new Dictionary<string, Texture2D>();
    // A/B knobs for the cloth material: floats and PNG texture binds on the live worn materials.
    // This is how "too smooth" stops being a guess - each candidate (spec / smoothness / normal map /
    // detail mask) is one shot at the same camera, and the winner is what gets baked into the bundle.
    static void ApplyClothMat(HumanCustom hc, Cmd c)
    {
        if (c == null || (c.clothMats.Count == 0 && c.clothTexs.Count == 0)) return;
        try
        {
            var rends = ClothRenderers(hc, c.clothRend);
            int nf = 0, nt = 0;
            foreach (var r in rends)
            {
                Material[] mats = null;
                try { mats = r.materials; } catch { }
                if (mats == null) continue;
                foreach (var m in mats)
                {
                    if (m == null) continue;
                    foreach (var f in c.clothMats)
                    {
                        try { if (m.HasProperty(f.prop)) { m.SetFloat(f.prop, f.v); nf++; } } catch { }
                    }
                    foreach (var t in c.clothTexs)
                    {
                        string err;
                        bool linear = c.clothTexLinear >= 0 ? (c.clothTexLinear != 0)
                            : t.prop.IndexOf("Normal", StringComparison.OrdinalIgnoreCase) >= 0;
                        Texture2D tex = LoadPngTex(clothTexCache, t.path, linear, out err);
                        if (tex == null) { Append("clothTex " + t.prop + " load fail " + err); continue; }
                        try { if (m.HasProperty(t.prop)) { m.SetTexture(t.prop, tex); nt++; } } catch { }
                    }
                }
            }
            Append("clothMat: renderers=" + rends.Count + " floatSets=" + nf + " texSets=" + nt
                + (string.IsNullOrEmpty(c.clothRend) ? "" : " only='" + c.clothRend + "'"));
            // readback: proves the values landed on the material the renderer actually draws with
            try
            {
                string rb = null;
                foreach (var r in rends)
                {
                    Material[] mats = null;
                    try { mats = r.materials; } catch { }
                    if (mats == null || mats.Length == 0 || mats[0] == null) continue;
                    Material m0 = mats[0];
                    rb = "mat='" + m0.name + "' shader='" + (m0.shader != null ? m0.shader.name : "?") + "' rend='" + r.name + "'";
                    foreach (var f in c.clothMats)
                    {
                        try { if (m0.HasProperty(f.prop)) rb += " " + f.prop + "=" + m0.GetFloat(f.prop).ToString("0.###"); } catch { }
                    }
                    foreach (var t in c.clothTexs)
                    {
                        try
                        {
                            if (!m0.HasProperty(t.prop)) { rb += " " + t.prop + "=NOPROP"; continue; }
                            Texture tx = m0.GetTexture(t.prop);
                            rb += " " + t.prop + "=" + (tx == null ? "null" : tx.name + "/" + tx.width + "x" + tx.height);
                        }
                        catch { }
                    }
                    break;
                }
                if (rb != null) Append("clothMatReadback: " + rb);
            }
            catch { }
        }
        catch (Exception e) { Append("clothMat FAIL " + e.Message); }
    }

    // Full property table of the cloth shader as it renders: names, floats, bound textures, keywords.
    // Guessing which knob drives the plastic sheen is how the "too smooth" task stalls; print the
    // whole knob list once and read it.
    static void DumpClothShader(HumanCustom hc)
    {
        try
        {
            var seen = new System.Collections.Generic.HashSet<string>();
            foreach (var r in ClothRenderers(hc, null))
            {
                Material[] mats = null;
                try { mats = r.materials; } catch { }
                if (mats == null) continue;
                foreach (var m in mats)
                {
                    if (m == null) continue;
                    if (!seen.Add(m.name)) continue;
                    var sh = m.shader;
                    if (sh == null) { Append("shaderDump: mat='" + m.name + "' shader=null"); continue; }
                    int n = 0;
                    try { n = sh.GetPropertyCount(); } catch { }
                    string kws = "";
                    try { kws = string.Join(",", m.shaderKeywords); } catch { }
                    Append("shaderDump: mat='" + m.name + "' shader='" + sh.name + "' props=" + n + " keywords=[" + kws + "] rend='" + r.name + "'");
                    for (int i = 0; i < n; i++)
                    {
                        string pn;
                        try { pn = sh.GetPropertyName(i); } catch { continue; }
                        string line = "  prop " + pn;
                        bool hasTex = false;
                        try
                        {
                            Texture tx = m.GetTexture(pn);
                            if (tx != null) { line += " TEX=" + tx.name + "/" + tx.width + "x" + tx.height; hasTex = true; }
                        }
                        catch { }
                        if (!hasTex) { try { line += " f=" + m.GetFloat(pn).ToString("0.####"); } catch { } }
                        Append(line);
                    }
                }
            }
        }
        catch (Exception e) { Append("shaderDump FAIL " + e.Message); }
    }

    static void ApplyClothState(HumanCustom hc, Cmd c)
    {
        if (string.IsNullOrEmpty(c.cstate)) return;
        try
        {
            var cl = hc.Human != null ? hc.Human.cloth : null;
            if (cl == null) { Append("cstate: no HumanCloth"); return; }
            foreach (var raw in c.cstate.Split(','))
            {
                string spec = raw.Trim(); if (spec.Length == 0) continue;
                string[] kv = spec.Split(':');
                if (kv.Length < 2) { Append("cstate: bad spec " + spec); continue; }
                string what = kv[0].Trim().ToLowerInvariant(), st = kv[1].Trim().ToLowerInvariant();
                var state = st == "half" || st == "1" ? ChaFileDefine.ClothesState.HalfUndress
                    : (st == "naked" || st == "off" || st == "2") ? ChaFileDefine.ClothesState.Naked
                    : ChaFileDefine.ClothesState.Clothing;
                if (what == "all" || what == "*")
                {
                    cl.SetClothesStateAll(state);
                    Append("cstate: all -> " + state);
                    continue;
                }
                int kind = ClothKindOf(what);
                if (kind < 0) { Append("cstate: bad kind " + what); continue; }
                cl.SetClothesState((ChaFileDefine.ClothesKind)kind, state, true);
                Append("cstate: " + ClothKindNames[kind] + " -> " + state + " (readback " + cl.GetClothesStateType((ChaFileDefine.ClothesKind)kind) + ")");
            }
        }
        catch (Exception e) { Append("cstate: FAIL " + e.Message); }
    }

    static void ApplyHead(HumanCustom hc, string head)
    {
        if (string.IsNullOrEmpty(head) || head == curHead) return;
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
            DumpInfoHead(ih);
        }
        catch (Exception e) { Append("ApplyHead " + e.Message); }
    }

    // The head list row (bo_head) is a ListInfo record; its Bundle/Asset pair is what the game hands
    // to HumanFace.InitShapeFace. Dump every readable member so the shape-table lookup is observable.
    // Resolution vs application: ListInfoBase.IsSuccess(bundle, asset) is the game's own "can this
    // pair be loaded" test. Combined with the live sibFace state it separates "asset not found" from
    // "loaded but the pose is never recomputed".
    static void ProbeAssets(Human hu, string spec)
    {
        try
        {
            var lt = FindType("Character.ListInfoBase");
            var m = lt?.GetMethod("IsSuccess", new[] { typeof(string), typeof(string) });
            foreach (var pair in spec.Split(';'))
            {
                if (pair.Trim().Length == 0) continue;
                var kv = pair.Split('|');
                string b = kv[0], an = kv.Length > 1 ? kv[1] : "";
                string r;
                if (m == null) r = "no IsSuccess";
                else { try { r = m.Invoke(null, new object[] { b, an }).ToString(); } catch (Exception e) { r = "threw " + e.Message + Inn(e); } }
                Append("probeAsset IsSuccess(" + b + ", " + an + ") = " + r);
            }
            var sib = hu.face.sibFace;
            if (sib == null) { Append("probeAsset sibFace=null"); return; }
            Append("probeAsset sibFace type=" + sib.GetType().Name + " sex=" + sib.sex + " initEnd=" + sib.InitEnd);
            int kc = -1; try { kc = sib.GetKeyCount(); } catch (Exception e) { Append("  GetKeyCount threw " + e.Message); }
            int ns = -1, nd = -1;
            Append("probeAsset sibFace keys=" + kc + " dictSrc=" + ns + " dictDst=" + nd + " typeBone=" + sib.typeBone);
        }
        catch (Exception e) { Append("probeAsset FAIL " + e.Message + Inn(e)); }
    }

    // The game builds a Human once, from the char file (fileFace.headId included). Head switching at
    // runtime swaps the prefab but the shape table we saw is never re-read; this re-runs the game's own
    // build so the shape can be initialised for THIS head id.
    static void RebuildChara(HumanCustom hc, Human hu, string headId)
    {
        try
        {
            int id;
            int.TryParse(headId, NumberStyles.Integer, CultureInfo.InvariantCulture, out id);
            hu.fileFace.headId = id;
            Append("createChara: fileFace.headId=" + hu.fileFace.headId + " headInfo=" + (hu.face.infoHead != null ? hu.face.infoHead.Name : "null"));
            var names = new[] { "LoadChara", "InitChara", "CreateChara", "LoadCharaFbxData", "ResetChara", "ChangeChara" };
            foreach (var nm in names)
            {
                MethodInfo mi = null;
                foreach (var m in hc.GetType().GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
                    if (m.Name == nm && m.GetParameters().Length == 0) { mi = m; break; }
                if (mi == null) continue;
                object r = null;
                try { r = mi.Invoke(hc, null); }
                catch (Exception e) { Append("createChara: " + nm + " threw " + e.Message + Inn(e)); continue; }
                Append("createChara: called " + nm + " -> " + (r == null ? "null" : r.GetType().Name));
            }
        }
        catch (Exception e) { Append("createChara FAIL " + e.Message + Inn(e)); }
    }

    // Dump the real (IL2CPP-interop) signatures of the shape / list / assetbundle types so the plugin
    // stops guessing at parameter lists. One file per scan: type_scan.txt
    static void TypeScan(Human hu)
    {
        var sb = new System.Text.StringBuilder();
        string[] wants = { "ShapeHead", "ShapeInfo", "ShapeBody", "ListInfoBase", "AssetBundleManager", "ShapeBase", "HumanFace", "KeyType", "CmpFace" };
        foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
        {
            Type[] ts;
            try { ts = asm.GetTypes(); } catch { continue; }
            foreach (var t in ts)
            {
                bool hit = false;
                foreach (var w in wants) if (t.Name.IndexOf(w, StringComparison.OrdinalIgnoreCase) >= 0) { hit = true; break; }
                if (!hit) continue;
                sb.AppendLine("== " + t.FullName + "  [" + asm.GetName().Name + "]");
                try
                {
                    if (t.IsEnum)
                    {
                        foreach (var nm in Enum.GetNames(t))
                            sb.AppendLine("   enum " + Convert.ToInt64(Enum.Parse(t, nm)) + " = " + nm);
                        continue;
                    }
                }
                catch { }
                try
                {
                    foreach (var m in t.GetMethods(BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly))
                    {
                        var ps = m.GetParameters();
                        var pl = new List<string>();
                        foreach (var p in ps) pl.Add(p.ParameterType.Name + " " + p.Name);
                        sb.AppendLine("   " + (m.IsStatic ? "static " : "") + m.ReturnType.Name + " " + m.Name + "(" + string.Join(", ", pl.ToArray()) + ")");
                    }
                    foreach (var p in t.GetProperties(BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly))
                        sb.AppendLine("   prop " + p.PropertyType.Name + " " + p.Name);
                    foreach (var f in t.GetFields(BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly))
                        sb.AppendLine("   field " + f.FieldType.Name + " " + f.Name);
                }
                catch (Exception e) { sb.AppendLine("   <FAIL " + e.Message + ">"); }
            }
        }
        try
        {
            File.WriteAllText(Path.Combine(OutDir, "type_scan.txt"), sb.ToString());
            Append("typeScan -> type_scan.txt chars=" + sb.Length);
        }
        catch (Exception e) { Append("typeScan write FAIL " + e.Message); }
    }

    static void DumpFaceFields(Human hu, Cmd c)    {
        var sb = new System.Text.StringBuilder();
        try
        {
            DumpObj(sb, hu.face, "face", 3, 64);
            DumpObj(sb, hu.fileFace, "fileFace", 2, 64);
            DumpObj(sb, hu.face.infoHead, "infoHead", 3, 64);
            DumpObj(sb, hu.face.objHeadBone, "objHeadBone", 1, 4);
        }
        catch (Exception e) { sb.AppendLine("FAIL " + e); }
        // the head row's actual columns: ListInfoBase.table is Dictionary<KeyType,string>
        try
        {
            var lb = hu.face.infoHead;
            var tbl = lb != null ? lb.table : null;
            if (tbl == null) sb.AppendLine("infoHead.table = null");
            else
            {
                sb.AppendLine("infoHead.table count=" + tbl.Count);
                foreach (var kv in tbl)
                    sb.AppendLine("  table[" + kv.Key + "] = " + kv.Value);
            }
        }
        catch (Exception e) { sb.AppendLine("table FAIL " + e); }
        try
        {
            string fn = "face_" + (!string.IsNullOrEmpty(c.shapeFile) ? c.shapeFile : "dump.txt");
            File.WriteAllText(Path.Combine(OutDir, fn), sb.ToString());
            Append("faceDump -> " + fn + " chars=" + sb.Length);
        }
        catch (Exception e) { Append("faceDump write FAIL " + e.Message); }
    }

    // Generic reflection dump: scalars inline, collections as [a, b, ...], nested objects one level in.
    static void DumpObj(System.Text.StringBuilder sb, object o, string label, int depth, int max)
    {
        if (o == null) { sb.AppendLine(label + " = null"); return; }
        var t = o.GetType();
        sb.AppendLine(label + " : " + t.FullName);
        if (depth <= 0) return;
        for (var q = t; q != null && q != typeof(object); q = q.BaseType)
        {
            FieldInfo[] fs;
            try { fs = q.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly); }
            catch { continue; }
            foreach (var fi in fs)
            {
                object v = null;
                try { v = fi.GetValue(o); } catch { continue; }
                string key = "  ." + fi.Name + " : " + fi.FieldType.Name;
                if (v == null) { sb.AppendLine(key + " = null"); continue; }
                if (v is string || v is int || v is float || v is bool || v is double || v is byte || v is short || v is long || v is Enum)
                { sb.AppendLine(key + " = " + v); continue; }
                var idict = v as System.Collections.IDictionary;
                if (idict != null)
                {
                    sb.AppendLine(key + " count=" + idict.Count);
                    int k = 0;
                    foreach (System.Collections.DictionaryEntry e in idict)
                    {
                        if (k++ >= max) { sb.AppendLine("    ..."); break; }
                        sb.AppendLine("    [" + e.Key + "] = " + (e.Value == null ? "null" : e.Value.ToString()));
                    }
                    continue;
                }
                if (v is Array)
                {
                    var items = new List<string>();
                    int k = 0;
                    foreach (var it in (Array)v)
                    {
                        if (k++ >= max) { items.Add("..."); break; }
                        items.Add(it == null ? "null" : it.ToString());
                    }
                    sb.AppendLine(key + " len=" + ((Array)v).Length + " = [" + string.Join(", ", items.ToArray()) + "]");
                    continue;
                }
                sb.AppendLine(key + " = " + v.GetType().Name);
                if (depth > 1) DumpObj(sb, v, "   " + label + "." + fi.Name, depth - 1, max);
            }
        }
    }

    static void DumpInfoHead(object ih)
    {
        if (ih == null) { Append("infoHead null"); return; }
        try
        {
            var t = ih.GetType();
            AppendD("infoHead type " + t.FullName);
            for (var q = t; q != null && q != typeof(object); q = q.BaseType)
                foreach (var p in q.GetProperties(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
                {
                    if (p.GetIndexParameters().Length > 0) continue;
                    object v = null; try { v = p.GetValue(ih); } catch { continue; }
                    var s = v as string;
                    if (s != null || v is int || v is float || v is bool)
                        AppendD("  ." + p.Name + " = " + (s ?? v.ToString()));
                }
            foreach (var fi in t.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
            {
                object v = null; try { v = fi.GetValue(ih); } catch { continue; }
                if (v is string || v is int || v is float || v is bool)
                    AppendD("  #" + fi.Name + " = " + v);
            }
        }
        catch (Exception e) { Append("DumpInfoHead " + e.Message); }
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

    // v83: world bounds of the first enabled renderer whose name contains the substring (haystack: name, then
    // sharedMaterial name) - used to frame the hair from what is drawn instead of from a bone.
    static Bounds? RendererBoundsOf(string needle)
    {
        try
        {
            var all = UnityEngine.Object.FindObjectsOfType<Renderer>();
            Bounds? best = null;
            float bestArea = 0f;
            foreach (var r in all)
            {
                if (r == null || !r.enabled) continue;
                string n = r.name;
                if (n.IndexOf(needle, StringComparison.OrdinalIgnoreCase) < 0) continue;
                var b = r.bounds;
                float a = b.size.x * b.size.y + b.size.y * b.size.z + b.size.x * b.size.z;
                if (best == null || a > bestArea) { best = b; bestArea = a; }
            }
            return best;
        }
        catch { return null; }
    }

    static void FrameShot(HumanCustom hc, Cmd c)
    {        try
        {
            var cam = hc != null ? hc.MainCamera : (Camera.main != null ? Camera.main : UnityEngine.Object.FindObjectOfType<Camera>());
            if (cam == null) { Append("FrameShot no cam"); return; }
            cam.clearFlags = CameraClearFlags.SolidColor;
            cam.backgroundColor = c.bg;
            cam.orthographic = false;

            Vector3 target, size; string boneUsed;
            ResolveFraming(hc, c, out target, out size, out boneUsed);
            if (!string.IsNullOrEmpty(c.anchorRend))
            {
                // v83: frame from a renderer's world bounds (hair, mouth, ...) instead of a bone, so the framing
                // follows what is actually drawn rather than an assumed pivot.
                Bounds? bb = RendererBoundsOf(c.anchorRend);
                if (bb.HasValue)
                {
                    target = bb.Value.center;
                    size = bb.Value.size;
                    boneUsed = "rend:" + c.anchorRend;
                }
                else Append("anchorRend miss " + c.anchorRend);
            }

            float fov = c.fov > 0f ? c.fov : 24f;
            float margin = c.margin > 0f ? c.margin : 1.2f;
            float aspect = (float)Screen.width / Mathf.Max(1, Screen.height);
            // a side view sees the depth of the part, so the depth axis has to enter both half extents
            float halfV = Mathf.Max(size.y, size.z) * margin * 0.5f;
            float halfH = Mathf.Max(size.x, size.z) * margin * 0.5f;
            float tanV = Mathf.Tan(fov * 0.5f * Mathf.Deg2Rad);
            float fovH = 2f * Mathf.Atan(tanV * aspect) * Mathf.Rad2Deg;
            float tanH = Mathf.Tan(fovH * 0.5f * Mathf.Deg2Rad);
            float zoom = c.zoom > 0f ? c.zoom : 1f;
            float auto = Mathf.Max(halfV / tanV, halfH / tanH) * zoom;
            float dist = c.dist > 0f ? c.dist : auto;
            cam.fieldOfView = fov;

            float yaw = c.yaw, pitch = c.pitch;
            if (!string.IsNullOrEmpty(c.dir))
            {
                float dy, dp;
                if (DirAngles(c.dir, out dy, out dp))
                {
                    if (!c.yawSet) yaw = dy;
                    if (!c.pitchSet) pitch = dp;
                }
            }
            float ry = yaw * Mathf.Deg2Rad, rp = pitch * Mathf.Deg2Rad;
            Vector3 pos = target + new Vector3(
                dist * Mathf.Cos(rp) * Mathf.Sin(ry),
                dist * Mathf.Sin(rp),
                dist * Mathf.Cos(rp) * Mathf.Cos(ry));
            Quaternion look = Quaternion.LookRotation(target - pos, Vector3.up);
            cam.transform.position = pos;
            cam.transform.rotation = c.roll != 0f ? look * Quaternion.Euler(0f, 0f, c.roll) : look;

            int mask = LayerMaskOfKeptRenderers();
            if (mask != 0) cam.cullingMask = mask;
            Append("frame cam=" + cam.name + " actorFwd=" + (human != null ? human.transform.forward.ToString() : "null")
                + " bone=" + boneUsed + " target=" + target + " size=" + size + " dist=" + dist.ToString("0.###")
                + " fov=" + fov + " yaw=" + yaw + " pitch=" + pitch + " roll=" + c.roll + " mask=" + mask + " pos=" + pos);
            LogFaceLandmark(cam);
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

    // every skin knob is per-cmd: nothing may leak from the previous queue entry
    static void ResetSkinParams(Cmd c)
    {
        c.skinAlpha = -1;
        c.skinAlphaRect = null;
        c.skinAlphaShot = 0;
        c.skinR = null; c.skinG = null; c.skinB = null;
        c.skinRgbRect = null;
        c.skinPaint = 0;
        c.skinPaintSrc = null;
        c.skinPaintFile = null;
        c.skinFlip = -1;
        c.skinMulR = null; c.skinMulG = null; c.skinMulB = null;
        c.skinMulRect = null;
        c.skinGainR = null; c.skinGainG = null; c.skinGainB = null;
        c.skinGainRect = null;
        c.skinRestore = 0;
        c.eyeDump = 0;
        c.eyeCols = null;
        c.lashCols = null;
        c.lashFloats = null;
        c.lashTexs = null;
        c.faceTexs = null;
        c.faceCols = null;
        c.faceFloats = null;
        c.faceColScope = null;
        c.faceDump = 0;
        c.faceNoop = 0;
        c.faceRepaint = 0;
        c.faceTexRepaint = 0;
        c.faceDumpScope = null;
        c.eyeColScope = null;
        c.skinDump = 0;
        c.shapeSet = null;
        c.shapeDump = 0;
        c.shapeProbe = 0;
        c.shapeFile = null;
        c.shapeInit = null;
        c.shapeInitReset = 0;
        c.humanReload = 0;
        c.faceRefl = 0;
        c.createCharaId = null;
        c.hideRend = null;
        c.showRend = null;
        c.probeStr = null;
        c.typeScan = 0;
        c.scene = null;
        c.hstart = null;
        c.hmap = 0;
        c.hprobe = null;
        c.hprobe2 = null;
        c.hmale = null;
        c.hwatch = 0f;
        c.cardNew = 0;
        c.cardSave = null;
        c.cardLoad = null;
        c.cardEdit = null;
        c.cardInfo = 0;
        c.shot = 1;
        c.frame = 1;
    }

    static Cmd ParseObj(string body)
    {
        var c = new Cmd();
        ResetSkinParams(c);
        foreach (var pair in SplitTop(body))
        {
            int colon = pair.IndexOf(':');
            if (colon < 0) continue;
            string k = pair.Substring(0, colon).Trim().Trim('"');
            string v = pair.Substring(colon + 1).Trim();
            if (k.StartsWith("faceTex", StringComparison.OrdinalIgnoreCase) && !string.Equals(k, "faceTexBlack", StringComparison.OrdinalIgnoreCase))
            {
                string tail = k.Substring(7);
                bool numeric = true;
                for (int i = 0; i < tail.Length; i++) if (tail[i] < '0' || tail[i] > '9') { numeric = false; break; }
                if (numeric)
                { if (c.faceTexs == null) c.faceTexs = new List<TexSet>(); ParseTexSets(c.faceTexs, v, "faceTex"); continue; }
            }
            if (k.StartsWith("faceCol", StringComparison.OrdinalIgnoreCase))
            {
                if (string.Equals(k, "faceColScope", StringComparison.OrdinalIgnoreCase))
                {
                    string sv = (Unquote(v) ?? "").Trim().ToLowerInvariant();
                    if (sv == "face" || sv == "all") c.faceColScope = sv;
                    else Append("faceColScope bad value '" + v + "' (want face|all)");
                }
                else { if (c.faceCols == null) c.faceCols = new List<EyeSet>(); ParseColSets(c.faceCols, v, "faceCol"); }
                continue;
            }
            if (k.StartsWith("faceFloat", StringComparison.OrdinalIgnoreCase))
            { if (c.faceFloats == null) c.faceFloats = new List<LashFloat>(); ParseFloatSets(c.faceFloats, v, "faceFloat"); continue; }
            if (k.StartsWith("faceNoop", StringComparison.OrdinalIgnoreCase))
            { c.faceNoop = OptI(v) ?? 1; continue; }
            if (k.StartsWith("faceRepaint", StringComparison.OrdinalIgnoreCase))
            { c.faceRepaint = OptI(v) ?? 1; continue; }
            if (k.StartsWith("faceTexRepaint", StringComparison.OrdinalIgnoreCase))
            { c.faceTexRepaint = OptI(v) ?? 1; continue; }
            if (k.StartsWith("facedump", StringComparison.OrdinalIgnoreCase) || k.StartsWith("faceDump", StringComparison.OrdinalIgnoreCase))
            {
                if (string.Equals(k, "faceDumpScope", StringComparison.OrdinalIgnoreCase))
                {
                    string sv2 = (Unquote(v) ?? "").Trim().ToLowerInvariant();
                    if (sv2 == "face" || sv2 == "all") c.faceDumpScope = sv2;
                    else Append("faceDumpScope bad value '" + v + "' (want face|all)");
                }
                else c.faceDump = OptI(v) ?? 1;
                continue;
            }
            if (k.StartsWith("lashTex", StringComparison.OrdinalIgnoreCase))
            { if (c.lashTexs == null) c.lashTexs = new List<TexSet>(); ParseTexSets(c.lashTexs, v, "lashTex"); continue; }
            if (k.StartsWith("lashCol", StringComparison.OrdinalIgnoreCase))
            { if (c.lashCols == null) c.lashCols = new List<EyeSet>(); ParseColSets(c.lashCols, v, "lashCol"); continue; }
            if (k.StartsWith("lashFloat", StringComparison.OrdinalIgnoreCase))
            { if (c.lashFloats == null) c.lashFloats = new List<LashFloat>(); ParseFloatSets(c.lashFloats, v, "lashFloat"); continue; }
            if (k.StartsWith("eyeCol", StringComparison.OrdinalIgnoreCase))
            {
                if (string.Equals(k, "eyeColScope", StringComparison.OrdinalIgnoreCase))
                {
                    string sv = (Unquote(v) ?? "").Trim().ToLowerInvariant();
                    if (sv == "hitomi" || sv == "eyes" || sv == "all") c.eyeColScope = sv;
                    else Append("eyeColScope bad value '" + v + "' (want hitomi|eyes|all)");
                }
                else { if (c.eyeCols == null) c.eyeCols = new List<EyeSet>(); ParseColSets(c.eyeCols, v, "eyeCol"); }
                continue;
            }
            switch (k)
            {
                case "head": c.head = Unquote(v); break;
                case "out": c.outName = Unquote(v); break;
                case "scene": c.scene = Unquote(v); break;
                case "hstart": c.hstart = Unquote(v); break;
                case "hmap": c.hmap = OptI(v) ?? 0; break;
                case "hprobe": c.hprobe = Unquote(v); break;
                case "hprobe2": c.hprobe2 = Unquote(v); break;
                case "hmale": c.hmale = Unquote(v); break;
                case "hwatch": c.hwatch = OptF(v) ?? 0f; break;
                case "cardNew": c.cardNew = OptI(v) ?? 1; break;
                case "cardSave": c.cardSave = Unquote(v); break;
                case "cardLoad": c.cardLoad = Unquote(v); break;
                case "cardEdit": c.cardEdit = Unquote(v); break;
                case "cardInfo": c.cardInfo = OptI(v) ?? 1; break;
                case "shot": c.shot = OptI(v) ?? 1; break;
                case "frame": c.frame = OptI(v) ?? 1; break;
                case "preset": ApplyPreset(c, Unquote(v)); break;
                case "yaw": c.yaw = F(v); c.yawSet = true; break;
                case "pitch": c.pitch = F(v); c.pitchSet = true; break;
                case "dist": c.dist = F(v); break;
                case "fov": c.fov = F(v); break;
                case "target": { var a = Arr(v); if (a.Length >= 3) c.targetOff = new Vector3(a[0], a[1], a[2]); break; }
                case "bg": { var a = Arr(v); if (a.Length >= 3) c.bg = new Color(a[0], a[1], a[2], a.Length >= 4 ? a[3] : 1f); break; }
                case "subject": c.subject = Unquote(v); break;
                case "part": c.part = Unquote(v); break;
                case "side": c.side = Unquote(v); break;
                case "dir": c.dir = Unquote(v); break;
                case "anchor": c.anchor = Unquote(v); break;
                case "box": { var a = Arr(v); if (a.Length >= 3) c.box = new Vector3(a[0], a[1], a[2]); break; }
                case "zoom": c.zoom = F(v); break;
                case "roll": c.roll = F(v); break;
                case "margin": c.margin = F(v); break;
                case "nsfw": c.nsfw = OptI(v) ?? 1; break;
                case "hide": c.hide = Unquote(v); break;
                case "hideRend": c.hideRend = Unquote(v); Append("parse hideRend raw=" + v + " -> '" + (c.hideRend ?? "") + "'"); break;
                case "showRend": c.showRend = Unquote(v); break;
                case "show": c.show = Unquote(v); break;
                case "size": { var a = Arr(v); if (a.Length >= 2) { c.w = (int)a[0]; c.h = (int)a[1]; } else if (a.Length == 1) { c.w = c.h = (int)a[0]; } break; }
                case "expr": c.expr = Unquote(v); break;
                case "exprSet": c.exprSet = Unquote(v); break;
                case "exprDump": c.exprDump = OptI(v) ?? 1; break;
                case "exprMap": c.exprMap = OptI(v) ?? 1; break;
                case "pose": c.pose = Unquote(v); break;
                case "poseDump": c.poseDump = OptI(v) ?? 1; break;
                case "probe": c.probe = OptI(v) ?? 1; break;
                case "dumpTypes": c.dumpTypes = Unquote(v); break;
                case "liveDump": c.liveDump = Unquote(v); break;
                case "coordDump": c.coordDump = OptI(v) ?? 1; break;
                                case "fields": c.fields = OptI(v) ?? 1; break;
                case "recv": c.recv = OptI(v) ?? 1; break;
                case "hdump": c.hdump = OptI(v) ?? 1; break;
                case "hfix": c.hfix = OptI(v) ?? 1; break;
                case "anchorRend": c.anchorRend = Unquote(v); break;
                case "hairtex": c.hairtex = OptI(v) ?? 1; break;
                                                                                case "cloth": c.cloth = Unquote(v); break;
                case "clothPath": c.clothPath = Unquote(v); break;
                case "clothRend": c.clothRend = Unquote(v); break;
                case "cstate": c.cstate = Unquote(v); break;
                case "clothMat": ParseFloatSets(c.clothMats, v, "clothMat"); break;
                case "clothTex": ParseTexSets(c.clothTexs, v, "clothTex"); break;
                case "clothTexLinear": int.TryParse(v, out c.clothTexLinear); break;
                case "shaderDump": int.TryParse(v, out c.shaderDump); break;
                // ---- optional makeup overrides (absent key = leave current game value) ----
                case "makeup": c.makeup = OptI(v) ?? 1; break;
                case "reload": c.reload = OptI(v) ?? 0; break;
                case "eyebrowId": c.eyebrowId = OptI(v); break;
                case "eyebrowW": c.eyebrowW = OptF(v); break;
                case "eyebrowH": c.eyebrowH = OptF(v); break;
                case "eyebrowR": c.eyebrowR = OptF(v); break;
                case "eyebrowG": c.eyebrowG = OptF(v); break;
                case "eyebrowB": c.eyebrowB = OptF(v); break;
                case "eyelineUpId": c.eyelineUpId = OptI(v); break;
                case "eyelineDownId": c.eyelineDownId = OptI(v); break;
                case "eyelineW": c.eyelineW = OptF(v); break;
                case "eyelineR": c.eyelineR = OptF(v); break;
                case "eyelineG": c.eyelineG = OptF(v); break;
                case "eyelineB": c.eyelineB = OptF(v); break;
                case "eyelineR2": c.eyelineR2 = OptF(v); break;
                case "eyelineG2": c.eyelineG2 = OptF(v); break;
                case "eyelineB2": c.eyelineB2 = OptF(v); break;
                case "eyelineR3": c.eyelineR3 = OptF(v); break;
                case "eyelineG3": c.eyelineG3 = OptF(v); break;
                case "eyelineB3": c.eyelineB3 = OptF(v); break;
                case "pupilId": c.pupilId = OptI(v); break;
                case "whiteId": c.whiteId = OptI(v); break;
                case "whiteBaseR": c.whiteBaseR = OptF(v); break;
                case "whiteBaseG": c.whiteBaseG = OptF(v); break;
                case "whiteBaseB": c.whiteBaseB = OptF(v); break;
                case "whiteSubR": c.whiteSubR = OptF(v); break;
                case "whiteSubG": c.whiteSubG = OptF(v); break;
                case "whiteSubB": c.whiteSubB = OptF(v); break;
                case "pupilOverId": c.pupilOverId = OptI(v); break;
                case "pupilBaseR": c.pupilBaseR = OptF(v); break;
                case "pupilBaseG": c.pupilBaseG = OptF(v); break;
                case "pupilBaseB": c.pupilBaseB = OptF(v); break;
                case "pupilSubR": c.pupilSubR = OptF(v); break;
                case "pupilSubG": c.pupilSubG = OptF(v); break;
                case "pupilSubB": c.pupilSubB = OptF(v); break;
                case "eyeColor01R": c.eyeColor01R = OptF(v); break;
                case "eyeColor01G": c.eyeColor01G = OptF(v); break;
                case "eyeColor01B": c.eyeColor01B = OptF(v); break;
                case "eyeColor02R": c.eyeColor02R = OptF(v); break;
                case "eyeColor02G": c.eyeColor02G = OptF(v); break;
                case "eyeColor02B": c.eyeColor02B = OptF(v); break;
                case "eyeColor03R": c.eyeColor03R = OptF(v); break;
                case "eyeColor03G": c.eyeColor03G = OptF(v); break;
                case "eyeColor03B": c.eyeColor03B = OptF(v); break;
                case "pupilColor01R": c.pupilColor01R = OptF(v); break;
                case "pupilColor01G": c.pupilColor01G = OptF(v); break;
                case "pupilColor01B": c.pupilColor01B = OptF(v); break;
                case "pupilColor02R": c.pupilColor02R = OptF(v); break;
                case "pupilColor02G": c.pupilColor02G = OptF(v); break;
                case "pupilColor02B": c.pupilColor02B = OptF(v); break;
                case "pupilColor03R": c.pupilColor03R = OptF(v); break;
                case "pupilColor03G": c.pupilColor03G = OptF(v); break;
                case "pupilColor03B": c.pupilColor03B = OptF(v); break;
                case "matWhite": c.matWhite = ScopedInt("matWhite", v, ref c.tintMaskValue); break;
                case "matR": c.matR = ScopedFloat("matR", v, ref c.tintMaskValue); break;
                case "matG": c.matG = ScopedFloat("matG", v, ref c.tintMaskValue); break;
                case "matB": c.matB = ScopedFloat("matB", v, ref c.tintMaskValue); break;
                case "matWhiteTag": c.tintMaskTag = ScopeMask(Unquote(v), "matWhiteTag"); Append("matScope matWhiteTag=" + MaskText(c.tintMaskTag)); break;
                case "matProps": c.matProps = Unquote(v); ParseMatSets(c, c.matProps); break;
                case "matFloats": c.matFloats = Unquote(v); ParseMatFloatSets(c, c.matFloats); break;
                case "faceTexBlack": c.faceTexBlack = ScopedInt("faceTexBlack", v, ref c.faceBlackMask); break;
                case "reloadHead": c.reloadHead = OptI(v) ?? 0; break;
                case "skinSave": c.skinSave = Unquote(v); break;
                case "reloadFirst": c.reloadFirst = OptI(v) ?? 0; break;
                case "shapeSet": c.shapeSet = Unquote(v); break;
                case "shapeDump": c.shapeDump = OptI(v) ?? 1; break;
                case "shapeProbe": c.shapeProbe = OptI(v) ?? 1; break;
                case "shapeInit": c.shapeInit = Unquote(v); break;
                case "shapeInitReset": c.shapeInitReset = OptI(v) ?? 1; break;
                case "humanReload": c.humanReload = OptI(v) ?? 1; break;
            case "faceRefl": c.faceRefl = OptI(v) ?? 1; break;
            case "typeScan": c.typeScan = OptI(v) ?? 1; break;
            case "createChara": c.createCharaId = Unquote(v) ?? "0"; break;
            case "probeStr": c.probeStr = Unquote(v); break;
            case "abprobe": c.abprobe = Unquote(v); break;
            case "manifestreg": c.manifestreg = Unquote(v); break;
            case "hairslots": c.hairslots = Unquote(v); break;
                case "rendlist": c.rendList = OptI(v) ?? 1; break;
            case "listdump": c.listdump = Unquote(v); break;
            case "listorder": c.listorder = Unquote(v); break;
                        case "hairbytes": c.hairbytes = Unquote(v) ?? "1"; break;
            case "chalist": c.chalist = Unquote(v) ?? "1"; break;
                case "shapeFile": c.shapeFile = (Unquote(v) ?? "").Trim(); if (c.shapeFile.Length == 0) c.shapeFile = null; break;
                case "skinAlpha": ParseSkinAlpha(c, v); break;
                case "skinAlphaShot": c.skinAlphaShot = OptI(v) ?? 0; break;
                case "skinRGB": ParseSkinRgb(c, v); break;
                case "skinPaint": c.skinPaint = OptI(v) ?? 0; break;
                case "skinPaintSrc": c.skinPaintSrc = (Unquote(v) ?? "").Trim(); if (c.skinPaintSrc.Length == 0) c.skinPaintSrc = null; break;
                case "skinPaintFile": c.skinPaintFile = (Unquote(v) ?? "").Trim(); if (c.skinPaintFile.Length == 0) c.skinPaintFile = null; break;
                case "skinFlip": c.skinFlip = OptI(v) ?? 1; break;
                case "skinMul": ParseSkinMul(c, v); break;
                case "skinMulRect": ParseSkinMul(c, v); break;
                case "skinRestore": c.skinRestore = ParseRestoreMode(v); break;
                case "skinGain": ParseSkinGain(c, v); break;
                case "eyedump": c.eyeDump = OptI(v) ?? 1; break;
                case "skindump": c.skinDump = OptI(v) ?? 1; break;
                case "rebake": c.rebake = OptI(v) ?? 0; break;
                case "inkTex": c.inkTex = OptI(v) ?? 0; break;
                case "inkR": c.inkR = OptF(v); break;
                case "inkG": c.inkG = OptF(v); break;
                case "inkB": c.inkB = OptF(v); break;
                case "lashInkR": c.lashInkR = OptF(v); break;
                case "lashInkG": c.lashInkG = OptF(v); break;
                case "lashInkB": c.lashInkB = OptF(v); break;
                case "inkTexBlack": c.inkTexBlack = OptI(v) ?? 0; break;
                case "inkMpb": c.inkMpb = OptI(v) ?? 0; break;
            }
        }
        return c;
    }

    static IEnumerable<string> SplitTop(string s)
    {
        int depth = 0; int start = 0; bool inStr = false;
        for (int i = 0; i < s.Length; i++)
        {
            char ch = s[i];
            if (ch == '"') { inStr = !inStr; continue; }   // commas inside a string value are data, not separators
            if (inStr) continue;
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

    // ---- optional-key parsers: malformed/absent value yields null = "not specified" ----
    static int? OptI(string v)
    {
        int r;
        return int.TryParse(v.Trim().Trim('"'), NumberStyles.Integer, CultureInfo.InvariantCulture, out r) ? (int?)r : null;
    }
    static float? OptF(string v)
    {
        float r;
        return float.TryParse(v.Trim().Trim('"'), NumberStyles.Float, CultureInfo.InvariantCulture, out r) ? (float?)r : null;
    }

    // "1" or "Eyebrow:1"; an unknown tag is reported and the key is ignored (never parsed as a value)
    static int ScopedInt(string key, string raw, ref int maskSlot)
    {
        string v = Unquote(raw);
        int sc;
        string rest;
        if (!SplitScope(v, out sc, out rest))
        {
            Append("matScope unknown tag '" + v.Substring(0, v.IndexOf(':')).Trim() + "' in " + key + " ignored");
            return 0;
        }
        if (sc != 0) maskSlot |= sc;
        return OptI(rest) ?? 0;
    }

    static float? ScopedFloat(string key, string raw, ref int maskSlot)
    {
        string v = Unquote(raw);
        int sc;
        string rest;
        if (!SplitScope(v, out sc, out rest))
        {
            Append("matScope unknown tag '" + v.Substring(0, v.IndexOf(':')).Trim() + "' in " + key + " ignored");
            return null;
        }
        if (sc != 0) maskSlot |= sc;
        return OptF(rest);
    }

    // "name=r,g,b;name=r,g,b" -> per-property colour writes (, and ; are only separators outside quotes)
    static void ParseMatSets(Cmd c, string spec)
    {
        c.matSets = new List<MatSet>();
        if (spec == null) return;
        string[] items = spec.Split(';');
        for (int i = 0; i < items.Length; i++)
        {
            string it = items[i].Trim();
            if (it.Length == 0) continue;
            int sc;
            string body;
            if (!SplitScope(it, out sc, out body))
            {
                c.matBad++;
                Append("matScope unknown tag '" + it.Substring(0, it.IndexOf(':')).Trim() + "' entry skipped ('" + it + "')");
                continue;
            }
            int eq = body.IndexOf('=');
            if (eq <= 0) { c.matBad++; Append("matProps bad entry '" + it + "' (want name=r,g,b)"); continue; }
            string nm = body.Substring(0, eq).Trim();
            string[] ch = body.Substring(eq + 1).Split(',');
            float r, g, b;
            if (nm.Length == 0 || ch.Length < 3
                || !float.TryParse(ch[0].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out r)
                || !float.TryParse(ch[1].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out g)
                || !float.TryParse(ch[2].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out b))
            { c.matBad++; Append("matProps bad value '" + it + "' (want name=r,g,b)"); continue; }
            var ms = new MatSet();
            ms.name = nm; ms.r = r; ms.g = g; ms.b = b; ms.scope = sc;
            c.matSets.Add(ms);
        }
    }

    // "name=value;name=value" -> float property writes (_BrowWidth, _Ligjht_influence, _AlphaCutoff, ...)
    static void ParseMatFloatSets(Cmd c, string spec)
    {
        c.matFloatSets = new List<MatF>();
        if (spec == null) return;
        string[] items = spec.Split(';');
        for (int i = 0; i < items.Length; i++)
        {
            string it = items[i].Trim();
            if (it.Length == 0) continue;
            int sc;
            string body;
            if (!SplitScope(it, out sc, out body))
            {
                c.matFloatBad++;
                Append("matScope unknown tag '" + it.Substring(0, it.IndexOf(':')).Trim() + "' entry skipped ('" + it + "')");
                continue;
            }
            int eq = body.IndexOf('=');
            if (eq <= 0) { c.matFloatBad++; Append("matFloats bad entry '" + it + "' (want name=value)"); continue; }
            string nm = body.Substring(0, eq).Trim();
            float val;
            if (nm.Length == 0
                || !float.TryParse(body.Substring(eq + 1).Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out val))
            { c.matFloatBad++; Append("matFloats bad value '" + it + "' (want name=value)"); continue; }
            var mf = new MatF();
            mf.name = nm; mf.v = val; mf.scope = sc;
            c.matFloatSets.Add(mf);
        }
    }

    // ---- makeup: write only the fields the cmd actually named, then force the game to re-apply ----
    static bool Has3(float? r, float? g, float? b) { return r.HasValue || g.HasValue || b.HasValue; }

    static bool HasMakeupKeys(Cmd c)
    {
        return c.eyebrowId.HasValue || c.eyebrowW.HasValue || c.eyebrowH.HasValue
            || Has3(c.eyebrowR, c.eyebrowG, c.eyebrowB)
            || c.eyelineUpId.HasValue || c.eyelineDownId.HasValue || c.eyelineW.HasValue
            || Has3(c.eyelineR, c.eyelineG, c.eyelineB)
            || Has3(c.eyelineR2, c.eyelineG2, c.eyelineB2)
            || Has3(c.eyelineR3, c.eyelineG3, c.eyelineB3)
            || c.pupilId.HasValue || c.whiteId.HasValue
            || Has3(c.whiteBaseR, c.whiteBaseG, c.whiteBaseB)
            || Has3(c.whiteSubR, c.whiteSubG, c.whiteSubB)
            || c.pupilOverId.HasValue
            || Has3(c.pupilBaseR, c.pupilBaseG, c.pupilBaseB)
            || Has3(c.pupilSubR, c.pupilSubG, c.pupilSubB)
            || Has3(c.eyeColor01R, c.eyeColor01G, c.eyeColor01B)
            || Has3(c.eyeColor02R, c.eyeColor02G, c.eyeColor02B)
            || Has3(c.eyeColor03R, c.eyeColor03G, c.eyeColor03B)
            || Has3(c.pupilColor01R, c.pupilColor01G, c.pupilColor01B)
            || Has3(c.pupilColor02R, c.pupilColor02G, c.pupilColor02B)
            || Has3(c.pupilColor03R, c.pupilColor03G, c.pupilColor03B);
    }

    static Color Merge(Color cur, float? r, float? g, float? b)
    {
        if (r.HasValue) cur.r = r.Value;
        if (g.HasValue) cur.g = g.Value;
        if (b.HasValue) cur.b = b.Value;
        return cur;
    }

    static void ApplyMakeup(HumanCustom hc, Cmd c)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("makeup no Human src=" + c.outName); return; }
            bool hasKeys = HasMakeupKeys(c);
            bool any = c.makeup != 0 && hasKeys;
            bool reload = c.reload == 1;
            // exactly one makeup line per shot, whatever the branch: a silent return made
            // "no keys in this cmd entry" indistinguishable from a parse failure in bridge.log.
            if (any) WriteMakeup(hu, c);
            else if (hasKeys) Append("makeup off src=" + c.outName + " (keys present, makeup=0)");
            else Append("makeup none src=" + c.outName + " (cmd entry has no makeup keys, reload=" + c.reload + ")");
            if (!any && !reload) return;          // cmd carried no makeup keys: exact old behaviour
            ReapplyFace(hu, c, any);
        }
        catch (Exception e) { Append("makeup FAIL " + e.Message); }
    }

    static void WriteMakeup(Human hu, Cmd c)
    {
        var f = hu.fileFace;
        if (f == null) { Append("makeup no fileFace"); return; }
        int n = 0;
        try
        {
            if (c.eyebrowId.HasValue) { f.eyebrowId = c.eyebrowId.Value; n++; }
            if (c.eyebrowW.HasValue) { f.eyebrowWidth = c.eyebrowW.Value; n++; }
            if (c.eyebrowH.HasValue) { f.eyebrowHeight = c.eyebrowH.Value; n++; }
            if (c.eyebrowR.HasValue || c.eyebrowG.HasValue || c.eyebrowB.HasValue)
            {
                Color col = Merge(f.eyebrowColor, c.eyebrowR, c.eyebrowG, c.eyebrowB);
                f.eyebrowColor = col;
                f.eyebrowColor2 = col;            // 单组 RGB 同时覆盖次色，否则残留渐变仍出红
                n++;
            }

            if (c.eyelineUpId.HasValue) { f.eyelineUpId = c.eyelineUpId.Value; n++; }
            if (c.eyelineDownId.HasValue) { f.eyelineDownId = c.eyelineDownId.Value; n++; }
            if (c.eyelineW.HasValue) { f.eyelineUpWeight = c.eyelineW.Value; n++; }
            if (c.eyelineR.HasValue || c.eyelineG.HasValue || c.eyelineB.HasValue)
            { f.eyelineColor = Merge(f.eyelineColor, c.eyelineR, c.eyelineG, c.eyelineB); n++; }
            if (c.eyelineR2.HasValue || c.eyelineG2.HasValue || c.eyelineB2.HasValue)
            { f.eyelineColor2 = Merge(f.eyelineColor2, c.eyelineR2, c.eyelineG2, c.eyelineB2); n++; }
            if (c.eyelineR3.HasValue || c.eyelineG3.HasValue || c.eyelineB3.HasValue)
            { f.eyelineColor3 = Merge(f.eyelineColor3, c.eyelineR3, c.eyelineG3, c.eyelineB3); n++; }

            if (c.whiteId.HasValue) { f.whiteId = c.whiteId.Value; n++; }
            if (Has3(c.whiteBaseR, c.whiteBaseG, c.whiteBaseB))
            { f.whiteBaseColor = Merge(f.whiteBaseColor, c.whiteBaseR, c.whiteBaseG, c.whiteBaseB); n++; }
            if (Has3(c.whiteSubR, c.whiteSubG, c.whiteSubB))
            { f.whiteSubColor = Merge(f.whiteSubColor, c.whiteSubR, c.whiteSubG, c.whiteSubB); n++; }
            WritePupils(f, c, ref n);
        }
        catch (Exception e) { Append("makeup write FAIL " + e.Message); }
        Append("makeup wrote=" + n + " src=" + c.outName);
    }

    // every pupil entry (eye01Color.. / pupil01..03Color live on PupilInfo, NOT on HumanDataFace)
    static void WritePupils(HumanDataFace f, Cmd c, ref int n)
    {
        bool touched = c.pupilId.HasValue || c.pupilOverId.HasValue
            || Has3(c.pupilBaseR, c.pupilBaseG, c.pupilBaseB)
            || Has3(c.pupilSubR, c.pupilSubG, c.pupilSubB)
            || Has3(c.eyeColor01R, c.eyeColor01G, c.eyeColor01B)
            || Has3(c.eyeColor02R, c.eyeColor02G, c.eyeColor02B)
            || Has3(c.eyeColor03R, c.eyeColor03G, c.eyeColor03B)
            || Has3(c.pupilColor01R, c.pupilColor01G, c.pupilColor01B)
            || Has3(c.pupilColor02R, c.pupilColor02G, c.pupilColor02B)
            || Has3(c.pupilColor03R, c.pupilColor03G, c.pupilColor03B);
        if (!touched) return;
        var pu = f.pupil;
        if (pu == null) { Append("makeup pupil null"); return; }
        for (int i = 0; i < pu.Length; i++)
        {
            var pi = pu[i];
            if (pi == null) { Append("makeup pupil[" + i + "] null"); continue; }
            try
            {
                if (c.pupilId.HasValue) { pi.id = c.pupilId.Value; n++; }
                if (c.pupilOverId.HasValue) { pi.overId = c.pupilOverId.Value; n++; }
                if (Has3(c.pupilBaseR, c.pupilBaseG, c.pupilBaseB))
                { pi.baseColor = Merge(pi.baseColor, c.pupilBaseR, c.pupilBaseG, c.pupilBaseB); n++; }
                if (Has3(c.pupilSubR, c.pupilSubG, c.pupilSubB))
                { pi.subColor = Merge(pi.subColor, c.pupilSubR, c.pupilSubG, c.pupilSubB); n++; }
                if (Has3(c.eyeColor01R, c.eyeColor01G, c.eyeColor01B))
                { pi.eye01Color = Merge(pi.eye01Color, c.eyeColor01R, c.eyeColor01G, c.eyeColor01B); n++; }
                if (Has3(c.eyeColor02R, c.eyeColor02G, c.eyeColor02B))
                { pi.eye02Color = Merge(pi.eye02Color, c.eyeColor02R, c.eyeColor02G, c.eyeColor02B); n++; }
                if (Has3(c.eyeColor03R, c.eyeColor03G, c.eyeColor03B))
                { pi.eye03Color = Merge(pi.eye03Color, c.eyeColor03R, c.eyeColor03G, c.eyeColor03B); n++; }
                if (Has3(c.pupilColor01R, c.pupilColor01G, c.pupilColor01B))
                { pi.pupil01Color = Merge(pi.pupil01Color, c.pupilColor01R, c.pupilColor01G, c.pupilColor01B); n++; }
                if (Has3(c.pupilColor02R, c.pupilColor02G, c.pupilColor02B))
                { pi.pupil02Color = Merge(pi.pupil02Color, c.pupilColor02R, c.pupilColor02G, c.pupilColor02B); n++; }
                if (Has3(c.pupilColor03R, c.pupilColor03G, c.pupilColor03B))
                { pi.pupil03Color = Merge(pi.pupil03Color, c.pupilColor03R, c.pupilColor03G, c.pupilColor03B); n++; }
            }
            catch (Exception e) { Append("makeup pupil[" + i + "] FAIL " + e.Message); }
        }
    }

    // Re-apply chain, in the order the API survey proposed; every step logs its own success/failure
    // so a dead step is visible in bridge.log instead of guessing why the face did not move.
    static void ReapplyFace(Human hu, Cmd c, bool any)
    {
        var face = hu.face;
        if (face == null) { Append("reapply no face"); return; }
        try { face.AddUpdateCMFaceFlagsFull(); Append("reapply a AddUpdateCMFaceFlagsFull ok"); }
        catch (Exception e) { Append("reapply a FAIL AddUpdateCMFaceFlagsFull " + e.Message); }
        try { face.OnUpdateShader(); Append("reapply b OnUpdateShader ok"); }
        catch (Exception e) { Append("reapply b FAIL OnUpdateShader " + e.Message); }
        if (any)
        {
            try
            {
                if (c.eyebrowId.HasValue)
                    TexSwap(hu, face.rendEyebrow, ChaListDefine.CategoryNo.mt_eyebrow, c.eyebrowId.Value,
                        ChaListDefine.KeyType.EyebrowTex, ChaShader.Face.Eyebrow.sTextureID, "eyebrow");
                if (c.eyelineUpId.HasValue)
                    TexSwap(hu, face.rendEyelineUp, ChaListDefine.CategoryNo.mt_eyeline_up, c.eyelineUpId.Value,
                        ChaListDefine.KeyType.EyelineUpTex, ChaShader.Face.Eyeline.sUpTextureID, "eyeline_up");
                if (c.eyelineDownId.HasValue)
                    TexSwap(hu, face.rendEyelineDown, ChaListDefine.CategoryNo.mt_eyeline_down, c.eyelineDownId.Value,
                        ChaListDefine.KeyType.EyelineDownTex, ChaShader.Face.Eyeline.sDownTextureID, "eyeline_down");
                if (c.pupilId.HasValue)
                    TexSwapEyes(hu, face, ChaListDefine.CategoryNo.mt_eyepipil, c.pupilId.Value,
                        ChaListDefine.KeyType.EyepipilTex, ChaShader.Face.Eyes.sPipilTextureID, "eye_pupil");
                if (c.whiteId.HasValue)
                    TexSwapEyes(hu, face, ChaListDefine.CategoryNo.mt_eye_white, c.whiteId.Value,
                        ChaListDefine.KeyType.EyeWhiteTex, ChaShader.Face.Eyes.sMaskID, "eye_white");
            }
            catch (Exception e) { Append("reapply c FAIL ChangeTexture " + e.Message); }
        }
        if (c.reload == 1)
        {
            try { hu.ReloadHead(); Append("reapply d ReloadHead ok"); }
            catch (Exception e) { Append("reapply d FAIL ReloadHead " + e.Message); }
        }
    }

    static void TexSwap(Human hu, Renderer rend, ChaListDefine.CategoryNo cat, int id,
                        ChaListDefine.KeyType assetKey, int slot, string tag)
    {
        if (rend == null) { Append("reapply c " + tag + " no renderer"); return; }
        try
        {
            hu.ChangeTexture(rend, cat, id, ChaListDefine.KeyType.MainAB, assetKey, slot, "");
            Append("reapply c " + tag + " id=" + id + " slot=" + slot + " ok");
        }
        catch (Exception e) { Append("reapply c " + tag + " FAIL " + e.Message); }
    }

    static void TexSwapEyes(Human hu, HumanFace face, ChaListDefine.CategoryNo cat, int id,
                            ChaListDefine.KeyType assetKey, int slot, string tag)
    {
        try
        {
            var eye = face.rendEye;
            if (eye == null || eye.Length == 0) { Append("reapply c " + tag + " no rendEye"); return; }
            for (int i = 0; i < eye.Length; i++) TexSwap(hu, eye[i], cat, id, assetKey, slot, tag + "[" + i + "]");
        }
        catch (Exception e) { Append("reapply c " + tag + " FAIL rendEye " + e.Message); }
    }

    // ---- per-shot face diagnostic: settles makeup_api.md §7 #9 (are a mod head's brow/lash
    //      renderers the ones HumanFace drives?) and #10 (do writes survive until capture?) ----
    static void LogFaceDiag(HumanCustom hc)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("diag no Human"); return; }
            var f = hu.fileFace;
            if (f == null) Append("diag fileFace=null");
            else
            {
                string pid = "n/a", plen = "n/a";
                try
                {
                    var pu = f.pupil;
                    if (pu == null) plen = "null";
                    else
                    {
                        plen = pu.Length.ToString();
                        if (pu.Length > 0) pid = pu[0] != null ? pu[0].id.ToString() : "nullElem";
                    }
                }
                catch (Exception e) { pid = "err:" + e.Message; }
                Append("diag fileFace eyebrowId=" + f.eyebrowId + " eyelineUpId=" + f.eyelineUpId
                    + " eyelineDownId=" + f.eyelineDownId + " whiteId=" + f.whiteId
                    + " pupil[0].id=" + pid + " pupilLen=" + plen);
                Append("diag fileFaceWhite base=" + C(f.whiteBaseColor) + " sub=" + C(f.whiteSubColor));
                DiagPupils(f);
            }
            var face = hu.face;
            if (face == null) { Append("diag face=null"); return; }
            DiagRend("rendEyebrow", face.rendEyebrow,
                new[] { ChaShader.Face.Eyebrow.sTextureID }, new[] { "sTextureID" });
            DiagRend("rendEyeline", face.rendEyeline,
                new[] { ChaShader.Face.Eyeline.sUpTextureID, ChaShader.Face.Eyeline.sDownTextureID },
                new[] { "sUpTextureID", "sDownTextureID" });
            DiagRend("rendEyelineUp", face.rendEyelineUp,
                new[] { ChaShader.Face.Eyeline.sUpTextureID }, new[] { "sUpTextureID" });
            DiagRend("rendEyelineDown", face.rendEyelineDown,
                new[] { ChaShader.Face.Eyeline.sDownTextureID }, new[] { "sDownTextureID" });
            DiagRend("rendEyelid", face.rendEyelid,
                new[] { ChaShader.Face.Eyelid.sTextureID }, new[] { "sTextureID" });
            DiagEyes(face);
        }
        catch (Exception e) { Append("diag FAIL " + e.Message); }
    }

    // HumanFace has no rendEyeWhite member (interop: rendFace/rendEye[]/rendEyeline(Up/Down)/rendEyelid/
    // rendEyebrow/...): the eye-white sheet lives on the rendEye array, so it is reported there.
    static string C(Color c)
    {
        return "(" + c.r.ToString("0.###", CultureInfo.InvariantCulture) + ","
                   + c.g.ToString("0.###", CultureInfo.InvariantCulture) + ","
                   + c.b.ToString("0.###", CultureInfo.InvariantCulture) + ","
                   + c.a.ToString("0.###", CultureInfo.InvariantCulture) + ")";
    }

    // pupil[0] colours: base/sub plus the eye01..03 and pupil01..03 ramps (all on PupilInfo)
    static void DiagPupils(HumanDataFace f)
    {
        try
        {
            var pu = f.pupil;
            if (pu == null || pu.Length == 0) { Append("diag pupil[0]=none"); return; }
            var pi = pu[0];
            if (pi == null) { Append("diag pupil[0]=null"); return; }
            Append("diag pupil[0] id=" + pi.id + " overId=" + pi.overId
                + " base=" + C(pi.baseColor) + " sub=" + C(pi.subColor));
            Append("diag pupil[0].eye grad=" + C(pi.eyeGradColor)
                + " 01=" + C(pi.eye01Color) + " 02=" + C(pi.eye02Color) + " 03=" + C(pi.eye03Color));
            Append("diag pupil[0].pip 01=" + C(pi.pupil01Color)
                + " 02=" + C(pi.pupil02Color) + " 03=" + C(pi.pupil03Color));
        }
        catch (Exception e) { Append("diag pupil[0] colors FAIL " + e.Message); }
    }

    static void DiagEyes(HumanFace face)
    {
        try
        {
            var eye = face.rendEye;
            if (eye == null || eye.Length == 0) { Append("diag rendEye=null"); return; }
            for (int i = 0; i < eye.Length; i++)
                DiagRend("rendEye[" + i + "]", eye[i],
                    new[] { ChaShader.Face.Eyes.sMaskID, ChaShader.Face.Eyes.sPipilTextureID, ChaShader.Face.Eyes.sGradeTextureID },
                    new[] { "sMaskID", "sPipilTextureID", "sGradeTextureID" });
        }
        catch (Exception e) { Append("diag rendEye FAIL " + e.Message); }
    }

    static void DiagRend(string tag, Renderer r, int[] slots, string[] slotNames)
    {
        if (r == null) { Append("diag " + tag + "=null"); return; }
        string go = "?", en = "?", mat = "null", tex = "";
        try { go = r.gameObject != null ? r.gameObject.name : "null"; } catch { }
        try { en = r.enabled.ToString(); } catch { }
        Material m = null;
        try { m = r.sharedMaterial; } catch { }
        try { if (m != null) mat = m.name; } catch { }
        for (int i = 0; i < slots.Length; i++)
        {
            string v;
            try
            {
                if (m == null) v = "no_mat";
                else if (!m.HasProperty(slots[i])) v = "no_prop";
                else { var t = m.GetTexture(slots[i]); v = t != null ? t.name : "null"; }
            }
            catch { v = "err"; }
            tex += " " + slotNames[i] + "=" + v;
        }
        Append("diag " + tag + " go=" + go + " enabled=" + en + " mat=" + mat + tex);
    }

    // ---- material-side tint: the game drives the tint through the 5 face renderer materials, so the
    //      card data cannot beat it. Dump every colour-ish property, overwrite with white, optionally
    //      paint _Color, then dump again right before the shot to prove the change survived. ----
    static readonly string[] MatProps =
    {
        // requested by the round-67 analysis
        "_Color", "_Color0", "_Main_color",
        "_Main_color_01", "_Main_color_02", "_Main_color_03", "_Main_color_04",
        "_Eyelash_color01", "_Eyelash_color02", "_Eyelash_color03",
        "_Eyelash_color1", "_Eyelash_color2", "_Eyelash_color3",
        "_Eyebrow_color01", "_Eyebrow_color02", "_Eyebrow_color03",
        "_eyebrow_color01", "_eyebrow_color02", "_eyebrow_color03",
        "_line_color", "_Line_color", "_Line_color1",
        "_ShadowColor", "_EmissionColor",
        // verified to exist on cm_m_mayuge/eyelash_up/eyelid/hitomi_*_hanabi and cf_m_*_acs
        // (offline UnityPy dump of hanabi_head01.unity3d, out\scratch\probe_face_mat_props.py)
        "_BaseColor", "_Color1", "_Color5", "_Color6", "_Color7",
        "_Emission_color", "_Extend_shadow_color",
        "_Eyelash_color", "_Eyelash_color012", "_Eyelash_color4",
        "_Shadow_color", "_Shadow_color_all", "_All_shadow_color", "_shadow_color_all",
        "_Rim_color", "_Paint_color_1", "_Paint_color_2", "_Paint_color_3",
        "_Eye_color_01", "_Eye_color_02", "_Eye_color_03",
        "_eye_color_01", "_eye_color_02", "_eye_color_03",
        "_Eye_white_color", "_Eye_white_color_01", "_Eye_white_color_02",
        "_Eye_white_shadow_color", "_eye_white", "_eye_white_shadow",
        "_Piple_color_01", "_Piple_color_02", "_Piple_color_03",
        "_piple_color_01", "_piple_color_02", "_piple_color_03",
        "_Grade_color", "_grade_color_01",
        "_Highlight_color_01", "_Highlight_color_02", "_Highlight_color_03",
        "_highlight_color_01", "_highlight_color_02", "_highlight_color_03",
        // cm_m_face_hanabi: the makeup/skin colours the game tints per card (blush/nose/lip live here)
        "_Cheek_color", "_Cheek_highlight_color",
        "_Lip_color", "_Lip_highlight_color", "_Lip_line_color",
        "_Nose_color", "_Nose_line_color", "_Eyelid_color", "_Hokuro_color",
        "_Highlight_color",
        "_Skincolor", "_Skincolor_01", "_Skincolor_02", "_Skincolor_03", "_Skinshadow_color",
        "_mat_skin_color_01", "_mat_skin_color_02", "_mat_skin_color_03", "_mat_skin_color_04",
        "_Nip_color", "_Nip_color_01", "_Nip_color_02", "_Nip_color_03", "_Nip_color_04",
        "_Detail_color_01", "_Detail_color_02", "_Detail_color_03",
        "_R", "_G", "_B", "_MainColor", "_Main_colordebug", "_Main_colortest",
        "_Rim_main_color", "_Rim_shadow_color", "_Gloss_color", "_SpecColor", "_spcolor",
        "_hohoakacolor"
    };

    // colour-slot properties that hold vectors/positions, never tints: whitening these would move
    // the eye/highlight/paint anchors to (1,1,1,1), so they are excluded from the whiten set.
    static bool SkipProp(string n)
    {
        if (n.IndexOf("position", StringComparison.OrdinalIgnoreCase) >= 0) return true;
        if (n.IndexOf("postion", StringComparison.OrdinalIgnoreCase) >= 0) return true;
        if (n.IndexOf("rotation", StringComparison.OrdinalIgnoreCase) >= 0) return true;
        if (n.IndexOf("vector", StringComparison.OrdinalIgnoreCase) >= 0) return true;
        if (n.IndexOf("tiling", StringComparison.OrdinalIgnoreCase) >= 0) return true;
        if (n.IndexOf("uv", StringComparison.OrdinalIgnoreCase) >= 0) return true;
        return false;
    }

    static bool KnownProp(string n)
    {
        for (int i = 0; i < MatProps.Length; i++) if (MatProps[i] == n) return true;
        return false;
    }

    // ---- explicit per-property ink (matProps): the game's makeup textures are channel masks, so the
    //      shader consumes named colour properties, not one composite ink. Runs after ApplyMatTint so
    //      an explicit property always wins over the whiten/paint pass. ----
    static void ApplyMatProps(HumanCustom hc, Cmd c)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("matProps no Human src=" + c.outName); return; }
            var face = hu.face;
            if (face == null) { Append("matProps no face src=" + c.outName); return; }
            if (c.matSets == null || c.matSets.Count == 0)
            { Append("matProps none src=" + c.outName + " (no matProps key)"); return; }
            Append("matProps start src=" + c.outName + " entries=" + c.matSets.Count + " bad=" + c.matBad);
            int applied = 0, absent = 0;
            MatWalk(face, "props", delegate (Renderer r, string tag) { PropSet(r, tag, c, ref applied, ref absent); });
            Append("matProps applied=" + applied + " absent=" + absent + " src=" + c.outName);
        }
        catch (Exception e) { Append("matProps FAIL " + e.Message); }
    }

    static void PropSet(Renderer r, string tag, Cmd c, ref int applied, ref int absent)
    {
        Material m = MatOf(r, tag, "props");
        if (m == null) { absent += PropsInScope(c, TagBit(tag)); return; }
        string mn = "?";
        try { mn = m.name; } catch { }
        for (int i = 0; i < c.matSets.Count; i++)
        {
            var ms = c.matSets[i];
            if (ms.scope != 0 && (ms.scope & TagBit(tag)) == 0) continue;
            try
            {
                if (!m.HasProperty(ms.name))
                {
                    Append("matprop " + tag + " " + ms.name + " ABSENT mat=" + mn);
                    absent++;
                    continue;
                }
                Color old = m.GetColor(ms.name);
                Color nw = Merge(old, ms.r, ms.g, ms.b);   // alpha kept from the current value
                m.SetColor(ms.name, nw);
                Append("matprop " + tag + " " + ms.name + " old=" + C(old) + " -> " + C(nw) + " APPLIED mat=" + mn);
                applied++;
            }
            catch (Exception e) { Append("matprop " + tag + " " + ms.name + " FAIL " + e.Message); absent++; }
        }
    }

    // pre-shot readback of the same properties: proves the values survived the settle
    static void LogMatPropsShot(HumanFace face, Cmd c)
    {
        if (c == null || c.matSets == null || c.matSets.Count == 0) return;
        MatWalk(face, "shot", delegate (Renderer r, string tag) { PropShotOne(r, tag, c); });
    }

    static void PropShotOne(Renderer r, string tag, Cmd c)
    {
        Material m = MatOf(r, tag, "shot");
        if (m == null) return;
        string mn = "?";
        try { mn = m.name; } catch { }
        string s = "";
        for (int i = 0; i < c.matSets.Count; i++)
        {
            var ms = c.matSets[i];
            string v;
            try { v = m.HasProperty(ms.name) ? C(m.GetColor(ms.name)) : "ABSENT"; }
            catch { v = "err"; }
            s += ms.name + "=" + v + " ";
        }
        Append("matpropshot " + tag + " mat=" + mn + " " + s.Trim());
    }

    // ---- rendFace makeup injection: the face material ships cf_black_* placeholders and the game
    //      rebinds the card's cheek/nose/lip/lipline/eyeshadow textures at runtime. faceTexBlack
    //      puts the black placeholder back, after every other material pass. ----
    static bool IsFaceMakeupSlot(string slot)
    {
        if (string.IsNullOrEmpty(slot)) return false;
        return slot.IndexOf("cheek", StringComparison.OrdinalIgnoreCase) >= 0
            || slot.IndexOf("lip", StringComparison.OrdinalIgnoreCase) >= 0
            || slot.IndexOf("nose", StringComparison.OrdinalIgnoreCase) >= 0
            || slot.IndexOf("mnpk", StringComparison.OrdinalIgnoreCase) >= 0
            || slot.IndexOf("eyeshadow", StringComparison.OrdinalIgnoreCase) >= 0
            || slot.IndexOf("expression", StringComparison.OrdinalIgnoreCase) >= 0
            || slot.IndexOf("makeup", StringComparison.OrdinalIgnoreCase) >= 0;
    }

    static bool IsMakeupTexName(string tn)
    {
        if (string.IsNullOrEmpty(tn) || tn == "null") return false;
        return tn.StartsWith("cf_cheek", StringComparison.OrdinalIgnoreCase)
            || tn.StartsWith("cf_lip", StringComparison.OrdinalIgnoreCase)
            || tn.StartsWith("cf_mnpk", StringComparison.OrdinalIgnoreCase)
            || tn.StartsWith("cf_eyeshadow", StringComparison.OrdinalIgnoreCase)
            || tn.StartsWith("cf_black", StringComparison.OrdinalIgnoreCase);
    }

    static Texture2D blackTex;

    static Texture BlackTex()
    {
        try
        {
            if (blackTex == null)
            {
                blackTex = new Texture2D(1, 1, TextureFormat.RGBA32, false);
                blackTex.SetPixel(0, 0, new Color(0f, 0f, 0f, 0f));
                blackTex.Apply();
                blackTex.name = "bhv_black_fallback";
            }
            return blackTex;
        }
        catch (Exception e) { Append("faceTexBlack make black FAIL " + e.Message); return null; }
    }

    // the bundle's own placeholder, if any material still holds it
    static Texture FindBlackTexture(HumanFace face)
    {
        Texture found = null;
        MatWalk(face, "black", delegate (Renderer r, string tag)
        {
            if (found != null) return;
            Material m = null;
            try { m = r != null ? r.sharedMaterial : null; } catch { }
            if (m == null) return;
            try
            {
                var names = m.GetTexturePropertyNames();
                if (names == null) return;
                for (int i = 0; i < names.Length; i++)
                {
                    Texture t = null;
                    try { t = m.GetTexture(names[i]); } catch { continue; }
                    if (t == null) continue;
                    string tn = "";
                    try { tn = t.name; } catch { }
                    if (tn.StartsWith("cf_black", StringComparison.OrdinalIgnoreCase))
                    {
                        Append("faceTexBlack source " + tag + " slot=" + names[i] + " tex=" + tn);
                        found = t;
                        return;
                    }
                }
            }
            catch { }
        });
        return found;
    }

    static void ApplyFaceTexBlack(HumanCustom hc, Cmd c)
    {
        try
        {
            if (c.faceTexBlack != 1) { Append("faceTexBlack off src=" + c.outName); return; }
            var hu = hc.Human;
            if (hu == null) { Append("faceTexBlack no Human src=" + c.outName); return; }
            var face = hu.face;
            if (face == null) { Append("faceTexBlack no face src=" + c.outName); return; }
            if (c.faceBlackMask != 0 && (c.faceBlackMask & BitFace) == 0)
            { Append("faceTexBlack scope=" + MaskText(c.faceBlackMask) + " excludes rendFace -> nothing to do src=" + c.outName); return; }
            var m = MatOf(face.rendFace, "rendFace", "black");
            if (m == null) { Append("faceTexBlack no material src=" + c.outName); return; }
            Texture black = FindBlackTexture(face);
            if (black == null) black = BlackTex();
            if (black == null) { Append("faceTexBlack no black texture src=" + c.outName); return; }
            string bn = "?";
            try { bn = black.name; } catch { }
            var names = m.GetTexturePropertyNames();
            if (names == null) { Append("faceTexBlack no texture slots"); return; }
            string mn = "?";
            try { mn = m.name; } catch { }
            Append("faceTexBlack start src=" + c.outName + " mat=" + mn + " black=" + bn + " slots=" + names.Length);
            int n = 0;
            for (int i = 0; i < names.Length; i++)
            {
                string slot = names[i];
                if (string.IsNullOrEmpty(slot)) continue;
                Texture t = null;
                try { t = m.GetTexture(slot); } catch { }
                string old = "err";
                try { old = t != null ? t.name : "null"; } catch { }
                if (!IsFaceMakeupSlot(slot) && !IsMakeupTexName(old)) continue;
                try
                {
                    m.SetTexture(slot, black);
                    Append("faceTexBlack " + mn + " " + slot + " " + old + " -> " + bn);
                    n++;
                }
                catch (Exception e) { Append("faceTexBlack " + slot + " FAIL " + e.Message); }
            }
            Append("faceTexBlack done rebound=" + n + "/" + names.Length + " src=" + c.outName);
        }
        catch (Exception e) { Append("faceTexBlack FAIL " + e.Message); }
    }

    // every texture slot of rendFace with its bound texture: the injected makeup shows up here
    static void LogFaceTex(HumanFace face, string phase)
    {
        try
        {
            var m = MatOf(face.rendFace, "rendFace", phase);
            if (m == null) return;
            string mn = "?";
            try { mn = m.name; } catch { }
            var names = m.GetTexturePropertyNames();
            if (names == null) { Append("facetex " + phase + " rendFace no slots"); return; }
            int mk = 0;
            for (int i = 0; i < names.Length; i++)
            {
                string slot = names[i];
                string v = "err";
                try { var t = m.GetTexture(slot); v = t != null ? t.name : "null"; } catch { }
                bool isMk = IsFaceMakeupSlot(slot) || IsMakeupTexName(v);
                if (isMk) mk++;
                Append("facetex " + phase + " " + slot + " = " + v + (isMk ? " <makeup>" : ""));
            }
            Append("facetex " + phase + " rendFace mat=" + mn + " slots=" + names.Length + " makeup=" + mk);
        }
        catch (Exception e) { Append("facetex " + phase + " FAIL " + e.Message); }
    }

    // ---- rebake: the visible makeup is baked into a runtime-generated head texture, so the data writes
    //      above only take effect once the bake re-runs. Real members (Assembly-CSharp interop):
    //      HumanFace.CreateFaceTextureMaterial(), HumanFace.CreateFaceTexture() -> bool,
    //      HumanFace.Update(), Human.ReloadSkin(). There is NO Human.Reload(ReloadFlags) overload —
    //      the only ReloadFlags consumer is Human.ReloadCoordinate(ReloadFlags), which reloads
    //      coordinates (clothes/accessories), so it is deliberately not used here. ----
    static void RebuildFace(HumanCustom hc, Cmd c)
    {
        try
        {
            if (c.rebake != 1) { Append("rebake off src=" + c.outName); return; }
            var hu = hc.Human;
            if (hu == null) { Append("rebake no Human src=" + c.outName); return; }
            var face = hu.face;
            if (face == null) { Append("rebake no face src=" + c.outName); return; }
            Append("rebake start src=" + c.outName);
            string sigBefore = SkinSig(face);
            // the bake reads these layers; mark every FaceTexKind dirty so nothing is skipped
            int marked = 0;
            for (int k = 0; k <= 7; k++)
            {
                try { face.AddUpdateCMFaceTexFlags((HumanFace.FaceTexKind)k); marked++; }
                catch (Exception e) { Append("rebake a0 FAIL kind=" + k + " " + e.Message); }
            }
            Append("rebake a0 mark FaceTexKind dirty=" + marked + "/8 (inpBase..inpEyeShadow)");
            try { face.CreateFaceTextureMaterial(); Append("rebake a CreateFaceTextureMaterial ok"); }
            catch (Exception e) { Append("rebake a FAIL CreateFaceTextureMaterial " + e.Message); }
            try { bool ok = face.CreateFaceTexture(); Append("rebake b CreateFaceTexture ok ret=" + ok); }
            catch (Exception e) { Append("rebake b FAIL CreateFaceTexture " + e.Message); }
            try { face.Update(); Append("rebake c HumanFace.Update ok"); }
            catch (Exception e) { Append("rebake c FAIL HumanFace.Update " + e.Message); }
            try { hu.ReloadSkin(); Append("rebake d ReloadSkin ok"); }
            catch (Exception e) { Append("rebake d FAIL ReloadSkin " + e.Message); }
            Append("rebake done src=" + c.outName);
            string sigAfter = SkinSig(face);
            Append("rebakeAfterWrites order=" + (c.reloadFirst == 1 ? "reloadFirst,rebake" : "rebake")
                + " skinBefore=" + sigBefore + " skinAfter=" + sigAfter
                + " changed=" + (sigBefore == sigAfter ? "0" : "1") + " src=" + c.outName);
        }
        catch (Exception e) { Append("rebake FAIL " + e.Message); }
    }

    static string F3(double v) { return v.ToString("0.000", CultureInfo.InvariantCulture); }

    // ---- bake evidence: name/size/format/instanceID plus a sampled mean + checksum, so two shots
    //      can be compared to prove the texture was regenerated rather than reused ----
    static void LogBakeTex(HumanCustom hc)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("bake no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("bake no face"); return; }
            BakeSlot(face.rendFace, "rendFace", "_Create_jm_main_skin_head");
            BakeAllSlots(face.rendEyebrow, "rendEyebrow");
            BakeAllSlots(face.rendEyelineUp, "rendEyelineUp");
            BakeAllSlots(face.rendEyelineDown, "rendEyelineDown");
        }
        catch (Exception e) { Append("bake FAIL " + e.Message); }
    }

    static void BakeSlot(Renderer r, string tag, string slot)
    {
        Material m = MatOf(r, tag, "bake");
        if (m == null) return;
        Texture t = null;
        try { t = m.HasProperty(slot) ? m.GetTexture(slot) : null; } catch { }
        TexSummary(t, tag, slot);
    }

    // write the composed face skin RenderTexture to a png: this is the only authoritative view of what
    // the face albedo actually contains (the item's cf_face_00_t is not bound to any live slot)
    static void SaveSkinRt(HumanCustom hc, string fname)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null || hu.face == null) { Append("skinsave no face"); return; }
            Material m = FaceMat0(hu.face);
            if (m == null) { Append("skinsave no rendFace material[0]"); return; }
            Texture tex = null;
            try { tex = m.GetTexture("_Create_jm_main_skin_head"); } catch { }
            if (tex == null) { Append("skinsave no texture"); return; }
            RenderTexture rt = null;
            try { rt = tex.TryCast<RenderTexture>(); } catch { }
            if (rt == null) { Append("skinsave not a RenderTexture: " + TexTypeName(tex)); return; }
            string err, how;
            Texture2D cpu = RtRead(rt, out err, out how);
            if (cpu == null) { Append("skinsave read FAIL " + err); return; }
            byte[] png = cpu.EncodeToPNG();
            File.WriteAllBytes(Path.Combine(OutDir, fname), png);
            Append("skinsave wrote " + fname + " " + cpu.width + "x" + cpu.height + " " + png.Length + "B how=" + how);
        }
        catch (Exception e) { Append("skinsave FAIL " + e.Message); }
    }

    static void BakeAllSlots(Renderer r, string tag)
    {
        Material m = MatOf(r, tag, "bake");
        if (m == null) return;
        var names = m.GetTexturePropertyNames();
        if (names == null) return;
        for (int i = 0; i < names.Length; i++)
        {
            string slot = names[i];
            if (string.IsNullOrEmpty(slot)) continue;
            Texture t = null;
            try { t = m.GetTexture(slot); } catch { }
            if (t == null) continue;
            TexSummary(t, tag, slot);
        }
    }

    static void TexSummary(Texture t, string tag, string slot)
    {
        TexSummary(t, tag, slot, "baketex");
    }

    // sampler shared by every texture summary so "did the pixels change" is measured the same way
    class TexStat
    {
        public string name = "";
        public string disp = "<empty>";
        public int w, h, id, samples, opaque;
        public bool readable, ok;
        public string fmt = "?", note;
        public double mr, mg, mb, ma, sum;
    }

    static TexStat TexSample(Texture t)
    {
        var st = new TexStat();
        if (t == null) { st.note = "null"; return st; }
        string nm = "";
        try { nm = t.name; } catch { }
        st.name = nm == null ? "" : nm;
        st.disp = st.name.Length == 0 ? "<empty>" : st.name;
        try { st.w = t.width; st.h = t.height; } catch { }
        try { st.readable = t.isReadable; } catch { }
        try { st.id = t.GetInstanceID(); } catch { }
        Texture2D t2 = null;
        try { t2 = t.TryCast<Texture2D>(); } catch { }
        if (t2 != null) { try { st.fmt = t2.format.ToString(); } catch { } }
        if (t2 == null)
        {
            // a RenderTexture is bound here by the game; sample it through a CPU readback instead of
            // reinterpreting its pointer as a Texture2D, which fabricates Alpha8 white pixels
            RenderTexture rt = null;
            try { rt = t.TryCast<RenderTexture>(); } catch { }
            if (rt != null)
            {
                string rerr;
                t2 = RtRead(rt, out rerr);
                if (t2 == null) { st.note = "rtReadbackFAIL: " + rerr; return st; }
                string rfmt = "?";
                try { rfmt = rt.format.ToString(); } catch { }
                st.fmt = "RT:" + rfmt;
                try { st.w = t2.width; st.h = t2.height; } catch { }
            }
            else { st.note = "notTexture2D(" + TexTypeName(t) + ")"; return st; }
        }
        if (st.w < 1 || st.h < 1) { st.note = "zeroSize"; return st; }
        int gw = st.w < 32 ? st.w : 32;
        int gh = st.h < 32 ? st.h : 32;
        double sr = 0, sg = 0, sb = 0, sa = 0, sum = 0;
        int opaque = 0, n = 0;
        string err = null;
        for (int y = 0; y < gh && err == null; y++)
        {
            int py = (int)((long)y * st.h / gh);
            for (int x = 0; x < gw; x++)
            {
                int px = (int)((long)x * st.w / gw);
                Color col;
                try { col = t2.GetPixel(px, py); }
                catch (Exception e) { err = e.Message; break; }
                sr += col.r; sg += col.g; sb += col.b; sa += col.a;
                if (col.a >= 0.5f) opaque++;
                sum += (int)(col.r * 255) * 31 + (int)(col.g * 255) * 17 + (int)(col.b * 255) * 7;
                n++;
            }
        }
        if (err != null) { st.note = "unreadable GetPixel: " + err; return st; }
        if (n == 0) { st.note = "noSamples"; return st; }
        st.ok = true;
        st.samples = n;
        st.opaque = opaque;
        st.mr = sr / n; st.mg = sg / n; st.mb = sb / n; st.ma = sa / n;
        st.sum = sum;
        return st;
    }

    // compact "did it change" signature for the skin slot, used to prove a rebuild in one shot
    static string SkinSig(HumanFace face)
    {
        var st = TexSample(SkinTex(face));
        if (st == null || st.note != null) return "none(" + (st == null ? "null" : st.note) + ")";
        return "id=" + st.id + ",sum=" + st.sum.ToString("0", CultureInfo.InvariantCulture)
            + ",mean=(" + F3(st.mr) + "," + F3(st.mg) + "," + F3(st.mb) + ")";
    }

    static void TexSummary(Texture t, string tag, string slot, string prefix)
    {
        var st = TexSample(t);
        if (st == null || st.note == "null") { Append(prefix + " " + tag + " " + slot + " = null"); return; }
        string head = prefix + " " + tag + " " + slot + " name=" + st.disp + " size=" + st.w + "x" + st.h
            + " fmt=" + st.fmt + " id=" + st.id + " readable=" + (st.readable ? "yes" : "no");
        if (!st.ok) { Append(head + " pixel=" + st.note); return; }
        Append(head + " samples=" + st.samples
            + " mean=(" + F3(st.mr) + "," + F3(st.mg) + "," + F3(st.mb) + "," + F3(st.ma) + ")"
            + " opaque=" + F3((double)st.opaque / st.samples)
            + " sum=" + st.sum.ToString("0", CultureInfo.InvariantCulture));
    }
    // ---- runtime ink textures: the brow/lash renderers draw cf_eyebrow_00 / cf_eyelash_* channel
    //      masks whose art the bundle never ships, so the only lever is to bind our own texture.
    //      RGB comes from the ink keys; ALPHA must be copied from the original mask, because a solid
    //      rectangle would paint a block across the whole brow/lash area. Copied alpha needs a
    //      readable source: when the original is not readable the original stays bound and the ink
    //      colour properties are set instead. inkTexBlack rebinds a solid opaque black as a flood test.
    static readonly string[] BrowInkProps = { "_eyebrow_color01", "_eyebrow_color02", "_eyebrow_color03",
                                              "_Eyebrow_color01", "_Eyebrow_color02", "_Eyebrow_color03",
                                              "_Line_color", "_line_color" };

    static readonly string[] LashInkProps = { "_Eyelash_color01", "_Eyelash_color02", "_Eyelash_color03",
                                              "_Eyelash_color012", "_Eyelash_color4",
                                              "_Main_color", "_Paint_color_1", "_Paint_color_2", "_Paint_color_3",
                                              "_Line_color", "_line_color" };

    static Texture2D blackOpaque;

    static readonly List<Texture2D> inkMade = new List<Texture2D>();

    // a 2048x2048 RGBA32 copy is 16 MB, so the previous shot's copies are released before the next
    static void InkTrash()
    {
        for (int i = 0; i < inkMade.Count; i++)
        {
            try { UnityEngine.Object.Destroy(inkMade[i]); } catch { }
        }
        inkMade.Clear();
    }

    static Texture2D BlackOpaqueTex()
    {
        try
        {
            if (blackOpaque == null)
            {
                blackOpaque = new Texture2D(4, 4, TextureFormat.RGBA32, false);
                var px = blackOpaque.GetPixels32();
                for (int i = 0; i < px.Length; i++) px[i] = new Color32(0, 0, 0, 255);
                blackOpaque.SetPixels32(px);
                blackOpaque.Apply();
                blackOpaque.name = "bhv_black_opaque";
            }
            return blackOpaque;
        }
        catch (Exception e) { Append("inkTex make black FAIL " + e.Message); return null; }
    }

    static string TexName(Texture t)
    {
        if (t == null) return "null";
        string n = "";
        try { n = t.name; } catch { }
        if (n == null) n = "";
        return n.Length == 0 ? "<empty>" : n;
    }

    static byte ToB(float v)
    {
        int i = (int)(v * 255f + 0.5f);
        if (i < 0) i = 0;
        if (i > 255) i = 255;
        return (byte)i;
    }

    static bool IsInkSlot(string slot)
    {
        if (string.IsNullOrEmpty(slot)) return false;
        string s = slot.ToLowerInvariant();
        if (s.StartsWith("unity_")) return false;
        if (s.Contains("texcoord")) return false;
        if (s.Contains("lightmap")) return false;
        if (s.Contains("shadowmask")) return false;
        return s.Contains("texture") || s.Contains("_tex");
    }

    // RGBA32 copy: ink RGB + the source's own alpha. Null when the source cannot be read.
    static Texture2D InkCopy(Texture2D src, float ir, float ig, float ib, string role)
    {
        try
        {
            int w = src.width;
            int h = src.height;
            if (w < 1 || h < 1) { Append("inkcopy " + role + " zero size"); return null; }
            long cnt = (long)w * h;
            if (cnt > 4194304L) { Append("inkcopy " + role + " too big " + w + "x" + h + " -> skip"); return null; }
            var px = src.GetPixels32();
            if (px == null) { Append("inkcopy " + role + " GetPixels32 null"); return null; }
            if (px.Length != cnt) { Append("inkcopy " + role + " count " + px.Length + " != " + cnt); return null; }
            byte br = ToB(ir), bg = ToB(ig), bb = ToB(ib);
            for (int i = 0; i < px.Length; i++) px[i] = new Color32(br, bg, bb, px[i].a);
            var tex = new Texture2D(w, h, TextureFormat.RGBA32, false);
            tex.SetPixels32(px);
            tex.Apply();
            tex.name = "bhv_ink_" + role;
            inkMade.Add(tex);
            return tex;
        }
        catch (Exception e) { Append("inkcopy " + role + " unreadable: " + e.Message); return null; }
    }

    static void SetInkProps(Material m, string tag, string[] props, float ir, float ig, float ib, ref int set, ref int miss)
    {
        for (int i = 0; i < props.Length; i++)
        {
            string p = props[i];
            try
            {
                if (!m.HasProperty(p)) { miss++; continue; }
                Color old = m.GetColor(p);
                Color nw = Merge(old, ir, ig, ib);
                m.SetColor(p, nw);
                Append("inkprop " + tag + " " + p + " old=" + C(old) + " -> " + C(nw));
                set++;
            }
            catch (Exception e) { Append("inkprop " + tag + " " + p + " FAIL " + e.Message); miss++; }
        }
    }

    static void ApplyInkTex(HumanCustom hc, Cmd c)
    {
        try
        {
            bool wantInk = c.inkTex == 1;
            bool wantBlack = c.inkTexBlack == 1;
            if (!wantInk && !wantBlack) { Append("inkTex off src=" + c.outName); return; }
            int released = inkMade.Count;
            InkTrash();
            Append("inkTex trash released=" + released);
            var hu = hc.Human;
            if (hu == null) { Append("inkTex no Human src=" + c.outName); return; }
            var face = hu.face;
            if (face == null) { Append("inkTex no face src=" + c.outName); return; }
            float br = (c.inkR ?? 75f) / 255f;
            float bg = (c.inkG ?? 60f) / 255f;
            float bb = (c.inkB ?? 60f) / 255f;
            float lr = (c.lashInkR ?? 40f) / 255f;
            float lg = (c.lashInkG ?? 11f) / 255f;
            float lb = (c.lashInkB ?? 21f) / 255f;
            Append("inkTex start src=" + c.outName
                + " browInk=(" + F3(br) + "," + F3(bg) + "," + F3(bb) + ") rgb8=(" + ToB(br) + "," + ToB(bg) + "," + ToB(bb) + ")"
                + " lashInk=(" + F3(lr) + "," + F3(lg) + "," + F3(lb) + ") rgb8=(" + ToB(lr) + "," + ToB(lg) + "," + ToB(lb) + ")"
                + " inkTex=" + (wantInk ? 1 : 0) + " inkTexBlack=" + (wantBlack ? 1 : 0));
            Texture black = null;
            if (wantBlack)
            {
                black = FindBlackTexture(face);
                string src = black == null ? "made" : "bundle";
                if (black == null) black = BlackOpaqueTex();
                Append("inkTex black source=" + src + " tex=" + TexName(black));
            }
            InkOne(face.rendEyebrow, "rendEyebrow", "brow", br, bg, bb, wantInk, black, BrowInkProps);
            InkOne(face.rendEyelineUp, "rendEyelineUp", "lash", lr, lg, lb, wantInk, black, LashInkProps);
            InkOne(face.rendEyelineDown, "rendEyelineDown", "lash", lr, lg, lb, wantInk, black, LashInkProps);
            Append("inkTex done src=" + c.outName);
        }
        catch (Exception e) { Append("inkTex FAIL " + e.Message); }
    }

    static void InkOne(Renderer r, string tag, string role, float ir, float ig, float ib, bool wantInk, Texture black, string[] props)
    {
        Material m = MatOf(r, tag, "ink");
        if (m == null) return;
        string mn = "?";
        try { mn = m.name; } catch { }
        Append("inktex " + tag + " mat=" + mn + " role=" + role);
        var names = m.GetTexturePropertyNames();
        if (wantInk && names != null)
        {
            int slots = 0, sub = 0, keep = 0;
            for (int i = 0; i < names.Length; i++)
            {
                string slot = names[i];
                if (!IsInkSlot(slot)) continue;
                Texture t = null;
                try { t = m.GetTexture(slot); } catch { }
                if (t == null) continue;
                slots++;
                string old = TexName(t);
                Texture2D t2 = null;
                try { t2 = t.TryCast<Texture2D>(); } catch { }
                if (t2 == null) { Append("inktex " + tag + " " + slot + " old=" + old + " notTexture2D (" + TexTypeName(t) + ") -> keep bound"); keep++; continue; }
                Texture2D made = InkCopy(t2, ir, ig, ib, role);
                if (made != null)
                {
                    try
                    {
                        m.SetTexture(slot, made);
                        int mid = 0;
                        try { mid = made.GetInstanceID(); } catch { }
                        Append("inktex " + tag + " " + slot + " old=" + old + " alpha=read size=" + made.width + "x" + made.height
                            + " -> name=" + TexName(made) + " id=" + mid + " slot=" + slot + " APPLIED");
                        sub++;
                    }
                    catch (Exception e) { Append("inktex " + tag + " " + slot + " SetTexture FAIL " + e.Message); keep++; }
                }
                else
                {
                    int set = 0, miss = 0;
                    SetInkProps(m, tag, props, ir, ig, ib, ref set, ref miss);
                    Append("inktex " + tag + " " + slot + " old=" + old + " alpha=unreadable -> keep bound, setProps=" + set + "/" + props.Length);
                    keep++;
                }
            }
            Append("inktex " + tag + " slots=" + slots + " substituted=" + sub + " kept=" + keep);
        }
        if (black != null && names != null)
        {
            int nb = 0;
            for (int i = 0; i < names.Length; i++)
            {
                string slot = names[i];
                if (!IsInkSlot(slot)) continue;
                Texture t = null;
                try { t = m.GetTexture(slot); } catch { }
                if (t == null) continue;
                string old = TexName(t);
                try
                {
                    m.SetTexture(slot, black);
                    Append("inktexblack " + tag + " " + slot + " " + old + " -> " + TexName(black));
                    nb++;
                }
                catch (Exception e) { Append("inktexblack " + tag + " " + slot + " FAIL " + e.Message); }
            }
            Append("inktexblack " + tag + " rebound=" + nb);
        }
    }

    // ---- MaterialPropertyBlock: a per-renderer block overrides the material at draw time and would
    //      explain why every material-side write reads back correctly yet never changes the picture.
    //      A block has no enumerator, so the candidate set is the material shader's own property names
    //      (plus the known ink/makeup lists) and membership is tested with HasProperty(name). ----
    static string[] MpbCandidates(Renderer r)
    {
        var list = new List<string>();
        Material m = null;
        try { if (r != null) m = r.sharedMaterial; } catch { }
        if (m != null)
        {
            try
            {
                var sh = m.shader;
                if (sh != null)
                {
                    int cnt = sh.GetPropertyCount();
                    for (int i = 0; i < cnt; i++)
                    {
                        string nm = sh.GetPropertyName(i);
                        if (!string.IsNullOrEmpty(nm) && !list.Contains(nm)) list.Add(nm);
                    }
                }
            }
            catch (Exception e) { Append("mpb shader props FAIL " + e.Message); }
        }
        for (int i = 0; i < MatProps.Length; i++) if (!list.Contains(MatProps[i])) list.Add(MatProps[i]);
        for (int i = 0; i < BrowInkProps.Length; i++) if (!list.Contains(BrowInkProps[i])) list.Add(BrowInkProps[i]);
        for (int i = 0; i < LashInkProps.Length; i++) if (!list.Contains(LashInkProps[i])) list.Add(LashInkProps[i]);
        return list.ToArray();
    }

    static string MpbValue(MaterialPropertyBlock b, string p)
    {
        if (b.HasColor(p)) return C(b.GetColor(p)) + " color";
        if (b.HasVector(p))
        {
            var v = b.GetVector(p);
            return "(" + F3(v.x) + "," + F3(v.y) + "," + F3(v.z) + "," + F3(v.w) + ") vector";
        }
        if (b.HasFloat(p)) return F3(b.GetFloat(p)) + " float";
        if (b.HasTexture(p)) return TexName(b.GetTexture(p)) + " texture";
        if (b.HasMatrix(p)) return "matrix";
        if (b.HasInt(p)) return b.GetInt(p) + " int";
        return "present(unknownType)";
    }

    static void MpbOne(Renderer r, string tag)
    {
        if (r == null) { Append("mpb " + tag + " =null"); return; }
        MaterialPropertyBlock b = null;
        bool has = false;
        try { has = r.HasPropertyBlock(); } catch { }
        try { b = new MaterialPropertyBlock(); r.GetPropertyBlock(b); }
        catch (Exception e) { Append("mpb " + tag + " GetPropertyBlock FAIL " + e.Message); return; }
        bool empty = false;
        try { empty = b.isEmpty; } catch (Exception e) { Append("mpb " + tag + " isEmpty FAIL " + e.Message); }
        string mn = "?";
        try { mn = r.sharedMaterial == null ? "null" : r.sharedMaterial.name; } catch { }
        string[] cands = MpbCandidates(r);
        int n = 0;
        string s = "";
        for (int i = 0; i < cands.Length; i++)
        {
            string p = cands[i];
            try
            {
                if (!b.HasProperty(p)) continue;
                s += p + "=" + MpbValue(b, p) + " ";
                n++;
            }
            catch (Exception e) { s += p + "=err(" + e.Message + ") "; n++; }
        }
        Append("mpb " + tag + " mat=" + mn + " hasBlock=" + has + " isEmpty=" + empty
            + " cands=" + cands.Length + " props=" + n + " " + s.Trim());
    }

    static void LogMpb(HumanCustom hc)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("mpb no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("mpb no face"); return; }
            MatWalk(face, "mpb", delegate (Renderer r, string tag) { MpbOne(r, tag); });
        }
        catch (Exception e) { Append("mpb FAIL " + e.Message); }
    }

    static void ApplyInkMpb(HumanCustom hc, Cmd c)
    {
        try
        {
            if (c.inkMpb != 1) { Append("inkMpb off src=" + c.outName); return; }
            var hu = hc.Human;
            if (hu == null) { Append("inkMpb no Human src=" + c.outName); return; }
            var face = hu.face;
            if (face == null) { Append("inkMpb no face src=" + c.outName); return; }
            float br = (c.inkR ?? 75f) / 255f;
            float bg = (c.inkG ?? 60f) / 255f;
            float bb = (c.inkB ?? 60f) / 255f;
            float lr = (c.lashInkR ?? 40f) / 255f;
            float lg = (c.lashInkG ?? 11f) / 255f;
            float lb = (c.lashInkB ?? 21f) / 255f;
            Append("inkMpb start src=" + c.outName
                + " browInk=(" + F3(br) + "," + F3(bg) + "," + F3(bb) + ")"
                + " lashInk=(" + F3(lr) + "," + F3(lg) + "," + F3(lb) + ")");
            MpbWrite(face.rendEyebrow, "rendEyebrow", br, bg, bb);
            MpbWrite(face.rendEyelineUp, "rendEyelineUp", lr, lg, lb);
            MpbWrite(face.rendEyelineDown, "rendEyelineDown", lr, lg, lb);
            Append("inkMpb done src=" + c.outName);
        }
        catch (Exception e) { Append("inkMpb FAIL " + e.Message); }
    }

    static void MpbWrite(Renderer r, string tag, float ir, float ig, float ib)
    {
        if (r == null) { Append("mpbwrite " + tag + " =null"); return; }
        MaterialPropertyBlock b = null;
        bool has = false;
        try { has = r.HasPropertyBlock(); } catch { }
        try { b = new MaterialPropertyBlock(); r.GetPropertyBlock(b); }
        catch (Exception e) { Append("mpbwrite " + tag + " GetPropertyBlock FAIL " + e.Message); return; }
        bool empty = false;
        try { empty = b.isEmpty; } catch { }
        string[] cands = MpbCandidates(r);
        int present = 0, wrote = 0, other = 0;
        for (int i = 0; i < cands.Length; i++)
        {
            string p = cands[i];
            try
            {
                if (!b.HasProperty(p)) continue;
                present++;
                if (!b.HasColor(p))
                {
                    if (b.HasVector(p))
                    {
                        var v = b.GetVector(p);
                        Color oldv = new Color(v.x, v.y, v.z, v.w);
                        Color nwv = Merge(oldv, ir, ig, ib);
                        b.SetVector(p, new Vector4(nwv.r, nwv.g, nwv.b, nwv.a));
                        Append("mpbwrite " + tag + " " + p + " old=(" + F3(v.x) + "," + F3(v.y) + "," + F3(v.z) + "," + F3(v.w)
                            + ") vector -> (" + F3(nwv.r) + "," + F3(nwv.g) + "," + F3(nwv.b) + "," + F3(nwv.a) + ")");
                        wrote++;
                        continue;
                    }
                    other++;
                    continue;
                }
                Color old = b.GetColor(p);
                Color nw = Merge(old, ir, ig, ib);
                b.SetColor(p, nw);
                Append("mpbwrite " + tag + " " + p + " old=" + C(old) + " -> " + C(nw));
                wrote++;
            }
            catch (Exception e) { Append("mpbwrite " + tag + " " + p + " FAIL " + e.Message); }
        }
        if (wrote > 0)
        {
            try { r.SetPropertyBlock(b); }
            catch (Exception e) { Append("mpbwrite " + tag + " SetPropertyBlock FAIL " + e.Message); }
        }
        Append("mpbwrite " + tag + " hasBlock=" + has + " isEmpty=" + empty + " present=" + present
            + " wrote=" + wrote + " nonColour=" + other + (wrote > 0 ? " applied" : " nothingWritten"));
    }

    // ---- float properties: brow width/length and light influence, lash shadow/cutoff. A float cannot
    //      change a colour directly, but _Ligjht_influence decides how much scene light tints the
    //      decal, which would explain a warm readout that survives white colours and a black texture. ----
    static readonly string[] FloatProps = { "_Ligjht_influence", "_BrowWidth", "_BrowLength", "_Shadow_power",
                                            "_Dither", "_AlphaCutoff", "_Pipil_size", "_piple_size" };

    static bool KnownFloat(string p)
    {
        for (int i = 0; i < FloatProps.Length; i++) if (FloatProps[i] == p) return true;
        return false;
    }

    static void ApplyMatFloats(HumanCustom hc, Cmd c)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("matFloats no Human src=" + c.outName); return; }
            var face = hu.face;
            if (face == null) { Append("matFloats no face src=" + c.outName); return; }
            if (c.matFloatSets == null || c.matFloatSets.Count == 0)
            { Append("matFloats none src=" + c.outName + " (no matFloats key)"); return; }
            Append("matFloats start src=" + c.outName + " entries=" + c.matFloatSets.Count + " bad=" + c.matFloatBad);
            int applied = 0, absent = 0;
            MatWalk(face, "floats", delegate (Renderer r, string tag) { FloatSet(r, tag, c, ref applied, ref absent); });
            Append("matFloats applied=" + applied + " absent=" + absent + " src=" + c.outName);
        }
        catch (Exception e) { Append("matFloats FAIL " + e.Message); }
    }

    static void FloatSet(Renderer r, string tag, Cmd c, ref int applied, ref int absent)
    {
        Material m = MatOf(r, tag, "floats");
        if (m == null) { absent += FloatsInScope(c, TagBit(tag)); return; }
        string mn = "?";
        try { mn = m.name; } catch { }
        for (int i = 0; i < c.matFloatSets.Count; i++)
        {
            var f = c.matFloatSets[i];
            if (f.scope != 0 && (f.scope & TagBit(tag)) == 0) continue;
            try
            {
                if (!m.HasProperty(f.name))
                {
                    Append("matfloat " + tag + " " + f.name + " ABSENT mat=" + mn);
                    absent++;
                    continue;
                }
                float old = m.GetFloat(f.name);
                m.SetFloat(f.name, f.v);
                Append("matfloat " + tag + " " + f.name + " old=" + F3(old) + " -> " + F3(f.v) + " APPLIED mat=" + mn);
                applied++;
            }
            catch (Exception e) { Append("matfloat " + tag + " " + f.name + " FAIL " + e.Message); absent++; }
        }
    }

    static int PropsInScope(Cmd c, int bit)
    {
        int n = 0;
        if (c.matSets == null) return 0;
        for (int i = 0; i < c.matSets.Count; i++)
        {
            int s = c.matSets[i].scope;
            if (s == 0 || (s & bit) != 0) n++;
        }
        return n;
    }

    static int FloatsInScope(Cmd c, int bit)
    {
        int n = 0;
        if (c.matFloatSets == null) return 0;
        for (int i = 0; i < c.matFloatSets.Count; i++)
        {
            int s = c.matFloatSets[i].scope;
            if (s == 0 || (s & bit) != 0) n++;
        }
        return n;
    }

    // proves which material got what: one line per renderer with the resolved scope
    static void LogMatScope(Cmd c)
    {
        try
        {
            int tmask = c.tintMaskTag != 0 ? c.tintMaskTag : (c.tintMaskValue != 0 ? c.tintMaskValue : MaskAll);
            bool tint = c.matWhite == 1 || Has3(c.matR, c.matG, c.matB);
            Append("matScope src=" + c.outName
                + " props=" + (c.matSets == null ? 0 : c.matSets.Count)
                + " floats=" + (c.matFloatSets == null ? 0 : c.matFloatSets.Count)
                + " tint=" + (tint ? 1 : 0) + "@" + MaskText(tmask)
                + " faceTexBlack=" + (c.faceTexBlack == 1 ? 1 : 0) + "@" + MaskText(c.faceBlackMask != 0 ? c.faceBlackMask : MaskAll));
            string[] names = { "Face", "Eyebrow", "EyelashUp", "EyelashDown", "Eyelid", "Eye" };
            int[] bits = { BitFace, BitBrow, BitLashUp, BitLashDown, BitEyelid, BitEye };
            for (int i = 0; i < names.Length; i++)
            {
                int wh = (tint && (tmask & bits[i]) != 0) ? 1 : 0;
                Append("matscope " + names[i] + " props=" + PropsInScope(c, bits[i])
                    + " floats=" + FloatsInScope(c, bits[i]) + " white=" + wh);
            }
        }
        catch (Exception e) { Append("matScope FAIL " + e.Message); }
    }

    // ---- faceslots: which material each submesh group of the face mesh actually draws with.
    //      The game replaces rendFace.sharedMaterials at runtime, so the authored order
    //      (cm_m_face/cm_m_tango/cm_m_tooth/cf_m_hitomi_acs) is NOT what renders. Read-only. ----
    static readonly string[] ArtSlots = { "_Main_texture", "_Create_jm_main_skin_head", "_Main_color_mask",
                                          "_eyebrow_texture", "_Eyelash_up_texture", "_expressionmap",
                                          "_Nose_texture", "_Lip_texture", "_Cheek_texture" };

    static Mesh MeshOfRenderer(Renderer r)
    {
        if (r == null) return null;
        try { var sk = r.TryCast<SkinnedMeshRenderer>(); if (sk != null) return sk.sharedMesh; } catch { }
        try { var mf = r.GetComponent<MeshFilter>(); if (mf != null) return mf.sharedMesh; } catch { }
        return null;
    }

    static void LogFaceSlots(HumanCustom hc)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("faceslot no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("faceslot no face"); return; }
            var r = face.rendFace;
            if (r == null) { Append("faceslot rendFace=null"); return; }
            string cls = "Renderer";
            try { if (r.TryCast<SkinnedMeshRenderer>() != null) cls = "SkinnedMeshRenderer"; }
            catch { }
            if (cls == "Renderer") { try { if (r.GetComponent<MeshFilter>() != null) cls = "MeshRenderer+MeshFilter"; } catch { } }
            Material[] mats = null;
            try { mats = r.sharedMaterials; }
            catch (Exception e) { Append("faceslot sharedMaterials FAIL " + e.Message); }
            Mesh mesh = MeshOfRenderer(r);
            int sub = -1;
            if (mesh != null) { try { sub = mesh.subMeshCount; } catch { } }
            int len = mats == null ? -1 : mats.Length;
            Append("faceslot rendFace cls=" + cls + " materials=" + len + " subMeshes=" + sub);
            for (int i = 0; i < (mats == null ? 0 : mats.Length); i++)
            {
                Material m = mats[i];
                string mn = "null", shn = "-";
                if (m != null)
                {
                    try { mn = m.name; } catch { }
                    try { shn = m.shader != null ? m.shader.name : "null"; } catch { }
                }
                long tris = -1;
                if (mesh != null && sub > 0 && i < sub)
                {
                    try { tris = (long)mesh.GetIndexCount(i) / 3L; }
                    catch { try { tris = mesh.GetTriangles(i).Length / 3; } catch { } }
                }
                string s = "";
                if (m != null)
                {
                    for (int k = 0; k < ArtSlots.Length; k++)
                    {
                        string slot = ArtSlots[k];
                        bool has = false;
                        try { has = m.HasProperty(slot); } catch { }
                        if (!has) { s += slot + "=- "; continue; }
                        Texture t = null;
                        try { t = m.GetTexture(slot); } catch { }
                        s += slot + "=" + TexName(t) + " ";
                    }
                }
                Append("faceslot i=" + i + " mat=" + mn + " shader=" + shn
                    + " tris=" + (tris < 0 ? "?" : tris.ToString(CultureInfo.InvariantCulture)) + " " + s.Trim());
            }
        }
        catch (Exception e) { Append("faceslot FAIL " + e.Message); }
    }

    // ---- head-level reload: the last untouched call. Real interop overloads bound here:
    //      Human.ReloadHead() -> Void ReloadHead(), HumanFace.Update() -> Void Update(),
    //      Human.Reload() -> Void Reload() (there is also Reload(ref ReloadParameter)).
    //      Before/after skin-texture summaries prove whether the runtime face texture was rebuilt. ----
    static string ObjDesc(object o)
    {
        if (o == null) return "null";
        string t = "?";
        try { t = o.GetType().FullName; } catch { }
        string id = "";
        try
        {
            var uo = o as UnityEngine.Object;
            if (uo != null) id = "#" + uo.GetInstanceID();
        }
        catch { }
        return t + id;
    }

    static Texture SkinTex(HumanFace face)
    {
        Material m = MatOf(face.rendFace, "rendFace", "reloadtex");
        if (m == null) return null;
        try { return m.HasProperty("_Create_jm_main_skin_head") ? m.GetTexture("_Create_jm_main_skin_head") : null; }
        catch { return null; }
    }

    static void ReloadTexLine(HumanFace face, string when)
    {
        try { TexSummary(SkinTex(face), when, "_Create_jm_main_skin_head", "reloadtex"); }
        catch (Exception e) { Append("reloadtex " + when + " FAIL " + e.Message); }
    }

    // the three head-level calls, used by both orders; prefix keeps each order's log separable
    static void HeadReloadBlock(Human hu, HumanFace face, string prefix, string src)
    {
        Append(prefix + " start src=" + src + " human=" + ObjDesc(hu) + " face=" + ObjDesc(face));
        ReloadTexLine(face, "before");
        try { hu.ReloadHead(); Append(prefix + " a Human.ReloadHead ok on " + ObjDesc(hu)); }
        catch (Exception e) { Append(prefix + " a FAIL Human.ReloadHead " + e.Message); }
        try { face.Update(); Append(prefix + " b HumanFace.Update ok on " + ObjDesc(face)); }
        catch (Exception e) { Append(prefix + " b FAIL HumanFace.Update " + e.Message); }
        try { hu.Reload(); Append(prefix + " c Human.Reload ok on " + ObjDesc(hu)); }
        catch (Exception e) { Append(prefix + " c FAIL Human.Reload " + e.Message); }
        ReloadTexLine(face, "after");
    }

    // reloadHead: rebuild AFTER our writes, which throws those writes away (v29 finding)
    // ---- face shape sliders (HumanFace.SetShapeFaceValue / ShapeHeadInfoFemale) ---------------
    // The real API is HumanFace.SetShapeFaceValue(i, v) + UpdateShapeFace(); fileFace.shapeValueFace
    // is only the serialized copy. The offline fit therefore learns the mapping empirically: one
    // shapeProbe shot walks every index over its value range and writes the resulting bone TRS.
    static object CallM(object o, string m, params object[] a)    {
        if (o == null) { Append("shape: " + m + " no target"); return null; }
        try
        {
            var flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
            var t = o.GetType();
            MethodInfo mi = null;
            if (a == null || a.Length == 0)
                foreach (var c in t.GetMethods(flags))
                    if (c.Name == m && c.GetParameters().Length == 0) { mi = c; break; }
            if (mi == null) mi = t.GetMethod(m, flags);
            if (mi == null) { Append("shape: no " + m + " on " + t.Name); return null; }
            return mi.Invoke(o, a);
        }
        catch (Exception e) { Append("shape: " + m + " FAIL " + e.Message + Inn(e)); return null; }
    }

    // Reflection/IL2CPP wrappers hide the interesting exception one level down.
    static string Inn(Exception e)
    {
        var sb = new System.Text.StringBuilder();
        var x = e;
        int d = 0;
        while (x != null && d++ < 6)
        {
            sb.Append(" <- ").Append(x.GetType().Name).Append(": ").Append(x.Message);
            x = x.InnerException;
        }
        return sb.ToString();
    }

    static bool TryNull(object o, string name)
    {
        if (o == null) return false;
        try
        {
            var t = o.GetType();
            var p = t.GetProperty(name, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
            if (p != null && p.CanWrite) { p.SetValue(o, null); return true; }
            var fi = t.GetField(name, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
            if (fi != null) { fi.SetValue(o, null); return true; }
        }
        catch (Exception e) { Append("TryNull " + name + " " + e.Message); }
        return false;
    }

    static object GetMemberVal(object o, string name)
    {
        if (o == null) return null;
        var t = o.GetType();
        var p = t.GetProperty(name, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        if (p != null) return p.GetValue(o);
        var fi = t.GetField(name, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        return fi != null ? fi.GetValue(o) : null;
    }

    static bool SetShape(HumanFace face, int i, float v)
    {
        var r = CallM(face, "SetShapeFaceValue", i, v);
        return !(r is bool) || (bool)r;
    }

    static float GetShape(HumanFace face, int i)
    {
        var r = CallM(face, "GetShapeFaceValue", i, true);
        try { return r == null ? float.NaN : Convert.ToSingle(r, CultureInfo.InvariantCulture); } catch { return float.NaN; }
    }

    // 51 sliders in the game's file (ChaFileDefine), value domain 0..1 with 0.5 neutral in most builds
    const int ShapeCount = 51;

    static float[] ReadOrigShape(HumanFace face)
    {
        var o = new float[ShapeCount];
        for (int i = 0; i < ShapeCount; i++) o[i] = GetShape(face, i);
        return o;
    }

    static string F4(float v) { return float.IsNaN(v) ? "nan" : v.ToString("0.#####", CultureInfo.InvariantCulture); }

    static void ApplyShape(HumanCustom hc, Cmd c)
    {
        if (string.IsNullOrEmpty(c.shapeSet) && c.shapeDump == 0 && c.shapeProbe == 0 && string.IsNullOrEmpty(c.shapeInit)
            && string.IsNullOrEmpty(c.createCharaId) && string.IsNullOrEmpty(c.probeStr)
            && c.humanReload == 0 && c.faceRefl == 0 && c.typeScan == 0) return;
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("shape no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("shape no HumanFace"); return; }
            if (c.typeScan == 1) TypeScan(hu);
            if (!string.IsNullOrEmpty(c.probeStr)) ProbeAssets(hu, c.probeStr);
            if (!string.IsNullOrEmpty(c.createCharaId)) RebuildChara(hc, hu, c.createCharaId);
            if (c.faceRefl == 1) DumpFaceFields(hu, c);
            if (c.humanReload == 1)
            {
                Append("reload: Human.Reload() headId=" + hu.fileFace.headId);
                try { CallM(hu, "Reload"); Append("reload: done, same face obj=" + ReferenceEquals(hu.face, face)); }
                catch (Exception e) { Append("reload FAIL " + e.Message); }
                face = hu.face;
            }
            if (!string.IsNullOrEmpty(c.shapeInit))
            {
                var parts = c.shapeInit.Split('|');
                var trf = face.objHeadBone != null ? face.objHeadBone.transform : null;
                if (c.shapeInitReset == 1)
                {
                    bool ok1 = TryNull(face, "_sibFace_k__BackingField") | TryNull(face, "_sibFace") | TryNull(face, "sibFace");
                    bool ok2 = TryNull(hu, "_sibFace_k__BackingField") | TryNull(hu, "_sibFace");
                    Append("shapeInit: cleared sibFace face=" + ok1 + " human=" + ok2);
                }
                if (c.shapeInitReset == 2)
                {
                    // InitShapeFace on a null sibFace throws NRE, so it never creates one; it only
                    // ever re-inits the object made at char creation. That is the whole lock.
                    var sib = face.sibFace;
                    if (sib == null) Append("shapeInit: sibFace null, cannot clear InitEnd");
                    else
                    {
                        Append("shapeInit: sibFace " + sib.GetType().Name + " InitEnd before=" + sib.InitEnd);
                        try { sib.InitEnd = false; Append("shapeInit: InitEnd now=" + sib.InitEnd); }
                        catch (Exception e) { Append("shapeInit: InitEnd write FAIL " + e.Message); }
                    }
                }
                if (c.shapeInitReset == 3)
                {
                    // Drop the one-shot guard and the by-name caches, then reload the table by hand.
                    var sib = face.sibFace;
                    if (sib == null) Append("shapeInit: sibFace null");
                    else
                    {
                        Append("shapeInit: before InitEnd=" + sib.InitEnd + " keys=" + sib.GetKeyCount());
                        try { sib.InitEnd = false; Append("shapeInit: InitEnd := " + sib.InitEnd); }
                        catch (Exception e) { Append("shapeInit: InitEnd FAIL " + e.Message); }
                        foreach (var pn in new[] { "shapeCache", "animCache" })
                        {
                            try
                            {
                                var pi = sib.GetType().GetProperty(pn);
                                var d = pi == null ? null : pi.GetValue(sib);
                                if (d == null) { Append("shapeInit: " + pn + " null"); continue; }
                                var clr = d.GetType().GetMethod("Clear");
                                if (clr == null) { Append("shapeInit: " + pn + " no Clear"); continue; }
                                clr.Invoke(d, null);
                                Append("shapeInit: " + pn + ".Clear() ok");
                            }
                            catch (Exception e) { Append("shapeInit: " + pn + " clear FAIL " + e.Message); }
                        }
                    }
                }
                var res = CallM(face, "InitShapeFace", parts[0], parts.Length > 1 ? parts[1] : parts[0], trf, (byte)1);
                Append("shapeInit " + c.shapeInit + " sex=1 ok=" + (res == null ? "null" : res.ToString()));
                var sib2 = face.sibFace;
                if (sib2 != null) Append("shapeInit: after sibFace " + sib2.GetType().Name + " InitEnd=" + sib2.InitEnd + " keys=" + sib2.GetKeyCount() + " sex=" + sib2.sex);
                CallM(face, "UpdateShapeFaceValueFromCustomInfo");
                try { CallM(face, "UpdateShapeFace"); Append("shapeInit: UpdateShapeFace ok"); } catch (Exception e) { Append("shapeInit: UpdateShapeFace FAIL " + e.Message + Inn(e)); }
            }
            var orig = ReadOrigShape(face);
            if (!string.IsNullOrEmpty(c.shapeSet))
            {
                int n = 0, bad = 0;
                foreach (var kv in c.shapeSet.Split(';'))
                {
                    if (kv.Trim().Length == 0) continue;
                    var parts = kv.Split('=');
                    if (parts.Length != 2) { bad++; continue; }
                    int i; float v;
                    if (!int.TryParse(parts[0].Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out i)) { bad++; continue; }
                    if (!float.TryParse(parts[1].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out v)) { bad++; continue; }
                    if (i < 0 || i >= ShapeCount) { bad++; continue; }
                    if (SetShape(face, i, v)) n++; else bad++;
                }
                Append("shape: set " + n + " bad=" + bad + " count=" + ShapeCount);
            }
            if (c.shapeProbe == 1) ShapeProbe(face, orig, c);
            CallM(face, "UpdateShapeFace");
            var back = ReadOrigShape(face);
            var s = new System.Text.StringBuilder();
            for (int i = 0; i < ShapeCount; i++) { if (i > 0) s.Append(','); s.Append(F4(back[i])); }
            Append("shape: readback " + s);
        }
        catch (Exception e) { Append("shape FAIL " + e.Message); }
    }

    // Walk each slider over 0/0.25/0.5/0.75/1 holding the others at their original values, dump every
    // cf_O_face bone's local TRS after each UpdateShapeFace. The table format is flat text:
    //   orig <51 values>
    //   step <index> <value>
    //   b <boneIdx> <name> <parent> <px,py,pz> <qx,qy,qz,qw> <sx,sy,sz>
    static void ShapeProbe(HumanFace face, float[] orig, Cmd c)
    {
        var sb = new System.Text.StringBuilder();
        var hu = human;
        var smr = hu != null ? AsSMR(hu.face.rendFace) : null;
        Transform[] bones = smr != null ? smr.bones : null;
        sb.AppendLine("orig " + string.Join(",", Array.ConvertAll(orig, x => F4(x))));
        sb.AppendLine("bones " + (bones == null ? -1 : bones.Length));
        // dump the shape info object's own fields once (min/max/curve holders live there)
        try
        {
            var sib = GetMemberVal(face, "sibFace");
            if (sib != null)
            {
                var st = sib.GetType();
                sb.AppendLine("sibFace " + st.Name);
                foreach (var fi in st.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
                {
                    object v = null; try { v = fi.GetValue(sib); } catch { }
                    string vs = "?";
                    try { if (v is Array) vs = "Array[" + ((Array)v).Length + "]"; else if (v != null) vs = v.ToString(); } catch { }
                    sb.AppendLine("sibF " + fi.Name + " " + fi.FieldType.Name + " " + vs);
                }
            }
        }
        catch (Exception e) { sb.AppendLine("sibFace dump FAIL " + e.Message); }
        var vals = new[] { 0f, 0.25f, 0.5f, 0.75f, 1f };
        for (int i = 0; i < ShapeCount; i++)
        {
            for (int k = 0; k < vals.Length; k++)
            {
                float v = vals[k];
                for (int j = 0; j < ShapeCount; j++) SetShape(face, j, j == i ? v : orig[j]);
                CallM(face, "UpdateShapeFace");
                sb.AppendLine("step " + i + " " + F4(v));
                if (bones != null)
                    for (int b = 0; b < bones.Length; b++)
                    {
                        var t = bones[b]; if (t == null) { sb.AppendLine("b " + b + " null"); continue; }
                        string pnm = "-"; try { if (t.parent != null) pnm = t.parent.name; } catch { }
                        sb.AppendLine("b " + b + " " + t.name + " " + pnm + " " + V6(t.localPosition) + " " + Q6(t.localRotation) + " " + V6(t.localScale));
                    }
            }
        }
        // restore
        for (int j = 0; j < ShapeCount; j++) SetShape(face, j, orig[j]);
        CallM(face, "UpdateShapeFace");
        try
        {
            string fn = !string.IsNullOrEmpty(c.shapeFile) ? c.shapeFile : "shape_probe.txt";
            File.WriteAllText(Path.Combine(OutDir, fn), sb.ToString());
            Append("shapeProbe -> " + fn + " chars=" + sb.Length + " bones=" + (bones == null ? -1 : bones.Length));
        }
        catch (Exception e) { Append("shapeProbe write FAIL " + e.Message); }
    }

    static string V6(Vector3 v) { return v.x.ToString("0.######", CultureInfo.InvariantCulture) + "," + v.y.ToString("0.######", CultureInfo.InvariantCulture) + "," + v.z.ToString("0.######", CultureInfo.InvariantCulture); }
    static string Q6(Quaternion q) { return q.x.ToString("0.######", CultureInfo.InvariantCulture) + "," + q.y.ToString("0.######", CultureInfo.InvariantCulture) + "," + q.z.ToString("0.######", CultureInfo.InvariantCulture) + "," + q.w.ToString("0.######", CultureInfo.InvariantCulture); }

    // One block per shot: the 51 slider values plus every bone that skins cf_O_face, in local TRS.
    // Parent name and rest-type fields are included so the offline solver can rebuild world matrices.
    static void DumpShape(HumanCustom hc, Cmd c)
    {
        var sb = new System.Text.StringBuilder();
        try
        {
            var hu = hc.Human;
            var f = hu != null ? hu.fileFace : null;
            var face0 = hu != null ? hu.face : null;
            var arr = face0 != null ? ReadOrigShape(face0) : null;
            sb.AppendLine("# shot " + c.outName + " head=" + c.head);
            sb.AppendLine("shape_len " + (arr == null ? -1 : arr.Length));
            if (arr != null)
            {
                var vals = new System.Text.StringBuilder();
                for (int i = 0; i < arr.Length; i++) { if (i > 0) vals.Append(','); vals.Append(arr[i].ToString("0.######", CultureInfo.InvariantCulture)); }
                sb.AppendLine("shape_values " + vals);
            }
            var face = hu != null ? hu.face : null;
            var smr = face != null ? AsSMR(face.rendFace) : null;
            if (smr == null) sb.AppendLine("rendFace SMR null");
            else
            {
                var mesh = smr.sharedMesh;
                var bones = smr.bones;
                sb.AppendLine("verts " + (mesh != null ? mesh.vertexCount : -1) + " bones " + (bones != null ? bones.Length : -1));
                if (bones != null)
                    for (int i = 0; i < bones.Length; i++)
                    {
                        var t = bones[i];
                        if (t == null) { sb.AppendLine("b " + i + " null"); continue; }
                        string pnm = "-";
                        try { if (t.parent != null) pnm = t.parent.name; } catch { }
                        sb.AppendLine("b " + i + " " + t.name + " " + pnm + " " + V6(t.localPosition) + " " + Q6(t.localRotation) + " " + V6(t.localScale));
                    }
            }
        }
        catch (Exception e) { sb.AppendLine("DumpShape FAIL " + e); }
        try
        {
            string fn = !string.IsNullOrEmpty(c.shapeFile) ? c.shapeFile : ("shape_" + (c.outName ?? "shot").Replace('/', '_') + ".txt");
            File.WriteAllText(Path.Combine(OutDir, fn), sb.ToString());
            Append("shapeDump -> " + fn + " chars=" + sb.Length);
        }
        catch (Exception e) { Append("shapeDump write FAIL " + e.Message); }
    }

    static void ApplyReloadHead(HumanCustom hc, Cmd c)
    {
        try
        {
            if (c.reloadHead != 1) { Append("reloadHead off src=" + c.outName); return; }
            var hu = hc.Human;
            if (hu == null) { Append("reloadHead no Human src=" + c.outName); return; }
            var face = hu.face;
            if (face == null) { Append("reloadHead no face src=" + c.outName); return; }
            HeadReloadBlock(hu, face, "reloadHead", c.outName);
            Append("reloadHead done src=" + c.outName);
        }
        catch (Exception e) { Append("reloadHead FAIL " + e.Message); }
    }

    // reloadFirst: rebuild BEFORE ApplyMakeup, so the data writes land on the rebuilt state
    static void ApplyReloadFirst(HumanCustom hc, Cmd c)
    {
        try
        {
            if (c.reloadFirst != 1) { Append("reloadFirst off src=" + c.outName); return; }
            var hu = hc.Human;
            if (hu == null) { Append("reloadFirst no Human src=" + c.outName); return; }
            var face = hu.face;
            if (face == null) { Append("reloadFirst no face src=" + c.outName); return; }
            HeadReloadBlock(hu, face, "reloadFirst", c.outName);
            Append("reloadFirst done -> makeup will now write on the rebuilt state src=" + c.outName);
        }
        catch (Exception e) { Append("reloadFirst FAIL " + e.Message); }
    }

    // ---- hold: what the Human actually still holds at shot time, so "our write survived" is proven
    //      instead of assumed (the rebuild discards in-memory writes, so this is the ground truth) ----
    static void LogHold(HumanCustom hc, Cmd c)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("holdeyebrow no Human src=" + c.outName); return; }
            var f = hu.fileFace;
            if (f == null) { Append("holdeyebrow no fileFace src=" + c.outName); return; }
            Append("holdeyebrow src=" + c.outName
                + " eyebrowId=" + f.eyebrowId + " w=" + F3(f.eyebrowWidth) + " h=" + F3(f.eyebrowHeight)
                + " eyebrowColor=" + C(f.eyebrowColor) + " eyebrowColor2=" + C(f.eyebrowColor2)
                + " eyelineUpId=" + f.eyelineUpId + " eyelineDownId=" + f.eyelineDownId
                + " eyelineColor=" + C(f.eyelineColor) + " eyelineColor2=" + C(f.eyelineColor2) + " eyelineColor3=" + C(f.eyelineColor3)
                + " eyelidColor=" + C(f.eyelidColor) + " detailColor=" + C(f.detailColor) + " detailPower=" + F3(f.detailPower)
                + " whiteId=" + f.whiteId + " whiteBase=" + C(f.whiteBaseColor) + " whiteSub=" + C(f.whiteSubColor));
            var pupils = f.pupil;
            if (pupils == null) { Append("holdeyebrow pupil=null src=" + c.outName); return; }
            for (int i = 0; i < pupils.Length; i++)
            {
                var p = pupils[i];
                if (p == null) { Append("holdeyebrow pupil[" + i + "]=null src=" + c.outName); continue; }
                Append("holdeyebrow pupil[" + i + "] src=" + c.outName
                    + " id=" + p.id + " overId=" + p.overId
                    + " base=" + C(p.baseColor) + " sub=" + C(p.subColor)
                    + " eye01=" + C(p.eye01Color) + " eye02=" + C(p.eye02Color) + " eye03=" + C(p.eye03Color)
                    + " pupil01=" + C(p.pupil01Color) + " pupil02=" + C(p.pupil02Color) + " pupil03=" + C(p.pupil03Color));
            }
        }
        catch (Exception e) { Append("holdeyebrow FAIL " + e.Message); }
    }

    // ---- skinAlpha: the two face masks are bound as RenderTextures by the game (round91: TryCast to
    //      Texture2D failed), so the write path is blit-based: RT -> temp Texture2D (RGBA32) -> edit
    //      alpha -> blit temp back into the SAME RT object. A Texture2D, when it really is one, is
    //      written in place without any readability pre-check. Grammar unchanged:
    //      keep | 0 | 1 | 0|x0,y0,x1,y1 | 1:x0,y0,x1,y1 (rect in texture pixels, y=bottom). ----
    static readonly string[] SkinAlphaSlots = { "_Create_jm_main_skin_head", "_expressionmap" };

    static double MeanA(Color32[] px)
    {
        if (px == null || px.Length == 0) return -1;
        long n = 0;
        int stepn = px.Length > 65536 ? px.Length / 65536 : 1;
        for (int i = 0; i < px.Length; i += stepn) { n += px[i].a; }
        return (double)n / ((px.Length + stepn - 1) / stepn) / 255.0;
    }

    // real class probe: TryCast is an il2cpp type check, so this is a measured type, not a guess
    static string TexTypeName(Texture t)
    {
        if (t == null) return "null";
        string known = "Texture";
        try { if (t.TryCast<RenderTexture>() != null) known = "RenderTexture"; } catch { }
        if (known == "Texture") { try { if (t.TryCast<Texture2D>() != null) known = "Texture2D"; } catch { } }
        if (known == "Texture") { try { if (t.TryCast<CustomRenderTexture>() != null) known = "CustomRenderTexture"; } catch { } }
        return known;
    }

    // copy a RenderTexture into a CPU-side Texture2D so alpha can be edited (shared by sampling and writing)
    // GPU readback of a RenderTexture into a CPU Texture2D. ReadPixels from the active RT is tried
    // first because Graphics.CopyTexture silently produced stale pixels on round92 (it requires
    // format-compatible pairs and does not throw when the pair is unusable).
    // every RtRead allocates a READ-ONLY copy; they used to be leaked one per call, so a long run
    // kept adding 4-16 MB native textures. All of them are freed at the end of each shot stage.
    static readonly List<Texture2D> RtAlloc = new List<Texture2D>();

    static void RtRelease()
    {
        int n = RtAlloc.Count;
        if (n == 0) return;
        int freed = 0;
        for (int i = 0; i < n; i++)
        {
            try { if (RtAlloc[i] != null) { UnityEngine.Object.Destroy(RtAlloc[i]); freed++; } } catch { }
        }
        RtAlloc.Clear();
        Append("rtfree allocs=" + n + " freed=" + freed);
    }

    static Texture2D RtRead(RenderTexture rt, out string err, out string how)
    {
        err = null;
        how = "none";
        int w = 0, h = 0;
        try { w = rt.width; h = rt.height; } catch (Exception e) { err = "size: " + e.Message; return null; }
        if (w < 1 || h < 1) { err = "zeroSize"; return null; }
        Texture2D tmp = null;
        try { tmp = new Texture2D(w, h, TextureFormat.RGBA32, false); }
        catch (Exception e) { err = "new Texture2D: " + e.Message; return null; }
        try { RtAlloc.Add(tmp); } catch { }
        RenderTexture prev = null;
        try { prev = RenderTexture.active; } catch { }
        string e1 = null, e2 = null;
        try
        {
            RenderTexture.active = rt;
            tmp.ReadPixels(new Rect(0, 0, w, h), 0, 0);
            tmp.Apply(false, false);
            how = "readpixels";
        }
        catch (Exception e) { e1 = e.Message; }
        try { RenderTexture.active = prev; } catch { }   // also restore to null, never leave ours bound
        if (how == "none")
        {
            try { Graphics.CopyTexture(rt, 0, 0, tmp, 0, 0); how = "copytexture"; }
            catch (Exception e) { e2 = e.Message; }
        }
        if (how == "none") { err = "ReadPixels: " + e1 + " / CopyTexture: " + e2; return null; }
        return tmp;
    }

    static Texture2D RtRead(RenderTexture rt, out string err)
    {
        string how;
        return RtRead(rt, out err, out how);
    }

    // skinRGB=r,g,b or r,g,b:x0,y0,x1,y1 (0..1 floats, rect in texture pixels)
    static void ParseSkinRgb(Cmd c, string raw)
    {
        string v = Unquote(raw);
        if (v == null) v = "";
        v = v.Trim();
        if (v.Length == 0 || string.Equals(v, "none", StringComparison.OrdinalIgnoreCase)) { c.skinR = null; return; }
        int col = v.IndexOf(':');
        string rgb = col < 0 ? v : v.Substring(0, col).Trim();
        string[] parts = rgb.Split(',');
        if (parts.Length != 3)
        { Append("skinRGB bad value '" + v + "' (want r,g,b or r,g,b:x0,y0,x1,y1)"); c.skinR = null; return; }
        float r, g, b;
        if (!float.TryParse(parts[0].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out r)
            || !float.TryParse(parts[1].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out g)
            || !float.TryParse(parts[2].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out b))
        { Append("skinRGB bad colour '" + v + "'"); c.skinR = null; return; }
        c.skinR = r < 0f ? 0f : (r > 1f ? 1f : r);
        c.skinG = g < 0f ? 0f : (g > 1f ? 1f : g);
        c.skinB = b < 0f ? 0f : (b > 1f ? 1f : b);
        if (col < 0) { c.skinRgbRect = null; return; }
        string[] rc = v.Substring(col + 1).Split(',');
        if (rc.Length != 4) { Append("skinRGB bad rect '" + v + "' (want r,g,b:x0,y0,x1,y1)"); c.skinR = null; return; }
        int[] rr = new int[4];
        for (int i = 0; i < 4; i++)
        {
            if (!int.TryParse(rc[i].Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out rr[i]))
            { Append("skinRGB bad rect number '" + rc[i] + "' in '" + v + "'"); c.skinR = null; return; }
        }
        c.skinRgbRect = rr;
    }

    static bool SkinAnyMode(Cmd c)
    {
        return c.skinAlpha >= 0 || c.skinR.HasValue || c.skinPaint == 1 || c.skinMulR.HasValue || c.skinGainR.HasValue;
    }

    static void ParseSkinAlpha(Cmd c, string raw)
    {
        string v = Unquote(raw);
        if (v == null) v = "";
        v = v.Trim();
        if (v.Length == 0 || string.Equals(v, "keep", StringComparison.OrdinalIgnoreCase)) { c.skinAlpha = -1; return; }
        int col = v.IndexOf(':');
        string val = col < 0 ? v : v.Substring(0, col).Trim();
        int n;
        if (!int.TryParse(val, NumberStyles.Integer, CultureInfo.InvariantCulture, out n) || (n != 0 && n != 1))
        { Append("skinAlpha bad value '" + v + "' (want keep|0|1|0:x0,y0,x1,y1|1:x0,y0,x1,y1)"); c.skinAlpha = -1; return; }
        c.skinAlpha = n;
        if (col < 0) { c.skinAlphaRect = null; return; }
        string[] rc = v.Substring(col + 1).Split(',');
        if (rc.Length != 4) { Append("skinAlpha bad rect '" + v + "' (want 0|1:x0,y0,x1,y1)"); c.skinAlpha = -1; return; }
        int[] r = new int[4];
        for (int i = 0; i < 4; i++)
        {
            if (!int.TryParse(rc[i].Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out r[i]))
            { Append("skinAlpha bad rect number '" + rc[i] + "' in '" + v + "'"); c.skinAlpha = -1; return; }
        }
        c.skinAlphaRect = r;
    }

    // write the alpha byte over a whole image or one rectangle; returns the region actually touched
    // shares the region maths between the alpha, rgb and paint writers
    static void RegionOf(int[] rect, int w, int h, out int x0, out int y0, out int x1, out int y1, out string text)
    {
        x0 = 0; y0 = 0; x1 = w; y1 = h;
        if (rect == null) { text = "whole"; return; }
        x0 = rect[0] < 0 ? 0 : (rect[0] > w ? w : rect[0]);
        y0 = rect[1] < 0 ? 0 : (rect[1] > h ? h : rect[1]);
        x1 = rect[2] < 0 ? 0 : (rect[2] > w ? w : rect[2]);
        y1 = rect[3] < 0 ? 0 : (rect[3] > h ? h : rect[3]);
        if (x1 < x0) x1 = x0;
        if (y1 < y0) y1 = y0;
        text = "rect=" + x0 + "," + y0 + "," + x1 + "," + y1;
    }

    static int WriteAlphaRegion(Color32[] px, int w, int[] rect, int value, out string region)
    {
        if (px == null || px.Length == 0 || w < 1) { region = "noPixels"; return 0; }
        int h = px.Length / w;
        int x0, y0, x1, y1;
        RegionOf(rect, w, h, out x0, out y0, out x1, out y1, out region);
        byte av = (byte)(value == 0 ? 0 : 255);
        int written = 0;
        for (int y = y0; y < y1; y++)
        {
            int rowBase = y * w;
            for (int x = x0; x < x1; x++)
            {
                int i = rowBase + x;
                if (i < 0 || i >= px.Length) continue;
                Color32 cc = px[i];
                cc.a = av;
                px[i] = cc;
                written++;
            }
        }
        return written;
    }

    static byte ToByte(float v)
    {
        if (v <= 0f) return 0;
        if (v >= 1f) return 255;
        return (byte)(v * 255f + 0.5f);
    }

    static void MeanRGB(Color32[] px, int w, int x0, int y0, int x1, int y1, out double mr, out double mg, out double mb)
    {
        long n = 0;
        double sr = 0, sg = 0, sb = 0;
        mr = mg = mb = -1;
        if (px == null || w < 1) return;
        int h = px.Length / w;
        x0 = x0 < 0 ? 0 : (x0 > w ? w : x0);
        x1 = x1 < 0 ? 0 : (x1 > w ? w : x1);
        y0 = y0 < 0 ? 0 : (y0 > h ? h : y0);
        y1 = y1 < 0 ? 0 : (y1 > h ? h : y1);
        for (int y = y0; y < y1; y++)
        {
            int rowBase = y * w;
            for (int x = x0; x < x1; x++)
            {
                int i = rowBase + x;
                if (i < 0 || i >= px.Length) continue;
                Color32 c = px[i];
                sr += c.r; sg += c.g; sb += c.b;
                n++;
            }
        }
        if (n == 0) return;
        mr = sr / n / 255.0; mg = sg / n / 255.0; mb = sb / n / 255.0;
    }

    static string Px3(Color32 c) { return "(" + F3(c.r / 255.0) + "," + F3(c.g / 255.0) + "," + F3(c.b / 255.0) + "," + F3(c.a / 255.0) + ")"; }

    // write a flat colour over the RT, keeping ALPHA intact (alpha carries the mask, RGB the art)
    // GetTexture by name, by lower-case name, then by property id; logs which spelling resolved
    static Texture ResolveTex(Material m, string slot, string phase, out string how)
    {
        how = "name";
        Texture t = null;
        try { t = m.GetTexture(slot); }
        catch (Exception e) { Append("skinmodes " + phase + " slot=" + slot + " GetTexture(name) FAIL " + e.Message); }
        if (t != null) return t;
        string lower = slot.ToLowerInvariant();
        if (lower != slot)
        {
            try { t = m.GetTexture(lower); } catch { }
            if (t != null) { how = "lower=" + lower; return t; }
        }
        try
        {
            int pid = Shader.PropertyToID(slot);
            if (pid != 0)
            {
                t = m.GetTexture(pid);
                if (t != null) { how = "id=" + pid; return t; }
            }
        }
        catch { }
        how = "none";
        return null;
    }

    static bool SkinWriteTex2D(Texture2D t, string slot, int value, int[] rect, string phase)
    {
        int id = 0, w = 0, h = 0;
        try { id = t.GetInstanceID(); w = t.width; h = t.height; } catch { }
        Color32[] px = null;
        try { px = t.GetPixels32(); }
        catch (Exception e)
        { Append("skinalpha " + phase + " slot=" + slot + " id=" + id + " GetPixels32 FAIL " + e.Message); return false; }
        if (px == null || px.Length == 0) { Append("skinalpha " + phase + " slot=" + slot + " noPixels"); return false; }
        double beforeA = MeanA(px);
        string region;
        int written = WriteAlphaRegion(px, w, rect, value, out region);
        try { t.SetPixels32(px); t.Apply(false, false); }
        catch (Exception e)
        { Append("skinalpha " + phase + " slot=" + slot + " SetPixels32/Apply FAIL " + e.Message); return false; }
        double afterA = -1;
        try { afterA = MeanA(t.GetPixels32()); } catch { afterA = MeanA(px); }
        Append("skinalpha " + phase + " slot=" + slot + " id=" + id + " size=" + w + "x" + h
            + " before=(meanA=" + F3(beforeA) + ") after=(meanA=" + F3(afterA) + ")"
            + " value=" + value + " written=" + written + " " + region + " applied");
        return true;
    }

    static bool SkinRgbRt(RenderTexture rt, string slot, Cmd c, string phase)
    {
        int id = 0, w = 0, h = 0;
        string fmt = "?";
        try { id = rt.GetInstanceID(); w = rt.width; h = rt.height; fmt = rt.format.ToString(); } catch { }
        if (w < 1 || h < 1) { Append("skinrgb " + phase + " slot=" + slot + " rt zeroSize"); return false; }
        string rerr, rhow;
        Texture2D cur = RtRead(rt, out rerr, out rhow);
        if (cur == null) { Append("skinrgb " + phase + " slot=" + slot + " rt readback FAIL " + rerr); return false; }
        Color32[] px = null;
        try { px = cur.GetPixels32(); }
        catch (Exception e) { Append("skinrgb " + phase + " slot=" + slot + " GetPixels32 FAIL " + e.Message); return false; }
        if (px == null || px.Length == 0) { Append("skinrgb " + phase + " slot=" + slot + " noPixels"); return false; }
        h = px.Length / w;
        int x0, y0, x1, y1;
        string region;
        RegionOf(c.skinRgbRect, w, h, out x0, out y0, out x1, out y1, out region);
        double bmr, bmg, bmb;
        MeanRGB(px, w, x0, y0, x1, y1, out bmr, out bmg, out bmb);
        byte cr = ToByte(c.skinR.Value), cg = ToByte(c.skinG.Value), cb = ToByte(c.skinB.Value);
        int vx = (x0 + x1) / 2, vy = (y0 + y1) / 2, vi = vy * w + vx;
        Color32 vB = (vi >= 0 && vi < px.Length) ? px[vi] : new Color32();
        int written = 0;
        for (int y = y0; y < y1; y++)
        {
            int rowBase = y * w;
            for (int x = x0; x < x1; x++)
            {
                int i = rowBase + x;
                if (i < 0 || i >= px.Length) continue;
                Color32 cc = px[i];
                cc.r = cr; cc.g = cg; cc.b = cb;
                px[i] = cc;
                written++;
            }
        }
        try { cur.SetPixels32(px); cur.Apply(false, false); }
        catch (Exception e) { Append("skinrgb " + phase + " slot=" + slot + " SetPixels32 FAIL " + e.Message); return false; }
        string whow = "none";
        try { Graphics.CopyTexture(cur, 0, 0, rt, 0, 0); whow = "copytexture"; }
        catch (Exception e1)
        {
            try { Graphics.Blit(cur, rt); whow = "blit"; }
            catch (Exception e2) { Append("skinrgb " + phase + " slot=" + slot + " write BACK FAIL copytexture: " + e1.Message + " / blit: " + e2.Message); return false; }
        }
        double amr = -1, amg = -1, amb = -1;
        Color32 vA = new Color32();
        try
        {
            string cerr;
            Texture2D chk = RtRead(rt, out cerr);
            if (chk != null)
            {
                Color32[] cp = chk.GetPixels32();
                MeanRGB(cp, w, x0, y0, x1, y1, out amr, out amg, out amb);
                if (cp != null && vi >= 0 && vi < cp.Length) vA = cp[vi];
            }
        }
        catch { }
        bool stuck = Math.Abs(vA.r - cr) <= 2 && Math.Abs(vA.g - cg) <= 2 && Math.Abs(vA.b - cb) <= 2;
        Append("skinrgb " + phase + " slot=" + slot + " id=" + id + " size=" + w + "x" + h + " fmt=RT:" + fmt
            + " color=(" + F3(c.skinR.Value) + "," + F3(c.skinG.Value) + "," + F3(c.skinB.Value) + ")"
            + " before=(" + F3(bmr) + "," + F3(bmg) + "," + F3(bmb) + ")"
            + " after=(" + F3(amr) + "," + F3(amg) + "," + F3(amb) + ")"
            + " verifyPx=(" + vx + "," + vy + ") bB=" + Px3(vB) + " aA=" + Px3(vA)
            + " written=" + written + " " + region + " read=" + rhow + " write=" + whow
            + " stuck=" + (stuck ? "1" : "0"));
        return true;
    }

    // paint the source face art into the RT: blit the bundle texture into a temp RT at the target
    // size (which also rescales it), read it back, restore the target alpha, then CopyTexture back
    static int IdOf(Texture t)
    {
        int id = 0;
        if (t == null) return 0;
        try { id = t.GetInstanceID(); } catch { }
        return id;
    }

    static Material[] MatsOf(Renderer r)
    {
        if (r == null) return new Material[0];
        try { var ms = r.sharedMaterials; if (ms != null) return ms; } catch { }
        return new Material[0];
    }

    // every face drawable, so a texture can be found on any of their materials
    static Renderer[] FaceRenderers(HumanFace face)
    {
        var list = new List<Renderer>(12);
        try { if (face.rendFace != null) list.Add(face.rendFace); } catch { }
        try { if (face.rendEyebrow != null) list.Add(face.rendEyebrow); } catch { }
        try { if (face.rendEyelineUp != null) list.Add(face.rendEyelineUp); } catch { }
        try { if (face.rendEyelineDown != null) list.Add(face.rendEyelineDown); } catch { }
        try { if (face.rendEyelid != null) list.Add(face.rendEyelid); } catch { }
        try
        {
            var eye = face.rendEye;
            if (eye != null) for (int i = 0; i < eye.Length; i++) if (eye[i] != null) list.Add(eye[i]);
        }
        catch { }
        try { if (face.rendTongueFace != null) list.Add(face.rendTongueFace); } catch { }
        try { if (face.rendTooth != null) list.Add(face.rendTooth); } catch { }
        try { if (face.rendDoubleTooth != null) list.Add(face.rendDoubleTooth); } catch { }
        return list.ToArray();
    }

    // first texture named exactly <name> among every loaded Texture2D; count is the scan size
    static Texture FindTexByName(string name, out string how, out int count)
    {
        how = "none";
        count = 0;
        try
        {
            var arr = Resources.FindObjectsOfTypeAll(Il2CppInterop.Runtime.Il2CppType.Of<Texture2D>());
            if (arr == null) return null;
            count = arr.Length;
            for (int i = 0; i < arr.Length; i++)
            {
                var o = arr[i];
                if (o == null) continue;
                var t2 = o.TryCast<Texture2D>();
                if (t2 == null) continue;
                string n = null;
                try { n = t2.name; } catch { }
                if (n == name) { how = "resources"; return t2; }
            }
        }
        catch (Exception e) { Append("skinpaint Resources scan FAIL " + e.Message); }
        return null;
    }

    // first material among the given renderers that declares <prop> and binds a non-identity texture
    static Texture PickMatTex(Renderer[] rs, string prop, int dstId, string phase)
    {
        for (int i = 0; i < rs.Length; i++)
        {
            Material[] mats = MatsOf(rs[i]);
            for (int j = 0; j < mats.Length; j++)
            {
                Material mm = mats[j];
                if (mm == null) continue;
                bool has = false;
                try { has = mm.HasProperty(prop); } catch { }
                if (!has) continue;
                Texture t = null;
                try { t = mm.GetTexture(prop); } catch { }
                if (t == null) continue;
                if (IdOf(t) == dstId)
                { Append("skinpaint " + phase + " src==dst skipped by=" + prop + " renderer[" + i + "] slot[" + j + "] id=" + dstId); continue; }
                return t;
            }
        }
        return null;
    }

    // paint the source face art into the RT: blit the bundle texture into a temp RT at the target
    // size (which also rescales it), read it back, restore the target alpha, then CopyTexture back.
    // Source resolution order: forced skinPaintSrc, then _Main_texture on rendFace mat[0], then
    // _Main_texture on any other face renderer material, then a Texture2D named cf_t_head.
    static float ClampMul(float f)
    {
        if (f < 0f) return 0f;
        if (f > 4f) return 4f;
        return f;
    }

    // skinMul=r,g,b or r,g,b:x0,y0,x1,y1 (per-channel factors, 0..4)
    // skinRestore=0|1|2 or capture|restore|none
    static int ParseRestoreMode(string raw)
    {
        string v = (Unquote(raw) ?? "").Trim();
        if (v.Length == 0) return 0;
        if (string.Equals(v, "none", StringComparison.OrdinalIgnoreCase)) return 0;
        if (string.Equals(v, "capture", StringComparison.OrdinalIgnoreCase)) return 1;
        if (string.Equals(v, "restore", StringComparison.OrdinalIgnoreCase)) return 2;
        int n;
        if (int.TryParse(v, NumberStyles.Integer, CultureInfo.InvariantCulture, out n)) return n < 0 ? 0 : (n > 2 ? 2 : n);
        Append("skinRestore bad value '" + v + "' (want 0|1|2|capture|restore)");
        return 0;
    }

    static void ParseSkinMul(Cmd c, string raw)
    {
        string v = Unquote(raw);
        if (v == null) v = "";
        v = v.Trim();
        if (v.Length == 0 || string.Equals(v, "none", StringComparison.OrdinalIgnoreCase))
        { c.skinMulR = null; c.skinMulRect = null; return; }
        int col = v.IndexOf(':');
        string rgb = col < 0 ? v : v.Substring(0, col).Trim();
        string[] parts = rgb.Split(',');
        if (parts.Length != 3)
        { Append("skinMul bad value '" + v + "' (want r,g,b or r,g,b:x0,y0,x1,y1)"); c.skinMulR = null; return; }
        float r, g, b;
        if (!float.TryParse(parts[0].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out r)
            || !float.TryParse(parts[1].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out g)
            || !float.TryParse(parts[2].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out b))
        { Append("skinMul bad factor '" + v + "'"); c.skinMulR = null; return; }
        c.skinMulR = ClampMul(r);
        c.skinMulG = ClampMul(g);
        c.skinMulB = ClampMul(b);
        if (col < 0) { c.skinMulRect = null; return; }
        string[] rc = v.Substring(col + 1).Split(',');
        if (rc.Length != 4) { Append("skinMul bad rect '" + v + "' (want r,g,b:x0,y0,x1,y1)"); c.skinMulR = null; return; }
        int[] rr = new int[4];
        for (int i = 0; i < 4; i++)
        {
            if (!int.TryParse(rc[i].Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out rr[i]))
            { Append("skinMul bad rect number '" + rc[i] + "' in '" + v + "'"); c.skinMulR = null; return; }
        }
        c.skinMulRect = rr;
    }

    // skinGain=r,g,b or r,g,b:x0,y0,x1,y1: pure per-pixel integer multiply, no shader, no blit
    // ---- eyeCol: colour writes on the LIVE eye materials (the game clones them and swaps the
    //      shader to lif_main_acs, so bundle-side colour edits never reach them) ----
    // ---- colour/float property sets shared by eyeCol and lashCol ----
    class EyeSet
    {
        public string prop;
        public float r, g, b, a;
        public bool hasA;
    }

    class TexSet
    {
        public string prop;
        public string path;
    }

    class LashFloat
    {
        public string prop;
        public float v;
    }

    static float Clamp01(float f)
    {
        if (f < 0f) return 0f;
        if (f > 1f) return 1f;
        return f;
    }

    // <tag>=_Prop=r,g,b[,a]  or  _P1=1,0,0,_P2=0,0,1 (also ; separated);
    // repeated keys <tag>1/<tag>2/... all feed the same list
    static void ParseColSets(List<EyeSet> list, string raw, string tag)
    {
        string v = Unquote(raw);
        if (v == null) v = "";
        v = v.Replace(';', ',').Trim();
        if (v.Length == 0) return;
        string[] tok = v.Split(',');
        EyeSet curSet = null;
        List<float> nums = null;
        for (int i = 0; i < tok.Length; i++)
        {
            string t = tok[i].Trim();
            if (t.Length == 0) continue;
            int eq = t.IndexOf('=');
            if (eq > 0)
            {
                if (curSet != null) AddColSet(list, curSet, nums, tag);
                curSet = new EyeSet();
                curSet.prop = t.Substring(0, eq).Trim();
                curSet.a = 1f;
                nums = new List<float>(4);
                string first = t.Substring(eq + 1).Trim();
                if (first.Length > 0)
                {
                    float f0;
                    if (float.TryParse(first, NumberStyles.Float, CultureInfo.InvariantCulture, out f0)) nums.Add(f0);
                    else Append(tag + " bad number '" + first + "'");
                }
                continue;
            }
            float fn;
            if (float.TryParse(t, NumberStyles.Float, CultureInfo.InvariantCulture, out fn))
            {
                if (nums == null) nums = new List<float>(4);
                nums.Add(fn);
            }
            else Append(tag + " bad token '" + t + "'");
        }
        if (curSet != null) AddColSet(list, curSet, nums, tag);
    }

    static void AddColSet(List<EyeSet> list, EyeSet s, List<float> nums, string tag)
    {
        if (s == null || s.prop == null || s.prop.Length == 0) { Append(tag + " bad value (empty property)"); return; }
        if (nums == null || nums.Count < 3)
        { Append(tag + " bad value prop=" + s.prop + " (want r,g,b[,a])"); return; }
        s.r = Clamp01(nums[0]);
        s.g = Clamp01(nums[1]);
        s.b = Clamp01(nums[2]);
        if (nums.Count >= 4) { s.a = Clamp01(nums[3]); s.hasA = true; }
        else { s.a = 1f; s.hasA = false; }
        list.Add(s);
    }

    // <tag>=_Prop=v  or  _P1=0.5;_P2=0.2 (also comma separated); repeated keys all accumulate
    // lashTex=_Prop=<png>;_Prop2=<png2> (repeatable, ; separated only so paths keep their commas)
    static void ParseTexSets(List<TexSet> list, string raw, string tag)
    {
        string v = Unquote(raw);
        if (v == null) v = "";
        v = v.Trim();
        if (v.Length == 0) return;
        string[] tok = v.Split(';');
        for (int i = 0; i < tok.Length; i++)
        {
            string t = tok[i].Trim();
            if (t.Length == 0) continue;
            int eq = t.IndexOf('=');
            if (eq <= 0) { Append(tag + " bad value '" + t + "' (want prop=<png>)"); continue; }
            string pn = t.Substring(0, eq).Trim();
            string ps = t.Substring(eq + 1).Trim().Trim('"');
            if (pn.Length == 0 || ps.Length == 0) { Append(tag + " bad value '" + t + "' (want prop=<png>)"); continue; }
            var ts = new TexSet();
            ts.prop = pn;
            ts.path = ps;
            list.Add(ts);
        }
    }

    static void ParseFloatSets(List<LashFloat> list, string raw, string tag)
    {
        string v = Unquote(raw);
        if (v == null) v = "";
        v = v.Replace(';', ',').Trim();
        if (v.Length == 0) return;
        string[] tok = v.Split(',');
        for (int i = 0; i < tok.Length; i++)
        {
            string t = tok[i].Trim();
            if (t.Length == 0) continue;
            int eq = t.IndexOf('=');
            if (eq <= 0) { Append(tag + " bad value '" + t + "' (want prop=v)"); continue; }
            string pn = t.Substring(0, eq).Trim();
            string vs = t.Substring(eq + 1).Trim();
            float fv;
            if (pn.Length == 0 || !float.TryParse(vs, NumberStyles.Float, CultureInfo.InvariantCulture, out fv))
            { Append(tag + " bad value '" + t + "' (want prop=v)"); continue; }
            var fs = new LashFloat();
            fs.prop = pn;
            fs.v = fv;
            list.Add(fs);
        }
    }

    // hair/body share the eye shader family: never let an eye colour land on them
    static bool IsHairMat(Material m)
    {
        if (m == null) return false;
        if (NameHas(MatName(m), "hair", "kami")) return true;
        return NameHas(ShaderName(m), "hair", null);
    }

    static void ApplyEyeCol(HumanCustom hc, Cmd c, string phase)
    {
        try
        {
            if (c.eyeCols == null || c.eyeCols.Count == 0) return;
            var hu = hc.Human;
            if (hu == null) { Append("eyecol " + phase + " no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("eyecol " + phase + " no face"); return; }
            UnityEngine.Object[] objs = null;
            try { objs = Resources.FindObjectsOfTypeAll(Il2CppInterop.Runtime.Il2CppType.Of<SkinnedMeshRenderer>()); }
            catch (Exception e) { Append("eyecol " + phase + " scan FAIL " + e.Message); return; }
            if (objs == null) { Append("eyecol " + phase + " scan null"); return; }
            string scope = (c.eyeColScope == null || c.eyeColScope.Length == 0) ? "hitomi" : c.eyeColScope;
            var seen = new HashSet<int>();
            int sets = 0, matsHit = 0, miss = 0, rends = 0, targets = 0, skipped = 0;
            for (int i = 0; i < objs.Length; i++)
            {
                var o = objs[i];
                if (o == null) continue;
                SkinnedMeshRenderer smr = null;
                try { smr = o.TryCast<SkinnedMeshRenderer>(); } catch { }
                if (smr == null) continue;
                string rn = null;
                try { rn = smr.name; } catch { }
                bool nameOk;
                if (scope == "all") nameOk = true;
                else if (scope == "eyes") nameOk = NameHas(rn, "hitomi", "eye");
                else nameOk = NameHas(rn, "hitomi", null);
                if (!nameOk) { skipped++; continue; }
                if (string.IsNullOrEmpty(rn)) rn = "<empty>";
                Material[] ms = MatsOf(smr);
                bool anyHere = false;
                for (int j = 0; j < ms.Length; j++)
                {
                    Material mm = ms[j];
                    if (mm == null) continue;
                    if (IsHairMat(mm)) { skipped++; continue; }
                    int mid = IdOfMat(mm);
                    if (!seen.Add(mid)) continue;
                    anyHere = true;
                    matsHit++;
                    targets++;
                    Append("eyecol target rend=" + rn + " mat=" + MatName(mm) + " id=" + mid
                        + " shader=" + ShaderName(mm) + " scope=" + scope);
                    for (int k = 0; k < c.eyeCols.Count; k++)
                    {
                        EyeSet s = c.eyeCols[k];
                        bool has = false;
                        try { has = mm.HasProperty(s.prop); } catch { }
                        if (!has) { Append("eyecol missing prop=" + s.prop + " mat=" + MatName(mm)); miss++; continue; }
                        Color b4 = new Color(-1f, -1f, -1f, -1f);
                        try { b4 = mm.GetColor(s.prop); } catch { }
                        float av = s.hasA ? s.a : b4.a;
                        Color na = new Color(s.r, s.g, s.b, av);
                        try { mm.SetColor(s.prop, na); }
                        catch (Exception e) { Append("eyecol set FAIL prop=" + s.prop + " id=" + mid + " " + e.Message); continue; }
                        Color af = new Color(-1f, -1f, -1f, -1f);
                        try { af = mm.GetColor(s.prop); } catch { }
                        Append("eyecol prop=" + s.prop + " rend=" + rn
                            + " before=(" + F3(b4.r) + "," + F3(b4.g) + "," + F3(b4.b) + "," + F3(b4.a) + ")"
                            + " after=(" + F3(af.r) + "," + F3(af.g) + "," + F3(af.b) + "," + F3(af.a) + ")"
                            + " id=" + mid + " mat=" + MatName(mm) + " phase=" + phase);
                        sets++;
                    }
                }
                if (anyHere) rends++;
            }
            Append("eyecol targets=" + targets + " skipped=" + skipped + " set=" + sets + " mats=" + matsHit
                + " missing=" + miss + " rends=" + rends + " scope=" + scope
                + " phase=" + phase + " src=" + c.outName);
        }
        catch (Exception e) { Append("eyecol " + phase + " FAIL " + e.Message); }
    }

    // ---- lashCol / lashFloat: writes on the LIVE lash materials. The live slots hold
    //      cf_eyelash_up_02 / cf_eyelash_dw_06, which are not in our bundle, so bundle-side
    //      recolouring never reaches them. Target: renderer names containing "eyeline". ----
    // ---- PNG binding, shared by lashTex and faceTex ----
    static readonly Dictionary<string, Texture2D> LashTexCache = new Dictionary<string, Texture2D>();
    static readonly Dictionary<string, Texture2D> FaceTexCache = new Dictionary<string, Texture2D>();

    // one texture per path, reused for the rest of the session; a command that no longer
    // references a path destroys its texture so nothing accumulates across shots
    static void PruneTexCache(Dictionary<string, Texture2D> cache, List<TexSet> sets, string tag)
    {
        var keep = new HashSet<string>();
        for (int i = 0; i < sets.Count; i++) if (sets[i].path != null) keep.Add(sets[i].path);
        var stale = new List<string>();
        foreach (var kv in cache) if (!keep.Contains(kv.Key)) stale.Add(kv.Key);
        for (int i = 0; i < stale.Count; i++)
        {
            Texture2D dead;
            if (cache.TryGetValue(stale[i], out dead) && dead != null)
            { try { UnityEngine.Object.Destroy(dead); } catch { } }
            cache.Remove(stale[i]);
            Append(tag + " prune png=" + stale[i]);
        }
    }

    static Texture2D LoadPngTex(Dictionary<string, Texture2D> cache, string path, out string err)
    {
        return LoadPngTex(cache, path, false, out err);
    }

    // linear=true for normal maps: the bundle's normal maps are linear, and an sRGB texture in that slot
    // shifts every channel by the gamma curve (measured: the whole cloth changes brightness).
    static Texture2D LoadPngTex(Dictionary<string, Texture2D> cache, string path, bool linear, out string err)
    {
        err = null;
        if (path == null || path.Length == 0) { err = "empty path"; return null; }
        string key = (linear ? "L:" : "S:") + path;
        Texture2D cached;
        if (cache.TryGetValue(key, out cached) && cached != null)
        {
            try { if (cached.width > 1 && cached.height > 1) return cached; } catch { }
        }
        try
        {
            if (!File.Exists(path)) { err = "no such file"; return null; }
            byte[] raw = File.ReadAllBytes(path);
            if (raw == null || raw.Length == 0) { err = "empty file"; return null; }
            Texture2D tex = new Texture2D(2, 2, TextureFormat.RGBA32, false, linear);
            bool ok = false;
            try { ok = ImageConversion.LoadImage(tex, raw); }
            catch (Exception e) { err = "LoadImage threw: " + e.Message; return null; }
            if (!ok) { err = "LoadImage returned false bytes=" + raw.Length; return null; }
            if (tex.width < 1 || tex.height < 1) { err = "decoded size " + tex.width + "x" + tex.height; return null; }
            try { tex.wrapMode = TextureWrapMode.Clamp; } catch { }
            try { tex.filterMode = FilterMode.Bilinear; } catch { }
            try { tex.name = "png_" + Path.GetFileNameWithoutExtension(path); } catch { }
            cache[key] = tex;
            return tex;
        }
        catch (Exception e) { err = e.Message; return null; }
    }

    // the face patch lives in this RenderTexture; a texture bind is what can knock it out
    const string RtSlot = "_Create_jm_main_skin_head";

    static Texture PickRtSlot(Material mm)
    {
        try
        {
            if (mm == null) return null;
            if (!mm.HasProperty(RtSlot)) return null;
            return mm.GetTexture(RtSlot);
        }
        catch { return null; }
    }

    static void LogRtSlot(Material mm, string tag, string phase, string when)
    {
        string mn = MatName(mm);
        int mid = IdOfMat(mm);
        bool has = false;
        try { has = mm.HasProperty(RtSlot); } catch { }
        if (!has) { Append(tag + " rtcheck " + when + " prop=" + RtSlot + " absent mat=" + mn + " matId=" + mid + " phase=" + phase); return; }
        Texture t = null;
        try { t = mm.GetTexture(RtSlot); } catch { }
        string on = "<null>";
        string ty = "null";
        int tid = 0, isRt = 0;
        if (t != null)
        {
            try { on = t.name; if (string.IsNullOrEmpty(on)) on = "<empty>"; } catch { }
            tid = IdOf(t);
            try
            {
                if (t.TryCast<RenderTexture>() != null) { ty = "RenderTexture"; isRt = 1; }
                else if (t.TryCast<Texture2D>() != null) ty = "Texture2D";
                else ty = "Texture";
            }
            catch { }
        }
        Append(tag + " rtcheck " + when + " prop=" + RtSlot + " obj=" + on + " type=" + ty
            + " id=" + tid + " isRT=" + isRt + " mat=" + mn + " matId=" + mid + " phase=" + phase);
    }

    // every shader property as a string, so a write can be diffed against the whole material
    // state; reading it all is the only way to see what a SetColor/SetTexture disturbed
    static void SnapMat(Material mm, Dictionary<string, string> snap)
    {
        try
        {
            Shader sh = mm.shader;
            if (sh == null) return;
            int cnt = sh.GetPropertyCount();
            for (int i = 0; i < cnt; i++)
            {
                string pn = null;
                UnityEngine.Rendering.ShaderPropertyType pt = UnityEngine.Rendering.ShaderPropertyType.Float;
                try { pn = sh.GetPropertyName(i); pt = sh.GetPropertyType(i); } catch { continue; }
                if (pn == null || pn.Length == 0) continue;
                snap[pn] = PropText(mm, pn, pt);
            }
        }
        catch (Exception e) { Append("matdiff snapshot FAIL " + e.Message); }
    }

    static string PropText(Material mm, string pn, UnityEngine.Rendering.ShaderPropertyType pt)
    {
        try
        {
            if (pt == UnityEngine.Rendering.ShaderPropertyType.Texture)
            {
                Texture t = mm.GetTexture(pn);
                if (t == null) return "tex:<null>";
                string tn = null;
                try { tn = t.name; } catch { }
                if (string.IsNullOrEmpty(tn)) tn = "<empty>";
                return "tex:" + tn + "#" + IdOf(t);
            }
            if (pt == UnityEngine.Rendering.ShaderPropertyType.Color)
            {
                Color cc = mm.GetColor(pn);
                return "rgba(" + F3(cc.r) + "," + F3(cc.g) + "," + F3(cc.b) + "," + F3(cc.a) + ")";
            }
            if (pt == UnityEngine.Rendering.ShaderPropertyType.Vector)
            {
                Vector4 vv = mm.GetVector(pn);
                return "v(" + F3(vv.x) + "," + F3(vv.y) + "," + F3(vv.z) + "," + F3(vv.w) + ")";
            }
            return "f(" + F3(mm.GetFloat(pn)) + ")";
        }
        catch (Exception e) { return "err:" + e.Message; }
    }

    // logs EVERY property whose value moved, not just the ones we set: a SetColor that also
    // rebinds a texture or flips a keyword shows up here
    static void DiffMat(Material mm, Dictionary<string, string> snap, string tag)
    {
        try
        {
            if (snap == null || snap.Count == 0) return;
            Shader sh = mm.shader;
            string mn = MatName(mm);
            int mid = IdOfMat(mm);
            int changed = 0, total = 0;
            for (int i = 0; i < sh.GetPropertyCount(); i++)
            {
                string pn = null;
                UnityEngine.Rendering.ShaderPropertyType pt = UnityEngine.Rendering.ShaderPropertyType.Float;
                try { pn = sh.GetPropertyName(i); pt = sh.GetPropertyType(i); } catch { continue; }
                if (pn == null || pn.Length == 0) continue;
                string before;
                if (!snap.TryGetValue(pn, out before)) continue;
                total++;
                string after = PropText(mm, pn, pt);
                if (after == before) continue;
                changed++;
                Append(tag + "diff prop=" + pn + " type=" + pt.ToString() + " before=" + before
                    + " after=" + after + " mat=" + mn + " id=" + mid + " idx=" + i);
            }
            Append(tag + "diff changed=" + changed + " of=" + total + " mat=" + mn + " id=" + mid);
        }
        catch (Exception e) { Append(tag + "diff FAIL " + e.Message); }
    }

    // ---- the one implementation both lash* and face* go through ----
    static void ApplyPropSets(string targetTag, List<Renderer> rends, Cmd c, string phase, string scopeNote,
        string colTag, List<EyeSet> cols, string fltTag, List<LashFloat> flts,
        string texTag, List<TexSet> texs, Dictionary<string, Texture2D> texCache)
    {
        bool wantCol = cols != null && cols.Count > 0;
        bool wantFlt = flts != null && flts.Count > 0;
        bool wantTex = texs != null && texs.Count > 0;
        if (!wantCol && !wantFlt && !wantTex) return;
        if (wantTex) PruneTexCache(texCache, texs, texTag);
        try
        {
            var mats = new List<Material>(4);
            var matRend = new List<string>(4);
            var seen = new HashSet<int>();
            for (int i = 0; i < rends.Count; i++)
            {
                if (rends[i] == null) continue;
                string rn = null;
                try { rn = rends[i].name; } catch { }
                if (string.IsNullOrEmpty(rn)) rn = "<empty>";
                Material[] ms = MatsOf(rends[i]);
                for (int j = 0; j < ms.Length; j++)
                {
                    Material mm = ms[j];
                    if (mm == null) continue;
                    int mid = IdOfMat(mm);
                    if (!seen.Add(mid)) continue;
                    mats.Add(mm);
                    matRend.Add(rn);
                }
            }
            Append(targetTag + " target src=ref rends=" + rends.Count + " mats=" + mats.Count
                + " scope=" + scopeNote + " phase=" + phase + " out=" + c.outName);

            int cTargets = 0, cSets = 0, cMiss = 0, fTargets = 0, fSets = 0, fMiss = 0;
            int tTargets = 0, tSets = 0, tMiss = 0, tFail = 0;
            for (int mi = 0; mi < mats.Count; mi++)
            {
                Material mm = mats[mi];
                string rn = matRend[mi];
                int mid = IdOfMat(mm);
                bool head = true;
                var snap = new Dictionary<string, string>();
                SnapMat(mm, snap);
                Texture rtKeep = PickRtSlot(mm);
                if (wantTex) LogRtSlot(mm, targetTag, phase, "before");
                if (wantCol)
                {
                    cTargets++;
                    head = false;
                    Append(colTag + " target rend=" + rn + " mat=" + MatName(mm) + " id=" + mid
                        + " shader=" + ShaderName(mm) + " phase=" + phase);
                    for (int k = 0; k < cols.Count; k++)
                    {
                        EyeSet s = cols[k];
                        bool has = false;
                        try { has = mm.HasProperty(s.prop); } catch { }
                        if (!has) { Append(colTag + " missing prop=" + s.prop + " mat=" + MatName(mm)); cMiss++; continue; }
                        Color b4 = new Color(-1f, -1f, -1f, -1f);
                        try { b4 = mm.GetColor(s.prop); } catch { }
                        float av = s.hasA ? s.a : b4.a;
                        Color na = new Color(s.r, s.g, s.b, av);
                        try { mm.SetColor(s.prop, na); }
                        catch (Exception e) { Append(colTag + " set FAIL prop=" + s.prop + " id=" + mid + " " + e.Message); continue; }
                        Color af = new Color(-1f, -1f, -1f, -1f);
                        try { af = mm.GetColor(s.prop); } catch { }
                        Append(colTag + " prop=" + s.prop
                            + " before=(" + F3(b4.r) + "," + F3(b4.g) + "," + F3(b4.b) + "," + F3(b4.a) + ")"
                            + " after=(" + F3(af.r) + "," + F3(af.g) + "," + F3(af.b) + "," + F3(af.a) + ")"
                            + " id=" + mid + " mat=" + MatName(mm) + " phase=" + phase);
                        cSets++;
                    }
                }
                if (wantFlt)
                {
                    fTargets++;
                    if (head)
                    {
                        head = false;
                        Append(fltTag + " target rend=" + rn + " mat=" + MatName(mm) + " id=" + mid
                            + " shader=" + ShaderName(mm) + " phase=" + phase);
                    }
                    for (int k = 0; k < flts.Count; k++)
                    {
                        LashFloat s = flts[k];
                        bool has = false;
                        try { has = mm.HasProperty(s.prop); } catch { }
                        if (!has) { Append(fltTag + " missing prop=" + s.prop + " mat=" + MatName(mm)); fMiss++; continue; }
                        float b4 = 0f;
                        try { b4 = mm.GetFloat(s.prop); } catch { }
                        try { mm.SetFloat(s.prop, s.v); }
                        catch (Exception e) { Append(fltTag + " set FAIL prop=" + s.prop + " id=" + mid + " " + e.Message); continue; }
                        float af = 0f;
                        try { af = mm.GetFloat(s.prop); } catch { }
                        Append(fltTag + " prop=" + s.prop + " before=" + F3(b4) + " after=" + F3(af)
                            + " id=" + mid + " mat=" + MatName(mm) + " phase=" + phase);
                        fSets++;
                    }
                }
                if (wantTex)
                {
                    tTargets++;
                    if (head)
                    {
                        head = false;
                        Append(texTag + " target rend=" + rn + " mat=" + MatName(mm) + " id=" + mid
                            + " shader=" + ShaderName(mm) + " phase=" + phase);
                    }
                    for (int k = 0; k < texs.Count; k++)
                    {
                        TexSet s = texs[k];
                        bool has = false;
                        try { has = mm.HasProperty(s.prop); } catch { }
                        if (!has) { Append(texTag + " missing prop=" + s.prop + " mat=" + MatName(mm)); tMiss++; continue; }
                        string prevName = "<null>";
                        try
                        {
                            Texture pv = mm.GetTexture(s.prop);
                            if (pv != null) { prevName = pv.name; if (string.IsNullOrEmpty(prevName)) prevName = "<empty>"; }
                        }
                        catch { }
                        string terr;
                        Texture2D nt = LoadPngTex(texCache, s.path, out terr);
                        if (nt == null)
                        { Append(texTag + " FAIL prop=" + s.prop + " png=" + s.path + " " + terr); tFail++; continue; }
                        bool ok = false;
                        try { mm.SetTexture(s.prop, nt); ok = true; }
                        catch (Exception e) { Append(texTag + " FAIL prop=" + s.prop + " png=" + s.path + " " + e.Message); tFail++; continue; }
                        string afterName = "<null>";
                        try
                        {
                            Texture av = mm.GetTexture(s.prop);
                            if (av != null) { afterName = av.name; if (string.IsNullOrEmpty(afterName)) afterName = "<empty>"; }
                        }
                        catch { }
                        int fw2 = 0, fh2 = 0;
                        try
                        {
                            if (mm.HasProperty("_Main_texture"))
                            {
                                Texture ft2 = mm.GetTexture("_Main_texture");
                                if (ft2 != null) { fw2 = ft2.width; fh2 = ft2.height; }
                            }
                        }
                        catch { }
                        if (fw2 > 0 && (nt.width != fw2 || nt.height != fh2))
                            Append(texTag + " sizewarn prop=" + s.prop + " tex=" + nt.width + "x" + nt.height
                                + " face=" + fw2 + "x" + fh2 + " -> overlay is stretched over the whole face UV"
                                + " (neutral filler needed outside the target region) mat=" + MatName(mm));
                        string objName = null;
                        try { objName = nt.name; } catch { }
                        if (string.IsNullOrEmpty(objName)) objName = "<empty>";
                        Append(texTag + " prop=" + s.prop + " png=" + s.path + " size=" + nt.width + "x" + nt.height
                            + " obj=" + objName + " id=" + IdOf(nt) + " mat=" + MatName(mm)
                            + " before=" + prevName + " after=" + afterName + " ok=" + ok);
                        tSets++;
                    }
                }
                DiffMat(mm, snap, targetTag);
                if (wantTex)
                {
                    LogRtSlot(mm, targetTag, phase, "after");
                    Texture nowRt = PickRtSlot(mm);
                    if (rtKeep != null && IdOf(nowRt) != IdOf(rtKeep))
                    {
                        bool back = false;
                        try { mm.SetTexture(RtSlot, rtKeep); back = true; }
                        catch (Exception e) { Append(targetTag + " rtrestore FAIL " + e.Message); }
                        string kn = "<null>";
                        try { kn = rtKeep.name; if (string.IsNullOrEmpty(kn)) kn = "<empty>"; } catch { }
                        Append(targetTag + " rtrestore prop=" + RtSlot + " to=" + kn + " id=" + IdOf(rtKeep)
                            + " ok=" + back + " mat=" + MatName(mm) + " matId=" + IdOfMat(mm) + " phase=" + phase);
                        LogRtSlot(mm, targetTag, phase, "restored");
                    }
                }
            }
            if (wantCol)
                Append(colTag + " targets=" + cTargets + " set=" + cSets + " missing=" + cMiss
                    + " rends=" + rends.Count + " phase=" + phase + " src=" + c.outName);
            if (wantFlt)
                Append(fltTag + " targets=" + fTargets + " set=" + fSets + " missing=" + fMiss
                    + " rends=" + rends.Count + " phase=" + phase + " src=" + c.outName);
            if (wantTex)
                Append(texTag + " set=" + tSets + " mats=" + tTargets + " missing=" + tMiss + " failed=" + tFail
                    + " rends=" + rends.Count + " phase=" + phase + " src=" + c.outName);
        }
        catch (Exception e) { Append(colTag + " " + phase + " FAIL " + e.Message); }
    }

    // lash: the live lash renderers the plugin already holds; a name scan only if those are null
    static void ApplyLashProps(HumanCustom hc, Cmd c, string phase)
    {
        bool wantCol = c.lashCols != null && c.lashCols.Count > 0;
        bool wantFlt = c.lashFloats != null && c.lashFloats.Count > 0;
        bool wantTex = c.lashTexs != null && c.lashTexs.Count > 0;
        if (!wantCol && !wantFlt && !wantTex) return;
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("lashcol " + phase + " no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("lashcol " + phase + " no face"); return; }
            var rends = new List<Renderer>(4);
            try { if (face.rendEyelineUp != null) rends.Add(face.rendEyelineUp); } catch { }
            try { if (face.rendEyelineDown != null) rends.Add(face.rendEyelineDown); } catch { }
            string how = "ref";
            if (rends.Count == 0)
            {
                how = "scan";
                UnityEngine.Object[] objs = null;
                try { objs = Resources.FindObjectsOfTypeAll(Il2CppInterop.Runtime.Il2CppType.Of<SkinnedMeshRenderer>()); }
                catch (Exception e) { Append("lashcol " + phase + " scan FAIL " + e.Message); }
                if (objs != null)
                {
                    for (int i = 0; i < objs.Length; i++)
                    {
                        var o = objs[i];
                        if (o == null) continue;
                        SkinnedMeshRenderer s2 = null;
                        try { s2 = o.TryCast<SkinnedMeshRenderer>(); } catch { }
                        if (s2 == null) continue;
                        string n2 = null;
                        try { n2 = s2.name; } catch { }
                        if (!NameHas(n2, "eyeline", "lash")) continue;
                        rends.Add(s2);
                    }
                }
            }
            ApplyPropSets("lash", rends, c, phase, how,
                "lashcol", c.lashCols, "lashfloat", c.lashFloats, "lashtex", c.lashTexs, LashTexCache);
        }
        catch (Exception e) { Append("lashcol " + phase + " FAIL " + e.Message); }
    }

    // face: rendFace for scope=face, every face drawable for scope=all
    static void ApplyFaceProps(HumanCustom hc, Cmd c, string phase)
    {
        bool wantCol = c.faceCols != null && c.faceCols.Count > 0;
        bool wantFlt = c.faceFloats != null && c.faceFloats.Count > 0;
        bool wantTex = c.faceTexs != null && c.faceTexs.Count > 0;
        if (!wantCol && !wantFlt && !wantTex) return;
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("facecol " + phase + " no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("facecol " + phase + " no face"); return; }
            string scope = (c.faceColScope == null || c.faceColScope.Length == 0) ? "face" : c.faceColScope;
            var rends = new List<Renderer>(12);
            if (scope == "all")
            {
                Renderer[] all = FaceRenderers(face);
                for (int i = 0; i < all.Length; i++) if (all[i] != null) rends.Add(all[i]);
            }
            else
            {
                try { if (face.rendFace != null) rends.Add(face.rendFace); } catch { }
            }
            ApplyPropSets("face", rends, c, phase, scope,
                "facecol", c.faceCols, "facefloat", c.faceFloats, "facetex", c.faceTexs, FaceTexCache);
        }
        catch (Exception e) { Append("facecol " + phase + " FAIL " + e.Message); }
    }

    // ---- facedump: every property the face material exposes, with its type. Nothing filtered:
    //      the point is to pick from the real list instead of guessing among hundreds.
    static void DumpFaceProps(Material mm, string rendName, int slot)
    {
        string mn = MatName(mm), sn = ShaderName(mm);
        int mid = IdOfMat(mm);
        Shader sh = null;
        int cnt = 0;
        try { sh = mm.shader; if (sh != null) cnt = sh.GetPropertyCount(); } catch { }
        Append("facedump mat=" + mn + " shader=" + sn + " rend=" + rendName + " slot=" + slot
            + " id=" + mid + " props=" + cnt);
        for (int i = 0; i < cnt; i++)
        {
            string pn = null;
            UnityEngine.Rendering.ShaderPropertyType pt = UnityEngine.Rendering.ShaderPropertyType.Float;
            try { pn = sh.GetPropertyName(i); pt = sh.GetPropertyType(i); } catch { continue; }
            if (pn == null) continue;
            string tn = pt.ToString();
            if (pt == UnityEngine.Rendering.ShaderPropertyType.Texture)
            {
                Texture t = null;
                try { t = mm.GetTexture(pn); } catch { }
                if (t == null)
                {
                    Append("facedump prop=" + pn + " type=" + tn + " tex=<null> tid=0 size=0x0 fmt=- isRT=0"
                        + " mat=" + mn + " id=" + mid + " idx=" + i);
                    continue;
                }
                string on = null;
                try { on = t.name; } catch { }
                if (string.IsNullOrEmpty(on)) on = "<empty>";
                int tw = 0, th = 0;
                try { tw = t.width; th = t.height; } catch { }
                string tf = "?";
                int isRt = 0;
                try
                {
                    RenderTexture rt = t.TryCast<RenderTexture>();
                    if (rt != null) { isRt = 1; tf = rt.format.ToString(); }
                    else
                    {
                        Texture2D t2 = t.TryCast<Texture2D>();
                        if (t2 != null) tf = t2.format.ToString();
                    }
                }
                catch { }
                Append("facedump prop=" + pn + " type=" + tn + " tex=" + on + " tid=" + IdOf(t)
                    + " size=" + tw + "x" + th + " fmt=" + tf + " isRT=" + isRt + " obj=" + TexTypeName(t)
                    + " mat=" + mn + " id=" + mid + " idx=" + i);
            }
            else if (pt == UnityEngine.Rendering.ShaderPropertyType.Color)
            {
                Color cc;
                try { cc = mm.GetColor(pn); } catch { continue; }
                Append("facedump prop=" + pn + " type=" + tn + " rgba=(" + F3(cc.r) + "," + F3(cc.g) + "," + F3(cc.b) + "," + F3(cc.a) + ")"
                    + " mat=" + mn + " id=" + mid + " idx=" + i);
            }
            else if (pt == UnityEngine.Rendering.ShaderPropertyType.Vector)
            {
                Vector4 vv;
                try { vv = mm.GetVector(pn); } catch { continue; }
                Append("facedump prop=" + pn + " type=" + tn + " v=(" + F3(vv.x) + "," + F3(vv.y) + "," + F3(vv.z) + "," + F3(vv.w) + ")"
                    + " mat=" + mn + " id=" + mid + " idx=" + i);
            }
            else
            {
                float fv;
                try { fv = mm.GetFloat(pn); } catch { continue; }
                Append("facedump prop=" + pn + " type=" + tn + " v=" + F3(fv) + " mat=" + mn + " id=" + mid + " idx=" + i);
            }
        }
        string ks = "";
        try
        {
            var kws = mm.shaderKeywords;
            if (kws != null) for (int i = 0; i < kws.Length; i++)
                {
                    string k = kws[i];
                    if (string.IsNullOrEmpty(k)) continue;
                    ks += (ks.Length == 0 ? "" : ",") + k;
                }
        }
        catch { }
        string ts = "absent";
        try { if (mm.HasProperty("_TypeSelect")) ts = F3(mm.GetFloat("_TypeSelect")); } catch { }
        Append("facedump keywords keystring=" + (ks.Length == 0 ? "<none>" : ks) + " _TypeSelect=" + ts
            + " mat=" + mn + " id=" + mid);
    }

    static void FaceDump(HumanCustom hc, Cmd c)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("facedump no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("facedump no face"); return; }
            string scope = (c.faceDumpScope == null || c.faceDumpScope.Length == 0) ? "face" : c.faceDumpScope;
            var rends = new List<Renderer>(12);
            if (scope == "all")
            {
                Renderer[] all = FaceRenderers(face);
                for (int i = 0; i < all.Length; i++) if (all[i] != null) rends.Add(all[i]);
            }
            else
            {
                try { if (face.rendFace != null) rends.Add(face.rendFace); } catch { }
            }
            Append("facedump scan scope=" + scope + " rends=" + rends.Count + " src=" + c.outName);
            var seen = new HashSet<int>();
            int mats = 0, capped = 0;
            for (int i = 0; i < rends.Count; i++)
            {
                string rn = null;
                try { rn = rends[i].name; } catch { }
                if (string.IsNullOrEmpty(rn)) rn = "<empty>";
                Material[] ms = MatsOf(rends[i]);
                for (int j = 0; j < ms.Length; j++)
                {
                    Material mm = ms[j];
                    if (mm == null) continue;
                    int mid = IdOfMat(mm);
                    if (!seen.Add(mid)) continue;
                    if (mats >= 40) { capped++; continue; }
                    mats++;
                    DumpFaceProps(mm, rn, j);
                }
            }
            Append("facedump done mats=" + mats + " capped=" + capped + " scope=" + scope + " src=" + c.outName);
        }
        catch (Exception e) { Append("facedump FAIL " + e.Message); }
    }

    // ---- facenoop: write every named property back to the value it already has. If this alone
    //      destroys the patch, "any write breaks it"; if it does not, only real changes do. ----
    static void FaceNoop(HumanCustom hc, Cmd c)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("facenoop no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("facenoop no face"); return; }
            string scope = (c.faceColScope == null || c.faceColScope.Length == 0) ? "face" : c.faceColScope;
            var rends = new List<Renderer>(12);
            if (scope == "all")
            {
                Renderer[] all = FaceRenderers(face);
                for (int i = 0; i < all.Length; i++) if (all[i] != null) rends.Add(all[i]);
            }
            else
            {
                try { if (face.rendFace != null) rends.Add(face.rendFace); } catch { }
            }
            Append("facenoop scan scope=" + scope + " rends=" + rends.Count + " src=" + c.outName);
            var seen = new HashSet<int>();
            int mats = 0, writes = 0;
            for (int i = 0; i < rends.Count; i++)
            {
                Material[] ms = MatsOf(rends[i]);
                for (int j = 0; j < ms.Length; j++)
                {
                    Material mm = ms[j];
                    if (mm == null) continue;
                    int mid = IdOfMat(mm);
                    if (!seen.Add(mid)) continue;
                    mats++;
                    if (c.faceCols != null)
                        for (int k = 0; k < c.faceCols.Count; k++)
                        {
                            EyeSet s = c.faceCols[k];
                            bool has = false;
                            try { has = mm.HasProperty(s.prop); } catch { }
                            if (!has) { Append("facenoop missing prop=" + s.prop + " mat=" + MatName(mm)); continue; }
                            Color cur;
                            try { cur = mm.GetColor(s.prop); } catch { continue; }
                            try { mm.SetColor(s.prop, cur); writes++; }
                            catch (Exception e) { Append("facenoop FAIL prop=" + s.prop + " " + e.Message); continue; }
                            Append("facenoop prop=" + s.prop + " kind=col v=(" + F3(cur.r) + "," + F3(cur.g) + "," + F3(cur.b) + "," + F3(cur.a) + ")"
                                + " id=" + mid + " mat=" + MatName(mm));
                        }
                    if (c.faceFloats != null)
                        for (int k = 0; k < c.faceFloats.Count; k++)
                        {
                            LashFloat s = c.faceFloats[k];
                            bool has = false;
                            try { has = mm.HasProperty(s.prop); } catch { }
                            if (!has) { Append("facenoop missing prop=" + s.prop + " mat=" + MatName(mm)); continue; }
                            float cur;
                            try { cur = mm.GetFloat(s.prop); } catch { continue; }
                            try { mm.SetFloat(s.prop, cur); writes++; }
                            catch (Exception e) { Append("facenoop FAIL prop=" + s.prop + " " + e.Message); continue; }
                            Append("facenoop prop=" + s.prop + " kind=flt v=" + F3(cur) + " id=" + mid + " mat=" + MatName(mm));
                        }
                    if (c.faceTexs != null)
                        for (int k = 0; k < c.faceTexs.Count; k++)
                        {
                            TexSet s = c.faceTexs[k];
                            bool has = false;
                            try { has = mm.HasProperty(s.prop); } catch { }
                            if (!has) { Append("facenoop missing prop=" + s.prop + " mat=" + MatName(mm)); continue; }
                            Texture cur = null;
                            try { cur = mm.GetTexture(s.prop); } catch { }
                            string cn = "null";
                            try { if (cur != null) { cn = cur.name; if (string.IsNullOrEmpty(cn)) cn = "<empty>"; } } catch { }
                            try { mm.SetTexture(s.prop, cur); writes++; }
                            catch (Exception e) { Append("facenoop FAIL prop=" + s.prop + " " + e.Message); continue; }
                            Append("facenoop prop=" + s.prop + " kind=tex tex=" + cn + " id=" + mid + " mat=" + MatName(mm));
                        }
                }
            }
            Append("facenoop done mats=" + mats + " writes=" + writes + " scope=" + scope + " src=" + c.outName);
        }
        catch (Exception e) { Append("facenoop FAIL " + e.Message); }
    }

    // ---- facerepaint: the material writes happen last in our order, so if touching the face
    //      material makes the game re-bake the skin RT, the paint has to be laid down again
    //      after them. Restores from the cached baseline first, so this never compounds. ----
    static void FaceRepaint(HumanCustom hc, Cmd c, string tag)
    {
        try
        {
            Append(tag + " start restore=" + c.skinRestore + " paint=" + c.skinPaint + " src=" + c.outName);
            if (!SkinAnyMode(c)) { Append(tag + " skip (no skin mode active)"); return; }
            if (c.skinRestore != 2)
                Append(tag + " warn restore=" + c.skinRestore
                    + " -> no cached baseline; absolute paint/mul applies to the already painted RT");
            ApplySkinAlpha(hc, c, "repaint");
            Append(tag + " done src=" + c.outName);
        }
        catch (Exception e) { Append(tag + " FAIL " + e.Message); }
    }

    // only meaningful for a faceTex shot: the texture bind is the step that disturbs the material
    static void FaceTexRepaint(HumanCustom hc, Cmd c)
    {
        if (c.faceTexs == null || c.faceTexs.Count == 0)
        { Append("facetexrepaint skip (no faceTex in this cmd)"); return; }
        FaceRepaint(hc, c, "facetexrepaint");
    }

    static void ParseSkinGain(Cmd c, string raw)
    {
        string v = Unquote(raw);
        if (v == null) v = "";
        v = v.Trim();
        if (v.Length == 0 || string.Equals(v, "none", StringComparison.OrdinalIgnoreCase))
        { c.skinGainR = null; c.skinGainRect = null; return; }
        int col = v.IndexOf(':');
        string rgb = col < 0 ? v : v.Substring(0, col).Trim();
        string[] parts = rgb.Split(',');
        if (parts.Length != 3)
        { Append("skinGain bad value '" + v + "' (want r,g,b or r,g,b:x0,y0,x1,y1)"); c.skinGainR = null; return; }
        float r, g, b;
        if (!float.TryParse(parts[0].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out r)
            || !float.TryParse(parts[1].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out g)
            || !float.TryParse(parts[2].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out b))
        { Append("skinGain bad factor '" + v + "'"); c.skinGainR = null; return; }
        c.skinGainR = ClampMul(r);
        c.skinGainG = ClampMul(g);
        c.skinGainB = ClampMul(b);
        if (col < 0) { c.skinGainRect = null; return; }
        string[] rc = v.Substring(col + 1).Split(',');
        if (rc.Length != 4) { Append("skinGain bad rect '" + v + "' (want r,g,b:x0,y0,x1,y1)"); c.skinGainR = null; return; }
        int[] rr = new int[4];
        for (int i = 0; i < 4; i++)
        {
            if (!int.TryParse(rc[i].Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out rr[i]))
            { Append("skinGain bad rect number '" + rc[i] + "' in '" + v + "'"); c.skinGainR = null; return; }
        }
        c.skinGainRect = rr;
    }

    // 16x16 mid-tone patch inside the region, clamped to the region
    static void PatchOf(int w, int h, int x0, int y0, int x1, int y1, out int px0, out int py0, out int px1, out int py1)
    {
        px0 = x0; py0 = y0; px1 = x1; py1 = y1;
        if (w < 1 || h < 1) return;
        int cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
        int a = cx - 8, b = cx + 8, c2 = cy - 8, d = cy + 8;
        if (a < x0) { a = x0; b = x0 + 16; }
        if (c2 < y0) { c2 = y0; d = y0 + 16; }
        if (b > x1) { b = x1; a = x1 - 16; }
        if (d > y1) { d = y1; c2 = y1 - 16; }
        if (a < x0) a = x0;
        if (c2 < y0) c2 = y0;
        if (b > x1) b = x1;
        if (d > y1) d = y1;
        px0 = a; py0 = c2; px1 = b; py1 = d;
    }

    // integer per-channel gain: value * milli / 1000, clamped, alpha untouched
    static bool SkinGainRt(RenderTexture rt, string slot, Cmd c, string phase)
    {
        int id = 0, w = 0, h = 0;
        string fmt = "?";
        try { id = rt.GetInstanceID(); w = rt.width; h = rt.height; fmt = rt.format.ToString(); } catch { }
        if (w < 1 || h < 1) { Append("skingain " + phase + " slot=" + slot + " rt zeroSize"); return false; }
        string rerr, rhow;
        Texture2D cur = RtRead(rt, out rerr, out rhow);
        if (cur == null) { Append("skingain " + phase + " slot=" + slot + " rt readback FAIL " + rerr); return false; }
        Color32[] px = null;
        try { px = cur.GetPixels32(); }
        catch (Exception e) { Append("skingain " + phase + " slot=" + slot + " GetPixels32 FAIL " + e.Message); return false; }
        if (px == null || px.Length == 0) { Append("skingain " + phase + " slot=" + slot + " noPixels"); return false; }
        h = px.Length / w;
        int x0, y0, x1, y1;
        string region;
        RegionOf(c.skinGainRect, w, h, out x0, out y0, out x1, out y1, out region);
        int mr = (int)(c.skinGainR.Value * 1000f + 0.5f);
        int mg = (int)(c.skinGainG.Value * 1000f + 0.5f);
        int mb = (int)(c.skinGainB.Value * 1000f + 0.5f);
        double bmr, bmg, bmb;
        MeanRGB(px, w, x0, y0, x1, y1, out bmr, out bmg, out bmb);
        int qx0, qy0, qx1, qy1;
        PatchOf(w, h, x0, y0, x1, y1, out qx0, out qy0, out qx1, out qy1);
        double pmr, pmg, pmb;
        MeanRGB(px, w, qx0, qy0, qx1, qy1, out pmr, out pmg, out pmb);
        int vx = (x0 + x1) / 2, vy = (y0 + y1) / 2, vi = vy * w + vx;
        Color32 vB = (vi >= 0 && vi < px.Length) ? px[vi] : new Color32();
        int touched = 0;
        for (int y = y0; y < y1; y++)
        {
            int rowBase = y * w;
            for (int x = x0; x < x1; x++)
            {
                int i = rowBase + x;
                if (i < 0 || i >= px.Length) continue;
                Color32 cc = px[i];
                int nr = (cc.r * mr) / 1000;
                int ng = (cc.g * mg) / 1000;
                int nb = (cc.b * mb) / 1000;
                cc.r = (byte)(nr < 0 ? 0 : (nr > 255 ? 255 : nr));
                cc.g = (byte)(ng < 0 ? 0 : (ng > 255 ? 255 : ng));
                cc.b = (byte)(nb < 0 ? 0 : (nb > 255 ? 255 : nb));
                px[i] = cc;
                touched++;
            }
        }
        double wmr = pmr * mr / 1000.0, wmg = pmg * mg / 1000.0, wmb = pmb * mb / 1000.0;
        try { cur.SetPixels32(px); cur.Apply(false, false); }
        catch (Exception e) { Append("skingain " + phase + " slot=" + slot + " SetPixels32 FAIL " + e.Message); return false; }
        string whow = "none";
        try { Graphics.CopyTexture(cur, 0, 0, rt, 0, 0); whow = "copytexture"; }
        catch (Exception e1)
        {
            try { Graphics.Blit(cur, rt); whow = "blit"; }
            catch (Exception e2) { Append("skingain " + phase + " slot=" + slot + " write BACK FAIL copytexture: " + e1.Message + " / blit: " + e2.Message); return false; }
        }
        double amr = -1, amg = -1, amb = -1;
        Color32 vA = new Color32();
        double qmr = -1, qmg = -1, qmb = -1;
        try
        {
            string cerr;
            Texture2D chk = RtRead(rt, out cerr);
            if (chk != null)
            {
                Color32[] cp = chk.GetPixels32();
                MeanRGB(cp, w, x0, y0, x1, y1, out amr, out amg, out amb);
                MeanRGB(cp, w, qx0, qy0, qx1, qy1, out qmr, out qmg, out qmb);
                if (cp != null && vi >= 0 && vi < cp.Length) vA = cp[vi];
            }
        }
        catch { }
        int er = (int)(vB.r * mr / 1000), eg = (int)(vB.g * mg / 1000), eb = (int)(vB.b * mb / 1000);
        er = er < 0 ? 0 : (er > 255 ? 255 : er);
        eg = eg < 0 ? 0 : (eg > 255 ? 255 : eg);
        eb = eb < 0 ? 0 : (eb > 255 ? 255 : eb);
        bool stuck = Math.Abs(vA.r - er) <= 1 && Math.Abs(vA.g - eg) <= 1 && Math.Abs(vA.b - eb) <= 1;
        Append("skingain " + phase + " slot=" + slot + " id=" + id + " size=" + w + "x" + h + " fmt=RT:" + fmt
            + " gain=(" + F3(mr / 1000.0) + "," + F3(mg / 1000.0) + "," + F3(mb / 1000.0) + ") " + region
            + " before=(" + F3(bmr) + "," + F3(bmg) + "," + F3(bmb) + ")"
            + " after=(" + F3(amr) + "," + F3(amg) + "," + F3(amb) + ")"
            + " verifyPx=(" + vx + "," + vy + ") bB=" + Px3(vB) + " aA=" + Px3(vA)
            + " touched=" + touched + " read=" + rhow + " write=" + whow + " stuck=" + (stuck ? "1" : "0"));
        Append("skinmuldbg tag=skingain rect=" + qx0 + "," + qy0 + "," + qx1 + "," + qy1
            + " before=(" + F3(pmr) + "," + F3(pmg) + "," + F3(pmb) + ")"
            + " want=(" + F3(wmr) + "," + F3(wmg) + "," + F3(wmb) + ")"
            + " after=(" + F3(qmr) + "," + F3(qmg) + "," + F3(qmb) + ")");
        return true;
    }

    static Texture2D MirrorX(Color32[] px, int w, int h)
    {
        Color32[] outPx = new Color32[px.Length];
        for (int y = 0; y < h; y++)
        {
            int row = y * w;
            for (int x = 0; x < w; x++) outPx[row + x] = px[row + (w - 1 - x)];
        }
        Texture2D t = new Texture2D(w, h, TextureFormat.RGBA32, false);
        t.SetPixels32(outPx);
        t.Apply(false, false);
        try { RtAlloc.Add(t); } catch { }
        return t;
    }

    // multiply the RT RGB by fixed per-channel factors, preserving alpha
    static bool SkinMulRt(RenderTexture rt, string slot, Cmd c, string phase)
    {
        int id = 0, w = 0, h = 0;
        string fmt = "?";
        try { id = rt.GetInstanceID(); w = rt.width; h = rt.height; fmt = rt.format.ToString(); } catch { }
        if (w < 1 || h < 1) { Append("skinmul " + phase + " slot=" + slot + " rt zeroSize"); return false; }
        string rerr, rhow;
        Texture2D cur = RtRead(rt, out rerr, out rhow);
        if (cur == null) { Append("skinmul " + phase + " slot=" + slot + " rt readback FAIL " + rerr); return false; }
        Color32[] px = null;
        try { px = cur.GetPixels32(); }
        catch (Exception e) { Append("skinmul " + phase + " slot=" + slot + " GetPixels32 FAIL " + e.Message); return false; }
        if (px == null || px.Length == 0) { Append("skinmul " + phase + " slot=" + slot + " noPixels"); return false; }
        h = px.Length / w;
        int x0, y0, x1, y1;
        string region;
        RegionOf(c.skinMulRect, w, h, out x0, out y0, out x1, out y1, out region);
        double bmr, bmg, bmb;
        MeanRGB(px, w, x0, y0, x1, y1, out bmr, out bmg, out bmb);
        float fr = c.skinMulR.Value, fg = c.skinMulG.Value, fb = c.skinMulB.Value;
        int qx0, qy0, qx1, qy1;
        PatchOf(w, h, x0, y0, x1, y1, out qx0, out qy0, out qx1, out qy1);
        double pmr, pmg, pmb;
        MeanRGB(px, w, qx0, qy0, qx1, qy1, out pmr, out pmg, out pmb);
        double wmr = pmr * fr, wmg = pmg * fg, wmb = pmb * fb;
        int vx = (x0 + x1) / 2, vy = (y0 + y1) / 2, vi = vy * w + vx;
        Color32 vB = (vi >= 0 && vi < px.Length) ? px[vi] : new Color32();
        int touched = 0;
        for (int y = y0; y < y1; y++)
        {
            int rowBase = y * w;
            for (int x = x0; x < x1; x++)
            {
                int i = rowBase + x;
                if (i < 0 || i >= px.Length) continue;
                Color32 cc = px[i];
                int nr = (int)(cc.r * fr + 0.5f);
                int ng = (int)(cc.g * fg + 0.5f);
                int nb = (int)(cc.b * fb + 0.5f);
                cc.r = (byte)(nr < 0 ? 0 : (nr > 255 ? 255 : nr));
                cc.g = (byte)(ng < 0 ? 0 : (ng > 255 ? 255 : ng));
                cc.b = (byte)(nb < 0 ? 0 : (nb > 255 ? 255 : nb));
                px[i] = cc;
                touched++;
            }
        }
        try { cur.SetPixels32(px); cur.Apply(false, false); }
        catch (Exception e) { Append("skinmul " + phase + " slot=" + slot + " SetPixels32 FAIL " + e.Message); return false; }
        string whow = "none";
        try { Graphics.CopyTexture(cur, 0, 0, rt, 0, 0); whow = "copytexture"; }
        catch (Exception e1)
        {
            try { Graphics.Blit(cur, rt); whow = "blit"; }
            catch (Exception e2) { Append("skinmul " + phase + " slot=" + slot + " write BACK FAIL copytexture: " + e1.Message + " / blit: " + e2.Message); return false; }
        }
        double amr = -1, amg = -1, amb = -1;
        Color32 vA = new Color32();
        double qmr = -1, qmg = -1, qmb = -1;
        try
        {
            string cerr;
            Texture2D chk = RtRead(rt, out cerr);
            if (chk != null)
            {
                Color32[] cp = chk.GetPixels32();
                MeanRGB(cp, w, x0, y0, x1, y1, out amr, out amg, out amb);
                MeanRGB(cp, w, qx0, qy0, qx1, qy1, out qmr, out qmg, out qmb);
                if (cp != null && vi >= 0 && vi < cp.Length) vA = cp[vi];
            }
        }
        catch { }
        Append("skinmuldbg tag=skinmul rect=" + qx0 + "," + qy0 + "," + qx1 + "," + qy1
            + " before=(" + F3(pmr) + "," + F3(pmg) + "," + F3(pmb) + ")"
            + " want=(" + F3(wmr) + "," + F3(wmg) + "," + F3(wmb) + ")"
            + " after=(" + F3(qmr) + "," + F3(qmg) + "," + F3(qmb) + ")");
        int er = (int)(vB.r * fr + 0.5f), eg = (int)(vB.g * fg + 0.5f), eb = (int)(vB.b * fb + 0.5f);
        er = er < 0 ? 0 : (er > 255 ? 255 : er);
        eg = eg < 0 ? 0 : (eg > 255 ? 255 : eg);
        eb = eb < 0 ? 0 : (eb > 255 ? 255 : eb);
        bool stuck = Math.Abs(vA.r - er) <= 3 && Math.Abs(vA.g - eg) <= 3 && Math.Abs(vA.b - eb) <= 3;
        Append("skinmul " + phase + " slot=" + slot + " id=" + id + " size=" + w + "x" + h + " fmt=RT:" + fmt
            + " mul=(" + F3(fr) + "," + F3(fg) + "," + F3(fb) + ") " + region
            + " before=(" + F3(bmr) + "," + F3(bmg) + "," + F3(bmb) + ")"
            + " after=(" + F3(amr) + "," + F3(amg) + "," + F3(amb) + ")"
            + " verifyPx=(" + vx + "," + vy + ") bB=" + Px3(vB) + " aA=" + Px3(vA)
            + " touched=" + touched + " read=" + rhow + " write=" + whow + " stuck=" + (stuck ? "1" : "0"));
        return true;
    }

    // ---- PNG paint source: decoded once per path and reused for the rest of the session ----
    static string SkinFileKey;
    static Texture2D SkinFileTex;

    static Texture2D LoadPaintFile(string path, out string err, out int w, out int h, out bool cached)
    {
        err = null; w = 0; h = 0; cached = false;
        if (path == null || path.Length == 0) { err = "empty path"; return null; }
        if (SkinFileTex != null && SkinFileKey == path)
        {
            try
            {
                if (SkinFileTex.width > 1 && SkinFileTex.height > 1)
                { w = SkinFileTex.width; h = SkinFileTex.height; cached = true; return SkinFileTex; }
            }
            catch { }
        }
        try
        {
            if (!File.Exists(path)) { err = "no such file"; return null; }
            byte[] raw = File.ReadAllBytes(path);
            if (raw == null || raw.Length == 0) { err = "empty file"; return null; }
            Texture2D tex = new Texture2D(2, 2, TextureFormat.RGBA32, false);
            bool ok = false;
            try { ok = ImageConversion.LoadImage(tex, raw); }
            catch (Exception e) { err = "LoadImage threw: " + e.Message; return null; }
            if (!ok) { err = "LoadImage returned false bytes=" + raw.Length; return null; }
            w = tex.width; h = tex.height;
            if (w < 2 || h < 2) { err = "decoded size " + w + "x" + h; return null; }
            SkinFileKey = path;
            SkinFileTex = tex;
            return tex;
        }
        catch (Exception e) { err = e.Message; return null; }
    }

    static bool SkinPaintRt(HumanFace face, Material m, RenderTexture rt, string slot, Cmd c, string phase)
    {
        int id = 0, w = 0, h = 0;
        string fmt = "?";
        try { id = rt.GetInstanceID(); w = rt.width; h = rt.height; fmt = rt.format.ToString(); } catch { }
        if (w < 1 || h < 1) { Append("skinpaint " + phase + " slot=" + slot + " rt zeroSize"); return false; }
        int dstId = id;
        Renderer[] rs = FaceRenderers(face);
        Texture src = null;
        string srcBy = "none";
        bool forced = c.skinPaintSrc != null && c.skinPaintSrc.Length > 0;
        bool haveFile = c.skinPaintFile != null && c.skinPaintFile.Length > 0;
        if (haveFile)
        {
            string ferr; int fw = 0, fh = 0; bool fcache = false;
            Texture2D ft = LoadPaintFile(c.skinPaintFile, out ferr, out fw, out fh, out fcache);
            if (ft != null)
            {
                Append("skinpaintfile path=" + c.skinPaintFile + " ok size=" + fw + "x" + fh + " cached=" + (fcache ? "1" : "0"));
                if (IdOf(ft) == dstId) Append("skinpaint " + phase + " src==dst skipped by=file id=" + dstId);
                else { src = ft; srcBy = "file"; }
            }
            else
            {
                Append("skinpaintfile FAIL path=" + c.skinPaintFile + " " + ferr);
                Append("skinpaint fallback reason=paintFile path=" + c.skinPaintFile + " -> " + (forced ? "paintSrc=" + c.skinPaintSrc : "material/resources chain"));
            }
        }
        if (src == null && forced)
        {
            string want = c.skinPaintSrc.Trim();
            src = PickMatTex(rs, want, dstId, phase);
            if (src != null) srcBy = "forcedProp=" + want;
            else
            {
                string how; int cnt;
                src = FindTexByName(want, out how, out cnt);
                if (src != null)
                {
                    if (IdOf(src) == dstId)
                    { Append("skinpaint " + phase + " src==dst skipped by=resources:" + want + " id=" + dstId); src = null; }
                    else srcBy = "forcedResources=" + want + " candidates=" + cnt;
                }
                else Append("skinpaint " + phase + " forced src '" + want + "' not found (resourcesCandidates=" + cnt + ")");
            }
            if (src != null) Append("skinpaint " + phase + " forcedBy=" + srcBy + " srcId=" + IdOf(src));
        }
        if (src == null && !forced)
        {
            Texture t = null;
            bool has = false;
            try { has = m != null && m.HasProperty("_Main_texture"); } catch { }
            if (has) { try { t = m.GetTexture("_Main_texture"); } catch { } }
            if (t != null && IdOf(t) == dstId)
            { Append("skinpaint " + phase + " src==dst skipped by=_Main_texture@mat0 id=" + dstId); t = null; }
            if (t != null) { src = t; srcBy = "_Main_texture@mat0"; }
        }
        if (src == null && !forced)
        {
            Texture t = PickMatTex(rs, "_Main_texture", dstId, phase);
            if (t != null) { src = t; srcBy = "_Main_texture@otherRenderer"; }
        }
        if (src == null && !forced)
        {
            string how; int cnt;
            Texture t = FindTexByName("cf_t_head", out how, out cnt);
            if (t != null)
            {
                if (IdOf(t) == dstId) { Append("skinpaint " + phase + " src==dst skipped by=resources:cf_t_head id=" + dstId); }
                else { src = t; srcBy = "resources:cf_t_head candidates=" + cnt; }
            }
        }
        if (src == null) { Append("skinpaint " + phase + " slot=" + slot + " src=none"); return false; }
        int srcId = IdOf(src);
        string srcName = "?";
        int sw = 0, sh = 0;
        try { srcName = src.name; if (srcName == null || srcName.Length == 0) srcName = "<empty>"; } catch { }
        try { sw = src.width; sh = src.height; } catch { }
        string rerr, rhow;
        Texture2D cur = RtRead(rt, out rerr, out rhow);
        if (cur == null) { Append("skinpaint " + phase + " slot=" + slot + " target readback FAIL " + rerr); return false; }
        Color32[] target = null;
        try { target = cur.GetPixels32(); }
        catch (Exception e) { Append("skinpaint " + phase + " slot=" + slot + " target GetPixels32 FAIL " + e.Message); return false; }
        if (target == null || target.Length == 0) { Append("skinpaint " + phase + " slot=" + slot + " target noPixels"); return false; }
        RenderTexture tmpRt = null;
        try { tmpRt = RenderTexture.GetTemporary(w, h, 0); }
        catch (Exception e) { Append("skinpaint " + phase + " slot=" + slot + " GetTemporary FAIL " + e.Message); return false; }
        int flip = c.skinFlip == 0 ? 0 : 1;
        bool blitted = false;
        try { Graphics.Blit(src, tmpRt); blitted = true; }
        catch (Exception e) { Append("skinpaint " + phase + " slot=" + slot + " Blit(src,tmp) FAIL " + e.Message); }
        Texture2D painted = null;
        string perr = null, phow = "none";
        if (blitted) painted = RtRead(tmpRt, out perr, out phow);
        // horizontal mirror: a blit scale/offset is only trusted when it visibly changes pixels (some
        // stacks ignore it), otherwise the columns are mirrored on the CPU, which cannot be ignored
        string flipBy = "none";
        if (blitted && flip == 1)
        {
            Color32[] plain = null;
            try { plain = painted != null ? painted.GetPixels32() : null; } catch { }
            Texture2D flipped = null;
            try
            {
                Graphics.Blit(src, tmpRt, new Vector2(-1f, 1f), new Vector2(1f, 0f));
                flipped = RtRead(tmpRt, out perr, out phow);
            }
            catch (Exception e) { Append("skinpaint " + phase + " blitFlip FAIL " + e.Message); }
            if (flipped != null && plain != null)
            {
                Color32[] fp = null;
                try { fp = flipped.GetPixels32(); } catch { }
                if (fp != null && fp.Length == plain.Length)
                {
                    int step = plain.Length > 4096 ? plain.Length / 4096 : 1;
                    bool differs = false;
                    for (int i = 0; i < plain.Length; i += step)
                    {
                        Color32 a = plain[i], b2 = fp[i];
                        if (a.r != b2.r || a.g != b2.g || a.b != b2.b) { differs = true; break; }
                    }
                    if (differs) { painted = flipped; flipBy = "blit"; }
                }
            }
            if (flipBy == "none" && plain != null) { painted = MirrorX(plain, w, h); flipBy = "cpu"; }
        }
        try { RenderTexture.ReleaseTemporary(tmpRt); } catch { }
        if (painted == null) { Append("skinpaint " + phase + " slot=" + slot + " tmp readback FAIL " + perr); return false; }
        Color32[] pp = null;
        try { pp = painted.GetPixels32(); }
        catch (Exception e) { Append("skinpaint " + phase + " slot=" + slot + " painted GetPixels32 FAIL " + e.Message); return false; }
        if (pp == null || pp.Length != target.Length)
        {
            Append("skinpaint " + phase + " slot=" + slot + " size mismatch painted=" + (pp == null ? -1 : pp.Length) + " target=" + target.Length);
            return false;
        }
        double bmr, bmg, bmb;
        MeanRGB(target, w, 0, 0, w, h, out bmr, out bmg, out bmb);
        int vi = (h / 2) * w + (w / 2);
        Color32 vB = (vi >= 0 && vi < target.Length) ? target[vi] : new Color32();
        int painted2 = 0;
        for (int i = 0; i < pp.Length; i++)
        {
            Color32 s = pp[i];
            s.a = target[i].a;
            pp[i] = s;
            painted2++;
        }
        try { painted.SetPixels32(pp); painted.Apply(false, false); }
        catch (Exception e) { Append("skinpaint " + phase + " slot=" + slot + " SetPixels32 FAIL " + e.Message); return false; }
        string whow = "none";
        try { Graphics.CopyTexture(painted, 0, 0, rt, 0, 0); whow = "copytexture"; }
        catch (Exception e1)
        {
            try { Graphics.Blit(painted, rt); whow = "blit"; }
            catch (Exception e2) { Append("skinpaint " + phase + " slot=" + slot + " write BACK FAIL copytexture: " + e1.Message + " / blit: " + e2.Message); return false; }
        }
        double amr = -1, amg = -1, amb = -1;
        Color32 vA = new Color32();
        int alphaPreserved = 0;
        try
        {
            string cerr;
            Texture2D chk = RtRead(rt, out cerr);
            if (chk != null)
            {
                Color32[] cp = chk.GetPixels32();
                MeanRGB(cp, w, 0, 0, w, h, out amr, out amg, out amb);
                if (cp != null && vi >= 0 && vi < cp.Length)
                {
                    vA = cp[vi];
                    if (vA.a == target[vi].a) alphaPreserved = 1;
                }
            }
        }
        catch { }
        bool changed = vA.r != vB.r || vA.g != vB.g || vA.b != vB.b;
        Append("skinpaint " + phase + " slot=" + slot + " id=" + id + " size=" + w + "x" + h + " fmt=RT:" + fmt
            + " src=" + srcName + " srcBy=" + srcBy + " srcId=" + srcId + " srcSize=" + sw + "x" + sh
            + " forced=" + (forced ? "1" : "0")
            + " before=(" + F3(bmr) + "," + F3(bmg) + "," + F3(bmb) + ")"
            + " after=(" + F3(amr) + "," + F3(amg) + "," + F3(amb) + ")"
            + " verifyPx=(" + (w / 2) + "," + (h / 2) + ") bB=" + Px3(vB) + " aA=" + Px3(vA)
            + " skinflip=" + flip + " flipBy=" + flipBy + " pixels=" + painted2 + " read=" + rhow + "/" + phow + " write=" + whow
            + " alphaPreserved=" + alphaPreserved + " changed=" + (changed ? "1" : "0") + " stuck=" + (changed ? "1" : "0"));
        return true;
    }

    static bool SkinWriteRt(RenderTexture rt, string slot, int value, int[] rect, string phase)
    {
        int id = 0, w = 0, h = 0;
        string fmt = "?";
        try { id = rt.GetInstanceID(); w = rt.width; h = rt.height; fmt = rt.format.ToString(); } catch { }
        if (w < 1 || h < 1) { Append("skinalpha " + phase + " slot=" + slot + " rt zeroSize"); return false; }
        string rerr, rhow;
        Texture2D tmp = RtRead(rt, out rerr, out rhow);
        if (tmp == null)
        { Append("skinalpha " + phase + " slot=" + slot + " rt readback FAIL " + rerr); return false; }
        Color32[] px = null;
        try { px = tmp.GetPixels32(); }
        catch (Exception e) { Append("skinalpha " + phase + " slot=" + slot + " rt GetPixels32 FAIL " + e.Message); return false; }
        if (px == null || px.Length == 0) { Append("skinalpha " + phase + " slot=" + slot + " rt noPixels"); return false; }
        double beforeA = MeanA(px);
        int vx = w / 2, vy = h / 2, vi = vy * w + vx;
        int valphaBefore = (vi >= 0 && vi < px.Length) ? px[vi].a : -1;
        string region;
        int written = WriteAlphaRegion(px, w, rect, value, out region);
        try { tmp.SetPixels32(px); tmp.Apply(false, false); }
        catch (Exception e) { Append("skinalpha " + phase + " slot=" + slot + " rt SetPixels32 FAIL " + e.Message); return false; }
        string whow = "none";
        try { Graphics.CopyTexture(tmp, 0, 0, rt, 0, 0); whow = "copytexture"; }
        catch (Exception e1)
        {
            try { Graphics.Blit(tmp, rt); whow = "blit"; }
            catch (Exception e2) { Append("skinalpha " + phase + " slot=" + slot + " rt write BACK FAIL copytexture: " + e1.Message + " / blit: " + e2.Message); return false; }
        }
        double afterA = -1;
        int valphaAfter = -1;
        try
        {
            string cerr;
            Texture2D chk = RtRead(rt, out cerr);
            if (chk != null)
            {
                Color32[] cp = chk.GetPixels32();
                afterA = MeanA(cp);
                if (cp != null && vi >= 0 && vi < cp.Length) valphaAfter = cp[vi].a;
            }
            else afterA = MeanA(px);
        }
        catch { afterA = MeanA(px); }
        Append("skinalpha " + phase + " slot=" + slot + " id=" + id + " size=" + w + "x" + h + " fmt=RT:" + fmt
            + " before=(meanA=" + F3(beforeA) + ") after=(meanA=" + F3(afterA) + ")"
            + " value=" + value + " written=" + written + " " + region
            + " read=" + rhow + " write=" + whow
            + " verifyPx=(" + vx + "," + vy + ") aB=" + valphaBefore + " aA=" + valphaAfter + " applied");
        Append("skinalpha RT path blitted=2 slot=" + slot + " phase=" + phase + " id=" + id
            + " read=" + rhow + " write=" + whow + " stuck=" + (valphaAfter == value * 255 ? "1" : "0"));
        return true;
    }

    static bool SkinAlphaOne(HumanFace face, Material m, string slot, Cmd c, string phase)
    {
        if (m == null) { Append("skinalpha " + phase + " slot=" + slot + " mat=null"); return false; }
        bool has = false;
        try { has = m.HasProperty(slot); } catch { }
        if (!has) { Append("skinalpha " + phase + " slot=" + slot + " absent"); return false; }
        string how;
        Texture tex = ResolveTex(m, slot, phase, out how);
        bool isT2 = false, isRt = false;
        try { isT2 = tex != null && tex.TryCast<Texture2D>() != null; } catch { }
        try { isRt = tex != null && tex.TryCast<RenderTexture>() != null; } catch { }
        int id = 0;
        try { id = tex != null ? tex.GetInstanceID() : 0; } catch { }
        string objType = "?";
        try { objType = tex != null ? (tex.GetType().FullName ?? "?") : "null"; } catch { }
        Append("skindbg slot=" + slot + " phase=" + phase + " objType=" + objType + " probe=" + TexTypeName(tex)
            + " isTex2D=" + (isT2 ? "true" : "false") + " isRT=" + (isRt ? "true" : "false")
            + " id=" + id + " resolvedBy=" + how);
        if (tex == null)
        {
            Append("skinmodes " + phase + " slot=" + slot + " noTexture (name/lower/id all null)");
            return false;
        }
        bool did = false;
        if (c.skinAlpha >= 0)
        {
            if (isT2) did |= SkinWriteTex2D(tex.TryCast<Texture2D>(), slot, c.skinAlpha, c.skinAlphaRect, phase);
            else if (isRt) did |= SkinWriteRt(tex.TryCast<RenderTexture>(), slot, c.skinAlpha, c.skinAlphaRect, phase);
            else Append("skinalpha " + phase + " slot=" + slot + " unsupportedType probe=" + TexTypeName(tex));
        }
        if (c.skinR.HasValue)
        {
            if (isRt) did |= SkinRgbRt(tex.TryCast<RenderTexture>(), slot, c, phase);
            else Append("skinrgb " + phase + " slot=" + slot + " skipped type=" + TexTypeName(tex) + " (RT only)");
        }
        if (c.skinPaint == 1)
        {
            if (isRt) did |= SkinPaintRt(face, m, tex.TryCast<RenderTexture>(), slot, c, phase);
            else Append("skinpaint " + phase + " slot=" + slot + " skipped type=" + TexTypeName(tex) + " (RT only)");
        }
        if (c.skinMulR.HasValue)
        {
            if (isRt) did |= SkinMulRt(tex.TryCast<RenderTexture>(), slot, c, phase);
            else Append("skinmul " + phase + " slot=" + slot + " skipped type=" + TexTypeName(tex) + " (RT only)");
        }
        if (c.skinGainR.HasValue)
        {
            if (isRt) did |= SkinGainRt(tex.TryCast<RenderTexture>(), slot, c, phase);
            else Append("skingain " + phase + " slot=" + slot + " skipped type=" + TexTypeName(tex) + " (RT only)");
        }
        return did;
    }

    static Material FaceMat0(HumanFace face)
    {
        try
        {
            var r = face.rendFace;
            if (r == null) return null;
            var mats = r.sharedMaterials;
            if (mats != null && mats.Length > 0) return mats[0];
        }
        catch { }
        return null;
    }

    static void SkinAlphaPass(HumanCustom hc, Cmd c, string phase)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("skinalpha " + phase + " no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("skinalpha " + phase + " no face"); return; }
            Material m = FaceMat0(face);
            if (m == null) { Append("skinalpha " + phase + " no rendFace material[0]"); return; }
            int ok = 0;
            for (int i = 0; i < SkinAlphaSlots.Length; i++)
                if (SkinAlphaOne(face, m, SkinAlphaSlots[i], c, phase)) ok++;
            Append("skinmodes " + phase + " done applied=" + ok + "/" + SkinAlphaSlots.Length + " alpha=" + (c.skinAlpha >= 0 ? c.skinAlpha.ToString() : "keep") + " rgb=" + (c.skinR.HasValue ? "set" : "none") + " paint=" + (c.skinPaint == 1 ? "1" : "0") + " src=" + c.outName);
        }
        catch (Exception e) { Append("skinalpha " + phase + " FAIL " + e.Message); }
    }

    static void ApplySkinAlpha(HumanCustom hc, Cmd c, string phase)
    {
        try
        {
            Append("skinparams src=" + c.outName + " restore=" + c.skinRestore + " paint=" + c.skinPaint
                + " flip=" + (c.skinFlip < 0 ? 1 : c.skinFlip)
                + " mul=" + (c.skinMulR.HasValue ? "(" + F3(c.skinMulR.Value) + "," + F3(c.skinMulG.Value) + "," + F3(c.skinMulB.Value) + ")" : "none")
                + " gain=" + (c.skinGainR.HasValue ? "(" + F3(c.skinGainR.Value) + "," + F3(c.skinGainG.Value) + "," + F3(c.skinGainB.Value) + ")" : "none")
                + " alpha=" + (c.skinAlpha >= 0 ? c.skinAlpha.ToString() : "keep")
                + " rgb=" + (c.skinR.HasValue ? "(" + F3(c.skinR.Value) + "," + F3(c.skinG.Value) + "," + F3(c.skinB.Value) + ")" : "none")
                + " paintSrc=" + (c.skinPaintSrc == null ? "none" : c.skinPaintSrc)
                + " paintFile=" + (c.skinPaintFile == null ? "none" : c.skinPaintFile)
                + " shot=" + c.skinAlphaShot);
            if ((c.skinMulR.HasValue || c.skinGainR.HasValue) && c.skinRestore != 2)
                Append("skinrel warn noRestore mul=" + (c.skinMulR.HasValue ? "1" : "0")
                    + " gain=" + (c.skinGainR.HasValue ? "1" : "0")
                    + " -> every shot compounds the previous shot's result (restore=2 for a stable baseline)");
            SkinRestorePass(hc, c, phase);
            if (c.skinFlip < 0) Append("skinflip default=1 src=" + c.outName);
            if (!c.skinMulR.HasValue) Append("skinmul none src=" + c.outName);
            if (!SkinAnyMode(c))
            {
                Append("skinAlpha keep src=" + c.outName);
                Append("skinrgb none src=" + c.outName);
                Append("skinpaint none src=" + c.outName);
                return;
            }
            SkinAlphaPass(hc, c, phase);
        }
        catch (Exception e) { Append("skinAlpha FAIL " + e.Message); }
    }

    static void ApplySkinAlphaShot(HumanCustom hc, Cmd c)
    {
        try
        {
            if (c.skinAlphaShot != 1) return;
            if (!SkinAnyMode(c)) { Append("skinmodes shot skipped src=" + c.outName + " (all modes off)"); return; }
            SkinAlphaPass(hc, c, "shot");
        }
        catch (Exception e) { Append("skinAlphaShot FAIL " + e.Message); }
    }

    static void ApplyMatTint(HumanCustom hc, Cmd c)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("mat no Human src=" + c.outName); return; }
            var face = hu.face;
            if (face == null) { Append("mat no face src=" + c.outName); return; }
            bool white = c.matWhite == 1;
            bool paint = Has3(c.matR, c.matG, c.matB);
            if (!white && !paint) { Append("mat none src=" + c.outName + " (no matWhite/matR..matB)"); return; }
            int mask = c.tintMaskTag != 0 ? c.tintMaskTag : (c.tintMaskValue != 0 ? c.tintMaskValue : MaskAll);
            if (c.tintMaskTag != 0 && c.tintMaskValue != 0 && c.tintMaskTag != c.tintMaskValue)
                Append("matScope matWhiteTag=" + MaskText(c.tintMaskTag) + " wins over value scope=" + MaskText(c.tintMaskValue));
            Append("mat apply white=" + (white ? 1 : 0) + " paint=" + (paint ? 1 : 0) + " scope=" + MaskText(mask) + " src=" + c.outName);
            MatVisit(face, "pre", white, paint ? c.matR : null, paint ? c.matG : null, paint ? c.matB : null, mask);
        }
        catch (Exception e) { Append("mat FAIL " + e.Message); }
    }

    // ---- alltex: full texture fingerprint of the materials that actually draw the face, so
    //      "which bound texture holds the brow/lip/blush art" is answered by data. Read-only:
    //      nothing is substituted, every slot the shader declares is listed as bound by the game. ----
    static bool SkipTexSlot(string slot)
    {
        if (string.IsNullOrEmpty(slot)) return true;
        string s = slot.ToLowerInvariant();
        if (s.StartsWith("unity_")) return true;
        if (s.Contains("lightmap")) return true;
        if (s.Contains("shadowmask")) return true;
        return false;
    }

    static bool IsWhiteOrBlack(TexStat st)
    {
        bool white = st.mr >= 0.96 && st.mg >= 0.96 && st.mb >= 0.96;
        bool black = st.mr <= 0.04 && st.mg <= 0.04 && st.mb <= 0.04;
        return white || black;
    }

    static void AllTexMat(Material m, string tag)
    {
        if (m == null) { Append("alltex " + tag + " mat=null"); return; }
        string mn = "?", sh = "?";
        try { mn = m.name; } catch { }
        try { sh = m.shader != null ? m.shader.name : "null"; } catch { }
        string[] names = null;
        try { names = m.GetTexturePropertyNames(); }
        catch (Exception e) { Append("alltex " + tag + " GetTexturePropertyNames FAIL " + e.Message); return; }
        Append("alltex " + tag + " mat=" + mn + " shader=" + sh + " slots=" + (names == null ? 0 : names.Length));
        if (names == null) return;
        int bound = 0, art = 0, skipped = 0;
        string artSlots = "";
        for (int i = 0; i < names.Length; i++)
        {
            string slot = names[i];
            if (SkipTexSlot(slot)) { skipped++; continue; }
            Texture t = null;
            try { t = m.GetTexture(slot); } catch { }
            var st = TexSample(t);
            if (st == null) st = new TexStat();
            bool none = st.note == "null";
            string tex = none ? "null" : st.disp;
            string size = none ? "-" : st.w + "x" + st.h;
            string fmt = none ? "-" : st.fmt;
            string mean = st.ok ? "(" + F3(st.mr) + "," + F3(st.mg) + "," + F3(st.mb) + "," + F3(st.ma) + ")" : "(-,-,-,-)";
            string opa = st.ok ? F3((double)st.opaque / st.samples) : "-";
            string sum = st.ok ? st.sum.ToString("0", CultureInfo.InvariantCulture) : "-";
            string line = "alltex " + tag + " slot=" + slot + " texType=" + TexTypeName(t) + " tex=" + tex + " size=" + size + " fmt=" + fmt
                + " id=" + st.id + " mean=" + mean + " opaque=" + opa + " sum=" + sum;
            if (st.note != null) line += " pixel=" + st.note;
            Append(line);
            if (!none) bound++;
            if (st.ok && !IsWhiteOrBlack(st)) { art++; artSlots += (artSlots.Length == 0 ? "" : ",") + slot; }
        }
        Append("alltex " + tag + " done bound=" + bound + " art=" + art + " skippedEnv=" + skipped
            + " artSlots=" + (artSlots.Length == 0 ? "none" : artSlots));
    }

    static void LogAllTex(HumanCustom hc)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("alltex no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("alltex no face"); return; }
            Material f0 = null;
            try
            {
                var r = face.rendFace;
                if (r != null) { var mats = r.sharedMaterials; if (mats != null && mats.Length > 0) f0 = mats[0]; }
            }
            catch (Exception e) { Append("alltex rendFace[0] materials FAIL " + e.Message); }
            AllTexMat(f0, "rendFace[0]");
            try
            {
                var eye = face.rendEye;
                if (eye != null && eye.Length > 0) AllTexMat(MatOf(eye[0], "rendEye[0]", "alltex"), "rendEye[0]");
                else Append("alltex rendEye[0] renderer=null");
            }
            catch (Exception e) { Append("alltex rendEye[0] FAIL " + e.Message); }
            AllTexMat(MatOf(face.rendEyelid, "rendEyelid", "alltex"), "rendEyelid");
            AllTexMat(MatOf(face.rendEyebrow, "rendEyebrow", "alltex"), "rendEyebrow");
        }
        catch (Exception e) { Append("alltex FAIL " + e.Message); }
    }

    // ---- skinregions: which parts of the readable face mask carry colour. A global mean cannot rule
    //      out local art, so this reports the whole image, a 4x4 grid and five named boxes, plus a
    //      1/16 colour quantisation to tell flat grey from painted content. Read-only. ----
    static void RegLine(Color32[] px, int w, int h, string cl, int x0, int y0, int x1, int y1)
    {
        if (px == null || px.Length == 0 || w < 1 || h < 1) { Append("skinreg cl=" + cl + " noPixels"); return; }
        x0 = x0 < 0 ? 0 : (x0 > w ? w : x0);
        y0 = y0 < 0 ? 0 : (y0 > h ? h : y0);
        x1 = x1 < 0 ? 0 : (x1 > w ? w : x1);
        y1 = y1 < 0 ? 0 : (y1 > h ? h : y1);
        if (x1 < x0) x1 = x0;
        if (y1 < y0) y1 = y0;
        long n = 0;
        double sr = 0, sg = 0, sb = 0;
        int mnr = 255, mng = 255, mnb = 255, mxr = 0, mxg = 0, mxb = 0;
        for (int y = y0; y < y1; y++)
        {
            int rowBase = y * w;
            for (int x = x0; x < x1; x++)
            {
                int i = rowBase + x;
                if (i < 0 || i >= px.Length) continue;
                Color32 c = px[i];
                sr += c.r; sg += c.g; sb += c.b;
                if (c.r < mnr) mnr = c.r;
                if (c.g < mng) mng = c.g;
                if (c.b < mnb) mnb = c.b;
                if (c.r > mxr) mxr = c.r;
                if (c.g > mxg) mxg = c.g;
                if (c.b > mxb) mxb = c.b;
                n++;
            }
        }
        if (n == 0) { Append("skinreg cl=" + cl + " empty rect=" + x0 + "," + y0 + "," + x1 + "," + y1); return; }
        double mr = sr / n / 255.0, mg = sg / n / 255.0, mb = sb / n / 255.0;
        Append("skinreg cl=" + cl + " rect=" + x0 + "," + y0 + "," + x1 + "," + y1
            + " mean=(" + F3(mr) + "," + F3(mg) + "," + F3(mb) + ")"
            + " min=(" + F3(mnr / 255.0) + "," + F3(mng / 255.0) + "," + F3(mnb / 255.0) + ")"
            + " max=(" + F3(mxr / 255.0) + "," + F3(mxg / 255.0) + "," + F3(mxb / 255.0) + ")"
            + " redDominant=" + ((mr - mg) > 0.05 ? "true" : "false") + " px=" + n);
    }

    // Baseline of the skin RT, kept in MANAGED memory: a Texture2D field turns into a fake-null once
    // the native texture is destroyed (Unity overloads ==), which is how round102 reported
    // "cache=captured size=null" while every restore fell through to noCache.
    class SkinBase
    {
        public int w, h;
        public Color32[] px;
        public Texture2D tex;
    }

    static readonly Dictionary<string, SkinBase> SkinCache = new Dictionary<string, SkinBase>();
    static int SkinCaptureFails;

    static string SkinDiskPath()
    {
        try { return Path.Combine(OutDir, "skin_baseline.raw"); } catch { return null; }
    }

    static string CacheState()
    {
        if (SkinCache.Count > 0)
        {
            string s = "captured";
            foreach (var kv in SkinCache)
            {
                SkinBase b = kv.Value;
                if (b == null || b.px == null) { s += " slot=" + kv.Key + " size=none"; continue; }
                s += " slot=" + kv.Key + " size=" + b.w + "x" + b.h;
            }
            return s;
        }
        string p = SkinDiskPath();
        try
        {
            if (p != null && File.Exists(p)) return "disk bytes=" + new FileInfo(p).Length;
        }
        catch { }
        return "none";
    }

    static bool SkinDiskWrite(Color32[] px, int w, int h)
    {
        string p = SkinDiskPath();
        if (p == null || px == null || w < 1 || h < 1 || px.Length != w * h)
        { Append("skinrestore disk=write FAIL noPixels"); return false; }
        try
        {
            byte[] raw = new byte[px.Length * 4];
            for (int i = 0; i < px.Length; i++)
            {
                int o = i * 4;
                raw[o] = px[i].r; raw[o + 1] = px[i].g; raw[o + 2] = px[i].b; raw[o + 3] = px[i].a;
            }
            using (var fs = new FileStream(p, FileMode.Create, FileAccess.Write, FileShare.None))
            using (var bw2 = new BinaryWriter(fs))
            {
                bw2.Write(w);
                bw2.Write(h);
                bw2.Write(raw);
                bw2.Flush();
            }
            long len = 0;
            try { len = new FileInfo(p).Length; } catch { }
            Append("skinrestore disk=write ok bytes=" + len + " size=" + w + "x" + h + " path=" + p);
            return true;
        }
        catch (Exception e) { Append("skinrestore disk=write FAIL " + e.Message); return false; }
    }

    static Color32[] SkinDiskRead(out int w, out int h)
    {
        w = 0; h = 0;
        string p = SkinDiskPath();
        if (p == null || !File.Exists(p)) return null;
        try
        {
            using (var fs = new FileStream(p, FileMode.Open, FileAccess.Read, FileShare.Read))
            using (var br = new BinaryReader(fs))
            {
                long len = fs.Length;
                if (len < 9) { Append("skinrestore disk=read FAIL short file bytes=" + len); return null; }
                w = br.ReadInt32();
                h = br.ReadInt32();
                long want = (long)w * h * 4;
                if (w < 1 || h < 1 || len - 8 < want)
                {
                    Append("skinrestore disk=read FAIL header w=" + w + " h=" + h + " bytes=" + len);
                    w = 0; h = 0;
                    return null;
                }
                byte[] raw = br.ReadBytes((int)want);
                if (raw == null || raw.Length != want) { Append("skinrestore disk=read FAIL truncated"); w = 0; h = 0; return null; }
                Color32[] px = new Color32[w * h];
                for (int i = 0; i < px.Length; i++)
                {
                    int o = i * 4;
                    Color32 cc = new Color32();
                    cc.r = raw[o]; cc.g = raw[o + 1]; cc.b = raw[o + 2]; cc.a = raw[o + 3];
                    px[i] = cc;
                }
                    Append("skinrestore disk=read ok bytes=" + len + " size=" + w + "x" + h + " path=" + p);
                return px;
            }
        }
        catch (Exception e) { Append("skinrestore disk=read FAIL " + e.Message); w = 0; h = 0; return null; }
    }

    // 8x8 grid of cell centres must match exactly
    static bool SkinGridMatch(Color32[] a, Color32[] b, int w, int h)
    {
        if (a == null || b == null || a.Length != b.Length || w < 8 || h < 8) return false;
        for (int gy = 0; gy < 8; gy++)
        {
            int y = (int)(((long)gy * 2 + 1) * h / 16);
            for (int gx = 0; gx < 8; gx++)
            {
                int x = (int)(((long)gx * 2 + 1) * w / 16);
                int i = y * w + x;
                if (i < 0 || i >= a.Length) return false;
                Color32 ca = a[i], cb = b[i];
                if (ca.r != cb.r || ca.g != cb.g || ca.b != cb.b || ca.a != cb.a) return false;
            }
        }
        return true;
    }

    static Texture2D TexFromPixels(Color32[] px, int w, int h)
    {
        try
        {
            Texture2D t = new Texture2D(w, h, TextureFormat.RGBA32, false);
            t.SetPixels32(px);
            t.Apply(false, false);
            return t;
        }
        catch (Exception e) { Append("skinrestore texFromPixels FAIL " + e.Message); return null; }
    }

    // unconditional snapshot of what the skin RT holds right now (start of every stage)
    static void LogSkinInit(HumanCustom hc, Cmd c, string phase)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("skininit phase=" + phase + " no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("skininit phase=" + phase + " no face"); return; }
            Material m = FaceMat0(face);
            if (m == null) { Append("skininit phase=" + phase + " no rendFace material[0]"); return; }
            for (int i = 0; i < SkinAlphaSlots.Length; i++)
            {
                string slot = SkinAlphaSlots[i];
                string how;
                Texture tex = ResolveTex(m, slot, phase, out how);
                if (tex == null) { Append("skininit phase=" + phase + " slot=" + slot + " mean=none"); continue; }
                RenderTexture rt = null;
                try { rt = tex.TryCast<RenderTexture>(); } catch { }
                int id = IdOf(tex);
                if (rt == null)
                { Append("skininit phase=" + phase + " slot=" + slot + " id=" + id + " mean=none type=" + TexTypeName(tex)); continue; }
                string rerr, rhow;
                Texture2D t2 = RtRead(rt, out rerr, out rhow);
                if (t2 == null) { Append("skininit phase=" + phase + " slot=" + slot + " id=" + id + " mean=none readback FAIL " + rerr); continue; }
                Color32[] px = null;
                try { px = t2.GetPixels32(); } catch { }
                if (px == null || px.Length == 0) { Append("skininit phase=" + phase + " slot=" + slot + " id=" + id + " mean=none noPixels"); continue; }
                int w = 0;
                try { w = t2.width; } catch { }
                if (w < 1) w = 1;
                double mr, mg, mb;
                MeanRGB(px, w, 0, 0, w, px.Length / w, out mr, out mg, out mb);
                Append("skininit phase=" + phase + " slot=" + slot + " id=" + id + " mean=(" + F3(mr) + "," + F3(mg) + "," + F3(mb) + ")");
            }
            if (SkinAlphaSlots.Length == 0) Append("skininit phase=" + phase + " no slots");
            Append("skinrestore cache=" + CacheState());
        }
        catch (Exception e) { Append("skininit " + phase + " FAIL " + e.Message); }
    }

    // skinRestore=1 snapshots the current RT as the baseline; =2 writes that baseline back first
    static void SkinRestorePass(HumanCustom hc, Cmd c, string phase)
    {
        try
        {
            if (c.skinRestore == 0) return;
            var hu = hc.Human;
            if (hu == null) { Append("skinrestore " + phase + " no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("skinrestore " + phase + " no face"); return; }
            Material m = FaceMat0(face);
            if (m == null) { Append("skinrestore " + phase + " no rendFace material[0]"); return; }
            for (int i = 0; i < SkinAlphaSlots.Length; i++)
            {
                string slot = SkinAlphaSlots[i];
                string how;
                Texture tex = ResolveTex(m, slot, phase, out how);
                if (tex == null) { Append("skinrestore " + phase + " slot=" + slot + " noTexture"); continue; }
                RenderTexture rt = null;
                try { rt = tex.TryCast<RenderTexture>(); } catch { }
                if (rt == null)
                { Append("skinrestore " + phase + " slot=" + slot + " skipped type=" + TexTypeName(tex) + " (RT only)"); continue; }
                int id = IdOf(tex);
                int w = 0, h = 0;
                string fmt = "?";
                try { w = rt.width; h = rt.height; fmt = rt.format.ToString(); } catch { }
                if (c.skinRestore == 1)
                {
                    string rerr, rhow;
                    Texture2D cur = RtRead(rt, out rerr, out rhow);
                    Append("skinrestore capinfo slot=" + slot + " type=" + rhow + " w=" + w + " h=" + h + " fmt=RT:" + fmt
                        + " readback=" + (cur == null ? "null" : "ok"));
                    if (cur == null)
                    {
                        SkinCaptureFails++;
                        Append("skinrestore capture slot=" + slot + " id=" + id + " FAIL reason=null readback " + rerr);
                        if (SkinCaptureFails >= 2) Append("skinrestore disk=write skipped noPixels");
                        continue;
                    }
                    Color32[] px = null;
                    try { px = cur.GetPixels32(); } catch (Exception e) { Append("skinrestore capture GetPixels32 FAIL " + e.Message); }
                    if (px == null || px.Length == 0 || w < 1 || h < 1 || px.Length != w * h)
                    {
                        SkinCaptureFails++;
                        Append("skinrestore capture slot=" + slot + " id=" + id + " FAIL reason=size 0 px=" + (px == null ? -1 : px.Length) + " want=" + (w * h));
                        continue;
                    }
                    double mr, mg, mb;
                    MeanRGB(px, w, 0, 0, w, h, out mr, out mg, out mb);
                    Texture2D copy = TexFromPixels(px, w, h);
                    Color32[] back = null;
                    try { back = copy != null ? copy.GetPixels32() : null; } catch { }
                    if (back == null || back.Length != px.Length)
                    {
                        SkinCaptureFails++;
                        Append("skinrestore capture slot=" + slot + " id=" + id + " FAIL reason=null key copyPx=" + (back == null ? -1 : back.Length));
                        if (SkinCaptureFails >= 2) SkinDiskWrite(px, w, h);
                        continue;
                    }
                    if (!SkinGridMatch(px, back, w, h))
                    {
                        SkinCaptureFails++;
                        Append("skinrestore capture slot=" + slot + " id=" + id + " FAIL reason=verify mismatch");
                        if (SkinCaptureFails >= 2) SkinDiskWrite(px, w, h);
                        continue;
                    }
                    SkinBase nb = new SkinBase();
                    nb.w = w; nb.h = h; nb.px = px; nb.tex = copy;
                    SkinCache[slot] = nb;
                    SkinCaptureFails = 0;
                    Append("skinrestore cache=captured slot=" + slot + " size=" + w + "x" + h
                        + " mean=(" + F3(mr) + "," + F3(mg) + "," + F3(mb) + ") verify=match");
                    continue;
                }
                // ---- restore ----
                Color32[] bpx = null;
                int bw = 0, bh = 0;
                string src = "none";
                SkinBase cb = null;
                SkinCache.TryGetValue(slot, out cb);
                if (cb != null && cb.px != null)
                {
                    bpx = cb.px; bw = cb.w; bh = cb.h;
                    bool alive = false;
                    try { alive = cb.tex != null && cb.tex.width == bw && cb.tex.height == bh; } catch { }
                    src = alive ? "cacheTex" : "cachePixels";
                }
                if (bpx == null)
                {
                    int dw, dh;
                    Color32[] dpx = SkinDiskRead(out dw, out dh);
                    if (dpx != null) { bpx = dpx; bw = dw; bh = dh; src = "disk"; }
                }
                if (bpx == null)
                { Append("skinrestore applied slot=" + slot + " id=" + id + " noCache (run skinRestore=1 first)"); continue; }
                if (bw != w || bh != h)
                { Append("skinrestore applied slot=" + slot + " id=" + id + " size mismatch cache=" + bw + "x" + bh + " rt=" + w + "x" + h + " src=" + src); continue; }
                string brerr, brhow;
                Texture2D now = RtRead(rt, out brerr, out brhow);
                Color32[] bp = null;
                try { bp = now != null ? now.GetPixels32() : null; } catch { }
                double bmr, bmg, bmb;
                MeanRGB(bp, w, 0, 0, w, h, out bmr, out bmg, out bmb);
                Texture2D useTex = src == "cacheTex" ? cb.tex : TexFromPixels(bpx, bw, bh);
                if (useTex == null) { Append("skinrestore applied slot=" + slot + " id=" + id + " rebuild FAIL src=" + src); continue; }
                string whow = "none";
                try { Graphics.CopyTexture(useTex, 0, 0, rt, 0, 0); whow = "copytexture"; }
                catch (Exception e1)
                {
                    try { Graphics.Blit(useTex, rt); whow = "blit"; }
                    catch (Exception e2) { Append("skinrestore applied slot=" + slot + " id=" + id + " write BACK FAIL copytexture: " + e1.Message + " / blit: " + e2.Message); continue; }
                }
                int mism = 0, cmp = 0;
                Color32[] ap = null;
                try
                {
                    string cerr;
                    Texture2D chk = RtRead(rt, out cerr);
                    if (chk != null)
                    {
                        ap = chk.GetPixels32();
                        if (ap != null && ap.Length == bpx.Length)
                        {
                            int step = ap.Length > 4096 ? ap.Length / 4096 : 1;
                            for (int k = 0; k < ap.Length; k += step)
                            {
                                cmp++;
                                Color32 a = ap[k], b2 = bpx[k];
                                if (a.r != b2.r || a.g != b2.g || a.b != b2.b || a.a != b2.a) mism++;
                            }
                        }
                    }
                }
                catch { }
                double amr, amg, amb;
                MeanRGB(ap, w, 0, 0, w, h, out amr, out amg, out amb);
                Append("skinrestore applied slot=" + slot + " id=" + id + " size=" + w + "x" + h
                    + " before=(" + F3(bmr) + "," + F3(bmg) + "," + F3(bmb) + ")"
                    + " after=(" + F3(amr) + "," + F3(amg) + "," + F3(amb) + ")"
                    + " src=" + src + " write=" + whow + " cmp=" + cmp + " mismatch=" + mism
                    + " stuck=" + (mism == 0 && cmp > 0 ? "1" : "0"));
            }
        }
        catch (Exception e) { Append("skinrestore " + phase + " FAIL " + e.Message); }
    }

    // ---- live-object dumps: the point is to see what is actually attached at runtime, including
    //      properties this plugin does not know about ----
    static string MatName(Material m)
    {
        string s = null;
        try { s = m.name; } catch { }
        return string.IsNullOrEmpty(s) ? "<empty>" : s;
    }

    static string ShaderName(Material m)
    {
        string s = null;
        try { var sh = m.shader; if (sh != null) s = sh.name; } catch { }
        return string.IsNullOrEmpty(s) ? "<null>" : s;
    }

    static int IdOfMat(Material m)
    {
        int id = 0;
        try { id = m.GetInstanceID(); } catch { }
        return id;
    }

    static bool NameHas(string name, string a, string b)
    {
        if (name == null || name.Length == 0) return false;
        string n = name.ToLowerInvariant();
        if (n.Contains(a)) return true;
        return b != null && n.Contains(b);
    }

    static void DumpMatProps(string tag, Material mat, string rendName, int slot, bool props)
    {
        string mn = MatName(mat);
        string sn = ShaderName(mat);
        int mid = IdOfMat(mat);
        Append(tag + " rend=" + rendName + " mat=" + mn + " shader=" + sn + " id=" + mid + " slot=" + slot
            + (props ? "" : " props=skipped"));
        if (!props) return;
        Shader sh = null;
        int cnt = 0;
        try { sh = mat.shader; if (sh != null) cnt = sh.GetPropertyCount(); } catch { }
        Append(tag + " props mat=" + mn + " id=" + mid + " count=" + cnt);
        for (int i = 0; i < cnt; i++)
        {
            string pn = null;
            UnityEngine.Rendering.ShaderPropertyType pt = UnityEngine.Rendering.ShaderPropertyType.Float;
            try { pn = sh.GetPropertyName(i); pt = sh.GetPropertyType(i); } catch { continue; }
            if (pn == null) continue;
            if (pt == UnityEngine.Rendering.ShaderPropertyType.Texture)
            {
                Texture t = null;
                try { t = mat.GetTexture(pn); } catch { }
                if (t == null)
                { Append(tag + " tex prop=" + pn + " obj=<null> id=0 size=0x0 fmt=- type=<null> mat=" + mn + " id=" + mid); continue; }
                string on = null;
                int tw = 0, th = 0;
                string tf = "?";
                try { on = t.name; } catch { }
                if (string.IsNullOrEmpty(on)) on = "<empty>";
                try { tw = t.width; th = t.height; } catch { }
                RenderTexture rt = null;
                Texture2D t2 = null;
                try { rt = t.TryCast<RenderTexture>(); } catch { }
                try { t2 = t.TryCast<Texture2D>(); } catch { }
                if (rt != null) { try { tf = rt.format.ToString(); } catch { } }
                else if (t2 != null) { try { tf = t2.format.ToString(); } catch { } }
                Append(tag + " tex prop=" + pn + " obj=" + on + " id=" + IdOf(t) + " size=" + tw + "x" + th
                    + " fmt=" + tf + " type=" + TexTypeName(t) + " mat=" + mn + " id=" + mid);
            }
            else if (pt == UnityEngine.Rendering.ShaderPropertyType.Color)
            {
                Color cc;
                try { cc = mat.GetColor(pn); } catch { continue; }
                Append(tag + " col prop=" + pn + " rgba=(" + F3(cc.r) + "," + F3(cc.g) + "," + F3(cc.b) + "," + F3(cc.a) + ")"
                    + " mat=" + mn + " id=" + mid);
            }
            else if (pt == UnityEngine.Rendering.ShaderPropertyType.Vector)
            {
                Vector4 vv;
                try { vv = mat.GetVector(pn); } catch { continue; }
                Append(tag + " vec prop=" + pn + " v=(" + F3(vv.x) + "," + F3(vv.y) + "," + F3(vv.z) + "," + F3(vv.w) + ")"
                    + " mat=" + mn + " id=" + mid);
            }
            else
            {
                float fv;
                try { fv = mat.GetFloat(pn); } catch { continue; }
                Append(tag + " flt prop=" + pn + " v=" + F3(fv) + " mat=" + mn + " id=" + mid);
            }
        }
        string ks = "";
        try
        {
            var kws = mat.shaderKeywords;
            if (kws != null)
            {
                for (int i = 0; i < kws.Length; i++)
                {
                    string k = kws[i];
                    if (string.IsNullOrEmpty(k)) continue;
                    ks += (ks.Length == 0 ? "" : ",") + k;
                }
            }
        }
        catch { }
        string ts = "absent";
        try { if (mat.HasProperty("_TypeSelect")) ts = F3(mat.GetFloat("_TypeSelect")); } catch { }
        Append(tag + " keywords keystring=" + (ks.Length == 0 ? "<none>" : ks) + " _TypeSelect=" + ts
            + " mat=" + mn + " id=" + mid);
    }

    // eye: every live skinned renderer named like hitomi/eye, and everything on its materials
    static void EyeDump(HumanCustom hc, Cmd c)
    {
        try
        {
            var seen = new HashSet<int>();
            int rends = 0, mats = 0, capped = 0;
            UnityEngine.Object[] objs = null;
            try { objs = Resources.FindObjectsOfTypeAll(Il2CppInterop.Runtime.Il2CppType.Of<SkinnedMeshRenderer>()); }
            catch (Exception e) { Append("eyedump scan FAIL " + e.Message); return; }
            if (objs == null) { Append("eyedump scan null"); return; }
            Append("eyedump scan skinned=" + objs.Length);
            for (int i = 0; i < objs.Length; i++)
            {
                var o = objs[i];
                if (o == null) continue;
                SkinnedMeshRenderer smr = null;
                try { smr = o.TryCast<SkinnedMeshRenderer>(); } catch { }
                if (smr == null) continue;
                string rn = null;
                try { rn = smr.name; } catch { }
                if (!NameHas(rn, "hitomi", "eye")) continue;
                if (string.IsNullOrEmpty(rn)) rn = "<empty>";
                rends++;
                Material[] ms = MatsOf(smr);
                for (int j = 0; j < ms.Length; j++)
                {
                    Material mm = ms[j];
                    if (mm == null) continue;
                    int mid = IdOfMat(mm);
                    bool first = seen.Add(mid);
                    if (!first)
                    { Append("eyedump repeat rend=" + rn + " mat=" + MatName(mm) + " id=" + mid + " slot=" + j + " (props already emitted)"); continue; }
                    if (mats >= 20) { capped++; DumpMatProps("eyedump", mm, rn, j, false); continue; }
                    mats++;
                    DumpMatProps("eyedump", mm, rn, j, true);
                }
            }
            Append("eyedump done rends=" + rends + " mats=" + mats + " capped=" + capped
                + " src=" + c.outName);
        }
        catch (Exception e) { Append("eyedump FAIL " + e.Message); }
    }

    // skin: every live face drawable, and which material the skin shader actually runs
    static void SkinDump(HumanCustom hc, Cmd c)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("skindump no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("skindump no face"); return; }
            var seen = new HashSet<int>();
            Renderer[] rs = FaceRenderers(face);
            int rends = 0, mats = 0, capped = 0;
            Append("skindump scan renderers=" + rs.Length);
            for (int i = 0; i < rs.Length; i++)
            {
                Renderer r = rs[i];
                if (r == null) continue;
                string rn = null;
                try { rn = r.name; } catch { }
                if (string.IsNullOrEmpty(rn)) rn = "<empty>";
                rends++;
                Material[] ms = MatsOf(r);
                for (int j = 0; j < ms.Length; j++)
                {
                    Material mm = ms[j];
                    if (mm == null) continue;
                    int mid = IdOfMat(mm);
                    bool first = seen.Add(mid);
                    if (!first)
                    { Append("skindump repeat rend=" + rn + " mat=" + MatName(mm) + " id=" + mid + " slot=" + j + " (props already emitted)"); continue; }
                    if (mats >= 24) { capped++; DumpMatProps("skindump", mm, rn, j, false); continue; }
                    mats++;
                    DumpMatProps("skindump", mm, rn, j, true);
                    // is this the bundle material or the create-path material the game swaps in?
                    string mn2 = MatName(mm);
                    string sn2 = ShaderName(mm);
                    string path = "other";
                    if (NameHas(mn2, "cf_m_head_create", null) || NameHas(sn2, "jm_create_main_skin_head", null)) path = "create";
                    else if (NameHas(mn2, "cm_m_face", null) || NameHas(sn2, "lif_main_skin_head", null)) path = "bundle";
                    string mainCol = "absent";
                    try
                    {
                        if (mm.HasProperty("_Main_color"))
                        {
                            Color mc = mm.GetColor("_Main_color");
                            mainCol = "(" + F3(mc.r) + "," + F3(mc.g) + "," + F3(mc.b) + "," + F3(mc.a) + ")";
                        }
                    }
                    catch { }
                    Append("skindump live rend=" + rn + " slot=" + j + " mat=" + mn2 + " shader=" + sn2 + " id=" + mid
                        + " path=" + path + " _Main_color=" + mainCol);
                }
            }
            Append("skindump done rends=" + rends + " mats=" + mats + " capped=" + capped + " src=" + c.outName);
        }
        catch (Exception e) { Append("skindump FAIL " + e.Message); }
    }

    static void LogSkinRegions(HumanCustom hc, Cmd c)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("skinreg no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("skinreg no face"); return; }
            Material m = FaceMat0(face);
            if (m == null) { Append("skinreg no rendFace material[0]"); return; }
            Texture tex = null;
            try { tex = m.GetTexture("_Create_jm_main_skin_head"); } catch { }
            if (tex == null) { Append("skinreg slot=_Create_jm_main_skin_head noTexture"); return; }
            Texture2D t2 = null;
            string how = "texture2d";
            RenderTexture rt = null;
            try { rt = tex.TryCast<RenderTexture>(); } catch { }
            if (rt != null)
            {
                string rerr, rhow;
                t2 = RtRead(rt, out rerr, out rhow);
                how = "rt:" + rhow;
                if (t2 == null) { Append("skinreg rt readback FAIL " + rerr); return; }
            }
            else
            {
                try { t2 = tex.TryCast<Texture2D>(); } catch { }
                if (t2 == null) { Append("skinreg unsupported probe=" + TexTypeName(tex)); return; }
            }
            int w = 0, h = 0, id = 0;
            try { w = t2.width; h = t2.height; id = tex.GetInstanceID(); } catch { }
            Color32[] px = null;
            try { px = t2.GetPixels32(); }
            catch (Exception e) { Append("skinreg GetPixels32 FAIL " + e.Message); return; }
            if (px == null || px.Length == 0 || w < 1) { Append("skinreg noPixels"); return; }
            h = px.Length / w;
            Append("skinreg slot=_Create_jm_main_skin_head type=" + TexTypeName(tex) + " read=" + how
                + " id=" + id + " size=" + w + "x" + h + " pixels=" + px.Length);
            RegLine(px, w, h, "whole", 0, 0, w, h);
            for (int gy = 0; gy < 4; gy++)
            {
                int y0 = (int)((long)gy * h / 4);
                int y1 = (int)((long)(gy + 1) * h / 4);
                for (int gx = 0; gx < 4; gx++)
                {
                    int x0 = (int)((long)gx * w / 4);
                    int x1 = (int)((long)(gx + 1) * w / 4);
                    RegLine(px, w, h, "cell-" + gx + "-" + gy, x0, y0, x1, y1);
                }
            }
            // five boxes as fractions of the texture (y measured from the bottom, Unity pixel order)
            string[] names = { "forehead", "cheek-left", "cheek-right", "lip", "chin" };
            double[] bx0 = { 0.30, 0.10, 0.65, 0.40, 0.35 };
            double[] bx1 = { 0.70, 0.35, 0.90, 0.60, 0.65 };
            double[] by0 = { 0.55, 0.40, 0.40, 0.20, 0.05 };
            double[] by1 = { 0.85, 0.65, 0.65, 0.38, 0.20 };
            for (int i = 0; i < names.Length; i++)
            {
                int x0 = (int)(bx0[i] * w), x1 = (int)(bx1[i] * w);
                int y0 = (int)(by0[i] * h), y1 = (int)(by1[i] * h);
                RegLine(px, w, h, names[i], x0, y0, x1, y1);
            }
            // flat grey or painted content: quantise each channel to 1/16 and count distinct colours
            bool[] seen = new bool[4096];
            bool[] seenA = new bool[256];
            int nd = 0, na = 0;
            for (int i = 0; i < px.Length; i++)
            {
                Color32 q = px[i];
                int key = ((q.r >> 4) << 8) | ((q.g >> 4) << 4) | (q.b >> 4);
                if (!seen[key]) { seen[key] = true; nd++; }
                if (!seenA[q.a]) { seenA[q.a] = true; na++; }
            }
            Append("skinreg quant q=16 distinct=" + nd + "/4096 alphaDistinct=" + na + "/256"
                + " src=" + c.outName);
        }
        catch (Exception e) { Append("skinreg FAIL " + e.Message); }
    }

    static void LogMatDiag(HumanCustom hc, Cmd c)
    {
        try
        {
            var hu = hc.Human;
            if (hu == null) { Append("mat shot no Human"); return; }
            var face = hu.face;
            if (face == null) { Append("mat shot no face"); return; }
            MatVisit(face, "shot", false, null, null, null, MaskAll);
            LogFaceTex(face, "shot");
            LogMatPropsShot(face, c);
        }
        catch (Exception e) { Append("mat shot FAIL " + e.Message); }
    }

    // ---- renderer scoping: every material pass can be narrowed to one drawable so an ablation cannot
    //      destroy the rest of the face. Tags: Face, Eyebrow, EyelashUp, EyelashDown, Eyelid, Eye.
    //      Scope 0 means "all six", which is the historical behaviour and stays byte-compatible. ----
    const int BitFace = 1, BitBrow = 2, BitLashUp = 4, BitLashDown = 8, BitEyelid = 16, BitEye = 32;
    const int MaskAll = 63;

    static int ScopeTag(string s)
    {
        if (string.IsNullOrEmpty(s)) return 0;
        string t = s.Trim();
        if (string.Equals(t, "Face", StringComparison.OrdinalIgnoreCase)) return BitFace;
        if (string.Equals(t, "Eyebrow", StringComparison.OrdinalIgnoreCase)) return BitBrow;
        if (string.Equals(t, "EyelashUp", StringComparison.OrdinalIgnoreCase)) return BitLashUp;
        if (string.Equals(t, "EyelashDown", StringComparison.OrdinalIgnoreCase)) return BitLashDown;
        if (string.Equals(t, "Eyelid", StringComparison.OrdinalIgnoreCase)) return BitEyelid;
        if (string.Equals(t, "Eye", StringComparison.OrdinalIgnoreCase)) return BitEye;
        return 0;
    }

    static string ScopeName(int bit)
    {
        if (bit == BitFace) return "Face";
        if (bit == BitBrow) return "Eyebrow";
        if (bit == BitLashUp) return "EyelashUp";
        if (bit == BitLashDown) return "EyelashDown";
        if (bit == BitEyelid) return "Eyelid";
        if (bit == BitEye) return "Eye";
        return "?";
    }

    static string MaskText(int mask)
    {
        if (mask == 0) mask = MaskAll;
        string s = "";
        int[] bits = { BitFace, BitBrow, BitLashUp, BitLashDown, BitEyelid, BitEye };
        for (int i = 0; i < bits.Length; i++) if ((mask & bits[i]) != 0) s += (s.Length == 0 ? "" : ",") + ScopeName(bits[i]);
        return s.Length == 0 ? "none" : s;
    }

    static int TagBit(string tag)
    {
        if (tag == "rendFace") return BitFace;
        if (tag == "rendEyebrow") return BitBrow;
        if (tag == "rendEyelineUp") return BitLashUp;
        if (tag == "rendEyelineDown") return BitLashDown;
        if (tag == "rendEyelid") return BitEyelid;
        return BitEye;
    }

    // "Tag:rest" -> scope + rest; returns false when the prefix is not a known tag
    static bool SplitScope(string raw, out int scope, out string rest)
    {
        scope = 0;
        rest = raw;
        if (raw == null) return true;
        int c = raw.IndexOf(':');
        if (c <= 0) return true;
        string pre = raw.Substring(0, c).Trim();
        int b = ScopeTag(pre);
        if (b == 0) return false;
        scope = b;
        rest = raw.Substring(c + 1).Trim();
        return true;
    }

    // comma list of tags -> mask; unknown tokens are reported and dropped
    static int ScopeMask(string spec, string key)
    {
        if (string.IsNullOrEmpty(spec)) return 0;
        int mask = 0;
        string[] ps = spec.Split(',');
        for (int i = 0; i < ps.Length; i++)
        {
            string t = ps[i].Trim();
            if (t.Length == 0) continue;
            int b = ScopeTag(t);
            if (b == 0) { Append("matScope unknown tag '" + t + "' in " + key + " ignored"); continue; }
            mask |= b;
        }
        return mask;
    }

    static void MatVisit(HumanFace face, string phase, bool white, float? mr, float? mg, float? mb, int mask)
    {
        MatWalk(face, phase, mask, delegate (Renderer r, string tag, int bit) { MatOne(r, tag, phase, white, mr, mg, mb); });
    }

    // the drawables whose materials carry the face tint; rendFace holds skin + the injected
    // cheek/nose/lip/lipline/eyeshadow makeup slots (rendEye[] holds one per eye)
    static void MatWalk(HumanFace face, string phase, Action<Renderer, string> fn)
    {
        MatWalk(face, phase, MaskAll, delegate (Renderer r, string tag, int bit) { fn(r, tag); });
    }

    static void MatWalk(HumanFace face, string phase, int mask, Action<Renderer, string, int> fn)
    {
        if (mask == 0) mask = MaskAll;
        VisitMat(face.rendFace, "rendFace", mask, fn);
        VisitMat(face.rendEyebrow, "rendEyebrow", mask, fn);
        VisitMat(face.rendEyelineUp, "rendEyelineUp", mask, fn);
        VisitMat(face.rendEyelineDown, "rendEyelineDown", mask, fn);
        VisitMat(face.rendEyelid, "rendEyelid", mask, fn);
        if ((mask & BitEye) == 0) return;
        try
        {
            var eye = face.rendEye;
            if (eye == null || eye.Length == 0) Append("mat " + phase + " rendEye=null");
            else for (int i = 0; i < eye.Length; i++) fn(eye[i], "rendEye[" + i + "]", BitEye);
        }
        catch (Exception e) { Append("mat " + phase + " rendEye FAIL " + e.Message); }
    }

    static void VisitMat(Renderer r, string tag, int mask, Action<Renderer, string, int> fn)
    {
        int b = TagBit(tag);
        if ((mask & b) == 0) return;
        fn(r, tag, b);
    }

    static Material MatOf(Renderer r, string tag, string phase)
    {
        if (r == null) { Append("mat " + phase + " " + tag + "=null"); return null; }
        Material m = null;
        try { m = r.sharedMaterial; }
        catch (Exception e) { Append("mat " + phase + " " + tag + " sharedMaterial FAIL " + e.Message); }
        if (m == null) { try { m = r.material; } catch { } }
        if (m == null) { Append("mat " + phase + " " + tag + " no material"); return null; }
        return m;
    }

    static void MatOne(Renderer r, string tag, string phase, bool white, float? mr, float? mg, float? mb)
    {
        Material m = MatOf(r, tag, phase);
        if (m == null) return;
        DumpMat(m, tag, phase);
        if (white) WhitenMat(m, tag);
        if (mr.HasValue || mg.HasValue || mb.HasValue) PaintMain(m, tag, mr, mg, mb);
    }

    static void DumpMat(Material m, string tag, string phase)
    {
        string sh = "?", nm = "?";
        try { nm = m.name; } catch { }
        try { sh = m.shader != null ? m.shader.name : "null"; } catch { }
        string present = "", absent = "";
        int np = 0;
        for (int i = 0; i < MatProps.Length; i++)
        {
            string p = MatProps[i];
            bool has = false;
            try { has = m.HasProperty(p); } catch { }
            if (!has) { absent += p + " "; continue; }
            np++;
            string v = "err";
            try { v = C(m.GetColor(p)); } catch { }
            present += p + "=" + v + " ";
        }
        Append("matdump " + phase + " " + tag + " mat=" + nm + " shader=" + sh + " present=" + np + "/" + MatProps.Length);
        Append("matdump " + phase + " " + tag + " vals: " + (present.Length > 0 ? present.Trim() : "-"));
        Append("matdump " + phase + " " + tag + " absent: " + (absent.Length > 0 ? absent.Trim() : "-"));
        // colour properties the shader declares that this list does not name -> an unnamed tint source
        string other = "";
        try
        {
            var sh2 = m.shader;
            if (sh2 == null) other = "no shader";
            else
            {
                int cnt = sh2.GetPropertyCount();
                for (int i = 0; i < cnt; i++)
                {
                    string pn;
                    try { pn = sh2.GetPropertyName(i); } catch { continue; }
                    bool isColor;
                    try { isColor = sh2.GetPropertyType(i) == UnityEngine.Rendering.ShaderPropertyType.Color; } catch { continue; }
                    if (!isColor || KnownProp(pn)) continue;
                    string v = "err";
                    try { v = C(m.GetColor(pn)); } catch { }
                    other += pn + "=" + v + (SkipProp(pn) ? "[vec]" : "") + " ";
                }
            }
        }
        catch (Exception e) { other = "enum FAIL " + e.Message; }
        Append("matdump " + phase + " " + tag + " otherColor: " + (other.Length > 0 ? other.Trim() : "-"));

        // float-like properties as plain numbers: brow width/length, light influence, shadow/cutoff
        string fl = "";
        int nf = 0;
        for (int i = 0; i < FloatProps.Length; i++)
        {
            string p = FloatProps[i];
            bool has = false;
            try { has = m.HasProperty(p); } catch { }
            if (!has) { fl += p + "=absent "; continue; }
            string v = "err";
            try { v = F3(m.GetFloat(p)); } catch { }
            fl += p + "=" + v + " ";
            nf++;
        }
        try
        {
            var sh3 = m.shader;
            if (sh3 != null)
            {
                int cnt = sh3.GetPropertyCount();
                for (int i = 0; i < cnt; i++)
                {
                    string pn;
                    try { pn = sh3.GetPropertyName(i); } catch { continue; }
                    if (string.IsNullOrEmpty(pn) || KnownFloat(pn) || SkipProp(pn)) continue;
                    bool isF;
                    try
                    {
                        var pt = sh3.GetPropertyType(i);
                        isF = pt == UnityEngine.Rendering.ShaderPropertyType.Float || pt == UnityEngine.Rendering.ShaderPropertyType.Range;
                    }
                    catch { continue; }
                    if (!isF) continue;
                    string v = "err";
                    try { v = F3(m.GetFloat(pn)); } catch { }
                    fl += pn + "=" + v + " ";
                    nf++;
                }
            }
        }
        catch (Exception e) { fl += "enum FAIL " + e.Message + " "; }
        Append("matdump " + phase + " " + tag + " floats(" + nf + "): " + (fl.Length > 0 ? fl.Trim() : "-"));
    }

    static void WhitenMat(Material m, string tag)
    {
        var names = new List<string>();
        for (int i = 0; i < MatProps.Length; i++)
            if (!names.Contains(MatProps[i])) names.Add(MatProps[i]);
        int extra = AddShaderColors(m, names);       // shader-declared colour props not in the list
        int changed = 0, seen = 0;
        string list = "";
        for (int i = 0; i < names.Count; i++)
        {
            string p = names[i];
            try
            {
                if (!m.HasProperty(p)) continue;
                seen++;
                Color old = m.GetColor(p);
                if (old.r >= 1f && old.g >= 1f && old.b >= 1f && old.a >= 1f) continue;
                m.SetColor(p, new Color(1f, 1f, 1f, 1f));
                Append("matwhite " + tag + " " + p + " " + C(old) + " -> (1,1,1,1)");
                list += p + " ";
                changed++;
            }
            catch (Exception e) { Append("matwhite " + tag + " " + p + " FAIL " + e.Message); }
        }
        string mn = "?";
        try { mn = m.name; } catch { }
        Append("matwhite " + tag + " mat=" + mn + " changed=" + changed + "/" + seen
            + " shaderExtra=" + extra + " [" + list.Trim() + "]");
    }

    // catch-all: colour-typed properties the shader declares that the fixed list does not name
    static int AddShaderColors(Material m, List<string> names)
    {
        int added = 0;
        try
        {
            var sh = m.shader;
            if (sh == null) return 0;
            int cnt = sh.GetPropertyCount();
            for (int i = 0; i < cnt; i++)
            {
                string pn;
                try { pn = sh.GetPropertyName(i); } catch { continue; }
                bool isColor;
                try { isColor = sh.GetPropertyType(i) == UnityEngine.Rendering.ShaderPropertyType.Color; } catch { continue; }
                if (!isColor || SkipProp(pn) || names.Contains(pn)) continue;
                names.Add(pn);
                added++;
            }
        }
        catch { }
        return added;
    }

    static void PaintMain(Material m, string tag, float? r, float? g, float? b)
    {
        try
        {
            if (!m.HasProperty("_Color")) { Append("mat paint " + tag + " no _Color"); return; }
            Color old = m.GetColor("_Color");
            Color nw = Merge(old, r, g, b);          // alpha untouched
            m.SetColor("_Color", nw);
            string mn = "?";
            try { mn = m.name; } catch { }
            Append("mat paint " + tag + " mat=" + mn + " _Color " + C(old) + " -> " + C(nw) + " (alpha kept)");
        }
        catch (Exception e) { Append("mat paint " + tag + " FAIL " + e.Message); }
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

    // =====================================================================================
    // v52: visibility (head / body), bone-anchored camera presets, expressions, poses, facts.
    // Everything here is per-shot state derived from cmd.json; nothing is written to the game dir.
    // =====================================================================================

    static Dictionary<string, Transform> boneCache;
    static List<Renderer> visRends;
    static List<bool> visInit;

    // body mode filters: genitals, condom prop, crotch/nipple decals. Names are HC's own renderer names
    // (o_dankon / o_dan_f / o_gomu are the three the head-only mode already listed as "must hide").
    static readonly string[] NsfwTokens =
    {
        "o_dankon", "o_dan_f", "o_gomu", "cf_O_kokan", "o_kokan", "cf_O_ana", "cf_O_bnip",
        "o_bnip", "cf_O_nip", "o_nip", "cf_t_okan", "o_okan"
    };

    static bool IsBody(Cmd c) { return c != null && (c.subject.Equals("body", StringComparison.OrdinalIgnoreCase) || c.subject.Equals("full", StringComparison.OrdinalIgnoreCase)); }

    static bool IsHeadPiece(string nm)
    {
        foreach (var k in HeadKeep) if (nm.StartsWith(k, StringComparison.OrdinalIgnoreCase)) return true;
        return false;
    }

    // comma list of case-insensitive name substrings; "*" alone = everything
    static bool MatchList(string nm, string list)
    {
        if (string.IsNullOrEmpty(list)) return false;
        foreach (var raw in list.Split(','))
        {
            string t = raw.Trim();
            if (t.Length == 0) continue;
            if (t == "*") return true;
            if (nm.IndexOf(t, StringComparison.OrdinalIgnoreCase) >= 0) return true;
        }
        return false;
    }

    static string NsfwToken(string nm)
    {
        foreach (var t in NsfwTokens) if (nm.IndexOf(t, StringComparison.OrdinalIgnoreCase) >= 0) return t;
        return null;
    }

    // Renderers are re-enabled from the state the game itself set, so nothing that the game disabled
    // (inactive outfit slots, unused accessory points) can be resurrected by the bridge.
    // The renderer set is NOT stable: loading a head or an outfit destroys the old pieces and creates
    // new ones, and the cached list then holds 13 dead references (head renderers vanish -> no face
    // renderers, no head pieces). Restore every known renderer to the state the game had put it in,
    // then re-scan; pieces that appear for the first time keep their current (game-set) state.
    static void RefreshVisCache()
    {
        try
        {
            if (human == null) return;
            if (visRends != null)
            {
                for (int i = 0; i < visRends.Count; i++)
                {
                    var r = visRends[i];
                    if (r == null) continue;
                    try { if (r.enabled != visInit[i]) r.enabled = visInit[i]; } catch { }
                }
            }
            var next = new List<Renderer>();
            var init = new List<bool>();
            foreach (var r in human.gameObject.GetComponentsInChildren<Renderer>(true))
            {
                if (r == null) continue;
                next.Add(r); init.Add(r.enabled);
            }
            int before = visRends != null ? visRends.Count : 0;
            visRends = next; visInit = init;
            int face = 0, head = 0;
            foreach (var r in visRends) { string nm = r.name ?? ""; if (nm.StartsWith("cf_O_face", StringComparison.OrdinalIgnoreCase)) face++; if (IsHeadPiece(nm)) head++; }
            Append("renderer cache " + before + " -> " + visRends.Count + " (headpieces=" + head + " face=" + face + ")");
        }
        catch (Exception e) { Append("RefreshVisCache " + e.Message); }
    }

    static void ApplyVisibility(HumanCustom hc, Cmd c)
    {
        try
        {
            if (human == null) return;
            if (visRends == null)
            {
                visRends = new List<Renderer>();
                visInit = new List<bool>();
                foreach (var r in human.gameObject.GetComponentsInChildren<Renderer>(true))
                {
                    if (r == null) continue;
                    visRends.Add(r);
                    visInit.Add(r.enabled);
                }
                Append("visibility cache " + visRends.Count + " renderers");
            }
            bool body = IsBody(c);
            int keep = 0, hidden = 0, skipInitDisabled = 0; var nsfwHit = new List<string>();
            for (int i = 0; i < visRends.Count; i++)
            {
                var r = visRends[i];
                if (r == null) continue;
                string nm = r.name ?? "";
                // v64: same rule as the H path - head mode may only keep pieces the game itself
                // had ENABLED; never resurrect a game-disabled renderer just because its name matches.
                bool want = body ? visInit[i] : (visInit[i] && IsHeadPiece(nm));
                if (!body && IsHeadPiece(nm) && !visInit[i]) skipInitDisabled++;
                if (body && c != null && c.nsfw != 0)
                {
                    string tok = NsfwToken(nm);
                    if (tok != null) { want = false; if (!nsfwHit.Contains(tok)) nsfwHit.Add(tok); }
                }
                if (c != null && MatchList(nm, c.show)) want = true;
                if (c != null && MatchList(nm, c.hide)) want = false;
                if (r.enabled != want)
                {
                    try { r.enabled = want; } catch { }
                }
                if (want) keep++; else hidden++;
            }
            Append("visibility mode=" + (body ? "body" : "head") + " keep=" + keep + " hidden=" + hidden
                + " initDisabledSkipped=" + skipInitDisabled
                + (nsfwHit.Count > 0 ? " nsfwFiltered=" + string.Join("/", nsfwHit.ToArray()) : ""));
        }
        catch (Exception e) { Append("ApplyVisibility " + e.Message); }
    }

    static int LayerMaskOfKeptRenderers()
    {
        int mask = 0;
        if (visRends == null) return headLayerMask;
        foreach (var r in visRends)
        {
            if (r == null || !r.enabled) continue;
            mask |= 1 << r.gameObject.layer;
        }
        if (mask != 0) headLayerMask = mask;
        return mask;
    }

    // v57: LoadChara replaces the skeleton across many frames (async bundle loads), and hc.Human may
    // stay bound to the destroyed old instance meanwhile. So a card op arms a pending rebind that is
    // retried every tick until a Human with a real skeleton (>200 transforms incl. cf_j_head) is
    // found - then, and only then, the caches are released from it. Never a per-frame rebuild once
    // settled (pending is cleared).
    static int rebindTries;
    static void TryRebind(HumanCustom hc)
    {
        if (!rebindPending || hc == null) return;
        var cands = new List<Human>();
        try { var h0 = hc.Human; if (h0 != null) cands.Add(h0); } catch { }
        try
        {
            foreach (var h2 in UnityEngine.Object.FindObjectsOfType<HumanCustom>())
            {
                try
                {
                    var hx = h2 != null ? h2.Human : null;
                    if (hx != null && !cands.Contains(hx)) cands.Add(hx);
                }
                catch { }
            }
        }
        catch { }
        foreach (var hu in cands)
        {
            human = hu;
            RebuildBoneCache();   // destroyed instance -> caught inside -> count stays 0
            if (boneCache != null && boneCache.Count < 10)
            {
                // v60 fallback: the Human data object is alive but its gameObject is dead/incomplete;
                // the skeleton actually hangs under the live HumanCustom hierarchy.
                try
                {
                    foreach (var t in hc.GetComponentsInChildren<Transform>(true))
                    {
                        if (t == null) continue;
                        string tn = t.name ?? "";
                        if (tn.Length > 0) boneCache[tn] = t;
                    }
                }
                catch { }
            }
            if (boneCache != null && boneCache.Count > 200 && boneCache.ContainsKey("cf_j_head"))
            {
                visRends = null;  // renderer set belonged to the old instance; RefreshVisCache re-scans
                rebindPending = false; rebindTries = 0;
                Append("rebind ok bones=" + boneCache.Count);
                return;
            }
        }
        if (rebindTries % 100 == 99)
        {
            string cd = "";
            try { cd = " cnt=" + (boneCache == null ? -1 : boneCache.Count); } catch { }
            Append("rebind try " + rebindTries + " cands=" + cands.Count + cd);
        }
        if (++rebindTries > 900) { rebindPending = false; Append("rebind give up after 900 tries"); }
    }

    // Cheap identity guard for the vis-refresh point: follow an instance swap without rebuilding
    // unless hc.Human actually changed. A live pending rebind owns the caches instead.
    static void RebindHuman(HumanCustom hc, string why)
    {
        if (hc == null || rebindPending) return;
        Human hu = null;
        try { hu = hc.Human; } catch { return; }
        if (hu == null) return;
        if (ReferenceEquals(hu, human) && ReferenceEquals(hu, boneOwner)) return;
        human = hu;
        RebuildBoneCache();
        visRends = null;
        Append("rebind " + why + " (instance swap) bones=" + (boneCache == null ? -1 : boneCache.Count));
    }

    static void RebuildBoneCache()
    {
        try
        {
            boneCache = new Dictionary<string, Transform>(StringComparer.OrdinalIgnoreCase);
            boneOwner = human;   // v56: remember which instance the cache belongs to
            if (human == null) return;
            foreach (var t in human.gameObject.GetComponentsInChildren<Transform>(true))
            {
                if (t == null) continue;
                string nm = t.name ?? "";
                if (nm.Length == 0) continue;
                if (!boneCache.ContainsKey(nm)) boneCache[nm] = t;
            }
            Append("bone cache " + boneCache.Count + " transforms");
        }
        catch (Exception e) { Append("RebuildBoneCache " + e.Message); }
    }

    static Transform Bone(string name)
    {
        if (string.IsNullOrEmpty(name)) return null;
        if (boneCache == null) RebuildBoneCache();
        Transform t;
        if (boneCache != null && boneCache.TryGetValue(name, out t) && t != null) return t;
        return null;
    }

    struct PartDef
    {
        public string bone;
        public Vector3 off;     // world-space offset from the bone position
        public Vector3 size;    // nominal box the camera must cover
        public string label;
    }

    // Nominal boxes come from the HC skeleton (cf_j_* bones measured in the truth dumps):
    // head->cf_j_head, chest->cf_j_spine03, pelvis->cf_j_waist02, knee->cf_j_leg01,
    // ankle->cf_j_leg03, foot->cf_j_foot, elbow->cf_j_forearm01, wrist->cf_j_hand.
    static PartDef ResolvePart(string part, string side)
    {
        string S = (side ?? "L").Trim().ToUpperInvariant() == "R" ? "R" : "L";
        var p = new PartDef();
        string k = (part ?? "").Trim().ToLowerInvariant();
        switch (k)
        {
            case "": case "head": p.bone = "cf_j_head"; p.off = new Vector3(0f, 0.11f, 0f); p.size = new Vector3(0.20f, 0.30f, 0.22f); p.label = "head"; break;
            case "face": p.bone = "cf_j_head"; p.off = new Vector3(0f, 0.06f, 0f); p.size = new Vector3(0.17f, 0.22f, 0.18f); p.label = "face"; break;
            case "neck": p.bone = "cf_j_neck"; p.off = new Vector3(0f, 0.02f, 0f); p.size = new Vector3(0.16f, 0.20f, 0.16f); p.label = "neck"; break;
            case "chest": case "bust": p.bone = "cf_j_spine03"; p.off = Vector3.zero; p.size = new Vector3(0.40f, 0.32f, 0.30f); p.label = "chest"; break;
            case "waist": case "hip": case "hips": case "pelvis": p.bone = "cf_j_waist02"; p.off = Vector3.zero; p.size = new Vector3(0.38f, 0.28f, 0.30f); p.label = "waist"; break;
            case "torso": case "body": p.bone = "cf_j_spine03"; p.off = new Vector3(0f, -0.17f, 0f); p.size = new Vector3(0.46f, 0.66f, 0.32f); p.label = "torso"; break;
            case "arm": case "upperarm": case "shoulder": p.bone = "cf_j_arm00_" + S; p.off = new Vector3(0f, -0.14f, 0f); p.size = new Vector3(0.18f, 0.36f, 0.18f); p.label = "arm"; break;
            case "forearm": case "elbow": p.bone = "cf_j_forearm01_" + S; p.off = new Vector3(0f, -0.12f, 0f); p.size = new Vector3(0.14f, 0.30f, 0.14f); p.label = "forearm"; break;
            case "hand": case "wrist": case "palm": p.bone = "cf_j_hand_" + S; p.off = new Vector3(0f, -0.02f, 0.02f); p.size = new Vector3(0.11f, 0.12f, 0.16f); p.label = "hand"; break;
            case "finger": case "fingers": p.bone = "cf_j_index01_" + S; p.off = new Vector3(0f, 0f, 0.02f); p.size = new Vector3(0.08f, 0.06f, 0.12f); p.label = "fingers"; break;
            case "leg": case "thigh": p.bone = "cf_j_thigh00_" + S; p.off = new Vector3(0f, -0.20f, 0f); p.size = new Vector3(0.22f, 0.46f, 0.24f); p.label = "leg"; break;
            case "knee": p.bone = "cf_j_leg01_" + S; p.off = Vector3.zero; p.size = new Vector3(0.18f, 0.26f, 0.20f); p.label = "knee"; break;
            case "shin": case "calf": case "lowerleg": p.bone = "cf_j_leg01_" + S; p.off = new Vector3(0f, -0.18f, 0f); p.size = new Vector3(0.18f, 0.38f, 0.20f); p.label = "shin"; break;
            case "foot": case "ankle": p.bone = "cf_j_foot_" + S; p.off = new Vector3(0f, 0.0f, 0.04f); p.size = new Vector3(0.11f, 0.10f, 0.27f); p.label = "foot"; break;
            case "toes": case "toe": p.bone = "cf_j_toes_" + S; p.off = new Vector3(0f, 0f, 0.03f); p.size = new Vector3(0.10f, 0.06f, 0.13f); p.label = "toes"; break;
            case "full": case "whole": case "all": p.bone = "cf_j_root"; p.off = new Vector3(0f, 0.85f, 0f); p.size = new Vector3(0.60f, 1.75f, 0.55f); p.label = "full"; break;
            default: p.bone = "cf_j_head"; p.off = new Vector3(0f, 0.11f, 0f); p.size = new Vector3(0.20f, 0.30f, 0.22f); p.label = "head(fallback:" + k + ")"; break;
        }
        return p;
    }

    // cf_j_head is the skull bone, several centimetres above the eyes: aiming a camera at it frames the
    // forehead. The head accessories and skin are separate renderers around that bone, so union their
    // bounds instead - that box is the visible head (hair included).
    static bool TryHeadBounds(out Vector3 ctr, out Vector3 size)
    {
        ctr = Vector3.zero; size = Vector3.zero;
        var t = Bone("cf_j_head");
        if (t == null) return false;
        Vector3 hp = t.position;
        var rends = new List<Renderer>();
        try { if (human != null) foreach (var r in human.gameObject.GetComponentsInChildren<Renderer>(true)) rends.Add(r); } catch { }
        if (rends.Count == 0)
        {
            // the maker/H Human wrapper can be bound to another instance, so fall back to the scene
            try
            {
                var arr = UnityEngine.Object.FindObjectsOfType(Il2CppInterop.Runtime.Il2CppType.Of<Renderer>());
                if (arr != null) foreach (var o in arr) { if (o == null) continue; var rr = o.TryCast<Renderer>(); if (rr != null) rends.Add(rr); }
            }
            catch { }
        }
        bool any = false;
        Bounds box = new Bounds(hp, Vector3.zero);
        foreach (var r in rends)
        {
            if (r == null) continue;
            bool live = false; try { live = r.enabled && r.gameObject.activeInHierarchy; } catch { }
            if (!live) continue;
            Bounds rb; try { rb = r.bounds; } catch { continue; }
            if (rb.size.sqrMagnitude < 1e-6f) continue;
            if ((rb.center - hp).sqrMagnitude > 0.09f) continue;   // 0.30 m around the head bone
            if (!any) { box = rb; any = true; } else box.Encapsulate(rb);
        }
        if (!any) return false;
        ctr = box.center; size = box.size;
        return true;
    }

    // Where the face actually landed in the picture: viewport rect of the cf_O_face bounds. A shot is
    // only usable when this rect sits inside the frame with a margin, which is what the runner checks.
    static void LogFaceLandmark(Camera cam)
    {
        try
        {
            Renderer faceR = null;
            foreach (var r in FaceRenderers())
            {
                if (r == null) continue;
                string nm = ""; try { nm = r.name ?? ""; } catch { }
                if (nm.Equals("cf_O_face", StringComparison.OrdinalIgnoreCase)) { faceR = r; break; }
            }
            if (faceR == null) { Append("landmark face=notfound"); return; }
            Bounds b = faceR.bounds;
            Vector3 mn = b.min, mx = b.max;
            float x0 = 2f, y0 = 2f, x1 = -1f, y1 = -1f;
            int behind = 0;
            for (int i = 0; i < 8; i++)
            {
                Vector3 corner = new Vector3((i & 1) == 0 ? mn.x : mx.x,
                                             (i & 2) == 0 ? mn.y : mx.y,
                                             (i & 4) == 0 ? mn.z : mx.z);
                Vector3 vp = cam.WorldToViewportPoint(corner);
                if (vp.z <= 0f) { behind++; continue; }
                if (vp.x < x0) x0 = vp.x; if (vp.x > x1) x1 = vp.x;
                if (vp.y < y0) y0 = vp.y; if (vp.y > y1) y1 = vp.y;
            }
            if (x1 < x0) { Append("landmark face=behind"); return; }
            Append("landmark face=" + x0.ToString("0.###") + "," + y0.ToString("0.###") + ","
                + x1.ToString("0.###") + "," + y1.ToString("0.###")
                + " ctr=" + ((x0 + x1) * 0.5f).ToString("0.###") + "," + ((y0 + y1) * 0.5f).ToString("0.###")
                + " size=" + b.size.ToString() + " behind=" + behind);
        }
        catch (Exception e) { Append("landmark " + e.Message); }
    }

    static void ResolveFraming(HumanCustom hc, Cmd c, out Vector3 target, out Vector3 size, out string boneUsed)
    {
        string part = c.part ?? "";
        if (part.Length == 0) part = IsBody(c) ? "torso" : "head";
        PartDef pd = ResolvePart(part, c.side);
        if (!string.IsNullOrEmpty(c.anchor))
        {
            pd.bone = c.anchor.Trim();
            pd.off = Vector3.zero;
            pd.size = new Vector3(0.30f, 0.30f, 0.30f);
            pd.label = "anchor:" + pd.bone;
        }
        if (c.box.x > 0f || c.box.y > 0f || c.box.z > 0f)
        {
            if (c.box.x > 0f) pd.size.x = c.box.x;
            if (c.box.y > 0f) pd.size.y = c.box.y;
            if (c.box.z > 0f) pd.size.z = c.box.z;
            pd.label += "+box";
        }

        Vector3 basePos = new Vector3(0f, 1.4f, 0f);
        boneUsed = pd.bone;
        var t = Bone(pd.bone);
        if (t != null) basePos = t.position;
        else
        {
            Append("frame: bone '" + pd.bone + "' not found, using fallback anchor");
            try { if (human != null) basePos = human.transform.position + new Vector3(0f, 1.4f, 0f); } catch { }
            boneUsed = pd.bone + "(missing)";
        }
        target = basePos + pd.off + c.targetOff;
        size = pd.size;
        if (part == "head" || part == "face" || part == "headface")
        {
            Vector3 hc2, hs2;
            if (TryHeadBounds(out hc2, out hs2))
            {
                target = hc2 + c.targetOff;
                size = hs2;
                boneUsed = "head-bounds";
            }
        }
        Append("part=" + pd.label);
    }

    // HC character faces +Z, so yaw 0 puts the camera in front of the face and yaw 180 behind it.
    // left/right are the character's own sides (-X is her left when she faces +Z).
    static bool DirAngles(string dir, out float yaw, out float pitch)
    {
        yaw = 0f; pitch = 0f;
        string k = (dir ?? "").Trim().ToLowerInvariant();
        switch (k)
        {
            case "front": case "f": pitch = 5f; return true;
            case "back": case "b": yaw = 180f; pitch = 5f; return true;
            case "left": case "l": yaw = -90f; return true;
            case "right": case "r": yaw = 90f; return true;
            case "up": case "top": pitch = 78f; return true;
            case "down": case "bottom": pitch = -55f; return true;
            case "three": case "threequarter": case "3q": case "quarter": yaw = 35f; pitch = 10f; return true;
        }
        float a;
        if (float.TryParse(k, NumberStyles.Float, CultureInfo.InvariantCulture, out a)) { yaw = a; return true; }
        return false;
    }

    // ---- expressions: the maker changes faces by pattern index, not by blendshape name ----
    // HumanFace exposes ChangeEyebrowPtn / ChangeEyesPtn / ChangeMouthPtn (int ptn, bool blend) and
    // ChangeMouthOpenMax; the meaning of each index lives in the game's own Pattern enum, which
    // exprDump prints so a name can be resolved without guessing. Blendshape writes stay available as
    // an escape hatch: "bs:<channel substring>=<weight>".

    // Face pieces are not found by scanning the character root: the head is its own object and the
    // cached renderer list goes stale the moment a head is reloaded. Ask HumanFace for the renderers
    // it actually drives, then top up with a live name scan (cf_O_* = face / eye / lash / brow / tooth).
    // Mesh.blendShapeCount / GetBlendShapeName are not reliable on every mesh this build hands out (the
    // maker's face meshes answer 0 / throw), while the shape channel table is present. Both helpers fall
    // back to channels[i].name, which is index-aligned with SetBlendShapeWeight.
    // Central place for the mesh channel API. Object.Mesh exposes blendShapeCount / GetBlendShapeName
    // through the interop layer; both are wrapped so a mesh that answers 0 does not silently disable
    // the whole expression path (that is what made exprDump print nothing).
    static int BlendCount(Mesh m)
    {
        if (m == null) return 0;
        int n = 0;
        try { n = m.blendShapeCount; } catch { n = 0; }
        return n;
    }

    static string BlendName(Mesh m, int i)
    {
        if (m == null || i < 0) return null;
        string nm = null;
        try { nm = m.GetBlendShapeName(i); } catch { nm = null; }
        return string.IsNullOrEmpty(nm) ? null : nm;
    }

    static List<Renderer> FaceRenderers()
    {
        var l = new List<Renderer>();
        var seen = new HashSet<int>();
        Action<Renderer> add = r =>
        {
            if (r == null) return;
            int id = 0; try { id = r.GetInstanceID(); } catch { }
            if (id != 0 && seen.Contains(id)) return;
            if (id != 0) seen.Add(id);
            l.Add(r);
        };
        try
        {
            if (human != null)
            {
                var face = human.face;
                if (face != null)
                {
                    add(face.rendFace); add(face.rendEyebrow); add(face.rendEyelineUp);
                    add(face.rendEyelineDown); add(face.rendEyelid); add(face.rendEyeline); add(face.rendTongueFace);
                    try { var eye = face.rendEye; if (eye != null) for (int i = 0; i < eye.Length; i++) add(eye[i]); } catch { }
                }
            }
        }
        catch { }
        try
        {
            if (human != null)
            {
                foreach (var r in human.gameObject.GetComponentsInChildren<Renderer>(true))
                {
                    if (r == null) continue;
                    string nm = r.name ?? "";
                    if (nm.StartsWith("cf_O_", StringComparison.OrdinalIgnoreCase)) add(r);
                }
            }
        }
        catch { }
        if (l.Count == 0)
        {
            // whole-scene fallback: match the face piece meshes by the game's own names, so expr works
            // even when HumanFace's renderer members are unbound. Object.FindObjectsOfType finds scene
            // instances; Resources.FindObjectsOfTypeAll additionally reaches inactive/instantiated ones.
            var want = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
                "cf_O_face", "cf_O_eyelid", "cf_O_eyelash_up", "cf_O_mayuge", "cf_O_tooth",
                "o_tango", "cf_O_canine", "cf_O_namida_M", "cf_O_namida_S", "cf_O_namida_L" };
            var found = new List<Il2CppSystem.Object>();
            try
            {
                var arr = UnityEngine.Object.FindObjectsOfType(
                    Il2CppInterop.Runtime.Il2CppType.Of<SkinnedMeshRenderer>());
                if (arr != null) foreach (var o1 in arr) found.Add(o1);
            }
            catch { }
            if (found.Count == 0)
            {
                try
                {
                    var arr2 = Resources.FindObjectsOfTypeAll(
                        Il2CppInterop.Runtime.Il2CppType.Of<SkinnedMeshRenderer>());
                    if (arr2 != null) foreach (var o2 in arr2) found.Add(o2);
                }
                catch { }
            }
            foreach (var o in found)
            {
                if (o == null) continue;
                SkinnedMeshRenderer smr = null;
                try { smr = o.TryCast<SkinnedMeshRenderer>(); } catch { }
                if (smr == null) continue;
                Mesh mm = null; try { mm = smr.sharedMesh; } catch { }
                if (mm == null) continue;
                string mn = ""; try { mn = mm.name; } catch { }
                if (want.Contains(mn)) add(smr);
            }
            Append("facerend fallback found=" + found.Count + " added=" + l.Count);
        }
        return l;
    }

    static SkinnedMeshRenderer AsSMR(Renderer r)
    {
        if (r == null) return null;
        try { return r.TryCast<SkinnedMeshRenderer>(); } catch { return null; }
    }

    static Type PatternEnumType()
    {
        try
        {
            var t = Type.GetType("Manager.Game+Expression, Assembly-CSharp");
            if (t != null) { var p = t.GetProperty("Eyes", BindingFlags.Instance | BindingFlags.Public); if (p != null) return p.PropertyType; }
        }
        catch { }
        try
        {
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type[] ts;
                try { ts = asm.GetTypes(); } catch { continue; }
                foreach (var t in ts)
                    if (t.Name == "Pattern" && t.FullName.IndexOf("Game", StringComparison.OrdinalIgnoreCase) >= 0) return t;
            }
        }
        catch { }
        return null;
    }

    // "Pattern" is not necessarily a real enum: HC may model it as a pseudo-enum (static readonly ints
    // or a struct). Enumerate whatever it actually is so exprDump can print the names, and so a name
    // can be turned into the int the Change*Ptn signature wants.
    static List<KeyValuePair<string, int>> PatternEntries(Type pt)
    {
        var l = new List<KeyValuePair<string, int>>();
        if (pt == null) return l;
        if (pt.IsEnum)
        {
            foreach (var nm in Enum.GetNames(pt))
            {
                int v = 0;
                try { v = Convert.ToInt32(Enum.Parse(pt, nm)); } catch { continue; }
                l.Add(new KeyValuePair<string, int>(nm, v));
            }
            return l;
        }
        const BindingFlags F = BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
        foreach (var f in pt.GetFields(F))
        {
            if (f.FieldType != typeof(int) && f.FieldType != typeof(short) && f.FieldType != typeof(byte) && f.FieldType != typeof(long)) continue;
            int v = 0;
            try { v = Convert.ToInt32(f.GetValue(null)); } catch { continue; }
            l.Add(new KeyValuePair<string, int>(f.Name, v));
        }
        foreach (var p in pt.GetProperties(F))
        {
            if (p.GetIndexParameters().Length != 0) continue;
            if (p.PropertyType != typeof(int) && p.PropertyType != typeof(short) && p.PropertyType != typeof(byte)) continue;
            int v = 0;
            try { v = Convert.ToInt32(p.GetValue(null)); } catch { continue; }
            l.Add(new KeyValuePair<string, int>(p.Name, v));
        }
        return l;
    }

    static void DumpExpr(HumanCustom hc)
    {
        try
        {
            var pt = PatternEnumType();
            if (pt == null) Append("exprdump pattern type: not found");
            else
            {
                Append("exprdump pattern type " + pt.FullName + " isEnum=" + pt.IsEnum + " base=" + (pt.BaseType != null ? pt.BaseType.Name : "-"));
                var entries = PatternEntries(pt);
                Append("exprdump pattern entries=" + entries.Count);
                foreach (var kv in entries) Append("  ptn[" + kv.Value + "] " + kv.Key);
                if (entries.Count == 0)
                {
                    const BindingFlags AF = BindingFlags.Static | BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
                    foreach (var f in pt.GetFields(AF))
                        Append("  fld " + (f.IsStatic ? "static " : "") + f.FieldType.Name + " " + f.Name);
                    foreach (var p in pt.GetProperties(AF))
                        Append("  prop " + p.PropertyType.Name + " " + p.Name);
                }
            }
        }
        catch (Exception e) { Append("exprdump enum " + e.Message); }
        try
        {
            var face = human != null ? human.face : null;
            if (face == null) Append("exprdump face=null");
            else
            {
                Append("exprdump eyesPtn=" + SafeInt(() => face.GetEyesPtn()) + "/" + SafeInt(() => face.GetEyesPtnNum())
                    + " browPtn=" + SafeInt(() => face.GetEyebrowPtn())
                    + " mouthPtn=" + SafeInt(() => face.GetMouthPtn())
                    + " mouthOpenMax=" + SafeFloat(() => face.GetMouthOpenMax()).ToString("0.###"));
            }
        }
        catch (Exception e) { Append("exprdump face " + e.Message); }
        foreach (var r in FaceRenderers())
        {
            var sk = AsSMR(r);
            if (sk == null) { Append("exprdump " + r.name + " not skinned"); continue; }
            Mesh m = null;
            try { m = sk.sharedMesh; } catch { }
            if (m == null) { Append("exprdump " + r.name + " no mesh"); continue; }
            int n = 0;
            n = BlendCount(m);
            Append("exprdump " + r.name + " blendShapes=" + n);
            for (int i = 0; i < n; i++)
            {
                string nm = "";
                float w = 0f;
                nm = BlendName(m, i); try { w = sk.GetBlendShapeWeight(i); } catch { }
                Append("  bs[" + i + "] " + nm + " = " + w.ToString("0.###"));
            }
        }
    }

    // Which channels does a pattern index drive? Change*Ptn only takes an index and the name tables are
    // not exposed, so walk the indices and read back the weights the face controller just wrote. One
    // shot then gives a name<->index table for the presets.
    static string WeightSnapshot()
    {
        var sb = new System.Text.StringBuilder();
        foreach (var r in FaceRenderers())
        {
            var sk = AsSMR(r);
            if (sk == null) continue;
            Mesh m = null;
            try { m = sk.sharedMesh; } catch { }
            if (m == null) continue;
            int n = 0;
            n = BlendCount(m);
            for (int i = 0; i < n; i++)
            {
                float w = 0f;
                try { w = sk.GetBlendShapeWeight(i); } catch { }
                if (w > 0.5f) { try { sb.Append(r.name + ":" + (BlendName(m, i) ?? "?") + "=" + w.ToString("0.#") + " "); } catch { } }
            }
        }
        return sb.Length == 0 ? "(none)" : sb.ToString();
    }

    static void ExprMap(HumanCustom hc)
    {
        try
        {
            var face = human != null ? human.face : null;
            if (face == null) { Append("exprmap face=null"); return; }
            int nEyes = SafeInt(() => face.GetEyesPtnNum());
            Append("exprmap eyesPtnNum=" + nEyes);
            for (int i = 0; i < nEyes && i < 64; i++)
            {
                try { face.ChangeEyesPtn(i, true); } catch (Exception e) { Append("exprmap eyes " + i + " fail " + e.Message); break; }
                Append("exprmap eyes " + i + " -> " + WeightSnapshot());
            }
            for (int i = 0; i < 24; i++)
            {
                try { face.ChangeMouthPtn(i, true); } catch (Exception e) { Append("exprmap mouth " + i + " fail " + e.Message); break; }
                Append("exprmap mouth " + i + " -> " + WeightSnapshot());
            }
            for (int i = 0; i < 16; i++)
            {
                try { face.ChangeEyebrowPtn(i, true); } catch (Exception e) { Append("exprmap brow " + i + " fail " + e.Message); break; }
                Append("exprmap brow " + i + " -> " + WeightSnapshot());
            }
        }
        catch (Exception e) { Append("ExprMap " + e.Message); }
    }

    // What can drive the face for real? fbsCtrl (FaceBlendShape) is the controller the game itself
    // writes through, so its members are the sticky API; Change*Ptn is deferred to its next tick.
    static void DumpFaceCtrl(HumanCustom hc)
    {
        try
        {
            var face = human != null ? human.face : null;
            if (face == null) { Append("fbsdump face=null"); return; }
            var fbs = face.fbsCtrl;
            if (fbs == null) { Append("fbsdump fbsCtrl=null"); return; }
            var t = fbs.GetType();
            Append("fbsdump type " + t.FullName);
            const BindingFlags F = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
            foreach (var m in t.GetMethods(F))
            {
                if (m.DeclaringType != t) continue;
                if (m.Name.StartsWith("get_") || m.Name.StartsWith("set_")) continue;
                Append("  M " + m.Name + "(" + JoinParams(m) + ")");
            }
            foreach (var f in t.GetFields(F))
            {
                if (f.Name.StartsWith("Native") || f.Name == "isWrapped" || f.Name == "pooledPtr") continue;
                Append("  F " + f.FieldType.Name + " " + f.Name);
            }
            foreach (var pr in t.GetProperties(F))
                Append("  P " + pr.PropertyType.Name + " " + pr.Name + " canWrite=" + pr.CanWrite);
        }
        catch (Exception e) { Append("fbsdump " + e.Message); }
    }

    static void DumpAnimRoots(HumanCustom hc)
    {
        try
        {
            var roots = new List<GameObject>();
            if (hc != null) roots.Add(hc.gameObject);
            if (human != null && human.gameObject != null) roots.Add(human.gameObject);
            foreach (var go in roots)
            {
                if (go == null) continue;
                foreach (var c in go.GetComponentsInChildren<Component>(true))
                {
                    if (c == null) continue;
                    string tn = "";
                    try { tn = c.GetType().Name; } catch { }
                    if (tn == "Animation" || tn == "Animator") Append("  anim " + tn + " on " + c.gameObject.name);
                }
            }
        }
        catch (Exception e) { Append("  anim scan " + e.Message); }
    }

    static int SafeInt(Func<int> f) { try { return f(); } catch { return -999; } }
    static float SafeFloat(Func<float> f) { try { return f(); } catch { return -999f; } }

    static int SetBlendshape(SkinnedMeshRenderer sk, string key, float val)
    {
        Mesh m = null;
        try { m = sk.sharedMesh; } catch { }
        if (m == null) return 0;
        int n = 0, hits = 0;
        n = BlendCount(m);
        string k = key.Trim().ToLowerInvariant();
        for (int i = 0; i < n; i++)
        {
            string nm = "";
            nm = BlendName(m, i); if (nm == null) continue;
            string low = (nm ?? "").ToLowerInvariant();
            bool hit = low == k || low.EndsWith("_" + k) || low.StartsWith(k + "_") || low.IndexOf(k, StringComparison.Ordinal) >= 0;
            if (!hit) continue;
            try { sk.SetBlendShapeWeight(i, Mathf.Clamp(val, 0f, 100f)); hits++; } catch { }
        }
        return hits;
    }

    // Pattern enum member for one channel: the maker's names are channel-prefixed (Mouth_Smile etc.),
    // so a candidate must contain the wanted token and is preferred when it also names the channel.
    static int ResolvePattern(Type pt, string channel, string want, out string picked)
    {
        picked = null;
        if (string.IsNullOrEmpty(want)) return -1;
        var entries = PatternEntries(pt);
        if (entries.Count == 0) return -1;
        int asNum;
        if (int.TryParse(want, NumberStyles.Integer, CultureInfo.InvariantCulture, out asNum))
        {
            foreach (var kv in entries) if (kv.Value == asNum) { picked = kv.Key; return asNum; }
            return -1;
        }
        string w = want.Trim().ToLowerInvariant();
        string[] chan = channel == "eyes" ? new[] { "eye", "me", "目" }
                      : channel == "brow" ? new[] { "brow", "mayu", "眉" }
                      : new[] { "mouth", "kuchi", "口", "lip" };
        int best = -1, bestScore = -999;
        foreach (var kv in entries)
        {
            string low = (kv.Key ?? "").ToLowerInvariant();
            if (low.IndexOf(w, StringComparison.Ordinal) < 0) continue;
            int score = 1;
            foreach (var t in chan) if (low.IndexOf(t, StringComparison.Ordinal) >= 0) { score += 4; break; }
            if (low.IndexOf(w, StringComparison.Ordinal) == 0) score += 1;
            if (score > bestScore) { bestScore = score; best = kv.Value; picked = kv.Key; }
        }
        // a channel mismatch (only another channel has the word) is not a hit
        return bestScore >= 5 ? best : -1;
    }

    static void ApplyExpr(HumanCustom hc, Cmd c)
    {
        try { ApplyExprInner(hc, c); }
        catch (Exception e) { Append("ApplyExpr " + e.Message); }
    }

    // The face is driven by named blendshapes, not by opaque indices: cf_O_face carries 53 channels
    // such as face.kuti_f00_egao_op (smile, mouth open) / face.eye_f00_def_cl (eyes closed). exprDump
    // lists every channel, so presets below are just channel fragments; anything else can be written
    // directly with exprSet "bs:<fragment>=<weight>".
    static List<KeyValuePair<string, float>> ExprPreset(string preset)
    {
        var l = new List<KeyValuePair<string, float>>();
        string p = (preset ?? "").Trim().ToLowerInvariant();
        switch (p)
        {
            case "neutral": case "default": case "none": case "reset":
                l.Add(new KeyValuePair<string, float>("", 0f));           // empty key = clear every channel
                break;
            case "smile": case "egao":
                l.Add(new KeyValuePair<string, float>("kuti_f00_egao_op", 100f));
                l.Add(new KeyValuePair<string, float>("eye_f00_egao_s_op", 100f));
                break;
            case "smile_cl": case "egao_cl":
                l.Add(new KeyValuePair<string, float>("kuti_f00_egao_cl", 100f));
                l.Add(new KeyValuePair<string, float>("eye_f00_egao_s_op", 100f));
                break;
            case "close": case "eye_close": case "eyes_close": case "blink": case "sleep":
                l.Add(new KeyValuePair<string, float>("eye_f00_def_cl", 100f));
                break;
            case "open": case "mouth_open":
                l.Add(new KeyValuePair<string, float>("kuti_f00_def_op", 100f));
                break;
            case "angry": case "ikari":
                l.Add(new KeyValuePair<string, float>("kuti_f00_ikari_op", 100f));
                break;
            case "sad": case "sabisi": case "cry":
                l.Add(new KeyValuePair<string, float>("kuti_f00_sabisi_op", 100f));
                break;
            case "heart": case "doki":
                l.Add(new KeyValuePair<string, float>("kuti_f00_doki_op", 100f));
                break;
            case "serious": case "sinken":
                l.Add(new KeyValuePair<string, float>("kuti_f00_sinken_op", 100f));
                break;
            case "pout": case "aseri":
                l.Add(new KeyValuePair<string, float>("kuti_f00_aseri_op", 100f));
                break;
            case "kiss": case "kisu":
                l.Add(new KeyValuePair<string, float>("kuti_f00_kisu", 100f));
                break;
        }
        return l;
    }

    static List<KeyValuePair<string, float>> stickyExpr;
    static List<SkinnedMeshRenderer> stickyFace;

    static void ClearStickyExpr() { stickyExpr = null; stickyFace = null; }

    // Force-disable renderers by name substring (diagnostic isolation). The game re-enables head
    // accessories every frame, so the set is reapplied from the FaceBlendShape LateUpdate postfix.
    static readonly HashSet<string> hideRendSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    static void ApplyHideRend(HumanCustom hc, Cmd c)
    {
        if (!string.IsNullOrEmpty(c.showRend))
            foreach (var s in c.showRend.Split(',')) { var t = s.Trim(); if (t.Length > 0) hideRendSet.Remove(t); }
        if (!string.IsNullOrEmpty(c.hideRend))
            foreach (var s in c.hideRend.Split(',')) { var t = s.Trim(); if (t.Length > 0) hideRendSet.Add(t); }
        Append("applyhide raw='" + (c.hideRend ?? "<null>") + "' set=" + hideRendSet.Count);
        hideCand.Clear(); hideLast = "";
        CollectHideCandidates();
        ReapplyHideRend();
        Append("hideRend set=[" + string.Join(",", hideRendSet) + "]");
    }
    static readonly List<Renderer> hideCand = new List<Renderer>();
    static string hideLast = "";

    // Candidates come from the human hierarchy AND from a whole-scene scan: in the H scene the visible
    // face pieces live under the stashing object, which is not always a child of the human object.
    static void CollectHideCandidates()
    {
        hideCand.Clear();
        if (human != null)
        {
            try
            {
                foreach (var r in human.gameObject.GetComponentsInChildren<Renderer>(true))
                    if (r != null) hideCand.Add(r);
            }
            catch { }
        }
        try
        {
            var arr = UnityEngine.Object.FindObjectsOfType(
                Il2CppInterop.Runtime.Il2CppType.Of<Renderer>());
            if (arr != null)
                foreach (var o in arr)
                {
                    Renderer r = null; try { r = o.TryCast<Renderer>(); } catch { }
                    if (r != null && !hideCand.Contains(r)) hideCand.Add(r);
                }
        }
        catch { }
    }

    static void ReapplyHideRend()
    {
        if (hideRendSet.Count == 0) return;
        if (hideCand.Count == 0) CollectHideCandidates();
        var hit = new List<string>();
        foreach (var r in hideCand)
        {
            if (r == null) continue;
            string nm = "";
            try { nm = r.name ?? ""; } catch (Exception e2) { }
            if (nm.Length == 0) continue;
            foreach (var t in hideRendSet)
                if (nm.IndexOf(t, StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    try { r.enabled = false; } catch { }
                    if (!hit.Contains(nm)) hit.Add(nm);
                    break;
                }
        }
        string sig = hideCand.Count + "|" + hit.Count + "|" + string.Join(",", hit);
        if (sig != hideLast)
        {
            hideLast = sig;
            Append("hiderend cand=" + hideCand.Count + " hits=" + hit.Count
                   + " names=" + string.Join(",", hit));
        }
    }

    // Read-only: every renderer under the subject, so a hideRend / isolation pass can use real names.
    static void DumpRenderers(HumanCustom hc)
    {
        if (human == null) { Append("rendlist: no human"); return; }
        int n = 0, on = 0;
        try
        {
            foreach (var r in human.gameObject.GetComponentsInChildren<Renderer>(true))
            {
                if (r == null) continue;
                n++;
                bool en = false; try { en = r.enabled; } catch { } if (en) on++;
                string mesh = "";
                try
                {
                    var smr = r.TryCast<SkinnedMeshRenderer>();
                    mesh = smr != null && smr.sharedMesh != null ? smr.sharedMesh.name : "";
                }
                catch { }
                Append("rendlist[" + n + "] enabled=" + (en ? 1 : 0) + " mesh=" + mesh +
                       " name=" + (r.name ?? "") + " path=" + TfPath(r.transform));
            }
        }
        catch (Exception e) { Append("rendlist failed: " + e.Message); }
        Append("rendlist total=" + n + " enabled=" + on);
    }

    // Read-only: full transform path (used by listings so a name clash stays visible).
    static string TfPath(Transform t)
    {
        string s = t == null ? "?" : (t.name ?? "");
        int guard = 0;
        while (t != null && t.parent != null && guard++ < 24) { t = t.parent; s = t.name + "/" + s; }
        return s;
    }

    static void ApplyStickyExpr()
    {
        var sets = stickyExpr;
        if (sets == null || stickyFace == null) return;
        for (int j = 0; j < stickyFace.Count; j++)
        {
            var sk = stickyFace[j];
            if (sk == null) continue;
            Mesh m = null;
            try { m = sk.sharedMesh; } catch { }
            if (m == null) continue;
            int n = 0;
            n = BlendCount(m);
            for (int k = 0; k < sets.Count; k++)
            {
                var kv = sets[k];
                if (kv.Key.Length == 0) { for (int i = 0; i < n; i++) { try { sk.SetBlendShapeWeight(i, 0f); } catch { } } continue; }
                SetBlendshape(sk, kv.Key, kv.Value);
            }
        }
    }

    static void ApplyExprInner(HumanCustom hc, Cmd c)
    {
        if (string.IsNullOrEmpty(c.expr) && string.IsNullOrEmpty(c.exprSet)) return;
        var face = FaceRenderers();
        if (face.Count == 0) { Append("expr: no face renderers"); return; }

        string preset = (c.expr ?? "").Trim();
        var sets = new List<KeyValuePair<string, float>>();
        if (preset.Length > 0 && !preset.Equals("keep", StringComparison.OrdinalIgnoreCase)
            && !preset.StartsWith("bs:", StringComparison.OrdinalIgnoreCase) && preset.IndexOf('=') < 0)
        {
            var got = ExprPreset(preset);
            if (got.Count == 0) Append("expr: unknown preset '" + preset + "' (exprDump lists channels)");
            else sets.AddRange(got);
        }
        else if (preset.IndexOf('=') > 0)
        {
            foreach (var one in preset.Split(';'))
            {
                int eq = one.IndexOf('=');
                if (eq <= 0) continue;
                string k = one.Substring(0, eq).Trim();
                float w;
                if (float.TryParse(one.Substring(eq + 1).Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out w))
                    sets.Add(new KeyValuePair<string, float>(k.StartsWith("bs:") ? k.Substring(3) : k, w));
            }
        }
        if (!string.IsNullOrEmpty(c.exprSet))
            foreach (var one in c.exprSet.Split(';'))
            {
                string s = one.Trim();
                if (s.Length == 0) continue;
                int eq = s.IndexOf('=');
                if (eq <= 0) { Append("exprSet bad entry '" + s + "'"); continue; }
                string k = s.Substring(0, eq).Trim();
                if (k.StartsWith("bs:", StringComparison.OrdinalIgnoreCase)) k = k.Substring(3);
                float w;
                if (!float.TryParse(s.Substring(eq + 1).Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out w)) { Append("exprSet bad weight '" + s + "'"); continue; }
                sets.Add(new KeyValuePair<string, float>(k, w));
            }
        if (sets.Count == 0) return;

        int touched = 0, cleared = 0;
        foreach (var r in face)
        {
            var sk = AsSMR(r);
            if (sk == null) continue;
            Mesh m = null;
            try { m = sk.sharedMesh; } catch { }
            if (m == null) continue;
            int n = 0;
            n = BlendCount(m);
            foreach (var kv in sets)
            {
                if (kv.Key.Length == 0)
                {
                    for (int i = 0; i < n; i++) { try { sk.SetBlendShapeWeight(i, 0f); cleared++; } catch { } }
                    continue;
                }
                int hit = SetBlendshape(sk, kv.Key, kv.Value);
                touched += hit;
                if (hit == 0) Append("expr: no channel '" + kv.Key + "' on " + r.name);
            }
        }
        // keep it applied from now on: the face controller re-bakes every channel in LateUpdate
        stickyExpr = sets;
        stickyFace = new List<SkinnedMeshRenderer>();
        foreach (var r in face) { var sk = AsSMR(r); if (sk != null) stickyFace.Add(sk); }
        ApplyStickyExpr();
        Append("expr preset=" + (preset.Length == 0 ? "-" : preset) + " wrote=" + touched + " cleared=" + cleared
            + " sticky=" + (stickyExpr != null ? "on(" + stickyFace.Count + " meshes)" : "off"));
    }

    static string StrProp(Type t, object o, string n)
    {
        try
        {
            var p = t.GetProperty(n, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
            if (p != null) { var v = p.GetValue(o); return v == null ? null : v.ToString(); }
        }
        catch { }
        return null;
    }

    // The pose list holds pointers into animation bundles, not transforms: [110] is
    // craft/anime/000_00.unity3d :: tpose :: tpose. NowPose only records the selection, so the pose has
    // to be applied by sampling that clip (AnimationClip.SampleAnimation) onto the character.
    static object PoseEntry(HumanCustom hc, int idx, out string bundle, out string asset, out string state)
    {
        bundle = asset = state = null;
        foreach (var o in PoseOwners(hc))
        {
            var pl = o.GetType().GetProperty("PoseList", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
            if (pl == null) continue;
            object lst = null;
            try { lst = pl.GetValue(o); } catch { }
            if (lst == null) continue;
            var gi = lst.GetType().GetMethod("get_Item", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
            if (gi == null) continue;
            object e = null;
            try { e = gi.Invoke(lst, new object[] { idx }); } catch { continue; }
            if (e == null) continue;
            var t = e.GetType();
            bundle = StrProp(t, e, "Bundle"); asset = StrProp(t, e, "Asset"); state = StrProp(t, e, "State");
            return e;
        }
        return null;
    }

    // Unity hands back null if the same file is opened twice, and every shot re-applies the pose, so
    // the handle has to be kept. Keyed by the bundle path relative to abdata.
    static readonly Dictionary<string, AssetBundle> poseBundles = new Dictionary<string, AssetBundle>(StringComparer.OrdinalIgnoreCase);
    static RuntimeAnimatorController poseOrigCtrl;   // the controller the character came in with
    static IntPtr poseOrigPtr = IntPtr.Zero;         // native handle of the same controller
    static int poseOrigState;                        // the state it was playing, as a name hash
    static float poseOrigTime;                       // ... and how far into that state

    // The maker's controller is not a dependable handle: between commands the game tears the native
    // object down, and a new wrapper over the old pointer comes back "null" to Unity (verified in
    // round 193: kept ptr=2097366522432, then kept=False on the very next command). The bones are the
    // dependable record, so the incoming posture is snapshotted before the first switch.
    static List<Transform> poseSnapT;
    static List<Vector3> poseSnapP;
    static List<Quaternion> poseSnapR;
    static List<Vector3> poseSnapS;

    static AssetBundle LoadPoseBundle(string rel)
    {
        if (string.IsNullOrEmpty(rel)) return null;
        AssetBundle ab;
        if (poseBundles.TryGetValue(rel, out ab) && ab != null) return ab;
        string path = null;
        try { path = Path.Combine(Paths.GameRootPath, "abdata", rel); } catch { }
        if (path == null || !File.Exists(path)) { Append("pose: bundle missing " + rel); return null; }
        try
        {
            ab = AssetBundle.LoadFromFile(path);
            if (ab == null)
            {
                // Unity hands back null for a file the game already has open, and nothing loads the
                // same content twice - not from a copy of the file, not from memory (both tried in
                // rounds 200/201). Keeping the asset alive matters more than getting a second handle,
                // which is what PinPoseController does.
                Append("pose: bundle already held by the game " + rel);
                return null;
            }
            poseBundles[rel] = ab;
            return ab;
        }
        catch (Exception e) { Append("pose: bundle load " + e.Message); return null; }
    }

    static AnimationClip LoadPoseClip(string bundle, string asset)
    {
        // Human.LoadAsset<T> hands back null for these pose bundles, so open the file the pose entry
        // names (relative to <game>/abdata) and take the clip straight out of it.
        string rel = (bundle ?? "").Replace('/', Path.DirectorySeparatorChar);
        if (rel.Length == 0) return null;
        AssetBundle ab = LoadPoseBundle(rel);
        if (ab == null) return null;
        try
        {
            var ob = ab.LoadAsset(asset, Il2CppInterop.Runtime.Il2CppType.Of<AnimationClip>());
            var clip = ob != null ? ob.Cast<AnimationClip>() : null;
            if (clip == null)
            {
                // some bundles key the clip by file name with an extension
                foreach (var n in ab.GetAllAssetNames())
                {
                    if (n == null) continue;
                    string leaf = n.Substring(n.LastIndexOf('/') + 1);
                    if (!leaf.StartsWith(asset, StringComparison.OrdinalIgnoreCase)) continue;
                    ob = ab.LoadAsset(n, Il2CppInterop.Runtime.Il2CppType.Of<AnimationClip>());
                    if (ob != null) { clip = ob.Cast<AnimationClip>(); if (clip != null) break; }
                }
            }
            if (clip == null)
            {
                var names = ab.GetAllAssetNames();
                string list = "";
                if (names != null) for (int i = 0; i < names.Length && i < 12; i++) list += names[i] + " ";
                Append("pose: clip '" + asset + "' not in " + rel + " assets(" + (names != null ? names.Length : 0) + ")=" + list);
                return null;
            }
            return clip;
        }
        catch (Exception e) { Append("pose: bundle load " + e.Message); return null; }
    }

    // The pose bundle keeps its clips as unnamed sub-assets: GetAllAssetNames() lists only the four
    // controllers, so LoadAsset("tpose") can never succeed. LoadAllAssets(type) is the only way to
    // reach the 170-odd AnimationClips that sit in the same file.
    static AnimationClip LoadPoseClipAll(string bundle, string asset)
    {
        string rel = (bundle ?? "").Replace('/', Path.DirectorySeparatorChar);
        if (rel.Length == 0) return null;
        try
        {
            var ab = LoadPoseBundle(rel);
            if (ab == null) return null;
            var arr = ab.LoadAllAssets(Il2CppInterop.Runtime.Il2CppType.Of<AnimationClip>());
            int n = arr != null ? arr.Length : 0;
            AnimationClip first = null;
            for (int i = 0; i < n; i++)
            {
                var o = arr[i]; if (o == null) continue;
                var cl = o.TryCast<AnimationClip>();
                if (cl == null) continue;
                if (first == null) first = cl;
                if ((cl.name ?? "").Equals(asset, StringComparison.OrdinalIgnoreCase))
                {
                    Append("pose: clip '" + cl.name + "' among " + n);
                    return cl;
                }
            }
            Append("pose: clip '" + asset + "' not among " + n + " clips first=" + (first != null ? first.name : "-"));
            return null;
        }
        catch (Exception e) { Append("pose: loadall " + e.Message); return null; }
    }

    // Same bundle, the other half of the pair: <asset>.controller is a named asset, and playing it on
    // an Animator is how a Humanoid pose is actually applied (humanoid clips cannot be sampled onto a
    // GameObject without an Avatar).
    static RuntimeAnimatorController LoadPoseController(string bundle, string asset)
    {
        string rel = (bundle ?? "").Replace('/', Path.DirectorySeparatorChar);
        if (rel.Length == 0) return null;
        try
        {
            var ab = LoadPoseBundle(rel);
            if (ab == null) return null;
            var names = ab.GetAllAssetNames();
            if (names == null) return null;
            string want = (asset ?? "").ToLowerInvariant() + ".controller";
            for (int i = 0; i < names.Length; i++)
            {
                var n = names[i]; if (n == null) continue;
                string leaf = n.Substring(n.LastIndexOf('/') + 1).ToLowerInvariant();
                if (leaf != want) continue;
                var o = ab.LoadAsset(n, Il2CppInterop.Runtime.Il2CppType.Of<RuntimeAnimatorController>());
                var c = o != null ? o.TryCast<RuntimeAnimatorController>() : null;
                if (c != null) { Append("pose: controller " + n); return c; }
            }
            // not every bundle names the asset "<state>.controller": fall back to the type scan and
            // take the first controller whose own name matches
            try
            {
                var arr = ab.LoadAllAssets(Il2CppInterop.Runtime.Il2CppType.Of<RuntimeAnimatorController>());
                int cn = arr != null ? arr.Length : 0;
                var names2 = new List<string>();
                for (int i = 0; i < cn; i++)
                {
                    var o = arr[i]; if (o == null) continue;
                    var c = o.TryCast<RuntimeAnimatorController>();
                    if (c == null) continue;
                    string nm = ""; try { nm = c.name ?? ""; } catch { }
                    if (names2.Count < 6) names2.Add(nm);
                    if (string.Equals(nm, asset, StringComparison.OrdinalIgnoreCase)) { Append("pose: controller by name " + nm + " of " + cn); return c; }
                }
                Append("pose: controller '" + want + "' not in assets(" + names.Length + "), controllers(" + cn + ")=" + string.Join(",", names2.ToArray()));
            }
            catch (Exception e) { Append("pose: controller scan " + e.Message); }
            return null;
        }
        catch (Exception e) { Append("pose: ctrl load " + e.Message); return null; }
    }

    static Animator FindAnimator(GameObject go)
    {
        if (go == null) return null;
        try { var a = go.GetComponent<Animator>(); if (a != null) return a; } catch { }
        try { var a = go.GetComponentInChildren<Animator>(true); if (a != null) return a; } catch { }
        try { var a = go.GetComponentInParent<Animator>(); if (a != null) return a; } catch { }
        return null;
    }

    // Reflection hands back plain object; Il2Cpp wrappers only expose TryCast on their base class.
    static Avatar CastAvatar(object v)
    {
        if (v == null) return null;
        var av = v as Avatar;
        if (av != null) return av;
        var ob = v as Il2CppInterop.Runtime.InteropTypes.Il2CppObjectBase;
        if (ob == null) return null;
        try { return ob.TryCast<Avatar>(); } catch { return null; }
    }

    // Humanoid controllers need an Avatar; the character's own model supplies one. Walk the few
    // objects that could carry it and take the first Avatar-typed member.
    static Avatar FindAvatar(HumanCustom hc)
    {
        var cands = new List<object>();
        try { if (hc != null) cands.Add(hc); } catch { }
        try { if (human != null) cands.Add(human); } catch { }
        try { if (hc != null && hc.Human != null) cands.Add(hc.Human); } catch { }
        foreach (var o in cands)
        {
            if (o == null) continue;
            var t = o.GetType();
            try
            {
                foreach (var f in t.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
                {
                    string tn = ""; try { tn = f.FieldType.Name; } catch { }
                    if (tn != "Avatar") continue;
                    try { var v = f.GetValue(o); var av = CastAvatar(v); if (av != null) { Append("pose: avatar field " + t.Name + "." + f.Name); return av; } } catch { }
                }
            }
            catch { }
            try
            {
                foreach (var p in t.GetProperties(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
                {
                    string tn = ""; try { tn = p.PropertyType.Name; } catch { }
                    if (tn != "Avatar" || !p.CanRead) continue;
                    try { var v = p.GetValue(o); var av = CastAvatar(v); if (av != null) { Append("pose: avatar prop " + t.Name + "." + p.Name); return av; } } catch { }
                }
            }
            catch { }
        }
        return null;
    }

    // The real thing: play the game's own controller state, so the T-pose comes out exactly as the
    // maker shows it (fingers, wrists, cloth included) instead of an approximation rebuilt from the
    // body's bind pose.
    // The maker loads its own pose bundle before we arrive, and Unity refuses to open the same file a
    // second time. The controller is already in memory, so ask for every loaded asset of that type.
    static RuntimeAnimatorController FindLoadedController(string asset)
    {
        return FindLoadedOfType(Il2CppInterop.Runtime.Il2CppType.Of<RuntimeAnimatorController>(), asset);
    }

    static RuntimeAnimatorController FindLoadedOfType(Il2CppSystem.Type type, string asset)
    {
        try
        {
            var arr = Resources.FindObjectsOfTypeAll(type);
            int n = arr != null ? arr.Length : 0;
            List<string> seen = new List<string>();
            for (int i = 0; i < n; i++)
            {
                var o = arr[i]; if (o == null) continue;
                var c = o.TryCast<RuntimeAnimatorController>();
                if (c == null) continue;
                string nm = ""; try { nm = c.name ?? ""; } catch { }
                if (seen.Count < 8) seen.Add(nm);
                if (string.Equals(nm, asset, StringComparison.OrdinalIgnoreCase))
                {
                    Append("pose: controller from memory '" + nm + "' (of " + n + ")");
                    return c;
                }
            }
            Append("pose: '" + asset + "' not in " + type.Name + "(" + n + "): " + string.Join(",", seen.ToArray()));
        }
        catch (Exception e) { Append("pose: memory scan " + type.Name + " " + e.Message); }
        return null;
    }

    static Transform PoseRoot(HumanCustom hc)
    {
        try { if (human != null && human.gameObject != null) return human.transform; } catch { }
        try { if (hc != null && hc.gameObject != null) return hc.transform; } catch { }
        return null;
    }

    // Every bone on the character. The hierarchy is the primary source: the transforms the animator
    // actually drives, and the ones the camera probes resolve by name. Skinned-mesh bone arrays are
    // merged in on top because they are what the skin follows - and because in this game they are a
    // different set (round 195: 244 mesh bones, not one of them named cf_j_arm00_L).
    static int CapturePoseSnapshot(HumanCustom hc)
    {
        if (poseSnapT != null && poseSnapT.Count > 0) return poseSnapT.Count;
        var root = PoseRoot(hc);
        if (root == null) return 0;
        var seen = new Dictionary<int, bool>();
        var list = new List<Transform>();
        int fromHier = 0, fromMesh = 0, smrCount = 0;
        var smrNames = new System.Text.StringBuilder();
        try
        {
            foreach (var t in root.GetComponentsInChildren<Transform>(true))
            {
                if (t == null) continue;
                string nm = "";
                try { nm = t.name ?? ""; } catch { }
                bool isBone = nm.StartsWith("cf_j", StringComparison.OrdinalIgnoreCase)
                    || nm.StartsWith("cf_N_", StringComparison.OrdinalIgnoreCase)
                    || nm.StartsWith("cf_l_", StringComparison.OrdinalIgnoreCase);
                if (!isBone) continue;
                int id = 0;
                try { id = t.GetInstanceID(); } catch { }
                if (id == 0 || seen.ContainsKey(id)) continue;
                seen[id] = true;
                list.Add(t);
                fromHier++;
            }
            foreach (var smr in root.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                if (smr == null) continue;
                var bs = smr.bones;
                if (bs == null) continue;
                smrCount++;
                if (smrCount <= 8) { try { smrNames.Append((smr.name ?? "?") + "(" + bs.Length + ") "); } catch { } }
                for (int i = 0; i < bs.Length; i++)
                {
                    var t = bs[i];
                    if (t == null) continue;
                    int id = 0;
                    try { id = t.GetInstanceID(); } catch { }
                    if (id == 0) continue;
                    if (seen.ContainsKey(id)) continue;
                    seen[id] = true;
                    list.Add(t);
                    fromMesh++;
                }
            }
        }
        catch (Exception e) { Append("pose: snapshot scan " + e.Message); }
        poseSnapT = list;
        poseSnapP = new List<Vector3>();
        poseSnapR = new List<Quaternion>();
        poseSnapS = new List<Vector3>();
        foreach (var t in poseSnapT)
        {
            try
            {
                poseSnapP.Add(t.localPosition);
                poseSnapR.Add(t.localRotation);
                poseSnapS.Add(t.localScale);
            }
            catch
            {
                poseSnapP.Add(Vector3.zero);
                poseSnapR.Add(Quaternion.identity);
                poseSnapS.Add(Vector3.one);
            }
        }
        Append("pose: snapshot bones=" + poseSnapT.Count + " hierarch=" + fromHier + " mesh=" + fromMesh
            + " smr=" + smrCount);
        return poseSnapT.Count;
    }

    static int RestorePoseSnapshot()
    {
        if (poseSnapT == null || poseSnapT.Count == 0) return 0;
        int n = 0;
        for (int i = 0; i < poseSnapT.Count; i++)
        {
            var t = poseSnapT[i];
            if (t == null) continue;
            try
            {
                t.localPosition = poseSnapP[i];
                t.localRotation = poseSnapR[i];
                t.localScale = poseSnapS[i];
                n++;
            }
            catch { }
        }
        return n;
    }

    // A managed reference is not a reference as far as the engine is concerned: the maker drops its
    // pose assets with UnloadUnusedAssets, which counts native references only, so the wrapper we
    // kept went "null" while the bundle itself stayed loaded (round 194/201). One hidden Animator
    // holding the controller is enough to make it count, and it costs nothing while disabled.
    static GameObject posePinGo;
    static Animator posePinAnim;

    static void PinPoseController(RuntimeAnimatorController c)
    {
        if (c == null) return;
        try
        {
            if (posePinGo == null)
            {
                posePinGo = new GameObject("HCHeadBridge_PosePin");
                posePinGo.hideFlags = HideFlags.HideAndDontSave;
                UnityEngine.Object.DontDestroyOnLoad(posePinGo);
                posePinAnim = posePinGo.AddComponent<Animator>();
            }
            if (posePinAnim != null)
            {
                posePinAnim.runtimeAnimatorController = c;
                posePinAnim.enabled = false;
                Append("pose: controller pinned");
            }
        }
        catch (Exception e) { Append("pose: pin " + e.Message); }
    }

    // One shot, taken before the first switch of the session: the posture plus the state the maker's
    // animator was playing. Both are recorded because either one alone can go stale.
    static void CapturePoseState(HumanCustom hc)
    {
        var root = PoseRoot(hc);
        var anim = FindAnimator(root != null ? root.gameObject : (hc != null ? hc.gameObject : null));
        if (anim != null)
        {
            try
            {
                var c0 = anim.runtimeAnimatorController;
                if (c0 != null)
                {
                    string n0 = "";
                    try { n0 = c0.name ?? ""; } catch { }
                    if (!n0.ToLowerInvariant().Contains("tpose"))
                    {
                        poseOrigCtrl = c0;
                        try { poseOrigPtr = c0.Pointer; } catch { }
                        try
                        {
                            var st = anim.GetCurrentAnimatorStateInfo(0);
                            poseOrigState = st.fullPathHash != 0 ? st.fullPathHash : st.shortNameHash;
                            poseOrigTime = st.normalizedTime;
                        }
                        catch { }
                        Append("pose: arrived with '" + n0 + "' ptr=" + poseOrigPtr + " state=" + poseOrigState.ToString("X8") + " t=" + poseOrigTime.ToString("0.###"));
                        PinPoseController(poseOrigCtrl);
                    }
                }
            }
            catch (Exception e) { Append("pose: capture state " + e.Message); }
        }
        CapturePoseSnapshot(hc);
    }

    // Going back to the posture the character came in with. The controller is restored when the game
    // still has it (then the animator replays the exact state), and the bones are written back either
    // way - they are the part that cannot be destroyed behind our back.
    static bool RestoreOriginalPose(HumanCustom hc)
    {
        var root = PoseRoot(hc);
        var anim = FindAnimator(root != null ? root.gameObject : (hc != null ? hc.gameObject : null));
        RuntimeAnimatorController orig = null;
        if (poseOrigPtr != IntPtr.Zero)
        {
            try { orig = new RuntimeAnimatorController(poseOrigPtr); } catch { orig = null; }
            if (orig == null) poseOrigPtr = IntPtr.Zero;
        }
        if (orig == null) orig = poseOrigCtrl;
        bool ctrlBack = false;
        if (anim != null && orig != null)
        {
            try
            {
                anim.applyRootMotion = false;
                anim.runtimeAnimatorController = orig;
                if (poseOrigState != 0) anim.Play(poseOrigState, 0, poseOrigTime);
                anim.enabled = true;
                anim.Update(0f);
                ctrlBack = true;
                Append("pose: original controller back state=" + poseOrigState.ToString("X8"));
            }
            catch (Exception e) { Append("pose: ctrl back " + e.Message); }
        }
        int n = RestorePoseSnapshot();
        // Only a controller counts as a restore: writing the bones alone does not survive the frame.
        // (Detaching the controller is worse - Unity then puts the animated properties back to the
        // values they had before the controller arrived, which IS the bind pose / T-pose.)
        Append("pose: restored bones=" + n + " ctrl=" + ctrlBack + " | " + PoseProbe());
        return ctrlBack;
    }

    static bool ApplyPoseByAnimator(HumanCustom hc, string bundle, string asset, string state, bool wantOrig)
    {
        var go = human != null && human.gameObject != null ? human.gameObject : hc.gameObject;
        var anim = FindAnimator(go);
        string curName = "-";
        try { if (anim != null && anim.runtimeAnimatorController != null) curName = anim.runtimeAnimatorController.name ?? "?"; } catch { }
        Append("pose: origCheck kept=" + (poseOrigCtrl != null) + " ptr=" + poseOrigPtr + " snap=" + (poseSnapT != null ? poseSnapT.Count : 0) + " cur=" + curName + " wantOrig=" + wantOrig);
        // The maker's own pose controller comes out of the same bundle we are asked to open, and
        // Unity refuses to open a file twice: remember the live one so "default" can go back to it.
        if (anim != null && poseOrigPtr == IntPtr.Zero)
        {
            try
            {
                if (anim.runtimeAnimatorController != null)
                {
                    // never keep our own T-pose controller as "the original"
                    string n0 = ""; try { n0 = anim.runtimeAnimatorController.name ?? ""; } catch { }
                    if (!n0.ToLowerInvariant().Contains("tpose"))
                    {
                        poseOrigCtrl = anim.runtimeAnimatorController;
                        try { poseOrigPtr = poseOrigCtrl.Pointer; } catch { }
                        Append("pose: original controller '" + n0 + "' kept ptr=" + poseOrigPtr);
                    }
                }
            }
            catch { }
        }
        RuntimeAnimatorController orig = null;
        if (poseOrigPtr != IntPtr.Zero)
        {
            try { orig = new RuntimeAnimatorController(poseOrigPtr); } catch { orig = null; }
            if (orig == null) poseOrigPtr = IntPtr.Zero;
        }
        if (orig == null) orig = poseOrigCtrl;
        RuntimeAnimatorController ctrl;
        if (wantOrig)
        {
            // going back to the pose the character came in with: prefer the live bundle, then the
            // file (only if the game has not opened it), then whatever the animator carried
            ctrl = FindLoadedController(asset);
            if (ctrl == null) ctrl = LoadPoseController(bundle, asset);
            if (ctrl == null) { ctrl = orig; if (ctrl != null) Append("pose: reusing kept controller"); }
        }
        else
        {
            ctrl = LoadPoseController(bundle, asset);
            if (ctrl == null) ctrl = FindLoadedController(asset);
        }
        if (ctrl == null) return false;
        bool added = false;
        if (anim == null)
        {
            try { anim = go.AddComponent<Animator>(); added = true; }
            catch (Exception e) { Append("pose: add animator " + e.Message); return false; }
        }
        bool hasAvatar = false;
        try { hasAvatar = anim.avatar != null; } catch { }
        Append("pose: animator go=" + anim.gameObject.name + " added=" + added + " avatar=" + hasAvatar + " ctrlBefore=" + (anim.runtimeAnimatorController != null));
        if (!hasAvatar)
        {
            var av = FindAvatar(hc);
            if (av != null) { try { anim.avatar = av; Append("pose: avatar set"); } catch (Exception e) { Append("pose: avatar assign " + e.Message); } }
            else Append("pose: no avatar found");
        }
        try
        {
            anim.applyRootMotion = false;
            anim.enabled = true;                      // RestoreOriginalPose may have frozen it
            anim.runtimeAnimatorController = ctrl;
            anim.Play(state, 0, 0f);
            anim.Update(0f);
            Append("pose: played " + state + " | " + PoseProbe());
            return true;
        }
        catch (Exception e) { Append("pose: play " + e.Message); return false; }
    }

    static void DumpPoseDeep(HumanCustom hc)
    {
        Append("--- pose deep ---");
        var go = human != null && human.gameObject != null ? human.gameObject : hc.gameObject;
        Transform root = go != null ? go.transform : null;
        int guard = 0;
        try { while (root != null && root.parent != null && guard++ < 64) root = root.parent; } catch { }
        Append("  go=" + (go != null ? go.name : "null") + " root=" + (root != null ? root.name : "null"));
        if (root != null)
        {
            try
            {
                foreach (var a in root.GetComponentsInChildren<Animator>(true))
                {
                    if (a == null) continue;
                    string av = "null", ct = "null";
                    try { if (a.avatar != null) av = a.avatar.name; } catch { }
                    try { if (a.runtimeAnimatorController != null) ct = a.runtimeAnimatorController.name; } catch { }
                    Append("  animator on " + a.gameObject.name + " avatar=" + av + " ctrl=" + ct + " enabled=" + a.enabled);
                }
            }
            catch (Exception e) { Append("  animator scan " + e.Message); }
            try
            {
                foreach (var an in root.GetComponentsInChildren<Animation>(true))
                {
                    if (an == null) continue;
                    string cn = "null";
                    try { if (an.clip != null) cn = an.clip.name; } catch { }
                    Append("  animation on " + an.gameObject.name + " clip=" + cn + " enabled=" + an.enabled);
                }
            }
            catch (Exception e) { Append("  animation scan " + e.Message); }
        }
        foreach (var o in new object[] { hc, human, hc != null ? hc.Human : null })
        {
            if (o == null) continue;
            var t = o.GetType();
            Append("  type " + t.FullName);
            try
            {
                foreach (var f in t.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
                {
                    string tn = ""; try { tn = f.FieldType.Name; } catch { }
                    if (tn.IndexOf("Anim", StringComparison.OrdinalIgnoreCase) < 0 && tn != "Avatar" && f.Name.IndexOf("anim", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    Append("    F " + f.Name + " : " + tn);
                }
            }
            catch { }
        }
    }

    static int DepthOf(Transform t)
    {
        int d = 0;
        try { while (t.parent != null && d < 64) { t = t.parent; d++; } } catch { }
        return d;
    }

    // The pose list entries are AnimatorControllers (craft/anime/000_00.unity3d holds tpose.controller),
    // and the character has no Animator to play one, so the T-pose is reproduced the only exact way
    // left: put every bone back on the bind pose baked into the skinned meshes.
    static int ApplyBindPose(HumanCustom hc)
    {
        // T-pose = the bind pose baked into the body mesh. Only o_body is allowed to drive it: the
        // cloth/hair/accessory meshes bind against their own roots, and driving those bones stretches
        // ribbons across the frame (verified: merged-mesh variant tears every garment).
        int applied = 0;
        try
        {
            var root = human != null && human.gameObject != null ? human.gameObject : hc.gameObject;
            SkinnedMeshRenderer body = null;
            int best = -1;
            foreach (var smr in root.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                if (smr == null) continue;
                var bs = smr.bones;
                int n = bs != null ? bs.Length : 0;
                if ((smr.name ?? "").Equals("o_body", StringComparison.OrdinalIgnoreCase)) { body = smr; break; }
                if (n > best) { best = n; body = smr; }
            }
            if (body == null) { Append("bindpose no mesh"); return 0; }
            Mesh m = null;
            try { m = body.sharedMesh; } catch { }
            if (m == null) { Append("bindpose mesh null"); return 0; }
            var bones = body.bones;
            Matrix4x4[] bps = null;
            try { bps = m.bindposes; } catch { }
            if (bones == null || bps == null || bps.Length != bones.Length) { Append("bindpose mismatch"); return 0; }
            var list = new List<KeyValuePair<Transform, Matrix4x4>>();
            for (int i = 0; i < bones.Length; i++)
            {
                var t = bones[i];
                if (t == null) continue;
                string nm = t.name ?? "";
                if (nm.StartsWith("cf_J_hair", StringComparison.OrdinalIgnoreCase)
                    || nm.StartsWith("cf_N_", StringComparison.OrdinalIgnoreCase)
                    || nm.StartsWith("cf_l_", StringComparison.OrdinalIgnoreCase)) continue;
                Matrix4x4 wp;
                try { wp = body.transform.localToWorldMatrix * bps[i].inverse; } catch { continue; }
                list.Add(new KeyValuePair<Transform, Matrix4x4>(t, wp));
            }
            list.Sort((a, b) => DepthOf(a.Key).CompareTo(DepthOf(b.Key)));
            foreach (var kv in list)
            {
                try
                {
                    var mm = kv.Value;
                    kv.Key.position = new Vector3(mm.m03, mm.m13, mm.m23);
                    kv.Key.rotation = mm.rotation;
                    applied++;
                }
                catch { }
            }
            Append("bindpose mesh=" + body.name + " bones=" + applied + "/" + bones.Length);
        }
        catch (Exception e) { Append("bindpose " + e.Message); }
        return applied;
    }

    static bool SamplePose(HumanCustom hc, string bundle, string asset, string state)
    {
        var clip = LoadPoseClip(bundle, asset);
        if (clip == null) clip = LoadPoseClipAll(bundle, asset);
        if (clip == null) { Append("pose: clip not loaded " + bundle + " :: " + asset); return false; }
        Append("pose: clip " + (string.IsNullOrEmpty(clip.name) ? "-" : clip.name) + " len=" + clip.length.ToString("0.###"));
        foreach (var go in new[] { hc.gameObject, human != null ? human.gameObject : null })
        {
            if (go == null) continue;
            try
            {
                clip.SampleAnimation(go, 0f);
                Append("pose: sampled on " + go.name + " state=" + state + " | " + PoseProbe());
                return true;
            }
            catch (Exception e) { Append("pose: sample on " + go.name + " " + e.Message); }
        }
        return false;
    }

    // Bone read-out that proves a pose switch actually moved the skeleton (the setter may only store
    // the index; if these numbers stay identical to the default pose, the pose is not applied).
    static string PoseProbe()
    {
        try
        {
            var a = Bone("cf_j_arm00_L"); var h = Bone("cf_j_hand_L"); var f = Bone("cf_j_foot_L");
            string s = "";
            if (a != null) s += "armL=" + a.position.ToString("0.###") + " rot=" + a.localRotation.eulerAngles.ToString("0.#");
            if (h != null) s += " handL=" + h.position.ToString("0.###");
            if (f != null) s += " footL=" + f.position.ToString("0.###");
            return s.Length == 0 ? "probe: no bones" : s;
        }
        catch (Exception e) { return "probe " + e.Message; }
    }

    // ---- poses: the maker's pose list (its last entry is the T-pose) ----
    static object FindMemberOwner(HumanCustom hc, string member)
    {
        var chain = new List<object>();
        try { chain.Add(hc); } catch { }
        try { if (human != null) chain.Add(human); } catch { }
        try { if (hc.Human != null) chain.Add(hc.Human); } catch { }
        try { if (hc.Human != null && hc.Human.face != null) chain.Add(hc.Human.face); } catch { }
        foreach (var o in chain)
        {
            if (o == null) continue;
            try
            {
                var t = o.GetType();
                if (t.GetProperty(member, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic) != null) return o;
                if (t.GetField(member, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic) != null) return o;
            }
            catch { }
        }
        return null;
    }
    // The pose list is not on Human: it sits on some controller that owns the character. Rather than
    // guessing the type name, walk the character's own components and take the first owner of a
    // "PoseList"/"NowPose" member. Type names are logged so a later round can bind them directly.
    static List<object> PoseOwners(HumanCustom hc)
    {
        var owners = new List<object>();
        foreach (var member in new[] { "PoseList", "NowPose" })
        {
            var o = FindMemberOwner(hc, member);
            if (o != null && !owners.Contains(o)) owners.Add(o);
        }
        var extra = new List<object>();
        try
        {
            if (human != null)
            {
                foreach (var comp in human.gameObject.GetComponentsInChildren<MonoBehaviour>(true)) if (comp != null) extra.Add(comp);
                foreach (var comp in human.gameObject.GetComponentsInParent<MonoBehaviour>(true)) if (comp != null) extra.Add(comp);
            }
        }
        catch { }
        foreach (var o in extra)
        {
            if (owners.Contains(o)) continue;
            try { if (o.GetType().GetProperty("PoseList") != null) owners.Add(o); } catch { }
        }
        return owners;
    }

    // Il2Cpp returns interface-typed wrappers (GetType().Name == "IReadOnlyList`1") whose Count is an
    // explicit interface implementation, so the plain property lookup misses it. Enumerating is the
    // most portable count: every Il2Cpp array/list wrapper implements IEnumerable.
    static int CountOf(object o)
    {
        if (o == null) return -1;
        try { var col = o as System.Collections.ICollection; if (col != null) return col.Count; } catch { }
        try
        {
            var t = o.GetType();
            foreach (var p in t.GetProperties(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
            {
                if (p.Name != "Count" && p.Name != "Length") continue;
                try { object v = p.GetValue(o); if (v is int) return (int)v; } catch { }
            }
            foreach (var m in t.GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
            {
                if (m.Name != "get_Count" && m.Name != "get_Length") continue;
                if (m.GetParameters().Length != 0) continue;
                try { object v = m.Invoke(o, null); if (v is int) return (int)v; } catch { }
            }
        }
        catch { }
        try
        {
            var en = o as System.Collections.IEnumerable;
            if (en != null) { int n = 0; foreach (var _ in en) n++; return n; }
        }
        catch { }
        // Il2Cpp interface wrappers expose neither Count nor IEnumerable: walk the indexer instead.
        try
        {
            var m = o.GetType().GetMethod("get_Item", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
            if (m != null)
            {
                int n = 0;
                for (int i = 0; i < 512; i++)
                {
                    try { m.Invoke(o, new object[] { i }); n = i + 1; } catch { break; }
                }
                if (n > 0) return n;
            }
        }
        catch { }
        return -1;
    }

    static string DescribeObject(object o)
    {
        if (o == null) return "null";
        var t = o.GetType();
        var sb = new System.Text.StringBuilder(t.Name);
        sb.Append("{");
        try
        {
            foreach (var p in t.GetProperties(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
            {
                if (p.GetIndexParameters().Length != 0 || !p.CanRead) continue;
                try { var v = p.GetValue(o); sb.Append(p.Name + "=" + (v == null ? "null" : v.ToString()) + "; "); } catch { }
            }
        }
        catch { }
        sb.Append("}");
        return sb.ToString();
    }

    // Where does a pose come from, and what applies it? PoseInfoData is only a pointer
    // {Bundle, Asset, State, Name, ID}; NowPose is inert (setting it moves nothing), so the applier
    // has to be found. This prints the pose entries plus every pose-ish type's non-accessor methods.
    static void DumpPoseRuntime(HumanCustom hc)
    {
        Append("--- pose runtime ---");
        try { foreach (var c in hc.gameObject.GetComponents<Component>()) if (c != null) Append("  hcComp " + c.GetType().FullName); } catch { }
        try
        {
            if (human != null)
            {
                foreach (var c in human.gameObject.GetComponents<Component>()) if (c != null) Append("  humanComp " + c.GetType().FullName);
                bool hasAnim = false, hasAnimator = false;
                foreach (var c in human.gameObject.GetComponents<Component>())
                {
                    if (c == null) continue;
                    string tn = c.GetType().Name;
                    if (tn == "Animation") hasAnim = true;
                    if (tn == "Animator") hasAnimator = true;
                }
                Append("  hasAnimation=" + hasAnim + " hasAnimator=" + hasAnimator);
            }
        }
        catch (Exception e) { Append("  comp dump " + e.Message); }
        foreach (var o in PoseOwners(hc))
        {
            var pl = o.GetType().GetProperty("PoseList", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
            if (pl == null) continue;
            object lst = null;
            try { lst = pl.GetValue(o); } catch { }
            int n = CountOf(lst);
            Append("  poseList " + o.GetType().Name + " count=" + n);
            var gi = lst != null ? lst.GetType().GetMethod("get_Item", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic) : null;
            if (gi == null) { Append("   no get_Item"); continue; }
            foreach (var i in new[] { 0, 1, n - 1 })
            {
                if (i < 0 || i >= n) continue;
                try { Append("   [" + i + "] " + DescribeObject(gi.Invoke(lst, new object[] { i }))); }
                catch (Exception ex) { Append("   [" + i + "] read fail " + ex.Message); }
            }
        }
        try
        {
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type[] ts;
                try { ts = asm.GetTypes(); } catch { continue; }
                foreach (var t in ts)
                {
                    if (t.Name.IndexOf("Pose", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    var ms = new List<string>();
                    try
                    {
                        foreach (var m in t.GetMethods(BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic))
                        {
                            if (m.DeclaringType != t) continue;
                            if (m.Name.StartsWith("get_") || m.Name.StartsWith("set_") || m.Name.StartsWith("__")) continue;
                            ms.Add(m.Name + "(" + JoinParams(m) + ")");
                        }
                    }
                    catch { }
                    if (ms.Count == 0) continue;
                    Append("  type " + t.FullName + " : " + string.Join(", ", ms.ToArray()));
                }
            }
        }
        catch (Exception e) { Append("  type scan " + e.Message); }
    }

    static void DumpPoseCandidates(HumanCustom hc)
    {
        Append("--- pose candidates ---");
        var owners = PoseOwners(hc);
        if (owners.Count == 0) Append("pose: no owner found for PoseList/NowPose");
        foreach (var o in owners)
        {
            var t = o.GetType();
            Append("owner " + t.FullName);
            try { foreach (var p in t.GetProperties(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic)) { if (p.Name.ToLowerInvariant().Contains("pose")) Append("  P " + p.Name + " : " + p.PropertyType.Name + " rw=" + p.CanRead + "/" + p.CanWrite); } } catch { }
            try { foreach (var mm in t.GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic)) { if (mm.Name.ToLowerInvariant().Contains("pose")) Append("  M " + mm.Name + "(" + JoinParams(mm) + ")"); } } catch { }
            try
            {
                var pl = t.GetProperty("PoseList", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
                if (pl != null)
                {
                    object lst = pl.GetValue(o);
                    Append("  PoseList type=" + (lst != null ? lst.GetType().Name : "null") + " count=" + CountOf(lst));
                    var idx = t.GetProperty("NowPose", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
                    Append("  NowPose=" + (idx != null ? (idx.GetValue(o) ?? "null").ToString() : "n/a"));
                }
            }
            catch (Exception e) { Append("  poseList read fail " + e.Message); }
        }
    }

    // The maker does have a pose UI. The question a plugin has to answer is whether that UI reaches the
    // skeleton through a method anything outside can call, or only through the animator - so print
    // every pose-named member on the character and its components, plus the pose state it keeps.
    static void DumpPoseApi(HumanCustom hc)
    {
        Append("--- pose api ---");
        var seen = new Dictionary<string, bool>();
        var targets = new List<object>();
        targets.Add(hc);
        try
        {
            var go = hc.gameObject;
            if (go != null) foreach (var mb in go.GetComponentsInChildren<MonoBehaviour>(true)) if (mb != null) targets.Add(mb);
        }
        catch { }
        foreach (var o in targets)
        {
            Type t = null;
            try { t = o.GetType(); } catch { }
            if (t == null) continue;
            string fn = ""; try { fn = t.FullName; } catch { }
            if (string.IsNullOrEmpty(fn) || seen.ContainsKey(fn)) continue;
            seen[fn] = true;
            MethodInfo[] ms = null;
            try { ms = t.GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic); } catch { }
            if (ms == null) continue;
            var hits = new List<string>();
            for (int i = 0; i < ms.Length; i++)
            {
                var m = ms[i]; if (m == null) continue;
                string n = m.Name;
                if (n.StartsWith("get_") || n.StartsWith("set_")) continue;
                if (n.ToLowerInvariant().IndexOf("pose") < 0) continue;
                hits.Add(n + "(" + JoinParams(m) + ") : " + m.ReturnType.Name);
            }
            if (hits.Count == 0) continue;
            Append("T " + fn + " -> " + hits.Count + " pose member(s)");
            foreach (var h in hits) Append("   M " + h);
        }
        // the chosen pose has to be kept somewhere: an int index and a state hash are the usual pair
        try
        {
            var t = hc.GetType();
            var fs = t.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
            for (int i = 0; i < fs.Length; i++)
            {
                var f = fs[i]; if (f == null) continue;
                string ln = f.Name.ToLowerInvariant();
                if (ln.IndexOf("pose") < 0 && ln.IndexOf("anim") < 0) continue;
                string v = "?";
                try { var x = f.GetValue(hc); v = x == null ? "null" : x.ToString(); } catch { }
                string ty = "?"; try { ty = f.FieldType.Name; } catch { }
                Append("   F " + f.Name + " : " + ty + " = " + v);
            }
        }
        catch (Exception e) { Append("pose api fields " + e.Message); }
    }

    static string JoinParams(MethodInfo m)
    {
        var ps = m.GetParameters();
        var s = new string[ps.Length];
        for (int i = 0; i < ps.Length; i++) s[i] = ps[i].ParameterType.Name + " " + ps[i].Name;
        return string.Join(", ", s);
    }

    static void ApplyPose(HumanCustom hc, Cmd c)
    {
        if (string.IsNullOrEmpty(c.pose)) return;
        string want = c.pose.Trim().ToLowerInvariant();
        if (want == "list") { DumpPoseCandidates(hc); return; }
        try
        {
            var owners = PoseOwners(hc);
            if (owners.Count == 0) { Append("pose: owner not found"); return; }
            foreach (var owner in owners)
            {
                var t = owner.GetType();
                var plProp = t.GetProperty("PoseList", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
                int count = -1;
                if (plProp != null) { try { count = CountOf(plProp.GetValue(owner)); } catch { } }
                int idx;
                if (want == "tpose" || want == "t-pose" || want == "last")
                {
                    if (count <= 0) continue;      // this owner is not the pose list; try the next
                    idx = count - 1;
                }
                else if (want == "default" || want == "first") idx = 0;
                else if (!int.TryParse(want, NumberStyles.Integer, CultureInfo.InvariantCulture, out idx)) { Append("pose: bad value '" + c.pose + "'"); return; }

                var npProp = t.GetProperty("NowPose", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
                if (npProp != null && npProp.CanWrite)
                {
                    if (poseSnapT == null) CapturePoseState(hc);   // before anything moves
                    npProp.SetValue(owner, idx);
                    Append("pose: NowPose=" + idx + " of " + count + " on " + t.Name + " before | " + PoseProbe());
                    string b, a, s2;
                    var entry = PoseEntry(hc, idx, out b, out a, out s2);
                    Append("pose: entry[" + idx + "] " + b + " :: " + a + " :: " + s2);
                    // index 0 is "the pose it came in with", so it is a restore, not a switch
                    bool ok = idx == 0 && RestoreOriginalPose(hc);
                    if (!ok && entry != null)
                    {
                        // the game's own controller is the exact pose (fingers, wrists, cloth included)
                        ok = ApplyPoseByAnimator(hc, b, a, s2, idx == 0);
                        if (!ok) ok = SamplePose(hc, b, a, s2);   // clip route: legacy/generic only
                    }
                    if (!ok)
                    {
                        // Never let this pass for a real pose: the bind pose is our own construction, not
                        // the game's animation. If this line shows up, the result must not be trusted.
                        int n = ApplyBindPose(hc);
                        Append("pose: FALLBACK bindpose (approximation, not the game's animation) bones=" + n + " | " + PoseProbe());
                    }
                    return;
                }
                foreach (var m in t.GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
                {
                    if (!m.Name.ToLowerInvariant().Contains("pose")) continue;
                    var ps = m.GetParameters();
                    if (ps.Length == 1 && ps[0].ParameterType == typeof(int))
                    {
                        m.Invoke(owner, new object[] { idx });
                        Append("pose: invoked " + m.Name + "(" + idx + ") on " + t.Name);
                        return;
                    }
                }
            }
            Append("pose: no writable NowPose / int pose method found (run poseDump=1)");
        }
        catch (Exception e) { Append("ApplyPose " + e.Message); }
    }

    // ---- facts dump: what the running game actually contains (renderers, bones, blendshapes, types) ----
    static void WriteFacts(HumanCustom hc, Cmd c)
    {
        try { if (c != null && !string.IsNullOrEmpty(c.dumpTypes)) WriteTypeDump(c.dumpTypes); } catch (Exception e) { Append("WriteTypeDump " + e.Message); }
        try { if (c != null && !string.IsNullOrEmpty(c.liveDump)) WriteLiveDump(hc, c.liveDump); } catch (Exception e) { Append("WriteLiveDump " + e.Message); }
        try
        {
            var sb = new System.Text.StringBuilder();
            sb.AppendLine("# HC HeadBridge v52 facts  " + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss"));
            sb.AppendLine("subject-renderers:");
            if (visRends != null)
            {
                foreach (var r in visRends)
                {
                    if (r == null) continue;
                    string mats = "";
                    try { var ms = r.materials; if (ms != null) for (int i = 0; i < ms.Length; i++) mats += (i > 0 ? "," : "") + (ms[i] != null ? ms[i].name : "-"); } catch { }
                    string cls = "Renderer";
                    try { var t2 = r.GetType(); cls = t2.Name; } catch { }
                    sb.AppendLine("  " + r.name + " | " + cls + " | layer=" + r.gameObject.layer + " | enabled=" + r.enabled + " | mats=" + mats);
                }
            }
            sb.AppendLine("blendshapes:");
            foreach (var r in FaceRenderers())
            {
                var sk = AsSMR(r);
                if (sk == null) continue;
                Mesh m = null; try { m = sk.sharedMesh; } catch { }
                if (m == null) continue;
                int n = 0; n = BlendCount(m);
                sb.Append("  " + r.name + " (" + n + "): ");
                for (int i = 0; i < n; i++) { string nm = ""; try { nm = (BlendName(m, i) ?? "?"); } catch { } sb.Append(nm + (i + 1 < n ? ", " : "")); }
                sb.AppendLine();
            }
            sb.AppendLine("bones:");
            if (boneCache != null)
            {
                var names = new List<string>(boneCache.Keys);
                names.Sort(StringComparer.OrdinalIgnoreCase);
                foreach (var n in names) if (n.StartsWith("cf_", StringComparison.OrdinalIgnoreCase)) sb.Append(n + " ");
                sb.AppendLine();
            }
            sb.AppendLine("types:");
            TypeDump(typeof(HumanCustom), sb);
            TypeDump(typeof(Human), sb);
            try { if (hc.Human != null && hc.Human.face != null) TypeDump(hc.Human.face.GetType(), sb); } catch { }
            try { foreach (var comp in hc.gameObject.GetComponents<MonoBehaviour>()) if (comp != null) TypeDump(comp.GetType(), sb); } catch { }
            try
            {
                foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
                {
                    if (asm.GetName().Name != "Assembly-CSharp") continue;
                    Type[] ts;
                    try { ts = asm.GetTypes(); } catch (ReflectionTypeLoadException rtl) { ts = rtl.Types; } catch { continue; }
                    foreach (var t in ts)
                    {
                        if (t == null) continue;
                        string n = t.Name.ToLowerInvariant();
                        if (n.Contains("pose") || n.Contains("anime") || n.Contains("expression") || n.Contains("blendshape"))
                            TypeDump(t, sb);
                    }
                }
            }
            catch (Exception e) { sb.AppendLine("type scan fail " + e.Message); }
            File.WriteAllText(Path.Combine(OutDir, "facts.txt"), sb.ToString());
            Append("facts written " + sb.Length + " chars");
        }
        catch (Exception e) { Append("WriteFacts " + e.Message); }
    }

    // Type-name substring dump: the discovery path that does not need the game's API to be known in
    // advance. Enums are printed with their values, so "ClothesState 0/1/2" stops being a guess.
    static void WriteTypeDump(string tokens)
    {
        var words = new List<string>();
        foreach (var raw in tokens.Split(',')) { string t = raw.Trim().ToLowerInvariant(); if (t.Length > 0) words.Add(t); }
        var sb = new System.Text.StringBuilder();
        sb.AppendLine("# type dump for tokens: " + tokens);
        int hits = 0;
        foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
        {
            string an = asm.GetName().Name;
            if (!an.StartsWith("Assembly-CSharp", StringComparison.OrdinalIgnoreCase) && !an.Equals("IL", StringComparison.OrdinalIgnoreCase)) continue;
            Type[] ts;
            try { ts = asm.GetTypes(); } catch (ReflectionTypeLoadException rtl) { ts = rtl.Types; } catch { continue; }
            foreach (var t in ts)
            {
                if (t == null) continue;
                string n = t.FullName ?? t.Name;
                bool hit = false;
                foreach (var w in words) if (n.IndexOf(w, StringComparison.OrdinalIgnoreCase) >= 0) { hit = true; break; }
                if (!hit) continue;
                hits++;
                TypeDump(t, sb);
                if (t.IsEnum)
                {
                    try { foreach (var nm in Enum.GetNames(t)) sb.AppendLine("   E " + nm + " = " + Convert.ToInt64(Enum.Parse(t, nm))); }
                    catch (Exception e) { sb.AppendLine("   E <enum fail " + e.Message + ">"); }
                }
            }
        }
        sb.AppendLine("# types dumped: " + hits);
        File.WriteAllText(Path.Combine(OutDir, "types.txt"), sb.ToString());
        Append("types written " + sb.Length + " chars, " + hits + " types");
    }

    static string ShortVal(object v)
    {
        if (v == null) return "null";
        try
        {
            var t = v.GetType();
            if (t.IsPrimitive || v is string) return v.ToString();
            if (t.IsEnum) return v.ToString();
            var arr = v as Array;
            if (arr != null)
            {
                var sb2 = new System.Text.StringBuilder("[" + arr.Length + ":");
                int n = Math.Min(arr.Length, 24);
                for (int i = 0; i < n; i++) sb2.Append((i > 0 ? "," : "") + ShortVal(arr.GetValue(i)));
                return sb2.Append("]").ToString();
            }
            return v.ToString();
        }
        catch (Exception e) { return "<" + e.Message + ">"; }
    }

    // Live member dump: fields and properties of the live Human whose name contains one of the tokens.
    // Reflection only, so nothing here depends on the game's type names being known at compile time.
    static void WriteLiveDump(HumanCustom hc, string tokens)
    {
        var words = new List<string>();
        foreach (var raw in tokens.Split(',')) { string t = raw.Trim().ToLowerInvariant(); if (t.Length > 0) words.Add(t); }
        var sb = new System.Text.StringBuilder();
        sb.AppendLine("# live dump for tokens: " + tokens);
        object target = null;
        try { target = hc.Human; } catch { }
        if (target == null) { sb.AppendLine("no Human"); File.WriteAllText(Path.Combine(OutDir, "live.txt"), sb.ToString()); return; }
        var t0 = target.GetType();
        sb.AppendLine("Human type = " + t0.FullName);
        foreach (var f in t0.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
        {
            if (!MatchList(f.Name, string.Join(",", words.ToArray()))) continue;
            object val = null; string err = "";
            try { val = f.GetValue(target); } catch (Exception e) { err = " threw " + e.Message; }
            sb.AppendLine("F " + f.Name + " : " + f.FieldType.Name + " = " + (err.Length > 0 ? err : ShortVal(val)));
        }
        foreach (var p in t0.GetProperties(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
        {
            if (!MatchList(p.Name, string.Join(",", words.ToArray()))) continue;
            if (!p.CanRead) { sb.AppendLine("P " + p.Name + " : " + p.PropertyType.Name + " (write only)"); continue; }
            object val = null; string err = "";
            try { val = p.GetValue(target); } catch (Exception e) { err = " threw " + e.Message; }
            sb.AppendLine("P " + p.Name + " : " + p.PropertyType.Name + " = " + (err.Length > 0 ? err : ShortVal(val)));
        }
        File.WriteAllText(Path.Combine(OutDir, "live.txt"), sb.ToString());
        Append("live written " + sb.Length + " chars");
    }

    static void TypeDump(Type t, System.Text.StringBuilder sb)
    {
        if (t == null) return;
        sb.AppendLine("== " + t.FullName);
        try
        {
            foreach (var p in t.GetProperties(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static))
                sb.AppendLine("   P " + p.Name + " : " + p.PropertyType.Name + " rw=" + p.CanRead + "/" + p.CanWrite);
        }
        catch { }
        try
        {
            foreach (var f in t.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static))
                sb.AppendLine("   F " + f.Name + " : " + f.FieldType.Name);
        }
        catch { }
        try
        {
            foreach (var m in t.GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly))
                sb.AppendLine("   M " + m.Name + "(" + JoinParams(m) + ") -> " + m.ReturnType.Name);
        }
        catch { }
    }

    static void Shoot(int w, int h, string fname)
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
            bool ret = sh.TakeScreenshot(Mathf.Max(64, w), Mathf.Max(64, h), (Il2CppSystem.Action<Texture2D>)cb);
            Append("Shoot " + fname + " " + w + "x" + h + " ret=" + ret);
            if (!ret) pending = false;
        }
        catch (Exception e) { Append("shoot " + e.Message); pending = false; }
    }

    // =====================================================================================
    // v54 game-MCP: scene control, character cards, free-H entry, result protocol.
    // The maker queue (Run) keeps owning the commands while HumanCustom exists; GlobalTick
    // (Manager.Sound.Update postfix, alive in every scene) owns them elsewhere and drives the
    // scene-transition wait (step 97). result.json is the machine-readable reply per command.
    // =====================================================================================

    static int resultSeq = 0;
    static List<string> cmdErrors = new List<string>();
    static string lastCardJson = null;
    static float lastProbe = -1f;
    static bool ctxMaker, ctxFreeH, ctxH;

    static void ClearCmdErrors() { cmdErrors.Clear(); lastCardJson = null; }
    static void Err(string s) { cmdErrors.Add(s); Append("ERR " + s); }

    static bool InHScene()
    {
        try { if (Manager.HSceneManager.IsHScene) return true; } catch { }
        try { return UnityEngine.Object.FindObjectOfType<H.HScene>() != null; } catch { return false; }
    }

    // H scenes keep a HumanCustom instance alive for their actors. Presence of HumanCustom therefore
    // does not prove that the maker is active; the H scene flag must win or WaitScene times out at 90 s.
    static string SceneTag() { return (ctxH || InHScene()) ? "hscene" : ctxFreeH ? "freeh" : ctxMaker ? "maker" : "other"; }

    static void GlobalTick()
    {
        if (!Active) return;
        float now = Time.realtimeSinceStartup;
        if (now - lastProbe > 0.5f)
        {
            lastProbe = now;
            try { ctxMaker = UnityEngine.Object.FindObjectOfType<HumanCustom>() != null; } catch { ctxMaker = false; }
            try { ctxFreeH = UnityEngine.Object.FindObjectOfType<HC.Scene.FreeHScene>() != null; } catch { ctxFreeH = false; }
            try { ctxH = InHScene(); } catch { ctxH = false; }
        }
        if (sceneWait != 0) { WaitScene(); return; }
        bool makerCtx = SceneTag() == "maker";
        if (!makerCtx) GlobalRun();
        if (!makerCtx && step == 99 && File.Exists(CmdPath))
        {
            try
            {
                var st = File.GetLastWriteTimeUtc(CmdPath);
                if (st != cmdStamp) { cmdStamp = st; LoadQueue(); if (queue != null && queue.Count > 0) { step = 1; stepAt = now; Append("cmd reload " + queue.Count + " shots (global)"); } }
            }
            catch (Exception e) { Append("cmd read " + e.Message); }
        }
    }

    // Queue processing outside the maker: only scene/hstart/visibility/framing/shot/result apply.
    static void GlobalRun()
    {
        if (pending || queue == null) return;
        float now = Time.realtimeSinceStartup;
        switch (step)
        {
            case 1:
                if (qi >= queue.Count) { Append("ALL DONE"); step = 99; stepAt = now; break; }
                cur = queue[qi];
                ClearCmdErrors();
                if (!string.IsNullOrEmpty(cur.scene)) { if (RequestScene(cur.scene)) { step = 97; stepAt = now; } else { WriteResult(cur); qi++; step = 1; } break; }
                if (!string.IsNullOrEmpty(cur.hstart)) { if (DoHStart(cur)) { step = 97; stepAt = now; } else { WriteResult(cur); qi++; step = 1; } break; }
                if (!string.IsNullOrEmpty(cur.hairslots)) { ProbeHairSlots(cur.hairslots); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.listdump)) { ProbeListDump(cur.listdump); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.listorder)) { ProbeListOrder(cur.listorder); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.hairbytes)) { HairBytesInstall(cur.hairbytes); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.chalist)) { ChaListInstall(); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.manifestreg)) { ProbeManifestReg(cur.manifestreg); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                if (!string.IsNullOrEmpty(cur.abprobe)) { ProbeAB(cur.abprobe); WriteResult(cur); qi++; step = 1; stepAt = now; break; }
                human = FindContextHuman();
                RebuildBoneCache();
                RefreshVisCache();
                if (!string.IsNullOrEmpty(cur.expr) || !string.IsNullOrEmpty(cur.exprSet)
                    || cur.exprDump == 1 || cur.exprMap == 1 || cur.rendList == 1
                    || !string.IsNullOrEmpty(cur.hideRend) || !string.IsNullOrEmpty(cur.showRend)
                    || hideRendSet.Count > 0)
                {
                    if (human != null) ApplyExpr(null, cur);
                    if (cur.exprDump == 1) DumpExpr(null);
                    if (cur.exprMap == 1) ExprMap(null);
                    if (cur.rendList == 1) DumpRenderers(null);
                    ApplyHideRend(null, cur);
                }
                if (InHScene())
                {
                    if (cur.nsfw != 1) { cur.nsfw = 1; Append("H scene: nsfw filter forced on"); }
                    ApplyVisibilityH(cur);
                }
                else if (human != null) ApplyVisibility(null, cur);
                if (cur.hdump == 1) DumpHHair("gshot" + qi);
                if (cur.hfix != 0) ApplyHairFixH(cur);
                if (cur.hairtex == 1) HairTexDump();
                step = 2; stepAt = now; Append("gshot[" + qi + "] scene=" + SceneTag() + " out=" + cur.outName); break;
            case 2:
                if (now - stepAt < 3f + extraSettle) return;
                if (InHScene()) ApplyVisibilityH(cur);   // H animation re-enables renderers every frame
                if (hideRendSet.Count > 0) ReapplyHideRend();   // ...and re-enables hidden ones as well
                if (cur.frame != 0) FrameShot(null, cur);
                if (cur.shot != 0) ShootCam(cur); else Append("action-only (no shot)");
                WriteResult(cur);
                extraSettle = 0f;
                qi++; step = 1; stepAt = now; break;
        }
    }

    // ScreenshotHandlerBase only exists in the maker. Elsewhere capture the whole framebuffer
    // (ScreenCapture) so screen-space-overlay UI is included; fall back to camera.Render+ReadPixels.
    static void ShootCam(Cmd c)
    {
        Texture2D tex = null; RenderTexture rt = null;
        int w = c.w, h = c.h;
        string fname = c.outName;
        try
        {
            // frame:0 means "the current game screen", including overlay UI. A framed head/body shot
            // instead renders the selected camera directly so the H choice panel cannot cover the face.
            if (c.frame == 0)
            {
                try { tex = ScreenCapture.CaptureScreenshotAsTexture(); } catch (Exception e) { Append("ScreenCapture fail " + e.Message); }
                if (tex != null)
                {
                    byte[] png = tex.EncodeToPNG();
                    File.WriteAllBytes(Path.Combine(OutDir, fname), png);
                    Append("WROTE(screen) " + fname + " " + tex.width + "x" + tex.height + " " + png.Length + "B");
                    return;
                }
            }
            var cam = Camera.main != null ? Camera.main : UnityEngine.Object.FindObjectOfType<Camera>();
            if (cam == null) { Err("ShootCam: no camera"); return; }
            int rw = Mathf.Max(64, w), rh = Mathf.Max(64, h);
            GameObject captureGo = new GameObject("HeadBridgeCaptureCamera");
            try
            {
                var captureCam = captureGo.AddComponent<Camera>();
                captureCam.CopyFrom(cam);
                captureCam.transform.SetPositionAndRotation(cam.transform.position, cam.transform.rotation);
                captureCam.enabled = false;
                captureCam.clearFlags = CameraClearFlags.SolidColor;
                captureCam.backgroundColor = c.bg;
                rt = new RenderTexture(rw, rh, 24, RenderTextureFormat.ARGB32);
                var prevActive = RenderTexture.active;
                captureCam.targetTexture = rt;
                RenderTexture.active = rt;
                captureCam.Render();
                tex = new Texture2D(rw, rh, TextureFormat.RGB24, false);
                tex.ReadPixels(new Rect(0, 0, rw, rh), 0, 0);
                tex.Apply();
                captureCam.targetTexture = null;
                RenderTexture.active = prevActive;
                byte[] png2 = tex.EncodeToPNG();
                File.WriteAllBytes(Path.Combine(OutDir, fname), png2);
                Append("WROTE(cam) " + fname + " " + rw + "x" + rh + " " + png2.Length + "B src=" + cam.name);
            }
            finally { UnityEngine.Object.Destroy(captureGo); }
        }
        catch (Exception e) { Err("ShootCam " + e.Message); }
        finally
        {
            if (tex != null) UnityEngine.Object.Destroy(tex);
            if (rt != null) UnityEngine.Object.Destroy(rt);
        }
    }

    static Human FindContextHuman()
    {
        try
        {
            var hm = UnityEngine.Object.FindObjectOfType<Manager.HSceneManager>();
            if (hm != null && hm.Females != null && hm.Females.Length > 0) return hm.Females[0];
        }
        catch { }
        return null;
    }

    // Filtering across the WHOLE H scene (every actor). subject=head is a safe inspection mode:
    // only the selected female's face pieces remain visible, with no body or overlay UI in the capture.
    static int hNsfwFiltered = -1;
    static readonly Dictionary<int, bool> hVisInit = new Dictionary<int, bool>();
    static void ApplyVisibilityH(Cmd c)
    {
        try
        {
            int hit = 0, total = 0, kept = 0, skipInitDisabled = 0; var tokens = new List<string>();
            bool headOnly = c != null && !IsBody(c);
            var faceIds = new HashSet<int>();
            if (headOnly)
                foreach (var fr in FaceRenderers())
                    if (fr != null) faceIds.Add(fr.GetInstanceID());
            foreach (var r in UnityEngine.Object.FindObjectsOfType<Renderer>())
            {
                if (r == null) continue;
                total++;
                int id = r.GetInstanceID();
                if (!hVisInit.ContainsKey(id)) hVisInit[id] = r.enabled;
                string nm = r.name ?? "";
                string tok = NsfwToken(nm);
                // v64: head mode must NEVER re-enable a renderer the game had disabled (hidden outfit
                // slots / duplicate pieces) - resurrecting those across the H per-frame pipeline is the
                // confirmed AV trigger. want = was-enabled-at-first-sight AND (face OR head-piece).
                bool match = faceIds.Contains(id) || IsHeadPiece(nm);
                bool want = headOnly ? (hVisInit[id] && match) : hVisInit[id];
                if (headOnly && match && !hVisInit[id]) skipInitDisabled++;
                if (tok != null) { want = false; if (!tokens.Contains(tok)) tokens.Add(tok); }
                if (c != null && tok == null && MatchList(nm, c.show)) want = true;
                if (c != null && MatchList(nm, c.hide)) want = false;
                if (r.enabled != want) { try { r.enabled = want; } catch { } }
                if (!want && tok != null) hit++;
                if (want) kept++;
            }
            hNsfwFiltered = hit;
            Append("H visibility mode=" + (headOnly ? "head" : "body") + " kept=" + kept
                + " nsfwFiltered=" + hit + " initDisabledSkipped=" + skipInitDisabled
                + " of " + total + (tokens.Count > 0 ? " [" + string.Join("/", tokens.ToArray()) + "]" : ""));
        }
        catch (Exception e) { Append("ApplyVisibilityH " + e.Message); }
    }

    // v61 read-only probe of the ILLGames asset-bundle pipeline. Answers, with runtime evidence, why a
    // MOD-bundle TextAsset load logs "TextAssetData none": which manifest names exist in
    // ManifestBundlePack, whether the MOD bundle is in _mainBundle.LoadedAssetBundles, whether the
    // AssetBundleData for (bundle,asset) is a *simulation* entry, and what LoadAsset returns
    // (isDone + GetAsset<TextAsset> bytes) per manifest value. No scene mutation besides a real
    // idempotent LoadAsset call with the same arguments the game itself uses.
    // v66 read-only probe: does Unity itself accept a self-made manifest bundle, and what does the
    // game's registry currently hold? Two questions, both answered without mutating scene state:
    //   * UnityEngine.AssetBundle.LoadFromFile(<abdata>/<name>) -> LoadAsset<AssetBundleManifest>
    //     -> GetAllAssetBundles(): proves whether the file parses game-side and which names it yields;
    //   * ManifestBundlePack keys (built lazily, null at boot): proves which manifest names the game
    //     has registered at the moment of the call, and how it keys the inner bundle dictionary.
    // v67 read-only probe: what does the live character-list registry actually hold?
    // Prints, for the categories the delivery touches, the registry entry per category (type + a
    // short identifier), the number of rows keyed by a dictionary-typed backing field, and whether a
    // given row id is present. Identifiers and counts only.
    // v69 read-only reflection: dump an object's FIELDS and PROPERTIES with shape information. IL2CPP
    // wrapper objects expose most members as properties, so a field-only walk finds nothing.
    static void DumpShape(object o, string label, int depth)
    {
        if (o == null) { Append("shape " + label + " = null"); return; }
        const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        var t = o.GetType();
        Append("shape " + label + " : " + t.Name);
        if (t.IsPrimitive || o is string) { Append("shape   value = " + o); return; }
        var members = new List<string>();
        foreach (var p in t.GetProperties(FI)) { if (p.GetIndexParameters().Length == 0) members.Add("P " + p.Name); }
        foreach (var f in t.GetFields(FI)) { if (!f.Name.StartsWith("NativeMethodInfoPtr_") && !f.Name.StartsWith("NativeFieldInfoPtr_")) members.Add("F " + f.Name); }
        foreach (var m in members)
        {
            string nm = m.Substring(2);
            object v = null;
            try
            {
                if (m[0] == 'P') { var p = t.GetProperty(nm, FI); if (p != null) v = p.GetValue(o, null); }
                else { var f = t.GetField(nm, FI); if (f != null) v = f.GetValue(o); }
            }
            catch (Exception e) { Append("shape   " + m + " threw " + e.GetType().Name); continue; }
            if (v == null) { Append("shape   " + m + " = null"); continue; }
            var en = v as System.Collections.IEnumerable;
            bool scalar = (en == null) || (v is string);
            if (scalar)
            {
                Append("shape   " + m + " : " + v.GetType().Name + " = " + ("" + v));
                var vt = v.GetType();
                if (depth > 1 && !vt.IsPrimitive && !vt.IsEnum && !(v is string) && vt.IsClass)
                    DumpShape(v, label + "." + nm, depth - 1);
                continue;
            }
            int n = 0;
            var els = new List<string>();
            foreach (var el in en)
            {
                if (n >= 48) { els.Add("..."); break; }
                if (el == null) els.Add("null");
                else els.Add(n + ":" + ShortRep(el));
                n++;
            }
            Append("shape   " + m + " : " + v.GetType().Name + " count=" + n + " [" + string.Join(" | ", els.ToArray()) + "]");
            if (depth > 1 && n > 0)
            {
                object first = null;
                foreach (var el in en) { first = el; break; }
                if (first != null && !(first is string)) DumpShape(first, label + "." + nm + "[0]", depth - 1);
            }
        }
    }

    static string ShortRep(object el)
    {
        string id = MemberText(el, "id", "Id", "idx", "no", "name", "Name");
        string bi = MemberText(el, "bundleId", "bundle", "kind", "slotNo");
        string s = el.GetType().Name;
        if (id != null) s += " id=" + id;
        if (bi != null) s += " bundleId=" + bi;
        return s;
    }

    // v68 read-only probe: the live coordinate's hair slots.
    // The saved card can say 845040 while the running character already fell back to a stock style,
    // so the only usable evidence is the object the game built. Field names are discovered at runtime
    // (nowCoordinate / Hair / parts), which keeps this working across a renamed member.
    static void ProbeHairSlots(string tag)
    {
        try
        {
            const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            Human hu = human;
            if (hu == null) { Append("hairslots(" + tag + ") human=null"); return; }
            var cl = hu.cloth;
            if (cl == null) { Append("hairslots(" + tag + ") cloth=null"); return; }
            object coord = null;
            var pc = cl.GetType().GetProperty("nowCoordinate", FI);
            if (pc != null) coord = pc.GetValue(cl, null);
            if (coord == null) { Append("hairslots(" + tag + ") nowCoordinate=null"); return; }
            Append("hairslots(" + tag + ") coord=" + coord.GetType().Name);
            DumpShape(coord, "coord", 2);
            try { object hairObj = null; var ph = hu.GetType().GetProperty("hair", FI); if (ph != null) hairObj = ph.GetValue(hu, null); if (hairObj != null) DumpShape(hairObj, "hair", 2); else Append("hairslots hair=null"); } catch (Exception eh) { Append("hairslots hair threw " + eh.Message); }
            foreach (var f in coord.GetType().GetFields(FI))
            {
                object v = null;
                try { v = f.GetValue(coord); } catch { continue; }
                if (v == null) continue;
                string nm = f.Name;
                var asEnum = v as System.Collections.IEnumerable;
                if (asEnum == null || v is string)
                {
                    Append("hairslots   field " + nm + " : " + v.GetType().Name + " = " + ("" + v));
                    continue;
                }
                int n = 0;
                var ids = new List<string>();
                foreach (var el in asEnum)
                {
                    if (el == null) { ids.Add("null"); n++; continue; }
                    if (n < 64)
                    {
                        string rep = n + ":" + el.GetType().Name;
                        foreach (var pn in new[] { "id", "bundleId", "kind" })
                        {
                            object pv = null;
                            try
                            {
                                var prop = el.GetType().GetProperty(pn, FI);
                                if (prop != null) pv = prop.GetValue(el, null);
                                else
                                {
                                    var fld = el.GetType().GetField(pn, FI);
                                    if (fld != null) pv = fld.GetValue(el);
                                }
                            }
                            catch { }
                            if (pv != null) rep += " " + pn + "=" + pv;
                        }
                        ids.Add(rep);
                    }
                    n++;
                }
                Append("hairslots   field " + nm + " : count=" + n + " [" + string.Join(" | ", ids.ToArray()) + "]");
            }
        }
        catch (Exception e) { Append("hairslots(" + tag + ") FAIL " + e.Message + Inn(e)); }
    }

    // v69 read-only trace: which hair / coordinate method turns the card's hair id into the live id?
    // Every instance method whose name contains Change/Set/Load/Init/Apply on the hair and coordinate
    // types gets a postfix that logs name + int args + the live parts snapshot. Capped per method.
    static bool hairTraceOn = false;
    static readonly Dictionary<string, int> hairHits = new Dictionary<string, int>();

            // ---- v71: where does the card's hair id get lost? -----------------------------------------
    // The card stores per hair part {id, bundleId}; the loader resolves them through the list tables.
    // These patches print (a) the byte array handed to LoadBytes, with the offsets where the configured
    // ids appear as little-endian u32, and (b) the live parts right after the call, so the reset can be
    // attributed to one specific call instead of inferred from the end state.
    static bool hairBytesOn = false;
    static string[] hairBytesIds = new string[0];

    static void HairBytesInstall(string spec)
    {
        if (!string.IsNullOrEmpty(spec) && spec != "1") hairBytesIds = spec.Split(',');
        if (hairBytesOn) { Append("hairbytes already on ids=" + string.Join(",", hairBytesIds)); return; }
        hairBytesOn = true;
        var h = new HarmonyLib.Harmony("senkini.hc.headbridge.hairbytes");
        var pre = new HarmonyLib.HarmonyMethod(typeof(HeadBridgePlugin).GetMethod(nameof(PreLoadBytes)));
        var post = new HarmonyLib.HarmonyMethod(typeof(HeadBridgePlugin).GetMethod(nameof(PostLoadBytes)));
        int patched = 0;
        var names = new[] { "Character.HumanDataCoordinate", "Character.HumanDataHair",
                            "Character.HumanCoordinate", "Character.HumanHair" };
        foreach (var tn in names)
        {
            var t = FindType(tn);
            if (t == null) { Append("hairbytes: no type " + tn); continue; }
            foreach (var m in t.GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly))
            {
                if (m.Name.IndexOf("LoadBytes", StringComparison.OrdinalIgnoreCase) < 0) continue;
                TryPatch(h, "HBYTES " + tn + "." + m.Name + Sig(m), m, pre, post, null);
                patched++;
            }
        }
        Append("hairbytes installed patches=" + patched + " ids=" + string.Join(",", hairBytesIds));
    }

    static string Hex(byte[] b, int start, int n)
    {
        if (b == null) return "-";
        int a = Math.Max(0, start), e = Math.Min(b.Length, Math.Max(0, start) + n);
        var sb = new System.Text.StringBuilder();
        for (int k = a; k < e; k++) sb.Append(b[k].ToString("x2"));
        return sb.ToString();
    }

    static void ScanIds(byte[] b, string tag)
    {
        if (b == null) { Append("hb " + tag + " bytes=null"); return; }
        Append("hb " + tag + " len=" + b.Length + " head=" + Hex(b, 0, 16) + " tail=" + Hex(b, b.Length - 8, 8));
        foreach (var s in hairBytesIds)
        {
            int want;
            if (!int.TryParse(s, out want)) continue;
            var hits = new List<int>();
            for (int k = 0; k + 4 <= b.Length && hits.Count < 6; k++)
            {
                if (b[k] != (byte)(want & 0xff) || b[k + 1] != (byte)((want >> 8) & 0xff)
                    || b[k + 2] != (byte)((want >> 16) & 0xff) || b[k + 3] != (byte)((want >> 24) & 0xff)) continue;
                hits.Add(k);
            }
            var offs = new List<string>();
            foreach (var o in hits) offs.Add(o.ToString());
            Append("hb " + tag + " id=" + want + " hits=" + hits.Count + " offs=[" + string.Join(",", offs.ToArray()) + "]");
        }
    }

    public static void PreLoadBytes(object[] __args)
    {
        try
        {
            string key = "?";
            var sf = new System.Diagnostics.StackTrace(false).GetFrame(1);
            if (sf != null && sf.GetMethod() != null) key = sf.GetMethod().Name;
            var a = new List<string>();
            if (__args != null) for (int i = 0; i < Math.Min(3, __args.Length); i++) a.Add(ArgS(__args, i));
            Append("hb pre " + key + " args=[" + string.Join(",", a.ToArray()) + "] parts=" + HairPartsLine());
            byte[] bytes = null;
            if (__args != null && __args.Length > 0)
            {
                bytes = __args[0] as byte[];
                if (bytes == null && !(__args[0] is string))
                {
                    var arr = __args[0] as System.Collections.IEnumerable;
                    if (arr != null)
                    {
                        var l = new List<byte>();
                        foreach (var o in arr) { if (l.Count > 400000) break; l.Add(Convert.ToByte(o)); }
                        if (l.Count > 0) bytes = l.ToArray();
                    }
                }
            }
            ScanIds(bytes, key);
        }
        catch (Exception e) { Append("hb pre threw " + e.GetType().Name); }
    }

    public static void PostLoadBytes(object __instance, object[] __args)
    {
        try
        {
            string key = "?";
            var sf = new System.Diagnostics.StackTrace(false).GetFrame(1);
            if (sf != null && sf.GetMethod() != null) key = sf.GetMethod().Name;
            string inst = "?";
            try { inst = __instance == null ? "null" : __instance.GetType().Name; } catch { }
            Append("hb post " + key + " inst=" + inst + " deser=" + HairPartsOf(__instance, true)
                   + " live=" + HairPartsLine());
            // v75: keep the first deserialized coordinate of a card load - that is snapshot 0, the one the
            // game itself saves back, and the only place the card's hair ids still exist intact.
            if (__instance != null && inst == "HumanDataCoordinate" && cardCoordWant > 0)
            {
                cardCoordRef = __instance;
                cardCoordWant = 0;
                Append("hb keep cardcoord");
                try { CoordSlotLine("coord card ref", __instance); } catch { }
                // the parsed object is the same instance the live coordinate points at, and the next load
                // overwrites it with defaults, so only the values survive: copy them out right here.
                try
                {
                    var cel = Elements(SlotArray(MemberObj(__instance, "Clothes", "clothes")));
                    for (int i = 0; i < 8 && i < cel.Length; i++)
                    {
                        cardClothId[i] = ToInt(MemberText(cel[i], "id"));
                        cardClothSub[i, 0] = ToInt(MemberText(cel[i], "subId01"));
                        cardClothSub[i, 1] = ToInt(MemberText(cel[i], "subId02"));
                        cardClothSub[i, 2] = ToInt(MemberText(cel[i], "subId03"));
                    }
                    cardClothWant = 0;
                    Append("hb keep cardcloth id=[" + string.Join(",", Array.ConvertAll(cardClothId, x => x.ToString())) + "]");
                }
                catch (Exception e) { Append("hb keep cardcloth " + e.Message); }
            }
            if (__instance != null && inst == "HumanDataCoordinate" && cardHairWant > 0)
            {
                var pl = PartList(MemberObj(__instance, "Hair", "hair"));
                if (pl != null && pl.Count >= 2)
                {
                    for (int i = 0; i < 4 && i < pl.Count; i++)
                    {
                        cardHairId[i] = ToInt(MemberText(pl[i], "id"));
                        cardHairBundle[i] = ToInt(MemberText(pl[i], "bundleId"));
                    }
                    cardHairWant--;
                    Append("hb keep cardhair id=[" + string.Join(",", cardHairId) + "] bundle=["
                           + string.Join(",", cardHairBundle) + "]");
                }
                else Append("hb keep: parts unreadable (" + (pl == null ? "null" : "n=" + pl.Count) + ")");
            }
        }
        catch (Exception e) { Append("hb post threw " + e.GetType().Name); }
    }

    // v76b: the game parses the card into a HumanDataCoordinate through LoadBytes; keep that very object
    // so the live coordinate can be assigned from it with HumanCoordinate.AssignCoordinate/SetNowCoordinate.
    static object cardCoordRef = null;
    static int cardCoordWant = 0;
    static int coordApplied = 0;
    static int[] cardClothId = new int[8];
    static int[,] cardClothSub = new int[8, 3];
    static int cardClothWant = 0;

    static int[] cardHairId = new int[4];
    static int[] cardHairBundle = new int[4];
    static int cardHairWant = 0;

    // v75: Il2Cpp arrays are not IList, so the parts collection is normalised through IEnumerable once and
    // then indexed. Every hair reader/writer in this file goes through here.
    static List<object> PartList(object hair)
    {
        try
        {
            object parts = MemberObj(hair, "parts", "Parts");
            if (parts == null) return null;
            var l = parts as System.Collections.IList;
            if (l != null)
            {
                var o = new List<object>();
                for (int i = 0; i < l.Count; i++) o.Add(l[i]);
                return o;
            }
            var en = parts as System.Collections.IEnumerable;
            if (en == null) return null;
            var res = new List<object>();
            foreach (var p in en) { res.Add(p); if (res.Count > 32) break; }
            return res;
        }
        catch { return null; }
    }

    static int ToInt(string s)
    {
        int v = -2;
        if (s != null && int.TryParse(s, out v)) return v;
        return -2;
    }

    static bool chaListOn = false;

    static void ChaListInstall()
    {
        if (chaListOn) { Append("chalist already on"); return; }
        chaListOn = true;
        var h = new HarmonyLib.Harmony("senkini.hc.headbridge.chalist");
        var post = new HarmonyLib.HarmonyMethod(typeof(HeadBridgePlugin).GetMethod(nameof(PostChaList)));
        int patched = 0;
        var t = FindType("ChaListControl");
        if (t == null) { Append("chalist: no ChaListControl type"); return; }
        foreach (var m in t.GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
        {
            if (m.Name != "GetListInfo" && m.Name != "IsSuccess") continue;
            TryPatch(h, "CHALIST " + m.Name + Sig(m), m, null, post, null);
            patched++;
        }
        Append("chalist installed patches=" + patched);
    }

    public static void PostChaList(object[] __args, object __result)
    {
        try
        {
            var a = new List<string>();
            if (__args != null) for (int i = 0; i < Math.Min(4, __args.Length); i++) a.Add(ArgS(__args, i));
            Append("chalist args=[" + string.Join(",", a.ToArray()) + "] result=" + (__result == null ? "null" : __result.ToString()));
        }
        catch { }
    }

    static string HairPartsLine()
    {
        try
        {
            const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            if (human == null) return "human=null";
            var cl = human.cloth;
            if (cl == null) return "cloth=null";
            object coord = null;
            var pc = cl.GetType().GetProperty("nowCoordinate", FI);
            if (pc != null) coord = pc.GetValue(cl, null);
            if (coord == null) return "coord=null";
            return HairPartsOf(coord, false);
        }
        catch (Exception e) { return "err:" + e.GetType().Name; }
    }

    // v74: same read, but for an arbitrary coordinate instance (the LoadBytes __instance is the object
    // that was just deserialized - that is the one that tells whether the card's ids survived parsing).
    static object MemberObj(object o, params string[] names)
    {
        const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        if (o == null) return null;
        foreach (var nm in names)
        {
            try
            {
                var p = o.GetType().GetProperty(nm, FI);
                if (p != null) { var v = p.GetValue(o, null); if (v != null) return v; }
                var f = o.GetType().GetField(nm, FI);
                if (f != null) { var v = f.GetValue(o); if (v != null) return v; }
            }
            catch { }
        }
        return null;
    }

    static string HairPartsOf(object coord, bool withVersion)
    {
        try
        {
            if (coord == null) return "coord=null";
            object hair = MemberObj(coord, "Hair", "hair");
            if (hair == null) return "hair=null";
            object parts = MemberObj(hair, "parts", "Parts");
            var en = parts as System.Collections.IEnumerable;
            var l = new List<string>();
            if (en != null)
            {
                int i = 0;
                foreach (var p in en)
                {
                    if (i >= 4) break;
                    l.Add(i + ":" + (p == null ? "null" : (MemberText(p, "id") + "/" + MemberText(p, "bundleId"))));
                    i++;
                }
            }
            string v = "";
            if (withVersion) v = " ver=" + (MemberText(hair, "version", "Version") ?? "?");
            return "[" + string.Join(" ", l.ToArray()) + "]" + v;
        }
        catch (Exception e) { return "err:" + e.GetType().Name; }
    }

    // v69 read-only probe: the live cha-list table of one category, in the game's own order, so an
    // "id" can be compared against its position (directory index) and against the list rows that are
    // actually registered. spec = "bo_hair_f#845040,845041;bo_hair_b#...".
    // _table is a property of the wrapper (a field lookup finds nothing), so it is read typed: the
    // inner dictionary is iteration-ordered by load order, which is what a directory index means.
    static void ProbeListOrder(string spec)
    {
        try
        {
            var cc = HumanManager.chaListCtrl;
            if (cc == null) { Append("listorder: chaListCtrl null"); return; }
            foreach (var rawChunk in spec.Split(';'))
            {
                string chunk = (rawChunk ?? "").Trim();
                if (chunk.Length == 0) continue;
                var wants = new List<int>();
                int h = chunk.IndexOf('#');
                if (h >= 0)
                {
                    foreach (var q in chunk.Substring(h + 1).Split(','))
                    {
                        int iv;
                        if (int.TryParse(q.Trim(), out iv)) wants.Add(iv);
                    }
                    chunk = chunk.Substring(0, h);
                }
                ChaListDefine.CategoryNo cat;
                if (!TryCat(chunk, out cat)) { Append("listorder: unknown category '" + chunk + "'"); continue; }
                var ids = new List<int>();
                try
                {
                    var live = cc._table[cat];
                    if (live == null) { Append("listorder " + chunk + " = absent"); continue; }
                    Append("listorder " + chunk + " count=" + live.Count + " type=" + live.GetType().Name);
                    foreach (var kv in live) ids.Add(kv.Key);
                }
                catch (Exception e) { Append("listorder " + chunk + " read threw " + e.GetType().Name + ": " + e.Message); continue; }
                var head = new List<string>();
                for (int i = 0; i < Math.Min(30, ids.Count); i++) head.Add(i + ":" + ids[i]);
                Append("listorder " + chunk + " first=" + string.Join(",", head.ToArray()));
                bool sorted = true;
                for (int i = 1; i < ids.Count; i++) if (ids[i] < ids[i - 1]) { sorted = false; break; }
                Append("listorder " + chunk + " ascending=" + sorted + " last=" + (ids.Count > 0 ? ids[ids.Count - 1].ToString() : "-"));
                foreach (var w in wants)
                {
                    int at = ids.IndexOf(w);
                    Append("listorder " + chunk + " id=" + w + " index=" + (at < 0 ? "absent" : at.ToString()));
                    if (at >= 0)
                    {
                        int a = Math.Max(0, at - 2), b = Math.Min(ids.Count - 1, at + 2);
                        var nb = new List<string>();
                        for (int i = a; i <= b; i++) nb.Add(i + ":" + ids[i]);
                        Append("listorder " + chunk + " around=" + string.Join(" ", nb.ToArray()));
                    }
                }
            }
        }
        catch (Exception e) { Append("listorder FAIL " + e.Message + Inn(e)); }
    }

    static bool TryCat(string name, out ChaListDefine.CategoryNo cat)
    {
        cat = ChaListDefine.CategoryNo.bo_head;
        try
        {
            foreach (ChaListDefine.CategoryNo c in Enum.GetValues(typeof(ChaListDefine.CategoryNo)))
                if (string.Equals(c.ToString(), name, StringComparison.OrdinalIgnoreCase)) { cat = c; return true; }
        }
        catch { }
        return false;
    }

    // Ordered ids of one category container, walked generically: an id-keyed dictionary keeps its
    // insertion order, a list is already ordered, and a wrapper object is entered through its first
    // non-empty collection member (bounded depth).
    static List<string> OrderedIds(object cont, int depth)
    {
        var l = new List<string>();
        if (cont == null || depth < 0) return l;
        const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        var d = cont as System.Collections.IDictionary;
        if (d != null)
        {
            foreach (var k in d.Keys) l.Add("" + k);
            return l;
        }
        var en = cont as System.Collections.IEnumerable;
        if (en != null && !(cont is string))
        {
            foreach (var el in en)
            {
                if (el == null) { l.Add("null"); continue; }
                string id = MemberText(el, "id", "Id", "ID", "idx", "no", "key");
                if (id != null) l.Add(id);
                else l.AddRange(OrderedIds(el, depth - 1));
            }
            if (l.Count > 0) return l;
        }
        foreach (var f in cont.GetType().GetFields(FI))
        {
            object v = null; try { v = f.GetValue(cont); } catch { continue; }
            if (v == null || v is string || !(v is System.Collections.IEnumerable)) continue;
            var sub = OrderedIds(v, depth - 1);
            if (sub.Count > 0)
            {
                Append("listorder   ids from member " + f.Name + " (" + v.GetType().Name + ")");
                return sub;
            }
        }
        return l;
    }

    static string MemberText(object o, params string[] names)
    {
        const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        foreach (var nm in names)
        {
            try
            {
                var p = o.GetType().GetProperty(nm, FI);
                if (p != null) { var v = p.GetValue(o, null); if (v != null) return "" + v; }
                var f = o.GetType().GetField(nm, FI);
                if (f != null) { var v = f.GetValue(o); if (v != null) return "" + v; }
            }
            catch { }
        }
        return null;
    }

    static void ProbeListDump(string spec)
    {
        try
        {
            var cc = HumanManager.chaListCtrl;
            if (cc == null) { Append("listdump: chaListCtrl null"); return; }
            const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            var t = cc.GetType();
            Append("listdump type=" + t.FullName);
            foreach (var f in t.GetFields(FI)) Append("listdump field " + f.Name + " : " + f.FieldType.Name);
            var cats = new ChaListDefine.CategoryNo[] {
                ChaListDefine.CategoryNo.bo_head, ChaListDefine.CategoryNo.bo_hair_f,
                ChaListDefine.CategoryNo.bo_hair_b, ChaListDefine.CategoryNo.co_top };
            var ft = t.GetField("_table", FI);
            object tbl = ft == null ? null : ft.GetValue(cc);
            Append("listdump _table=" + (tbl == null ? "null" : tbl.GetType().Name));
            if (tbl != null)
            {
                var idict = tbl as System.Collections.IDictionary;
                if (idict != null)
                {
                    Append("listdump _table entries=" + idict.Count);
                    foreach (var cat in cats)
                    {
                        object v = null;
                        try { if (idict.Contains(cat)) v = idict[cat]; } catch { }
                        Append("listdump _table[" + cat + "] = " + (v == null ? "absent" : v.GetType().Name + " '" + ("" + v).Trim() + "'"));
                    }
                }
            }
            // any dictionary field: count keys, list the ones the delivery uses, and a few neighbours
            var ids = new List<long>();
            foreach (var raw in spec.Split(','))
            {
                long q;
                if (long.TryParse(raw.Trim(), out q)) ids.Add(q);
            }
            foreach (var f in t.GetFields(FI))
            {
                var d = f.GetValue(cc) as System.Collections.IDictionary;
                if (d == null) continue;
                Append("listdump dict " + f.Name + " count=" + d.Count + " keyType=" + (d.Count > 0 ? "" + d.Keys.GetType().Name : "?"));
                int shown = 0;
                var keys = new List<object>();
                foreach (var k in d.Keys) { keys.Add(k); if (++shown >= 3) break; }
                foreach (var k in keys) Append("listdump   sample key " + k + " (" + ("" + k).GetType().Name + ")");
                foreach (var id in ids)
                {
                    bool hit = false;
                    try { hit = d.Contains(id); } catch { }
                    if (!hit) { try { hit = d.Contains("" + id); } catch { } }
                    Append("listdump   id " + id + " in " + f.Name + " = " + hit);
                }
            }
            var mGi = t.GetMethod("GetListInfo", FI);
            Append("listdump GetListInfo=" + (mGi == null ? "none" : mGi.GetParameters().Length + "p"));
            if (mGi != null && mGi.GetParameters().Length == 2)
            {
                foreach (var cat in cats)
                {
                    foreach (var id in ids)
                    {
                        object r = null;
                        try { r = mGi.Invoke(cc, new object[] { cat, (int)id }); }
                        catch (Exception e) { Append("listdump GetListInfo(" + cat + "," + id + ") threw " + e.GetType().Name); continue; }
                        string rep = r == null ? "null" : r.GetType().Name;
                        if (r != null)
                        {
                            try
                            {
                                var pt = r.GetType().GetProperty("Name", FI) ?? r.GetType().GetProperty("name", FI);
                                if (pt != null) rep += " name='" + pt.GetValue(r, null) + "'";
                            }
                            catch { }
                        }
                        Append("listdump GetListInfo(" + cat + "," + id + ") = " + rep);
                    }
                }
            }
        }
        catch (Exception e) { Append("listdump FAIL " + e.Message + Inn(e)); }
    }

    static void ProbeManifestReg(string spec)
    {
        foreach (var raw in spec.Split(';'))
        {
            string t = raw.Trim();
            if (t.Length > 0) ProbeManifestRegOne(t);
        }
    }

    static void ProbeManifestRegOne(string name)
    {
        try
        {
            var abm = FindBridgeType("ILLGames.AssetBundleManager", "AssetBundleManager");
            if (abm == null) { Append("mreg: no AssetBundleManager type"); return; }
            const BindingFlags FS = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static;
            Append("mreg target=" + name);
            // -- 1) registry shape / contents
            try
            {
                var pp = abm.GetProperty("ManifestBundlePack", FS);
                var d = pp == null ? null : pp.GetValue(null, null) as System.Collections.IDictionary;
                if (d == null) Append("mreg pack=null");
                else
                {
                    var ks = new List<string>();
                    foreach (var k in d.Keys) ks.Add("" + k);
                    Append("mreg pack keys(" + ks.Count + ")=" + string.Join("|", ks.ToArray()));
                    object pack = null;
                    foreach (var k in d.Keys) { if ("" + k == name) pack = d[k]; }
                    var inner = pack as System.Collections.IDictionary;
                    if (pack == null) Append("mreg pack[" + name + "]=absent");
                    else if (inner == null) Append("mreg pack[" + name + "] type=" + pack.GetType().Name + " (not a dictionary)");
                    else
                    {
                        int n = inner.Count, hit = 0, lower = 0;
                        string sample = "";
                        foreach (var k in inner.Keys)
                        {
                            string s2 = "" + k;
                            if (s2.IndexOf("hanabi", StringComparison.OrdinalIgnoreCase) >= 0)
                            {
                                hit++;
                                if (s2 == s2.ToLowerInvariant()) lower++;
                                if (sample.Length < 260) sample += s2 + ",";
                            }
                        }
                        Append("mreg pack[" + name + "] entries=" + n + " hanabiKeyHits=" + hit + " lowercased=" + lower + " sample=" + sample);
                    }
                }
            }
            catch (Exception e) { Append("mreg pack threw " + e.Message); }
            // -- 2) does Unity parse the bundle we ship?
            try
            {
                string root = Path.GetFullPath(Path.Combine(OutDir, "..", "..", ".."));
                string file = Path.Combine(root, "abdata", name);
                Append("mreg file=" + file + " exists=" + File.Exists(file));
                var bundle = UnityEngine.AssetBundle.LoadFromFile(file);
                if (bundle == null) Append("mreg LoadFromFile=null (file rejected by Unity)");
                else
                {
                    Append("mreg LoadFromFile ok name=" + bundle.name);
                    var manRet = bundle.LoadAsset("assetbundlemanifest", Il2CppInterop.Runtime.Il2CppType.Of<UnityEngine.AssetBundleManifest>());
                    if (manRet == null) Append("mreg LoadAsset<AssetBundleManifest>=null");
                    else
                    {
                        var man = manRet.Cast<UnityEngine.AssetBundleManifest>();
                        var all = man.GetAllAssetBundles();
                        var nm = new List<string>();
                        for (int i = 0; i < all.Length; i++) nm.Add(all[i]);
                        Append("mreg gameSideNames(" + nm.Count + ")=" + string.Join("|", nm.ToArray()));
                        if (nm.Count > 0)
                        {
                            try { Append("mreg hash0=" + man.GetAssetBundleHash(nm[0]).ToString()); }
                            catch (Exception eh) { Append("mreg hash0 threw " + eh.Message); }
                        }
                    }
                    bundle.Unload(false);
                }
            }
            catch (Exception e) { Append("mreg unity threw " + e.Message + Inn(e)); }
        }
        catch (Exception e) { Append("mreg FAIL " + e.Message + Inn(e)); }
    }

    static void ProbeAB(string spec)
    {
        try
        {
            var abm = FindBridgeType("ILLGames.AssetBundleManager", "AssetBundleManager");
            if (abm == null) { Append("abprobe: no AssetBundleManager type"); return; }
            Type abdT = FindBridgeType("ILLGames.AssetBundleData", "AssetBundleData");
            const BindingFlags FS = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static;
            const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            string mainName = "?";
            try
            {
                var pm = abm.GetProperty("MAIN_MANIFEST_NAME", FS);
                if (pm != null) mainName = "" + pm.GetValue(null, null);
                else { var fm = abm.GetField("MAIN_MANIFEST_NAME", FS); if (fm != null) mainName = "" + fm.GetValue(null); }
            }
            catch (Exception e) { mainName = "threw " + e.Message; }
            Append("abprobe MAIN_MANIFEST_NAME=" + mainName);
            try
            {
                var pp = abm.GetProperty("ManifestBundlePack", FS);
                var d = pp == null ? null : pp.GetValue(null, null) as System.Collections.IDictionary;
                if (d == null) Append("abprobe ManifestBundlePack = null");
                else
                {
                    var ks = new List<string>();
                    foreach (var k in d.Keys) ks.Add("" + k);
                    Append("abprobe ManifestBundlePack keys(" + ks.Count + ")=[" + string.Join(",", ks.ToArray()) + "]");
                }
            }
            catch (Exception e) { Append("abprobe ManifestBundlePack threw " + e.Message); }
            try
            {
                var pmb = abm.GetProperty("_mainBundle", FS);
                object mb = pmb == null ? null : pmb.GetValue(null, null);
                if (mb == null) Append("abprobe _mainBundle = null");
                else
                {
                    var pl = mb.GetType().GetProperty("LoadedAssetBundles", FI);
                    var dd = pl == null ? null : pl.GetValue(mb, null) as System.Collections.IDictionary;
                    if (dd == null) Append("abprobe mainBundle.LoadedAssetBundles = null");
                    else
                    {
                        int tot = dd.Count, han = 0;
                        var hanKeys = new List<string>();
                        foreach (System.Collections.DictionaryEntry de in dd)
                        {
                            string k = "" + de.Key;
                            if (k.IndexOf("hanabi", StringComparison.OrdinalIgnoreCase) >= 0) { han++; hanKeys.Add(k); }
                            if (k.IndexOf("oo_base", StringComparison.OrdinalIgnoreCase) >= 0) hanKeys.Add("[oo]" + k);
                        }
                        Append("abprobe mainBundle.loaded total=" + tot + " hits(" + han + ")=[" + string.Join(",", hanKeys.ToArray()) + "]");
                    }
                }
            }
            catch (Exception e) { Append("abprobe mainBundle threw " + e.Message); }
            var mGl = abm.GetMethod("GetLoadedAssetBundle", FS, null, new[] { typeof(string), typeof(string) }, null);
            MethodInfo mLoad = null;
            foreach (var mm in abm.GetMethods(FS))
            {
                if (mm.Name != "LoadAsset") continue;
                var ps = mm.GetParameters();
                if (ps.Length == 4 && ps[0].ParameterType == typeof(string) && ps[1].ParameterType == typeof(string))
                { mLoad = mm; break; }
            }
            Type taT = typeof(UnityEngine.TextAsset);
            foreach (var pairRaw in spec.Split(';'))
            {
                string pair = pairRaw.Trim();
                if (pair.Length == 0) continue;
                var kv = pair.Split('|');
                string b = kv[0], an = kv.Length > 1 ? kv[1] : "";
                string manExtra = kv.Length > 2 ? kv[2].Trim() : "";
                var probeMans = new List<string> { null, "abdata", mainName };
                if (manExtra.Length > 0 && !probeMans.Contains(manExtra)) probeMans.Add(manExtra);
                Append("abprobe == " + b + " / " + an + (manExtra.Length > 0 ? " / extraManifest=" + manExtra : ""));
                foreach (var man in probeMans)
                {
                    if (mGl == null) { Append("   no GetLoadedAssetBundle"); break; }
                    try
                    {
                        object lb = mGl.Invoke(null, new object[] { b, man });
                        Append("   GetLoadedAssetBundle(manifest=" + (man == null ? "<null>" : man) + ") -> "
                            + (lb == null ? "NULL" : lb.GetType().Name));
                    }
                    catch (Exception e) { Append("   GetLoadedAssetBundle(manifest=" + (man == null ? "<null>" : man) + ") threw " + e.Message); }
                }
                if (abdT != null)
                {
                    try
                    {
                        var ctor = abdT.GetConstructor(new[] { typeof(string), typeof(string) });
                        object bd = ctor == null ? null : ctor.Invoke(new object[] { b, an });
                        if (bd == null) Append("   no AssetBundleData(string,string) ctor");
                        else
                        {
                            string rep = "";
                            foreach (var pn in new[] { "IsEmpty", "IsFile", "isSimulation" })
                                try { var p = abdT.GetProperty(pn, FI); if (p != null) rep += pn + "=" + p.GetValue(bd, null) + " "; } catch { rep += pn + "=threw "; }
                            try { var p = abdT.GetProperty("bundlePath", FI); if (p != null) rep += "bundlePath=" + p.GetValue(bd, null); } catch { }
                            try
                            {
                                var p = abdT.GetProperty("AllAssetNames", FI);
                                object a = p == null ? null : p.GetValue(bd, null);
                                string nrep;
                                if (a == null) nrep = "NULL";
                                else
                                {
                                    try
                                    {
                                        var lp = a.GetType().GetProperty("Length");
                                        nrep = "" + (lp == null ? "?" : lp.GetValue(a, null));
                                    }
                                    catch (Exception e2) { nrep = "len-threw"; }
                                }
                                rep += " AllAssetNames=" + nrep;
                            }
                            catch (Exception e) { rep += " AllAssetNames=threw(" + e.Message + ")"; }
                            Append("   AssetBundleData: " + rep);
                        }
                    }
                    catch (Exception e) { Append("   AssetBundleData probe threw " + e.Message); }
                }
                // v66: also probe the row's own manifest name (spec field 3), not just abdata.
                foreach (var man in probeMans)
                {
                    if (mGl == null) break;
                    object lb = null;
                    try { lb = mGl.Invoke(null, new object[] { b, man }); } catch { }
                    if (lb == null) continue;
                    // v65 direct evidence:UnityEngine.AssetBundle -> sync LoadAsset<TextAsset>, with
                    // instance id + byte length + sha1 prefix (live MOD vs vanilla byte compare).
                    try
                    {
                        object abundle = null;
                        foreach (var pn in new[] { "AssetBundle", "assetBundle", "Bundle" })
                        {
                            var pab = lb.GetType().GetProperty(pn, FI);
                            if (pab != null) { try { abundle = pab.GetValue(lb, null); } catch { }
                                if (abundle != null) break; }
                        }
                        if (abundle == null) { Append("   AB-fetch(manifest=" + (man ?? "<null>") + "): no AssetBundle prop on " + lb.GetType().Name); continue; }
                        var abT2 = abundle.GetType();
                        MethodInfo mLA = null;
                        foreach (var mm in abT2.GetMethods(BindingFlags.Public | BindingFlags.Instance))
                        {
                            var ps = mm.GetParameters();
                            if (mm.Name == "LoadAsset" && ps.Length == 2 && ps[0].ParameterType == typeof(string) && ps[1].ParameterType == typeof(Type))
                            { mLA = mm; break; }
                        }
                        if (mLA == null) { Append("   AB-fetch: no LoadAsset(string,Type) on " + abT2.Name); continue; }
                        object asst = mLA.Invoke(abundle, new object[] { an, taT });
                        var taj = asst as UnityEngine.TextAsset;
                        if (taj == null) { Append("   AB.LoadAsset(manifest=" + (man ?? "<null>") + ") -> NULL"); continue; }
                        byte[] by = null;
                        try { by = taj.bytes; } catch { }
                        // FNV-1a (pure arithmetic - BepInEx runtime lacks Crypto primitives assembly)
                        string sha = "?";
                        try
                        {
                            if (by != null)
                            {
                                ulong fv = 14695981039346656037UL;
                                for (int zi = 0; zi < by.Length; zi++)
                                { fv ^= by[zi]; fv *= 1099511628211UL; }
                                sha = fv.ToString("x16");
                            }
                        }
                        catch { }
                        Append("   AB.LoadAsset(manifest=" + (man ?? "<null>") + ") -> TextAsset inst="
                            + taj.GetInstanceID() + " len=" + (by == null ? -1 : by.Length) + " fnv=" + sha);
                    }
                    catch (Exception e) { Append("   AB-fetch threw " + e.Message); }
                    break; // first successful manifest is enough
                }
                foreach (var man in new[] { null, "abdata" })
                {
                    if (mLoad == null) { Append("   no LoadAsset(4-arg)"); break; }
                    try
                    {
                        // the game signature's Type parameter is the il2cpp mirror of System.Type
                        object typeArg = taT;
                        var pt = mLoad.GetParameters()[2].ParameterType;
                        if (pt.FullName != "System.Type")
                        {
                            // v65: the codebase's own idiom (Il2CppType.Of<TextAsset>) is the proper
                            // System.Type -> il2cpp mirror; captured game Type is the fallback.
                            object mir = null;
                            try
                            {
                                var cppT = Type.GetType("Il2CppInterop.Runtime.Il2CppType, Il2CppInterop.Runtime");
                                var ofm = cppT == null ? null : cppT.GetMethod("Of", Type.EmptyTypes);
                                if (ofm != null) mir = ofm.MakeGenericMethod(taT).Invoke(null, null);
                            }
                            catch { }
                            if (mir != null && pt.IsInstanceOfType(mir)) typeArg = mir;
                            else if (capturedType != null && pt.IsInstanceOfType(capturedType)) typeArg = capturedType;
                            else
                            {
                                object conv = null;
                                foreach (var om in pt.GetMethods(BindingFlags.Public | BindingFlags.Static))
                                {
                                    if (om.Name != "op_Implicit") continue;
                                    var op2 = om.GetParameters();
                                    if (op2.Length == 1 && (op2[0].ParameterType == typeof(Type) || op2[0].ParameterType.FullName == "System.Type"))
                                    { conv = om.Invoke(null, new object[] { taT }); break; }
                                }
                                if (conv != null) typeArg = conv;
                            }
                        }
                        object op = mLoad.Invoke(null, new object[] { b, an, typeArg, man });
                        if (op == null) { Append("   LoadAsset(manifest=" + (man ?? "<null>") + ") -> NULL op"); continue; }
                        string st = "LoadAsset(manifest=" + (man ?? "<null>") + ") op=" + op.GetType().Name;
                        var pi = op.GetType().GetProperty("isDone", FI) ?? op.GetType().GetProperty("IsDone", FI);
                        if (pi != null) { try { st += " isDone=" + pi.GetValue(op, null); } catch { }
                        }
                        MethodInfo ga = null;
                        foreach (var mm in op.GetType().GetMethods(FI))
                            if (mm.Name == "GetAsset" && mm.IsGenericMethod && mm.GetParameters().Length == 0) { ga = mm; break; }
                        if (ga == null) st += " no GetAsset<T>";
                        else
                        {
                            try
                            {
                                object asst = ga.MakeGenericMethod(taT).Invoke(op, null);
                                var ta = asst as UnityEngine.TextAsset;
                                st += " GetAsset=" + (ta == null ? "null" : (ta.bytes == null ? "obj-nullbytes" : "bytes=" + ta.bytes.Length));
                            }
                            catch (Exception e) { st += " GetAsset threw " + e.Message; }
                        }
                        Append("   " + st);
                    }
                    catch (Exception e) { Append("   LoadAsset(manifest=" + (man ?? "<null>") + ") threw " + e.Message); }
                }
            }
        }
        catch (Exception e) { Append("abprobe FAIL " + e.Message + Inn(e)); }
    }

    static bool RequestScene(string name)
    {
        string k = (name ?? "").Trim().ToLowerInvariant();
        HC.Scenes target;
        if (k == "maker" || k == "characustom") { target = HC.Scenes.CharaCustom; sceneTarget = "maker"; }
        else if (k == "freeh" || k == "free") { target = HC.Scenes.FreeH; sceneTarget = "freeh"; }
        else if (k == "title") { target = HC.Scenes.Title; sceneTarget = "title"; }
        else { Err("scene unknown '" + name + "' (maker|freeh|title)"); return false; }
        try
        {
            var g = UnityEngine.Object.FindObjectOfType<Manager.Game>();
            if (g == null) { Err("scene: no Manager.Game"); return false; }
            g.LoadSceneAsync(target, false, null, null);
            sceneWait = 1;
            Append("scene request " + k + " -> " + target);
            return true;
        }
        catch (Exception e) { Err("scene " + e.Message + Inn(e)); return false; }
    }

    static float hCoreAt = 0f;

    static void WaitScene()
    {
        float now = Time.realtimeSinceStartup;
        bool arrived = false;
        if (sceneTarget == "maker") { try { var hc = UnityEngine.Object.FindObjectOfType<HumanCustom>(); arrived = hc != null && hc.Human != null; } catch { } }
        else if (sceneTarget == "freeh") arrived = ctxFreeH && SceneTag() == "freeh";
        else if (sceneTarget == "title") arrived = !ctxMaker && !ctxFreeH && !ctxH;
        else if (sceneTarget == "hscene")
        {
            // The H scene appears in stages: the female Human spawns first (still parked under
            // ________Stashing at the origin), then the game's own HScene.Start coroutine finishes
            // the male load, picks the start animation and moves everyone into place. Reporting at
            // the first stage would show pos=(0,0,0) and an unwired character-choice panel, so wait
            // for the panel to fill (with a bounded fallback) before declaring the scene arrived.
            try
            {
                var hm = UnityEngine.Object.FindObjectOfType<Manager.HSceneManager>();
                bool core = ctxH && SceneTag() == "hscene" && hm != null
                    && hm.Females != null && hm.Females.Length > 0 && hm.Females[0] != null;
                if (core && hCoreAt == 0f) hCoreAt = now;
                bool wired = false, placed = false;
                try
                {
                    var cc = hm != null && hm.Hscene != null ? hm.Hscene._chaChoice : null;
                    wired = cc != null && cc._females != null && cc._females.Length > 0;
                }
                catch { wired = false; }
                try
                {
                    var f0 = hm != null && hm.Females.Length > 0 ? hm.Females[0] : null;
                    if (f0 != null && f0.transform != null)
                    {
                        var p = f0.transform.position;
                        placed = p.x * p.x + p.z * p.z > 1e-4f || (p.y > 0.001f || p.y < -0.001f);
                    }
                }
                catch { placed = false; }
                arrived = core && wired && placed;
            }
            catch { }
        }
        if (arrived)
        {
            DumpHFields();
            if (sceneTarget == "hscene")
            {
                human = FindContextHuman();
                RebuildBoneCache();
                RefreshVisCache();
                if (!string.IsNullOrEmpty(cur.expr) || !string.IsNullOrEmpty(cur.exprSet)
                    || cur.exprDump == 1 || cur.exprMap == 1 || cur.rendList == 1
                    || !string.IsNullOrEmpty(cur.hideRend) || !string.IsNullOrEmpty(cur.showRend)
                    || hideRendSet.Count > 0)
                {
                    if (human != null) ApplyExpr(null, cur);
                    if (cur.exprDump == 1) DumpExpr(null);
                    if (cur.exprMap == 1) ExprMap(null);
                    if (cur.rendList == 1) DumpRenderers(null);
                    ApplyHideRend(null, cur);
                }
                cur.nsfw = 1;
                ApplyVisibilityH(cur);
                extraSettle = 6f; hCoreAt = 0f; // let the H character finish instantiating
            }
            Append("scene arrived " + sceneTarget + " @+" + (int)(now - stepAt) + "s");
            WriteResult(cur); qi++;
            step = SceneTag() == "maker" ? 0 : 1; stepAt = now; sceneWait = 0; sceneTarget = null;
        }
        else if (now - stepAt > 90f)
        {
            DumpHFields();
            Err("scene timeout 90s waiting for " + sceneTarget + " (scene=" + SceneTag() + ")");
            WriteResult(cur); qi++;
            step = SceneTag() == "maker" ? 0 : 1; stepAt = now; sceneWait = 0; sceneTarget = null;
        }
    }

    static void DumpHFields()
    {
        try
        {
            var hm = UnityEngine.Object.FindObjectOfType<Manager.HSceneManager>();
            if (hm == null) { Append("hscene fields: no manager"); return; }
            Append("hscene fields PngFemales=" + (hm.PngFemales != null && hm.PngFemales.Length > 0 ? hm.PngFemales[0] : "<empty>")
                + " Females.len=" + (hm.Females != null ? hm.Females.Length : -1)
                + " F0=" + (hm.Females != null && hm.Females.Length > 0 && hm.Females[0] != null)
                + " Hscene=" + (hm.Hscene != null) + " MapID=" + hm.MapID);
            var hs = hm.Hscene;
            if (hs != null)
            {
                int cf = hs._chaFemales != null ? hs._chaFemales.Length : -1;
                bool cf0 = hs._chaFemales != null && hs._chaFemales.Length > 0 && hs._chaFemales[0] != null;
                var cc = hs._chaChoice;
                int ccf = cc != null && cc._females != null ? cc._females.Length : -1;
                bool ccf0 = cc != null && cc._females != null && cc._females.Length > 0 && cc._females[0] != null;
                Append("hscene inner _chaFemales.len=" + cf + " cf0=" + cf0 + " chaChoice._females.len=" + ccf + " ccf0=" + ccf0);
                if (hm.Females != null && hm.Females.Length > 0 && hm.Females[0] != null)
                {
                    var h0 = hm.Females[0];
                    Append("hscene F0 go=" + (h0.gameObject != null ? h0.gameObject.name : "null")
                        + " active=" + (h0.gameObject != null && h0.gameObject.activeInHierarchy)
                        + " pos=" + (h0.transform != null ? VP(h0.transform.position) : "?")
                        + " parent=" + (h0.transform != null && h0.transform.parent != null ? h0.transform.parent.name : "<none>"));
                }
            }
        }
        catch (Exception e) { Append("DumpHFields " + e.Message); }
    }

    // Free H start through the game's own manager. The card arrays must retain their slot count and
    // the partner card must exist; otherwise HScene.Start aborts silently before placement/UI setup.
    static bool DoHStart(Cmd c)
    {
        try
        {
            string path = ResolveCardPath(c.hstart);
            if (!File.Exists(path)) { Err("hstart card missing " + path); return false; }
            var hm = UnityEngine.Object.FindObjectOfType<Manager.HSceneManager>();
            if (hm == null) { Err("hstart: no HSceneManager"); return false; }
            string malePath = string.IsNullOrEmpty(c.hmale) ? FirstMaleCard() : ResolveMalePath(c.hmale);
            if (string.IsNullOrEmpty(malePath) || !File.Exists(malePath))
            {
                Err("hstart male card missing " + (malePath ?? "<none>"));
                return false;
            }

            int nf = 2;
            try { if (hm.PngFemales != null && hm.PngFemales.Length > nf) nf = hm.PngFemales.Length; } catch { }
            var females = new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStringArray(nf);
            females[0] = path;
            for (int i = 1; i < nf; i++) females[i] = "";
            hm.PngFemales = females;
            hm.MapID = c.hmap;
            SetMemberVal(hm, "PngMale", malePath);
            SetMemberVal(hm, "PngMaleSecond", "");
            Append("hstart set PngMale=" + malePath);
            Append("hstart set PngFemales(len=" + nf + ")[0]=" + path + " MapID=" + c.hmap);
            hVisInit.Clear();
            hNsfwFiltered = -1;
            hm.LoadHScene(); // also initializes H resources; a bare LoadSceneAsync(HScene) hangs
            sceneWait = 1; sceneTarget = "hscene"; hCoreAt = 0f;
            return true;
        }
        catch (Exception e) { Err("hstart " + e.Message + Inn(e)); return false; }
    }

    // =====================================================================================
    // v55 free-H flow: the bare HSceneManager.LoadHScene() route spawns the character but leaves it
    // at the world origin with HSceneSpriteChaChoice._females null, so the FreeH start button clearly
    // does more. This block measures that instead of guessing:
    //   * TraceInstall()   - Harmony postfixes on the H-scene init methods, one log line per hit
    //   * WatchTick()      - one compact live-state line per second while a start is in flight
    //   * ProbeFreeH()     - the FreeH screen's slots / map selector / start button, as the game set them
    //   * ProbeHScene()    - every HScene field that could explain a missing position or dropdown
    //   * TryAnim()        - call the start-animation steps by hand after a bare LoadHScene
    // =====================================================================================
    static float watchUntil = -1f;
    static float watchLast = -1f;
    static int watchSeq = 0;
    static bool tracesOn = false;

    static string VP(Vector3 v)
    {
        return "(" + v.x.ToString("0.###", CultureInfo.InvariantCulture) + ", "
                   + v.y.ToString("0.###", CultureInfo.InvariantCulture) + ", "
                   + v.z.ToString("0.###", CultureInfo.InvariantCulture) + ")";
    }

    static void WatchOn(float secs)
    {
        watchUntil = Time.realtimeSinceStartup + secs;
        watchLast = -1f;
        watchSeq = 0;
        Append("watch on " + (int)secs + "s");
    }

    static void WatchTick()
    {
        if (watchUntil < 0f) return;
        float now = Time.realtimeSinceStartup;
        if (now > watchUntil) { Append("watch end [" + HStateLine() + "]"); watchUntil = -1f; return; }
        if (now - watchLast < 1f) return;
        watchLast = now;
        Append("watch[" + (watchSeq++) + "] " + HStateLine());
    }

    // Compact live state of the H scene. Every field here is one of the steps the start button takes.
    static string HStateLine()
    {
        var sb = new System.Text.StringBuilder();
        try
        {
            var hm = UnityEngine.Object.FindObjectOfType<Manager.HSceneManager>();
            if (hm == null) return "mgr=null";
            sb.Append("mgr=1 F=" + (hm.Females != null ? hm.Females.Length : -1));
            sb.Append(" f0=" + (hm.Females != null && hm.Females.Length > 0 && hm.Females[0] != null));
            sb.Append(" map=" + hm.MapID);
            var hs = hm.Hscene;
            if (hs == null) { sb.Append(" hs=0"); return sb.ToString(); }
            sb.Append(" hs=1 anim=" + (hs.StartAnimInfo != null) + " aInfo=" + (hs._aInfo != null)
                + " nowStart=" + hs._nowStart + " mode=" + hs._mode + " modeCtrl=" + hs._modeCtrl
                + " ended=" + hs.IsEnded + " lstAnim=" + (hs._lstAnimInfo != null ? hs._lstAnimInfo.Length : -1));
            var cc = hs._chaChoice;
            sb.Append(" ccFem=" + (cc != null && cc._females != null ? cc._females.Length : -1));
            try
            {
                var f = hm.Females[0];
                sb.Append(" headId=" + f.fileFace.headId);
                var smr = f.face != null && f.face.rendFace != null ? AsSMR(f.face.rendFace) : null;
                var mesh = smr != null ? smr.sharedMesh : null;
                sb.Append(" face=" + (mesh != null ? mesh.name : "null") + " verts=" + (mesh != null ? mesh.vertexCount : -1));
            }
            catch (Exception e) { sb.Append(" faceErr=" + e.Message); }
            if (hs._chaFemales != null)
                for (int i = 0; i < hs._chaFemales.Length && i < 2; i++)
                {
                    var hu = hs._chaFemales[i];
                    sb.Append(" cf" + i + "=" + (hu == null ? "null" : VP(hu.transform.position)));
                }
            if (hs._chaFemalesTrans != null)
                for (int i = 0; i < hs._chaFemalesTrans.Length && i < 2; i++)
                {
                    var t = hs._chaFemalesTrans[i];
                    sb.Append(" ft" + i + "=" + (t == null ? "null" : t.name + VP(t.position)));
                }
            if (hs._chaMales != null && hs._chaMales.Length > 0 && hs._chaMales[0] != null)
                sb.Append(" cm0=" + VP(hs._chaMales[0].transform.position));
            if (hs._autoMotion != null) sb.Append(" autoM=" + hs._autoMotion.Mode + "/" + hs._autoMotion.ID);
        }
        catch (Exception e) { sb.Append(" stateErr=" + e.Message); }
        return sb.ToString();
    }

    // ---- reflection helpers that survive unknown interop types -------------------------
    static bool SkipMember(string n)
    {
        return n.StartsWith("Native", StringComparison.OrdinalIgnoreCase)
            || n.Equals("isWrapped", StringComparison.OrdinalIgnoreCase)
            || n.Equals("pooledPtr", StringComparison.OrdinalIgnoreCase)
            || n.Equals("m_CachedPtr", StringComparison.OrdinalIgnoreCase)
            || n.Equals("ObjectClass", StringComparison.OrdinalIgnoreCase)
            || n.Equals("Pointer", StringComparison.OrdinalIgnoreCase)
            || n.Equals("WasCollected", StringComparison.OrdinalIgnoreCase);
    }

    // Scalars inline, arrays as counts, objects by name: the part of a dump worth putting in the log.
    static void Scalars(System.Text.StringBuilder sb, object o, string label)
    {
        if (o == null) { sb.AppendLine(label + " = null"); return; }
        var t = o.GetType();
        sb.AppendLine("== " + label + " : " + t.FullName);
        for (var q = t; q != null && q != typeof(object); q = q.BaseType)
        {
            FieldInfo[] fs;
            try { fs = q.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly); }
            catch { continue; }
            foreach (var fi in fs)
            {
                if (SkipMember(fi.Name)) continue;
                object v = null;
                try { v = fi.GetValue(o); } catch (Exception e) { sb.AppendLine("   ." + fi.Name + " THREW " + e.Message); continue; }
                sb.AppendLine("   ." + fi.Name + " : " + fi.FieldType.Name + " = " + ShortVal(v));
            }
            PropertyInfo[] ps;
            try { ps = q.GetProperties(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly); }
            catch { continue; }
            foreach (var pi in ps)
            {
                if (SkipMember(pi.Name) || !pi.CanRead || pi.GetIndexParameters().Length > 0) continue;
                object v = null;
                try { v = pi.GetValue(o); } catch { continue; }
                if (v == null) continue;
                if (v is string || v.GetType().IsPrimitive || v.GetType().IsEnum)
                    sb.AppendLine("   P" + pi.Name + " = " + v);
                else if (v is Array)
                    sb.AppendLine("   P" + pi.Name + " : " + pi.PropertyType.Name + " len=" + ((Array)v).Length);
            }
        }
    }

    static void MethodsOf(System.Text.StringBuilder sb, Type t, string label)
    {
        if (t == null) { sb.AppendLine(label + " : null type"); return; }
        sb.AppendLine("-- methods of " + label + " : " + t.FullName);
        try
        {
            foreach (var m in t.GetMethods(BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly))
            {
                if (m.Name.StartsWith("get_") || m.Name.StartsWith("set_") || m.Name.StartsWith("add_") || m.Name.StartsWith("remove_")) continue;
                sb.AppendLine("   " + m.ReturnType.Name + " " + m.Name + Sig(m));
            }
        }
        catch (Exception e) { sb.AppendLine("   FAIL " + e.Message); }
    }

    // ---- harmony trace of the game's own H init path ----------------------------------
    static void TraceMethod(HarmonyLib.Harmony h, Type t, string name, string handler, bool allOverloads)
    {
        if (t == null) { Append("trace: no type for " + name); return; }
        MethodInfo mi = null;
        try { mi = typeof(HeadBridgePlugin).GetMethod(handler, BindingFlags.Static | BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic); }
        catch { mi = null; }
        if (mi == null) { Append("trace: no handler " + handler); return; }
        int n = 0;
        foreach (var m in t.GetMethods(BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic))
        {
            if (m.Name != name || m.IsGenericMethod) continue;
            var hm = new HarmonyLib.HarmonyMethod(mi);
            TryPatch(h, "TRACE " + t.Name + "." + name + Sig(m), m, null, hm, null);
            n++;
            if (!allOverloads) break;
        }
        if (n == 0) Append("trace: no method " + t.Name + "." + name);
    }

    static void TraceInstall()
    {
        if (tracesOn) return;
        tracesOn = true;
        var h = new HarmonyLib.Harmony("senkini.hc.headbridge.hflow");
        var hsT = FindType("H.HScene");
        var ccT = FindType("H.HSceneSpriteChaChoice");
        var spT = FindType("H.HSceneSprite");
        var smT = FindType("Manager.HSceneManager");
        var fhT = FindType("HC.Scene.FreeHScene");
        TraceMethod(h, smT, "LoadHScene", "TrgMgrLoad", false);
        TraceMethod(h, smT, "Initialize", "TrgMgrInit", false);
        TraceMethod(h, smT, "HClear", "TrgMgrClear", false);
        TraceMethod(h, hsT, "Start", "TrgHsStart", false);
        // HScene.Initialize is a per-frame lazy-init guard that runs in the FreeH scene too (where its
        // manager is null). Patching it spammed 38k log lines and then an NRE storm -> not traced.
        TraceMethod(h, hsT, "SetStartAnimationInfo", "TrgHsSetAnim", false);
        TraceMethod(h, hsT, "StartAnim", "TrgHsStartAnim", false);
        TraceMethod(h, hsT, "GetAutoAnimation", "TrgHsAutoAnim", false);
        TraceMethod(h, hsT, "ChangeModeCtrl", "TrgHsModeCtrl", false);
        TraceMethod(h, hsT, "SetPosition", "TrgHsSetPos", true);
        TraceMethod(h, hsT, "PositionShift", "TrgHsPosShift", false);
        TraceMethod(h, hsT, "CreateListAnimationFileName", "TrgHsCreateList", false);
        TraceMethod(h, ccT, "Init", "TrgCcInit", false);
        TraceMethod(h, ccT, "UpdateVisible", "TrgCcUpdVis", false);
        TraceMethod(h, ccT, "ChangeChaOptions", "TrgCcChange", false);
        TraceMethod(h, ccT, "SetMale", "TrgCcSetMale", false);
        TraceMethod(h, spT, "Initialize", "TrgSpInit", false);
        TraceMethod(h, spT, "Start", "TrgSpStart", false);
        TraceMethod(h, spT, "Setting", "TrgSpSetting", false);
        TraceMethod(h, spT, "Init", "TrgSpInitCo", false);
        TraceMethod(h, spT, "SetAnimationList", "TrgSpSetAnimList", false);
        TraceMethod(h, hsT, "ConfigEnd", "TrgHsConfigEnd", false);
        TraceMethod(h, hsT, "EndProc", "TrgHsEndProc", false);
        TraceMethod(h, hsT, "SetCameraLoad", "TrgHsCamLoad", false);
        if (fhT != null)
        {
            TraceMethod(h, fhT, "_Start_b__7_1", "TrgFh71", false);
            TraceMethod(h, fhT, "_Start_b__7_2", "TrgFh72", false);
            TraceMethod(h, fhT, "_Start_b__7_3", "TrgFh73", false);
        }
    }

    static void TrgMgrLoad() { Tr("HSceneManager.LoadHScene", false); }
    static void TrgMgrInit() { Tr("HSceneManager.Initialize", true); }
    static void TrgMgrClear() { Tr("HSceneManager.HClear", false); }
    static void TrgHsInit() { Tr("HScene.Initialize", true); }
    static void TrgHsStart() { Tr("HScene.Start (coroutine began)", true); }
    static void TrgHsSetAnim() { Tr("HScene.SetStartAnimationInfo", true); }
    static void TrgHsStartAnim() { Tr("HScene.StartAnim", true); }
    static void TrgHsAutoAnim() { Tr("HScene.GetAutoAnimation", true); }
    static void TrgHsModeCtrl() { Tr("HScene.ChangeModeCtrl", true); }
    static void TrgHsSetPos() { Tr("HScene.SetPosition", false); }
    static void TrgHsPosShift() { Tr("HScene.PositionShift", false); }
    static void TrgHsCreateList() { Tr("HScene.CreateListAnimationFileName", true); }
    static void TrgCcInit() { Tr("ChaChoice.Init", true); }
    static void TrgCcUpdVis() { Tr("ChaChoice.UpdateVisible", false); }
    static void TrgCcChange() { Tr("ChaChoice.ChangeChaOptions", false); }
    static void TrgCcSetMale() { Tr("ChaChoice.SetMale", false); }
    static void TrgSpInit() { Tr("HSceneSprite.Initialize", false); }
    static void TrgSpStart() { Tr("HSceneSprite.Start", true); }
    static void TrgFh71() { Tr("FreeHScene._Start_b__7_1", false); }
    static void TrgFh72() { Tr("FreeHScene._Start_b__7_2 (start button)", false); }
    static void TrgFh73() { Tr("FreeHScene._Start_b__7_3", false); }
    static void TrgSpSetting() { Tr("HSceneSprite.Setting", true); }
    static void TrgSpInitCo() { Tr("HSceneSprite.Init (IEnumerator)", true); }
    static void TrgSpSetAnimList() { Tr("HSceneSprite.SetAnimationList", true); }
    static void TrgHsConfigEnd() { Tr("HScene.ConfigEnd", false); }
    static void TrgHsEndProc() { Tr("HScene.EndProc", false); }
    static void TrgHsCamLoad() { Tr("HScene.SetCameraLoad", true); }

    // Some of these run every frame; one capped line each keeps the log usable (an uncapped postfix
    // that rebuilt a full state line 38k times stalled the whole load).
    static readonly Dictionary<string, int> traceHits = new Dictionary<string, int>();

    static void Tr(string key, bool withState)
    {
        int n;
        traceHits.TryGetValue(key, out n);
        traceHits[key] = n + 1;
        if (n == 12) { Append("TRACE " + key + " (further hits silenced)"); return; }
        if (n > 12) return;
        Append("TRACE " + key + (withState ? " :: " + HStateLine() : ""));
    }

    // ---- probe: the FreeH screen exactly as the game left it ---------------------------
    static void ProbeFreeH()
    {
        var sb = new System.Text.StringBuilder();
        try
        {
            var fh = UnityEngine.Object.FindObjectOfType<HC.Scene.FreeHScene>();
            if (fh == null) { Append("probe freeh: no FreeHScene"); return; }
            sb.AppendLine("FreeHScene go=" + fh.gameObject.name + " active=" + fh.gameObject.activeInHierarchy);
            var infos = fh._charaInfos;
            int n = infos != null ? infos.Length : -1;
            sb.AppendLine("_charaInfos len=" + n);
            for (int i = 0; i < n; i++)
            {
                var it = infos[i];
                if (it == null) { sb.AppendLine(" item[" + i + "] = null"); continue; }
                sb.AppendLine(" item[" + i + "] idx=" + it.Index + " sex=" + it.Sex + " futanari=" + it.IsFutanari
                    + " FilePath=" + ShortVal(it.FilePath) + " _filePath=" + ShortVal(it._filePath)
                    + " state=" + ShortVal(GetMemberVal(it, "CurrentState"))
                    + " go=" + it.gameObject.name + "/" + it.gameObject.activeInHierarchy);
                DumpObj(sb, it, " item[" + i + "]", 1, 12);
            }
            var suis = fh._charaSelectUI;
            int sn = suis != null ? suis.Length : -1;
            sb.AppendLine("_charaSelectUI len=" + sn);
            for (int i = 0; i < sn; i++)
            {
                var s = suis[i];
                if (s == null) { sb.AppendLine(" sui[" + i + "] = null"); continue; }
                sb.AppendLine(" sui[" + i + "] sex=" + s._sex + " go=" + s.gameObject.name + "/" + s.gameObject.activeInHierarchy
                    + " list=" + (s._charaList != null ? s._charaList.Count : -1)
                    + " male=" + (s._charaMaleList != null ? s._charaMaleList.Count : -1)
                    + " fem=" + (s._charaFemaleList != null ? s._charaFemaleList.Count : -1)
                    + " currentItem=" + (s._currentItem != null ? s._currentItem.Index : -99));
            }
            var ms = fh._mapSelectUI;
            Scalars(sb, ms, "_mapSelectUI");
            MethodsOf(sb, ms != null ? ms.GetType() : null, "_mapSelectUI");
            var sc = GetMemberVal(ms, "_scrollCtrl");
            Scalars(sb, sc, "_mapSelectUI._scrollCtrl");
            MethodsOf(sb, sc != null ? sc.GetType() : null, "_scrollCtrl");
            var sd = GetMemberVal(ms, "_scrollData");
            sb.AppendLine("_scrollData = " + ShortVal(sd));
            DumpObj(sb, sd, "_scrollData", 2, 6);
            Scalars(sb, GetMemberVal(ms, "_itemUIStart"), "_mapSelectUI._itemUIStart");
            ButtonInfo(sb, fh._btnStart, "_btnStart");
            ButtonInfo(sb, fh._btnTitle, "_btnTitle");
            var hm = UnityEngine.Object.FindObjectOfType<Manager.HSceneManager>();
            Scalars(sb, hm, "HSceneManager@freeh");
            MethodsOf(sb, hm != null ? hm.GetType() : null, "HSceneManager");
            if (hm != null)
            {
                sb.AppendLine(" PngFemales=" + (hm.PngFemales != null ? hm.PngFemales.Length : -1)
                    + " PngMales=" + ShortVal(GetMemberVal(hm, "PngMales"))
                    + " MapID=" + hm.MapID);
                var pf = hm.PngFemales;
                if (pf != null) for (int i = 0; i < pf.Length && i < 4; i++) sb.AppendLine("  PngFemales[" + i + "]=" + ShortVal(pf[i]));
            }
            File.WriteAllText(Path.Combine(OutDir, "probe_freeh.txt"), sb.ToString());
            Append("probe freeh -> probe_freeh.txt chars=" + sb.Length);
            Append("probe freeh slots: " + SlotLine());
            Append("probe hsm " + HsmBrief());
        }
        catch (Exception e) { Append("ProbeFreeH " + e.Message + Inn(e)); try { File.WriteAllText(Path.Combine(OutDir, "probe_freeh.txt"), sb.ToString() + "\nFAIL " + e); } catch { } }
    }

    static void ButtonInfo(System.Text.StringBuilder sb, UnityEngine.UI.Button b, string label)
    {
        if (b == null) { sb.AppendLine(label + " = null"); return; }
        sb.AppendLine(label + " go=" + b.gameObject.name + " active=" + b.gameObject.activeInHierarchy
            + " interactable=" + b.interactable);
        try
        {
            var oc = b.onClick;
            sb.AppendLine("  onClick : " + oc.GetType().FullName);
            DumpObj(sb, oc, "  onClick", 2, 10);
        }
        catch (Exception e) { sb.AppendLine("  onClick FAIL " + e.Message); }
    }

    static string SlotStateLine()
    {
        try
        {
            var fh = UnityEngine.Object.FindObjectOfType<HC.Scene.FreeHScene>();
            if (fh == null || fh._charaInfos == null) return "no freeh";
            var l = new List<string>();
            for (int i = 0; i < fh._charaInfos.Length; i++)
            {
                var it = fh._charaInfos[i];
                if (it == null) { l.Add(i + ":null"); continue; }
                l.Add(i + ":sex" + it.Sex + ":" + ShortVal(GetMemberVal(it, "CurrentState"))
                    + ":" + (it.FilePath != null && it.FilePath.Length > 0 ? Path.GetFileName(it.FilePath) : "-"));
            }
            return string.Join(" ", l.ToArray());
        }
        catch (Exception e) { return "slotstate err " + e.Message; }
    }

    static string SlotLine()
    {
        try
        {
            var fh = UnityEngine.Object.FindObjectOfType<HC.Scene.FreeHScene>();
            if (fh == null || fh._charaInfos == null) return "no freeh";
            var l = new List<string>();
            for (int i = 0; i < fh._charaInfos.Length; i++)
            {
                var it = fh._charaInfos[i];
                l.Add(i + ":sex" + (it != null ? it.Sex : -1) + ":" + (it != null && it.FilePath != null ? Path.GetFileName(it.FilePath) : "-"));
            }
            return string.Join(" ", l.ToArray());
        }
        catch (Exception e) { return "slot err " + e.Message; }
    }

    // ---- probe: why is the character not placed ---------------------------------------
    static void ProbeHScene()
    {
        var sb = new System.Text.StringBuilder();
        try
        {
            var hm = UnityEngine.Object.FindObjectOfType<Manager.HSceneManager>();
            if (hm == null) { Append("probe hscene: no HSceneManager"); return; }
            var hs = hm.Hscene;
            Append("probe hscene " + HStateLine());
            Append("probe hsm " + HsmBrief());
            var hs0 = hm.Hscene;
            if (hs0 == null) { Append("probe hscene: Hscene null"); return; }
            sb.AppendLine("HState " + HStateLine());
            Scalars(sb, hm, "HSceneManager@hscene");
            Scalars(sb, hs, "HScene");
            var pf = hm.PngFemales;
            sb.AppendLine("PngFemales=" + (pf != null ? pf.Length : -1));
            if (pf != null) for (int i = 0; i < pf.Length && i < 4; i++) sb.AppendLine(" [" + i + "]=" + ShortVal(pf[i]));
            sb.AppendLine("PngMales=" + ShortVal(GetMemberVal(hm, "PngMales")));
            if (hs._objMap != null)
                sb.AppendLine("_objMap=" + hs._objMap.name + " active=" + hs._objMap.activeInHierarchy
                    + " children=" + hs._objMap.transform.childCount + " pos=" + VP(hs._objMap.transform.position));
            int cnt = 0;
            try { cnt = UnityEngine.Object.FindObjectsOfType<Renderer>().Length; } catch { cnt = -1; }
            sb.AppendLine("scene renderers=" + cnt);
            ArrLine(sb, hs._chaFemalesTrans, "_chaFemalesTrans", 4);
            ArrLine(sb, hs._chaMalesTrans, "_chaMalesTrans", 4);
            if (hs._chaFemales != null)
                for (int i = 0; i < hs._chaFemales.Length && i < 2; i++)
                {
                    var hu = hs._chaFemales[i];
                    if (hu == null) { sb.AppendLine(" _chaFemales[" + i + "]=null"); continue; }
                    var tr = hu.transform;
                    sb.AppendLine(" _chaFemales[" + i + "] go=" + hu.gameObject.name + " active=" + hu.gameObject.activeInHierarchy
                        + " world=" + VP(tr.position) + " local=" + VP(tr.localPosition)
                        + " parent=" + (tr.parent != null ? tr.parent.name + VP(tr.parent.position) : "<none>")
                        + " root=" + (tr.root != null ? tr.root.name : "?")
                        + " renderers=" + SafeCount(hu));
                }
            var ai = hs.StartAnimInfo;
            AnimInfo(sb, ai, "StartAnimInfo");
            AnimInfo(sb, hs._aInfo, "_aInfo");
            var la = hs._lstAnimInfo;
            sb.AppendLine("_lstAnimInfo len=" + (la != null ? la.Length : -1));
            if (la != null)
                for (int i = 0; i < la.Length && i < 6; i++)
                {
                    var li = la[i];
                    if (li == null) { sb.AppendLine("  lst[" + i + "] = null"); continue; }
                    sb.AppendLine("  lst[" + i + "] count=" + li.Count);
                    if (li.Count > 0) AnimInfo(sb, li[0], "    lst[" + i + "][0]");
                }
            DumpObj(sb, hs._chaChoice, "_chaChoice", 2, 14);
            DumpObj(sb, hs._sprite, "_sprite", 1, 10);
            File.WriteAllText(Path.Combine(OutDir, "probe_hscene.txt"), sb.ToString());
            Append("probe hscene -> probe_hscene.txt chars=" + sb.Length);
        }
        catch (Exception e) { Append("ProbeHScene " + e.Message + Inn(e)); try { File.WriteAllText(Path.Combine(OutDir, "probe_hscene.txt"), sb.ToString() + "\nFAIL " + e); } catch { } }
    }

    static int SafeCount(Human hu)
    {
        try { return hu.gameObject.GetComponentsInChildren<Renderer>(true).Length; } catch { return -1; }
    }

    static void ArrLine(System.Text.StringBuilder sb, Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppReferenceArray<Transform> a, string label, int max)
    {
        sb.AppendLine(label + " len=" + (a != null ? a.Length : -1));
        if (a == null) return;
        for (int i = 0; i < a.Length && i < max; i++)
        {
            var t = a[i];
            sb.AppendLine("  [" + i + "]=" + (t == null ? "null" : t.name + " pos=" + VP(t.position) + " rot=" + VP(t.eulerAngles) + " parent=" + (t.parent != null ? t.parent.name : "-") + " kids=" + t.childCount));
        }
    }

    static void AnimInfo(System.Text.StringBuilder sb, H.HScene.AnimationListInfo info, string label)
    {
        if (info == null) { sb.AppendLine(label + " = null"); return; }
        try
        {
            sb.AppendLine(label + " ID=" + info.ID + " Name=" + ShortVal(info.NameAnimation)
                + " FileFemale=" + ShortVal(info.FileFemale) + " FileMale=" + ShortVal(info.FileMale)
                + " NPositons=" + (info.NPositons != null ? info.NPositons.Count : -1)
                + " LstOffset=" + (info.LstOffset != null ? info.LstOffset.Count : -1)
                + " NameCamera=" + ShortVal(info.NameCamera) + " NStatePtns=" + (info.NStatePtns != null ? info.NStatePtns.Count : -1)
                + " AdjustHeightFemale=" + info.AdjustHeightFemale);
        }
        catch (Exception e) { sb.AppendLine(label + " FAIL " + e.Message); }
    }

    // ---- after a bare LoadHScene: run the steps the button would have run --------------
    // HScene.Start() is a coroutine; if it bails early the character is instantiated but never
    // positioned (StartAnim / GetAutoAnimation) and the in-H dropdown stays unwired
    // (HSceneSprite.Setting is what hands the arrays to HSceneSpriteChaChoice).
    static void TryAnim(Cmd c)
    {
        var sb = new System.Text.StringBuilder();
        try
        {
            var hm = UnityEngine.Object.FindObjectOfType<Manager.HSceneManager>();
            var hs = hm != null ? hm.Hscene : null;
            if (hs == null) { Err("anim: no HScene"); return; }
            Append("anim pre :: " + HStateLine());
            var before = hs.StartAnimInfo;
            CallM(hs, "SetStartAnimationInfo");
            Append("anim1 SetStartAnimationInfo -> StartAnimInfo=" + (hs.StartAnimInfo != null)
                + " changed=" + !ReferenceEquals(before, hs.StartAnimInfo) + " :: " + HStateLine());
            var la = hs._lstAnimInfo;
            Append("anim _lstAnimInfo len=" + (la != null ? la.Length : -1)
                + (la != null && la.Length > 0 && la[0] != null ? " [0].count=" + la[0].Count : ""));
            if (hs.StartAnimInfo != null) AnimInfo(sb, hs.StartAnimInfo, "StartAnimInfo now");
            var au = CallM(hs, "GetAutoAnimation", 1);
            Append("anim2 GetAutoAnimation(true) -> " + ShortVal(au) + " :: " + HStateLine());
            if (hs.StartAnimInfo != null)
            {
                CallAuto(hs, hs.GetType(), "ChangeModeCtrl", new object[] { hs.StartAnimInfo });
                Append("anim3 ChangeModeCtrl :: " + HStateLine());
                var r = CallM(hs, "StartAnim", hs.StartAnimInfo);
                if (r != null) CallAuto(hs, hs.GetType(), "StartCoroutine", new object[] { r });
                Append("anim4 StartAnim -> " + (r == null ? "null" : r.GetType().Name) + " :: " + HStateLine());
            }
            var sp = hs._sprite;
            if (sp != null)
            {
                CallAuto(sp, sp.GetType(), "Setting", new object[] { hs._chaFemales, hs._chaMales });
                var cc = hs._chaChoice;
                Append("anim5 sprite.Setting -> ccFem="
                    + (cc != null && cc._females != null ? cc._females.Length : -1) + " :: " + HStateLine());
                var ir = CallM(sp, "Init");
                if (ir != null) CallAuto(sp, sp.GetType(), "StartCoroutine", new object[] { ir });
                Append("anim6 sprite.Init -> " + (ir == null ? "null" : ir.GetType().Name) + " :: " + HStateLine());
            }
            else Append("anim5 no _sprite");
            var sv = CallM(hs, "SetStartVoice");
            Append("anim7 SetStartVoice -> " + ShortVal(sv) + " :: " + HStateLine());
            File.AppendAllText(Path.Combine(OutDir, "probe_hscene.txt"), (sb.Length > 0 ? sb.ToString() + "\n" : "") + "-- after anim --\n" + HStateLine() + "\n");
            if (c.hwatch > 0) WatchOn(c.hwatch);
        }
        catch (Exception e) { Append("TryAnim " + e.Message + Inn(e)); }
    }

    static bool DoProbe(Cmd c)
    {
        string m = (c.hprobe ?? "").Trim().ToLowerInvariant();
        try
        {
            switch (m)
            {
                case "freeh": TraceInstall(); ProbeFreeH(); return true;
                case "hscene": ProbeHScene(); return true;
                case "anim": TryAnim(c); return true;
                case "auto":
                    // one command that fits either outcome: fix the running H scene, or start the bare
                    // LoadHScene route when no H scene is running yet
                    if (ctxH || InHScene()) { TryAnim(c); return true; }
                    return DoHStart(c);
                case "watch": WatchOn(c.hwatch > 0 ? c.hwatch : 30f); Append("watch state :: " + HStateLine()); return true;
                case "types": WriteTypeDump(string.IsNullOrEmpty(c.hprobe2) ? "HSceneManager,MapSelectUI,GameCharaFileInfo,FreeHScene" : c.hprobe2); return true;
                case "end":
                {
                    var hmE = UnityEngine.Object.FindObjectOfType<Manager.HSceneManager>();
                    if (hmE == null) { Err("end: no HSceneManager"); return true; }
                    CallM(hmE, "EndHScene");
                    Append("end EndHScene -> " + HStateLine());
                    return RequestScene("freeh");
                }
                case "maps":
                {
                    var fhM = UnityEngine.Object.FindObjectOfType<HC.Scene.FreeHScene>();
                    if (fhM == null) { Append("maps skip: not in the FreeH scene"); return true; }
                    var msM = fhM._mapSelectUI;
                    if (msM == null) { Err("maps: no _mapSelectUI"); return true; }
                    CallAuto(msM, msM.GetType(), "InitList", new object[] { null, false });
                    Append("maps InitList(null,false) -> scrollData=" + ShortVal(GetMemberVal(msM, "_scrollData"))
                        + " isMapLoadEnd=" + ShortVal(GetMemberVal(msM, "_isMapLoadEnd"))
                        + " ready=" + ShortVal(GetMemberVal(msM, "Ready")));
                    return true;
                }
                case "state": Append("state :: " + HStateLine()); return true;
                default: Err("hprobe unknown '" + m + "'"); return true;
            }
        }
        catch (Exception e) { Err("hprobe " + m + " " + e.Message + Inn(e)); return true; }
    }

    // The card/flag fields the FreeH start button fills on the manager. Read-only summary for the log.
    static string HsmBrief()
    {
        try
        {
            var hm = UnityEngine.Object.FindObjectOfType<Manager.HSceneManager>();
            if (hm == null) return "mgr=null";
            return "Player=" + (hm.Player != null) + " PngMale=" + ShortVal(hm.PngMale)
                + " PngMale2=" + ShortVal(hm.PngMaleSecond) + " HMainKind=" + hm.HMainKind
                + " Height=" + hm.Height + " IsForce=" + hm.IsForce + " UrineType=" + hm.UrineType
                + " MaleFinish=" + hm.MaleFinish + " FemaleFinish=" + hm.FemaleFinish
                + " IsCtrl=" + hm.IsCtrl + " EndStatus=" + hm.EndStatus
                + " SecondConcierge=" + ShortVal(GetMemberVal(hm, "SecondConcierge"))
                + " _isH=" + ShortVal(GetMemberVal(hm, "_isH"))
                + " tables=" + (GetMemberVal(hm, "HResourceTables") != null)
                + " Personality=" + ShortVal(GetMemberVal(hm, "Personality"))
                + " _femaleState=" + ShortVal(GetMemberVal(hm, "_femaleState"));
        }
        catch (Exception e) { return "hsm err " + e.Message; }
    }

    // The H scene always needs a male partner: with PngMale empty HScene.Start() waits forever on
    // the male load, so no start animation runs and the characters stay parked at the origin.
    static string FirstMaleCard()
    {
        try
        {
            string d = MaleDir();
            if (!Directory.Exists(d)) return null;
            foreach (var f in Directory.GetFiles(d, "*.png")) return f;
        }
        catch (Exception e) { Append("FirstMaleCard " + e.Message); }
        return null;
    }

    static bool SetMemberVal(object o, string name, object v)
    {
        if (o == null) return false;
        var t = o.GetType();
        var p = t.GetProperty(name, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        if (p != null && p.CanWrite)
        {
            try
            {
                if (v is string && p.PropertyType == typeof(Il2CppSystem.String)) v = (Il2CppSystem.String)(string)v;
                p.SetValue(o, v, null);
                return true;
            }
            catch (Exception e) { Append("SetMemberVal P" + name + " " + e.Message); return false; }
        }
        var fi = t.GetField(name, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        if (fi != null)
        {
            try { fi.SetValue(o, v); return true; } catch (Exception e) { Append("SetMemberVal F" + name + " " + e.Message); return false; }
        }
        Append("SetMemberVal: no writable member " + name);
        return false;
    }

    static string FemaleDir()
    {
        try
        {
            var t = FindType("ChaFileDefine");
            var p = t?.GetProperty("CharaFileFemaleDir", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
            string d = p?.GetValue(null) as string;
            if (!string.IsNullOrEmpty(d))
            {
                if (Path.IsPathRooted(d)) return d;
                string root = Directory.GetParent(Application.dataPath).FullName;
                return Path.Combine(root, "UserData", d);   // CharaFileFemaleDir is relative to UserData
            }
        }
        catch (Exception e) { Append("FemaleDir " + e.Message); }
        return Path.Combine(Directory.GetParent(Application.dataPath).FullName, "UserData", "chara", "female");
    }

    static string ResolveCardPath(string name)
    {
        if (string.IsNullOrEmpty(name)) return name;
        if (Path.IsPathRooted(name)) return name;
        if (!name.ToLowerInvariant().EndsWith(".png")) name += ".png";
        return Path.Combine(FemaleDir(), name);
    }

    static string MaleDir()
    {
        try
        {
            string f = (FemaleDir() ?? "").TrimEnd('\\', '/');
            string d = Path.GetDirectoryName(f);
            if (string.IsNullOrEmpty(d)) d = f;
            return Path.Combine(d, "male");
        }
        catch { return FemaleDir(); }
    }

    static string ResolveMalePath(string name)
    {
        if (string.IsNullOrEmpty(name)) return name;
        if (Path.IsPathRooted(name)) return name;
        if (!name.ToLowerInvariant().EndsWith(".png")) name += ".png";
        return Path.Combine(MaleDir(), name);
    }

    static void ApplyCardOps(HumanCustom hc, Cmd c)
    {
        if (c.cardNew == 0 && c.cardLoad == null && c.cardEdit == null) return;
        try
        {
            var hu = hc.Human;
            var data = hu.data;
            if (data == null) { Err("cardOps: Human.data null"); return; }
            byte sex = 1;   // HC: 0=male 1=female; a null Nullable<byte> marshals to NRE, so always pass a value
            try { sex = (byte)data.Parameter.sex; } catch { }
            if (c.cardNew == 1)
            {
                try { CallAuto(hc, hc.GetType(), "RestoreHumanData", new object[] { true }); Append("cardNew: RestoreHumanData(true)"); }
                catch (Exception e)
                {
                    Append("cardNew RestoreHumanData fail " + e.Message + " -> LoadFromPreset");
                    try { CallAuto(data, data.GetType(), "LoadFromPreset", new object[] { (byte)0, 511, 0 }); }
                    catch (Exception e2) { Err("cardNew " + e2.Message + Inn(e2)); }
                }
                curHead = null;
                try { CallAuto(hc, hc.GetType(), "LoadChara", new object[0]); extraSettle = 5f; Append("cardNew: LoadChara fired"); }
                catch (Exception e) { Err("cardNew LoadChara " + e.Message); }
            }
            if (c.cardLoad != null)
            {
                string path = ResolveCardPath(c.cardLoad);
                if (!File.Exists(path)) Err("cardLoad missing " + path);
                else
                {
                    // v72: mask 511 leaves the hair slots at the previous character's ids (observed: live
                    // parts 11/3 while the card carried 845040/845041, and HumanHair.ChangeHair never ran),
                    // so load every category and re-apply the hair explicitly below.
                    object r = null;
                    cardHairWant = 1;
                    cardHairId = new int[4]; cardHairBundle = new int[4];
                    cardCoordWant = 1; cardCoordRef = null;
                    cardClothId = new int[8]; cardClothSub = new int[8, 3]; cardClothWant = 1;
                    try { HairBytesInstall("1"); } catch (Exception e0) { Append("cardLoad hairbytes " + e0.Message); }
                    try { r = CallAuto(data, data.GetType(), "LoadCharaFile", new object[] { path, sex, -1 }); }
                    catch (Exception em) { Append("cardLoad mask -1 rejected (" + em.Message + ") -> retry 511");
                        try { r = CallAuto(data, data.GetType(), "LoadCharaFile", new object[] { path, sex, 511 }); }
                        catch (Exception em2) { Err("cardLoad " + em2.Message); } }
                    Append("cardLoad " + path + " -> " + Tup(r));
                    curHead = null;
                    try { CallAuto(hc, hc.GetType(), "LoadChara", new object[0]); extraSettle = 5f; Append("cardLoad: LoadChara fired"); }
                    catch (Exception e) { Err("cardLoad LoadChara " + e.Message); }
                            ApplyHairAfterLoad(hc, "cardLoad");
                }
            }
            if (c.cardEdit != null) ApplyCardEdit(hc, data, c.cardEdit);
        }
        catch (Exception e) { Err("cardOps " + e.Message + Inn(e)); Append("cardOps stack " + e); }
    }

    // v72: after a card load the coordinate carries the card's hair bundleIds but the human never rebuilt
    // its hair (no HumanHair.ChangeHair call in the whole load). Force the four hair parts explicitly.
    static void ApplyHairAfterLoad(HumanCustom hc, string tag)
    {
        try
        {
            var hu = LiveHuman(hc, "hairApply/" + tag);
            if (hu == null) { Append("hairApply no Human src=" + tag); return; }
            var hair = MemberObj(hu, "hair", "Hair");
            if (hair == null) { Append("hairApply no hair field src=" + tag); return; }
            try { HairAudit((HumanHair)hair, "pre/" + tag); } catch { }
            Append("hairApply start type=" + hair.GetType().Name + " parts=" + HairPartsLine());
            object liveCoord = null;
            try { var cl = hu.cloth; if (cl != null) liveCoord = MemberObj(cl, "nowCoordinate"); } catch { }
            int copied = 0;
            if (cardHairWant == 0 && cardHairId[0] != 0 && liveCoord != null)
                copied = WriteLiveHair(liveCoord);
            int nData = CopyHairFromData(hu, liveCoord);
            try
            {
                for (int i = 0; i < 4; i++)
                {
                    int hid = cardHairId[i] != 0 ? cardHairId[i] : 0;
                    if (hid == 0)
                    {
                        try { hid = ((HumanHair)hair).Hairs[i].infoHair != null ? 0 : 0; } catch { }
                    }
                    if (hid != 0) RegisterHairRow(i, hid);
                }
            }
            catch (Exception e) { Append("hairApply register " + e.Message); }
            Append("hairApply copied=" + copied + " fromData=" + nData + " live=" + HairPartsOf(liveCoord, false));
            foreach (var m in new string[] { "ChangeHairFront", "ChangeHairBack", "ChangeHairSide", "ChangeHairOption" })
            {
                try { CallAuto(hair, hair.GetType(), m, new object[] { true }); Append("hairApply " + m + " ok"); }
                catch (Exception e1) { Append("hairApply " + m + " fail " + e1.Message); }
            }
            Append("hairApply done parts=" + HairPartsLine());
            try { HairAudit((HumanHair)hair, "post/" + tag); } catch { }
        }
        catch (Exception e) { Append("hairApply " + e.Message + Inn(e)); }
    }

    // v75: write the card's hair ids/bundles (captured by PostLoadBytes at parse time) into the live
    // coordinate. Without this the live parts keep the previous character's values forever, which is why
    // ChangeHair had nothing to apply.
    static int WriteLiveHair(object liveCoord)
    {
        try
        {
            var dp = PartList(MemberObj(liveCoord, "Hair", "hair"));
            if (dp == null) { Append("hairWrite live parts=null"); return 0; }
            const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            int n = 0;
            for (int i = 0; i < dp.Count && i < 4; i++)
            {
                if (dp[i] == null) continue;
                n += SetMember(dp[i], "id", cardHairId[i], FI);
                n += SetMember(dp[i], "bundleId", cardHairBundle[i], FI);
            }
            return n;
        }
        catch (Exception e) { Append("hairWrite " + e.Message); return -1; }
    }

    static int SetMember(object o, string nm, int val, BindingFlags FI)
    {
        try
        {
            var pi = o.GetType().GetProperty(nm, FI);
            if (pi != null && pi.CanWrite) { pi.SetValue(o, Convert.ChangeType(val, pi.PropertyType, CultureInfo.InvariantCulture), null); return 1; }
            var fi = o.GetType().GetField(nm, FI);
            if (fi != null) { fi.SetValue(o, Convert.ChangeType(val, fi.FieldType, CultureInfo.InvariantCulture)); return 1; }
        }
        catch (Exception e) { Append("hairWrite " + nm + "=" + val + " " + e.Message); }
        return 0;
    }

    // v74: the loaded file data (Human.data.coordinate) does carry the card's hair bundleIds; the live
    // coordinate keeps the previous ids. Copy the four parts over, then ChangeHair can actually apply them.
    static int CopyHairFromData(Human hu, object liveCoord)
    {
        try
        {
            if (hu == null || liveCoord == null) return 0;
            object data = MemberObj(hu, "data", "Data");
            object srcCoord = MemberObj(data, "coordinate", "Coordinate");
            if (srcCoord == null) { Append("hairCopy no data.coordinate"); return 0; }
            var sp = PartList(MemberObj(srcCoord, "Hair", "hair"));
            var dp = PartList(MemberObj(liveCoord, "Hair", "hair"));
            if (sp == null || dp == null) { Append("hairCopy parts? src=" + (sp == null ? "null" : "ok") + " dst=" + (dp == null ? "null" : "ok")); return 0; }
            const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            int n = 0;
            for (int i = 0; i < sp.Count && i < dp.Count; i++)
            {
                if (sp[i] == null || dp[i] == null) continue;
                foreach (var nm in new string[] { "id", "bundleId" })
                {
                    object sv = MemberObj(sp[i], nm);
                    if (sv == null) continue;
                    var pi = dp[i].GetType().GetProperty(nm, FI);
                    try
                    {
                        if (pi != null && pi.CanWrite) { pi.SetValue(dp[i], Convert.ChangeType(sv, pi.PropertyType, CultureInfo.InvariantCulture), null); n++; continue; }
                        var fi = dp[i].GetType().GetField(nm, FI);
                        if (fi != null) { fi.SetValue(dp[i], Convert.ChangeType(sv, fi.FieldType, CultureInfo.InvariantCulture)); n++; }
                    }
                    catch (Exception e) { Append("hairCopy set " + i + "." + nm + " " + e.Message); }
                }
            }
            return n;
        }
        catch (Exception e) { Append("hairCopy " + e.Message); return -1; }
    }

    // v76: v73/v74/v75 all needed the byte-level LoadBytes hook to learn the card's hair ids, which only
    // exists when the diagnostic "hairbytes" key armed it. The game has a real entry point for the whole
    // coordinate - Character.HumanCoordinate.AssignCoordinate(CoordinateType[, HumanDataCoordinate]) plus
    // ChangeCoordinateTypeAndReload(CoordinateType, Boolean) - and the CoordinateType values are read from
    // the parameter type at run time instead of being guessed. Applying every value copies and rebuilds all
    // of the categories (clothes 8 slots, hair 4, accessory), which is exactly what a card load should do.
    static Human LiveHuman(HumanCustom hc, string tag)
    {
        Human hu = null;
        try { hu = hc == null ? null : hc.Human; } catch { }
        try
        {
            var list = new List<Human>();
            if (hu != null) list.Add(hu);
            foreach (var hc2 in UnityEngine.Object.FindObjectsOfType<HumanCustom>())
            {
                try { var h2 = hc2 == null ? null : hc2.Human; if (h2 != null && !list.Contains(h2)) list.Add(h2); }
                catch { }
            }
            // v76e: _disposed_k__BackingField=True on the HumanCustom.Human after a card rebuild means the
            // game replaced the character and this Human's cloth/hair objects are empty leftovers. The live
            // Human is the one a HumanComponent in the hierarchy points at, so scan those too and prefer a
            // non-disposed instance.
            try
            {
                foreach (var mb in (hc != null ? hc.GetComponentsInChildren<MonoBehaviour>(true) : new MonoBehaviour[0]))
                {
                    if (mb == null) continue;
                    string tn = mb.GetType().Name;
                    if (tn != "HumanComponent") continue;
                    var hx = MemberObj(mb, "human", "Human") as Human;
                    if (hx != null && !list.Contains(hx)) { list.Add(hx); Append("liveHuman via " + tn + " disposed=" + IsDisposed(hx)); }
                }
            }
            catch (Exception e) { Append("liveHuman comp scan " + e.Message); }
            Human best = null; long bestN = 0;
            foreach (var cand in list)
            {
                int n = 0;
                try { n = cand.gameObject.GetComponentsInChildren<Transform>(true).Length; } catch { n = 0; }
                long score = (IsDisposed(cand) ? 0L : 1000000L) + n;
                Append("liveHuman cand transforms=" + n + " disposed=" + IsDisposed(cand));
                if (score > bestN) { bestN = score; best = cand; }
            }
            if (best != null) hu = best;
        }
        catch (Exception e) { Append("liveHuman scan " + e.Message); }
        Append("liveHuman src=" + tag + " transforms=" + (hu == null ? -1 : SafeTransforms(hu)));
        return hu;
    }

    static int SafeTransforms(Human hu)
    {
        try { return hu.gameObject.GetComponentsInChildren<Transform>(true).Length; } catch { return -1; }
    }

    static bool IsDisposed(object human)
    {
        try { var v = MemberObj(human, "_disposed_k__BackingField", "disposed"); if (v is bool) return (bool)v; } catch { }
        return false;
    }

    // one line per HumanCustom instance that the scene still returns, with its readability
    static void HumanAudit(HumanCustom hc, string tag)
    {
        var sb = new List<string>();
        try { sb.Add("hc=" + (hc == null ? "null" : hc.name + "#" + hc.gameObject.GetInstanceID())); }
        catch (Exception e) { sb.Add("hc=err:" + e.Message); }
        try
        {
            var all = UnityEngine.Object.FindObjectsOfType<HumanCustom>();
            sb.Add("all=" + all.Length);
            foreach (var h in all)
            {
                string s;
                try
                {
                    var hu = h.Human;
                    s = "[" + h.name + "#" + h.gameObject.GetInstanceID() + " human=" + (hu != null)
                        + " tf=" + (hu != null ? SafeTransforms(hu) : -2) + "]";
                }
                catch (Exception e) { s = "[err:" + e.Message + "]"; }
                sb.Add(s);
            }
        }
        catch (Exception e) { sb.Add("find err " + e.Message); }
        Append("humanAudit " + tag + " " + string.Join(" ", sb.ToArray()));
    }

    // "id=..,bundleId=..,subId01=.." for one slot record (id/bundleId names differ per struct)
    static string IdsOf(object o)
    {
        if (o == null) return "-";
        const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        var sb = new List<string>();
        foreach (var nm in new string[] { "id", "bundleId", "subId01", "subId02", "subId03" })
        {
            object v = null;
            try { var pi = o.GetType().GetProperty(nm, FI); if (pi != null) v = pi.GetValue(o, null); } catch { }
            if (v == null) { try { var fi = o.GetType().GetField(nm, FI); if (fi != null) v = fi.GetValue(o); } catch { } }
            if (v != null) sb.Add(nm + "=" + v);
        }
        return sb.Count == 0 ? "-" : string.Join(",", sb.ToArray());
    }

    static object[] Elements(object arr)
    {
        var list = new List<object>();
        if (arr == null) return list.ToArray();
        try
        {
            var en = arr as System.Collections.IEnumerable;
            if (en == null || arr is string) return list.ToArray();
            foreach (var e in en) { list.Add(e); if (list.Count >= 16) break; }
        }
        catch { }
        return list.ToArray();
    }

    // one line per coordinate object: Clothes(8 slots) | Hair(4) | Accessory(12), each slot's ids
    static object SlotArray(object sub)
    {
        const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        object best = null;
        try
        {
            foreach (var f in sub.GetType().GetFields(FI))
            {
                if (f.FieldType.IsPrimitive || f.FieldType == typeof(string)) continue;
                var v = f.GetValue(sub);
                if (v == null || v is string || !(v is System.Collections.IEnumerable)) continue;
                if (f.FieldType.IsArray && f.FieldType.GetElementType() != null
                    && f.FieldType.GetElementType().Name.IndexOf("HumanData", StringComparison.OrdinalIgnoreCase) >= 0) return v;
                if (best == null) best = v;
            }
            foreach (var p in sub.GetType().GetProperties(FI))
            {
                if (!p.CanRead) continue;
                if (p.PropertyType.IsPrimitive || p.PropertyType == typeof(string)) continue;
                var v = p.GetValue(sub, null);
                if (v == null || v is string || !(v is System.Collections.IEnumerable)) continue;
                if (p.PropertyType.IsArray && p.PropertyType.GetElementType() != null
                    && p.PropertyType.GetElementType().Name.IndexOf("HumanData", StringComparison.OrdinalIgnoreCase) >= 0) return v;
                if (best == null) best = v;
            }
        }
        catch { }
        return best;
    }

    static void CoordSlotLine(string tag, object coord)
    {
        if (coord == null) { Append(tag + " coord=null"); return; }
        const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        var parts = new List<string>();
        foreach (var nm in new string[] { "Clothes", "Hair", "Accessory" })
        {
            object sub = null;
            try { var pi = coord.GetType().GetProperty(nm, FI); if (pi != null) sub = pi.GetValue(coord, null); } catch { }
            if (sub == null) { try { var fi = coord.GetType().GetField(nm, FI); if (fi != null) sub = fi.GetValue(coord); } catch { } }
            if (sub == null) { parts.Add(nm + "=null"); continue; }
            var el = Elements(SlotArray(sub));
            var sb = new List<string>();
            for (int i = 0; i < el.Length; i++) sb.Add(i + ":" + IdsOf(el[i]));
            parts.Add(nm + "(" + el.Length + ")=[" + string.Join(" ", sb.ToArray()) + "]");
        }
        Append(tag + " type=" + coord.GetType().Name + " " + string.Join(" | ", parts.ToArray()));
    }

        // v76c: the coordinate reload entry throws on the live HumanCoordinate in the maker, so the eight
    // clothing slots go through the same per-slot changers the "cloth" key already uses, driven by the
    // ids the game itself parsed out of the card (kept by the LoadBytes postfix).
        // v76d: the hair rows of the mod live in their own characustom list bundles (000_<id>_*), exactly like
    // the clothing rows. Without registering them in HumanManager.chaListCtrl, ChangeHairFront/... returns
    // without instantiating anything (infoHair stays null, objHair stays null) - the "no hair renderer"
    // symptom. Category ids come from ChaListDefine.CategoryNo: bo_hair_f=102, bo_hair_b=101, bo_hair_s=103,
    // bo_hair_o=104.
    static readonly int[] HairCats = new int[] { 102, 101, 103, 104 };
    static readonly string[] HairCatNames = new string[] { "bo_hair_f", "bo_hair_b", "bo_hair_s", "bo_hair_o" };
    static readonly Dictionary<string, AssetBundle> hairAbCache = new Dictionary<string, AssetBundle>();

    static bool RegisterHairRow(int kind, int id)
    {
        try
        {
            if (kind < 0 || kind > 3 || id <= 0) return false;
            string dir = Path.Combine(Paths.GameRootPath, @"abdata\list\characustom");
            string[] files = Directory.GetFiles(dir, "000_" + id + "_*.unity3d");
            if (files.Length == 0) { Append("hairrow: no list bundle for id " + id); return false; }
            AssetBundle ab;
            if (!hairAbCache.TryGetValue(files[0], out ab) || ab == null)
            {
                ab = AssetBundle.LoadFromFile(files[0]);
                if (ab == null) { Append("hairrow: AB null " + files[0]); return false; }
                hairAbCache[files[0]] = ab;
            }
            var cat = (ChaListDefine.CategoryNo)HairCats[kind];
            string want = HairCatNames[kind] + "[" + (id / 1000) + "_" + (id % 1000).ToString("000") + "]";
            var names = new List<string>();
            names.Add(want);
            try { foreach (var an in ab.GetAllAssetNames()) { string bn = an.Substring(an.LastIndexOf('/') + 1); if (!names.Contains(bn)) names.Add(bn); } } catch { }
            foreach (var an in names)
            {
                TextAsset ta = null;
                try { var ob = ab.LoadAsset(an, Il2CppInterop.Runtime.Il2CppType.Of<TextAsset>()); if (ob != null) ta = ob.Cast<TextAsset>(); } catch { }
                if (ta == null) continue;
                var cc = HumanManager.chaListCtrl;
                bool ok = cc.LoadListInfo(cc._table[cat], ta);
                Append("hairrow: id=" + id + " asset='" + an + "' cat=" + cat + " ok=" + ok);
                if (ok) return true;
            }
            Append("hairrow: id=" + id + " not registered (tried " + string.Join(",", names.ToArray()) + ")");
            return false;
        }
        catch (Exception e) { Append("hairrow: " + e.Message); return false; }
    }

    static string HairLinePlaceholder()
    {
        return "";
    }

    // v76d: which of the four hair parts actually got an object + renderers (the coordinate can say
    // 845040 while nothing was instantiated, which is exactly the "hair renderer missing" symptom)
    static void HairAudit(HumanHair hair, string tag)
    {
        if (hair == null) { Append("hairAudit " + tag + " hair=null"); return; }
        var sb = new List<string>();
        try
        {
            var arr = hair.Hairs;
            for (int i = 0; i < arr.Length; i++)
            {
                string s;
                try
                {
                    var h = arr[i];
                    if (h == null) { s = i + ":null"; }
                    else
                    {
                        string nm = "?";
                        try { nm = h.infoHair == null ? "noinfo" : h.infoHair.Name; } catch { nm = "info?err"; }
                        int rn = -1;
                        try { rn = h.renderers == null ? -1 : h.renderers.Length; } catch { }
                        s = i + ":" + nm + " obj=" + (h.objHair != null) + " rend=" + rn;
                    }
                }
                catch (Exception e) { s = i + ":err " + e.Message; }
                sb.Add(s);
            }
        }
        catch (Exception e) { sb.Add("Hairs unreadable " + e.Message); }
        Append("hairAudit " + tag + " " + string.Join(" | ", sb.ToArray()));
    }

    // v76e: managed reflection dump - the member names here are the ground truth for the retarget code
    // (infoClothes was a guess and is probably wrong, which would explain a null read on a live object).
    static string FieldsOf(object o, string tag, int max)
    {
        const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        if (o == null) return tag + "=null";
        var sb = new List<string>();
        var t = o.GetType();
        try
        {
            foreach (var p in t.GetProperties(FI))
            {
                if (p.GetIndexParameters().Length > 0) { sb.Add(p.Name + "[idx]"); continue; }
                string s;
                try
                {
                    var v = p.GetValue(o, null);
                    s = p.Name + "=" + (v == null ? "null" : (v.GetType().IsPrimitive || v is string
                        ? (v is string && ((string)v).Length > 24 ? ((string)v).Substring(0, 24) : v.ToString())
                        : v.GetType().Name));
                }
                catch { s = p.Name + "=ERR"; }
                sb.Add(s);
                if (sb.Count >= max) break;
            }
        }
        catch (Exception e) { sb.Add("props " + e.Message); }
        return tag + "(" + t.Name + " n=" + sb.Count + ") " + string.Join(" ", sb.ToArray());
    }

    static object FirstOf(object arr)
    {
        try { var en = arr as System.Collections.IEnumerable; if (en == null) return null; foreach (var v in en) return v; } catch { }
        return null;
    }

    static void DumpLiveFields(HumanCustom hc)
    {
        try
        {
            int ncomp = 0; string nm0 = "-";
            foreach (var mb in hc.GetComponentsInChildren<MonoBehaviour>(true))
            {
                if (mb == null || mb.GetType().Name != "HumanComponent") continue;
                ncomp++;
                if (ncomp == 1)
                {
                    nm0 = mb.name;
                    Append("F " + FieldsOf(mb, "humancomponent", 30));
                    var hl = MemberObj(mb, "human", "Human");
                    Append("F " + FieldsOf(hl, "componentHuman", 50));
                    var hcl = MemberObj(hl, "cloth", "Cloth");
                    Append("F " + FieldsOf(FirstOf(MemberObj(hcl, "Clothess", "clothes")), "CHcloth0", 30));
                    var hhr = MemberObj(hl, "hair", "Hair");
                    Append("F " + FieldsOf(FirstOf(MemberObj(hhr, "Hairs", "hairs")), "CHhair0", 30));
                }
            }
            Append("liveHuman comps HumanComponent=" + ncomp + " first=" + nm0);
        }
        catch (Exception e) { Append("fields comp " + e.Message); }
        var hu = LiveHuman(hc, "fields");
        if (hu == null) { Append("fields no human"); return; }
        try { Append("F " + FieldsOf(hu, "human", 40)); } catch (Exception e) { Append("FieldsOf human " + e.Message); }
        var cl = MemberObj(hu, "cloth", "Cloth");
        try { Append("F " + FieldsOf(cl, "cloth", 24)); } catch { }
        var c0 = FirstOf(MemberObj(cl, "Clothess", "clothes", "Clothes"));
        try { Append("F " + FieldsOf(c0, "cloth0", 30)); } catch { }
        var hr = MemberObj(hu, "hair", "Hair");
        try { Append("F " + FieldsOf(hr, "hair", 24)); } catch { }
        var h0 = FirstOf(MemberObj(hr, "Hairs", "hairs"));
        try { Append("F " + FieldsOf(h0, "hair0", 30)); } catch { }
    }

    // v76f (route B): the customizer does not apply a card by writing HumanCoordinate - HumanCustom has its own
    // receiver entry (SetReceiver(HumanData, Boolean deleteAll) / SetReceiver(Boolean, Boolean)) plus the
    // graphic/clothes-state refreshers the UI calls after it. Reflect those instead of guessing the cloth API.
    static string InnerMsg(Exception e)
    {
        var x = e;
        int guard = 0;
        while (x.InnerException != null && guard++ < 4) x = x.InnerException;
        return x.GetType().Name + ": " + (x.Message ?? "").Replace("\r", " ").Replace("\n", " ");
    }

    static void ApplyCardViaReceiver(HumanCustom hc)
    {
        const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        object hd = null;
        try { hd = MemberObj(hc, "HumanData", "_HumanData_k__BackingField"); } catch { }
        Append("recv humanData=" + (hd == null ? "null" : hd.GetType().Name));
        var t = hc.GetType();
        foreach (var m in t.GetMethods(FI))
        {
            if (m.Name != "SetReceiver") continue;
            var ps = m.GetParameters();
            if (ps.Length != 2) continue;
            if (ps[0].ParameterType.Name != "HumanData" || hd == null) continue;
            try { m.Invoke(hc, new object[] { hd, (object)false }); Append("recv SetReceiver(HumanData,false) ok"); }
            catch (Exception e) { Append("recv SetReceiver " + InnerMsg(e)); }
            break;
        }
        foreach (var nm in new string[] { "UpdateClothesState", "UpdateAccessoryState", "UpdateCharaGraphicUI", "UpdateUI" })
        {
            foreach (var m in t.GetMethods(FI))
            {
                if (m.Name != nm || m.GetParameters().Length != 0) continue;
                try { m.Invoke(hc, null); Append("recv " + nm + "() ok"); }
                catch (Exception e) { Append("recv " + nm + " " + InnerMsg(e)); }
                break;
            }
        }
        try
        {
            var lm = t.GetMethod("LoadChara", FI);
            if (lm != null) { var r = lm.Invoke(hc, null); Append("recv LoadChara invoked ret=" + (r == null ? "null" : r.GetType().Name)); }
            else Append("recv LoadChara missing");
        }
        catch (Exception e) { Append("recv LoadChara " + InnerMsg(e)); }
        try
        {
            var ccf = MemberObj(hc, "CustomCharaFile");
            Append("recv CustomCharaFile=" + (ccf == null ? "null" : ccf.GetType().Name));
            if (ccf != null)
            {
                foreach (var m in ccf.GetType().GetMethods(FI))
                {
                    if (m.GetParameters().Length != 0) continue;
                    string nm = m.Name;
                    if (nm != "Reload" && nm != "Initialize") continue;
                    try { m.Invoke(ccf, null); Append("recv CustomCharaFile." + nm + "() ok"); }
                    catch (Exception e) { Append("recv CustomCharaFile." + nm + " " + InnerMsg(e)); }
                }
            }
        }
        catch (Exception e) { Append("recv ccf " + InnerMsg(e)); }
    }

    // v76g: the hair never shows up in any captured frame, for the mod card and for a stock card alike. Dump
    // the H female's hair objects plus a renderer-name census so the missing link is visible in one line each.
    static void DumpHHair(string tag)
    {
        try
        {
            var hu = FindContextHuman();
            Append("hdump " + tag + " human=" + (hu == null ? "null" : "ok"));
            if (hu == null) return;
            var hair = MemberObj(hu, "hair", "Hair");
            Append("hdump hairParts " + HairPartsLine());
            try { HairAudit((HumanHair)hair, "hdump/" + tag); } catch (Exception e) { Append("hdump hairAudit " + e.Message); }
            try
            {
                var fh = MemberObj(hair, "fileHair", "FileHair");
                Append("hdump fileHair=" + (fh == null ? "null" : "ok"));
            }
            catch { }
            int nhair = 0, ntot = 0, nen = 0;
            var names = new List<string>();
            try
            {
                foreach (var r in hu.gameObject.GetComponentsInChildren<Renderer>(true))
                {
                    if (r == null) continue;
                    ntot++;
                    string nm = r.name ?? "";
                    bool en = false;
                    try { en = r.enabled && r.gameObject.activeInHierarchy; } catch { }
                    if (en) nen++;
                    if (nm.IndexOf("hair", StringComparison.OrdinalIgnoreCase) >= 0
                        || nm.IndexOf("kami", StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        nhair++;
                        if (names.Count < 12) names.Add(nm + (en ? "+" : "-"));
                    }
                }
            }
            catch (Exception e) { Append("hdump rends " + e.Message); }
            Append("hdump rends total=" + ntot + " enabled=" + nen + " hairish=" + nhair
                  + " [" + string.Join(" ", names.ToArray()) + "]");
        }
        catch (Exception e) { Append("hdump " + e.Message); }
    }

    // v76h (task 3): the read-only trace showed the H rebuild applies the DEFAULT hair ids and never re-applies
    // the card's hair, so the mod hair is never instantiated. Minimal fix: register the mod hair rows in the
    // live chaListCtrl and re-apply through HumanHair.ChangeHair(parts, id, force) / ChangeHairFront|Back.
    static readonly int[] ModHairIds = new int[] { 845040, 845041, 0, 0 };

    
    // v81: HumanHair.ChangeHair(bool) resolves each part id through ChaListControl.GetListInfo(cat,id) and
    // silently falls back to 0 when that returns null, which is why writing the coordinate alone is not enough.
    // Tap the lookup so the exact category/id pair the rebuild asks for becomes observable.
    static bool listTapOn = false;
    static int listTapN = 0;

                // v82: numeric hair signature straight from the live renderers (no picture judgement needed).
    static void ApplyHairFixH(Cmd c)
    {
        // The hair slots are ordered back-first in HumanHair (slot 0 resolves through bo_hair_b, slot 1 through
        // bo_hair_f). A card written front-first therefore misses both list rows and the rebuild silently falls
        // back to the default hair. Write the ids in HumanHair order, push the coordinate through
        // AssignCoordinate, then let the game's own rebuild run.
        try
        {
            var hu = FindContextHuman();
            if (hu == null) { Append("hfix no human"); return; }
            var hair = MemberObj(hu, "hair", "Hair");
            if (hair == null) { Append("hfix no hair"); return; }
            Append("hfix before " + HairPartsLine());
            var ids = new int[4];
            for (int i = 0; i < 4; i++)
            {
                int id = 0;
                try { if (cardHairId[i] != 0) id = cardHairId[i]; } catch { }
                if (id == 0) id = ModHairIds[i];
                ids[i] = id;
                if (id != 0) RegisterHairRow(i, id);
            }
            const BindingFlags FI = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            var coorde = MemberObj(hu, "coorde", "Coordinate");
            var data = MemberObj(hu, "data", "Data");
            object coord = MemberObj(data, "coordinate", "Coordinate");
            if (coord == null) coord = MemberObj(coorde, "Now", "nowCoordinate");
            if (coord == null) { Append("hfix no coordinate"); return; }
            var hairSlot = MemberObj(coord, "Hair", "hair");
            var parts = hairSlot != null ? MemberObj(hairSlot, "parts", "Parts") : null;
            if (parts != null)
            {
                int k = 0;
                foreach (var p in (System.Collections.IEnumerable)parts)
                {
                    if (k >= 2) break;
                    int want = ids[1 - k];
                    if (want != 0 && p != null)
                    {
                        SetMemberVal(p, "id", want);
                        SetMemberVal(p, "bundleId", want);
                        Append("hfix slot" + k + " -> " + want);
                    }
                    k++;
                }
            }
            if (coorde != null)
            {
                foreach (var m in coorde.GetType().GetMethods(FI))
                {
                    var ps = m.GetParameters();
                    if (m.Name != "AssignCoordinate" || ps.Length != 2 || !ps[0].ParameterType.IsEnum) continue;
                    try
                    {
                        object plain = Enum.ToObject(ps[0].ParameterType, 0);
                        m.Invoke(coorde, new object[] { plain, coord });
                        Append("hfix AssignCoordinate(Plain,coord) ok");
                    }
                    catch (Exception e) { Append("hfix AssignCoordinate " + InnerMsg(e)); }
                    break;
                }
            }
            foreach (var nm in new string[] { "ChangeHair", "ChangeHairFront", "ChangeHairBack" })
            {
                MethodInfo mb = null;
                try
                {
                    foreach (var mm in hair.GetType().GetMethods(FI))
                    {
                        if (mm.Name != nm) continue;
                        var ps = mm.GetParameters();
                        if (ps.Length == 1 && ps[0].ParameterType == typeof(bool)) { mb = mm; break; }
                    }
                }
                catch { }
                if (mb == null) continue;
                try { mb.Invoke(hair, new object[] { true }); Append("hfix " + nm + "(true) ok"); }
                catch (Exception e) { Append("hfix " + nm + " " + InnerMsg(e)); }
            }
            Append("hfix after " + HairPartsLine());
            try { HairAudit((HumanHair)hair, "hfix/post"); } catch { }
        }
        catch (Exception e) { Append("hfix " + InnerMsg(e)); }
    }

    // v83: numeric hair appearance signature. The hair material is a create-main-texture material, so the
    // albedo slot plus the colour slots decide the rendered colour; dumping them proves what is actually bound.
    static void HairTexDump()
    {
        try
        {
            var hu = FindContextHuman();
            if (hu == null) { Append("hairtex no human"); return; }
            var hair = MemberObj(hu, "hair", "Hair");
            if (hair == null) { Append("hairtex no hair"); return; }
            var slots = Elements(MemberObj(hair, "Hairs", "hairs"));
            Append("hairtex parts=" + HairPartsLine());
            for (int i = 0; i < slots.Length; i++)
            {
                if (slots[i] == null) continue;
                var rends = Elements(MemberObj(slots[i], "renderers", "_renderers", "Renderers"));
                for (int j = 0; j < rends.Length; j++)
                {
                    if (rends[j] == null) continue;
                    var mat = MemberObj(rends[j], "sharedMaterial", "material") as Material;
                    if (mat == null) continue;
                    var sb = new List<string>();
                    string mn = "-";
                    try { var o = MemberObj(mat, "name"); mn = o == null ? "-" : o.ToString(); } catch { }
                    sb.Add("mat=" + mn);
                    foreach (var pn in new string[] { "_Create_main_texture", "_Main_color_mask", "_Matcap_mask",
                                                      "_Normal_map", "_Texture2", "_liquidmask", "_Mat_cap_01" })
                    {
                        string tv = "absent";
                        try
                        {
                            var t = mat.GetTexture(pn);
                            if (t == null) tv = "null";
                            else tv = t.name + "(" + t.width + "x" + t.height + ")";
                        }
                        catch { }
                        if (tv != "absent") sb.Add(pn + "=" + tv);
                    }
                    foreach (var pn in new string[] { "_Color", "_Color_01", "_Color_02", "_Color_03", "_Color_04",
                                                      "_Main_color_01", "_Main_color_02", "_Main_color_03",
                                                      "_Main_color_04", "_Main_colortest", "_Line_color" })
                    {
                        string cv = "absent";
                        try { if (mat.HasProperty(pn)) { var col = mat.GetColor(pn); cv = C(col); } } catch { }
                        if (cv != "absent") sb.Add(pn + "=" + cv);
                    }
                    Append("hairtex " + i + "." + j + " " + string.Join(" ", sb.ToArray()));
                }
            }
        }
        catch (Exception e) { Append("hairtex " + InnerMsg(e)); }
    }

        // v77 (round 91): pinpoint the call that resets the hair parts. Every candidate entry point gets a
    // prefix (snapshot before) and a postfix (snapshot after); a line is written ONLY when the four hair
    // slots actually change, together with the top three stack frames, so the first 845040 -> 11/3 (or
    // -> 0/1) flip is attributed to one method instead of being inferred from the end state.
    static bool hairHookOn = false;
    static string lastHairSnap = "";
    static int hairHookPre = 0;

                            // v78 (round 91): the coordinate loader rejects hair ids that are not in the list table at load time and
    // falls back to the default hair, which is why the parts read 11/3 after every load. Register the mod rows
    // first, then let the game load the card / rebuild the H scene on its own.
        static string ClothesLine(HumanCloth cl)
    {
        try
        {
            var parts = cl.nowCoordinate.Clothes.parts;
            var sb = new List<string>();
            for (int i = 0; i < parts.Length; i++) sb.Add(i + ":" + (parts[i] == null ? "?" : parts[i].id.ToString()));
            return string.Join(" ", sb.ToArray());
        }
        catch (Exception e) { return "unreadable " + e.Message; }
    }

    static void ApplyCardSave(HumanCustom hc, Cmd c)
    {
        if (c.cardSave == null) return;
        try
        {
            var data = hc.Human.data;
            byte sex = 1;
            try { sex = (byte)data.Parameter.sex; } catch { }
            string path = ResolveCardPath(c.cardSave);
            try { Directory.CreateDirectory(Path.GetDirectoryName(path)); } catch { }
            object r = CallAuto(data, data.GetType(), "SaveCharaFile", new object[] { path, sex, true });
            Append("cardSave " + path + " -> " + Tup(r) + " headId=" + hc.Human.fileFace.headId);
            if (r is bool && (bool)r) lastCardJson = "{\"saved\":\"" + JEsc(path) + "\",\"headId\":" + hc.Human.fileFace.headId + "}";
            else Err("cardSave returned " + Tup(r));
        }
        catch (Exception e) { Err("cardSave " + e.Message + Inn(e)); }
    }

    static void ApplyCardEdit(HumanCustom hc, object data, string spec)
    {
        object par = null;
        try { par = data.GetType().GetProperty("Parameter")?.GetValue(data); } catch { }
        if (par == null) { try { par = data.GetType().GetField("Parameter")?.GetValue(data); } catch { } }
        if (par == null) { Err("cardEdit: no Parameter"); return; }
        var pt = par.GetType();
        foreach (var pair in spec.Split(';'))
        {
            int eq = pair.IndexOf('=');
            if (eq <= 0) continue;
            string k = pair.Substring(0, eq).Trim();
            string v = pair.Substring(eq + 1).Trim();
            var p = pt.GetProperty(k, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.IgnoreCase);
            if (p == null || !p.CanWrite) { Err("cardEdit: no writable member '" + k + "'"); continue; }
            try
            {
                object val;
                var t = p.PropertyType;
                if (t == typeof(string)) val = v;
                else if (t == typeof(bool)) val = v == "1" || v.ToLowerInvariant() == "true";
                else if (t.IsEnum) val = Enum.Parse(t, v, true);
                else val = Convert.ChangeType(v, t, CultureInfo.InvariantCulture);
                p.SetValue(par, val);
                Append("cardEdit " + k + "=" + v);
            }
            catch (Exception e) { Err("cardEdit " + k + " " + e.Message); }
        }
        try { CallAuto(hc, hc.GetType(), "UpdateFullNameUI", new object[0]); } catch { }
    }

    static string CardInfoJson()
    {
        try
        {
            var hu = human;
            if (hu == null) { var hc = UnityEngine.Object.FindObjectOfType<HumanCustom>(); if (hc != null) hu = hc.Human; }
            if (hu == null) return null;
            var data = hu.data;
            var par = data?.Parameter;
            var sb = new System.Text.StringBuilder("{");
            bool first = true;
            Action<string, object> put = (k, v) =>
            {
                if (!first) sb.Append(","); first = false;
                sb.Append("\"" + k + "\":");
                if (v == null) { sb.Append("null"); return; }
                string sv = v as string;
                if (sv == null && v is Il2CppSystem.String) sv = v.ToString();
                sb.Append(sv != null ? "\"" + JEsc(sv) + "\"" : v.ToString());
            };
            if (par != null)
            {
                var pt = par.GetType();
                foreach (var nm in new[] { "sex", "lastname", "firstname", "fullname", "personality", "bloodType", "birthMonth", "birthDay", "voiceRate" })
                {
                    try { var p = pt.GetProperty(nm); if (p != null && p.CanRead) put(nm, p.GetValue(par)); } catch { }
                }
            }
            try { put("headId", hu.fileFace.headId); } catch { }
            try { put("charaFileName", data.CharaFileName); } catch { }
            sb.Append("}");
            return sb.ToString();
        }
        catch (Exception e) { Append("CardInfoJson " + e.Message); return null; }
    }

    static void WriteResult(Cmd c)
    {
        try
        {
            resultSeq++;
            var sb = new System.Text.StringBuilder();
            sb.Append("{\"seq\":").Append(resultSeq);
            sb.Append(",\"i\":").Append(qi);
            sb.Append(",\"out\":").Append(c != null && c.shot != 0 ? "\"" + JEsc(c.outName) + "\"" : "null");
            sb.Append(",\"ok\":").Append(cmdErrors.Count == 0 ? "true" : "false");
            sb.Append(",\"scene\":\"").Append(SceneTag()).Append("\"");
            string card = (c != null && c.cardInfo == 1) ? CardInfoJson() : lastCardJson;
            sb.Append(",\"card\":").Append(card ?? "null");
            sb.Append(",\"errors\":[");
            for (int i = 0; i < cmdErrors.Count; i++) sb.Append((i > 0 ? "," : "") + "\"" + JEsc(cmdErrors[i]) + "\"");
            sb.Append("],\"ts\":\"").Append(DateTime.Now.ToString("HH:mm:ss")).Append("\"");
            // H-scene evidence: F0 world position + the live H state line (start animation, placement,
            // character-choice panel). Lets the caller check pos!=origin and chaChoice wired from text alone.
            string hpos = "", hstate = "";
            try
            {
                var hmR = UnityEngine.Object.FindObjectOfType<Manager.HSceneManager>();
                if (hmR != null && hmR.Hscene != null)
                {
                    hstate = HStateLine();
                    if (hmR.Females != null && hmR.Females.Length > 0 && hmR.Females[0] != null
                        && hmR.Females[0].transform != null) hpos = VP(hmR.Females[0].transform.position);
                }
            }
            catch { }
            sb.Append(",\"pos\":\"").Append(JEsc(hpos)).Append("\"");
            sb.Append(",\"hstate\":\"").Append(JEsc(hstate)).Append("\"");
            sb.Append(",\"nsfwFiltered\":").Append(hNsfwFiltered).Append("}");
            File.WriteAllText(Path.Combine(OutDir, "result.json"), sb.ToString());
            Append("result seq=" + resultSeq + " ok=" + (cmdErrors.Count == 0) + " scene=" + SceneTag());
        }
        catch (Exception e) { Append("WriteResult " + e.Message); }
    }

    static string JEsc(string s)
    {
        if (s == null) return "";
        var sb = new System.Text.StringBuilder();
        foreach (var ch in s)
        {
            if (ch == '"' || ch == '\\') sb.Append('\\').Append(ch);
            else if (ch == '\n') sb.Append("\\n");
            else if (ch == '\r') sb.Append("\\r");
            else if (ch == '\t') sb.Append("\\t");
            else if (ch < 32) sb.Append("\\u").Append(((int)ch).ToString("x4"));
            else sb.Append(ch);
        }
        return sb.ToString();
    }

    // Reflection invoke with IL2CPP-aware coercion: int->enum, string->Il2CppSystem.String,
    // null->Nullable<T>, primitive widening. Game signatures are taken from the runtime dump,
    // not guessed; a wrong arg count/type skips the overload instead of crashing.
    static object CallAuto(object target, Type t, string name, object[] args)
    {
        foreach (var m in t.GetMethods(BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic))
        {
            if (m.Name != name) continue;
            var ps = m.GetParameters();
            if (ps.Length != args.Length) continue;
            var coerced = new object[args.Length];
            bool ok = true;
            for (int i = 0; i < args.Length; i++)
            {
                var pt = ps[i].ParameterType; var a = args[i];
                if (a == null) { coerced[i] = null; continue; }
                if (pt.IsInstanceOfType(a)) { coerced[i] = a; continue; }
                if (pt.IsEnum && a is int) { coerced[i] = Enum.ToObject(pt, (int)a); continue; }
                if (pt == typeof(Il2CppSystem.String) && a is string) { coerced[i] = (Il2CppSystem.String)(string)a; continue; }
                if (pt.IsGenericType && pt.Name.StartsWith("Nullable"))
                {
                    try { coerced[i] = Activator.CreateInstance(pt, Convert.ChangeType(a, pt.GetGenericArguments()[0], CultureInfo.InvariantCulture)); continue; }
                    catch { ok = false; break; }
                }
                try { coerced[i] = Convert.ChangeType(a, pt, CultureInfo.InvariantCulture); continue; } catch { ok = false; break; }
            }
            if (!ok) continue;
            return m.Invoke(m.IsStatic ? null : target, coerced);
        }
        throw new MissingMethodException(t.Name + "." + name + "/" + args.Length);
    }

    static void AppendD(string s) { Append("diag " + s); }

    static void Append(string s)
    {
        try { File.AppendAllText(Path.Combine(OutDir, "bridge.log"), DateTime.Now.ToString("HH:mm:ss") + " " + s + "\n"); } catch { }
        L?.LogInfo(s);
    }
}


