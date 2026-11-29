"""SQLite storage for the equity research platform.

Design notes
- issuer = the reporting entity (financial statements, ownership, leadership attach here)
- listing = a listed security of an issuer on one exchange (prices, quotes, index membership attach here)
- every material observation points to a source_record (what was fetched, from where, when)
- natural keys + UNIQUE constraints make repeat extraction runs idempotent
"""
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("ERP_DB") or os.path.join(ROOT, "data", "research.db")

SCHEMA = r"""
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS market (
  code TEXT PRIMARY KEY,            -- EG, SA, AE, US
  name TEXT NOT NULL,
  currency TEXT NOT NULL,
  timezone TEXT NOT NULL,
  sort INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS exchange (
  code TEXT PRIMARY KEY,            -- EG-EGX, SA-MAIN, AE-DFM ...
  market TEXT NOT NULL REFERENCES market(code),
  name TEXT NOT NULL,
  short TEXT,
  mic TEXT,
  website TEXT
);

CREATE TABLE IF NOT EXISTS source_record (
  id INTEGER PRIMARY KEY,
  provider TEXT NOT NULL,           -- provider id from the registry
  kind TEXT NOT NULL,               -- quote, history, filing-index, filing-document, profile, roster, membership, index-level, news, legacy-import
  url TEXT,
  label TEXT,
  retrieved_at TEXT NOT NULL,
  http_status INTEGER,
  content_hash TEXT,
  note TEXT
);
CREATE INDEX IF NOT EXISTS ix_source_provider ON source_record(provider, kind);

CREATE TABLE IF NOT EXISTS issuer (
  id TEXT PRIMARY KEY,              -- e.g. EG-EGS48031C016, SA-7010, US-0000732717
  market TEXT NOT NULL REFERENCES market(code),
  name TEXT NOT NULL,
  legal_name TEXT,
  name_ar TEXT,
  sector TEXT,
  industry TEXT,
  kind TEXT NOT NULL DEFAULT 'operating',   -- operating | bank | insurer | holding
  description TEXT,
  description_source_id INTEGER REFERENCES source_record(id),
  website TEXT,
  logo BLOB,
  logo_mime TEXT,
  logo_source TEXT,
  fye_month INTEGER,
  reporting_currency TEXT,
  employees INTEGER,
  founded TEXT,
  hq TEXT,
  cik TEXT,
  profile_checked_at TEXT,
  profile_changed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_issuer_market ON issuer(market);

CREATE TABLE IF NOT EXISTS listing (
  id INTEGER PRIMARY KEY,
  issuer_id TEXT NOT NULL REFERENCES issuer(id),
  exchange_code TEXT NOT NULL REFERENCES exchange(code),
  ticker TEXT,
  isin TEXT,
  name TEXT NOT NULL,               -- security name as shown on the exchange roster
  name_ar TEXT,
  sec_type TEXT,
  currency TEXT,
  status TEXT NOT NULL DEFAULT 'listed',
  roster_key TEXT UNIQUE,           -- key from the exchange roster import
  roster_source_id INTEGER REFERENCES source_record(id),
  symbols TEXT,                     -- JSON {provider: symbol} once resolved
  resolution TEXT,                  -- JSON: how ticker/ISIN were resolved and verified
  first_seen TEXT,
  last_seen TEXT,
  is_primary INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_listing_issuer ON listing(issuer_id);
CREATE INDEX IF NOT EXISTS ix_listing_ticker ON listing(exchange_code, ticker);
CREATE INDEX IF NOT EXISTS ix_listing_isin ON listing(isin);

CREATE TABLE IF NOT EXISTS price_bar (
  listing_id INTEGER NOT NULL REFERENCES listing(id),
  d TEXT NOT NULL,                  -- trading date (exchange local)
  open REAL, high REAL, low REAL,
  close REAL NOT NULL,
  adj_close REAL,
  volume REAL,
  provider TEXT NOT NULL,
  source_id INTEGER REFERENCES source_record(id),
  first_seen TEXT NOT NULL,
  PRIMARY KEY (listing_id, d, provider)
);

CREATE TABLE IF NOT EXISTS corporate_action (
  listing_id INTEGER NOT NULL REFERENCES listing(id),
  d TEXT NOT NULL,
  kind TEXT NOT NULL,               -- dividend | split
  value REAL,
  detail TEXT,
  provider TEXT NOT NULL,
  source_id INTEGER REFERENCES source_record(id),
  PRIMARY KEY (listing_id, d, kind, provider)
);

CREATE TABLE IF NOT EXISTS quote (
  id INTEGER PRIMARY KEY,
  listing_id INTEGER NOT NULL REFERENCES listing(id),
  price REAL NOT NULL,
  prev_close REAL,
  change REAL,
  change_pct REAL,
  currency TEXT,
  obs_time TEXT NOT NULL,           -- when the price was observed at the venue (UTC ISO)
  trade_date TEXT,
  delay TEXT,                       -- end-of-day | delayed ~15 min | ...
  market_state TEXT,
  provider TEXT NOT NULL,
  source_id INTEGER REFERENCES source_record(id),
  retrieved_at TEXT NOT NULL,
  accepted INTEGER NOT NULL DEFAULT 1,
  reject_reason TEXT,
  UNIQUE (listing_id, provider, obs_time)
);
CREATE INDEX IF NOT EXISTS ix_quote_listing ON quote(listing_id, accepted, obs_time);

CREATE TABLE IF NOT EXISTS stock_index (
  id TEXT PRIMARY KEY,              -- EGX30, EGX70EWI, TASI ...
  market TEXT NOT NULL REFERENCES market(code),
  name TEXT NOT NULL,
  short TEXT NOT NULL,
  exchange_code TEXT,
  index_provider TEXT NOT NULL,     -- who calculates the index
  description TEXT,
  weighting TEXT,
  methodology_url TEXT,
  nominal_constituents INTEGER,
  currency TEXT,
  symbols TEXT,                     -- JSON {provider: symbol}
  sort INTEGER NOT NULL DEFAULT 0,
  featured INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS index_level (
  index_id TEXT NOT NULL REFERENCES stock_index(id),
  d TEXT NOT NULL,
  open REAL, high REAL, low REAL,
  close REAL NOT NULL,
  provider TEXT NOT NULL,
  source_id INTEGER REFERENCES source_record(id),
  first_seen TEXT NOT NULL,
  PRIMARY KEY (index_id, d, provider)
);

CREATE TABLE IF NOT EXISTS index_quote (
  id INTEGER PRIMARY KEY,
  index_id TEXT NOT NULL REFERENCES stock_index(id),
  value REAL NOT NULL,
  prev_close REAL,
  change REAL,
  change_pct REAL,
  obs_time TEXT NOT NULL,
  obs_kind TEXT,                    -- close | intraday | price date only
  provider TEXT NOT NULL,
  source_id INTEGER REFERENCES source_record(id),
  retrieved_at TEXT NOT NULL,
  UNIQUE (index_id, provider, obs_time)
);

-- Dated membership events as published by the index provider (additions / deletions with effective date)
CREATE TABLE IF NOT EXISTS membership_event (
  id INTEGER PRIMARY KEY,
  index_id TEXT NOT NULL REFERENCES stock_index(id),
  effective_date TEXT NOT NULL,
  announced_date TEXT,
  action TEXT NOT NULL CHECK (action IN ('add','remove','member')),
  name_in_source TEXT NOT NULL,
  listing_id INTEGER REFERENCES listing(id),
  match_method TEXT,
  weight REAL,
  source_id INTEGER REFERENCES source_record(id),
  document_url TEXT,
  document_label TEXT,
  note TEXT,
  UNIQUE (index_id, effective_date, action, name_in_source)
);

CREATE TABLE IF NOT EXISTS filing (
  id INTEGER PRIMARY KEY,
  issuer_id TEXT NOT NULL REFERENCES issuer(id),
  ext_id TEXT,                      -- accession number / provider document id
  provider TEXT NOT NULL,
  form TEXT,
  title TEXT,
  fiscal_year INTEGER,
  fiscal_period TEXT,
  period_end TEXT,
  published_at TEXT,
  url TEXT NOT NULL,
  basis TEXT,
  amends_id INTEGER REFERENCES filing(id),
  language TEXT,
  status TEXT,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  source_id INTEGER REFERENCES source_record(id),
  UNIQUE (issuer_id, url)
);
CREATE INDEX IF NOT EXISTS ix_filing_issuer ON filing(issuer_id, period_end);

-- One row per observation of a figure in one document. The same figure seen again in the
-- same document only refreshes last_confirmed; a different document creates another observation.
CREATE TABLE IF NOT EXISTS fin_fact (
  id INTEGER PRIMARY KEY,
  issuer_id TEXT NOT NULL REFERENCES issuer(id),
  metric TEXT NOT NULL,
  label TEXT,
  period_start TEXT,
  period_end TEXT NOT NULL,
  duration TEXT NOT NULL,           -- FY | Q | YTD | I (instant)
  months INTEGER,
  fiscal_year INTEGER,
  fiscal_period TEXT,
  value REAL NOT NULL,              -- in full currency units (already multiplied by scale)
  currency TEXT NOT NULL,
  scale_reported INTEGER,           -- scale the document used (1, 1000, 1e6)
  basis TEXT NOT NULL,              -- consolidated / standalone (+ standard)
  filing_id INTEGER REFERENCES filing(id),
  doc_key TEXT NOT NULL,            -- filing url or provider table identity (dedupe key part)
  source_id INTEGER REFERENCES source_record(id),
  source_url TEXT,
  page INTEGER,
  table_ref TEXT,
  method TEXT,
  ocr INTEGER NOT NULL DEFAULT 0,
  comparative INTEGER NOT NULL DEFAULT 0,
  published_at TEXT,
  extracted_at TEXT NOT NULL,
  first_seen TEXT NOT NULL,
  last_confirmed TEXT NOT NULL,
  note TEXT,
  UNIQUE (issuer_id, metric, period_end, duration, basis, doc_key)
);
CREATE INDEX IF NOT EXISTS ix_fact_issuer ON fin_fact(issuer_id, metric, period_end);

-- Figures the extractor looked for and could not find (kept distinct from zero)
CREATE TABLE IF NOT EXISTS fin_missing (
  issuer_id TEXT NOT NULL REFERENCES issuer(id),
  metric TEXT NOT NULL,
  period_end TEXT NOT NULL,
  reason TEXT,
  recorded_at TEXT NOT NULL,
  PRIMARY KEY (issuer_id, metric, period_end)
);

CREATE TABLE IF NOT EXISTS ownership (
  id INTEGER PRIMARY KEY,
  issuer_id TEXT NOT NULL REFERENCES issuer(id),
  holder TEXT NOT NULL,
  holder_type TEXT,
  pct REAL,
  as_of TEXT,
  is_controlling INTEGER NOT NULL DEFAULT 0,
  note TEXT,
  source_id INTEGER REFERENCES source_record(id),
  source_url TEXT,
  first_seen TEXT NOT NULL,
  last_confirmed TEXT NOT NULL,
  UNIQUE (issuer_id, holder, as_of)
);

CREATE TABLE IF NOT EXISTS person_role (
  id INTEGER PRIMARY KEY,
  issuer_id TEXT NOT NULL REFERENCES issuer(id),
  person TEXT NOT NULL,
  role TEXT NOT NULL,               -- Chief Executive Officer, Chairman, ...
  since TEXT,
  until TEXT,
  bio TEXT,
  bio_source_url TEXT,
  source_id INTEGER REFERENCES source_record(id),
  source_url TEXT,
  source_label TEXT,
  as_of TEXT,
  first_seen TEXT NOT NULL,
  last_confirmed TEXT NOT NULL,
  current INTEGER NOT NULL DEFAULT 1,
  UNIQUE (issuer_id, person, role)
);

CREATE TABLE IF NOT EXISTS extraction_run (
  id TEXT PRIMARY KEY,
  issuer_id TEXT REFERENCES issuer(id),
  scope TEXT NOT NULL,              -- company | market | index | legacy-import
  status TEXT NOT NULL,             -- queued | running | done | partial | failed
  started_at TEXT NOT NULL,
  finished_at TEXT,
  summary_text TEXT,
  summary TEXT                      -- JSON
);
CREATE INDEX IF NOT EXISTS ix_run_issuer ON extraction_run(issuer_id, started_at);

CREATE TABLE IF NOT EXISTS run_step (
  run_id TEXT NOT NULL REFERENCES extraction_run(id),
  seq INTEGER NOT NULL,
  stage TEXT NOT NULL,              -- resolve | quote | history | filings | figures | validate | profile | leadership | save
  provider TEXT,
  label TEXT NOT NULL,
  url TEXT,
  status TEXT NOT NULL,             -- pending | running | ok | unchanged | failed | skipped
  started_at TEXT,
  finished_at TEXT,
  detail TEXT,
  counts TEXT,                      -- JSON {added, changed, unchanged, conflicts}
  PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS run_change (
  id INTEGER PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES extraction_run(id),
  domain TEXT NOT NULL,             -- quote | price | filing | figure | profile | leadership | ownership
  item TEXT NOT NULL,
  change TEXT NOT NULL,             -- added | changed | unchanged | conflict | rejected
  old_value TEXT,
  new_value TEXT,
  ref TEXT
);
CREATE INDEX IF NOT EXISTS ix_change_run ON run_change(run_id);

-- Freshness per issuer and data domain: last attempt, last success, last change
-- Market extraction jobs: the selected company list is snapshotted into market_job_item when the job starts
CREATE TABLE IF NOT EXISTS market_job (
  id TEXT PRIMARY KEY,
  market TEXT NOT NULL,
  exchange TEXT,                    -- exchange filter (NULL = every exchange in the market)
  selection TEXT NOT NULL,          -- all | stale | filters
  filters TEXT,                     -- JSON: directory filters used (q, coverage, exchange)
  scope TEXT NOT NULL,              -- latest | range
  rng_from INTEGER,
  rng_to INTEGER,
  status TEXT NOT NULL,             -- running | paused | cancelling | cancelled | done | interrupted
  total INTEGER NOT NULL,
  concurrency INTEGER NOT NULL DEFAULT 3,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  paused_at TEXT,
  active_seconds REAL NOT NULL DEFAULT 0,
  note TEXT,
  events TEXT                       -- JSON list: every control action (create / pause / resume / cancel / retry / recover / finish) with time and client
);
CREATE TABLE IF NOT EXISTS market_job_item (
  job_id TEXT NOT NULL REFERENCES market_job(id),
  seq INTEGER NOT NULL,
  issuer_id TEXT NOT NULL REFERENCES issuer(id),
  name TEXT,
  ticker TEXT,
  status TEXT NOT NULL,             -- queued | running | updated | unchanged | partial | failed | skipped | cancelled
  reasons TEXT,                     -- JSON: why it was selected (missing / outdated per domain)
  run_id TEXT,
  runs TEXT,                        -- JSON list of every run made for this item (retries, resumed checkpoints)
  attempts INTEGER NOT NULL DEFAULT 0,
  started_at TEXT,
  finished_at TEXT,
  result TEXT,                      -- short outcome text
  PRIMARY KEY (job_id, issuer_id)
);
CREATE INDEX IF NOT EXISTS ix_job_item_status ON market_job_item(job_id, status, seq);

-- ---------------------------------------------------------------- listed-company directories (app/rosters.py)
-- every row of every roster source, classified; equity rows are linked to a listing. Nothing here is deleted: a row
-- missing from a later download only has an older last_seen.
CREATE TABLE IF NOT EXISTS roster_entry (
  id INTEGER PRIMARY KEY,
  source TEXT NOT NULL,             -- nasdaqtrader | egx-page | saudi-exchange | dfm | stockanalysis | twelvedata | sec
  exchange_code TEXT NOT NULL,
  segment TEXT,
  source_key TEXT NOT NULL,         -- the source's own identifier for the row (symbol, ISIN)
  ticker TEXT, isin TEXT, name TEXT, name_ar TEXT,
  instrument TEXT NOT NULL,         -- equity | equity-class | depositary-receipt | preferred | etf | fund | reit | warrant | right | unit | debt | test | other
  source_status TEXT,               -- active | inactive (as the source states it) | NULL when the source gives none
  listing_id INTEGER,
  first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
  check_id INTEGER,
  raw TEXT,
  UNIQUE (source, exchange_code, source_key)
);
CREATE INDEX IF NOT EXISTS ix_roster_entry_ex ON roster_entry(exchange_code, instrument);
CREATE TABLE IF NOT EXISTS roster_check (
  id INTEGER PRIMARY KEY,
  market TEXT NOT NULL,
  exchange_code TEXT,
  trigger TEXT NOT NULL,
  started_at TEXT NOT NULL, finished_at TEXT,
  ok INTEGER,
  report TEXT                       -- JSON: per source rows / errors, added, updated, status changes, unmatched, missing
);

-- ---------------------------------------------------------------- prices: an independent service (app/prices.py)
-- the latest accepted observation per listing; replaced only by an observation from the same or a later session
-- (an older observation never overwrites a newer one unless it is an explicit correction)
CREATE TABLE IF NOT EXISTS quote_latest (
  listing_id INTEGER PRIMARY KEY REFERENCES listing(id),
  quote_id INTEGER REFERENCES quote(id),
  price REAL NOT NULL,
  prev_close REAL,                  -- previous trading session's close, same basis as the provider's price
  change REAL,
  change_pct REAL,                  -- NULL when no meaningful previous close (missing or zero)
  currency TEXT,
  trade_date TEXT,                  -- trading session the price belongs to (exchange local date)
  obs_time TEXT NOT NULL,           -- source observation time (UTC); see obs_inferred
  obs_inferred INTEGER NOT NULL DEFAULT 0,   -- 1 = source gave only the session date; time set to the session close
  quote_type TEXT,                  -- delayed intraday | session close | end-of-day (daily bar) | end-of-day list
  provider TEXT NOT NULL,
  retrieved_at TEXT NOT NULL,
  job_id TEXT
);
CREATE INDEX IF NOT EXISTS ix_quote_latest_chg ON quote_latest(change_pct);

CREATE TABLE IF NOT EXISTS price_job (
  id TEXT PRIMARY KEY,
  market TEXT NOT NULL,
  exchange TEXT,                    -- NULL = every exchange of the market
  trigger TEXT NOT NULL,            -- manual | auto | startup | company
  status TEXT NOT NULL,             -- running | done | partial | failed
  started_at TEXT NOT NULL,
  finished_at TEXT,
  listings INTEGER,
  counts TEXT,                      -- JSON: updated, unchanged, older_ignored, rejected, unresolved, ...
  providers TEXT,                   -- JSON: per provider requests, ok, failed, seconds
  note TEXT
);
CREATE INDEX IF NOT EXISTS ix_price_job ON price_job(market, started_at);

-- ---------------------------------------------------------------- market data independent of company extraction
-- gold: one row per published (or calculated) observation; basis keeps local dealer quotes, jeweller-group rates and
-- calculated metal values apart so a percentage change only ever compares like with like
CREATE TABLE IF NOT EXISTS gold_obs (
  id INTEGER PRIMARY KEY,
  market TEXT NOT NULL,
  provider TEXT NOT NULL,
  basis TEXT NOT NULL,              -- dealer-quote | jeweller-group | calculated
  karat INTEGER NOT NULL,
  currency TEXT NOT NULL,
  unit TEXT NOT NULL DEFAULT 'gram',
  buy REAL,                         -- price at which the dealer buys from the public (what you receive when selling)
  sell REAL,                        -- price at which the dealer sells to the public (what you pay)
  value REAL,                       -- single published price, or the calculated metal value
  making_included INTEGER,          -- 1 / 0 when the source states it, NULL = not stated
  vat_included INTEGER,
  obs_time TEXT NOT NULL,           -- as published by the source (UTC)
  retrieved_at TEXT NOT NULL,
  source_url TEXT,
  inputs TEXT,                      -- JSON: for calculated values, the spot and FX observations used
  note TEXT,
  UNIQUE(market, provider, basis, karat, obs_time)
);
CREATE INDEX IF NOT EXISTS ix_gold_obs ON gold_obs(market, basis, karat, obs_time);

-- FX: always quoted as 1 USD = rate units of the local currency
CREATE TABLE IF NOT EXISTS fx_obs (
  id INTEGER PRIMARY KEY,
  quote TEXT NOT NULL,              -- EGP / SAR / AED
  provider TEXT NOT NULL,
  rate_type TEXT NOT NULL,          -- official-buy-sell | official-peg | market-composite | spot
  buy REAL, sell REAL, mid REAL,
  obs_time TEXT NOT NULL,
  retrieved_at TEXT NOT NULL,
  source_url TEXT,
  note TEXT,
  UNIQUE(quote, provider, rate_type, obs_time)
);
CREATE INDEX IF NOT EXISTS ix_fx_obs ON fx_obs(quote, rate_type, obs_time);

-- spot gold in USD per troy ounce (input to calculated values)
CREATE TABLE IF NOT EXISTS spot_obs (
  id INTEGER PRIMARY KEY,
  instrument TEXT NOT NULL,         -- XAUUSD
  provider TEXT NOT NULL,
  bid REAL, ask REAL, mid REAL,
  obs_time TEXT NOT NULL,
  retrieved_at TEXT NOT NULL,
  source_url TEXT,
  UNIQUE(instrument, provider, obs_time)
);

-- IPOs: one row per offering (never a rights issue or a secondary offering)
CREATE TABLE IF NOT EXISTS ipo_offering (
  id TEXT PRIMARY KEY,
  market TEXT NOT NULL,
  origin TEXT NOT NULL,             -- register (official documents, checked by hand) | stockanalysis (US calendar)
  name TEXT NOT NULL,
  ticker TEXT,
  issuer_id TEXT,                   -- the issuer page in this desk, when the company is already in a roster
  kind TEXT NOT NULL DEFAULT 'IPO', -- IPO | SPAC IPO | direct listing
  exchange_code TEXT,
  sector TEXT,
  summary TEXT,
  logo_url TEXT,
  state TEXT,                       -- explicit state only where a source says so: postponed | withdrawn | cancelled
  price_low REAL, price_high REAL, price_final REAL, currency TEXT,
  shares_offered REAL, offer_size REAL,
  sub_open TEXT, sub_close TEXT, sub_close_time TEXT,   -- local dates; cutoff time only when published
  pricing_date TEXT, listing_date TEXT,
  dates_status TEXT,                -- JSON {field: 'confirmed' | 'expected' | 'tentative'}
  eligibility TEXT,                 -- JSON list of tranches as published
  documents TEXT,                   -- JSON [{label, url, publisher, date}]
  sources TEXT,                     -- JSON [{label, url, kind, checked}]
  notes TEXT,
  first_seen TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ipo_news (
  id INTEGER PRIMARY KEY,
  ipo_id TEXT NOT NULL,
  title TEXT NOT NULL,
  publisher TEXT,
  published_at TEXT,
  url TEXT NOT NULL,
  dedupe TEXT NOT NULL,
  first_seen TEXT NOT NULL,
  UNIQUE(ipo_id, dedupe)
);

CREATE TABLE IF NOT EXISTS freshness (
  issuer_id TEXT NOT NULL REFERENCES issuer(id),
  domain TEXT NOT NULL,             -- prices | financials | company
  last_attempt TEXT,
  last_success TEXT,
  last_change TEXT,
  last_result TEXT,
  last_error TEXT,
  PRIMARY KEY (issuer_id, domain)
);

CREATE TABLE IF NOT EXISTS news_item (
  id INTEGER PRIMARY KEY,
  dedupe_key TEXT NOT NULL UNIQUE,
  feed_id TEXT NOT NULL,
  publisher TEXT NOT NULL,
  kind TEXT NOT NULL,               -- news | announcement | regulator
  market TEXT,
  issuer_id TEXT,
  title TEXT NOT NULL,
  url TEXT NOT NULL,
  published_at TEXT,
  retrieved_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_news_market ON news_item(market, published_at);

CREATE TABLE IF NOT EXISTS share_count (
  issuer_id TEXT NOT NULL REFERENCES issuer(id),
  as_of TEXT NOT NULL,
  shares REAL NOT NULL,
  kind TEXT,                        -- outstanding | issued | weighted-average
  source_label TEXT,
  source_url TEXT,
  PRIMARY KEY (issuer_id, as_of, kind)
);

-- Reporting sources found by discovery (or supplied by the user), with the evidence for the match
CREATE TABLE IF NOT EXISTS reporting_source (
  id INTEGER PRIMARY KEY,
  issuer_id TEXT NOT NULL REFERENCES issuer(id),
  url TEXT NOT NULL,
  kind TEXT NOT NULL,               -- ir-page | external-portal | user | config
  status TEXT NOT NULL,             -- verified | candidate | needs-review | failed | retired | user
  evidence TEXT,                    -- JSON
  docs_found INTEGER,
  first_seen TEXT NOT NULL,
  last_checked TEXT,
  last_verified TEXT,
  last_error TEXT,
  discovered_by_run TEXT,
  UNIQUE (issuer_id, url)
);

-- Every row read from a primary statement, with its original label, column heading and location
CREATE TABLE IF NOT EXISTS statement_line (
  id INTEGER PRIMARY KEY,
  issuer_id TEXT NOT NULL REFERENCES issuer(id),
  filing_id INTEGER NOT NULL REFERENCES filing(id),
  statement TEXT NOT NULL,          -- income | balance | cashflow
  page INTEGER NOT NULL,
  row_no INTEGER NOT NULL,
  label TEXT NOT NULL,
  metric TEXT,
  col_no INTEGER NOT NULL,
  col_heading TEXT,
  period_end TEXT,
  months INTEGER,
  duration TEXT,
  value REAL,
  raw TEXT,
  scale INTEGER,
  currency TEXT,
  ocr INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,             -- accepted | flagged | unverified-column
  note TEXT,
  extracted_at TEXT NOT NULL,
  UNIQUE (filing_id, statement, page, row_no, col_no)
);
CREATE INDEX IF NOT EXISTS ix_stline_issuer ON statement_line(issuer_id, period_end);

CREATE TABLE IF NOT EXISTS ocr_cache (
  doc_hash TEXT NOT NULL,
  page INTEGER NOT NULL,
  words TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (doc_hash, page)
);

CREATE TABLE IF NOT EXISTS fact_correction (
  id INTEGER PRIMARY KEY,
  issuer_id TEXT NOT NULL,
  filing_id INTEGER,
  metric TEXT NOT NULL,
  period_end TEXT,
  duration TEXT,
  old_value REAL,
  new_value REAL,
  action TEXT NOT NULL,             -- corrected | retracted
  reason TEXT,
  extractor_version INTEGER,
  run_id TEXT,
  at TEXT NOT NULL
);

-- Verified alternative names (Arabic / English) with the evidence that links them to the issuer
CREATE TABLE IF NOT EXISTS issuer_alias (
  id INTEGER PRIMARY KEY,
  issuer_id TEXT NOT NULL,
  alias TEXT NOT NULL,
  lang TEXT,
  kind TEXT,                        -- brand | legal
  status TEXT NOT NULL,             -- verified | candidate
  evidence TEXT,                    -- JSON
  first_seen TEXT NOT NULL,
  last_confirmed TEXT,
  UNIQUE (issuer_id, alias)
);

-- Research observations from third-party sources (press, data providers, exchange disclosures)
CREATE TABLE IF NOT EXISTS research_item (
  id INTEGER PRIMARY KEY,
  issuer_id TEXT NOT NULL,
  topic TEXT NOT NULL,              -- results | ownership | leadership | description | price | announcement
  field TEXT,                       -- e.g. revenue, holder name, CEO
  value_num REAL,
  value_text TEXT,
  unit TEXT,
  period TEXT,
  value_kind TEXT,                  -- published | calculated | estimate
  source_url TEXT NOT NULL,
  source_name TEXT,
  source_trust TEXT,
  published_at TEXT,
  quote TEXT,                       -- the sentence on the page that supports the value
  found_via TEXT,                   -- search query or direct lookup
  status TEXT,                      -- consistent | conflict | new | info
  compare_note TEXT,
  first_seen TEXT NOT NULL,
  last_confirmed TEXT NOT NULL,
  run_id TEXT,
  UNIQUE (issuer_id, topic, field, period, source_url)
);

-- Review of each provider's daily price series for a listing. Bars are never deleted: a series that independent
-- evidence contradicts is 'rejected' (or 'unresolved' while only one signal disagrees) and left out of charts.
CREATE TABLE IF NOT EXISTS price_series_review (
  listing_id INTEGER NOT NULL,
  provider TEXT NOT NULL,
  status TEXT NOT NULL,             -- ok | flagged | unresolved | rejected
  reasons TEXT,                     -- JSON list of human-readable findings
  evidence TEXT,                    -- JSON: overlap agreement, last trade time, currency, volumes, symbol verification
  first_bar TEXT, last_bar TEXT, n_bars INTEGER,
  decided_at TEXT NOT NULL,
  run_id TEXT,
  PRIMARY KEY (listing_id, provider)
);

CREATE TABLE IF NOT EXISTS kv (
  k TEXT PRIMARY KEY,
  v TEXT
);
"""

_local = threading.local()
_write_lock = threading.RLock()


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


_AR_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي", "ـ": None})


def norm_search(s):
    """Search key: lower case, Arabic letter variants folded (أ/إ/آ -> ا, ة -> ه, ى -> ي), diacritics and tatweel removed,
    punctuation to spaces. Used for names, aliases, tickers and the query alike."""
    import re as _re
    if not s:
        return ""
    s = _re.sub(r"[ً-ٰٟ]", "", str(s)).translate(_AR_MAP).lower()
    return " " + " ".join(_re.sub(r"[^\w؀-ۿ]+", " ", s).split()) + " "


def connect():
    con = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    con.create_function("snorm", 1, norm_search, deterministic=True)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=30000")
    return con


def conn():
    c = getattr(_local, "con", None)
    if c is None:
        c = connect()
        _local.con = c
    return c


def init():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = connect()
    c.executescript(SCHEMA)
    from . import sim
    c.executescript(sim.SCHEMA)           # investment simulation tables (sim_*): created once, kept across upgrades
    migrate(c)
    sim.migrate(c)                        # single simulation (v1) -> named simulations with market wallets (repeatable)
    from . import refdata
    refdata.seed(c)                       # markets, exchanges, indices: idempotent upsert, so new venues appear on upgrade
    c.commit()
    c.close()


FILING_COLS = {"doc_kind": "TEXT", "consolidated": "INTEGER", "audit": "TEXT", "months": "INTEGER", "doc_hash": "TEXT", "local_path": "TEXT",
               "extract_status": "TEXT", "extract_note": "TEXT", "ocr_pages": "INTEGER", "pages": "INTEGER", "standard": "TEXT", "source_page": "TEXT", "size": "INTEGER"}


def migrate(c):
    have = {r[1] for r in c.execute("PRAGMA table_info(filing)")}
    for k, t in dict(FILING_COLS, extractor_version="INTEGER").items():
        if k not in have:
            c.execute(f"ALTER TABLE filing ADD COLUMN {k} {t}")
    have = {r[1] for r in c.execute("PRAGMA table_info(market_job)")}
    if have and "events" not in have:
        c.execute("ALTER TABLE market_job ADD COLUMN events TEXT")
    have = {r[1] for r in c.execute("PRAGMA table_info(listing)")}
    for k in ("segment", "status_note", "status_at"):
        if k not in have:
            c.execute(f"ALTER TABLE listing ADD COLUMN {k} TEXT")
    have = {r[1] for r in c.execute("PRAGMA table_info(quote)")}
    if "obs_inferred" not in have:
        c.execute("ALTER TABLE quote ADD COLUMN obs_inferred INTEGER NOT NULL DEFAULT 0")
    if not c.execute("SELECT 1 FROM quote_latest LIMIT 1").fetchone():
        # first start with the price service: seed the latest table from stored observations (latest session wins)
        c.execute("""INSERT OR IGNORE INTO quote_latest(listing_id,quote_id,price,prev_close,change,change_pct,currency,trade_date,obs_time,obs_inferred,quote_type,provider,retrieved_at)
                     SELECT listing_id,id,price,prev_close,change,CASE WHEN prev_close IS NULL OR prev_close=0 THEN NULL ELSE change_pct END,currency,trade_date,obs_time,0,
                            CASE WHEN delay LIKE 'end%' THEN 'session close' ELSE 'delayed' END,provider,retrieved_at
                     FROM (SELECT q.*, ROW_NUMBER() OVER (PARTITION BY listing_id ORDER BY COALESCE(trade_date, substr(obs_time,1,10)) DESC, obs_time DESC, retrieved_at DESC) rn
                           FROM quote q WHERE accepted=1) WHERE rn=1""")
    have = {r[1] for r in c.execute("PRAGMA table_info(quote_latest)")}
    for k in ("checked_at", "check_result", "success_at"):
        # checked_at: last refresh attempt for the listing; success_at: last time a provider answered (newer or not);
        # check_result: what that attempt found. retrieved_at stays the retrieval time of the displayed observation.
        if k not in have:
            c.execute(f"ALTER TABLE quote_latest ADD COLUMN {k} TEXT")
    # trading activity (see app/activity.py): share volume, traded value with its currency and trade count, each from
    # the provider's own field. NULL = the source did not give it; 0 = the source reported zero. activity_status says
    # whether the values are the session's running total so far ('intraday') or its end-of-session total ('final').
    act = {"volume": "REAL", "turnover": "REAL", "turnover_ccy": "TEXT", "trades": "INTEGER", "activity_status": "TEXT"}
    for tbl, extra in (("quote", {}), ("quote_latest", {"activity_session": "TEXT", "activity_obs_time": "TEXT", "activity_provider": "TEXT", "activity_quote_id": "INTEGER"})):
        have = {r[1] for r in c.execute(f"PRAGMA table_info({tbl})")}
        for k, t in {**act, **extra}.items():
            if k not in have:
                c.execute(f"ALTER TABLE {tbl} ADD COLUMN {k} {t}")
    # daily bars: traded value and trades where the source gives them; volume_basis 'as traded' (official session
    # figures) or 'split-adjusted at retrieval' (provider histories; NULL on older rows = the provider's default);
    # bar_status 'provisional' for a bar retrieved before its session closed; volume_seen = retrieval time of the
    # stored volume when it was filled in later than the bar itself
    have = {r[1] for r in c.execute("PRAGMA table_info(price_bar)")}
    for k, t in {"turnover": "REAL", "turnover_ccy": "TEXT", "trades": "INTEGER", "volume_basis": "TEXT", "bar_status": "TEXT", "volume_seen": "TEXT", "updated_at": "TEXT"}.items():
        if k not in have:
            c.execute(f"ALTER TABLE price_bar ADD COLUMN {k} {t}")
    c.execute("""CREATE TABLE IF NOT EXISTS price_bar_revision (
      id INTEGER PRIMARY KEY,
      listing_id INTEGER NOT NULL, d TEXT NOT NULL, provider TEXT NOT NULL,
      kind TEXT NOT NULL,               -- volume filled | provisional replaced | provisional updated | conflict kept
      old_values TEXT, new_values TEXT, -- JSON {o,h,l,c,v,...} before / as offered by the later response
      applied INTEGER NOT NULL,         -- 1 = the stored bar now carries new_values; 0 = kept the stored values
      rule TEXT,                        -- the selection rule that decided
      source_id INTEGER, at TEXT NOT NULL,
      UNIQUE (listing_id, d, provider, kind, new_values))""")
    c.execute("CREATE INDEX IF NOT EXISTS ix_pbrev_listing ON price_bar_revision(listing_id, d)")
    have = {r[1] for r in c.execute("PRAGMA table_info(extraction_run)")}
    if "job_id" not in have:
        c.execute("ALTER TABLE extraction_run ADD COLUMN job_id TEXT")
    have = {r[1] for r in c.execute("PRAGMA table_info(fin_fact)")}
    for k, t in {"value_kind": "TEXT DEFAULT 'published'", "extractor_version": "INTEGER", "review_status": "TEXT", "reviewed_at": "TEXT", "review_note": "TEXT"}.items():
        if k not in have:
            c.execute(f"ALTER TABLE fin_fact ADD COLUMN {k} {t}")


class ExtractionDisabled(RuntimeError):
    """Raised when a company/market extraction is requested in an instance started with ERP_EXTRACTION_DISABLED=1."""


def extraction_disabled():
    return os.environ.get("ERP_EXTRACTION_DISABLED") == "1"


def guard_extraction():
    if extraction_disabled():
        raise ExtractionDisabled("Extraction is disabled in this instance (ERP_EXTRACTION_DISABLED=1): a test copy on a database snapshot, so it sends no extraction requests.")


def write_lock():
    return _write_lock


def rows(sql, args=()):
    return [dict(r) for r in conn().execute(sql, args).fetchall()]


def row(sql, args=()):
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None


def scalar(sql, args=()):
    r = conn().execute(sql, args).fetchone()
    return r[0] if r else None


def add_source(provider, kind, url=None, label=None, http_status=None, content_hash=None, note=None, retrieved_at=None, con=None):
    con = con or conn()
    cur = con.execute(
        "INSERT INTO source_record(provider,kind,url,label,retrieved_at,http_status,content_hash,note) VALUES (?,?,?,?,?,?,?,?)",
        (provider, kind, url, label, retrieved_at or now_iso(), http_status, content_hash, note),
    )
    return cur.lastrowid


def kv_get(k, default=None):
    r = row("SELECT v FROM kv WHERE k=?", (k,))
    return json.loads(r["v"]) if r else default


def kv_set(k, v):
    with _write_lock:
        conn().execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, json.dumps(v)))
        conn().commit()
