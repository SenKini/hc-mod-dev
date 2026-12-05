using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace HCProbe
{
    /// <summary>极简 JSON 写出器：只处理字典 / 列表 / 基本类型，浮点统一 R 格式。</summary>
    public static class ProbeJson
    {
        public static string Write(object value)
        {
            var sb = new StringBuilder(1 << 20);
            Emit(sb, value, 0);
            return sb.ToString();
        }

        private static void Pad(StringBuilder sb, int depth)
        {
            for (int i = 0; i < depth; i++) sb.Append("  ");
        }

        public static void Emit(StringBuilder sb, object v, int depth)
        {
            switch (v)
            {
                case null:
                    sb.Append("null");
                    return;
                case string s:
                    EmitString(sb, s);
                    return;
                case bool b:
                    sb.Append(b ? "true" : "false");
                    return;
                case int i:
                    sb.Append(i.ToString(CultureInfo.InvariantCulture));
                    return;
                case long l:
                    sb.Append(l.ToString(CultureInfo.InvariantCulture));
                    return;
                case uint ui:
                    sb.Append(ui.ToString(CultureInfo.InvariantCulture));
                    return;
                case ulong ul:
                    sb.Append("\"" + ul.ToString("x", CultureInfo.InvariantCulture) + "\"");
                    return;
                case float f:
                    if (float.IsNaN(f) || float.IsInfinity(f)) sb.Append("null");
                    else sb.Append(f.ToString("R", CultureInfo.InvariantCulture));
                    return;
                case double d:
                    if (double.IsNaN(d) || double.IsInfinity(d)) sb.Append("null");
                    else sb.Append(d.ToString("R", CultureInfo.InvariantCulture));
                    return;
                case IDictionary<string, object> dict:
                    EmitDict(sb, dict, depth);
                    return;
                case IDictionary idict:
                    {
                        var d2 = new List<KeyValuePair<string, object>>();
                        foreach (DictionaryEntry e in idict)
                            d2.Add(new KeyValuePair<string, object>(Convert.ToString(e.Key, CultureInfo.InvariantCulture), e.Value));
                        EmitPairs(sb, d2, depth);
                        return;
                    }
                case IEnumerable seq:
                    {
                        var items = new List<object>();
                        foreach (var o in seq) items.Add(o);
                        if (items.Count == 0) { sb.Append("[]"); return; }
                        sb.Append("[");
                        for (int k = 0; k < items.Count; k++)
                        {
                            if (k > 0) sb.Append(",");
                            Emit(sb, items[k], depth + 1);
                        }
                        sb.Append("]");
                        return;
                    }
                default:
                    EmitString(sb, Convert.ToString(v, CultureInfo.InvariantCulture) ?? "");
                    return;
            }
        }

        private static void EmitDict(StringBuilder sb, IDictionary<string, object> dict, int depth)
        {
            var pairs = new List<KeyValuePair<string, object>>(dict);
            EmitPairs(sb, pairs, depth);
        }

        private static void EmitPairs(StringBuilder sb, List<KeyValuePair<string, object>> pairs, int depth)
        {
            if (pairs.Count == 0) { sb.Append("{}"); return; }
            sb.Append("{");
            bool first = true;
            foreach (var kv in pairs)
            {
                if (!first) sb.Append(",");
                first = false;
                EmitString(sb, kv.Key);
                sb.Append(":");
                Emit(sb, kv.Value, depth + 1);
            }
            sb.Append("}");
        }

        private static void EmitString(StringBuilder sb, string s)
        {
            sb.Append('"');
            foreach (char c in s)
            {
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < 0x20) sb.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
                        else sb.Append(c);
                        break;
                }
            }
            sb.Append('"');
        }
    }
}