# Price history after database recovery

The audit ends at the November 30, 2026 close. New records carry the December 1 retrieval date. Historical adjustments obtained today are suitable for retrospective research. Simulations that enforce what was known on each historical date must continue to honor known_date.

## India

The audit covered all 510 mapped NSE tickers, from the earliest observed price for each, going back as far as November 3, 1994. It added or repaired 35,801 ticker-date pairs in public.prices_daily. Ten symbols received bars. A usable bar required positive volume, positive finite prices including adjusted close, and consistent OHLC. Existing usable bars from other sources counted as covered.

33,565 candidate ticker-date gaps remain. They include no-trade days, incomplete provider candles and days with no quote returned. Each row identifies the observation, without inferring a trade took place. The session check used the NSEI index history and XNSE calendar, including benchmark-confirmed special sessions and the April 28, 2012 special session. Unconfirmed trading dates and dates after the TATAMOTORS rename are in a separate exclusions file. HEGRAPHITE had no established trading period by the cutoff. All 501 active Nifty 500/F&O universe names as of the final session had a usable adjusted price.

## United States

The ten-year research window covers December 1, 2016 through November 30, 2026. US daily history previously came from on-demand requests, IPO research records and market snapshots. This load built a local PostgreSQL price history for the S&P 500. It contains 1,451,522 usable bars across 768 distinct symbols from the current list and historical constituent records. All 503 current share classes had a November 30 adjusted close. The 236 remaining candidate gaps include dates at the boundary of an index removal. A missing price does not by itself identify a lost database row.

Use us_market.prices_daily for US backtest inputs. It has the same OHLCV and adjusted-close column names as the India table. us_market.sp500_membership exposes EODHD's historical intervals and issuer labels from the dated snapshot. An unknown entry date is left null. For current members the study also includes available pre-entry trading history for indicator warm-up. Historical-only symbols were scoped to their membership periods. Filter membership separately at each rebalance and review company changes before calculating returns across a reused ticker. US-symbol-aliases.csv records reviewed price-symbol mappings and date ranges. US data is separate from the Indian strategy universe.

## Reading the files

- The two missing-dates-and-tickers.csv files are the remaining exceptions. Filter by ticker or date.
- The tickers.csv and dates.csv files summarize usable starting coverage, backfilled bars and outstanding exceptions.
- The filled.csv.gz files identify every added or repaired ticker and date. The US file is larger than Excel's single-sheet row limit.
- Verification matched every reported filled pair to a usable EODHD price in the active database, and checked the row counts for duplicates. A second pass tested dated EODHD bulk responses on 18 Indian and three US sessions with concentrated gaps.
- An eight-session Indian backtest completed using the recovered prices. Its price reader now selects one adjusted price per ticker and session when multiple sources contain the same close.
