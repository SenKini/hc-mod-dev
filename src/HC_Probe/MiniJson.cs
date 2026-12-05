using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace HCProbe
{
    /// <summary>命令/结果用的最小 JSON 解析（对象 → Dictionary&lt;string,object&gt;，数组 → List&lt;object&gt;）。</summary>
    public static class MiniJson
    {
        public static Dictionary<string, object> ParseObject(string text)
        {
            var v = new Parser(text).ParseValue();
            if (v is Dictionary<string, object> d) return d;
            throw new FormatException("顶层不是对象");
        }

        private sealed class Parser
        {
            private readonly string _s;
            private int _i;

            public Parser(string s) { _s = s; }

            private void Ws() { while (_i < _s.Length && char.IsWhiteSpace(_s[_i])) _i++; }

            public object ParseValue()
            {
                Ws();
                if (_i >= _s.Length) throw new FormatException("意外结束");
                char c = _s[_i];
                switch (c)
                {
                    case '{': return ParseObj();
                    case '[': return ParseArr();
                    case '"': return ParseStr();
                    case 't': Expect("true"); return true;
                    case 'f': Expect("false"); return false;
                    case 'n': Expect("null"); return null;
                    default: return ParseNum();
                }
            }

            private void Expect(string lit)
            {
                if (string.CompareOrdinal(_s, _i, lit, 0, lit.Length) != 0) throw new FormatException("期望 " + lit);
                _i += lit.Length;
            }

            private Dictionary<string, object> ParseObj()
            {
                var d = new Dictionary<string, object>();
                _i++; // {
                Ws();
                if (_i < _s.Length && _s[_i] == '}') { _i++; return d; }
                while (true)
                {
                    Ws();
                    var k = ParseStr();
                    Ws();
                    if (_s[_i] != ':') throw new FormatException("期望 :");
                    _i++;
                    d[k] = ParseValue();
                    Ws();
                    if (_i >= _s.Length) throw new FormatException("对象未闭合");
                    if (_s[_i] == ',') { _i++; continue; }
                    if (_s[_i] == '}') { _i++; return d; }
                    throw new FormatException("期望 , 或 }");
                }
            }

            private List<object> ParseArr()
            {
                var a = new List<object>();
                _i++; // [
                Ws();
                if (_i < _s.Length && _s[_i] == ']') { _i++; return a; }
                while (true)
                {
                    a.Add(ParseValue());
                    Ws();
                    if (_i >= _s.Length) throw new FormatException("数组未闭合");
                    if (_s[_i] == ',') { _i++; continue; }
                    if (_s[_i] == ']') { _i++; return a; }
                    throw new FormatException("期望 , 或 ]");
                }
            }

            private string ParseStr()
            {
                if (_s[_i] != '"') throw new FormatException("期望字符串");
                _i++;
                var sb = new StringBuilder();
                while (_i < _s.Length)
                {
                    char c = _s[_i++];
                    if (c == '"') return sb.ToString();
                    if (c != '\\') { sb.Append(c); continue; }
                    char e = _s[_i++];
                    switch (e)
                    {
                        case '"': sb.Append('"'); break;
                        case '\\': sb.Append('\\'); break;
                        case '/': sb.Append('/'); break;
                        case 'b': sb.Append('\b'); break;
                        case 'f': sb.Append('\f'); break;
                        case 'n': sb.Append('\n'); break;
                        case 'r': sb.Append('\r'); break;
                        case 't': sb.Append('\t'); break;
                        case 'u':
                            sb.Append((char)ushort.Parse(_s.Substring(_i, 4), NumberStyles.HexNumber, CultureInfo.InvariantCulture));
                            _i += 4;
                            break;
                        default: throw new FormatException("非法转义");
                    }
                }
                throw new FormatException("字符串未闭合");
            }

            private object ParseNum()
            {
                int start = _i;
                while (_i < _s.Length && "+-0123456789.eE".IndexOf(_s[_i]) >= 0) _i++;
                var t = _s.Substring(start, _i - start);
                if (t.IndexOf('.') < 0 && t.IndexOf('e') < 0 && t.IndexOf('E') < 0)
                {
                    if (long.TryParse(t, NumberStyles.Integer, CultureInfo.InvariantCulture, out var l))
                        return l;
                }
                return double.Parse(t, CultureInfo.InvariantCulture);
            }
        }
    }
}