# EGX directory: SMEs market (Nile) reconciliation, 28 Nov 2026

## Why the SME retrieval failed

- **Wrong URLs at first.** The importer and the first manual attempts asked for guessed EGX paths. The real page is `https://www.egx.com.eg/en/nilex.aspx` (Arabic: `/ar/Nilex.aspx`).
- **Bot challenge on the right URL.** A plain GET of `/en/nilex.aspx` and `/ar/Nilex.aspx` returns HTTP 200 with 6,720 bytes: an F5 "TSPD" JavaScript challenge page that sets `TS…` cookies and contains no table. Every egx.com.eg route behaves the same for scripted clients.
- **Automated browser blocked.** Headless Chrome driven over CDP was reset by the server (`ERR_CONNECTION_RESET`) before rendering.
- **Not the cause:** rendering, pagination or segment selection. A normal browser passes the challenge and shows the full SMEs Market tab on a single page (the screenshot provided).

The challenge was not circumvented. The page comes into the app through the browser, as a browser-assisted import:

| Route | Result |
|---|---|
| GET `https://www.egx.com.eg/en/nilex.aspx` | 200, 6,720-byte TSPD challenge, no data |
| GET `https://www.egx.com.eg/ar/Nilex.aspx` | 200, same challenge |
| Headless Chrome (CDP) on `/en/nilex.aspx` | `ERR_CONNECTION_RESET` |
| User's browser, SMEs Market tab | Works: 14 rows for the session of 26 Nov 2026 |

## What the official page covers

- **Market watch, not a register.** The SMEs Market tab lists the securities that **traded in the session**: 14 rows for 26 Nov 2026, all on one page with no pagination.
- **What's missing.** Companies with no trades that day and suspended companies are absent, so the page alone cannot prove the segment is complete.
- **Instruments.** It mixes companies and instruments. Row 14, *Subscription Rights Of Integrated Engineering Group S.A.E -3*, is a right.

## Import (repeatable)

**Input.** `app/rosters.py` → `src_egx_sme_page()` reads the newest of two inputs in `data\inbox`:

- `EGX-SME-<date>.html`: the page saved from the browser (Ctrl+S). The parser takes the session date and the rows, plus any ISIN or code in the company links.
- `EGX-SME-capture-<session>.json`: a dated transcription. `reports/EGX-SME-capture-2026-11-26.json` is the one used here, transcribed from the screenshot. Its closes agree with Yahoo's 26 Nov closes for the tickers Yahoo carries.

**Identity.** `egx_sme()` establishes each row's identity in this order:

1. **Ticker.** From egxbot (exact EGX name) or startamarkets (same name).
2. **ISIN.** From the Twelve Data ISIN, mapped to that ticker by OpenFIGI (exchange codes EY/EC).
3. **Link or create.** By ISIN, then ticker, then name.
4. **Arabic name.** Taken from startamarkets and stored as a searchable alias.
5. **Session quote.** The official close is stored, so Vertika now has a price.

**Rights** are linked to their issuer and are not counted as companies.

**Directory-only SME companies.** Companies tagged SMEs by egxbot and also listed by startamarkets are added with a note that they did not trade in the captured session. A tag from one directory alone is reported, not added.

**Refresh.** *Refresh company list* repeats all of this. A second run from the browser added 0, updated 0 and kept 272 companies.

## Results

| | Before | After |
|---|---|---|
| Companies (EGX) | 261 | **272** |
| Main market | 259 (incl. 2 USD lines counted as companies) | **257** |
| SMEs market (Nile) | 1 (Vertika) | **15** |
| Unclassified | 1 (QALA preferred as its own company) | **0** |
| Listings (all trading lines) | 261 | **275** (3 additional share lines) |
| Instruments that are not companies | — | 3 funds, 2 rights, 1 preferred (main list) + 1 right (SMEs market watch) |

**Count definitions:**
- **Companies:** issuers with a current line on the exchange; each company is counted once.
- **Listings:** every stored trading line.
- **Share classes:** lines beyond a company's main line.
- **Instruments:** rows on the exchange's own lists by type.

**Companies recovered (SMEs market, official market watch of 26 Nov 2026):**

| Ticker | ISIN | Company | Close |
|---|---|---|---|
| RKAZ | EGS521T1C016 | REKAZ Financial Holding | 4.03 |
| IBCT | EGS550K1C019 | International Business Corporation For Trading and Agencies | 10.19 |
| BIGP | EGS551D1C017 | Barbary Investment Group (BIG) | 0.201 |
| UTOP | EGS655Y1C017 | UTOPIA | 83.66 |
| AMPI | EGS745W1C011 | Novida for Investment and Technology | 2.32 |
| FNAR | EGS221U1C016 | Al Fanar Contracting Construction Trade Import And Export Co | 9.50 |
| FIRE | EGS65AL1C010 | First Investment Company And Real Estate Development | 4.98 |
| INEG | EGS3E3B1C014 | Integrated Engineering Group S.A.E | 0.366 |
| ADRI | EGS65AN1C018 | Arab Development & Real Estate Investment | 12.83 |
| UPMS | EGS3I1D1C015 | Union Pharmacist Company For Medical Services and Investment | 9.37 |
| FTNS | EGS774M1C017 | Fitness Prime | 0.903 |
| HBCO | EGS23OD1C015 | Heibco for commercial investments & real estate development | 10.61 |
| VERT | EGS74801C019 | Vertika for Industry & Trade (already present; linked, price added) | 3.85 |

The subscription right (close 0.224) is linked to INEG.

**Added from two current directories** (did not trade on 26 Nov; ISIN not established):
- BIDI, El Badr Investment and Development
- MISR, MISR Intercontinental for Granite & Marble

**Share lines attached to their company** (ISIN issuer code + name):

| Line | ISIN | Attached to |
|---|---|---|
| Faisal Islamic Bank USD line | EGS60322C012 | Faisal EGP line, EGS60321C014 |
| QALA preferred | EGS73541P048 | QALAA, EGS73541C012 |
| Saudi Egyptian Investment & Finance $ | EGS67032C010 | the EGP line, EGS67031C012 |

The stand-alone records are left in place; nothing was deleted.

**Bad aliases removed and blocked.** Twelve Data names two Egyptian ISINs after unrelated US companies:
- EGS550K1C019 as "International Business Machines Corporation"
- EGS38161C013 as "Universal Electronics Inc."

A provider name that is another company's name is no longer stored as an alias.

## Remaining gaps

- **SMEs completeness.** SME companies with no trades on the captured session and not tagged by two directories can still be missing. The segment is marked **partial** in the app. To close it, save the SMEs Market tab on more sessions; each saved page adds whatever traded.
- **Conflicts kept as official.** egxbot tags MAAL (Egyptian Gulf Marseilia) and FERC (Ferchem Misr) as SMEs, but both appear on the official main-market page, so main market is kept.
- **Uncertain identity (3):**
  - MKIT: egxbot code only. OpenFIGI maps ISIN EGS659O1C015 (MISR Kuwait Investment & Trading) to it, but no current directory lists it.
  - FAITA: a stockanalysis ticker that is likely Faisal's USD line; no ISIN on its profile.
  - MAAL (stockanalysis spelling): no ISIN on its profile.
- **Not in any current directory, likely delisted (21).** Twelve Data rows such as Ezz Steel, Suez Cement, Torah Cement, Alexandria Cement, Global Telecom, NBK Egypt, United Arab Shipping, Nile Cotton Ginning and Paint & Chemicals. Not added.
- **33 main-market listings without a ticker.** Pending the ISIN-verified ticker check.

## News relevance

`app/newsrank.py` sorts headlines into four buckets:
- **disclosure:** company announcements and regulator releases.
- **markets:** results, deals, financing, listings, rates, trade and industry.
- **general:** other business-feed items.
- **off-topic:** lifestyle, culture, entertainment, sport and travel offers, plus search hits that only match the query word (the Google News "TASI" feed returns a rugby player named Tasi).

Off-topic items are hidden. The panel shows how many it hid and has a "Show them" toggle. Within a day, disclosures are listed first.
