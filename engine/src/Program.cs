// Dashboard builder, command line and Refresh Center window.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace ERP
{
    public static class Builder
    {
        public static string Build(Store st, Action<string> log)
        {
            var data = new Dictionary<string, object>();
            data["generatedAt"] = U.Now();
            var status = st.LoadD("status.json");
            data["status"] = status;
            var venues = new List<object>(); var listings = new Dictionary<string, object>();
            var issuerFiles = Directory.Exists(st.P("issuers")) ? Directory.GetFiles(st.P("issuers"), "*.json") : new string[0];
            var issuers = new Dictionary<string, object>();
            foreach (var f in issuerFiles)
            {
                try { var d = J.D(Json.Parse(File.ReadAllText(f, Encoding.UTF8))); if (d != null) issuers[J.S(d, "issuerId")] = d; } catch (Exception e) { if (log != null) log("skip " + f + ": " + e.Message); }
            }
            foreach (var v in Rosters.Venues)
            {
                var doc = st.LoadD("listings/" + v.Id + ".json");
                var recs = J.L(doc.ContainsKey("records") ? doc["records"] : null);
                var rows = new List<object>();
                int located = 0, extracted = 0; var seenIss = new HashSet<string>();
                foreach (var o in recs)
                {
                    var r = J.D(o); if (r == null) continue;
                    string iid = J.S(r, "issuerId");
                    rows.Add(new List<object> { J.S(r, "ticker"), J.S(r, "name"), J.S(r, "nameAr"), J.S(r, "sector"), J.S(r, "secType"), iid, J.S(r, "isin"), J.S(r, "missingSince"), J.S(r, "key"), J.S(r, "securityName") });
                    if (iid != null && seenIss.Add(iid) && issuers.ContainsKey(iid))
                    {
                        var iss = J.D(issuers[iid]);
                        if (J.L(iss.ContainsKey("facts") ? iss["facts"] : null).Count > 0) extracted++;
                        if (J.L(iss.ContainsKey("filings") ? iss["filings"] : null).Count > 0) located++;
                    }
                }
                listings[v.Id] = rows;
                string srcKey = v.Country == "US" ? (v.Id == "US-NASDAQ" ? "nasdaqtrader:nasdaqlisted" : "nasdaqtrader:otherlisted") : v.Country == "SA" ? "tadawul:search" : v.Country == "AE" ? (v.Id == "AE-ADX" ? null : "dfm:FreshSecuritiesLists") : "egx:listedstocks";
                var stt = srcKey != null && status.ContainsKey(srcKey) ? J.D(status[srcKey]) : null;
                venues.Add(J.O("id", v.Id, "country", v.Country, "name", v.Name, "short", v.Short, "source", doc.ContainsKey("source") ? doc["source"] : null,
                    "coverage", doc.ContainsKey("coverage") ? doc["coverage"] : J.O("status", "not yet checked"), "counts", doc.ContainsKey("counts") ? doc["counts"] : null,
                    "retrievedAt", J.S(doc, "retrievedAt"), "sourceTimestamp", J.S(doc, "sourceTimestamp"), "warning", J.S(doc, "warning"),
                    "status", stt, "issuersWithReports", located, "issuersWithFigures", extracted, "listings", rows.Count(x => ((List<object>)x)[7] == null)));
            }
            data["venues"] = venues; data["listings"] = listings; data["issuers"] = issuers;
            // run history (latest 60)
            var runs = new List<object>();
            var rp = st.P("runs.jsonl");
            if (File.Exists(rp)) foreach (var line in File.ReadAllLines(rp, Encoding.UTF8).Reverse().Take(60)) { try { runs.Add(Json.Parse(line)); } catch { } }
            data["runs"] = runs;
            data["tracked"] = J.L(st.Config("tracked.json").ContainsKey("issuers") ? st.Config("tracked.json")["issuers"] : null);
            data["registered"] = st.Config("issuer-sources.json");
            var snap = st.Load("snapshot/stc-mobily.json");
            string tpl = File.ReadAllText(Path.Combine(st.Root, "engine", "dashboard.template.html"), Encoding.UTF8);
            string html = tpl.Replace("/*__DATA__*/null", Json.Write(data, false)).Replace("/*__SNAP__*/null", snap == null ? "null" : Json.Write(snap, false));
            string outp = Path.Combine(st.Root, "START-HERE.html");
            U.WriteAtomic(outp, html);
            if (log != null) log("Dashboard rebuilt: START-HERE.html (" + (html.Length / 1024) + " KB)");
            return outp;
        }
    }

    public static class Ops
    {
        public static void Markets(Store st, IEnumerable<string> countries, Action<string> log)
        {
            var list = countries.ToList();
            var run = new Run(st, "refresh company lists", string.Join(",", list), log);
            foreach (var c in list) { try { Rosters.Refresh(st, run, c); } catch (Exception e) { run.Log("Unexpected error for " + c + ": " + e.Message); } }
            run.Save(); Builder.Build(st, log);
        }
        public static void Companies(Store st, IEnumerable<string> ids, string label, Action<string> log)
        {
            var list = ids.ToList();
            var run = new Run(st, "check for new financials", label ?? string.Join(",", list), log);
            foreach (var id in list) { try { Extractor.Check(st, run, id); } catch (Exception e) { run.Log("Unexpected error for " + id + ": " + e.Message); } }
            run.Save(); Builder.Build(st, log);
        }
        public static List<string> Tracked(Store st)
        {
            return J.L(st.Config("tracked.json").ContainsKey("issuers") ? st.Config("tracked.json")["issuers"] : null).Select(x => Convert.ToString(x)).ToList();
        }
        public static string FindRoot()
        {
            var d = new DirectoryInfo(AppDomain.CurrentDomain.BaseDirectory);
            while (d != null) { if (Directory.Exists(Path.Combine(d.FullName, "engine")) && Directory.Exists(Path.Combine(d.FullName, "config"))) return d.FullName; d = d.Parent; }
            return Directory.GetCurrentDirectory();
        }
    }

    public static class Program
    {
        [STAThread]
        public static int Main(string[] args)
        {
            string root = Ops.FindRoot();
            var st = new Store(root);
            try { var s = st.Config("settings.json"); if (J.S(s, "secUserAgent") != null) Http.SecUA = J.S(s, "secUserAgent"); } catch { }
            if (args.Length == 0) { Application.EnableVisualStyles(); Application.Run(new RefreshCenter(st)); return 0; }
            Action<string> log = s => { try { Console.WriteLine(s); } catch { } };
            string cmd = args[0].ToLowerInvariant();
            try
            {
                if (cmd == "markets") Ops.Markets(st, args.Length > 1 ? args[1].Split(',') : Rosters.Countries, log);
                else if (cmd == "company") Ops.Companies(st, args.Skip(1), null, log);
                else if (cmd == "tracked") Ops.Companies(st, Ops.Tracked(st), "all tracked companies", log);
                else if (cmd == "all") { Ops.Markets(st, Rosters.Countries, log); Ops.Companies(st, Ops.Tracked(st), "all tracked companies", log); }
                else if (cmd == "build") Builder.Build(st, log);
                else if (cmd == "pdftext")
                {
                    string w; var pages = PdfDoc.Extract(File.ReadAllBytes(args[1]), out w);
                    foreach (var p in pages) { Console.WriteLine("===== page " + p.Index); Console.WriteLine(p.Text); }
                    if (w != null) Console.WriteLine("WARN " + w);
                }
                else if (cmd == "pdffind")
                {
                    string w; var pages = PdfDoc.Extract(File.ReadAllBytes(args[1]), out w);
                    var r = FsPdf.Find(pages, args.Length > 2 && args[2] == "annual");
                    Console.WriteLine("currency=" + r.Currency + " scale=" + r.Scale);
                    foreach (var h in r.Hits) Console.WriteLine(h.Metric + "\t" + h.Value + "\tm=" + h.Months + (h.Prior ? " prior" : "") + "\tp" + h.Page + "\t" + h.Label + "\t|" + h.Line);
                    foreach (var kv in r.Why) Console.WriteLine("why " + kv.Key + ": " + kv.Value);
                }
                else { log("Usage: RefreshCenter.exe [markets US,SA,AE,EG | company <issuerId> ... | tracked | all | build]"); return 2; }
                return 0;
            }
            catch (Exception e) { log("ERROR: " + e); return 1; }
        }
    }

    // ------------------------------------------------------------------ Refresh Center (Windows Forms)
    public class RefreshCenter : Form
    {
        readonly Store st;
        readonly CheckBox[] cb;
        readonly TextBox search, logBox; readonly ListBox results; readonly Button bMarkets, bCompany, bTracked, bBuild, bOpen;
        readonly Label status;
        List<string[]> index = new List<string[]>(); // [display, issuerId]

        public RefreshCenter(Store store)
        {
            st = store;
            Text = "Equity Research – Refresh Center"; Width = 900; Height = 680; StartPosition = FormStartPosition.CenterScreen; Font = new Font("Segoe UI", 9.5f);
            var title = new Label { Text = "Refresh Center", Font = new Font("Segoe UI Semibold", 15f), Left = 16, Top = 10, AutoSize = true };
            var sub = new Label { Text = "Checks the official sources, stores the results in this folder and rebuilds START-HERE.html.", Left = 18, Top = 44, AutoSize = true, ForeColor = Color.DimGray };
            var g1 = new GroupBox { Text = "1 · Refresh company lists", Left = 16, Top = 72, Width = 380, Height = 150 };
            string[] names = { "Egypt – EGX", "Saudi Arabia – Main Market + Nomu", "UAE – DFM + Nasdaq Dubai (ADX: no source)", "USA – Nasdaq, NYSE, NYSE American" };
            cb = new CheckBox[4];
            for (int i = 0; i < 4; i++) { cb[i] = new CheckBox { Text = names[i], Left = 12, Top = 22 + i * 24, Width = 350, Checked = true }; g1.Controls.Add(cb[i]); }
            bMarkets = new Button { Text = "Refresh selected company lists", Left = 12, Top = 118, Width = 230, Height = 26 };
            g1.Controls.Add(bMarkets);
            var g2 = new GroupBox { Text = "2 · Check a company for new financials", Left = 410, Top = 72, Width = 456, Height = 290 };
            search = new TextBox { Left = 12, Top = 24, Width = 430 };
            var hint = new Label { Text = "Type a ticker, name or ISIN (e.g. 7030, DU, VZ, Telecom Egypt)", Left = 12, Top = 50, AutoSize = true, ForeColor = Color.DimGray };
            results = new ListBox { Left = 12, Top = 72, Width = 430, Height = 170 };
            bCompany = new Button { Text = "Check selected company", Left = 12, Top = 250, Width = 200, Height = 28 };
            bTracked = new Button { Text = "Check all tracked companies", Left = 222, Top = 250, Width = 220, Height = 28 };
            g2.Controls.AddRange(new Control[] { search, hint, results, bCompany, bTracked });
            var g3 = new GroupBox { Text = "3 · Dashboard", Left = 16, Top = 232, Width = 380, Height = 130 };
            bBuild = new Button { Text = "Rebuild dashboard from stored data", Left = 12, Top = 26, Width = 260, Height = 28 };
            bOpen = new Button { Text = "Open START-HERE.html", Left = 12, Top = 62, Width = 260, Height = 28 };
            status = new Label { Left = 12, Top = 98, Width = 360, ForeColor = Color.DimGray, Text = "" };
            g3.Controls.AddRange(new Control[] { bBuild, bOpen, status });
            logBox = new TextBox { Left = 16, Top = 372, Width = 850, Height = 255, Multiline = true, ScrollBars = ScrollBars.Vertical, ReadOnly = true, Font = new Font("Consolas", 9f), BackColor = Color.White };
            Controls.AddRange(new Control[] { title, sub, g1, g2, g3, logBox });
            LoadIndex();
            search.TextChanged += (s, e) => Filter();
            bMarkets.Click += (s, e) => { var list = new List<string>(); string[] codes = { "EG", "SA", "AE", "US" }; for (int i = 0; i < 4; i++) if (cb[i].Checked) list.Add(codes[i]); RunJob("Refreshing company lists: " + string.Join(", ", list), log => Ops.Markets(st, list, log)); };
            bCompany.Click += (s, e) =>
            {
                if (results.SelectedIndex < 0) { MessageBox.Show("Search for a company and select it in the list first.", "Refresh Center"); return; }
                var it = shown[results.SelectedIndex]; RunJob("Checking " + it[0], log => Ops.Companies(st, new[] { it[1] }, it[0], log));
            };
            bTracked.Click += (s, e) => RunJob("Checking all tracked companies", log => Ops.Companies(st, Ops.Tracked(st), "all tracked companies", log));
            bBuild.Click += (s, e) => RunJob("Rebuilding dashboard", log => Builder.Build(st, log));
            bOpen.Click += (s, e) => { try { Process.Start(Path.Combine(st.Root, "START-HERE.html")); } catch (Exception ex) { MessageBox.Show(ex.Message); } };
            Append("Ready. Data folder: " + st.Data);
            var stt = st.LoadD("status.json");
            Append("Sources checked so far: " + stt.Count + (stt.Count == 0 ? " – start with 'Refresh selected company lists'." : ""));
        }
        List<string[]> shown = new List<string[]>();
        void LoadIndex()
        {
            index.Clear();
            foreach (var v in Rosters.Venues)
            {
                var doc = st.LoadD("listings/" + v.Id + ".json");
                foreach (var o in J.L(doc.ContainsKey("records") ? doc["records"] : null))
                {
                    var r = J.D(o); if (r == null) continue;
                    string disp = (J.S(r, "ticker") ?? J.S(r, "isin")) + " · " + J.S(r, "name") + " · " + v.Short;
                    index.Add(new[] { disp, J.S(r, "issuerId"), (disp + " " + J.S(r, "isin") + " " + J.S(r, "nameAr")).ToLowerInvariant() });
                }
            }
            foreach (var kv in st.Config("issuer-sources.json")) if (!index.Any(x => x[1] == kv.Key)) index.Add(new[] { kv.Key + " · " + J.S(J.D(kv.Value), "name"), kv.Key, (kv.Key + " " + J.S(J.D(kv.Value), "name")).ToLowerInvariant() });
            status.Text = index.Count + " listings in the local directory";
            Filter();
        }
        void Filter()
        {
            string q = search.Text.Trim().ToLowerInvariant();
            shown = (q.Length == 0 ? index.Where(x => Ops.Tracked(st).Contains(x[1])) : index.Where(x => x[2].Contains(q))).Take(200).ToList();
            results.BeginUpdate(); results.Items.Clear(); foreach (var x in shown) results.Items.Add(x[0]); results.EndUpdate();
        }
        void Append(string s)
        {
            if (InvokeRequired) { BeginInvoke(new Action<string>(Append), s); return; }
            logBox.AppendText(DateTime.Now.ToString("HH:mm:ss") + "  " + s + Environment.NewLine);
        }
        void RunJob(string title, Action<Action<string>> job)
        {
            foreach (var b in new[] { bMarkets, bCompany, bTracked, bBuild }) b.Enabled = false;
            Append("— " + title + " —");
            var th = new Thread(() =>
            {
                try { job(Append); Append("Done. Open START-HERE.html (or press F5 in an open dashboard) to see the result."); }
                catch (Exception e) { Append("ERROR: " + e.Message); }
                BeginInvoke(new Action(() => { foreach (var b in new[] { bMarkets, bCompany, bTracked, bBuild }) b.Enabled = true; LoadIndex(); }));
            });
            th.IsBackground = true; th.Start();
        }
    }
}
