# Crossover strategies

Open `/strategies` and sign in. The sidebar contains the name, Combined-score
shortlist, signal rule, EMA and MACD windows, and the option to require indicators
to remain above. Select **Save strategy and scan** to save changes.

Check rows in **Crossover signals** or **Historical crossovers**, then use **Settings**
on the right of that table. **Select all matches** selects every current match
for the active search and signal filter, across pages. Individual selections
remain checked when searching for another company. **Select all in date range**
includes every matching company and session in the active history range, including
older pages. A company with signals on two dates has a separate checkbox for each.
**Send email** accepts a recipient and
includes the session and both crossover dates. **Add to watchlist** adds distinct
tickers to the chosen list. **Add to portfolio** saves review candidates with
their original signal dates. These actions use saved scans.

To check one earlier session, enter **From date**, leave **To date** empty and
select **Run for date**. The scan uses the current form settings and treats that
session as “today” for every crossover window. It uses prices and memberships
known by that date and computes any Combined-score shortlist for that session.
Dates without a stored session or membership show an availability message.
When the form matches the selected saved strategy, the dated run saves the session
or reopens its existing snapshot. **Historical crossovers** lists matching companies
by session for the current saved rules, with their EMA and MACD crossover dates.
Edited or unsaved rules run as previews. Dated runs do not send mail.

For a range, select the saved **CrossoverMath** strategy, enter both dates and
select **Run date range**. Both endpoints are included. Keep the page open as it
works through stored trading sessions. Each completed session is saved, so running
the range again picks up missing sessions. **Historical crossovers** shows the
qualifying companies and both crossover dates within the chosen interval. Use
**Show all dates** to return to the full history.

## Rule1

**New Rule1** loads Nifty 100, top 30 default Combined scores, EMA 9/21 with a
3-session window, and MACD 12/26/9 with a 4-session window. Both must have bullish
crossovers within their own windows, and at least one crossover must be on the
latest completed session. Both relationships must remain above. Thus EMA today
plus MACD today/one/two/three sessions ago passes; MACD today plus EMA today/one/two
sessions ago passes. Two earlier crosses with neither today fail. Matches are
labeled Extreme Buy.

The Combined score is computed within the selected universe with the ranker's
default weights. This selects scores directly, without the ranker's portfolio
sector caps, book-size limits or long-book eligibility filters. Ties use ticker
order. Crossovers and additional screener conditions apply after taking the top
30, with no replacement from lower ranks. The full shortlist, scores, ranks and
matching companies are retained per scan. Historical scans use their own dated
ranking inputs; unavailable ranking data causes a visible error instead of
silently scanning an unranked universe. The shortlist size and signal mode are
editable. Daily scanning uses the existing strategy scheduler.

**New CrossoverMath** uses the same crossover rules. Choose the **Nifty index**
and **Top stock count**, then select **Save strategy and scan**. The shortlist
starts at rank 1 of the chosen index. For example, Nifty 50 with a count of 10
checks its ten highest Combined scores for both crossovers. The initial settings
are Nifty 100 and 30 stocks.

Defaults:

- EMA 9 crosses above EMA 21 within the latest 3 trading sessions: Buy.
- MACD (12, 26) crosses above its 9-session signal within 4 sessions: Buy.
- Both indicators have at least one upward cross within 3 sessions: Extreme Buy.
  Their crossover dates can differ. The combined window is independent of the two Buy windows.
- Each relationship must still be above at the latest session. This requirement can be disabled.

Windows include the latest completed session. An upward cross requires an observed
nonpositive difference on the immediately preceding session followed by a positive
difference. Merely remaining above is insufficient. Missing candles do not establish
a cross. Before 15:30 IST, today's observations are excluded. Prices are the stored
daily observations; the feature does not fetch additional vendor data.

All screener filters and indicator periods are available. Additional screener EMA/MACD
relationship filters apply alongside the strategy windows. **Copy screener filters**
copies this browser's screener settings and resets those two relationship filters to
Any, so the strategy windows select crossovers. Other filters continue to apply.

Scans retain the recent window immediately, then keep accumulating daily snapshots.
Each analytical configuration has a SHA-256 revision. Saved snapshots are immutable
within a revision and session; rerunning reuses them. Changing rules preserves old
revisions for inspection. Initial backfill uses currently available price history,
membership, and classifications; it is not a historical point-in-time backtest.

Portfolio destinations receive review candidates, with Extreme Buy only as the
default. The saved portfolio signal preference controls automatic additions. Candidates do
not change cash or holdings. **Prepare buy** fills the existing portfolio trade form;
the user supplies quantity and price and records the trade. Earlier revisions and
older saved sessions remain accessible with **Include past signals**.

Apply database migrations with `.venv/Scripts/python.exe -m alembic upgrade head`.
Restart Celery Beat and the `quantora-pipelines` worker when deploying the feature.
Beat dispatches `quantora.strategies` every 15 minutes. Enabled strategies run on the
first worker pass at or after their configured IST time (16:00–23:59). This requires
the existing Celery/Redis services to be running. Missed recent sessions are caught
up, up to the largest configured lookback.

Scheduled delivery uses the existing saved recipient or the account email.
The sender's account must have a verified email.
Emails contain separate Buy and Extreme Buy tables with company names, tickers,
EMA/MACD crossover dates and closing prices. Emails use the existing
server `EMAIL`, `EMAIL_PASSWORD`, `EMAIL_HOST`, and `EMAIL_PORT` settings. Automatic
email sends only when the latest stored session is today's session. Holidays and
stale ingestion do not resend an old session. Manual scans do not send email.
Scheduled deliveries are deduplicated per session, rule version, and recipient;
changing the destination allows sending the same scan to that address. Failed sends retain their
error and can retry. SMTP delivery followed by a process/database failure can still
produce a duplicate on retry because SMTP and PostgreSQL cannot commit atomically.

Validation: `tests/test_strategies.py` covers crossover boundaries, independent and
combined windows, custom periods, filters, reversals, missing data, historical
trimming, database history, account isolation, portfolio candidates, scheduling,
email retries, and duplicate prevention. Integration tests use the existing
`TEST_DATABASE_URL` fixture to create a separate disposable database.
