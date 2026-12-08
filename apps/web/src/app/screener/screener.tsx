"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState, type FormEvent } from "react";
import { UniverseFilters } from "@/components/universe-filters";
import { DataTable } from "@/components/data-table";
import { StockIdentity as StockTicker } from "@/components/stock-identity";
import { CandleField, RangeFields } from "@/components/screen-fields";
import { SignInNotice, State } from "@/components/presentation";
import { useSession } from "@/components/providers";
import { Button } from "@/components/ui/button";
import { AngelMarketStatus } from "@/components/angel-market-status";
import { indiaDay, quoteTime, type ProvisionalScreenRow } from "@/lib/provisional-prices";
import styles from "./screener.module.css";
import { ResultSettings } from "./result-settings";
import { stockHref } from "@/lib/stock-context";

import { screenQuery } from "@/lib/screener-query";
import { marketDefaults, intradayLabel, savedScreen, screenStorageKey, type ScreenFilters } from "@/lib/screen-filters";
const capLabels: Record<string, string> = {large: "Large cap", mid: "Mid cap", small: "Small cap"};
type Row = ProvisionalScreenRow;
const number = new Intl.NumberFormat("en-IN", {maximumFractionDigits: 2});
const day = (iso: string | null) => iso
  ? new Intl.DateTimeFormat("en-IN", {day: "numeric", month: "short", year: "numeric", timeZone: "UTC"}).format(new Date(iso))
  : "Unavailable";

function resultsColumns(screen: ScreenFilters, us: boolean, provisional: boolean): ColumnDef<Row>[] {
  const values: [keyof Row, string][] = [
    ["high_52w", us ? "Range high · $" : "Range high · ₹"], ["low_52w", us ? "Range low · $" : "Range low · ₹"],
    ["close", us ? "Latest price · $" : "Complete EOD close · ₹"],
    ...(provisional ? [["latest_price", "Provisional price · ₹"], ["latest_volume", "Provisional volume"]] as [keyof Row, string][] : []),
    ["below_high_pct", "% below high"], ["below_low_pct", "% below low"],
    ["above_high_pct", "% above high"], ["above_low_pct", "% above low"],
    ["heikin_ashi_color", "Heikin Ashi candle"], ["heikin_ashi_transition", "Heikin Ashi turn"],
  ];
  return [{accessorKey: "ticker", header: "Ticker", cell: ({row}) =>
    us ? <a href={`/us/stocks/${encodeURIComponent(row.original.ticker)}`}>{row.original.ticker}</a> : <StockTicker ticker={row.original.ticker} href={stockHref(row.original.ticker, {screen})}/>},
    {accessorKey: "cap", header: "Cap segment", cell: ({row}) => capLabels[row.original.cap ?? ""] ?? "—"},
    {accessorKey: "industry", header: "Industry", cell: ({row}) => row.original.industry ?? "—"},
    {id:"range_period", header:"Range period", cell:()=>"52 weeks"},
  ...values.map(([key, header]) => ({accessorKey: key, header, cell: ({row}: {row: {original: Row}}) => {
    const v = row.original[key];
    if (v == null) return <span title={key.startsWith("latest_") ? "No validated provisional quote for this listing" : "Insufficient price history"}>—</span>;
    if ((key === "latest_price" || key === "latest_volume") && typeof v === "number") return <span title={row.original.latest_trade_at ? `Last trade: ${quoteTime(row.original.latest_trade_at)}` : "Provisional Angel One snapshot"}>{number.format(v)}</span>;
    if (v === "red_to_green" || v === "green_to_red") return <span className={v === "red_to_green" ? styles.up : styles.down}>{v === "red_to_green" ? "Red → Green" : "Green → Red"}</span>;
    if (v === "green" || v === "red") return <span className={v === "green" ? styles.up : styles.down}>{v === "green" ? "Green" : "Red"}</span>;
    if (v === "doji") return "Doji";
    return typeof v === "number" ? number.format(v) : "None";
  }}))];
}

export function Screener({us = false}: {us?: boolean} = {}) {
  const session = useSession();
  if (session.isPending) return <State>Checking session…</State>;
  if (session.error) return <State error>{session.error.message}</State>;
  if (!session.data) return <SignInNotice next={us ? "/us/screener" : "/screener"}>Sign in to screen the locally stored market data.</SignInNotice>;
  return <AccountScreen us={us} key={String(us)+session.data.id} user={session.data.id}/>;
}

// Restore normal filters without retaining invisible query/indicator conditions.
function normalFilters(saved: ScreenFilters, us: boolean): ScreenFilters {
  return {...marketDefaults(us), index_code:saved.index_code, cap:saved.cap,
    industry:saved.industry, fo_only:saved.fo_only, reference:saved.reference,
    distance:saved.distance, heikin_ashi_rule:saved.heikin_ashi_rule};
}

function AccountScreen({user, us}: {user: string; us: boolean}) {
  const [applied, apply] = useState(() => normalFilters(savedScreen(user, us), us));
  const [draft, setDraft] = useState(applied);
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const query = useQuery({...screenQuery(user, applied, us), placeholderData: keepPreviousData,
    refetchInterval: us ? 120_000 : 30_000, refetchOnWindowFocus: "always"});
  function save(next: ScreenFilters) {
    setSearch("");
    if (JSON.stringify(applied) === JSON.stringify(next)) void query.refetch();
    else apply(next);
    try {
      window.localStorage.setItem(screenStorageKey(user, us), JSON.stringify(next));
      setStatus("Filters saved in this browser.");
    } catch { setStatus("Filters applied for this visit. Browser storage is unavailable."); }
  }
  function submit(e: FormEvent) {
    e.preventDefault();
    save(draft);
  }
  const set = (patch: Partial<ScreenFilters>) => {
    setStatus("");
    setDraft(prev => ({...prev, ...patch}));
  };
  const data = query.data;
  const rows = data?.rows.filter(r => r.ticker.toLowerCase().includes(search.trim().toLowerCase())) ?? [];
  return <div className={styles.layout}>
    {!us && <AngelMarketStatus user={user}/>}
    <UniverseFilters us={us} draft={draft} set={set} data={data}/>
    <form onSubmit={submit} className={styles.filter} onInvalidCapture={event=>{(event.target as HTMLElement).closest('details')?.setAttribute('open','');}}>
      <h2>Screen filters</h2>
      <fieldset><legend>52-week range</legend>
        <RangeFields screen={draft} change={set}/>
      </fieldset>
      <fieldset><legend>Heikin Ashi</legend>
        <CandleField screen={draft} change={set}/>
        <p className={styles.note}>Compares the latest stored daily candle with the previous trading session. Doji candles do not count as a color change.</p>
      </fieldset>
      <div className={styles.actions}><Button type="submit">Save and apply</Button>
        <Button type="button" variant="ghost" onClick={() => {const next = marketDefaults(us); setDraft(next); save(next);}}>Reset</Button></div>
      {status && <p role="status" className={styles.note}>{status}</p>}
    </form>
    <section className={styles.results} aria-label="Screen results" aria-busy={query.isFetching}>
      {query.isFetching && data && <p role="status">{query.isPlaceholderData
        ? "Updating results… Showing the previous screen until the new results arrive." : "Refreshing prices…"}</p>}
      {query.isError && <State error>{data ? "Refresh failed. Keeping the previous successful screen. " : ""}{query.error.message}</State>}
      {!data ? !query.isError && <State>Screening the selected universe…</State> : <>
        {data.screen_notice && <p role="status">{data.screen_notice}</p>}
        {!us && data.provisional && <div className={styles.provisional} role="status">
          <strong>Angel One · {day(data.provisional.trade_date)} · Provisional</strong>
          <p>{data.provisional.trade_date === indiaDay() ? "Today’s validated prices and session volumes are shown in the provisional columns." : "Showing the last successful provisional session; today’s validated capture is not available."} Pending a complete NSE EOD publication.</p>
          <p>Filters, range comparisons and indicators include this provisional candle. Captured {quoteTime(data.provisional.captured_at)}.</p>
        </div>}
        <div className={styles.stats}>
          <div><span>{us ? "Latest price session" : "Screen price session"}</span><strong>{day(data.asof)}</strong>{data.priced > 0 && <span>{intradayLabel(data) ?? "Daily close"}</span>}</div>
          <div><span>Selected constituents</span><strong>{data.members}</strong></div>
          <div><span>Priced stocks</span><strong>{data.priced}</strong></div>
          <div><span>52-week range coverage</span><strong>{data.range_coverage}</strong></div>
        </div>
        <div className="surface">
          <DataTable columns={resultsColumns(data.filters, us, !us && !!data.provisional)} data={rows} label={us ? "S&P 500 screener results" : "Nifty screener results"} empty="No constituents match these filters."
            renderToolbar={sorted => <div className={styles.resultHead}>
              <div><h2>{rows.length} matching stocks</h2><p>Daily Heikin Ashi · {day(data.asof)}</p></div>
              <div className={styles.resultTools}><label className="field">Find a result<input type="search" value={search} placeholder="Ticker"
                onChange={e => setSearch(e.target.value)}/></label>
                {!us && <ResultSettings updating={query.isPlaceholderData} selection={{filters: data.filters, version: data.export_version,
                  tickers: sorted.map(row => row.ticker), asof: data.asof}}/>}</div>
            </div>}/>
        </div>
        <p className={styles.note}>The {us ? "latest price" : "screen price"} is compared with adjusted highs and lows from the preceding 52 calendar weeks, excluding that session so new highs and lows can match. A listing must span the window and cover at least 95% of observed sessions. Heikin Ashi uses daily OHLC prices. A dash means history is unavailable.</p>
      </>}
    </section>
  </div>;
}
