"""HC_Probe 的 RuntimeUnityEditor 脚本：建立常驻 Runner，之后靠命令文件通道触发采集。

正常路径下 ProbeRunner 由插件自己在 BepInEx 启动时挂上，不需要手动执行；
只有插件被别的 mod 挤掉（probe_plugin.log 里出现多个 "Runner created"）时才用：
    ExecuteByName("HC_Probe_Boot")
"""
import sys


class HC_Probe_Boot:
    @staticmethod
    def Execute():
        result = []
        try:
            from HC_Probe import ProbeRunner
        except Exception as e:
            return "import failed: %s: %s" % (type(e).__name__, e)
        try:
            ok = ProbeRunner.Run()
            result.append("runner=%s" % ok)
        except Exception as e:
            return "Run failed: %s: %s" % (type(e).__name__, e)
        try:
            result.append("mode=%s" % ProbeRunner.Mode)
        except Exception:
            pass
        return " | ".join(result)