# Listed-company directory audit (2026-11-28)

Every figure below comes from the reconciliation runs stored in the `roster_check` table (report JSON) and from the
database before and after them. Definitions:

* **Company** = an issuer with a primary listing on that exchange (what the directory, search and price refresh show).
* **Listing** = a tradable equity line: ordinary/common shares, other share classes, depositary receipts, USD lines, preferred lines on EGX.
* **Instruments** = every row of the exchange's own list, by type (funds, ETFs, REITs, rights, warrants, units, bonds/sukuk are counted, not shown as companies).
* A row missing from a download is never treated as a delisting; status changes need the source's own flag.

## Before and after, by exchange

| Exchange | Source and date | Expected (definition) | Before: visible companies / listings | After: companies / listings | Recovered | Corrected | Remaining discrepancies |
|---|---|---|---|---|---|---|---|
| AE-ADX | third-party lists, 2026-11-28 | unverified - stockanalysis 102, twelvedata-adx 83 (third-party lists; ADX's own list is token-protected) | 102 / 102 | 104 / 104 | 2: DRIVE Emirates Driving Company, MULTIPLY Multiply Group LLP | - | 2 rows in one third-party list only (not added) |
| AE-DFM | dfm: 2026-11-28T10:18:57Z | 66 (active DFM equities in DFM's official directory (inactive and rights symbols excluded)) | 66 / 66 | 66 / 66 | 0 | - | 3 rows in one third-party list only (not added) |
| AE-NASDAQDUBAI | dfm: 2026-11-28T10:18:57Z | 6 (active Nasdaq Dubai equities in DFM's official directory) | 6 / 6 | 6 / 6 | 0 | - | none |
| EG-EGX | egx-page: 2026-11-28 09:43 UTC (saved file EGX-ListedStocks-en-2026-11-26.html) | 260 (equity rows (ordinary shares, USD lines, preferred line) on the official EGX listed-stocks page) | 260 / 260 | 261 / 261 | 1: EGS74801C019 Vertika Inc. | 23 tickers set after ISIN verification; duplicates prevented: ticker-only rows linked to the stored ISIN | 35 rows in one third-party list only (not added); SMEs market: no official list saved; only individually verified SME companies included; 86 listings still without a ticker (resolved gradually, ISIN-verified) |
| SA-MAIN | saudi-exchange: 2026-11-28 09:43 UTC (saved file saudiexchange-securities-M-S-2026-11-26.json) | 274 (Main Market equities on the official Saudi Exchange securities list) | 274 / 274 | 274 / 274 | 0 | - | none |
| SA-NOMU | saudi-exchange: 2026-11-28 09:43 UTC (saved file saudiexchange-securities-M-S-2026-11-26.json) | 146 (Nomu equities on the official Saudi Exchange securities list) | 146 / 146 | 146 / 146 | 0 | - | none |
| US-CBOE | nasdaqtrader: file created 1127202621:33 (cached copy from 2026-11-28 10:04 UTC) | 1 (common/ordinary shares, share classes, depositary receipts and limited partnership units in the NasdaqTrader directory) | 0 / 0 | 1 / 1 | 1: CBOE Cboe Global Markets, Inc. Comm | 1,070 US companies with only Class A/B/C shares made visible (market-wide); limited partnerships (MLPs) no longer excluded as 'units' | none |
| US-NASDAQ | nasdaqtrader: file created 1127202621:33 (cached copy from 2026-11-28 10:04 UTC) | 3,398 (common/ordinary shares, share classes, depositary receipts and limited partnership units in the NasdaqTrader directory) | 2,651 / 3,396 | 3,378 / 3,403 | 7: ARLP Alliance Resource Partners, L., DMLP Dorchester Minerals, L.P. - Co, EVO Evotec SE - American Depositar, IEP Icahn Enterprises L.P. - Depos, MMLP Martin Midstream Partners L.P., PAA Plains All American Pipeline,  … | 1,070 US companies with only Class A/B/C shares made visible (market-wide); limited partnerships (MLPs) no longer excluded as 'units' | 2 stored listings not on the official list this run (kept as listed) |
| US-NYSE | nasdaqtrader: file created 1127202621:33 (cached copy from 2026-11-28 10:04 UTC) | 1,903 (common/ordinary shares, share classes, depositary receipts and limited partnership units in the NasdaqTrader directory) | 1,618 / 1,925 | 1,919 / 1,946 | 21: BEP Brookfield Renewable Partners , BSM Black Stone Minerals, L.P. Com, CAPL CrossAmerica Partners LP Commo, CQP Cheniere Energy Partners, LP C, DKL Delek Logistics Partners, L.P., DLNG Dynagas LNG Partners LP Common … | 1,070 US companies with only Class A/B/C shares made visible (market-wide); limited partnerships (MLPs) no longer excluded as 'units' | 2 stored listings not on the official list this run (kept as listed) |
| US-NYSEAMERICAN | nasdaqtrader: file created 1127202621:33 (cached copy from 2026-11-28 10:04 UTC) | 241 (common/ordinary shares, share classes, depositary receipts and limited partnership units in the NasdaqTrader directory) | 211 / 240 | 241 / 241 | 1: NEN New England Realty Associates  | 1,070 US companies with only Class A/B/C shares made visible (market-wide); limited partnerships (MLPs) no longer excluded as 'units' | none |
| US-NYSEARCA | nasdaqtrader: file created 1127202621:33 (cached copy from 2026-11-28 10:04 UTC) | 3 (common/ordinary shares, share classes, depositary receipts and limited partnership units in the NasdaqTrader directory) | 0 / 0 | 1 / 3 | 3: ESBA Empire State Realty OP, L.P. S, FISK Empire State Realty OP, L.P. S, OGCP Empire State Realty OP, L.P. S | 1,070 US companies with only Class A/B/C shares made visible (market-wide); limited partnerships (MLPs) no longer excluded as 'units' | none |
| US-TXSE | SEC company_tickers_exchange.json + stockanalysis quote pages, 2026-11-28 | 10 companies (companies whose registrant venue is TXSE in SEC's file and which traded in the last 30 days (the NasdaqTrader directory has no TXSE venue)) | 0 / 0 | 10 / 10 | 10: ET Energy Transfer LP, SUN Sunoco LP, CFR CULLEN/FROST BANKERS, INC., DDS DILLARD'S, INC., TXCP TEXAS CAPITAL BANCSHARES INC/T, IBOC INTERNATIONAL BANCSHARES CORP … | 1,070 US companies with only Class A/B/C shares made visible (market-wide); limited partnerships (MLPs) no longer excluded as 'units' | none |

## Segments (companies with a primary listing)

| Exchange | Segment | Companies |
|---|---|---|
| AE-ADX | (not stated) | 104 |
| AE-DFM | (not stated) | 66 |
| AE-NASDAQDUBAI | (not stated) | 6 |
| EG-EGX | Main market | 259 |
| EG-EGX | SMEs market (Nile) | 1 |
| EG-EGX | (not stated) | 1 |
| SA-MAIN | Main Market | 274 |
| SA-NOMU | Nomu - Parallel Market | 146 |
| US-CBOE | (not stated) | 1 |
| US-NASDAQ | Capital Market | 1,410 |
| US-NASDAQ | Global Select Market | 1,269 |
| US-NASDAQ | Global Market | 697 |
| US-NASDAQ | (not stated) | 5 |
| US-NYSE | (not stated) | 1,919 |
| US-NYSEAMERICAN | (not stated) | 241 |
| US-NYSEARCA | (not stated) | 1 |
| US-TXSE | (not stated) | 10 |

## Instruments on each official list (rows, by type)

| Exchange | Source | Instruments |
|---|---|---|
| EG-EGX | egx-page | equity 259, fund 3, right 2, preferred 1 |
| SA-MAIN | saudi-exchange | equity 274, fund 17, reit 2 |
| SA-NOMU | saudi-exchange | equity 146, fund 1 |
| AE-DFM | dfm | equity 98, right 13, fund 11, etf 3, reit 3 |
| AE-NASDAQDUBAI | dfm | equity 20, fund 3 |
| US-NASDAQ | nasdaqtrader | equity 2,472, etf 1,298, equity-class 737, warrant 357, unit 248, depositary-receipt 189, preferred 106, right 103, debt 57, fund 33, test 8 |
| US-NYSE | nasdaqtrader | equity 1,490, preferred 353, equity-class 290, fund 267, debt 133, depositary-receipt 123, etf 81, warrant 79, right 37, unit 23, test 12 |
| US-NYSEAMERICAN | nasdaqtrader | equity 204, equity-class 28, fund 28, preferred 17, warrant 17, depositary-receipt 9, debt 5, test 5, unit 1 |
| US-NYSEARCA | nasdaqtrader | etf 2,762, debt 12, equity 3, test 3, fund 1, preferred 1 |
| US-CBOE | nasdaqtrader | etf 1,677, debt 3, test 2, equity 1 |
| US-IEX | nasdaqtrader | test 3 |

## The two named examples

* **Memphis Pharmaceuticals & Chemical Industries** (ممفيس للأدوية والصناعات الكيماوية), EGX main market, ISIN EGS38351C010, ticker MPCI, listed and trading. It was in the directory as "Memphis Pharmaceuticals" but without its ticker or Arabic name, so searching MPCI or the Arabic name found nothing. Now found by English and Arabic names, MPCI and ISIN.
* **Vertika for Industry & Trade** (فرتيكا للصناعة والتجارة), EGX SMEs market (Nile), ISIN EGS74801C019, ticker VERT, listed since April 2013 and trading. It was missing because the EGX import read only the main-market page. Added from Twelve Data's reference list, confirmed by the hand-verified identity file (EGX notice, Mubasher); found by English and Arabic names (also the spelling فيرتيكا), VERT and ISIN.

## Third-party rows not added (review list)

Third-party reference lists also carry securities that are no longer listed - for example Ezz Steel (ESRS, EGS3C251C013), delisted from EGX on 13 March 2025 - so a row in one such list alone is never added. Rows below need the official SMEs-market list or an exchange notice.

| Market | Source | Exchange | Identifier | Name | Reason |
|---|---|---|---|---|---|
| EG | twelvedata | EG-EGX | EGS21451C017 | Delta Construction & Rebuilding | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS221U1C016 | Al Fanar Contracting Co. | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS23OD1C015 | Heibco for Commercial Investment | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS30301C013 | Souhag National Food Industries | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS30AJ1C016 | International Dry Ice Company-  | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS32131C012 | Nile Cotton Ginning | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS38311C014 | Paint & Chemicals Industries (P | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS38461C017 | Advanced Pharmaceutical Packagi | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS3A0A1C016 | Modern Shorouk Printing & Packa | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS3C181C012 | Suez Cement | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS3C251C013 | Ezz Steel | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS3C311C015 | Torah Cement | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS3D041C017 | EL Ezz Aldekhela Steel  -   Ale | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS3E071C013 | EGS3E071C013.EGP | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS3E3B1C014 | Integrated Engineering Group | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS3H051C012 | Alexandria Cement | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS3I1D1C015 | Union Pharmacist Company for Medicine Ltd. | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS3J041C011 | Modern Company for water proofi | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS47021C018 | United Arab Shipping | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS48271C018 | Egypt - South Africa for Commun | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS521T1C016 | Rekaz Financial Holding Co. | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS550K1C019 | International Business Machines Corporation | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS551D1C017 | El-Barbary Investment Group | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS60171C013 | National Bank Of Kuwait- Egypt- | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS655Y1C017 | Utopia Inc. | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS659O1C015 | MISR Kuwait Investment & Trading Co. | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS65AL1C010 | First Investment Co. and Real Estate Ltd. | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS65AN1C018 | Arab Development & Real Estate Company | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS69071C016 | The Holding Company for Financi | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS70011C019 | Egyptian International Tourism  | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS74081C018 | Global Telecom Holding | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS745W1C011 | Al Moasher for Programming | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | twelvedata | EG-EGX | EGS774M1C017 | Fitness Prime For Health Clubs S.A.E | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| EG | stockanalysis | EG-EGX | FAITA | Faisal Islamic Bank of Egypt | no ISIN on the provider profile - not linked or added |
| EG | stockanalysis | EG-EGX | MAAL | Marseille Almasreia Alkhalegeya For Holding Investment SAE | no ISIN on the provider profile - not linked or added |
| AE | twelvedata-adx | AE-ADX | BILDCO | Abu Dhabi National Company for Building Materials P.J.S.C. | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| AE | twelvedata-adx | AE-ADX | GFH | GFH Financial Group B.S.C. | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| AE | twelvedata-dfm | AE-DFM | GNAV | Gulf Navigation Holding PJSC | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| AE | twelvedata-dfm | AE-DFM | SSUD | Al Salam Bank Sudan PLC | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |
| AE | twelvedata-dfm | AE-DFM | TAKAFUL | Takaful Emarat - Insurance (PSC) | in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed |

## Stored listings not on the official list this run (kept as listed)

| Exchange | Identifier | Name |
|---|---|---|
| US-NASDAQ | HCTI | Healthcare Triangle, Inc. - Common Stock |
| US-NASDAQ | VVOS | Vivos Therapeutics, Inc. - Common Stock |
| US-NYSE | BOW | Bowhead Specialty Holdings Inc. Common Stock |
| US-NYSE | DV | DoubleVerify Holdings, Inc. Common Stock |

## Stored as companies, but the official security name suggests another instrument (kept, for review)

44 listings imported earlier as companies carry names that read as closed-end funds, preferred lines or notes. They are left visible and unchanged: the classification comes from name rules, and hiding a company on a name rule alone could hide a real company. Confirm and reclassify by hand where right.

| Exchange | Ticker | Name | Name rule suggests |
|---|---|---|---|
| US-NASDAQ | CDZIP | Cadiz, Inc. - Depositary Shares | preferred |
| US-NASDAQ | MNSBP | MainStreet Bancshares, Inc. - Depositary Shares | preferred |
| US-NASDAQ | WAFDP | WaFd, Inc. - Depositary Shares | preferred |
| US-NYSE | BCAT | BlackRock Capital Allocation Term Trust Common Shares of Beneficial Interest | fund |
| US-NYSE | BDJ | Blackrock Enhanced Equity Dividend Trust | fund |
| US-NYSE | BGR | BlackRock Energy and Resources Trust | fund |
| US-NYSE | BGY | Blackrock Enhanced International Dividend Trust | fund |
| US-NYSE | BME | Blackrock Health Sciences Trust | fund |
| US-NYSE | BMEZ | BlackRock Health Sciences Term Trust Common Shares of Beneficial Interest | fund |
| US-NYSE | BOE | Blackrock Enhanced Global Dividend Trust Common Shares of Beneficial Interest | fund |
| US-NYSE | BST | BlackRock Science and Technology Trust Common Shares of Beneficial Interest | fund |
| US-NYSE | BSTZ | BlackRock Science and Technology Term Trust Common Shares of Beneficial Interest | fund |
| US-NYSE | BTX | BlackRock Technology and Private Equity Term Trust Common Shares of Beneficial Interest | fund |
| US-NYSE | BUI | BlackRock Utility, Infrastructure & Power Opportunities Trust | fund |
| US-NYSE | BXDC | Blackstone Digital Infrastructure Trust Inc. Common Stock | fund |
| US-NYSE | CCZ | Comcast Holdings ZONES | debt |
| US-NYSE | ECAT | BlackRock ESG Capital Allocation Term Trust Common Shares of Beneficial Interest | fund |
| US-NYSE | EQH$A | Equitable Holdings, Inc. Depositary Shares | preferred |
| US-NYSE | FINS | Angel Oak Financial Strategies Income Term Trust Common Shares of Beneficial Interest | fund |
| US-NYSE | GAB | Gabelli Equity Trust, Inc. (The) Common Stock | fund |
| US-NYSE | GGT | Gabelli Multi-Media Trust, Inc. (The) Common Stock | fund |
| US-NYSE | GGZ | Gabelli Global Small and Mid Cap Value Trust (The) Common Shares of Beneficial Interest | fund |
| US-NYSE | GJH | Synthetic Fixed-Income Securities Inc 6.375% (STRATS) Cl A-1 | debt |
| US-NYSE | GJO | Synthetic Fixed-Income Securities, Inc. on behalf of STRATS(SM) Trust for Wal-Mart Stores, Inc. Securities, Series 2004-5 | debt |
| US-NYSE | GJP | Synthetic Fixed-Income Securities, Inc. on behalf of STRATS (SM) Trust for Dominion Resources, Inc. Securities, Series 2005-6, Floating Rate Structured Repackaged Asset-Backed Trust Securities (STRATS) Certificates | debt |
| US-NYSE | GJR | Synthetic Fixed-Income Securities, Inc. STRATS Trust for Procter&Gamble Securities, Series 2006-1 | debt |
| US-NYSE | GJS | Goldman Sachs Group Securities STRATS Trust for Goldman Sachs Group Securities, Series 2006-2 | debt |
| US-NYSE | GJT | Synthetic Fixed-Income Securities, Inc. Floating Rate Structured Repackaged Asset-Backed Trust Securities Certificates, Series 2006-3 | debt |
| US-NYSE | GRX | The Gabelli Healthcare & Wellness Trust Common Shares of Beneficial Interest | fund |
| US-NYSE | GUT | Gabelli Utility Trust (The) Common Stock | fund |
| US-NYSE | IGI | Western Asset Investment Grade Opportunity Trust Inc. Common Stock | fund |
| US-NYSE | JHI | John Hancock Investors Trust Common Stock | fund |
| US-NYSE | JHS | John Hancock Income Securities Trust Common Stock | fund |
| US-NYSE | LEO | BNY Mellon Strategic Municipals, Inc. Common Stock | fund |
| US-NYSE | MET$E | MetLife, Inc. Depositary Shares  | preferred |
| US-NYSE | PINE | Alpine Income Property Trust, Inc. Common Stock | fund |
| US-NYSE | RGT | Royce Global Trust, Inc. Common Stock | fund |
| US-NYSE | RMT | Royce Micro-Cap Trust, Inc. Common Stock | fund |
| US-NYSE | RVT | Royce Small-Cap Trust, Inc. Common Stock | fund |
| US-NYSE | TFC$I | Truist Financial Corporation Depositary Shares | preferred |
| US-NYSE | TVC | Tennessee Valley Authority Common Stock | debt |
| US-NYSE | TVE | Tennessee Valley Authority | debt |
| US-NYSE | VGM | Invesco Trust for Investment Grade Municipals Common Stock (DE) | fund |
| US-NYSE | VTN | Invesco Trust for Investment Grade New York Municipals Common Stock | fund |

## US venues outside the NasdaqTrader directory (SEC registrant venue)

SEC lists 14 tickers on TXSE and 44 on Cboe; 57 of them are not in the directory under any US venue.

| Ticker | Name | SEC venue | In directory |
|---|---|---|---|
| AAAU | Goldman Sachs Physical Gold ETF | CBOE | no |
| ARKB | Ark 21Shares Bitcoin ETF | CBOE | no |
| ATMP | BARCLAYS BANK PLC | CBOE | no |
| BRZD | BANK OF MONTREAL /CAN/ | CBOE | no |
| BRZL | BANK OF MONTREAL /CAN/ | CBOE | no |
| BTCO | Invesco Galaxy Bitcoin ETF | CBOE | no |
| BTCW | WisdomTree Bitcoin Fund | CBOE | no |
| CBOE | Cboe Global Markets, Inc. | CBOE | yes |
| CECO | CECO ENVIRONMENTAL CORP | TXSE | no |
| CFR | CULLEN/FROST BANKERS, INC. | TXSE | no |
| CFR.PB | CULLEN/FROST BANKERS, INC. | TXSE | no |
| DDS | DILLARD'S, INC. | TXSE | no |
| DDT | DILLARD'S, INC. | TXSE | no |
| ET | Energy Transfer LP | TXSE | no |
| ET.PI | Energy Transfer LP | TXSE | no |
| ETHV | VanEck Ethereum ETF | CBOE | no |
| EZBC | Franklin Templeton Digital Holdings Trust | CBOE | no |
| EZET | Franklin Ethereum Trust | CBOE | no |
| EZPZ | Franklin Crypto Trust | CBOE | no |
| FBTC | Fidelity Wise Origin Bitcoin Fund | CBOE | no |
| FETH | Fidelity Ethereum Fund | CBOE | no |
| HODL | VanEck Bitcoin ETF | CBOE | no |
| HYGD | BANK OF MONTREAL /CAN/ | CBOE | no |
| HYGU | BANK OF MONTREAL /CAN/ | CBOE | no |
| IBOC | INTERNATIONAL BANCSHARES CORP | TXSE | no |
| JPND | BANK OF MONTREAL /CAN/ | CBOE | no |
| JPNU | BANK OF MONTREAL /CAN/ | CBOE | no |
| LQDD | BANK OF MONTREAL /CAN/ | CBOE | no |
| LQDU | BANK OF MONTREAL /CAN/ | CBOE | no |
| OBK | Origin Bancorp, Inc. | TXSE | no |
| QETH | Invesco Galaxy Ethereum ETF | CBOE | no |
| QSOL | Invesco Galaxy Solana ETF | CBOE | no |
| SMHD | BANK OF MONTREAL /CAN/ | CBOE | no |
| SMHU | BANK OF MONTREAL /CAN/ | CBOE | no |
| SUN | Sunoco LP | TXSE | no |
| SUNC | SunocoCorp LLC | TXSE | no |
| SVIX | VS Trust | CBOE | no |
| SVXY | ProShares Trust II | CBOE | no |
| TAPR | BARCLAYS BANK PLC | CBOE | no |
| TAWN | BANK OF MONTREAL /CAN/ | CBOE | no |
| TETH | 21Shares Ethereum Staking ETF | CBOE | no |
| TOXR | 21Shares XRP ETF | CBOE | no |
| TPEI | BANK OF MONTREAL /CAN/ | CBOE | no |
| TRXS | Canary Staked TRX ETF | CBOE | no |
| TSOL | 21Shares Solana Staking ETF | CBOE | no |
| TXCP | TEXAS CAPITAL BANCSHARES INC/TX | TXSE | no |
| TXCP.PB | TEXAS CAPITAL BANCSHARES INC/TX | TXSE | no |
| USAC | USA Compression Partners, LP | TXSE | no |
| UVIX | VS Trust | CBOE | no |
| UVXY | ProShares Trust II | CBOE | no |
| VIXM | ProShares Trust II | CBOE | no |
| VIXY | ProShares Trust II | CBOE | no |
| VXX | BARCLAYS BANK PLC | CBOE | no |
| VXZ | BARCLAYS BANK PLC | CBOE | no |
| XLCD | BANK OF MONTREAL /CAN/ | CBOE | no |
| XLCU | BANK OF MONTREAL /CAN/ | CBOE | no |
| XLPD | BANK OF MONTREAL /CAN/ | CBOE | no |
| XLPU | BANK OF MONTREAL /CAN/ | CBOE | no |
