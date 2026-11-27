// Minimal, dependency-free PDF text extractor (positions + lines) for financial statements.
// Supports: classic and compressed (object stream) files, FlateDecode, ToUnicode CMaps, simple and Type0 fonts,
// standard security handler (RC4 / AES-128 / AES-256, empty user password), Form XObjects.
// Image-only (scanned) PDFs yield no text; callers report that as a reason.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

namespace ERP
{
    public class PName { public string N; public PName(string n) { N = n; } public override string ToString() { return "/" + N; } }
    public class PRef { public int Num, Gen; }
    public class PStr { public byte[] B; }
    public class POp { public string Op; public POp(string o) { Op = o; } }
    class PEnd { public char C; public PEnd(char c) { C = c; } }

    public class PObj
    {
        public int Num, Gen; public object Val; public bool IsStream; public int SStart, SLen; public byte[] Inline; public bool FromObjStm;
        public Dictionary<string, object> Dict { get { return Val as Dictionary<string, object>; } }
    }

    // ------------------------------------------------------------------ tokenizer
    public class PTok
    {
        readonly byte[] b; public int P; readonly int end;
        public PTok(byte[] data, int start, int stop) { b = data; P = start; end = Math.Min(stop, data.Length); }
        public bool Eof { get { SkipWs(); return P >= end; } }
        static bool IsWs(byte c) { return c == 0 || c == 9 || c == 10 || c == 12 || c == 13 || c == 32; }
        static bool IsDelim(byte c) { return c == '(' || c == ')' || c == '<' || c == '>' || c == '[' || c == ']' || c == '{' || c == '}' || c == '/' || c == '%'; }
        public void SkipWs()
        {
            while (P < end)
            {
                if (IsWs(b[P])) { P++; continue; }
                if (b[P] == '%') { while (P < end && b[P] != 10 && b[P] != 13) P++; continue; }
                break;
            }
        }
        public object Next()
        {
            SkipWs(); if (P >= end) return null;
            byte c = b[P];
            if (c == '[') { P++; var l = new List<object>(); while (true) { var o = Next(); if (o == null) break; var e = o as PEnd; if (e != null) { if (e.C == ']') break; continue; } l.Add(o); } return l; }
            if (c == ']') { P++; return new PEnd(']'); }
            if (c == '<' && P + 1 < end && b[P + 1] == '<')
            {
                P += 2; var d = new Dictionary<string, object>();
                while (true)
                {
                    var k = Next(); if (k == null) break;
                    var e = k as PEnd; if (e != null) { if (e.C == '>') break; continue; }
                    var kn = k as PName; if (kn == null) continue;
                    var v = Next(); if (v is PEnd) { if (((PEnd)v).C == '>') break; continue; }
                    d[kn.N] = v;
                }
                return d;
            }
            if (c == '>' && P + 1 < end && b[P + 1] == '>') { P += 2; return new PEnd('>'); }
            if (c == '<')
            {
                P++; var ms = new MemoryStream(); int hi = -1;
                while (P < end && b[P] != '>') { int h = Hex(b[P++]); if (h < 0) continue; if (hi < 0) hi = h; else { ms.WriteByte((byte)(hi * 16 + h)); hi = -1; } }
                if (hi >= 0) ms.WriteByte((byte)(hi * 16)); P++;
                return new PStr { B = ms.ToArray() };
            }
            if (c == '(')
            {
                P++; var ms = new MemoryStream(); int depth = 1;
                while (P < end)
                {
                    byte x = b[P++];
                    if (x == '\\')
                    {
                        if (P >= end) break; byte e = b[P++];
                        switch (e)
                        {
                            case (byte)'n': ms.WriteByte(10); break; case (byte)'r': ms.WriteByte(13); break; case (byte)'t': ms.WriteByte(9); break;
                            case (byte)'b': ms.WriteByte(8); break; case (byte)'f': ms.WriteByte(12); break;
                            case 13: if (P < end && b[P] == 10) P++; break;
                            case 10: break;
                            default:
                                if (e >= '0' && e <= '7') { int v = e - '0'; for (int k = 0; k < 2 && P < end && b[P] >= '0' && b[P] <= '7'; k++) v = v * 8 + (b[P++] - '0'); ms.WriteByte((byte)v); }
                                else ms.WriteByte(e);
                                break;
                        }
                        continue;
                    }
                    if (x == '(') depth++;
                    if (x == ')') { depth--; if (depth == 0) break; }
                    ms.WriteByte(x);
                }
                return new PStr { B = ms.ToArray() };
            }
            if (c == '/')
            {
                P++; var sb = new StringBuilder();
                while (P < end && !IsWs(b[P]) && !IsDelim(b[P]))
                {
                    if (b[P] == '#' && P + 2 < end && Hex(b[P + 1]) >= 0 && Hex(b[P + 2]) >= 0) { sb.Append((char)(Hex(b[P + 1]) * 16 + Hex(b[P + 2]))); P += 3; }
                    else sb.Append((char)b[P++]);
                }
                return new PName(sb.ToString());
            }
            if (c == ')' || c == '>' || c == '{' || c == '}') { P++; return new POp(((char)c).ToString()); }
            // number or keyword
            int st = P;
            while (P < end && !IsWs(b[P]) && !IsDelim(b[P])) P++;
            if (P == st) { P++; return new POp("?"); }
            string tok = Encoding.ASCII.GetString(b, st, P - st);
            double num;
            if ((char.IsDigit(tok[0]) || tok[0] == '-' || tok[0] == '+' || tok[0] == '.') && double.TryParse(tok, NumberStyles.Float, CultureInfo.InvariantCulture, out num))
            {
                // indirect reference "n g R"?
                if (Regex.IsMatch(tok, "^\\d+$"))
                {
                    int save = P; SkipWs(); int s2 = P;
                    while (P < end && b[P] >= '0' && b[P] <= '9') P++;
                    if (P > s2)
                    {
                        int gen = int.Parse(Encoding.ASCII.GetString(b, s2, P - s2));
                        SkipWs();
                        if (P < end && b[P] == 'R' && (P + 1 >= end || IsWs(b[P + 1]) || IsDelim(b[P + 1]))) { P++; return new PRef { Num = (int)num, Gen = gen }; }
                    }
                    P = save;
                }
                return num;
            }
            if (tok == "true") return true; if (tok == "false") return false; if (tok == "null") return null;
            return new POp(tok);
        }
        static int Hex(byte c) { if (c >= '0' && c <= '9') return c - '0'; if (c >= 'a' && c <= 'f') return c - 'a' + 10; if (c >= 'A' && c <= 'F') return c - 'A' + 10; return -1; }
    }

    public class PdfRun { public double X, X2, Y, Size; public string T; }
    public class PdfToken { public double X, X2; public string T; }
    public class PdfLine { public double Y; public List<PdfToken> Tokens = new List<PdfToken>(); public string Text; }
    public class PdfPage { public int Index; public List<PdfLine> Lines = new List<PdfLine>(); public string Text; }

    class FontInfo
    {
        public int CodeLen = 1; public Dictionary<int, string> Uni; public Dictionary<int, double> W = new Dictionary<int, double>(); public double DW = 500; public string[] Enc;
    }

    public class PdfDoc
    {
        public readonly Dictionary<int, PObj> Objs = new Dictionary<int, PObj>();
        readonly byte[] data; readonly string latin;
        byte[] fileKey; int keyLen; bool aes, aes256, encrypted, strmIdentity; int encObj = -1;
        public string Warning;

        public PdfDoc(byte[] d)
        {
            data = d; latin = Encoding.GetEncoding(28591).GetString(d);
            Scan();
            SetupCrypt();
            ExpandObjStm();
        }

        // ---------------- object scan (works without a valid xref table)
        void Scan()
        {
            foreach (Match m in Regex.Matches(latin, @"(?<![0-9])(\d{1,7})\s+(\d{1,5})\s+obj\b"))
            {
                int num = int.Parse(m.Groups[1].Value), gen = int.Parse(m.Groups[2].Value);
                int start = m.Index + m.Length;
                try
                {
                    var t = new PTok(data, start, data.Length);
                    var val = t.Next();
                    var o = new PObj { Num = num, Gen = gen, Val = val };
                    t.SkipWs();
                    if (t.P + 6 <= data.Length && latin.Substring(t.P, 6) == "stream")
                    {
                        int s = t.P + 6; if (s < data.Length && data[s] == 13) s++; if (s < data.Length && data[s] == 10) s++;
                        o.IsStream = true; o.SStart = s;
                        int fallback = latin.IndexOf("endstream", s, StringComparison.Ordinal);
                        if (fallback < 0) fallback = data.Length;
                        int len = -1; var dict = val as Dictionary<string, object>;
                        if (dict != null && dict.ContainsKey("Length") && dict["Length"] is double) len = (int)(double)dict["Length"];
                        if (len >= 0 && s + len <= data.Length && latin.IndexOf("endstream", s + len, Math.Min(40, data.Length - s - len), StringComparison.Ordinal) >= 0) o.SLen = len;
                        else { int e = fallback; while (e > s && (data[e - 1] == 10 || data[e - 1] == 13)) e--; o.SLen = e - s; }
                    }
                    Objs[num] = o; // later definitions (incremental updates) win
                }
                catch { }
            }
        }

        public object R(object o) { var r = o as PRef; if (r == null) return o; PObj x; return Objs.TryGetValue(r.Num, out x) ? x.Val : null; }
        public Dictionary<string, object> RD(object o) { return R(o) as Dictionary<string, object>; }
        static string Name(object o) { var n = o as PName; return n == null ? null : n.N; }
        static double Num(object o, double def) { return o is double ? (double)o : def; }

        // ---------------- encryption (standard security handler, empty user password)
        static readonly byte[] Pad = { 0x28, 0xBF, 0x4E, 0x5E, 0x4E, 0x75, 0x8A, 0x41, 0x64, 0x00, 0x4E, 0x56, 0xFF, 0xFA, 0x01, 0x08, 0x2E, 0x2E, 0x00, 0xB6, 0xD0, 0x68, 0x3E, 0x80, 0x2F, 0x0C, 0xA9, 0xFE, 0x64, 0x53, 0x69, 0x7A };
        Dictionary<string, object> Trailer()
        {
            Dictionary<string, object> best = null;
            foreach (Match m in Regex.Matches(latin, @"trailer\s*<<"))
            {
                try { var t = new PTok(data, m.Index + 7, data.Length); var d = t.Next() as Dictionary<string, object>; if (d != null && (best == null || d.ContainsKey("Encrypt") || d.ContainsKey("Root"))) best = d; } catch { }
            }
            foreach (var o in Objs.Values)
            {
                var d = o.Dict; if (d == null) continue;
                if (Name(d.ContainsKey("Type") ? d["Type"] : null) == "XRef" && (best == null || d.ContainsKey("Encrypt"))) best = d;
            }
            return best;
        }
        void SetupCrypt()
        {
            var tr = Trailer(); if (tr == null || !tr.ContainsKey("Encrypt")) return;
            var er = tr["Encrypt"] as PRef; if (er != null) encObj = er.Num;
            var e = RD(tr["Encrypt"]); if (e == null) return;
            encrypted = true;
            int v = (int)Num(e.ContainsKey("V") ? e["V"] : null, 0), rv = (int)Num(e.ContainsKey("R") ? e["R"] : null, 0);
            byte[] O = e.ContainsKey("O") ? ((PStr)e["O"]).B : new byte[0];
            byte[] Uu = e.ContainsKey("U") ? ((PStr)e["U"]).B : new byte[0];
            int P = (int)(long)Num(e.ContainsKey("P") ? e["P"] : null, 0);
            byte[] id0 = new byte[0];
            var ids = R(tr.ContainsKey("ID") ? tr["ID"] : null) as List<object>; if (ids != null && ids.Count > 0 && ids[0] is PStr) id0 = ((PStr)ids[0]).B;
            string cfm = null;
            var cf = RD(e.ContainsKey("CF") ? e["CF"] : null);
            string stmf = Name(e.ContainsKey("StmF") ? e["StmF"] : null);
            if (stmf == "Identity") strmIdentity = true;
            if (cf != null && stmf != null && cf.ContainsKey(stmf)) cfm = Name(RD(cf[stmf]).ContainsKey("CFM") ? RD(cf[stmf])["CFM"] : null);
            if (v >= 5)
            {
                aes = true; aes256 = true;
                byte[] salt = Uu.Skip(40).Take(8).ToArray();
                byte[] k = rv >= 6 ? Hash2B(new byte[0], salt, new byte[0]) : SHA256.Create().ComputeHash(salt);
                byte[] UE = ((PStr)e["UE"]).B;
                fileKey = AesRaw(k, new byte[16], UE, false); keyLen = 32;
                return;
            }
            aes = cfm == "AESV2";
            keyLen = rv == 2 ? 5 : (int)Num(e.ContainsKey("Length") ? e["Length"] : null, 40) / 8;
            using (var md5 = MD5.Create())
            {
                var ms = new MemoryStream();
                ms.Write(Pad, 0, 32); ms.Write(O, 0, Math.Min(32, O.Length)); ms.Write(BitConverter.GetBytes(P), 0, 4); ms.Write(id0, 0, id0.Length);
                bool encMeta = !(e.ContainsKey("EncryptMetadata") && e["EncryptMetadata"] is bool && !(bool)e["EncryptMetadata"]);
                if (rv >= 4 && !encMeta) ms.Write(new byte[] { 255, 255, 255, 255 }, 0, 4);
                byte[] h = md5.ComputeHash(ms.ToArray());
                if (rv >= 3) for (int i = 0; i < 50; i++) h = md5.ComputeHash(h.Take(keyLen).ToArray());
                fileKey = h.Take(keyLen).ToArray();
            }
        }
        static byte[] Hash2B(byte[] pwd, byte[] salt, byte[] udata)
        {
            byte[] K = SHA256.Create().ComputeHash(pwd.Concat(salt).Concat(udata).ToArray());
            int round = 0;
            while (true)
            {
                var one = pwd.Concat(K).Concat(udata).ToArray();
                var K1 = new byte[one.Length * 64]; for (int i = 0; i < 64; i++) Buffer.BlockCopy(one, 0, K1, i * one.Length, one.Length);
                byte[] E;
                using (var a = Aes.Create()) { a.Mode = CipherMode.CBC; a.Padding = PaddingMode.None; a.Key = K.Take(16).ToArray(); a.IV = K.Skip(16).Take(16).ToArray(); E = a.CreateEncryptor().TransformFinalBlock(K1, 0, K1.Length); }
                int sum = 0; for (int i = 0; i < 16; i++) sum += E[i];
                switch (sum % 3) { case 0: K = SHA256.Create().ComputeHash(E); break; case 1: K = SHA384.Create().ComputeHash(E); break; default: K = SHA512.Create().ComputeHash(E); break; }
                round++;
                if (round >= 64 && E[E.Length - 1] <= round - 32) break;
                if (round > 1000) break;
            }
            return K.Take(32).ToArray();
        }
        static byte[] AesRaw(byte[] key, byte[] iv, byte[] data, bool padded)
        {
            using (var a = Aes.Create()) { a.Mode = CipherMode.CBC; a.Padding = padded ? PaddingMode.PKCS7 : PaddingMode.None; a.Key = key; a.IV = iv; return a.CreateDecryptor().TransformFinalBlock(data, 0, data.Length); }
        }
        byte[] Decrypt(byte[] d, int num, int gen)
        {
            if (!encrypted || fileKey == null || d.Length == 0) return d;
            try
            {
                byte[] k = fileKey;
                if (!aes256)
                {
                    var ms = new MemoryStream(); ms.Write(fileKey, 0, fileKey.Length);
                    ms.WriteByte((byte)num); ms.WriteByte((byte)(num >> 8)); ms.WriteByte((byte)(num >> 16)); ms.WriteByte((byte)gen); ms.WriteByte((byte)(gen >> 8));
                    if (aes) ms.Write(new byte[] { 0x73, 0x41, 0x6C, 0x54 }, 0, 4);
                    using (var md5 = MD5.Create()) k = md5.ComputeHash(ms.ToArray()).Take(Math.Min(fileKey.Length + 5, 16)).ToArray();
                }
                if (aes)
                {
                    if (d.Length < 32) return d;
                    return AesRaw(k, d.Take(16).ToArray(), d.Skip(16).ToArray(), true);
                }
                return Rc4(k, d);
            }
            catch { return d; }
        }
        static byte[] Rc4(byte[] key, byte[] d)
        {
            var s = new byte[256]; for (int i = 0; i < 256; i++) s[i] = (byte)i;
            for (int i = 0, j = 0; i < 256; i++) { j = (j + s[i] + key[i % key.Length]) & 255; var t = s[i]; s[i] = s[j]; s[j] = t; }
            var o = new byte[d.Length];
            for (int n = 0, i = 0, j = 0; n < d.Length; n++) { i = (i + 1) & 255; j = (j + s[i]) & 255; var t = s[i]; s[i] = s[j]; s[j] = t; o[n] = (byte)(d[n] ^ s[(s[i] + s[j]) & 255]); }
            return o;
        }
        public string DecodeStr(PStr s, int num, int gen) { return null; }

        // ---------------- streams
        public byte[] Stream(PObj o)
        {
            if (o == null || !o.IsStream) return null;
            byte[] raw;
            if (o.Inline != null) raw = o.Inline;
            else { raw = new byte[Math.Max(0, o.SLen)]; Buffer.BlockCopy(data, o.SStart, raw, 0, raw.Length); }
            var d = o.Dict;
            bool isXref = d != null && Name(d.ContainsKey("Type") ? d["Type"] : null) == "XRef";
            if (encrypted && !isXref && !strmIdentity && o.Num != encObj && !o.FromObjStm) raw = Decrypt(raw, o.Num, o.Gen);
            object f = d != null && d.ContainsKey("Filter") ? R(d["Filter"]) : null;
            object dp = d != null && d.ContainsKey("DecodeParms") ? R(d["DecodeParms"]) : null;
            var filters = new List<string>(); var parms = new List<object>();
            if (f is PName) { filters.Add(((PName)f).N); parms.Add(dp); }
            else if (f is List<object>) { var fl = (List<object>)f; for (int i = 0; i < fl.Count; i++) { filters.Add(Name(R(fl[i]))); parms.Add(dp is List<object> && ((List<object>)dp).Count > i ? R(((List<object>)dp)[i]) : null); } }
            for (int i = 0; i < filters.Count; i++)
            {
                string fn = filters[i];
                if (fn == "FlateDecode" || fn == "Fl") raw = Predict(Inflate(raw), parms[i] as Dictionary<string, object>);
                else if (fn == "ASCIIHexDecode" || fn == "AHx") raw = AHx(raw);
                else if (fn == "ASCII85Decode" || fn == "A85") raw = A85(raw);
                else return null; // images or unsupported
            }
            return raw;
        }
        static byte[] Inflate(byte[] z)
        {
            var outp = new MemoryStream();
            int start = (z.Length > 2 && (z[0] & 0x0F) == 8) ? 2 : 0;
            try { using (var ds = new DeflateStream(new MemoryStream(z, start, z.Length - start), CompressionMode.Decompress)) { var buf = new byte[65536]; int n; while ((n = ds.Read(buf, 0, buf.Length)) > 0) outp.Write(buf, 0, n); } }
            catch { }
            return outp.ToArray();
        }
        static byte[] Predict(byte[] d, Dictionary<string, object> p)
        {
            if (p == null || !p.ContainsKey("Predictor")) return d;
            int pred = (int)(double)p["Predictor"]; if (pred < 10) return d;
            int cols = p.ContainsKey("Columns") ? (int)(double)p["Columns"] : 1, colors = p.ContainsKey("Colors") ? (int)(double)p["Colors"] : 1, bpc = p.ContainsKey("BitsPerComponent") ? (int)(double)p["BitsPerComponent"] : 8;
            int bpp = Math.Max(1, colors * bpc / 8), row = (cols * colors * bpc + 7) / 8;
            var outp = new MemoryStream(); var prev = new byte[row];
            for (int i = 0; i + row < d.Length + 1 && i < d.Length; i += row + 1)
            {
                int type = d[i]; var cur = new byte[row];
                for (int j = 0; j < row && i + 1 + j < d.Length; j++)
                {
                    int x = d[i + 1 + j], a = j >= bpp ? cur[j - bpp] : 0, b = prev[j], c = j >= bpp ? prev[j - bpp] : 0;
                    switch (type) { case 1: x += a; break; case 2: x += b; break; case 3: x += (a + b) / 2; break; case 4: int pp = a + b - c, pa = Math.Abs(pp - a), pb = Math.Abs(pp - b), pc = Math.Abs(pp - c); x += (pa <= pb && pa <= pc) ? a : (pb <= pc ? b : c); break; }
                    cur[j] = (byte)x;
                }
                outp.Write(cur, 0, row); prev = cur;
            }
            return outp.ToArray();
        }
        static byte[] AHx(byte[] d) { var t = new PTok(Encoding.ASCII.GetBytes("<" + Encoding.ASCII.GetString(d).Replace(">", "") + ">"), 0, d.Length + 2).Next() as PStr; return t == null ? new byte[0] : t.B; }
        static byte[] A85(byte[] d)
        {
            var o = new MemoryStream(); uint acc = 0; int n = 0;
            foreach (byte c in d)
            {
                if (c == '~') break; if (c <= 32) continue;
                if (c == 'z' && n == 0) { o.Write(new byte[4], 0, 4); continue; }
                acc = acc * 85 + (uint)(c - 33); n++;
                if (n == 5) { o.WriteByte((byte)(acc >> 24)); o.WriteByte((byte)(acc >> 16)); o.WriteByte((byte)(acc >> 8)); o.WriteByte((byte)acc); acc = 0; n = 0; }
            }
            if (n > 0) { for (int i = n; i < 5; i++) acc = acc * 85 + 84; for (int i = 0; i < n - 1; i++) o.WriteByte((byte)(acc >> (24 - 8 * i))); }
            return o.ToArray();
        }

        void ExpandObjStm()
        {
            // resolve indirect /Length first
            foreach (var o in Objs.Values.ToList())
            {
                if (!o.IsStream || o.Dict == null) continue;
                var lr = o.Dict.ContainsKey("Length") ? o.Dict["Length"] as PRef : null;
                if (lr != null) { var lv = R(lr); if (lv is double) { int len = (int)(double)lv; if (o.SStart + len <= data.Length) o.SLen = len; } }
            }
            foreach (var o in Objs.Values.ToList())
            {
                if (!o.IsStream || o.Dict == null || Name(o.Dict.ContainsKey("Type") ? o.Dict["Type"] : null) != "ObjStm") continue;
                try
                {
                    var s = Stream(o); if (s == null) continue;
                    int n = (int)Num(o.Dict["N"], 0), first = (int)Num(o.Dict["First"], 0);
                    var t = new PTok(s, 0, first); var pairs = new List<int[]>();
                    for (int i = 0; i < n; i++) { var a = t.Next(); var b = t.Next(); if (!(a is double) || !(b is double)) break; pairs.Add(new[] { (int)(double)a, (int)(double)b }); }
                    for (int i = 0; i < pairs.Count; i++)
                    {
                        if (Objs.ContainsKey(pairs[i][0]) && !Objs[pairs[i][0]].FromObjStm) continue;
                        int st = first + pairs[i][1], en = i + 1 < pairs.Count ? first + pairs[i + 1][1] : s.Length;
                        var v = new PTok(s, st, en).Next();
                        Objs[pairs[i][0]] = new PObj { Num = pairs[i][0], Val = v, FromObjStm = true };
                    }
                }
                catch { }
            }
        }

        // ---------------- pages
        public List<Dictionary<string, object>> PageDicts()
        {
            var res = new List<Dictionary<string, object>>();
            Dictionary<string, object> root = null;
            var tr = Trailer(); if (tr != null && tr.ContainsKey("Root")) root = RD(tr["Root"]);
            if (root == null) foreach (var o in Objs.Values) { var d = o.Dict; if (d != null && Name(d.ContainsKey("Type") ? d["Type"] : null) == "Catalog") { root = d; } }
            if (root != null && root.ContainsKey("Pages")) Walk(RD(root["Pages"]), null, res, 0);
            if (res.Count == 0)
                foreach (var o in Objs.Values.OrderBy(x => x.Num)) { var d = o.Dict; if (d != null && Name(d.ContainsKey("Type") ? d["Type"] : null) == "Page") res.Add(d); }
            return res;
        }
        void Walk(Dictionary<string, object> node, object inheritedRes, List<Dictionary<string, object>> res, int depth)
        {
            if (node == null || depth > 40) return;
            object rs = node.ContainsKey("Resources") ? node["Resources"] : inheritedRes;
            if (node.ContainsKey("Kids"))
            {
                foreach (var k in (R(node["Kids"]) as List<object>) ?? new List<object>()) Walk(RD(k), rs, res, depth + 1);
            }
            else { if (!node.ContainsKey("Resources") && rs != null) node["Resources"] = rs; res.Add(node); }
        }

        public List<PdfPage> Pages()
        {
            var pages = new List<PdfPage>(); int idx = 0;
            foreach (var pd in PageDicts())
            {
                idx++;
                var runs = new List<PdfRun>();
                try
                {
                    var content = new MemoryStream();
                    object c = pd.ContainsKey("Contents") ? pd["Contents"] : null;
                    var list = R(c) as List<object>;
                    if (list != null) foreach (var x in list) { var s = StreamOf(x); if (s != null) { content.Write(s, 0, s.Length); content.WriteByte(10); } }
                    else { var s = StreamOf(c); if (s != null) content.Write(s, 0, s.Length); }
                    Interpret(content.ToArray(), RD(pd.ContainsKey("Resources") ? pd["Resources"] : null), new double[] { 1, 0, 0, 1, 0, 0 }, runs, 0);
                }
                catch (Exception e) { Warning = "page " + idx + ": " + e.Message; }
                pages.Add(BuildPage(idx, runs));
            }
            return pages;
        }
        byte[] StreamOf(object refOrObj)
        {
            var r = refOrObj as PRef; if (r == null) return null;
            PObj o; return Objs.TryGetValue(r.Num, out o) ? Stream(o) : null;
        }

        // ---------------- fonts
        readonly Dictionary<object, FontInfo> fontCache = new Dictionary<object, FontInfo>();
        FontInfo Font(object fref)
        {
            object key = fref is PRef ? (object)((PRef)fref).Num : fref;
            FontInfo fi; if (key != null && fontCache.TryGetValue(key, out fi)) return fi;
            fi = new FontInfo();
            var f = RD(fref);
            if (f != null)
            {
                string sub = Name(f.ContainsKey("Subtype") ? f["Subtype"] : null);
                if (sub == "Type0")
                {
                    fi.CodeLen = 2;
                    var desc = R(f.ContainsKey("DescendantFonts") ? f["DescendantFonts"] : null) as List<object>;
                    var df = desc != null && desc.Count > 0 ? RD(desc[0]) : null;
                    if (df != null)
                    {
                        fi.DW = Num(df.ContainsKey("DW") ? df["DW"] : null, 1000);
                        var w = R(df.ContainsKey("W") ? df["W"] : null) as List<object>;
                        if (w != null)
                            for (int i = 0; i < w.Count;)
                            {
                                double a = Num(R(w[i]), -1); if (i + 1 >= w.Count) break;
                                var arr = R(w[i + 1]) as List<object>;
                                if (arr != null) { for (int j = 0; j < arr.Count; j++) fi.W[(int)a + j] = Num(R(arr[j]), fi.DW); i += 2; }
                                else { if (i + 2 >= w.Count) break; double b = Num(R(w[i + 1]), a), ww = Num(R(w[i + 2]), fi.DW); for (int k = (int)a; k <= (int)b && k - (int)a < 70000; k++) fi.W[k] = ww; i += 3; }
                            }
                    }
                }
                else
                {
                    int fc = (int)Num(R(f.ContainsKey("FirstChar") ? f["FirstChar"] : null), 0);
                    var ws = R(f.ContainsKey("Widths") ? f["Widths"] : null) as List<object>;
                    if (ws != null) for (int i = 0; i < ws.Count; i++) fi.W[fc + i] = Num(R(ws[i]), 500);
                    fi.Enc = BaseEnc(); var enc = R(f.ContainsKey("Encoding") ? f["Encoding"] : null);
                    var ed = enc as Dictionary<string, object>;
                    if (ed != null && ed.ContainsKey("Differences"))
                    {
                        int code = 0;
                        foreach (var x in (R(ed["Differences"]) as List<object>) ?? new List<object>())
                        {
                            if (x is double) code = (int)(double)x;
                            else if (x is PName) { if (code >= 0 && code < 256) fi.Enc[code] = Glyph(((PName)x).N); code++; }
                        }
                    }
                }
                if (f.ContainsKey("ToUnicode")) { var tu = StreamOf(f["ToUnicode"]); if (tu != null) ParseCMap(Encoding.GetEncoding(28591).GetString(tu), fi); }
            }
            if (key != null) fontCache[key] = fi;
            return fi;
        }
        static string[] BaseEnc()
        {
            var e = new string[256];
            for (int i = 0; i < 256; i++) e[i] = ((char)i).ToString();
            string w = "€\u0081‚ƒ„…†‡ˆ‰Š‹Œ\u008DŽ\u008F\u0090‘’“”•–—˜™š›œ\u009DžŸ";
            for (int i = 0; i < 32; i++) e[0x80 + i] = w[i].ToString();
            return e;
        }
        static string Glyph(string n)
        {
            if (n.Length == 1) return n;
            switch (n)
            {
                case "space": return " "; case "comma": return ","; case "period": return "."; case "hyphen": case "minus": return "-"; case "parenleft": return "("; case "parenright": return ")";
                case "zero": return "0"; case "one": return "1"; case "two": return "2"; case "three": return "3"; case "four": return "4"; case "five": return "5"; case "six": return "6"; case "seven": return "7"; case "eight": return "8"; case "nine": return "9";
                case "colon": return ":"; case "semicolon": return ";"; case "slash": return "/"; case "percent": return "%"; case "ampersand": return "&"; case "quoteright": case "quotesingle": return "'"; case "quoteleft": return "'";
                case "quotedblleft": case "quotedblright": case "quotedbl": return "\""; case "endash": return "–"; case "emdash": return "—"; case "dollar": return "$"; case "at": return "@"; case "asterisk": return "*"; case "plus": return "+"; case "equal": return "=";
                case "bracketleft": return "["; case "bracketright": return "]"; case "underscore": return "_"; case "bullet": return "•"; case "exclam": return "!"; case "question": return "?"; case "numbersign": return "#";
            }
            var m = Regex.Match(n, "^uni([0-9A-Fa-f]{4})"); if (m.Success) return ((char)Convert.ToInt32(m.Groups[1].Value, 16)).ToString();
            return "?";
        }
        static void ParseCMap(string s, FontInfo fi)
        {
            fi.Uni = new Dictionary<int, string>();
            var cs = Regex.Match(s, @"begincodespacerange\s*<([0-9A-Fa-f]+)>");
            if (cs.Success) fi.CodeLen = Math.Max(1, cs.Groups[1].Value.Length / 2);
            foreach (Match blk in Regex.Matches(s, @"beginbfchar([\s\S]*?)endbfchar"))
                foreach (Match m in Regex.Matches(blk.Groups[1].Value, @"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>"))
                    fi.Uni[Convert.ToInt32(m.Groups[1].Value, 16)] = Utf16(m.Groups[2].Value);
            foreach (Match blk in Regex.Matches(s, @"beginbfrange([\s\S]*?)endbfrange"))
                foreach (Match m in Regex.Matches(blk.Groups[1].Value, @"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]*>|\[[^\]]*\])"))
                {
                    int lo = Convert.ToInt32(m.Groups[1].Value, 16), hi = Convert.ToInt32(m.Groups[2].Value, 16);
                    string dst = m.Groups[3].Value;
                    if (hi - lo > 65535) continue;
                    if (dst.StartsWith("["))
                    {
                        var items = Regex.Matches(dst, "<([0-9A-Fa-f]*)>"); for (int i = 0; i < items.Count && lo + i <= hi; i++) fi.Uni[lo + i] = Utf16(items[i].Groups[1].Value);
                    }
                    else
                    {
                        string hex = dst.Trim('<', '>'); if (hex.Length == 0) continue;
                        string baseStr = Utf16(hex);
                        for (int c = lo; c <= hi; c++)
                        {
                            int off = c - lo; if (baseStr.Length == 0) break;
                            fi.Uni[c] = baseStr.Substring(0, baseStr.Length - 1) + (char)(baseStr[baseStr.Length - 1] + off);
                        }
                    }
                }
        }
        static string Utf16(string hex)
        {
            if (hex.Length % 4 != 0) { hex = hex.PadLeft((hex.Length + 3) / 4 * 4, '0'); }
            var sb = new StringBuilder();
            for (int i = 0; i + 4 <= hex.Length; i += 4) sb.Append((char)Convert.ToInt32(hex.Substring(i, 4), 16));
            return sb.ToString();
        }

        // ---------------- content stream interpretation
        static double[] Mul(double[] a, double[] b) // a x b (PDF row-vector convention)
        {
            return new[] { a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3], a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3], a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5] };
        }
        void Interpret(byte[] content, Dictionary<string, object> res, double[] ctm0, List<PdfRun> runs, int depth)
        {
            if (content == null || depth > 4) return;
            var fonts = res != null ? RD(res.ContainsKey("Font") ? res["Font"] : null) : null;
            var xobj = res != null ? RD(res.ContainsKey("XObject") ? res["XObject"] : null) : null;
            var ops = new List<object>();
            var t = new PTok(content, 0, content.Length);
            double[] ctm = (double[])ctm0.Clone(); var stack = new Stack<double[]>();
            double[] tm = { 1, 0, 0, 1, 0, 0 }, tlm = { 1, 0, 0, 1, 0, 0 };
            FontInfo font = new FontInfo(); double fs = 10, tc = 0, tw = 0, th = 1, tl = 0, rise = 0;
            var textStack = new Stack<object[]>();
            int guard = 0;
            while (!t.Eof && guard++ < 5000000)
            {
                var o = t.Next();
                var op = o as POp;
                if (op == null) { if (o is PEnd) continue; ops.Add(o); continue; }
                string k = op.Op;
                switch (k)
                {
                    case "q": stack.Push((double[])ctm.Clone()); textStack.Push(new object[] { font, fs, tc, tw, th, tl, rise }); break;
                    case "Q": if (stack.Count > 0) ctm = stack.Pop(); if (textStack.Count > 0) { var ts = textStack.Pop(); font = (FontInfo)ts[0]; fs = (double)ts[1]; tc = (double)ts[2]; tw = (double)ts[3]; th = (double)ts[4]; tl = (double)ts[5]; rise = (double)ts[6]; } break;
                    case "cm": if (ops.Count >= 6) ctm = Mul(Nums(ops, 6), ctm); break;
                    case "BT": tm = new double[] { 1, 0, 0, 1, 0, 0 }; tlm = (double[])tm.Clone(); break;
                    case "Tf": if (ops.Count >= 2) { var fn = ops[ops.Count - 2] as PName; fs = Num(ops[ops.Count - 1], fs); if (fn != null && fonts != null && fonts.ContainsKey(fn.N)) font = Font(fonts[fn.N]); } break;
                    case "Tc": if (ops.Count >= 1) tc = Num(ops[ops.Count - 1], 0); break;
                    case "Tw": if (ops.Count >= 1) tw = Num(ops[ops.Count - 1], 0); break;
                    case "Tz": if (ops.Count >= 1) th = Num(ops[ops.Count - 1], 100) / 100.0; break;
                    case "TL": if (ops.Count >= 1) tl = Num(ops[ops.Count - 1], 0); break;
                    case "Ts": if (ops.Count >= 1) rise = Num(ops[ops.Count - 1], 0); break;
                    case "Td": if (ops.Count >= 2) { var n = Nums(ops, 2); tlm = Mul(new[] { 1, 0, 0, 1, n[0], n[1] }, tlm); tm = (double[])tlm.Clone(); } break;
                    case "TD": if (ops.Count >= 2) { var n = Nums(ops, 2); tl = -n[1]; tlm = Mul(new[] { 1, 0, 0, 1, n[0], n[1] }, tlm); tm = (double[])tlm.Clone(); } break;
                    case "Tm": if (ops.Count >= 6) { tlm = Nums(ops, 6); tm = (double[])tlm.Clone(); } break;
                    case "T*": tlm = Mul(new double[] { 1, 0, 0, 1, 0, -tl }, tlm); tm = (double[])tlm.Clone(); break;
                    case "Tj": if (ops.Count >= 1 && ops[ops.Count - 1] is PStr) Show(((PStr)ops[ops.Count - 1]).B, ref tm, ctm, font, fs, tc, tw, th, rise, runs); break;
                    case "'": tlm = Mul(new double[] { 1, 0, 0, 1, 0, -tl }, tlm); tm = (double[])tlm.Clone(); if (ops.Count >= 1 && ops[ops.Count - 1] is PStr) Show(((PStr)ops[ops.Count - 1]).B, ref tm, ctm, font, fs, tc, tw, th, rise, runs); break;
                    case "\"": if (ops.Count >= 3) { tw = Num(ops[ops.Count - 3], tw); tc = Num(ops[ops.Count - 2], tc); } tlm = Mul(new double[] { 1, 0, 0, 1, 0, -tl }, tlm); tm = (double[])tlm.Clone(); if (ops.Count >= 1 && ops[ops.Count - 1] is PStr) Show(((PStr)ops[ops.Count - 1]).B, ref tm, ctm, font, fs, tc, tw, th, rise, runs); break;
                    case "TJ":
                        if (ops.Count >= 1 && ops[ops.Count - 1] is List<object>)
                            foreach (var el in (List<object>)ops[ops.Count - 1])
                            {
                                if (el is PStr) Show(((PStr)el).B, ref tm, ctm, font, fs, tc, tw, th, rise, runs);
                                else if (el is double)
                                {
                                    double adj = -(double)el / 1000.0 * fs * th;
                                    tm = Mul(new double[] { 1, 0, 0, 1, adj, 0 }, tm);
                                    if ((double)el < -180 && runs.Count > 0) runs[runs.Count - 1].T += "\u0001"; // explicit gap marker
                                }
                            }
                        break;
                    case "Do":
                        if (ops.Count >= 1 && xobj != null)
                        {
                            var nm = ops[ops.Count - 1] as PName;
                            if (nm != null && xobj.ContainsKey(nm.N))
                            {
                                var r = xobj[nm.N] as PRef; PObj xo;
                                if (r != null && Objs.TryGetValue(r.Num, out xo) && xo.Dict != null && Name(xo.Dict.ContainsKey("Subtype") ? xo.Dict["Subtype"] : null) == "Form")
                                {
                                    var mtx = R(xo.Dict.ContainsKey("Matrix") ? xo.Dict["Matrix"] : null) as List<object>;
                                    double[] m2 = mtx != null && mtx.Count == 6 ? mtx.Select(x => Num(R(x), 0)).ToArray() : new double[] { 1, 0, 0, 1, 0, 0 };
                                    var fres = RD(xo.Dict.ContainsKey("Resources") ? xo.Dict["Resources"] : null) ?? res;
                                    Interpret(Stream(xo), fres, Mul(m2, ctm), runs, depth + 1);
                                }
                            }
                        }
                        break;
                    case "BI":
                        // skip inline image data up to EI
                        { int p = t.P; int ei = IndexOf(content, "EI", p); while (ei > 0 && !(ei + 2 >= content.Length || content[ei + 2] <= 32)) ei = IndexOf(content, "EI", ei + 2); t.P = ei < 0 ? content.Length : ei + 2; }
                        break;
                }
                ops.Clear();
            }
        }
        static int IndexOf(byte[] a, string s, int from)
        {
            byte c0 = (byte)s[0], c1 = (byte)s[1];
            for (int i = Math.Max(0, from); i + 1 < a.Length; i++) if (a[i] == c0 && a[i + 1] == c1 && (i == 0 || a[i - 1] <= 32)) return i;
            return -1;
        }
        static double[] Nums(List<object> ops, int n) { var r = new double[n]; for (int i = 0; i < n; i++) r[i] = Num(ops[ops.Count - n + i], 0); return r; }

        void Show(byte[] s, ref double[] tm, double[] ctm, FontInfo f, double fs, double tc, double tw, double th, double rise, List<PdfRun> runs)
        {
            var trm = Mul(tm, ctm);
            double x0 = trm[4], y0 = trm[5] + rise;
            double scale = Math.Sqrt(trm[0] * trm[0] + trm[1] * trm[1]);
            var sb = new StringBuilder();
            int step = f.CodeLen;
            for (int i = 0; i + step <= s.Length; i += step)
            {
                int code = step == 2 ? (s[i] << 8) | s[i + 1] : s[i];
                string ch;
                if (f.Uni != null && f.Uni.ContainsKey(code)) ch = f.Uni[code];
                else if (step == 1) ch = f.Enc != null ? f.Enc[code] : ((char)code).ToString();
                else ch = "";
                sb.Append(ch);
                double w; if (!f.W.TryGetValue(code, out w)) w = f.W.Count == 0 ? (step == 2 ? f.DW : 500) : (step == 2 ? f.DW : 500);
                double tx = (w / 1000.0 * fs + tc + (step == 1 && code == 32 ? tw : 0)) * th;
                tm = Mul(new double[] { 1, 0, 0, 1, tx, 0 }, tm);
            }
            var trm2 = Mul(tm, ctm);
            string txt = sb.ToString();
            if (txt.Length == 0) return;
            runs.Add(new PdfRun { X = x0, X2 = trm2[4], Y = y0, Size = Math.Max(1, fs * scale), T = txt });
        }

        // ---------------- assemble lines / tokens
        static PdfPage BuildPage(int idx, List<PdfRun> runs)
        {
            var pg = new PdfPage { Index = idx };
            var rs = runs.Where(r => r.T.Replace("\u0001", "").Trim().Length > 0).OrderByDescending(r => r.Y).ThenBy(r => r.X).ToList();
            var lines = new List<List<PdfRun>>();
            foreach (var r in rs)
            {
                List<PdfRun> target = null;
                foreach (var l in lines.Skip(Math.Max(0, lines.Count - 3)))
                    if (Math.Abs(l[0].Y - r.Y) <= Math.Max(2.0, 0.35 * Math.Min(l[0].Size, r.Size))) { target = l; break; }
                if (target == null) { target = new List<PdfRun>(); lines.Add(target); }
                target.Add(r);
            }
            foreach (var l in lines)
            {
                var sorted = l.OrderBy(r => r.X).ToList();
                var line = new PdfLine { Y = sorted[0].Y };
                PdfToken cur = null; double prevEnd = double.MinValue; bool forceBreak = false;
                foreach (var r in sorted)
                {
                    string txt = r.T.Replace("\u0001", "");
                    double gap = r.X - prevEnd, sz = r.Size;
                    if (cur == null || forceBreak || gap > 1.2 * sz) { cur = new PdfToken { X = r.X, X2 = r.X2, T = txt.Trim() }; line.Tokens.Add(cur); }
                    else if (gap > 0.18 * sz) { cur.T = (cur.T + " " + txt.Trim()).Trim(); cur.X2 = r.X2; }
                    else { cur.T = (cur.T + txt).Trim(); cur.X2 = r.X2; }
                    prevEnd = Math.Max(prevEnd, r.X2);
                    forceBreak = r.T.EndsWith("\u0001");
                }
                // split tokens that are "label  1,234  5,678" packed in one run with multiple spaces
                var split = new List<PdfToken>();
                foreach (var tk in line.Tokens)
                {
                    var parts = Regex.Split(tk.T, @"\s{2,}");
                    if (parts.Length == 1) { split.Add(tk); continue; }
                    double w = (tk.X2 - tk.X) / Math.Max(1, tk.T.Length); double x = tk.X;
                    foreach (var p in parts) { if (p.Length > 0) split.Add(new PdfToken { X = x, X2 = x + w * p.Length, T = p }); x += w * (p.Length + 2); }
                }
                line.Tokens = split.Where(x => x.T.Length > 0).ToList();
                line.Text = string.Join("  ", line.Tokens.Select(x => x.T));
                if (line.Tokens.Count > 0) pg.Lines.Add(line);
            }
            pg.Text = string.Join("\n", pg.Lines.Select(x => x.Text));
            return pg;
        }

        public static List<PdfPage> Extract(byte[] pdf, out string warning)
        {
            var d = new PdfDoc(pdf);
            var p = d.Pages();
            warning = d.Warning;
            return p;
        }
    }
}
