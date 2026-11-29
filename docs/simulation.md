# Investment simulation

The simulation uses virtual money only. No order leaves the application. Fills are decided from the price service's
stored observations. The engine is [app/sim.py](../app/sim.py), and its tests are in
[tests/test_sim.py](../tests/test_sim.py).

The dated design reports are in [reports/simulation-2026-11-29.md](reports/simulation-2026-11-29.md) (v1 and v2).

## Simulations and setup

- **Several named simulations** live in the same database. Each is isolated: its own wallets, orders, positions,
  ledger and settings.
- **Draft first.** A new simulation starts as a draft, with no wallets, money or orders. Setup has four steps:
  markets, budgets with optional monthly top-ups, name and conditions, review.
- **Start Simulation** records the start time and funds each selected wallet once, keyed `<sim>:initial:<currency>`.
  Repeated or concurrent Start requests cannot fund it twice.
- **Duplicate setup** creates a new draft with the same markets, budgets, plans and conditions, but no history.
- **Renaming and settings changes** apply from then on and are recorded in `sim_audit`.

## Wallets and currencies

- **One wallet per market, in that market's currency:**

  | Market | Currency |
  |---|---|
  | Egypt | EGP |
  | Saudi Arabia | SAR |
  | UAE | AED |
  | USA | USD |

- **A listing trades only from its own market's wallet.** USD-quoted lines, such as some UAE and EGX listings, need a
  USD sub-balance inside that same wallet. It is funded by an explicit conversion whose rate, sources and spread cost
  are shown before you confirm.
- **Money never moves between markets implicitly.**
  - Opening budgets stay as their original ledger entries.
  - Later cash added or withdrawn is a dated `deposit` or `withdrawal`.

## Execution

| Rule | Detail |
|---|---|
| Eligible observation | Same listing, accepted by the price service, in the listing's trading currency, observed **after** submission. A day order accepts only its own session |
| Market order | Fills at the first eligible observation |
| Limit order | A buy fills at or below the limit, a sell at or above, at the observed price |
| Stop order | Triggers at or beyond the stop and fills at that observation's price, so a gap fills at the gapped price |
| Data modes | Delayed intraday observations (for example the EGX market watch) fill at the observed price. Session-date-only sources fill at that session's close and are labelled *end-of-day simulation*. Daily high and low are never used |
| Validity | **Day:** the current session if submitted before the close, otherwise the next one. **Good-till-cancelled:** up to 90 days |
| Fills | Full fills only. No bid/ask spread, because sources publish none |
| Costs (default assumptions, editable per simulation) | Fees 0.10% for Egypt, Saudi Arabia and the UAE, 0% for the USA. Slippage 0 bps. FX spread 0.25% |
| Reservation | Market and stop buys reserve 5% above the reference price until they fill |
| Evidence | Each fill stores quote id, observation time, session, provider, quote type, rule, mode, slippage and fees |

A background loop evaluates orders every 30 seconds, independent of financial extraction. While a market is open, it
asks for a fresh observation every 3 minutes for listings with pending orders. Opening a page never evaluates orders.

## Consistency guarantees

- **One transaction.** Orders, cancellations, fills, conversions and Start run under one lock in one database
  transaction.
- **No double spending.** Concurrent orders cannot spend the same cash or sell the same shares.
- **One order per ticket.** Submissions are idempotent per ticket key, so double-clicks and retries create one order.
- **The ledger is the record.** Wallet balances equal the ledger sum, and positions equal the trade history.

## Holdings and returns

- **Shares.** Whole shares only. A fractional remainder from a split can be sold only with *sell all*.
- **Average cost.**
  - Buy fees are added to cost.
  - A sale removes cost in proportion to the shares sold.
  - Realized gain is proceeds after fees minus the removed cost.
- **Net worth** = cash + holdings. Reserved cash is part of cash and never counted twice.
- **Missing data is shown, not hidden.** A holding without a quote, or a currency without an FX rate, is excluded and
  flagged, never valued at zero. Stale quotes are flagged.
- **Gain and return.** Investment gain = net worth − net money added, both at current FX. The return uses Modified
  Dietz since the start.

## Contributions

- **Settings, per market wallet:** amount, day of month, start date and enabled. The default is none.
- **Timing.** Credited at 00:00 Asia/Riyadh. A day beyond the month's end uses the last day of that month.
- **No duplicates.** Each occurrence has a unique id, so months missed while the app was closed are credited once, on
  resume, dated to their scheduled day.

## Corporate actions

- **Splits** with a whole-number ratio, from stored price history, are applied to shares held before the split date:
  - cost basis is unchanged;
  - pending orders are adjusted.
- **Cash dividends** are credited on the ex-date for shares held before it.
- **Anything else** is listed as *needs review* and not applied.
- **Each action** is recorded once.

## Migration from v1

On upgrade, the single v1 simulation became *My first simulation*, active since its original creation time:
- its currency wallets became the matching market wallets;
- ledger entries, orders and positions gained their market;
- its contribution plans carried over.

Nothing was deleted, and the migration is repeatable. A v1 conversion between two currencies that now belong to
different market wallets is relabelled `transfer_out`/`transfer_in`.
