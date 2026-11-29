# Investment simulation: first version (29 Nov 2026)

Virtual money only. No order leaves the application. Fills are decided by the application from the price service's stored observations.

## Scope
- **Single user.** The desk is a local, single-user application, so the simulation runs in one named local profile, "Local simulation" (`sim_profile.id = 'local'`), in this installation's database (`sim_*` tables).
- **Persistence.** Balances, holdings, orders and history survive restarts and upgrades.
- **Test profiles** are flagged `is_test` and are only used by the automated tests.
- **Wallets** are per currency and funded once, with unique ledger occurrence IDs:

  | Wallet | Starting balance |
  |---|---|
  | EGP | 100,000 |
  | SAR | 25,000 |
  | AED | 25,000 |
  | USD | 5,000 |

- **Listing currency.** A listing trades from the wallet of its own currency. A USD-quoted UAE listing uses USD. If funds are short, the ticket offers an explicit simulated conversion showing its rate, sources and spread.

## Execution (simulated)
- **Eligibility.** An order can be filled only by an observation made after it was submitted: same listing, accepted by the price service, in the listing's trading currency. A day order accepts only its own session.
- **Data modes:**
  - Delayed intraday observations, such as the EGX market watch (about 15 min behind), fill at the observed price.
  - Session-date-only sources fill at that session's close and are labelled "end-of-day simulation".
  - Daily high and low are never used.
- **Order types:**
  - **Market:** the first eligible observation.
  - **Limit:** a buy fills at or below the limit, a sell at or above, at the observed price.
  - **Stop:** triggers when an observation is at or beyond the stop and fills at that observation's price, so a gap through the stop fills at the gapped price.
- **Validity.** A day order lives for one session: today's if submitted before the close, otherwise the next. Good-till-cancelled lasts up to 90 days. A closed market means the order waits for the next session.
- **Assumptions:**
  - full fills only, no partial fills;
  - no bid/ask spread, because the sources publish none;
  - fees of 0.10% for EG/SA/AE and 0% for US;
  - slippage of 0 bps;
  - FX spread of 0.25%.

  All are simulation assumptions, editable in Settings and not a brokerage schedule. Market and stop buys reserve 5% above the reference price until they fill.
- **Evidence.** Each fill stores the quote id, observation time, session, provider, quote type, rule, mode, slippage and fees.
- **Evaluation.** A background loop, independent of financial extraction, evaluates orders every 30 s. While a market is open it requests a fresh observation for listings with pending orders every 3 min. Opening a page never evaluates orders.
- **Safety:**
  - Orders, cancellations, fills and conversions run under one lock inside a single database transaction.
  - Submissions are idempotent per ticket key, so double-clicks and retries create one order.
  - Concurrent orders cannot spend the same cash or sell the same shares.

## Holdings and returns
- **Shares.** Whole shares only; a fractional remainder from a split can only be sold with "sell all".
- **Average-cost method.** Buy fees are added to cost. A sale removes cost in proportion to the shares sold. Realized gain is proceeds after fees minus the removed cost.
- **Net worth** is cash plus holdings. Reserved cash is part of cash and is never counted twice.
- **Limitations are explicit.** A holding without a quote, or a currency without an FX rate, is excluded and flagged, never valued at zero. Stale quotes are flagged.
- **Investment gain** = net worth − net contributions, both at current FX. The return % uses Modified Dietz since the account started.

## Contributions
- **Settings:** amount, day of month, start date and enabled, per wallet; default zero.
- **Timing:** credited at 00:00 Asia/Riyadh. A day beyond a month's end uses the last day.
- **No duplicates:** each occurrence has the unique ID `profile:currency:YYYY-MM`, so missed months are credited once on resume, dated to their scheduled day.
- **Changes** apply to future occurrences only.

## Corporate actions (first version)
- **Splits** with a whole-number ratio, from the stored Yahoo history, are applied to shares held before the split date:
  - cost basis is unchanged;
  - pending orders' quantity and prices are adjusted;
  - chart markers use the chart's split adjustment.
- **Cash dividends** are credited on the ex-date for shares held before it. The payment date is not available.
- **Everything else**, for example a non-whole split ratio, is listed as "needs review" and not applied.
- **Each action** is recorded once.

## Verified
- **Engine:** 16 automated tests on an isolated database with deterministic test quotes (provider `test-sim`): `tests/test_sim.py`.
- **Browser, on a test instance with a database snapshot:**
  - Egypt directory → Trade → ticket → review → submit → position → portfolio;
  - monthly top-up, currency conversion, ledger and reporting currency;
  - a real fill from a live EGX observation made after submission.
