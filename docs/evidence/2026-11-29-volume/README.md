# Trading activity: volume, traded value and trades (29 Nov 2026)

These checks ran on a test instance (port 8766, extraction disabled) against a copy of the database made with the SQLite
backup API. Each market's prices were refreshed once against the real sources. The footer and job panel are hidden in
every screenshot.

## Source comparison: Egyptian sample companies

The EGX market watch was fetched at the same moment as the refresh. For each company, the following were compared with
the source row:
- the stored `quote_latest` row;
- the stored `egx` daily bar;
- `/api/company/<id>/activity`;
- the last bar of `/api/company/<id>/prices`.

| Ticker | Source writeTime | Volume | Value (EGP) | Trades | Close | Stored and displayed |
|---|---|---|---|---|---|---|
| ETEL | 2026-11-29 15:35 | 958,657 | 130,875,469.87 | 2,682 | 137.00 | identical |
| ORAS | 2026-11-29 15:35 | 142,285 | 111,249,891.63 | 2,075 | 780.02 | identical |
| COMI | 2026-11-29 15:35 | 875,091 | 109,887,240.78 | 1,603 | 125.12 | identical |
| HRHO | 2026-11-29 15:35 | 3,284,732 | 88,705,682.30 | 1,248 | 26.82 | identical |
| EFID | 2026-11-29 15:35 | 798,492 | 17,009,889.50 | 1,305 | 21.00 | identical |

Each was observed 65 minutes after the 14:30 close, so the status is *final*.

The field meanings were checked against the data:
- **EGP lines:** `value / volume` lies within the session's price range (CRST 1.348 against a last price of 1.34;
  TMGH 80.35 against 81).
- **USD lines:** `value / volume` is the USD price times the EGP rate (MOIL 37.10 against 0.679 USD). The EGX `value`
  is therefore always in EGP.

## Split basis

Yahoo's daily history is already split-adjusted when it is retrieved, for both prices and volumes:
- **AAPL, 28 Aug 2020:** close 124.81 on 187.6 M shares. As traded, it was about 499 on about 47 M.
- **DTPP (EGX):** 60.5 on 21 Oct 2026 and 52.26 on 22 Oct, across a 4:1 split.

The chart previously divided Yahoo bars by the split factor a second time. That is now corrected: only splits after a
bar's retrieval are applied.

## History repair

STC (7010, Saudi Arabia) had 845 dates with a price but no volume from any provider (971 Yahoo bars, 2023 to 2026).
One queued repair filled all 971 from Yahoo's current response:
- each fill is logged in `price_bar_revision` as *volume filled*, with the old and new values;
- no prices changed;
- volume coverage went from 1,680 to 2,526 of 2,526 dates.

## Browser checks

Steps are in `steps.json` and `steps-responsive.json`; the output is in `browser-log.jsonl`.
- **COMI company page.** All five activity tiles were present. The relative volume was 0.29×: 875,091 shares against a
  20-of-20-session average of 3.01 M. The tooltip at 29 Nov shows OHLC, volume, traded value, trades and source `egx`.
- **Chart controls.** Drag-to-zoom narrows both panels together (88 bars). **Reset zoom** and the **Volume** toggle
  both work.
- **Saudi Aramco.** Volume came from Yahoo. Traded value and trades are explained as not published by that source.
- **EGX directory, most active by volume.** The ranking is ARAB, CRST, COPR, AREH, PHGC, LUTS. By traded value it is
  CRST, PHDC, ORHD, TMGH, ARAB, the same order as the source's own value ranking.
- **EGX 30.** The page shows a calculated traded value of EGP 750.56 m from the 13 of 30 known constituents. The
  incomplete membership is stated.
- **Layout.** No horizontal page scroll and no script errors at 1440, 1024, 768 and 390 px.
  - At 1024 px the directory had overflowed before this change (the grid column could not shrink). It now scrolls
    inside its card.
