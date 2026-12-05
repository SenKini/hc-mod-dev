using System;
using BepInEx;
using BepInEx.Unity.IL2CPP;
using Il2CppInterop.Runtime;
using UnityEngine.SceneManagement;

namespace HCProbe
{
    /// <summary>
    /// BepInEx 插件入口：建常驻 Runner，并注册 sceneLoaded 在每次场景加载后补建。
    /// 元数据属性必须直接标在插件类型上，否则 chainloader 会跳过整个程序集。
    /// </summary>
    [BepInPlugin(PluginInfo.PluginGuid, PluginInfo.PluginName, PluginInfo.PluginVersion)]
    public class ProbePlugin : BasePlugin
    {
        public override void Load()
        {
            try
            {
                ProbeRunner.Run();
                Log.LogInfo("[HC_Probe] runner ready at load");
            }
            catch (Exception e)
            {
                Log.LogError("[HC_Probe] runner create failed: " + e);
            }

            try
            {
                // 场景切换会清掉非 DontDestroy 物体；Load() 期建的 Runner 也可能被首个场景带走。
                var action = DelegateSupport.ConvertDelegate<UnityEngine.Events.UnityAction<Scene, LoadSceneMode>>(
                    new Action<Scene, LoadSceneMode>((scene, mode) => ProbeRunner.Ensure()));
                SceneManager.add_sceneLoaded(action);
                Log.LogInfo("[HC_Probe] sceneLoaded hooked");
            }
            catch (Exception e)
            {
                Log.LogError("[HC_Probe] sceneLoaded hook failed: " + e);
            }
        }
    }
}