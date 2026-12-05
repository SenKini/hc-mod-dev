using System;
using System.Reflection;

namespace HCProbe
{
    /// <summary>
    /// il2cpp 侧泛型集合的直通访问。宿主程序集里 IReadOnlyList&lt;T&gt; 的成员不是公开的，
    /// 所以长度与元素都走反射（一次缓存，失败返回 0 / null）。
    /// </summary>
    public static class ListAccess
    {
        private static readonly MethodInfo CountGetter =
            typeof(Il2CppSystem.Collections.Generic.IReadOnlyList<object>).GetProperty("Count")?.GetGetMethod(true);

        private static readonly MethodInfo Indexer =
            typeof(Il2CppSystem.Collections.Generic.IReadOnlyList<object>).GetProperty("Item")?.GetGetMethod(true);

        public static int CountOf<T>(Il2CppSystem.Collections.Generic.IReadOnlyList<T> list)
        {
            if (list == null) return 0;
            try
            {
                if (CountGetter != null) return (int)CountGetter.Invoke(list, null);
            }
            catch { }
            return 0;
        }

        public static T At<T>(Il2CppSystem.Collections.Generic.IReadOnlyList<T> list, int i)
        {
            if (list == null) return default;
            try
            {
                if (Indexer != null) return (T)Indexer.Invoke(list, new object[] { i });
            }
            catch { }
            return list[i];
        }
    }
}