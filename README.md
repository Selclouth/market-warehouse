# market-warehouse

ETL pipeline and equity screener. Ingests daily OHLCV for the S&P 100
into SQLite, runs data-quality checks, and builds momentum, total-return
and volatility screens with SQL window functions.

## Dashboard

**Live:** https://selclouthmarketwarehouse.streamlit.app

To run it locally:

```
streamlit run src/dashboard.py
```

Interactive Streamlit app (opens at http://localhost:8501) with four tabs:
a risk-vs-return scatter of momentum against volatility for the whole
universe, the full momentum ranking, price paths indexed to 100 over the
lookback window, and the data-quality checks plus per-symbol coverage.
Momentum lookback and volatility window are adjustable in the sidebar.
Chart data comes from `src/analytics.py`, which reuses the SQL screens
and quality checks and is covered by `tests/test_analytics.py`.

## Daily data refresh

`.github/workflows/refresh-data.yml` runs at 06:00 UTC Tuesday-Saturday
(after each US trading day): it downloads the last published db, tops it
up with `src/backfill.py`, runs the quality checks, and uploads the db to
the `data-latest` GitHub release. The dashboard (`src/data_source.py`)
downloads that file, re-checking at most every 6 hours, and reads whichever
of it and the local `data/market.db` has newer prices. The sidebar shows
the "prices through" date.

The db is published as a release asset instead of committed because git
keeps every version of a binary file, so daily commits would grow the
repo by hundreds of MB a year. The committed `data/market.db` is only a
fallback for before the first refresh run.

Only corrupt-data checks (`ohlc_consistency`, `invalid_corporate_actions`)
block publishing; the others are reported in the run summary but don't
fail it, since they can be legitimately transient. Run it manually from
the Actions tab ("Refresh data" -> "Run workflow"). Yahoo occasionally
blocks requests from GitHub's servers; a failed run just leaves the
previous day's data in place.

## Decisions

**Universe:** S&P 100, 5 years daily (~126k rows). Note this list is
survivorship-biased (delisted and acquired names are missing), so
aggregate stats skew upward. Fixing it needs point-in-time constituent
data, which isn't free.

**Source:** yfinance. It batches multiple tickers per request, so the
backfill runs in minutes; Alpha Vantage (25 req/day) and Tiingo
(50 req/hr) would take days and hours. Tradeoff is that yfinance is
unofficial and can break, so vendor code stays isolated in
`src/fetch.py` and nothing else imports it. There is no fallback
source: if Yahoo breaks, `src/fetch.py` is the one file to change.

**Price adjustment:** originally planned to store raw OHLCV plus a
separate corporate actions table and adjust for splits in SQL at query
time. Turned out unnecessary: yfinance's OHLC is already split-adjusted
at the source even with `auto_adjust=False` (verified empirically —
NVDA's close is continuous across its real 2024-06-10 10:1 split, no
10x jump). `corporate_actions.split` is kept only as a historical
record of when a split happened; reapplying it to price data double-
adjusts and produces wrong numbers (caught this via a bogus 1830%
"momentum" reading for BKNG before fixing it). One real consequence:
since splits are baked in at the source, a symbol's historical close
values can change if Yahoo's backend reprocesses them after a future
split, so raw prices aren't actually immutable the way "append-only"
implies — the loader's upsert-on-conflict handles that fine as long as
the symbol gets re-fetched. Dividends are not baked into `close`
(confirmed by comparing to yfinance's separate `Adj Close` column), so
raw OHLCV is stable with respect to dividends. Dividend amounts, like
prices, are split-adjusted at the source (NVDA's pre-split dividend is
stored as $0.004, not $0.04).

**Total return:** `momentum` is price change only, which understates
high-yield stocks (Altria's 12-month return goes from +28% price-only to
+36% with dividends). The `total_return` screen compounds a daily factor
of `(close + dividend) / previous close`, counting each dividend on its
ex-date, which is equivalent to reinvesting every dividend at that day's
close. SQLite has no `PRODUCT()` aggregate, so it's computed as
`EXP(SUM(LN(factor)))`. The dashboard defaults to total return; an
"Include dividends" toggle switches every chart to price-only.

**Error handling:** `src/fetch.py` distinguishes three failure modes
(bad symbol, rate limit, no trading days in range) as separate
exception types, so callers can retry, skip, or no-op appropriately.
This required going around yfinance's default behavior, which swallows
all three into a warning plus an empty DataFrame
(`yf.config.debug.hide_exceptions = False` turns that off). It also
required catching `curl_cffi`'s `HTTPError`, not `requests`': yfinance
1.6.0 uses `curl_cffi` for its HTTP layer internally, so a bad-symbol
404 surfaces as `curl_cffi.requests.exceptions.HTTPError`, a different
class from the one in the standard `requests` library despite the
matching name and interface.

`src/fetch.py` also drops any bar outside the requested dates. On a market
holiday Yahoo can return the previous session's live-quote bar instead of
nothing, and loading it would overwrite that day's settled prices.

## Status

Phase 0 (setup), Phase 1 (single-symbol fetch), Phase 2 (schema,
loaders, and resumable backfill), Phase 3 (data-quality checks),
Phase 4 (momentum/volatility screens), Phase 5 (dashboard), Phase 6
(publishing), Phase 7 (nightly refresh), and total-return screens
complete. `data/market.db` holds full 5-year history for all 101 S&P
100 constituents (~125k price rows), `src/quality.py` runs clean
against it, and `src/screens.py` ranks the universe by trailing price
momentum, total return, and realized volatility.

Test suite (`pytest`, 54 tests) covers fetch error handling and ticker
normalization, loader upserts, backfill's incremental resume logic,
every data-quality check, the momentum/total-return/volatility SQL
against independently-computed expected values, the dashboard's data
layer, and the refresh download logic. Network calls are mocked;
tests run against an in-memory SQLite db built from `sql/schema.sql`.
