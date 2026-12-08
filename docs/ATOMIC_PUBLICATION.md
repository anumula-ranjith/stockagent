# Atomic market publication

Both daily schedules build an isolated PostgreSQL market schema from the previous successful release. Private accounts, portfolios, watchlists, job records and admin controls remain in public. A failed or cancelled candidate never changes the published pointer. Automatic retry resumes that candidate; a manual retry creates a new candidate. Concurrent releases based on an obsolete parent cannot publish.

All eleven daily stages must succeed before publication. The release pointer, immutable status and successful pipeline outcome commit in one transaction. A database trigger removes price bars and scores newer than the completed trading session. Published market tables reject writes. Old releases are retained for existing readers and backtests.

## Operation

Apply migration 0021, complete a daily run, then enable `ATOMIC_MARKET_PUBLICATION=true` and restart the API/workers. `/market-release` exposes the active schema and session date. The browser pins research requests with `X-Market-Release`; streamed CSV exports, caches and queued backtests retain that version. The update banner offers a reload when another complete release is available. Admin status and account edits remain current.

Independent news and intraday jobs continue collecting into staging; their changes become visible only in a complete daily release. Published NSE quote/candle panels use the release, not the live broker. Derivatives and US provider-backed research do not yet have a validated snapshot path and return unavailable in complete-only mode.

## Validation and retention

`tests/test_market_publication.py` exercises stage failure/retry, cancellation, immutable data, old-reader isolation, asynchronous and streamed reads, and a database failure during pointer commit. `apps/web/scripts/test-publication.cjs` checks client pinning and rejects mismatched response versions.

The initial release copies public market history; subsequent releases copy the last successful schema. Allow disk space for a full copy per retained release. No automatic deletion is configured because queued backtests or older browser sessions may still reference them. Do not delete referenced schemas. Rollbacks must preserve the publication tables and immutable triggers until all release readers are retired.

## Provisional Angel One prices

Migration 0022 adds an independent atomic quote snapshot. A complete incoming Angel One capture for every Nifty 500/F&O member replaces this snapshot in one transaction. Partial captures, invalid prices, regressive timestamps/volumes and rolled-back transactions retain the previous successful snapshot. The screener and stock page display these prices and volumes separately, with their actual trade date and provisional label. Filters, indicators and charts remain based on complete EOD data. The overlay disappears when a complete published EOD release covers its date. Browser polling refreshes the stored snapshot every 30 seconds; it does not itself trigger a broker capture.
