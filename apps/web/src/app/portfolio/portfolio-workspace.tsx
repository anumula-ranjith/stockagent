"use client";

import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, ArrowUpDown, Download, Plus, Trash2 } from "lucide-react";
import { parseAsString, useQueryState } from "nuqs";
import { useEffect, useState, type FormEvent } from "react";
import { SignInNotice, State } from "@/components/presentation";
import { StockIdentity as StockTicker } from "@/components/stock-identity";
import { TickerPicker } from "@/components/ticker-picker";
import { PaperPrice } from "@/components/paper-price";
import { useSession } from "@/components/providers";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { useMarketPrices, type Price } from "@/lib/use-market-prices";
import { markPortfolio } from "@/lib/portfolio-prices";
import type { ProvisionalQuote } from "@/lib/provisional-prices";
import { csvDownload, inr, signed, type Holding, type PortfolioDetail, type PortfolioRow } from "@/lib/personal-types";
import s from "./workspace.module.css";
import { AngelOnePanel } from "./angel-one";
import { StrategyCandidates } from "./strategy-candidates";

const today = () => new Date().toLocaleDateString("en-CA", {timeZone:"Asia/Kolkata"});
const refreshInterval = 5 * 60 * 1000;
function pnlColor(value:number|null) {
  if (value == null || value === 0) return undefined;
  return value > 0 ? s.up : s.down;
}
const amount = (value:number|null) => value == null ? "—" : inr.format(value);

const percentReturn = new Intl.NumberFormat("en-IN", {
  style:"percent", minimumFractionDigits:2, maximumFractionDigits:2, signDisplay:"exceptZero",
});
function formatReturn(pnl:number|null, basis:number) {
  return pnl == null || basis <= 0 ? "—" : percentReturn.format(pnl / basis);
}

export function PortfolioWorkspace() {
  const session = useSession();
  const client = useQueryClient();
  const [selected, setSelected] = useState("");
  const [name, setName] = useState("");
  const [cash, setCash] = useState("");
  const [openingDate, setOpeningDate] = useState(today);
  const [kind, setKind] = useState<"deposit"|"withdrawal"|"buy"|"sell">("buy");
  const [ticker, setTicker] = useState("");
  const [linkedTicker] = useQueryState("ticker", parseAsString);
  const [quantity, setQuantity] = useState("");
  const [price, setPrice] = useState("");
  const [fees, setFees] = useState("0");
  const [tradeAmount, setTradeAmount] = useState("");
  const [tradeDate, setTradeDate] = useState(today);
  const [note, setNote] = useState("");
  useEffect(() => { if (linkedTicker) setTicker(linkedTicker.toUpperCase()); }, [linkedTicker]);
  const accounts = useQuery({queryKey:["my-portfolios",session.data?.id],enabled:!!session.data,
    queryFn:({signal})=>api<PortfolioRow[]>("/portfolios",{signal})});
  useEffect(() => { if (accounts.data?.length && !selected) setSelected(accounts.data[0].id); }, [accounts.data,selected]);
  const detail = useQuery({queryKey:["portfolio-detail",selected,session.data?.id],
    refetchInterval:refreshInterval, refetchIntervalInBackground:true, enabled:!!session.data&&!!selected,
    queryFn:({signal})=>api<PortfolioDetail>(`/portfolios/${selected}`,{signal})});
  const refresh = () => {void client.invalidateQueries({queryKey:["my-portfolios"]}); void client.invalidateQueries({queryKey:["portfolio-detail"]});};
  const create = useMutation({mutationFn:()=>api<PortfolioRow>("/portfolios",{method:"POST",body:JSON.stringify({name,initial_cash:cash||"0",initial_date:openingDate})}),
    onSuccess:row=>{setName("");setCash("");setSelected(row.id);refresh();}});
  const add = useMutation({mutationFn:()=>api(`/portfolios/${selected}/entries`,{method:"POST",body:JSON.stringify({
    kind,trade_date:tradeDate,ticker:kind==="buy"||kind==="sell"?ticker.trim().toUpperCase():null,
    quantity:kind==="buy"||kind==="sell"?quantity:null,price:kind==="buy"||kind==="sell"?price:null,
    fees:kind==="buy"||kind==="sell"?fees:"0",amount:kind==="deposit"||kind==="withdrawal"?tradeAmount:null,
    note:note||null})}),onSuccess:()=>{setQuantity("");setPrice("");setFees("0");setTradeAmount("");setNote("");refresh();}});
  const remove = useMutation({mutationFn:(id:string)=>api(`/portfolios/${selected}/entries/${id}`,{method:"DELETE"}),onSuccess:refresh});
  const rename = useMutation({mutationFn:(next:string)=>api(`/portfolios/${selected}`,{method:"PATCH",body:JSON.stringify({name:next})}),onSuccess:refresh});
  const erase = useMutation({mutationFn:()=>api(`/portfolios/${selected}`,{method:"DELETE"}),onSuccess:()=>{setSelected("");refresh();}});
  function submitCreate(event:FormEvent) { event.preventDefault(); create.mutate(); }
  function submitTrade(event:FormEvent) { event.preventDefault(); add.mutate(); }
  const symbols = detail.data?.holdings.map(row=>row.ticker).sort().join(",") ?? "";
  const canStream = typeof window !== "undefined" && (
    !!process.env.NEXT_PUBLIC_MARKET_WS_ORIGIN || ["localhost", "127.0.0.1"].includes(window.location.hostname)
  );
  const feed = useMarketPrices(canStream ? selected : "", symbols, "portfolio");
  const batch = useQuery({
    queryKey:["portfolio-quotes",session.data?.id,selected,symbols],
    enabled:!!session.data && !!selected && !!symbols,
    queryFn:({signal})=>api<{checked_at:string; quotes:Record<string,Price>}>(
      `/market-feed/portfolio/${selected}/quotes`, {signal}),
    refetchInterval:refreshInterval, refetchIntervalInBackground:true, retry:false,
  });
  const prices = {...batch.data?.quotes};
  for (const [ticker, tick] of Object.entries(feed.quotes)) {
    const existing = prices[ticker];
    if (!existing || (tick.trade_date === existing.trade_date && (tick.time ?? "") >= (existing.time ?? ""))) {
      prices[ticker] = tick;
    }
  }
  const missing = detail.data?.holdings.filter(row =>
    !row.angel_snapshot && prices[row.ticker]?.trade_date !== row.live_date && row.price_date !== row.live_date
  ) ?? [];
  const snapshots = useQueries({queries:missing.map(({ticker})=>({
    queryKey:["provisional-stock-quote",ticker,session.data?.id],
    queryFn:({signal}:{signal:AbortSignal})=>api<ProvisionalQuote|null>(
      "/market-feed/provisional/"+encodeURIComponent(ticker),{signal}),
    staleTime:30000, refetchInterval:refreshInterval, refetchIntervalInBackground:true, retry:false,
  }))});
  snapshots.forEach(({data},index)=>{
    const row = missing[index];
    if (data && row && data.trade_date > (row.price_date ?? "")) {
      prices[row.ticker] = {...data, time:data.time.slice(11,19)};
    }
  });
  const report = detail.data && markPortfolio(detail.data, prices);
  const sessionDate = today();
  const quoted = report?.holdings.filter(row=>row.price_date === sessionDate && row.close != null).length ?? 0;
  if (session.isPending) return <State>Checking your account…</State>;
  if (!session.data) return <SignInNotice next="/portfolio">Your portfolios are private to your account.</SignInNotice>;
  return <div className={s.layout}>
    <aside className={`surface ${s.sidebar}`}>
      <div className="surface-top"><h2 className="section-title">Portfolios</h2><span className="subtle">{accounts.data?.length??0}</span></div>
      <div className={s.sidebarBody}>
        {accounts.isError && <State error>{accounts.error.message}</State>}
        <div className={s.list}>{accounts.data?.map(row=><button key={row.id} className={selected===row.id?s.selected:""}
          onClick={()=>setSelected(row.id)}><strong>{row.name}</strong><small>{row.entry_count} entries</small></button>)}</div>
        <form className={s.form} onSubmit={submitCreate}><h3>New portfolio</h3>
          <label className="field">Name<input required maxLength={80} placeholder="Long-term investments" value={name} onChange={e=>setName(e.target.value)}/></label>
          <label className="field">Opening cash · ₹<input type="number" min="0" step="0.01" placeholder="Optional" value={cash} onChange={e=>setCash(e.target.value)}/></label>
          <label className="field">Opening date<input type="date" max={today()} value={openingDate} onChange={e=>setOpeningDate(e.target.value)}/></label>
          <Button disabled={create.isPending} type="submit"><Plus size={16}/>Create portfolio</Button>
          {create.isError && <p className={s.error} role="alert">{create.error.message}</p>}
        </form>
      </div>
    </aside>
    <div className={s.main}>
      {!selected ? <div className="surface"><State>Create a portfolio to start recording trades and cash movements.</State></div>
        : detail.isError && !report ? <div className="surface"><State error>{detail.error.message}</State></div>
        : !report ? <div className="surface"><State>Loading portfolio…</State></div> : <>
        <div className="surface-top surface"><div><h2 className="section-title">{report.name}</h2>
          {symbols && <p className="subtle">{batch.isError ? "Angel One refresh failed · showing last available prices"
            : batch.data ? "Angel One · checked "+batch.data.checked_at.slice(11,19)+" IST"
            : "Checking Angel One…"} · {quoted}/{report.holdings.length} priced today · Refresh every 5 min</p>}
          {detail.isRefetchError && <p className={s.warning} role="status">Portfolio refresh failed. Showing the last available holdings.</p>}</div>
          <div className={s.actions}><Button variant="ghost" disabled={rename.isPending} onClick={()=>{const next=prompt("Portfolio name",report.name);if(next?.trim()&&next.trim()!==report.name)rename.mutate(next.trim());}}>Rename</Button>
            <Button variant="secondary" onClick={()=>csvDownload(`${report.name.replace(/[^a-z0-9-]/gi,"_")}-transactions.csv`,
            [["Date","Type","Ticker","Quantity","Price","Fees","Amount","Note"],...report.entries.map(row=>[row.trade_date,row.kind,row.ticker,row.quantity,row.price,row.fees,row.amount,row.note])])}>
            <Download size={15}/>Export CSV</Button>
            {!report.entries.length && <Button variant="ghost" disabled={erase.isPending} onClick={()=>{
              if (confirm(`Delete empty portfolio “${report.name}”?`)) erase.mutate();}}><Trash2 size={15}/>Delete</Button>}</div></div>
        <div className={s.metrics}>
          <div><small>Total equity</small><strong>{inr.format(report.total_equity)}</strong><span>Cash + priced holdings</span></div>
          <div><small>Invested market value</small><strong>{inr.format(report.market_value)}</strong><span>{report.holdings.length} open positions</span></div>
          <div><small>Available cash</small><strong>{inr.format(report.cash)}</strong><span>After all entries</span></div>
          <div><small>Total P&amp;L</small><strong className={report.total_pnl>=0?s.up:s.down}>{signed(report.total_pnl)}</strong><span>{formatReturn(report.unpriced_count ? null : report.total_pnl, report.net_contributions)} return on net contributions</span></div>
          <div><small>Realized P&amp;L</small><strong className={report.realized_pnl>=0?s.up:s.down}>{signed(report.realized_pnl)}</strong><span>FIFO cost basis</span></div>
          <div><small>Unrealized P&amp;L</small><strong className={report.unrealized_pnl>=0?s.up:s.down}>{signed(report.unrealized_pnl)}</strong><span>Open positions</span></div>
        </div>
        {rename.isError&&<p className={s.error} role="alert">{rename.error.message}</p>}
        {report.unpriced_count>0 && <p className={s.warning} role="status">{report.unpriced_count} holding(s) have no stored close. Equity and P&amp;L exclude their market value.</p>}
        <Holdings key={report.id} report={report}/>
        <StrategyCandidates portfolio={selected} user={session.data.id} review={(value,direction)=>{setKind(direction);setTicker(value);document.getElementById('portfolio-record-activity')?.scrollIntoView({behavior:'smooth'});}}/>
        <section className="surface" id="portfolio-record-activity"><div className="surface-top"><h2 className="section-title">Record activity</h2><span className="subtle">Buys require cash; sells require owned shares.</span></div>
          <form className={s.entryForm} onSubmit={submitTrade}>
            <label className="field">Type<select value={kind} onChange={e=>setKind(e.target.value as typeof kind)}>
              <option value="buy">Buy</option><option value="sell">Sell</option><option value="deposit">Deposit cash</option><option value="withdrawal">Withdraw cash</option></select></label>
            <label className="field">Date<input type="date" required max={today()} value={tradeDate} onChange={e=>setTradeDate(e.target.value)}/></label>
            {kind==="buy"||kind==="sell" ? <>
              <TickerPicker required value={ticker} onChange={value=>{setTicker(value);setPrice("");}}/>
              <label className="field">Shares<input required type="number" min="0.000001" step="any" value={quantity} onChange={e=>setQuantity(e.target.value)}/></label>
              <label className="field">Price per share · ₹<input required type="number" min="0.0001" step="any" value={price} onChange={e=>setPrice(e.target.value)}/></label>
              {tradeDate===today() && <PaperPrice ticker={ticker} onSelect={setPrice}/>}
              <label className="field">Fees · ₹<input required type="number" min="0" step="any" value={fees} onChange={e=>setFees(e.target.value)}/></label>
            </> : <label className="field">Amount · ₹<input required type="number" min="0.01" step="any" value={tradeAmount} onChange={e=>setTradeAmount(e.target.value)}/></label>}
            <label className={`field ${s.note}`}>Note<input maxLength={500} placeholder="Optional research or trade note" value={note} onChange={e=>setNote(e.target.value)}/></label>
            <div className={s.submit}><Button disabled={add.isPending} type="submit">{add.isPending?"Saving…":"Save activity"}</Button>
              {add.isError && <span className={s.error} role="alert">{add.error.message}</span>}</div>
          </form></section>
        <section className="surface"><div className="surface-top"><h2 className="section-title">Activity ledger</h2><span className="subtle">{report.entries.length} entries · newest first</span></div>
          <div className="table-scroll"><table><thead><tr><th>Date</th><th>Type</th><th>Ticker</th><th>Quantity</th><th>Price</th><th>Fees</th><th>Cash amount</th><th>Note</th><th/></tr></thead>
            <tbody>{report.entries.map(row=><tr key={row.id}><td>{row.trade_date}</td><td className={s.kind}>{row.kind}</td>
              <td>{row.ticker?<StockTicker ticker={row.ticker}/>:"—"}</td>
              <td>{row.quantity??"—"}</td><td>{amount(row.price)}</td><td>{row.fees?inr.format(row.fees):"—"}</td><td>{amount(row.amount)}</td>
              <td className={s.noteCell}>{row.note||"—"}</td><td><button className={s.icon} aria-label={`Delete ${row.kind} entry from ${row.trade_date}`}
                disabled={remove.isPending} onClick={()=>{if(confirm("Delete this ledger entry? Later entries must remain valid.")) remove.mutate(row.id);}}><Trash2 size={15}/></button></td></tr>)}</tbody></table>
            {!report.entries.length && <State>No activity yet.</State>}</div>
          {remove.isError && <p className={s.error} role="alert">{remove.error.message}</p>}</section>
      </>}
      <AngelOnePanel manual={report?.holdings??[]}/>
      <p className={s.hint}>The broker comparison uses your last synced holdings.</p>
    </div>
  </div>;
}

function levelStatus(row: Holding) {
  if (row.stop_loss == null && row.target == null) return "No levels";
  if (row.close == null) return "Awaiting price";
  if (row.stop_loss != null && row.close <= row.stop_loss) return "Stop-loss reached";
  if (row.target != null && row.close >= row.target) return "Target reached";
  return "Monitoring";
}

function LevelInput({label, name, level, cost}: {
  label:string; name:string; level:number|null|undefined; cost:number;
}) {
  const [price, setPrice] = useState(level == null ? "" : String(level));
  const asPercent = (value:number) => String(Number(((value / cost - 1) * 100).toFixed(4)));
  const [percent, setPercent] = useState(level == null || cost <= 0 ? "" : asPercent(level));
  return <fieldset>
    <legend>{label}</legend>
    <label className="field">Price per share (₹)<input name={name} type="number" min="0.0001" max="1000000000" step="any"
      value={price} onChange={e=>{
        const input = e.currentTarget;
        setPrice(input.value);
        setPercent(cost > 0 && Number.isFinite(input.valueAsNumber) ? asPercent(input.valueAsNumber) : "");
      }}/></label>
    <label className="field">Change from avg cost (%)<input type="number" step="any" disabled={cost <= 0}
      value={percent} onChange={e=>{
        const input = e.currentTarget;
        setPercent(input.value);
        setPrice(Number.isFinite(input.valueAsNumber) ? String(Number((cost * (1 + input.valueAsNumber / 100)).toFixed(4))) : "");
      }}/></label>
  </fieldset>;
}

function HoldingLevel({level, row}: {level:number|null|undefined; row:Holding}) {
  if (level == null) return <>—</>;
  const projectedPnl = level * row.quantity - row.cost_basis;
  return <span title={`${levelStatus(row)} · ${formatReturn(projectedPnl, row.cost_basis)} · ${signed(projectedPnl)} P&L`}>{inr.format(level)}</span>;
}

function HoldingLevelEditor({portfolio, row}: {portfolio:string; row:Holding}) {
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState("");
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (levels:{stop_loss:number|null; target:number|null}) =>
      api(`/portfolios/${portfolio}/levels`, {method:"POST",body:JSON.stringify({ticker:row.ticker,...levels})}),
    onSuccess: async () => {
      await client.invalidateQueries({queryKey:["portfolio-detail",portfolio]});
      setEditing(false);
    },
  });
  function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const stop = data.get("stop") ? Number(data.get("stop")) : null;
    const target = data.get("target") ? Number(data.get("target")) : null;
    if (stop !== null && target !== null && target <= stop) {
      setError("Enter a target above the stop-loss."); return;
    }
    setError(""); save.mutate({stop_loss:stop,target});
  }
  if (!editing) return <Button variant="secondary" aria-label={`Edit price levels for ${row.ticker}`} onClick={()=>{save.reset();setError("");setEditing(true);}}>Edit</Button>;
  return <form onSubmit={submit} aria-label={`Price levels for ${row.ticker}`}>
    <LevelInput label="Stop-loss" name="stop" level={row.stop_loss} cost={row.average_cost}/>
    <LevelInput label="Target" name="target" level={row.target} cost={row.average_cost}/>
    <small>Use a negative percentage for a price below average cost. Leave a level blank to clear it.</small>
    <div className={s.actions}><Button type="submit" disabled={save.isPending}>{save.isPending?"Saving…":"Save"}</Button>
      <Button type="button" variant="secondary" disabled={save.isPending} onClick={()=>setEditing(false)}>Cancel</Button></div>
    {(error || save.error) && <span role="alert">{error || save.error?.message}</span>}
  </form>;
}

type HoldingColumn = {
  label: string;
  title?: string;
  value: (row: Holding) => number | string | null | undefined;
};

const holdingColumns: HoldingColumn[] = [
  {label:"Stock", value:row=>row.ticker},
  {label:"Buy date / Trading days", value:row=>row.buy_date, title:"Completed NSE sessions after the oldest purchase still held"},
  {label:"Qty", value:row=>row.quantity},
  {label:"Buy price", value:row=>row.average_cost, title:"Average cost of remaining shares including buy fees"},
  {label:"Current price", value:row=>row.close},
  {label:"Overall P&L (%)", value:row=>row.unrealized_pnl, title:"Unrealized P&L and return on cost, sorted by rupee amount"},
  {label:"Day’s P&L (%)", value:row=>row.day_pnl, title:"Day’s P&L and return, sorted by rupee amount"},
  {label:"Stop-loss", value:row=>row.stop_loss},
  {label:"Target", value:row=>row.target},
];

type HoldingSort = {column: HoldingColumn; direction: "ascending" | "descending"};

function compareHoldings(a: Holding, b: Holding, sort: HoldingSort) {
  const left = sort.column.value(a);
  const right = sort.column.value(b);
  if (left == null || right == null) return Number(left == null) - Number(right == null);
  const order = typeof left === "number" && typeof right === "number"
    ? left - right : String(left).localeCompare(String(right));
  return sort.direction === "ascending" ? order : -order;
}

function Holdings({report}: {report: PortfolioDetail}) {
  const [sort, setSort] = useState<HoldingSort | null>(null);
  const [ticker, setTicker] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [side, setSide] = useState("");
  const [performance, setPerformance] = useState("");
  const [level, setLevel] = useState("");
  const invalidRange = Boolean(from && to && from > to);
  const matchingTrades = new Set<string>();
  for (const entry of report.entries) {
    if (!entry.ticker || (entry.kind !== "buy" && entry.kind !== "sell")) continue;
    if ((side && entry.kind !== side) || (from && entry.trade_date < from) || (to && entry.trade_date > to)) continue;
    matchingTrades.add(entry.ticker);
  }
  const search = ticker.trim().toUpperCase();
  const rows = report.holdings.filter(row => {
    if (invalidRange || !row.ticker.includes(search)) return false;
    if ((from || to || side) && !matchingTrades.has(row.ticker)) return false;
    if (level && levelStatus(row) !== level) return false;
    const pnl = row.unrealized_pnl;
    const status = pnl == null ? "unpriced" : pnl > 0 ? "gain" : pnl < 0 ? "loss" : "flat";
    return !performance || performance === status;
  });
  if (sort) rows.sort((a, b) => compareHoldings(a, b, sort));
  const shares = rows.reduce((total, row) => total + row.quantity, 0);
  function clear() {
    setTicker(""); setFrom(""); setTo(""); setSide(""); setPerformance(""); setLevel("");
  }
  return <section className="surface">
    <div className="surface-top"><h2 className="section-title">Holdings</h2>
      <span className="subtle" role="status">{rows.length} of {report.holdings.length} open positions · {shares.toLocaleString("en-IN",{maximumFractionDigits:6})} shares held</span>
    </div>
    <div className={s.entryForm} role="group" aria-label="Holdings filters">
      <label className="field">Ticker<input type="search" placeholder="Search ticker" value={ticker} onChange={e=>setTicker(e.target.value)}/></label>
      <label className="field">Transaction from<input type="date" value={from} max={to || undefined} onChange={e=>setFrom(e.target.value)}/></label>
      <label className="field">Transaction through<input type="date" value={to} min={from || undefined} onChange={e=>setTo(e.target.value)}/></label>
      <label className="field">Trade type<select value={side} onChange={e=>setSide(e.target.value)}>
        <option value="">All trades</option><option value="buy">Buy</option><option value="sell">Sell</option></select></label>
      <label className="field">Unrealized P&amp;L<select value={performance} onChange={e=>setPerformance(e.target.value)}>
        <option value="">All positions</option><option value="gain">Gain</option><option value="loss">Loss</option><option value="flat">Break-even</option><option value="unpriced">Unpriced</option></select></label>
      <label className="field">Price level<select value={level} onChange={e=>setLevel(e.target.value)}>
        <option value="">All levels</option>{["Stop-loss reached","Target reached","Monitoring","Awaiting price","No levels"].map(value=><option key={value}>{value}</option>)}</select></label>
      <Button type="button" variant="secondary" onClick={clear} disabled={!(ticker || from || to || side || performance || level)}>Clear filters</Button>
      <p className={s.note}>Dates filter trades. Holdings use Angel One prices when available and stored closes otherwise.</p>
      {invalidRange && <p className={s.error} role="alert">Choose an end date on or after the start date.</p>}
    </div>
    <div className="table-scroll">
      <table className={s.holdings}>
        <thead><tr>
          {holdingColumns.map(column => {
            const direction = sort?.column === column ? sort.direction : undefined;
            const Icon = direction === "ascending" ? ArrowUp : direction === "descending" ? ArrowDown : ArrowUpDown;
            return <th key={column.label} scope="col" aria-sort={direction} title={column.title}>
              <button type="button" className={s.sortHeader}
                onClick={()=>setSort({column, direction:direction === "ascending" ? "descending" : "ascending"})}>
                {column.label}<Icon size={13} aria-hidden="true"/>
              </button>
            </th>;
          })}
        </tr></thead>
        <tbody>{rows.map(row=><tr key={row.ticker}>
          <td><StockTicker ticker={row.ticker}/></td>
          <td>
            {row.buy_date ?? "—"}
            {row.days_held != null && <span className="subtle"> ({row.days_held} {row.days_held === 1 ? "day" : "days"})</span>}
          </td>
          <td>{row.quantity.toLocaleString("en-IN",{maximumFractionDigits:6})}</td>
          <td>{inr.format(row.average_cost)}</td>
          <td>{amount(row.close)}</td>
          <td className={pnlColor(row.unrealized_pnl)}>
            {row.unrealized_pnl == null ? "—" : signed(row.unrealized_pnl)}
            {row.unrealized_pnl != null && row.cost_basis > 0 && <> ({formatReturn(row.unrealized_pnl, row.cost_basis)})</>}
          </td>
          <td className={pnlColor(row.day_pnl)}>
            {row.day_pnl == null ? "—" : signed(row.day_pnl)}
            {row.day_return_pct != null && <> ({percentReturn.format(row.day_return_pct / 100)})</>}
          </td>
          <td><HoldingLevel level={row.stop_loss} row={row}/></td>
          <td><HoldingLevel level={row.target} row={row}/><HoldingLevelEditor portfolio={report.id} row={row}/></td>
        </tr>)}</tbody>
      </table>
            {!rows.length && !invalidRange && <State>{report.holdings.length ? "No open holdings match these filters." : "No open holdings. Add cash, then record a buy."}</State>}</div></section>;
}
