// Equity Research Platform - refresh engine (core utilities)
// C# 5 / .NET Framework 4.x compatible: compiled on the user's PC by the csc.exe that ships with Windows.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace ERP
{
    // ------------------------------------------------------------------ JSON
    public static class Json
    {
        public static object Parse(string s)
        {
            int i = 0;
            if (s.Length > 0 && s[0] == '﻿') i = 1;
            object v = Val(s, ref i);
            return v;
        }
        static void Ws(string s, ref int i) { while (i < s.Length && (s[i] == ' ' || s[i] == '\t' || s[i] == '\n' || s[i] == '\r')) i++; }
        static object Val(string s, ref int i)
        {
            Ws(s, ref i);
            if (i >= s.Length) throw new Exception("JSON: unexpected end");
            char c = s[i];
            if (c == '{')
            {
                var d = new Dictionary<string, object>(); i++; Ws(s, ref i);
                if (s[i] == '}') { i++; return d; }
                while (true)
                {
                    Ws(s, ref i); string k = Str(s, ref i); Ws(s, ref i);
                    if (s[i] != ':') throw new Exception("JSON: expected ':' at " + i);
                    i++; d[k] = Val(s, ref i); Ws(s, ref i);
                    if (s[i] == ',') { i++; continue; }
                    if (s[i] == '}') { i++; break; }
                    throw new Exception("JSON: expected ',' or '}' at " + i);
                }
                return d;
            }
            if (c == '[')
            {
                var l = new List<object>(); i++; Ws(s, ref i);
                if (s[i] == ']') { i++; return l; }
                while (true)
                {
                    l.Add(Val(s, ref i)); Ws(s, ref i);
                    if (s[i] == ',') { i++; continue; }
                    if (s[i] == ']') { i++; break; }
                    throw new Exception("JSON: expected ',' or ']' at " + i);
                }
                return l;
            }
            if (c == '"') return Str(s, ref i);
            if (string.CompareOrdinal(s, i, "true", 0, 4) == 0) { i += 4; return true; }
            if (string.CompareOrdinal(s, i, "false", 0, 5) == 0) { i += 5; return false; }
            if (string.CompareOrdinal(s, i, "null", 0, 4) == 0) { i += 4; return null; }
            int st = i;
            while (i < s.Length && "+-0123456789.eE".IndexOf(s[i]) >= 0) i++;
            if (i == st) throw new Exception("JSON: bad token at " + i);
            return double.Parse(s.Substring(st, i - st), NumberStyles.Float, CultureInfo.InvariantCulture);
        }
        static string Str(string s, ref int i)
        {
            if (s[i] != '"') throw new Exception("JSON: expected string at " + i);
            i++;
            var sb = new StringBuilder();
            while (true)
            {
                char c = s[i++];
                if (c == '"') break;
                if (c == '\\')
                {
                    char e = s[i++];
                    switch (e)
                    {
                        case 'n': sb.Append('\n'); break;
                        case 't': sb.Append('\t'); break;
                        case 'r': sb.Append('\r'); break;
                        case 'b': sb.Append('\b'); break;
                        case 'f': sb.Append('\f'); break;
                        case 'u': sb.Append((char)Convert.ToInt32(s.Substring(i, 4), 16)); i += 4; break;
                        default: sb.Append(e); break;
                    }
                }
                else sb.Append(c);
            }
            return sb.ToString();
        }

        public static string Write(object o, bool pretty)
        {
            var sb = new StringBuilder();
            W(sb, o, pretty, 0);
            return sb.ToString();
        }
        static void Indent(StringBuilder sb, bool pretty, int lvl) { if (pretty) { sb.Append('\n'); sb.Append(' ', lvl * 1); } }
        static void W(StringBuilder sb, object o, bool pretty, int lvl)
        {
            if (o == null) { sb.Append("null"); return; }
            if (o is string) { Q(sb, (string)o); return; }
            if (o is bool) { sb.Append((bool)o ? "true" : "false"); return; }
            if (o is double || o is float || o is decimal || o is int || o is long)
            {
                double d = Convert.ToDouble(o, CultureInfo.InvariantCulture);
                if (double.IsNaN(d) || double.IsInfinity(d)) { sb.Append("null"); return; }
                if (Math.Abs(d) < 1e15 && d == Math.Floor(d)) sb.Append(((long)d).ToString(CultureInfo.InvariantCulture));
                else sb.Append(d.ToString("R", CultureInfo.InvariantCulture));
                return;
            }
            var dict = o as IDictionary<string, object>;
            if (dict != null)
            {
                sb.Append('{'); bool first = true;
                foreach (var kv in dict)
                {
                    if (!first) sb.Append(','); first = false;
                    Indent(sb, pretty, lvl + 1); Q(sb, kv.Key); sb.Append(':'); W(sb, kv.Value, pretty, lvl + 1);
                }
                if (!first) Indent(sb, pretty, lvl);
                sb.Append('}'); return;
            }
            var en = o as IEnumerable;
            if (en != null)
            {
                sb.Append('['); bool first = true;
                foreach (var x in en)
                {
                    if (!first) sb.Append(','); first = false;
                    // keep arrays of scalars on one line
                    if (pretty && (x is IDictionary<string, object> || x is IList)) Indent(sb, pretty, lvl + 1);
                    W(sb, x, pretty, lvl + 1);
                }
                sb.Append(']'); return;
            }
            Q(sb, o.ToString());
        }
        static void Q(StringBuilder sb, string s)
        {
            sb.Append('"');
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    case '/': if (i > 0 && s[i - 1] == '<') sb.Append("\\/"); else sb.Append('/'); break;
                    default:
                        if (c < 0x20 || c == (char)0x2028 || c == (char)0x2029) sb.Append("\\u" + ((int)c).ToString("x4"));
                        else sb.Append(c);
                        break;
                }
            }
            sb.Append('"');
        }
    }

    // ------------------------------------------------------------------ dictionary helpers
    public static class J
    {
        public static Dictionary<string, object> D(object o) { return o as Dictionary<string, object>; }
        public static List<object> L(object o) { var l = o as List<object>; return l ?? new List<object>(); }
        public static string S(Dictionary<string, object> d, string k) { object v; if (d != null && d.TryGetValue(k, out v) && v != null) return Convert.ToString(v, CultureInfo.InvariantCulture); return null; }
        public static double? N(Dictionary<string, object> d, string k) { object v; if (d != null && d.TryGetValue(k, out v) && v != null) { if (v is double) return (double)v; double r; if (double.TryParse(Convert.ToString(v, CultureInfo.InvariantCulture), NumberStyles.Float, CultureInfo.InvariantCulture, out r)) return r; } return null; }
        public static bool B(Dictionary<string, object> d, string k) { object v; return d != null && d.TryGetValue(k, out v) && v is bool && (bool)v; }
        public static Dictionary<string, object> O(params object[] kv)
        {
            var d = new Dictionary<string, object>();
            for (int i = 0; i + 1 < kv.Length; i += 2) d[(string)kv[i]] = kv[i + 1];
            return d;
        }
        public static Dictionary<string, object> Child(Dictionary<string, object> d, string k)
        {
            object v; if (d.TryGetValue(k, out v) && v is Dictionary<string, object>) return (Dictionary<string, object>)v;
            var n = new Dictionary<string, object>(); d[k] = n; return n;
        }
        public static List<object> List(Dictionary<string, object> d, string k)
        {
            object v; if (d.TryGetValue(k, out v) && v is List<object>) return (List<object>)v;
            var n = new List<object>(); d[k] = n; return n;
        }
    }

    // ------------------------------------------------------------------ utilities
    public static class U
    {
        public static string Now() { return DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", CultureInfo.InvariantCulture); }
        public static string Iso(DateTime d) { return d.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture); }
        public static DateTime? Date(string s)
        {
            if (string.IsNullOrEmpty(s)) return null;
            DateTime d;
            string[] f = { "yyyy-MM-dd", "yyyy-MM-ddTHH:mm:ssZ", "yyyy-MM-dd'T'HH:mm:ss'Z'", "dd/MM/yyyy", "MMM dd, yyyy hh:mm:ss tt", "MMM d, yyyy hh:mm:ss tt", "MMM dd, yyyy", "d/M/yyyy" };
            if (DateTime.TryParseExact(s.Trim(), f, CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal, out d)) return d;
            if (DateTime.TryParse(s, CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal, out d)) return d;
            return null;
        }
        public static string Html(string s)
        {
            if (s == null) return "";
            s = Regex.Replace(s, "<script[\\s\\S]*?</script>", " ", RegexOptions.IgnoreCase);
            s = Regex.Replace(s, "<[^>]+>", " ");
            s = WebUtility.HtmlDecode(s);
            s = Regex.Replace(s, "\\s+", " ").Trim();
            return s;
        }
        public static double? Num(string s)
        {
            if (s == null) return null;
            s = s.Trim().Replace(" ", "").Replace(" ", "");
            if (s == "" || s == "-" || s == "--" || s == "—" || s == "–") return null;
            bool neg = false;
            if (s.StartsWith("(") && s.EndsWith(")")) { neg = true; s = s.Substring(1, s.Length - 2); }
            if (s.StartsWith("-") || s.StartsWith("−")) { neg = !neg; s = s.Substring(1); }
            s = s.Replace(",", "");
            double v;
            if (!double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out v)) return null;
            return neg ? -v : v;
        }
        public static void WriteAtomic(string p, string text)
        {
            var tmp = p + ".tmp";
            File.WriteAllText(tmp, text, new UTF8Encoding(false));
            try { if (File.Exists(p)) File.Replace(tmp, p, null); else File.Move(tmp, p); }
            catch { File.Copy(tmp, p, true); try { File.Delete(tmp); } catch { } }
        }
        public static string Slug(string s) { return Regex.Replace(s ?? "", "[^A-Za-z0-9._-]+", "_"); }
        public static string Sha(string s)
        {
            using (var h = System.Security.Cryptography.SHA1.Create())
            {
                var b = h.ComputeHash(Encoding.UTF8.GetBytes(s ?? ""));
                var sb = new StringBuilder(); for (int i = 0; i < 6; i++) sb.Append(b[i].ToString("x2")); return sb.ToString();
            }
        }
    }

    // ------------------------------------------------------------------ HTTP
    public class HttpResult { public int Status; public byte[] Body; public string Error; public string Url; public string ContentType; public bool Ok { get { return Error == null && Status >= 200 && Status < 300; } } public string Text { get { return Body == null ? null : Encoding.UTF8.GetString(Body); } } }

    public static class Http
    {
        public const string BrowserUA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 EquityResearchPlatform/1.0";
        public static string SecUA = "EquityResearchPlatform/1.0 (personal research tool; contact research@example.com)";
        static Http()
        {
            try { ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072 | (SecurityProtocolType)12288; }
            catch { try { ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072; } catch { } }
            ServicePointManager.DefaultConnectionLimit = 8;
            ServicePointManager.Expect100Continue = false;
        }
        public static HttpResult Get(string url, string ua) { return Send(url, "GET", null, null, ua, 3); }
        public static HttpResult Post(string url, string body, string contentType) { return Send(url, "POST", body, contentType, BrowserUA, 3); }
        public static HttpResult Send(string url, string method, string body, string contentType, string ua, int tries)
        {
            var res = new HttpResult { Url = url };
            for (int attempt = 1; attempt <= tries; attempt++)
            {
                try
                {
                    var req = (HttpWebRequest)WebRequest.Create(url);
                    req.Method = method;
                    req.UserAgent = ua ?? BrowserUA;
                    req.Accept = "*/*";
                    req.Headers["Accept-Language"] = "en-US,en;q=0.8";
                    req.AutomaticDecompression = DecompressionMethods.GZip | DecompressionMethods.Deflate;
                    req.Timeout = 90000; req.ReadWriteTimeout = 180000;
                    req.AllowAutoRedirect = true;
                    if (body != null)
                    {
                        var b = Encoding.UTF8.GetBytes(body);
                        req.ContentType = contentType;
                        req.ContentLength = b.Length;
                        using (var rs = req.GetRequestStream()) rs.Write(b, 0, b.Length);
                    }
                    using (var resp = (HttpWebResponse)req.GetResponse())
                    using (var s = resp.GetResponseStream())
                    using (var ms = new MemoryStream())
                    {
                        s.CopyTo(ms);
                        res.Status = (int)resp.StatusCode; res.Body = ms.ToArray(); res.ContentType = resp.ContentType; res.Error = null;
                        return res;
                    }
                }
                catch (WebException we)
                {
                    var r = we.Response as HttpWebResponse;
                    res.Status = r != null ? (int)r.StatusCode : 0;
                    res.Error = (r != null ? "HTTP " + res.Status + " " : "") + we.Message;
                    if (r != null && res.Status >= 400 && res.Status < 500 && res.Status != 429) return res; // not transient
                }
                catch (Exception e) { res.Error = e.Message; }
                Thread.Sleep(1500 * attempt);
            }
            return res;
        }
    }

    // ------------------------------------------------------------------ storage
    public class Store
    {
        public string Root, Data;
        public Store(string root) { Root = root; Data = Path.Combine(root, "data"); Directory.CreateDirectory(Data); }
        public string P(string rel) { return Path.Combine(Data, rel.Replace('/', Path.DirectorySeparatorChar)); }
        public object Load(string rel)
        {
            var p = P(rel); if (!File.Exists(p)) return null;
            try { return Json.Parse(File.ReadAllText(p, Encoding.UTF8)); } catch (Exception e) { throw new Exception("Cannot read " + rel + ": " + e.Message); }
        }
        public Dictionary<string, object> LoadD(string rel) { return J.D(Load(rel)) ?? new Dictionary<string, object>(); }
        public void Save(string rel, object o)
        {
            var p = P(rel); Directory.CreateDirectory(Path.GetDirectoryName(p));
            U.WriteAtomic(p, Json.Write(o, true));
        }
        public void AppendLine(string rel, string line)
        {
            var p = P(rel); Directory.CreateDirectory(Path.GetDirectoryName(p));
            File.AppendAllText(p, line + "\n", new UTF8Encoding(false));
        }
        public Dictionary<string, object> Config(string name)
        {
            var p = Path.Combine(Root, "config", name);
            if (!File.Exists(p)) return new Dictionary<string, object>();
            return J.D(Json.Parse(File.ReadAllText(p, Encoding.UTF8))) ?? new Dictionary<string, object>();
        }
        public void SaveConfig(string name, object o)
        {
            var p = Path.Combine(Root, "config", name); Directory.CreateDirectory(Path.GetDirectoryName(p));
            File.WriteAllText(p, Json.Write(o, true), new UTF8Encoding(false));
        }
    }

    // ------------------------------------------------------------------ run log
    public class Run
    {
        public string Id, Op, Target, Started;
        public List<object> Sources = new List<object>();
        public Action<string> Out;
        public Store St;
        public Run(Store st, string op, string target, Action<string> output)
        {
            St = st; Op = op; Target = target; Out = output; Started = U.Now();
            Id = DateTime.UtcNow.ToString("yyyyMMdd-HHmmss", CultureInfo.InvariantCulture) + "-" + U.Sha(op + target + Guid.NewGuid());
        }
        public void Log(string s) { if (Out != null) Out(s); St.AppendLine("logs/" + Id.Substring(0, 8) + ".log", DateTime.Now.ToString("HH:mm:ss") + " " + s); }
        public Dictionary<string, object> Source(string key, string label, string url)
        {
            var d = J.O("source", key, "label", label, "url", url, "attemptedAt", U.Now(), "ok", false,
                        "added", 0, "changed", 0, "unchanged", 0, "filingsFound", 0, "filingsNew", 0);
            Sources.Add(d);
            Log("Checking " + label + " ...");
            return d;
        }
        public static void Inc(Dictionary<string, object> d, string k, int by) { d[k] = (J.N(d, k) ?? 0) + by; }
        public void Finish(Dictionary<string, object> src, bool ok, string error)
        {
            src["finishedAt"] = U.Now(); src["ok"] = ok;
            if (error != null) src["error"] = error;
            int add = (int)(J.N(src, "added") ?? 0), ch = (int)(J.N(src, "changed") ?? 0), fn = (int)(J.N(src, "filingsNew") ?? 0);
            string result = !ok ? "check failed" : (add + ch + fn == 0 ? "checked, no change" : "changed");
            src["result"] = result;
            // per-source status (last good check survives failures)
            var status = St.LoadD("status.json");
            var s = J.Child(status, J.S(src, "source"));
            s["label"] = J.S(src, "label"); s["url"] = J.S(src, "url");
            s["lastAttempt"] = J.S(src, "attemptedAt"); s["lastResult"] = result;
            if (ok) { s["lastSuccess"] = J.S(src, "finishedAt"); s.Remove("lastError"); if (result == "changed") s["lastChange"] = J.S(src, "finishedAt"); }
            else s["lastError"] = error;
            St.Save("status.json", status);
            Log("  -> " + result + (error != null ? " (" + error + ")" : "") + "  added " + add + ", changed " + ch + ", unchanged " + J.N(src, "unchanged") + (J.N(src, "filingsFound") > 0 ? ", filings found " + J.N(src, "filingsFound") + " (new " + fn + ")" : ""));
        }
        public void Save()
        {
            var rec = J.O("id", Id, "operation", Op, "target", Target, "startedAt", Started, "finishedAt", U.Now(), "sources", Sources);
            St.AppendLine("runs.jsonl", Json.Write(rec, false));
        }
    }
}
