// Financial extraction: source discovery, filing retrieval, figure extraction, versioned storage.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;

namespace ERP
{
    public class Extraction
    {
        public List<Dictionary<string, object>> Filings = new List<Dictionary<string, object>>();
        public List<Dictionary<string, object>> Facts = new List<Dictionary<string, object>>();
        public List<Dictionary<string, object>> Missing = new List<Dictionary<string, object>>();
        public List<Dictionary<string, object>> OriginalVersions = new List<Dictionary<string, object>>();
        public string Name, SourceLabel, SourceUrl, SourceKey, Method, Note, Currency;
    }

    public static class Metrics
    {
        public static readonly string[] Keys = { "revenue", "opProfit", "npOwners", "assets", "liabilities", "equity", "cfo", "capex" };
        public static readonly Dictionary<string, string> Label = new Dictionary<string, string> {
            {"revenue","Revenue"},{"opProfit","Operating profit"},{"npOwners","Profit attributable to owners"},{"assets","Total assets"},
            {"liabilities","Total liabilities"},{"equity","Equity attributable to owners"},{"cfo","Operating cash flow"},{"capex","Capital expenditure"} };
        public static bool Instant(string m) { return m == "assets" || m == "liabilities" || m == "equity"; }
    }

    public static class Extractor
    {
        // ================================================================ entry point: check one issuer
        public static void Check(Store st, Run run, string issuerId)
        {
            string rel = "issuers/" + U.Slug(issuerId) + ".json";
            var doc = st.LoadD(rel);
            doc["issuerId"] = issuerId;
            string country = issuerId.Substring(0, 2);
            var reg = J.D(st.Config("issuer-sources.json").ContainsKey(issuerId) ? st.Config("issuer-sources.json")[issuerId] : null);
            string key, label, url;
            Func<Extraction> job;
            if (country == "US" && !issuerId.StartsWith("US-T-")) { string cik = issuerId.Substring(3); key = "sec:" + cik; label = "SEC EDGAR filings & XBRL facts – CIK " + cik; url = "https://data.sec.gov/submissions/CIK" + cik + ".json"; job = () => Sec(st, run, cik); }
            else if (country == "SA") { string sym = issuerId.Substring(3); key = "tadawul:" + sym; label = "Saudi Exchange company profile – " + sym; url = TadawulProfile(sym); job = () => Tadawul(st, run, sym, issuerId); }
            else if (country == "AE") { string sym = issuerId.Substring(3); key = "dfm:" + sym; label = "DFM financial-report disclosures – " + sym; url = "https://www.dfm.ae/the-exchange/market-information/company/" + sym + "/reports/financial-reports"; job = () => Dfm(st, run, sym, issuerId); }
            else if (reg != null) { key = "ir:" + issuerId; label = J.S(reg, "label") ?? "Registered issuer source"; url = J.S(reg, "page"); job = () => IrPage(st, run, issuerId, reg); }
            else
            {
                run.Log("No supported financial source for " + issuerId + " (no exchange adapter and no registered issuer source).");
                doc["lastCheck"] = J.O("attemptedAt", U.Now(), "result", "no source", "error", "No repeatable financial source registered for this issuer.");
                st.Save(rel, doc); return;
            }
            var src = run.Source(key, label, url);
            src["issuerId"] = issuerId;
            var lc = J.Child(doc, "lastCheck"); lc["attemptedAt"] = J.S(src, "attemptedAt"); lc["source"] = label; lc["sourceUrl"] = url;
            try
            {
                var ex = job();
                Merge(doc, ex, src);
                if (ex.Name != null && J.S(doc, "name") == null) doc["name"] = ex.Name;
                doc["source"] = J.O("key", key, "label", label, "url", url, "method", ex.Method, "note", ex.Note);
                run.Finish(src, true, null);
                lc["result"] = J.S(src, "result"); lc["succeededAt"] = J.S(src, "finishedAt"); lc.Remove("error");
            }
            catch (Exception e)
            {
                run.Finish(src, false, e.Message);
                lc["result"] = "check failed"; lc["error"] = e.Message; // previous filings/facts kept untouched
            }
            st.Save(rel, doc);
            // keep the issuer on the tracked list so "check tracked" re-runs it
            var cfg = st.Config("tracked.json"); var tl = J.List(cfg, "issuers");
            if (!tl.Any(x => Convert.ToString(x) == issuerId)) { tl.Add(issuerId); st.SaveConfig("tracked.json", cfg); }
        }

        // ================================================================ versioned merge (idempotent)
        static void Merge(Dictionary<string, object> doc, Extraction ex, Dictionary<string, object> src)
        {
            string now = U.Now();
            var filings = J.List(doc, "filings");
            var fById = new Dictionary<string, Dictionary<string, object>>();
            foreach (var o in filings) { var d = J.D(o); if (d != null) fById[J.S(d, "id")] = d; }
            int fNew = 0;
            foreach (var f in ex.Filings)
            {
                string id = J.S(f, "id"); Dictionary<string, object> cur;
                if (!fById.TryGetValue(id, out cur)) { f["firstSeen"] = now; f["lastSeen"] = now; filings.Add(f); fById[id] = f; fNew++; }
                else
                {
                    foreach (var kv in f) if (kv.Key != "firstSeen") cur[kv.Key] = kv.Value;
                    cur["lastSeen"] = now;
                }
            }
            var facts = J.List(doc, "facts"); var hist = J.List(doc, "history");
            var byId = new Dictionary<string, Dictionary<string, object>>();
            foreach (var o in facts) { var d = J.D(o); if (d != null) byId[J.S(d, "id")] = d; }
            int added = 0, changed = 0, unchanged = 0;
            foreach (var f in ex.Facts)
            {
                string id = J.S(f, "metric") + "|" + J.S(f, "periodEnd") + "|" + J.S(f, "duration") + "|" + (J.S(f, "basis") ?? "consolidated");
                f["id"] = id; f["extractedAt"] = now;
                Dictionary<string, object> cur;
                if (!byId.TryGetValue(id, out cur)) { f["firstSeen"] = now; facts.Add(f); byId[id] = f; added++; continue; }
                double a = (J.N(cur, "value") ?? 0) * (J.N(cur, "scale") ?? 1), b = (J.N(f, "value") ?? 0) * (J.N(f, "scale") ?? 1);
                bool same = Math.Abs(a - b) <= Math.Max(1.0, Math.Abs(b) * 1e-9) * (J.N(f, "scale") ?? 1);
                if (same)
                {
                    // same figure: refresh metadata only if it now comes from a newer filing (no history entry)
                    foreach (var k in new[] { "filingId", "ref", "label", "publishedAt", "sourceUpdated" }) if (f.ContainsKey(k)) cur[k] = f[k];
                    cur["lastConfirmed"] = now; unchanged++;
                }
                else
                {
                    hist.Add(J.O("id", id, "metric", J.S(cur, "metric"), "periodEnd", J.S(cur, "periodEnd"), "duration", J.S(cur, "duration"), "value", cur["value"], "scale", cur.ContainsKey("scale") ? cur["scale"] : 1,
                                 "filingId", J.S(cur, "filingId"), "label", J.S(cur, "label"), "supersededAt", now, "supersededByFiling", J.S(f, "filingId"), "newValue", f["value"]));
                    f["firstSeen"] = J.S(cur, "firstSeen"); facts[facts.IndexOf(cur)] = f; byId[id] = f; changed++;
                }
            }
            // as-originally-reported versions supplied by the source (e.g. XBRL facts in earlier filings)
            foreach (var ov in ex.OriginalVersions)
            {
                string id = J.S(ov, "metric") + "|" + J.S(ov, "periodEnd") + "|" + J.S(ov, "duration") + "|consolidated";
                string fid = J.S(ov, "filingId");
                if (hist.Any(h => J.S(J.D(h), "id") == id && J.S(J.D(h), "filingId") == fid)) continue;
                ov["id"] = id; ov["kind"] = "as originally reported"; hist.Add(ov);
            }
            // filing state: extracted if any fact points to it
            var used = new HashSet<string>(facts.Select(o => J.S(J.D(o), "filingId")).Where(x => x != null));
            foreach (var f in fById.Values) { string id = J.S(f, "id"); if (used.Contains(id)) f["status"] = "figures extracted"; else if (J.S(f, "status") == null || J.S(f, "status") == "figures extracted") f["status"] = J.S(f, "extractNote") != null ? "located – " + J.S(f, "extractNote") : "located"; }
            doc["missing"] = ex.Missing.Cast<object>().ToList();
            if (ex.Currency != null) doc["currency"] = ex.Currency;
            src["filingsFound"] = ex.Filings.Count; src["filingsNew"] = fNew;
            src["added"] = added; src["changed"] = changed; src["unchanged"] = unchanged;
        }

        static Dictionary<string, object> Fact(string metric, double value, double scale, string currency, string start, string end, string duration, int months,
                                               string label, string filingId, string reference, string method)
        {
            return J.O("metric", metric, "value", value, "scale", scale, "currency", currency, "periodStart", start, "periodEnd", end, "duration", duration, "months", months,
                       "label", label, "filingId", filingId, "ref", reference, "method", method, "basis", "consolidated");
        }

        // ================================================================ USA – SEC EDGAR (submissions + XBRL companyfacts)
        static readonly Dictionary<string, string[]> SecConcepts = new Dictionary<string, string[]> {
            {"revenue", new[]{"us-gaap:Revenues","us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax","us-gaap:SalesRevenueNet","us-gaap:RevenueFromContractWithCustomerIncludingAssessedTax","ifrs-full:Revenue"}},
            {"opProfit", new[]{"us-gaap:OperatingIncomeLoss","ifrs-full:ProfitLossFromOperatingActivities"}},
            {"npOwners", new[]{"us-gaap:NetIncomeLoss","ifrs-full:ProfitLossAttributableToOwnersOfParent"}},
            {"assets", new[]{"us-gaap:Assets","ifrs-full:Assets"}},
            {"liabilities", new[]{"us-gaap:Liabilities","ifrs-full:Liabilities"}},
            {"equity", new[]{"us-gaap:StockholdersEquity","ifrs-full:EquityAttributableToOwnersOfParent"}},
            {"cfo", new[]{"us-gaap:NetCashProvidedByUsedInOperatingActivities","ifrs-full:CashFlowsFromUsedInOperatingActivities"}},
            {"capex", new[]{"us-gaap:PaymentsToAcquirePropertyPlantAndEquipment","us-gaap:PaymentsToAcquireProductiveAssets","ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"}},
        };
        static readonly HashSet<string> AnnualForms = new HashSet<string> { "10-K", "10-K/A", "20-F", "20-F/A", "40-F", "40-F/A" };
        static readonly HashSet<string> InterimForms = new HashSet<string> { "10-Q", "10-Q/A" };

        class SecFact { public string Start, End, Accn, Form, Filed; public double Val; }

        static Extraction Sec(Store st, Run run, string cik)
        {
            var ex = new Extraction { Method = "SEC EDGAR XBRL company facts (structured)", Note = "Values are the XBRL facts filed with each 10-K/10-Q/20-F; labels are the taxonomy concept labels. The latest filing's value is shown, with earlier as-reported values kept in history." };
            var sr = Http.Get("https://data.sec.gov/submissions/CIK" + cik + ".json", Http.SecUA);
            if (!sr.Ok) throw new Exception("submissions: " + sr.Error);
            var sub = J.D(Json.Parse(sr.Text));
            ex.Name = J.S(sub, "name");
            var rec = J.D(J.D(sub["filings"])["recent"]);
            var acc = J.L(rec["accessionNumber"]); var form = J.L(rec["form"]); var fdate = J.L(rec["filingDate"]); var rdate = J.L(rec["reportDate"]); var pdoc = J.L(rec["primaryDocument"]);
            var info = new Dictionary<string, string[]>();
            int cikInt = int.Parse(cik);
            Func<string, string, string> furl = (a, p) => "https://www.sec.gov/Archives/edgar/data/" + cikInt + "/" + a.Replace("-", "") + "/" + (p ?? (a + "-index.htm"));
            string annAcc = null, annEnd = null, annFiled = null, intAcc = null, intEnd = null;
            for (int i = 0; i < acc.Count; i++)
            {
                string f = Convert.ToString(form[i]), a = Convert.ToString(acc[i]);
                info[a] = new[] { f, Convert.ToString(fdate[i]), Convert.ToString(rdate[i]), Convert.ToString(pdoc[i]) };
                if (annAcc == null && AnnualForms.Contains(f) && !f.EndsWith("/A")) { annAcc = a; annEnd = Convert.ToString(rdate[i]); annFiled = Convert.ToString(fdate[i]); }
            }
            if (annAcc == null) throw new Exception("no annual report (10-K/20-F/40-F) in recent filings");
            for (int i = 0; i < acc.Count; i++)
            {
                string f = Convert.ToString(form[i]);
                if (InterimForms.Contains(f) && !f.EndsWith("/A") && string.CompareOrdinal(Convert.ToString(fdate[i]), annFiled) > 0) { intAcc = Convert.ToString(acc[i]); intEnd = Convert.ToString(rdate[i]); break; }
            }
            run.Log("  latest annual " + info[annAcc][0] + " period " + annEnd + (intAcc != null ? "; latest interim " + info[intAcc][0] + " period " + intEnd : ""));
            var fr = Http.Get("https://data.sec.gov/api/xbrl/companyfacts/CIK" + cik + ".json", Http.SecUA);
            if (!fr.Ok) throw new Exception("companyfacts: " + fr.Error);
            var cf = J.D(J.D(Json.Parse(fr.Text))["facts"]);
            DateTime fye = U.Date(annEnd).Value;
            var annualEnds = new[] { fye, fye.AddYears(-1), fye.AddYears(-2) };
            var interimEnds = intEnd != null ? new[] { U.Date(intEnd).Value, U.Date(intEnd).Value.AddYears(-1) } : new DateTime[0];
            string currency = null;
            var usedAcc = new HashSet<string>();
            Func<string, List<SecFact>> load = concept =>
            {
                var parts = concept.Split(':'); if (!cf.ContainsKey(parts[0])) return null;
                var tax = J.D(cf[parts[0]]); if (!tax.ContainsKey(parts[1])) return null;
                var units = J.D(J.D(tax[parts[1]])["units"]);
                string unit = units.Keys.FirstOrDefault(u => u == "USD") ?? units.Keys.FirstOrDefault(u => Regex.IsMatch(u, "^[A-Z]{3}$"));
                if (unit == null) return null;
                if (currency == null) currency = unit;
                return J.L(units[unit]).Select(o => J.D(o)).Select(d => new SecFact { Start = J.S(d, "start"), End = J.S(d, "end"), Accn = J.S(d, "accn"), Form = J.S(d, "form"), Filed = J.S(d, "filed"), Val = J.N(d, "val") ?? 0 }).ToList();
            };
            Func<string, string> clabel = concept => { var p = concept.Split(':'); try { return J.S(J.D(J.D(cf[p[0]])[p[1]]), "label"); } catch { return concept; } };
            Func<DateTime, string, bool> near = (d, s) => { var x = U.Date(s); return x.HasValue && Math.Abs((x.Value - d).TotalDays) <= 15; };
            foreach (var metric in Metrics.Keys)
            {
                bool instant = Metrics.Instant(metric);
                var targets = new List<Tuple<DateTime, string>>();
                foreach (var d in annualEnds) targets.Add(Tuple.Create(d, instant ? "I" : "FY"));
                foreach (var d in interimEnds) { if (instant) targets.Add(Tuple.Create(d, "I")); else { targets.Add(Tuple.Create(d, "Q")); targets.Add(Tuple.Create(d, "YTD")); } }
                foreach (var tg in targets)
                {
                    bool found = false;
                    foreach (var concept in SecConcepts[metric])
                    {
                        var facts = load(concept); if (facts == null) continue;
                        var cand = facts.Where(f => near(tg.Item1, f.End) && f.Accn != null).Where(f =>
                        {
                            if (tg.Item2 == "I") return f.Start == null;
                            if (f.Start == null) return false;
                            double days = (U.Date(f.End).Value - U.Date(f.Start).Value).TotalDays;
                            if (tg.Item2 == "FY") return days > 340 && days < 380;
                            if (tg.Item2 == "Q") return days > 80 && days < 100;
                            return days > 150 && days < 300; // YTD (6 or 9 months)
                        }).OrderByDescending(f => f.Filed).ToList();
                        if (cand.Count == 0) continue;
                        var best = cand[0]; usedAcc.Add(best.Accn);
                        int months = best.Start == null ? 0 : (int)Math.Round((U.Date(best.End).Value - U.Date(best.Start).Value).TotalDays / 30.44);
                        string dur = tg.Item2 == "YTD" ? "YTD" : tg.Item2;
                        var fact = Fact(metric, best.Val, 1, currency, best.Start, best.End, dur, months, clabel(concept), best.Accn,
                            "XBRL fact " + concept + " · period " + (best.Start != null ? best.Start + " to " : "at ") + best.End + " · " + best.Form + " filed " + best.Filed, "SEC XBRL");
                        fact["concept"] = concept; fact["publishedAt"] = best.Filed;
                        ex.Facts.Add(fact);
                        foreach (var older in cand.Skip(1).Where(o => Math.Abs(o.Val - best.Val) > 0.5).GroupBy(o => o.Accn).Select(g => g.First()))
                        {
                            ex.OriginalVersions.Add(J.O("metric", metric, "periodEnd", best.End, "duration", dur, "value", older.Val, "scale", 1, "filingId", older.Accn, "label", clabel(concept), "publishedAt", older.Filed, "newValue", best.Val, "supersededByFiling", best.Accn));
                            usedAcc.Add(older.Accn);
                        }
                        found = true; break;
                    }
                    if (!found && metric == "liabilities" && tg.Item2 == "I")
                    {
                        var le = load("us-gaap:LiabilitiesAndStockholdersEquity"); var eq = load("us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest");
                        if (le != null && eq != null)
                        {
                            var a = le.Where(f => near(tg.Item1, f.End)).OrderByDescending(f => f.Filed).FirstOrDefault();
                            var b = a == null ? null : eq.Where(f => f.Accn == a.Accn && f.End == a.End && f.Start == null).FirstOrDefault();
                            if (a != null && b != null)
                            {
                                var fact = Fact(metric, a.Val - b.Val, 1, currency, null, a.End, "I", 0, "Derived: Liabilities and Stockholders' Equity − Stockholders' Equity incl. noncontrolling interest", a.Accn,
                                    "Derived from XBRL facts us-gaap:LiabilitiesAndStockholdersEquity and us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest · " + a.Form + " filed " + a.Filed, "SEC XBRL (derived)");
                                fact["derived"] = true; fact["publishedAt"] = a.Filed; ex.Facts.Add(fact); usedAcc.Add(a.Accn); found = true;
                            }
                        }
                    }
                    if (!found && (tg.Item1 == fye || (interimEnds.Length > 0 && tg.Item1 == interimEnds[0])))
                        ex.Missing.Add(J.O("metric", metric, "periodEnd", U.Iso(tg.Item1), "duration", tg.Item2, "reason", "No matching XBRL fact in the filing (issuer may use a company-specific concept)."));
                }
            }
            ex.Currency = currency;
            usedAcc.Add(annAcc); if (intAcc != null) usedAcc.Add(intAcc);
            foreach (var a in usedAcc)
            {
                string[] i4; info.TryGetValue(a, out i4);
                var fl = J.O("id", a, "source", "SEC EDGAR", "form", i4 != null ? i4[0] : null, "title", (i4 != null ? i4[0] : "Filing") + (i4 != null && i4[2] != "" ? " for period ended " + i4[2] : ""),
                    "periodEnd", i4 != null ? i4[2] : null, "publishedAt", i4 != null ? i4[1] : null, "url", furl(a, i4 != null && i4[3] != "" ? i4[3] : null),
                    "indexUrl", "https://www.sec.gov/Archives/edgar/data/" + cikInt + "/" + a.Replace("-", "") + "/", "basis", "consolidated");
                if (i4 == null) { var f = ex.Facts.FirstOrDefault(x => J.S(x, "filingId") == a); if (f != null) { fl["publishedAt"] = J.S(f, "publishedAt"); fl["title"] = "Filing " + a; } }
                if (a == annAcc) fl["role"] = "latest annual"; if (a == intAcc) fl["role"] = "latest interim";
                ex.Filings.Add(fl);
            }
            return ex;
        }

        // ================================================================ Saudi Arabia – Saudi Exchange structured statements + filing list
        public static string TadawulProfile(string sym)
        {
            return "https://www.saudiexchange.sa/wps/portal/saudiexchange/hidden/company-profile-main/!ut/p/z1/04_Sj9CPykssy0xPLMnMz0vMAfIjo8ziTR3NDIw8LAz83d2MXA0C3SydAl1c3Q0NvE30I4EKzBEKDMKcTQzMDPxN3H19LAzdTU31w8syU8v1wwkpK8hOMgUA-oskdg!!/?companySymbol=" + sym;
        }
        static List<List<string>> Rows(string tableHtml)
        {
            var rows = new List<List<string>>();
            foreach (Match tr in Regex.Matches(tableHtml, @"<tr[^>]*>([\s\S]*?)</tr>", RegexOptions.IgnoreCase))
            {
                var cells = new List<string>();
                foreach (Match td in Regex.Matches(tr.Groups[1].Value, @"<t[dh][^>]*>([\s\S]*?)</t[dh]>", RegexOptions.IgnoreCase)) cells.Add(U.Html(td.Groups[1].Value));
                if (cells.Count > 0) rows.Add(cells);
            }
            return rows;
        }
        static Extraction Tadawul(Store st, Run run, string sym, string issuerId)
        {
            var ex = new Extraction { Method = "Saudi Exchange structured financial information (company profile tables, from issuers' XBRL filings)", Note = "Annual and quarterly tables shown on the issuer's Saudi Exchange profile. Income-statement rows in the quarterly table are standalone quarters; cash-flow rows are year-to-date (opening cash equals the 1 January balance for every quarter of a year)." };
            string url = TadawulProfile(sym);
            var r = Http.Get(url, Http.BrowserUA);
            if (!r.Ok) throw new Exception("profile page: " + r.Error);
            string html = r.Text;
            int fyeDay = 31, fyeMonth = 12;
            var fm = Regex.Match(html, @"Financial Year End[\s\S]{0,300}?(\d{2})/(\d{2})");
            if (fm.Success) { fyeDay = int.Parse(fm.Groups[1].Value); fyeMonth = int.Parse(fm.Groups[2].Value); }
            // --- filing list (PDFs + XBRL renderings)
            var filingByKey = new Dictionary<string, Dictionary<string, object>>();
            try
            {
                var b = Regex.Match(html, @"<base href=""([^""]+)""").Groups[1].Value;
                var rel = Regex.Match(html, @"p0/IZ7_[^""'\s]*NJstatementsTabData=/").Value;
                if (b != "" && rel != "")
                {
                    var baseUri = new Uri(new Uri("https://www.saudiexchange.sa"), b);
                    var lurl = new Uri(baseUri, rel + "?statementType=6&reportType=0&requestLocale=en&symbol=" + sym).ToString();
                    var lr = Http.Get(lurl, Http.BrowserUA);
                    if (lr.Ok)
                    {
                        foreach (Match tb in Regex.Matches(lr.Text, @"<table[^>]*>([\s\S]*?)</table>", RegexOptions.IgnoreCase))
                        {
                            string t = tb.Groups[1].Value; bool xbrl = Regex.IsMatch(t, "XBRL");
                            var years = Regex.Matches(t, @"<th[^>]*>\s*(20\d\d)\s*</th>").Cast<Match>().Select(m => m.Groups[1].Value).ToList();
                            foreach (Match tr in Regex.Matches(t, @"<tr[^>]*>([\s\S]*?)</tr>", RegexOptions.IgnoreCase))
                            {
                                var tds = Regex.Matches(tr.Groups[1].Value, @"<td[^>]*>([\s\S]*?)</td>", RegexOptions.IgnoreCase).Cast<Match>().Select(m => m.Groups[1].Value).ToList();
                                if (tds.Count < 2) continue; string kind = U.Html(tds[0]);
                                if (!Regex.IsMatch(kind, "^(Annual|Q[1-4])$")) continue;
                                for (int c = 1; c < tds.Count && c - 1 < years.Count; c++)
                                {
                                    var link = Regex.Match(tds[c], @"href=""([^""]+\.(pdf|html))""", RegexOptions.IgnoreCase);
                                    if (!link.Success) continue;
                                    string date = Regex.Match(U.Html(tds[c]), @"\d{4}-\d{2}-\d{2}").Value;
                                    string k = kind + "|" + years[c - 1];
                                    Dictionary<string, object> f;
                                    if (!filingByKey.TryGetValue(k, out f) && !xbrl)
                                    {
                                        f = J.O("id", link.Groups[1].Value, "source", "Saudi Exchange", "form", kind == "Annual" ? "Annual financial statements" : kind + " interim financial statements",
                                                "fiscalYear", years[c - 1], "fiscalPeriod", kind == "Annual" ? "FY" : kind, "title", (kind == "Annual" ? "Annual" : kind) + " " + years[c - 1] + " financial statements (PDF)",
                                                "publishedAt", date, "url", "https://www.saudiexchange.sa" + link.Groups[1].Value, "basis", "consolidated");
                                        filingByKey[k] = f;
                                    }
                                    else if (f != null && xbrl) f["xbrlUrl"] = "https://www.saudiexchange.sa" + link.Groups[1].Value;
                                }
                            }
                        }
                    }
                    else run.Log("  filing list not retrieved: " + lr.Error);
                }
            }
            catch (Exception e) { run.Log("  filing list parse error: " + e.Message); }
            // --- structured tables
            var tables = new List<List<List<string>>>(); var seenHdr = new HashSet<string>();
            foreach (Match tb in Regex.Matches(html, @"<table[^>]*>([\s\S]*?)</table>", RegexOptions.IgnoreCase))
            {
                if (!Regex.IsMatch(tb.Value, "Attributable to Shareholders of the Issuer", RegexOptions.IgnoreCase)) continue;
                var rows = Rows(tb.Value); if (rows.Count < 5) continue;
                string hdr = string.Join("|", rows[0]); if (!seenHdr.Add(hdr)) continue;
                tables.Add(rows);
            }
            if (tables.Count == 0) throw new Exception("no structured financial tables found on the profile page");
            var map = new Dictionary<string, string> {
                {"revenue", @"^Total Revenue|^Total Operating Income|^Total Revenues|^Insurance Revenue"},
                {"npOwners", @"^Net Profit \(Loss\) Attributable to Shareholders of the Issuer"},
                {"assets", @"^Total Assets$"}, {"liabilities", @"^Total Liabilities$"},
                {"equity", @"^Total Shareholders Equity"}, {"cfo", @"^Net Cash From Operating Activities"} };
            int tIndex = 0;
            foreach (var rows in tables)
            {
                var dates = rows[0].Skip(1).Select(x => U.Date(x)).ToList();
                if (dates.Count == 0 || !dates[0].HasValue) continue;
                bool annual = dates.Count < 2 || !dates[1].HasValue || (dates[0].Value - dates[1].Value).TotalDays > 300;
                string tableName = annual ? "Annual" : "Quarterly";
                tIndex++;
                Func<string, List<string>> row = rx => rows.FirstOrDefault(rw => rw.Count > 0 && Regex.IsMatch(rw[0], rx, RegexOptions.IgnoreCase));
                var scaleRow = row("^All Figures in"); var curRow = row("^All Currency In"); var updRow = row("^Last Update Date");
                for (int c = 0; c < dates.Count; c++)
                {
                    if (!dates[c].HasValue) continue;
                    DateTime end = dates[c].Value;
                    string sc = scaleRow != null && scaleRow.Count > c + 1 ? scaleRow[c + 1] : "";
                    double scale = Regex.IsMatch(sc, "thousand", RegexOptions.IgnoreCase) ? 1000 : Regex.IsMatch(sc, "million", RegexOptions.IgnoreCase) ? 1e6 : 1;
                    string cur = curRow != null && curRow.Count > c + 1 ? curRow[c + 1] : "";
                    string currency = (cur.Contains("$") || cur.ToUpper().Contains("USD")) ? "USD" : "SAR";
                    ex.Currency = currency;
                    string upd = updRow != null && updRow.Count > c + 1 ? updRow[c + 1] : null;
                    int q = ((end.Month - fyeMonth + 12) % 12) / 3; string fp = annual ? "FY" : (q == 0 ? "Q4" : "Q" + q);
                    int fy = end.Month <= fyeMonth ? end.Year : end.Year + 1; if (fyeMonth == 12) fy = end.Year;
                    Dictionary<string, object> filing; filingByKey.TryGetValue((annual ? "Annual" : fp) + "|" + fy, out filing);
                    string filingId = filing != null ? J.S(filing, "id") : null;
                    foreach (var kv in map)
                    {
                        var rw = row(kv.Value); if (rw == null || rw.Count <= c + 1) continue;
                        var v = U.Num(rw[c + 1]); if (!v.HasValue) continue;
                        string metric = kv.Key; string dur, start; int months;
                        if (Metrics.Instant(metric)) { dur = "I"; start = null; months = 0; }
                        else if (annual) { dur = "FY"; months = 12; start = U.Iso(end.AddDays(1).AddYears(-1)); }
                        else if (metric == "cfo")
                        {
                            var fyStart = new DateTime(fyeMonth == 12 ? end.Year : (end.Month > fyeMonth ? end.Year : end.Year - 1), fyeMonth % 12 + 1, 1);
                            months = (end.Year - fyStart.Year) * 12 + end.Month - fyStart.Month + 1; start = U.Iso(fyStart); dur = months == 12 ? "FY" : "YTD";
                        }
                        else { dur = "Q"; months = 3; start = U.Iso(new DateTime(end.Year, end.Month, 1).AddMonths(-2)); }
                        var fact = Fact(metric, v.Value, scale, currency, start, U.Iso(end), dur, months, rw[0], filingId,
                            "Saudi Exchange profile → Financial Information → " + tableName + " table · column " + U.Iso(end) + " · row '" + rw[0] + "'" + (upd != null ? " · exchange last update " + upd : ""),
                            "Saudi Exchange structured table");
                        fact["fiscalYear"] = fy; fact["fiscalPeriod"] = fp; fact["sourceUrl"] = url; fact["sourceUpdated"] = upd;
                        if (filing != null) fact["publishedAt"] = J.S(filing, "publishedAt");
                        ex.Facts.Add(fact);
                    }
                }
            }
            var latest = ex.Facts.Select(f => J.S(f, "periodEnd")).Max();
            foreach (var m in new[] { "opProfit", "capex" })
                ex.Missing.Add(J.O("metric", m, "periodEnd", latest, "reason", "Not included in the Saudi Exchange structured summary table; available only inside the PDF statements (not extracted for this source)."));
            // filings: latest annual + latest interim + those referenced by facts
            var refd = new HashSet<string>(ex.Facts.Select(f => J.S(f, "filingId")).Where(x => x != null));
            foreach (var f in filingByKey.Values.OrderByDescending(f => J.S(f, "publishedAt")))
                if (refd.Contains(J.S(f, "id")) || ex.Filings.Count < 2) ex.Filings.Add(f);
            run.Log("  " + ex.Facts.Count + " figures from " + tables.Count + " structured tables; " + filingByKey.Count + " filings listed by the exchange");
            return ex;
        }

        // ================================================================ UAE – DFM disclosures (filing discovery) + PDF extraction
        static Extraction Dfm(Store st, Run run, string sym, string issuerId)
        {
            var ex = new Extraction { Method = "DFM disclosure feed (filing discovery) + PDF text extraction", Note = "Filings discovered from DFM's financial-report disclosures; figures read from the statement pages of the English PDF. Each figure keeps its PDF page and line label." };
            int fyeMonth = 12;
            var pr = Http.Post("https://api2.dfm.ae/web/widgets/v1/data", "Command=companyprofile&Language=en&lang=en&symbol=" + sym, "application/x-www-form-urlencoded");
            if (pr.Ok) { try { var p = J.D(Json.Parse(pr.Text)); ex.Name = J.S(p, "FullName"); string fy = J.S(p, "FiscalYearEnd") ?? ""; var mm = Regex.Match(fy, "(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)", RegexOptions.IgnoreCase); if (mm.Success) fyeMonth = DateTime.ParseExact(mm.Value.Substring(0, 3), "MMM", CultureInfo.InvariantCulture).Month; } catch { } }
            string lurl = "https://api2.dfm.ae/efsah/v1/prototype_efsah?types=financial_reports&announcement_type=Disclosure&symbol=" + Uri.EscapeDataString(sym) + "&take=12&lang=en&cms_resources=true";
            var lr = Http.Get(lurl, Http.BrowserUA);
            if (!lr.Ok) throw new Exception("disclosure feed: " + lr.Error);
            var root = J.L(J.D(Json.Parse(lr.Text))["root"]);
            var cands = new List<Dictionary<string, object>>();
            foreach (var o in root)
            {
                var d = J.D(o); string head = J.S(d, "headline") ?? "";
                string fp = null; int fy = 0;
                var y = Regex.Match(head, @"year\s+(of\s+)?(\d{4})", RegexOptions.IgnoreCase);
                var q = Regex.Match(head, @"(1st|2nd|3rd|first|second|third)\s+(qtr|quarter)\s+(of\s+)?(\d{4})", RegexOptions.IgnoreCase);
                if (q.Success) { string w = q.Groups[1].Value.ToLower(); fp = (w.StartsWith("1") || w == "first") ? "Q1" : (w.StartsWith("2") || w == "second") ? "Q2" : "Q3"; fy = int.Parse(q.Groups[4].Value); }
                else if (y.Success) { fp = "FY"; fy = int.Parse(y.Groups[2].Value); }
                var resources = J.L(d.ContainsKey("resources") ? d["resources"] : null).Select(x => J.D(x)).Where(x => x != null && (J.S(x, "r_path") ?? "").ToLower().EndsWith(".pdf")).ToList();
                var en = resources.FirstOrDefault(x => J.S(x, "language") == "en") ?? resources.FirstOrDefault();
                if (en == null || fp == null) continue;
                DateTime pend = fp == "FY" ? new DateTime(fy, fyeMonth, DateTime.DaysInMonth(fy, fyeMonth)) : EndOfQuarter(fy, fyeMonth, int.Parse(fp.Substring(1)));
                var pub = U.Date(J.S(d, "publication_date"));
                var f = J.O("id", "dfm:" + J.S(en, "id"), "source", "DFM disclosures", "form", fp == "FY" ? "Annual financial statements" : fp + " interim financial statements",
                    "title", head, "fiscalYear", fy, "fiscalPeriod", fp, "periodEnd", U.Iso(pend), "publishedAt", pub.HasValue ? pub.Value.ToString("yyyy-MM-dd HH:mm") : J.S(d, "publication_date"),
                    "url", "https://feeds.dfm.ae/documents" + Uri.EscapeUriString(J.S(en, "r_path")), "announcementId", J.S(d, "id"), "basis", "consolidated");
                cands.Add(f);
            }
            ex.Filings.AddRange(cands);
            if (cands.Count == 0) { ex.Missing.Add(J.O("metric", "all", "reason", "No financial-statement disclosures with a PDF found in the DFM feed.")); return ex; }
            var latestAnnual = cands.Where(c => J.S(c, "fiscalPeriod") == "FY").OrderByDescending(c => J.S(c, "periodEnd")).FirstOrDefault();
            var latestInterim = cands.Where(c => J.S(c, "fiscalPeriod") != "FY").OrderByDescending(c => J.S(c, "periodEnd")).FirstOrDefault();
            if (latestInterim != null && latestAnnual != null && string.CompareOrdinal(J.S(latestInterim, "periodEnd"), J.S(latestAnnual, "periodEnd")) < 0) latestInterim = null;
            foreach (var f in new[] { latestAnnual, latestInterim }.Where(x => x != null)) PdfFiling(st, run, ex, issuerId, f, fyeMonth);
            return ex;
        }
        static DateTime EndOfQuarter(int fy, int fyeMonth, int q)
        {
            var fyEnd = new DateTime(fy, fyeMonth, 1); var m = fyEnd.AddMonths(-12 + 3 * q);
            return new DateTime(m.Year, m.Month, DateTime.DaysInMonth(m.Year, m.Month));
        }

        // ================================================================ registered issuer IR page (e.g. Egypt) + PDF extraction
        static Extraction IrPage(Store st, Run run, string issuerId, Dictionary<string, object> reg)
        {
            var ex = new Extraction { Method = "Issuer investor-relations page (registered source) + PDF text extraction", Note = J.S(reg, "note") };
            ex.Name = J.S(reg, "name");
            int fyeMonth = (int)(J.N(reg, "fyeMonth") ?? 12);
            string pattern = J.S(reg, "documentPattern") ?? ".pdf";
            string periodRx = J.S(reg, "periodPattern") ?? @"\b(Q[1-4]|FY)\s*(20\d\d)\b";
            var cands = new Dictionary<string, Dictionary<string, object>>();
            int year = DateTime.UtcNow.Year;
            foreach (var pt in J.L(reg["pages"]))
            {
                foreach (var y in new[] { year, year - 1 })
                {
                    string page = Convert.ToString(pt).Replace("{year}", y.ToString());
                    var r = Http.Get(page, Http.BrowserUA);
                    if (!r.Ok) { run.Log("  page " + page + ": " + r.Error); continue; }
                    string html = r.Text; string curP = null; int curY = 0;
                    var rx = new Regex("(" + periodRx + ")|href=\"([^\"]+\\.pdf)\"", RegexOptions.IgnoreCase);
                    foreach (Match m in rx.Matches(html))
                    {
                        if (m.Groups[1].Success && m.Groups[1].Value.Length > 0)
                        {
                            var pm = Regex.Match(m.Groups[1].Value, periodRx, RegexOptions.IgnoreCase); curP = pm.Groups[1].Value.ToUpper(); curY = int.Parse(pm.Groups[2].Value); continue;
                        }
                        string href = m.Groups[m.Groups.Count - 1].Value;
                        if (curP == null || !Regex.IsMatch(href, pattern, RegexOptions.IgnoreCase)) continue;
                        string fp = curP == "Q4" || curP == "FY" ? "FY" : curP;
                        string abs = new Uri(new Uri(page), href).ToString();
                        if (cands.ContainsKey(abs)) continue;
                        DateTime pend = fp == "FY" ? new DateTime(curY, fyeMonth, DateTime.DaysInMonth(curY, fyeMonth)) : EndOfQuarter(curY, fyeMonth, int.Parse(fp.Substring(1)));
                        cands[abs] = J.O("id", "ir:" + U.Sha(abs), "source", J.S(reg, "label"), "form", fp == "FY" ? "Annual financial statements" : fp + " interim financial statements",
                            "title", (fp == "FY" ? "FY" : fp) + " " + curY + " – " + J.S(reg, "documentLabel"), "fiscalYear", curY, "fiscalPeriod", fp, "periodEnd", U.Iso(pend),
                            "url", abs, "basis", J.S(reg, "basis") ?? "consolidated", "discoveredOn", page);
                    }
                }
            }
            ex.Filings.AddRange(cands.Values);
            var latestAnnual = cands.Values.Where(c => J.S(c, "fiscalPeriod") == "FY").OrderByDescending(c => J.S(c, "periodEnd")).FirstOrDefault();
            var latestInterim = cands.Values.Where(c => J.S(c, "fiscalPeriod") != "FY").OrderByDescending(c => J.S(c, "periodEnd")).FirstOrDefault();
            if (latestInterim != null && latestAnnual != null && string.CompareOrdinal(J.S(latestInterim, "periodEnd"), J.S(latestAnnual, "periodEnd")) < 0) latestInterim = null;
            if (latestAnnual == null && latestInterim == null) throw new Exception("no matching statement PDFs found on the registered IR page(s)");
            foreach (var f in new[] { latestAnnual, latestInterim }.Where(x => x != null)) PdfFiling(st, run, ex, issuerId, f, fyeMonth);
            return ex;
        }

        // ================================================================ PDF filing → figures
        static void PdfFiling(Store st, Run run, Extraction ex, string issuerId, Dictionary<string, object> f, int fyeMonth)
        {
            string url = J.S(f, "url");
            string dir = st.P("docs/" + U.Slug(issuerId)); Directory.CreateDirectory(dir);
            string file = Path.Combine(dir, U.Slug(J.S(f, "fiscalPeriod") + "_" + J.S(f, "fiscalYear") + "_" + U.Sha(url)) + ".pdf");
            byte[] pdf;
            if (File.Exists(file) && new FileInfo(file).Length > 1000) pdf = File.ReadAllBytes(file);
            else
            {
                var r = Http.Get(url, Http.BrowserUA);
                if (!r.Ok) { f["extractNote"] = "download failed: " + r.Error; run.Log("  PDF download failed: " + r.Error); return; }
                if (r.Body.Length < 5 || Encoding.ASCII.GetString(r.Body, 0, 5) != "%PDF-") { f["extractNote"] = "download is not a PDF"; return; }
                pdf = r.Body; File.WriteAllBytes(file, pdf);
            }
            f["localCopy"] = "data/docs/" + U.Slug(issuerId) + "/" + Path.GetFileName(file);
            f["sizeBytes"] = pdf.Length;
            List<PdfPage> pages; string warn;
            try { pages = PdfDoc.Extract(pdf, out warn); }
            catch (Exception e) { f["extractNote"] = "PDF could not be parsed: " + e.Message; run.Log("  PDF parse error: " + e.Message); return; }
            int textChars = pages.Sum(p => p.Text.Length);
            run.Log("  PDF " + J.S(f, "fiscalPeriod") + " " + J.S(f, "fiscalYear") + ": " + pages.Count + " pages, " + textChars + " text characters");
            if (textChars < 500) { f["extractNote"] = "no text layer (scanned image PDF) – figures not extracted"; ex.Missing.Add(J.O("metric", "all", "periodEnd", J.S(f, "periodEnd"), "reason", "The PDF has no text layer (scanned image); OCR is not available in this tool.")); return; }
            var res = FsPdf.Find(pages, J.S(f, "fiscalPeriod") == "FY");
            if (res.Currency != null) ex.Currency = res.Currency;
            DateTime pend = U.Date(J.S(f, "periodEnd")).Value;
            int found = 0;
            foreach (var hit in res.Hits)
            {
                string dur; string start; int months;
                if (Metrics.Instant(hit.Metric)) { dur = "I"; start = null; months = 0; }
                else if (hit.Months == 12) { dur = "FY"; months = 12; start = U.Iso(pend.AddDays(1).AddYears(-1)); }
                else if (hit.Months == 3) { dur = "Q"; months = 3; start = U.Iso(new DateTime(pend.Year, pend.Month, 1).AddMonths(-2)); }
                else { dur = "YTD"; months = hit.Months; start = U.Iso(new DateTime(pend.Year, pend.Month, 1).AddMonths(-(months - 1))); }
                DateTime end = hit.Prior ? (dur == "I" && J.S(f, "fiscalPeriod") != "FY" ? new DateTime(pend.Year - 1, fyeMonth, DateTime.DaysInMonth(pend.Year - 1, fyeMonth)) : pend.AddYears(-1)) : pend;
                if (hit.Prior && start != null) start = U.Iso(U.Date(start).Value.AddYears(-1));
                var fact = Fact(hit.Metric, hit.Value, res.Scale, res.Currency, start, U.Iso(end), dur, months, hit.Label, J.S(f, "id"),
                    "PDF page " + hit.Page + " · line '" + hit.Line + "'" + (hit.Prior ? " · comparative column" : ""), "PDF text extraction");
                fact["page"] = hit.Page; fact["publishedAt"] = J.S(f, "publishedAt"); fact["comparative"] = hit.Prior; fact["basis"] = J.S(f, "basis") ?? "consolidated";
                if (hit.Prior) fact["note"] = "Comparative figure as presented in this filing";
                ex.Facts.Add(fact); if (!hit.Prior) found++;
            }
            foreach (var m in Metrics.Keys)
                if (!res.Hits.Any(h => h.Metric == m && !h.Prior))
                    ex.Missing.Add(J.O("metric", m, "periodEnd", J.S(f, "periodEnd"), "reason", res.Reason(m)));
            f["extractNote"] = found + " of " + Metrics.Keys.Length + " target figures found" + (res.Scale != 1 ? " (amounts in " + (res.Scale == 1000 ? "thousands" : "millions") + " of " + res.Currency + ")" : "");
            run.Log("  " + J.S(f, "extractNote"));
        }
    }

    // ==================================================================== financial-statement finder over PDF text
    public class FsHit { public string Metric, Label, Line; public double Value; public int Page, Months; public bool Prior; }
    public class FsResult
    {
        public List<FsHit> Hits = new List<FsHit>(); public double Scale = 1; public string Currency;
        public Dictionary<string, string> Why = new Dictionary<string, string>();
        public string Reason(string m) { string w; return Why.TryGetValue(m, out w) ? w : "Line label not found on the statement pages of this PDF (layout or wording not recognised); left blank rather than guessed."; }
    }
    public static class FsPdf
    {
        static readonly Regex NumTok = new Regex(@"^\(?-?\s*[\d]{1,3}(,\d{3})+(\.\d+)?\)?$|^\(?-?\d{4,}(\.\d+)?\)?$|^\(?-?\d{1,3}(\.\d+)?\)?$|^-$|^–$|^—$");
        static readonly Dictionary<string, Regex> Rx = new Dictionary<string, Regex> {
            {"revenue", new Regex(@"^(total )?(operating )?(revenues?|sales)( from contracts? with customers)?( ?- ?net)?$|^revenues?,? net$|^net (revenues?|sales)$|^revenue from (operations|services)$|^operating revenues?$", RegexOptions.IgnoreCase)},
            {"opProfit", new Regex(@"^(operating (profit|income)|profit from operations|profit from operating activities|results from operating activities|income from operations|operating profit for the (year|period))$", RegexOptions.IgnoreCase)},
            {"assets", new Regex(@"^total assets$", RegexOptions.IgnoreCase)},
            {"liabilities", new Regex(@"^total liabilities$", RegexOptions.IgnoreCase)},
            {"equityOwners", new Regex(@"^(total )?equity attributable to (the )?(owners|equity holders|shareholders)( of the (company|parent|parent company|holding company|group|bank))?$|^total (shareholders'?|stockholders'?) equity$|^equity attributable to (the )?(holding )?company'?s? shareholders$", RegexOptions.IgnoreCase)},
            {"equityTotal", new Regex(@"^total equity$", RegexOptions.IgnoreCase)},
            {"cfo", new Regex(@"^net cash (flows? )?(generated |provided |from |used )?(from |by |in )?(\(used in\) )?(\/ ?\(used in\) )?operating activities$|^net cash (from|generated from|provided by|used in|\(used in\)|generated from \/ \(used in\)) operating activities$|^net cash (inflows?|outflows?) from operating activities$|^cash flows? (generated )?from operating activities$|^net cash (generated|provided) (from|by) (\(used in\) )?operating activities$", RegexOptions.IgnoreCase)},
            {"capex", new Regex(@"^(purchases?|acquisitions?|payments?( made)?|additions|paid|cash paid)( for| of| to)?( the)?( purchase of| acquisition of)? ?(property,? plant,? and equipment|property,? plant and equipment|property and equipment|fixed assets|plant and equipment)( and (intangible assets|investment propert(y|ies)))?$|^capital expenditures?$", RegexOptions.IgnoreCase)},
        };
        static readonly Regex OwnersLine = new Regex(@"^(the )?(owners|equity holders|shareholders|holding company'?s? shareholders|parent company'?s? shareholders|shareholders of the (holding )?company)( of the (company|parent|parent company|holding company|group|bank))?$|^(holding|parent) company$|^equity holders of the parent$", RegexOptions.IgnoreCase);
        static readonly Regex ProfitAttrHeader = new Regex(@"(profit|net income|income|earnings)( for the (year|period))?( is)? attributable to|^attributable to:?$", RegexOptions.IgnoreCase);
        static readonly Regex CompAttrHeader = new Regex(@"comprehensive (income|loss).*attributable", RegexOptions.IgnoreCase);
        static readonly Regex OwnersInline = new Regex(@"^(net )?(profit|income|earnings)( for the (year|period))? attributable to (the )?(owners|equity holders|shareholders)( of the (company|parent|holding company|group|bank))?$", RegexOptions.IgnoreCase);

        class L { public string Label; public List<double?> Nums = new List<double?>(); public int NoteIdx = -1; public string Raw; }

        static L Split(PdfLine line, string carry)
        {
            var l = new L { Raw = line.Text };
            var lab = new List<string>(); bool inNums = false;
            foreach (var t in line.Tokens)
            {
                string s = t.T.Trim();
                // split tokens holding several numbers separated by single spaces
                var parts = Regex.IsMatch(s, @"^[\d,().\-\s–—]+$") ? s.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries) : new[] { s };
                foreach (var p0 in parts)
                {
                    string p = p0.Trim();
                    if (NumTok.IsMatch(p.Replace(" ", "")) && (inNums || lab.Count > 0 || carry != null)) { inNums = true; l.Nums.Add(U.Num(p.Replace("–", "-").Replace("—", "-"))); }
                    else if (!inNums) lab.Add(p);
                }
            }
            string label = string.Join(" ", lab);
            label = Regex.Replace(label, @"\s+\(?\d{1,2}(\.\d{1,2})?[a-z]?\)?$", ""); // trailing note refs inside label token
            label = Regex.Replace(label, @"\s*[:\-–]\s*$", "").Trim();
            if ((label.Length < 3 || char.IsLower(label.FirstOrDefault())) && carry != null) label = (carry + " " + label).Trim();
            l.Label = Regex.Replace(label, @"\s+", " ");
            return l;
        }

        // choose current/prior values from numeric tokens on a statement line
        static double?[] Pick(L l, int cols)
        {
            var n = l.Nums.ToList();
            // drop a leading note reference (small integer / decimal like 12 or 5.1) when there are more numbers than columns
            while (n.Count > cols && n.Count > 0 && n[0].HasValue && Math.Abs(n[0].Value) < 100) n.RemoveAt(0);
            if (n.Count > cols) n = n.Skip(n.Count - cols).ToList();
            return n.ToArray();
        }

        public static FsResult Find(List<PdfPage> pages, bool annual)
        {
            var res = new FsResult();
            // currency & scale from the statement pages
            string all = string.Join("\n", pages.Take(Math.Min(pages.Count, 25)).Select(p => p.Text));
            var cur = Regex.Match(all, @"\b(AED|SAR|SR|USD|US\$|EGP|L\.E\.|LE|KWD|QAR|BHD|OMR)\b|Egyptian Pound|Saudi Riyal|UAE Dirham|Arab Emirates Dirham|US Dollar", RegexOptions.IgnoreCase);
            if (cur.Success)
            {
                string c = cur.Value.ToUpper();
                res.Currency = c.Contains("EGYPT") || c == "EGP" || c == "L.E." || c == "LE" ? "EGP" : c.Contains("SAUDI") || c == "SR" || c == "SAR" ? "SAR" : c.Contains("DIRHAM") || c == "AED" ? "AED" : c.Contains("DOLLAR") || c.StartsWith("US") ? "USD" : c;
            }
            if (Regex.IsMatch(all, @"'000|’000|\b000s?\b|in thousands|thousands of|\(thousands\)|thousand", RegexOptions.IgnoreCase)) res.Scale = 1000;
            else if (Regex.IsMatch(all, @"in millions|millions of|\(millions\)|mn\b", RegexOptions.IgnoreCase)) res.Scale = 1e6;

            Func<PdfPage, int> numCount = p => p.Lines.Sum(ln => ln.Tokens.Count(t => Regex.IsMatch(t.T, @"\d{1,3}(,\d{3})+")));
            Func<PdfPage, string, bool> isStmt = (p, rx) =>
            {
                string head = string.Join(" ", p.Lines.Take(14).Select(x => x.Text)).ToLower();
                return Regex.IsMatch(head, rx) && numCount(p) >= 12 && !Regex.IsMatch(head, @"\bnotes? to the\b|\bcontents\b|\bindex\b");
            };
            var plPages = pages.Where(p => isStmt(p, @"statement of (consolidated )?(profit or loss|income|comprehensive income)|income statement|statement of profit")).ToList();
            var bsPages = pages.Where(p => isStmt(p, @"statement of (consolidated )?financial position|balance sheet")).ToList();
            var cfPages = pages.Where(p => isStmt(p, @"statement of (consolidated )?cash flows?|cash flows? statement")).ToList();
            if (plPages.Count == 0) res.Why["revenue"] = res.Why["opProfit"] = res.Why["npOwners"] = "Income statement page not recognised in this PDF.";
            if (bsPages.Count == 0) res.Why["assets"] = res.Why["liabilities"] = res.Why["equity"] = "Statement of financial position not recognised in this PDF.";
            if (cfPages.Count == 0) res.Why["cfo"] = res.Why["capex"] = "Cash-flow statement not recognised in this PDF.";

            // income statement
            foreach (var p in plPages.Take(2))
            {
                var layout = Columns(p, annual);
                bool inProfitAttr = false;
                string carry = null;
                foreach (var ln in p.Lines)
                {
                    var l = Split(ln, carry);
                    if (l.Nums.Count == 0) { carry = l.Label.Length > 0 && l.Label.Length < 90 ? l.Label : null; if (ProfitAttrHeader.IsMatch(l.Label) && !CompAttrHeader.IsMatch(l.Label)) inProfitAttr = true; if (CompAttrHeader.IsMatch(l.Label)) inProfitAttr = false; continue; }
                    carry = null;
                    string lab = l.Label.ToLower();
                    if (CompAttrHeader.IsMatch(lab)) inProfitAttr = false;
                    foreach (var m in new[] { "revenue", "opProfit" })
                        if (!res.Hits.Any(h => h.Metric == m) && Rx[m].IsMatch(lab)) Add(res, m, l, layout, p.Index);
                    if (!res.Hits.Any(h => h.Metric == "npOwners") && (OwnersInline.IsMatch(lab) || (inProfitAttr && OwnersLine.IsMatch(lab))))
                        Add(res, "npOwners", l, layout, p.Index);
                    if (ProfitAttrHeader.IsMatch(lab) && !CompAttrHeader.IsMatch(lab)) inProfitAttr = true;
                }
            }
            if (!res.Hits.Any(h => h.Metric == "npOwners") && plPages.Count > 0) res.Why["npOwners"] = "No 'profit attributable to owners' line found on the income statement (issuer may present only total profit); left blank rather than substituting total profit.";
            foreach (var p in bsPages.Take(2))
            {
                var layout = Columns(p, true); layout.Months = new[] { 0, 0, 0, 0 };
                string carry = null;
                foreach (var ln in p.Lines)
                {
                    var l = Split(ln, carry);
                    if (l.Nums.Count == 0) { carry = l.Label.Length < 90 ? l.Label : null; continue; }
                    carry = null; string lab = l.Label.ToLower();
                    if (!res.Hits.Any(h => h.Metric == "assets") && Rx["assets"].IsMatch(lab)) Add(res, "assets", l, layout, p.Index);
                    if (!res.Hits.Any(h => h.Metric == "liabilities") && Rx["liabilities"].IsMatch(lab)) Add(res, "liabilities", l, layout, p.Index);
                    if (!res.Hits.Any(h => h.Metric == "equity" && h.Label != null && !Regex.IsMatch(h.Label, "^total equity$", RegexOptions.IgnoreCase)) && Rx["equityOwners"].IsMatch(lab))
                    { res.Hits.RemoveAll(h => h.Metric == "equity"); Add(res, "equity", l, layout, p.Index); }
                    if (!res.Hits.Any(h => h.Metric == "equity") && Rx["equityTotal"].IsMatch(lab)) Add(res, "equity", l, layout, p.Index);
                }
            }
            foreach (var p in cfPages.Take(2))
            {
                var layout = Columns(p, annual);
                // cash-flow statements present cumulative periods only
                if (!annual) { int ytd = layout.Months.Max(); layout = new Layout { Cols = 2, Months = new[] { ytd, ytd }, PriorIdx = 1 }; }
                string carry = null;
                foreach (var ln in p.Lines)
                {
                    var l = Split(ln, carry);
                    if (l.Nums.Count == 0) { carry = l.Label.Length < 90 ? l.Label : null; continue; }
                    carry = null; string lab = l.Label.ToLower();
                    if (!res.Hits.Any(h => h.Metric == "cfo") && Rx["cfo"].IsMatch(lab)) Add(res, "cfo", l, layout, p.Index);
                    if (!res.Hits.Any(h => h.Metric == "capex") && Rx["capex"].IsMatch(lab)) Add(res, "capex", l, layout, p.Index);
                }
            }
            return res;
        }

        class Layout { public int Cols = 2; public int[] Months = { 12, 12 }; public int PriorIdx = 1; public bool[] IsPrior = { false, true }; }

        // Detect columns of a statement page: annual (current, prior) or interim (3M cur/prior + YTD cur/prior in either order)
        static Layout Columns(PdfPage p, bool annual)
        {
            var lay = new Layout();
            // typical number of numeric columns on the page
            var counts = new List<int>();
            foreach (var ln in p.Lines) { var l = Split(ln, null); int big = l.Nums.Count(x => x.HasValue && Math.Abs(x.Value) >= 1000); if (big >= 2) counts.Add(big); }
            int cols = counts.Count == 0 ? 2 : counts.GroupBy(c => c).OrderByDescending(g => g.Count()).ThenByDescending(g => g.Key).First().Key;
            cols = Math.Max(2, Math.Min(4, cols));
            string head = string.Join(" ", p.Lines.Take(18).Select(x => x.Text)).ToLower();
            if (annual || cols < 4)
            {
                int m = annual ? 12 : 0;
                if (!annual) { var mm = Regex.Match(head, @"\b(three|six|nine|3|6|9)[- ]months?"); m = mm.Success ? MonthsOf(mm.Groups[1].Value) : 3; }
                lay.Cols = cols; lay.Months = Enumerable.Repeat(m, cols).ToArray(); lay.IsPrior = Enumerable.Range(0, cols).Select(i => i % 2 == 1).ToArray();
            }
            else
            {
                int iThree = Idx(head, new[] { "three months", "three-month", "3 months", "3-month", "quarter ended" });
                var ytdM = Regex.Match(head, @"\b(six|nine|6|9)[- ]months?");
                int iYtd = ytdM.Success ? ytdM.Index : -1; int ytd = ytdM.Success ? MonthsOf(ytdM.Groups[1].Value) : 9;
                bool qFirst = iThree >= 0 && (iYtd < 0 || iThree < iYtd);
                lay.Cols = 4;
                lay.Months = qFirst ? new[] { 3, 3, ytd, ytd } : new[] { ytd, ytd, 3, 3 };
                lay.IsPrior = new[] { false, true, false, true };
            }
            // years ascending in header => current period is the right-hand column of each pair
            var yrs = Regex.Matches(head, @"\b(20\d\d)\b").Cast<Match>().Select(x => int.Parse(x.Value)).ToList();
            if (yrs.Count >= 2 && yrs[0] < yrs[1]) lay.IsPrior = lay.IsPrior.Select(b => !b).ToArray();
            return lay;
        }
        static int Idx(string s, string[] keys) { int best = -1; foreach (var k in keys) { int i = s.IndexOf(k, StringComparison.Ordinal); if (i >= 0 && (best < 0 || i < best)) best = i; } return best; }
        static int MonthsOf(string w) { switch (w) { case "three": case "3": return 3; case "six": case "6": return 6; case "nine": case "9": return 9; } return 3; }

        static void Add(FsResult res, string metric, L l, Layout lay, int page)
        {
            var v = Pick(l, lay.Cols);
            if (v.Length == 0) return;
            int n = Math.Min(v.Length, lay.Cols);
            bool any = false;
            for (int i = 0; i < n; i++)
            {
                if (!v[i].HasValue) continue;
                if (metric == "opProfit" || metric == "revenue") { /* accept */ }
                // only keep current-period columns plus the prior-period column of the same duration
                res.Hits.Add(new FsHit { Metric = metric, Label = l.Label, Line = l.Raw.Length > 160 ? l.Raw.Substring(0, 160) : l.Raw, Value = v[i].Value, Page = page, Months = lay.Months[i], Prior = lay.IsPrior[i] });
                any = true;
            }
            if (!any) res.Why[metric] = "Line found on page " + page + " but its value cells were blank or unreadable.";
        }
    }
}
