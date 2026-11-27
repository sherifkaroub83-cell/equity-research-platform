// Market directory (listing roster) adapters.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;

namespace ERP
{
    public class Venue
    {
        public string Id, Country, Name, Short;
        public Venue(string id, string country, string name, string shortName) { Id = id; Country = country; Name = name; Short = shortName; }
    }

    public static class Rosters
    {
        public static readonly Venue[] Venues = {
            new Venue("EG-EGX", "EG", "Egyptian Exchange (EGX)", "EGX"),
            new Venue("SA-MAIN", "SA", "Saudi Exchange – Main Market", "Main Market"),
            new Venue("SA-NOMU", "SA", "Saudi Exchange – Nomu (Parallel Market)", "Nomu"),
            new Venue("AE-ADX", "AE", "Abu Dhabi Securities Exchange (ADX)", "ADX"),
            new Venue("AE-DFM", "AE", "Dubai Financial Market (DFM)", "DFM"),
            new Venue("AE-NASDAQDUBAI", "AE", "Nasdaq Dubai (equities)", "Nasdaq Dubai"),
            new Venue("US-NASDAQ", "US", "Nasdaq", "Nasdaq"),
            new Venue("US-NYSE", "US", "New York Stock Exchange (NYSE)", "NYSE"),
            new Venue("US-NYSEAMERICAN", "US", "NYSE American", "NYSE American"),
        };
        public static readonly string[] Countries = { "EG", "SA", "AE", "US" };

        public static void Refresh(Store st, Run run, string country)
        {
            switch (country)
            {
                case "US": US(st, run); break;
                case "SA": SA(st, run); break;
                case "AE": AE(st, run); break;
                case "EG": EG(st, run); break;
                default: run.Log("Unknown market " + country); break;
            }
        }

        // ---------------------------------------------------------------- merge into the local store
        // Never deletes records. A record missing from a complete roster is flagged missingSince
        // ("not in latest source roster"), never "delisted". An incomplete roster leaves flags untouched.
        static void Merge(Store st, Run run, Dictionary<string, object> src, string venueId, List<Dictionary<string, object>> fresh,
                          Dictionary<string, object> meta)
        {
            string rel = "listings/" + venueId + ".json";
            var doc = st.LoadD(rel);
            var oldList = J.L(doc.ContainsKey("records") ? doc["records"] : null);
            var byKey = new Dictionary<string, Dictionary<string, object>>();
            foreach (var o in oldList) { var d = J.D(o); if (d != null) byKey[J.S(d, "key")] = d; }
            string now = U.Now();
            int prevActive = byKey.Values.Count(d => J.S(d, "missingSince") == null);
            bool complete = fresh.Count > 0 && (prevActive == 0 || fresh.Count >= 0.8 * prevActive);
            var seen = new HashSet<string>();
            string[] fields = { "ticker", "name", "nameAr", "exchange", "sector", "isin", "secType", "issuerId", "listingDate" };
            int added = 0, changed = 0, unchanged = 0;
            foreach (var r in fresh)
            {
                string key = J.S(r, "key"); if (key == null || seen.Contains(key)) continue; seen.Add(key);
                Dictionary<string, object> cur;
                if (!byKey.TryGetValue(key, out cur))
                {
                    r["firstSeen"] = now; r["lastSeen"] = now; byKey[key] = r; added++; continue;
                }
                var diffs = new List<object>();
                foreach (var f in fields)
                {
                    string a = J.S(cur, f), b = J.S(r, f);
                    if (b != null && a != b) { diffs.Add(J.O("field", f, "from", a, "to", b, "at", now)); cur[f] = r[f]; }
                }
                bool reappeared = J.S(cur, "missingSince") != null;
                if (reappeared) { cur.Remove("missingSince"); diffs.Add(J.O("field", "status", "from", "not in roster", "to", "listed", "at", now)); }
                cur["lastSeen"] = now;
                if (diffs.Count > 0) { var h = J.List(cur, "changes"); h.AddRange(diffs); while (h.Count > 10) h.RemoveAt(0); changed++; }
                else unchanged++;
            }
            int flagged = 0;
            if (complete)
            {
                foreach (var kv in byKey)
                    if (!seen.Contains(kv.Key) && J.S(kv.Value, "missingSince") == null) { kv.Value["missingSince"] = now; flagged++; }
            }
            else if (fresh.Count > 0)
            {
                meta["warning"] = "Source returned " + fresh.Count + " records vs " + prevActive + " previously; treated as incomplete, no records flagged.";
            }
            Run.Inc(src, "added", added); Run.Inc(src, "changed", changed + flagged); Run.Inc(src, "unchanged", unchanged);
            foreach (var kv in meta) doc[kv.Key] = kv.Value;
            var v = Venues.First(x => x.Id == venueId);
            doc["venue"] = venueId; doc["country"] = v.Country; doc["name"] = v.Name;
            doc["retrievedAt"] = now;
            doc["counts"] = J.O("imported", byKey.Values.Count(d => J.S(d, "missingSince") == null), "notInLatestRoster", byKey.Values.Count(d => J.S(d, "missingSince") != null),
                                 "addedThisRun", added, "changedThisRun", changed, "flaggedThisRun", flagged,
                                 "excluded", meta.ContainsKey("excluded") ? meta["excluded"] : null, "sourceRows", meta.ContainsKey("sourceRows") ? meta["sourceRows"] : null);
            doc["records"] = byKey.Values.OrderBy(d => J.S(d, "ticker") ?? J.S(d, "name")).Cast<object>().ToList();
            st.Save(rel, doc);
            run.Log("  " + venueId + ": " + fresh.Count + " listings in source; added " + added + ", changed " + changed + ", flagged not-in-roster " + flagged);
        }

        static Dictionary<string, object> Excl(Dictionary<string, int> m) { var d = new Dictionary<string, object>(); foreach (var kv in m) d[kv.Key] = kv.Value; return d; }
        static void Bump(Dictionary<string, int> m, string k) { int v; m.TryGetValue(k, out v); m[k] = v + 1; }

        // ---------------------------------------------------------------- USA: NasdaqTrader symbol directory + SEC CIK map
        public static string Classify(string name, out string secType)
        {
            string n = name ?? "";
            secType = null;
            if (Regex.IsMatch(n, @"\bwarrants?\b", RegexOptions.IgnoreCase)) return "warrant";
            if (Regex.IsMatch(n, @"\brights?\b", RegexOptions.IgnoreCase) && !Regex.IsMatch(n, @"copyright", RegexOptions.IgnoreCase)) return "right";
            if (Regex.IsMatch(n, @"\bunits?\b", RegexOptions.IgnoreCase)) return "unit";
            if (Regex.IsMatch(n, @"\b(notes?|debentures?|bonds?)\b|\d(\.\d+)?%.*\bdue\b|\bdue \d{4}\b", RegexOptions.IgnoreCase)) return "debt";
            if (Regex.IsMatch(n, @"preferred|preference|\bpfd\b|perpetual|depositary shares?,? each representing (a )?1/\d+|\bseries [a-z]\b.*\b(cumulative|redeemable)\b", RegexOptions.IgnoreCase)) return "preferred";
            if (Regex.IsMatch(n, @"\bfund\b|closed[- ]end|\betns?\b|exchange[- ]traded|\bmunicipal\b|\bincome trust\b", RegexOptions.IgnoreCase)) return "fund";
            if (Regex.IsMatch(n, @"american depositary|depositary (shares?|receipts?)|\bADSs?\b|\bADRs?\b", RegexOptions.IgnoreCase)) secType = "Depositary receipt (ADR/ADS)";
            else { var m = Regex.Match(n, @"\bClass ([A-Z])\b"); secType = m.Success ? "Class " + m.Groups[1].Value + " shares" : (Regex.IsMatch(n, "ordinary share", RegexOptions.IgnoreCase) ? "Ordinary shares" : "Common stock"); }
            return null;
        }
        static string IssuerName(string securityName)
        {
            string s = securityName ?? "";
            int i = s.IndexOf(" - ", StringComparison.Ordinal);
            if (i > 0) return s.Substring(0, i).Trim();
            s = Regex.Replace(s, @"\s+(Class [A-Z] )?(Common Stock|Common Shares|Ordinary Shares|Common Units|Shares of Beneficial Interest|Subordinate Voting Shares)\b.*$", "", RegexOptions.IgnoreCase);
            return s.Trim();
        }
        public static string NormTicker(string t) { return (t ?? "").Trim().ToUpperInvariant().Replace('.', '-').Replace('/', '-').Replace("$", "-P"); }

        static void US(Store st, Run run)
        {
            // CIK map (issuer identity): SEC company_tickers_exchange.json
            var cik = new Dictionary<string, string>();
            var secSrc = run.Source("sec:company_tickers_exchange", "SEC EDGAR ticker→CIK map (issuer identity)", "https://www.sec.gov/files/company_tickers_exchange.json");
            var sr = Http.Get("https://www.sec.gov/files/company_tickers_exchange.json", Http.SecUA);
            if (sr.Ok)
            {
                try
                {
                    var j = J.D(Json.Parse(sr.Text));
                    foreach (var row in J.L(j["data"]))
                    {
                        var a = J.L(row);
                        string c = ((long)(double)a[0]).ToString("D10");
                        string t = NormTicker(Convert.ToString(a[2]));
                        if (!cik.ContainsKey(t)) cik[t] = c;
                    }
                    secSrc["unchanged"] = cik.Count;
                    run.Finish(secSrc, true, null);
                }
                catch (Exception e) { run.Finish(secSrc, false, "parse: " + e.Message); }
            }
            else run.Finish(secSrc, false, sr.Error);
            if (cik.Count == 0) { var cached = st.LoadD("cache/us-cik.json"); foreach (var kv in cached) cik[kv.Key] = Convert.ToString(kv.Value); }
            else { var d = new Dictionary<string, object>(); foreach (var kv in cik) d[kv.Key] = kv.Value; st.Save("cache/us-cik.json", d); }

            // Nasdaq-listed
            {
                string url = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt";
                var src = run.Source("nasdaqtrader:nasdaqlisted", "NasdaqTrader symbol directory – nasdaqlisted.txt", url);
                var r = Http.Get(url, Http.BrowserUA);
                if (!r.Ok) run.Finish(src, false, r.Error);
                else
                {
                    try
                    {
                        var lines = r.Text.Replace("\r", "").Split('\n');
                        if (!lines[0].StartsWith("Symbol|Security Name")) throw new Exception("unexpected header: " + lines[0]);
                        string created = null; var recs = new List<Dictionary<string, object>>(); var ex = new Dictionary<string, int>(); int rows = 0;
                        foreach (var ln in lines.Skip(1))
                        {
                            if (ln.StartsWith("File Creation Time")) { created = ln.Split('|')[0].Replace("File Creation Time:", "").Trim(); continue; }
                            var f = ln.Split('|'); if (f.Length < 7) continue; rows++;
                            if (f[3] == "Y") { Bump(ex, "test issue"); continue; }
                            if (f[6] == "Y") { Bump(ex, "ETF"); continue; }
                            string sec; string why = Classify(f[1], out sec);
                            if (why != null) { Bump(ex, why); continue; }
                            string t = NormTicker(f[0]); string c; cik.TryGetValue(t, out c);
                            recs.Add(J.O("key", "US:NASDAQ:" + f[0], "ticker", f[0], "name", IssuerName(f[1]), "securityName", f[1], "exchange", "US-NASDAQ",
                                "secType", sec, "marketTier", f[2] == "Q" ? "Global Select" : f[2] == "G" ? "Global Market" : f[2] == "S" ? "Capital Market" : f[2],
                                "issuerId", c != null ? "US-" + c : "US-T-" + t, "cik", c));
                        }
                        if (recs.Count < 1000) throw new Exception("only " + recs.Count + " equity rows parsed");
                        Merge(st, run, src, "US-NASDAQ", recs, J.O("source", J.O("name", "NasdaqTrader Symbol Directory (Nasdaq-listed securities file)", "url", url, "kind", "official exchange download (pipe-delimited)"),
                            "sourceTimestamp", created, "sourceRows", rows, "excluded", Excl(ex),
                            "coverage", J.O("status", "complete", "note", "Full Nasdaq-listed file processed (no pagination). Excluded via the file's ETF/test-issue flags and security-name rules: warrants, rights, units, notes, preferred, funds.")));
                        run.Finish(src, true, null);
                    }
                    catch (Exception e) { run.Finish(src, false, e.Message); }
                }
            }
            // Other-listed (NYSE, NYSE American; others excluded)
            {
                string url = "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt";
                var src = run.Source("nasdaqtrader:otherlisted", "NasdaqTrader symbol directory – otherlisted.txt (NYSE, NYSE American)", url);
                var r = Http.Get(url, Http.BrowserUA);
                if (!r.Ok) run.Finish(src, false, r.Error);
                else
                {
                    try
                    {
                        var lines = r.Text.Replace("\r", "").Split('\n');
                        if (!lines[0].StartsWith("ACT Symbol|Security Name")) throw new Exception("unexpected header: " + lines[0]);
                        string created = null; var nyse = new List<Dictionary<string, object>>(); var amex = new List<Dictionary<string, object>>();
                        var exN = new Dictionary<string, int>(); var exA = new Dictionary<string, int>(); int rowsN = 0, rowsA = 0, other = 0;
                        foreach (var ln in lines.Skip(1))
                        {
                            if (ln.StartsWith("File Creation Time")) { created = ln.Split('|')[0].Replace("File Creation Time:", "").Trim(); continue; }
                            var f = ln.Split('|'); if (f.Length < 7) continue;
                            string exch = f[2];
                            if (exch != "N" && exch != "A") { other++; continue; }
                            var ex = exch == "N" ? exN : exA; if (exch == "N") rowsN++; else rowsA++;
                            if (f[6] == "Y") { Bump(ex, "test issue"); continue; }
                            if (f[4] == "Y") { Bump(ex, "ETF"); continue; }
                            string sec; string why = Classify(f[1], out sec);
                            if (why != null) { Bump(ex, why); continue; }
                            string t = NormTicker(f[0]); string c; cik.TryGetValue(t, out c);
                            string vid = exch == "N" ? "US-NYSE" : "US-NYSEAMERICAN";
                            (exch == "N" ? nyse : amex).Add(J.O("key", "US:" + (exch == "N" ? "NYSE" : "NYSEAM") + ":" + f[0], "ticker", f[0], "name", IssuerName(f[1]), "securityName", f[1],
                                "exchange", vid, "secType", sec, "issuerId", c != null ? "US-" + c : "US-T-" + t, "cik", c));
                        }
                        if (nyse.Count < 500) throw new Exception("only " + nyse.Count + " NYSE equity rows parsed");
                        var srcMeta = J.O("name", "NasdaqTrader Symbol Directory (other-listed securities file)", "url", url, "kind", "official download (pipe-delimited)");
                        Merge(st, run, src, "US-NYSE", nyse, J.O("source", srcMeta, "sourceTimestamp", created, "sourceRows", rowsN, "excluded", Excl(exN),
                            "coverage", J.O("status", "complete", "note", "All rows with exchange code N (NYSE) processed. ETFs/test issues excluded via file flags; warrants, rights, units, notes, preferred and funds excluded by security-name rules.")));
                        Merge(st, run, src, "US-NYSEAMERICAN", amex, J.O("source", srcMeta, "sourceTimestamp", created, "sourceRows", rowsA, "excluded", Excl(exA),
                            "coverage", J.O("status", "complete", "note", "All rows with exchange code A (NYSE American) processed, same exclusion rules.")));
                        run.Log("  (" + other + " rows on NYSE Arca, Cboe, IEX and other venues are outside scope and not imported)");
                        run.Finish(src, true, null);
                    }
                    catch (Exception e) { run.Finish(src, false, e.Message); }
                }
            }
        }

        // ---------------------------------------------------------------- Saudi Arabia: Saudi Exchange search service (Main + Nomu)
        static void SA(Store st, Run run)
        {
            string url = "https://www.saudiexchange.sa/tadawul.eportal.theme.helper/ThemeSearchUtilityServlet";
            var src = run.Source("tadawul:search", "Saudi Exchange securities search service (Main Market + Nomu)", url);
            var r = Http.Get(url, Http.BrowserUA);
            if (!r.Ok) { run.Finish(src, false, r.Error); return; }
            try
            {
                var all = J.L(Json.Parse(r.Text));
                var main = new List<Dictionary<string, object>>(); var nomu = new List<Dictionary<string, object>>();
                var exM = new Dictionary<string, int>(); var exS = new Dictionary<string, int>(); int rowsM = 0, rowsS = 0;
                var other = new Dictionary<string, int>();
                foreach (var o in all)
                {
                    var d = J.D(o); string mt = J.S(d, "market_type");
                    if (mt != "M" && mt != "S") { Bump(other, mt ?? "?"); continue; }
                    var ex = mt == "M" ? exM : exS; if (mt == "M") rowsM++; else rowsS++;
                    string name = J.S(d, "companyNameEN") ?? J.S(d, "companyName");
                    if (Regex.IsMatch(name ?? "", @"\bREIT\b|\bfund\b|\bETF\b|sukuk", RegexOptions.IgnoreCase)) { Bump(ex, "fund/REIT"); continue; }
                    string sym = J.S(d, "symbol");
                    var rec = J.O("key", "SA:" + sym, "ticker", sym, "name", name, "nameAr", J.S(d, "companyNameAR"), "tradingName", J.S(d, "tradingNameEn"), "tradingNameAr", J.S(d, "tradingNameAr"),
                                  "exchange", mt == "M" ? "SA-MAIN" : "SA-NOMU", "isin", J.S(d, "isin"), "secType", "Ordinary shares", "issuerId", "SA-" + sym);
                    (mt == "M" ? main : nomu).Add(rec);
                }
                if (main.Count < 150) throw new Exception("only " + main.Count + " Main Market equities parsed");
                var srcMeta = J.O("name", "Saudi Exchange securities search service (ThemeSearchUtilityServlet)", "url", url, "kind", "official exchange JSON used by saudiexchange.sa search");
                Merge(st, run, src, "SA-MAIN", main, J.O("source", srcMeta, "sourceRows", rowsM, "excluded", Excl(exM),
                    "coverage", J.O("status", "complete", "note", "Whole market-type M list processed in one response (no pagination). Funds/REITs excluded by name; sukuk, ETFs, derivatives and funds use other market types and are not imported. Sector is not supplied by this source.")));
                Merge(st, run, src, "SA-NOMU", nomu, J.O("source", srcMeta, "sourceRows", rowsS, "excluded", Excl(exS),
                    "coverage", J.O("status", "complete", "note", "Whole market-type S (Nomu) list processed. Sector not supplied by this source.")));
                var ot = new StringBuilder(); foreach (var kv in other) ot.Append(kv.Key + "=" + kv.Value + " ");
                run.Log("  other instrument types in source (not imported): " + ot);
                run.Finish(src, true, null);
            }
            catch (Exception e) { run.Finish(src, false, e.Message); }
        }

        // ---------------------------------------------------------------- UAE: DFM directory (DFM + Nasdaq Dubai); ADX unavailable
        static void AE(Store st, Run run)
        {
            string url = "https://api2.dfm.ae/web/widgets/v1/data";
            var src = run.Source("dfm:FreshSecuritiesLists", "DFM listed-securities directory (DFM + Nasdaq Dubai)", url + " (Command=FreshSecuritiesLists)");
            var en = Http.Post(url, "Command=FreshSecuritiesLists&Language=en&lang=en", "application/x-www-form-urlencoded");
            if (!en.Ok) { run.Finish(src, false, en.Error); }
            else
            {
                try
                {
                    var je = J.D(Json.Parse(en.Text));
                    var ar = Http.Post(url, "Command=FreshSecuritiesLists&Language=ar&lang=ar", "application/x-www-form-urlencoded");
                    var arName = new Dictionary<string, string>();
                    if (ar.Ok) { try { foreach (var o in J.L(J.D(Json.Parse(ar.Text))["Equities"])) { var d = J.D(o); arName[J.S(d, "SecuritySymbol")] = J.S(d, "FullName"); } } catch { } }
                    var dfm = new List<Dictionary<string, object>>(); var ndq = new List<Dictionary<string, object>>();
                    var exD = new Dictionary<string, int>(); var exN = new Dictionary<string, int>(); int rowsD = 0, rowsN = 0;
                    foreach (var o in J.L(je["Equities"]))
                    {
                        var d = J.D(o); string exch = J.S(d, "Exchange"); bool isD = exch == "DFM";
                        var ex = isD ? exD : exN; if (isD) rowsD++; else rowsN++;
                        if (J.B(d, "IsLinked")) { Bump(ex, "rights issue / linked symbol"); continue; }
                        if (!J.B(d, "Active")) { Bump(ex, "inactive in source (suspended/delisted)"); continue; }
                        string sym = J.S(d, "SecuritySymbol");
                        string an; arName.TryGetValue(sym, out an);
                        var rec = J.O("key", "AE:" + (isD ? "DFM" : "NDQD") + ":" + sym, "ticker", sym, "name", J.S(d, "FullName"), "nameAr", an,
                            "exchange", isD ? "AE-DFM" : "AE-NASDAQDUBAI", "sector", J.S(d, "Sector"), "listingDate", J.S(d, "ListingDate"),
                            "secType", "Ordinary shares", "issuerId", "AE-" + sym);
                        (isD ? dfm : ndq).Add(rec);
                    }
                    int etf = J.L(je.ContainsKey("ETFs") ? je["ETFs"] : null).Count, funds = J.L(je.ContainsKey("Funds") ? je["Funds"] : null).Count, reits = J.L(je.ContainsKey("REITs") ? je["REITs"] : null).Count;
                    if (dfm.Count < 30) throw new Exception("only " + dfm.Count + " active DFM equities parsed");
                    var srcMeta = J.O("name", "DFM listed-securities directory (FreshSecuritiesLists)", "url", "https://www.dfm.ae/the-exchange/market-information/listed-securities/equities", "kind", "official exchange website data service (public, no key)");
                    Merge(st, run, src, "AE-DFM", dfm, J.O("source", srcMeta, "sourceRows", rowsD, "excluded", Excl(exD),
                        "coverage", J.O("status", "complete", "note", "Whole Equities list processed (single response). ETFs (" + etf + "), funds (" + funds + "), REITs (" + reits + "), bonds and sukuk are separate lists in the source and are not imported. Inactive and rights-issue symbols excluded.")));
                    Merge(st, run, src, "AE-NASDAQDUBAI", ndq, J.O("source", srcMeta, "sourceRows", rowsN, "excluded", Excl(exN),
                        "coverage", J.O("status", "complete", "note", "Nasdaq Dubai equities as carried in DFM's combined directory (nasdaqdubai.com not cross-checked). Inactive symbols excluded.")));
                    run.Finish(src, true, null);
                }
                catch (Exception e) { run.Finish(src, false, e.Message); }
            }
            // ADX: no permitted machine-readable roster.
            var adx = st.LoadD("listings/AE-ADX.json");
            adx["venue"] = "AE-ADX"; adx["country"] = "AE"; adx["name"] = "Abu Dhabi Securities Exchange (ADX)";
            adx["source"] = J.O("name", "None available", "url", "https://www.adx.ae/all-equities", "kind", "not retrieved");
            adx["coverage"] = J.O("status", "not retrieved", "note", "ADX's website loads its company list from an API that requires a token issued to the website (anonymous requests return 401 Unauthorized). No official downloadable list was found. Third-party lists found were dated Jan 2024 and are not used.");
            if (!adx.ContainsKey("records")) adx["records"] = new List<object>();
            adx["counts"] = J.O("imported", J.L(adx["records"]).Count);
            st.Save("listings/AE-ADX.json", adx);
            run.Log("  AE-ADX: not retrieved (no permitted machine-readable source)");
        }

        // ---------------------------------------------------------------- Egypt: EGX "All listed securities – Stocks"
        static void EG(Store st, Run run)
        {
            string url = "https://www.egx.com.eg/en/ListedStocks.aspx";
            var src = run.Source("egx:listedstocks", "EGX all listed securities – stocks (English + Arabic pages)", url);
            var r = Http.Get(url, Http.BrowserUA);
            if (!r.Ok) { run.Finish(src, false, r.Error); return; }
            try
            {
                var rows = ParseEgx(r.Text);
                if (rows.Count < 100) throw new Exception("only " + rows.Count + " rows parsed (page may have returned a bot-protection challenge)");
                var arNames = new Dictionary<string, string>();
                var ar = Http.Get("https://www.egx.com.eg/ar/ListedStocks.aspx", Http.BrowserUA);
                if (ar.Ok) foreach (var a in ParseEgx(ar.Text)) arNames[a[1]] = a[0];
                var recs = new List<Dictionary<string, object>>();
                foreach (var a in rows)
                {
                    string an; arNames.TryGetValue(a[1], out an);
                    recs.Add(J.O("key", "EG:EGX:" + a[1], "ticker", null, "isin", a[1], "name", a[0], "nameAr", an, "sector", a[2], "exchange", "EG-EGX",
                                 "secType", "Ordinary shares", "issuerId", "EG-" + a[1]));
                }
                Merge(st, run, src, "EG-EGX", recs, J.O("source", J.O("name", "EGX – All Listed Securities: Stocks (ListedStocks.aspx)", "url", url, "kind", "official exchange web page (single server-rendered table)"),
                    "sourceRows", rows.Count, "excluded", J.O(),
                    "coverage", J.O("status", "complete", "note", "The stocks page renders every listed stock in one table (no pagination); bonds, funds, ETFs and sukuk are on separate pages and are not imported. Trading symbols are not on this page (only on bot-protected company pages), so listings are identified by ISIN." + (ar.Ok ? "" : " Arabic page could not be fetched; Arabic names missing."))));
                run.Finish(src, true, null);
            }
            catch (Exception e) { run.Finish(src, false, e.Message); }
        }
        static List<string[]> ParseEgx(string html)
        {
            // Each grid row: <span id="..._lblName">Name</span> (inside a nested table) ... <td>ISIN</td><td>Sector</td>
            var res = new List<string[]>();
            var isinRx = new Regex(@"<td[^>]*>\s*(EG[A-Z0-9]{10})\s*</td>\s*<td[^>]*>([\s\S]*?)</td>", RegexOptions.IgnoreCase);
            foreach (Match nm in Regex.Matches(html, @"_lblName""[^>]*>([\s\S]*?)</span>", RegexOptions.IgnoreCase))
            {
                int from = nm.Index + nm.Length;
                var m = isinRx.Match(html, from);
                if (!m.Success || m.Index - from > 6000) continue;
                res.Add(new[] { U.Html(nm.Groups[1].Value), m.Groups[1].Value, U.Html(m.Groups[2].Value) });
            }
            // de-duplicate (nested tables can repeat a row)
            return res.GroupBy(x => x[1]).Select(g => g.First()).ToList();
        }
    }
}
