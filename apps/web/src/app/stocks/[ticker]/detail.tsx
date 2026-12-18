"use client";

import { useQuery } from "@tanstack/react-query";
import { LatestStockNews } from "@/app/news/company-news";
import { ProvisionalStockQuote, useProvisionalStockQuote } from "@/components/provisional-stock-quote";
import { StockActions } from "@/components/stock-actions";
import { StockReturnLink } from "@/components/stock-return-link";
import { useMarketPrices } from "@/lib/use-market-prices";
import type {components} from "@/lib/api-types";
import { ChartColumn, TrendingDown, CircleDollarSign } from "lucide-react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useMemo, useState, useSyncExternalStore } from "react";
import { SignInNotice, State } from "@/components/presentation";
import { useSession } from "@/components/providers";
import { api, ApiError, type HistoryPoint, type PriceBar, type NSEListing } from "@/lib/api";
import { stockHref, type ChartRules, type Periods } from "@/lib/stock-context";
import { screenDescription, type ScreenFilters } from "@/lib/screen-filters";
import type { Settings } from "@/app/dashboard/ranker-model";
import { StockIndicators } from "./stock-indicators";
import { Derivatives } from "./angel-panels";
import { StockProfile, metricValue, fundamentalSources } from "./stock-profile";
import { CompanyDescription } from "@/components/company-description";
import { AgentAnalysis } from "./agent-analysis";
import styles from "./stock-indicators.module.css";
import { dateLabel, rupees } from "@/lib/utils";

const PriceChart = dynamic(() => import("@/components/price-chart"), { ssr: false, loading: () => <State>Loading price chart…</State> });
const HistoryChart = dynamic(() => import("@/components/research-charts").then(module => module.HistoryChart), {
  ssr: false, loading: () => <State>Loading score chart…</State>,
});
// During hydration the shared query cache may already contain a session or prices.
const subscribeToHydration = () => () => {};
const clientSnapshot = () => true;
const serverSnapshot = () => false;

const periods = [[90, "3M"], [182,"6M"], [365, "1Y"], [1095, "3Y"], [3650, "All"]] as const;
export function StockDetail({ ticker, periods: inputs, rules, settings, asof, screen }: {
  ticker: string; periods: Periods; rules: ChartRules; settings?: Settings; asof?: string; screen?: ScreenFilters;
}) {
  const hydrated = useSyncExternalStore(subscribeToHydration, clientSnapshot, serverSnapshot);
  const [days, setDays] = useState<number>(365);
  const [analysisDate, setAnalysisDate] = useState(asof || "");
  const [search, setSearch] = useState("");
  const [searchError, setSearchError] = useState("");
  const encoded = encodeURIComponent(ticker);
  const session = useSession();
  const universe = useQuery({queryKey:["nse-directory"],refetchInterval:300000,
    queryFn:({signal}) => api<NSEListing[]>("/universe?all_nse=true",{signal})});
  const listing = universe.data?.find(row => row.ticker === ticker);
  const companyName = listing?.company_name;
  const technicalOnly = !!listing?.technical_only;
  const research = !!session.data && !!universe.data && !technicalOnly;
  const prices = useQuery({
    queryKey: ["price", ticker, 3650], refetchInterval:300000,
    queryFn: ({ signal }) => api<PriceBar[]>(`/prices/${encoded}?days=3650`, { signal }),
  });
  const [source,setSource]=useState("angel");
  const brokerBars=useQuery({queryKey:["angel-candles",ticker],enabled:research && source==="angel",
    queryFn:({signal})=>api<PriceBar[]>("/market-feed/stock/"+encoded+"/candles",{signal}),staleTime:300000});
  const provisional = useProvisionalStockQuote(ticker, research ? session.data?.id : undefined);
  const usingBroker = source === "angel" && research;
  const storedBars = usingBroker && brokerBars.data?.length ? brokerBars.data : prices.data;
  const chartBars = useMemo(() => {
    const latestBar = prices.data?.at(-1);
    if (storedBars && latestBar?.source==="angel_one_provisional" && latestBar.date >= (storedBars.at(-1)?.date ?? "")) {
      return [...storedBars.filter(bar => bar.date < latestBar.date), latestBar];
    }
    const q = provisional.data;
    if (!storedBars || !q || ![q.open, q.high, q.low, q.price].every(n => typeof n === "number" && Number.isFinite(n) && n > 0)
        || storedBars.some(bar => bar.date > q.trade_date)) return storedBars;
    return [...storedBars.filter(bar => bar.date !== q.trade_date), {date: q.trade_date, open: q.open, high: q.high, low: q.low,
      close: q.price, volume: q.volume, source: "angel_one_provisional"}];
  }, [storedBars, provisional.data, prices.data]);
  const history = useQuery({
    queryKey: ["history", ticker, session.data?.id], enabled: research,
    queryFn: ({ signal }) => api<HistoryPoint[]>(`/scores/${encoded}`, { signal }),
  });
  const term = search.trim().toLowerCase();
  const matches = term ? (universe.data ?? []).filter(row =>
    row.ticker.toLowerCase().includes(term) || row.symbol?.toLowerCase().includes(term) || row.company_name?.toLowerCase().includes(term)
  ).sort((a,b) => Number(b.ticker.toLowerCase().startsWith(term)) - Number(a.ticker.toLowerCase().startsWith(term))
    || a.ticker.localeCompare(b.ticker)).slice(0,6) : [];
  const href = (symbol: string) => stockHref(symbol,{periods:inputs,rules:rules,settings,asof:analysisDate||undefined,screen:screen});
  const latest = prices.data?.filter(row => row.close != null).at(-1);
  const tab = (value: number, label: string) => <button key={value} aria-pressed={days === value} onClick={() => setDays(value)}>{label}</button>;
  const profile=useQuery({queryKey:["stock-profile",ticker,session.data?.id],enabled:research,
    queryFn:({signal})=>api<components["schemas"]["Profile"]>("/stock-profile/"+encoded,{signal})}).data;
  const sources=profile && fundamentalSources(profile);
  const q=latest && (technicalOnly || latest.source==="angel_one_provisional")
    ? {...latest,previous_close:prices.data?.at(-2)?.close} : profile?.quote;
  const live=useMarketPrices(research?ticker:"",ticker,"subscribe").quotes[ticker];
  const price=live?.price??listing?.live_price??q?.close??latest?.close;
  const change=price!=null && q?.previous_close ? price-q.previous_close : null;
  const money=(n:number|null|undefined)=>n==null?"—":rupees.format(n);
  const name=profile?.company_name??companyName??ticker;
  const rangeBars=prices.data?.filter(row=>latest && Date.parse(row.date)>Date.parse(latest.date)-365*86400000 && row.high!=null && row.low!=null)??[];
  const hi=rangeBars.length>=240?Math.max(...rangeBars.map(r=>r.high!)):null;
  const lo=rangeBars.length>=240?Math.min(...rangeBars.map(r=>r.low!)):null;
  const [active,setActive]=useState("overview");
  return <div className="dossierBody"><header className="hero card">
    <div className="heroTools"><StockReturnLink/><form className={styles.stockSearch} role="search" onSubmit={event=>{
      event.preventDefault();
      if (matches.length) { setSearchError(""); window.open(href(matches[0].ticker), "_blank"); }
      else setSearchError(universe.isPending ? "Stock list is loading." : universe.isError ? "Stock search is unavailable. Please refresh and try again." : "No matching company found.");
    }}>
      <label htmlFor="detail-stock-search">Search company</label>
      <div className={styles.stockSearchControls}><input id="detail-stock-search" type="search" value={search}
        onChange={event=>{setSearch(event.target.value);setSearchError("");}} placeholder="Company name or NSE ticker" autoComplete="off"/>
        <button type="submit" aria-label="Search company">Search</button></div>
      {(searchError || (term && !matches.length)) && <p role="status" className={styles.searchMessage}>{searchError || (universe.isPending ? "Loading companies..." : universe.isError ? "Stock search is unavailable. Please refresh and try again." : "No matching company found.")}</p>}
      {term && matches.length>0 && <ul className={styles.searchMatches} aria-label="Matching stocks">{matches.map(row=><li key={row.ticker}>
        <Link href={href(row.ticker)} target="_blank" rel="opener" referrerPolicy="same-origin">{row.company_name?.trim() || row.ticker}</Link></li>)}</ul>}
    </form></div><div className="hero-row"><div className="co"><span className="co-logo">{name.split(/\s+/).slice(0,2).map(w=>w[0]).join("")}</span><div><h1>{name}</h1><div className="chips"><span className="chip primaryChip">NSE: {ticker}</span>
    {[profile?.isin && "ISIN "+profile.isin,profile?.industry,profile?.cap_segment && profile.cap_segment+" cap",...(profile?.memberships??[]).map(m=>m.name)].filter(Boolean).map((v,i)=><span className="chip" key={i}>{v}</span>)}</div></div></div>
    {technicalOnly && <div className="heroCompanyDescription subtle">
      {listing?.series?.startsWith("S") ? "NSE SME" : "NSE main board"} · {listing?.series} · {listing?.live_price ? "Angel One live · "+listing.live_time?.slice(11,19)+" IST · 5 min refresh" : listing?.last_trade ?
      "Daily indicators use unadjusted prices through the last traded session. Corporate actions can affect these values." :
      "Awaiting the first completed NSE trading session."}</div>}
    {research && <div className="heroCompanyDescription" id="about"><CompanyDescription key={ticker} ticker={ticker} market="india" compact/></div>}
    <div className="price"><div className="price-v">{money(price)}</div>{change!=null && q?.previous_close && <b className={change<0?"fall":"rise"}>{change>0?"+":""}{money(change)} ({(change*100/q.previous_close).toFixed(2)}%)</b>}
    <div className="price-s">{live ? `Angel One · ${live.source==="tick"?"streaming":"snapshot"} · ${live.time??""} IST` : q ? (technicalOnly ? (listing?.live_price ? "Angel One" : "NSE") : q.source)+" · "+dateLabel(q.date) : latest && dateLabel(latest.date)}</div>{sources && <div className="financialSource">Financial data · {sources}</div>}</div></div>
    <div className="hero-stats">{[["Open",money(q?.open??latest?.open)],["Day high",money(q?.high??latest?.high)],["Day low",money(q?.low??latest?.low)],["Prev. close",money(q?.previous_close)],["Volume",(q?.volume??latest?.volume)?.toLocaleString("en-IN")??"—"]].map(([label,value])=><div className="hs" key={label}><div className="l">{label}</div><div className="v">{value}</div></div>)}{session.data && <StockActions ticker={ticker} expanded/>}</div></header>
    {hydrated ? <>
    {research && <ProvisionalStockQuote quote={provisional}/>}
    <div className="surface" id="prices">
      <div className="surface-top priceTitle"><h2 className="section-title">Price history</h2><small>Daily candles</small>
        <div className="tabs" aria-label="Price range">{periods.filter(([value])=>source!=="angel" || value!==1095).map(([value,label])=>tab(value,label))}</div></div>
      {research && <div className="sourceChoice"><select aria-label="Candle source" value={source} onChange={event=>setSource(event.target.value)}><option value="warehouse">Stored daily candles</option><option value="angel">Angel One daily candles</option></select></div>}
      <div className="chart-pad">
        {usingBroker && !brokerBars.isPending && !brokerBars.data?.length && <p className="candleNotice">Angel One candles are unavailable. Showing locally stored history.</p>}
        {chartBars !== storedBars && provisional.data && <p className="candleNotice">{dateLabel(provisional.data.trade_date)} · Provisional Angel One candle. The final NSE close may differ.</p>}
        {chartBars ? <PriceChart prices={chartBars} periods={inputs} rules={rules} days={days}/> : prices.isError ? prices.error instanceof ApiError && prices.error.status === 404
          ? <State>No price data is available for this range.</State> : <State error>{prices.error.message}</State>
          : <State>Loading prices…</State>}
      </div>
    </div>
    {technicalOnly ? <div id="indicators">{!session.data
      ? <SignInNotice next={"/stocks/"+encoded}>Sign in to view technical indicators.</SignInNotice>
      : listing?.last_trade || listing?.live_price
      ? <StockIndicators ticker={ticker} periods={inputs} screen={screen}/>
      : <State>Technical indicators will appear as trading history becomes available.</State>}</div> : <>
    <nav className="sectionNav" aria-label="Stock sections">{[["overview","Overview"],...(session.data?[["analysis","Agent readings"],["indicators","Technical indicators"],["fundamentals","Fundamentals"]]:[]),["history","Score history"],...(session.data?[["about","Company"]]:[]),["news","News"],...(session.data?[["derivatives","Derivatives"]]:[])].map(([id,label])=><a href={"#"+id} aria-current={active===id?"location":undefined} onClick={()=>setActive(id)} key={id}>{label}</a>)}</nav>
    <div id="overview" className="kpis">{(["market_cap","eps_ttm","dividend_yield"] as const).map((key,i)=>{const m=profile?.fundamentals.find(v=>v.key===key);const Icon=[ChartColumn,TrendingDown,CircleDollarSign][i];return <article className="card kpi" key={key}><span className={"icon "+["b","r","g"][i]}><Icon size={17}/></span><div><div className="l">{["Market cap","Diluted EPS (TTM)","Dividend yield"][i]}</div><div className="v" style={{color:m && m.value<0?"var(--down)":undefined}}>{m?metricValue(m):"—"}</div></div></article>})}
    <article className="card kpi rangeKpi"><div className="rangeHeader"><span className="l">52-week range</span>{hi && price!=null && <b>{((1-price/hi)*100).toFixed(1)}% below high</b>}</div><div className="range-track">{price!=null && lo!=null && hi!=null && hi>lo && <i className="range-dot" style={{left:Math.max(0,Math.min(100,100*(price-lo)/(hi-lo)))+"%"}}/>}</div><div className="range-ends"><span>{money(lo)}</span><span>{money(hi)}</span></div></article></div>
    {session.data && <AgentAnalysis summary ticker={ticker} settings={settings} asof={analysisDate||undefined}/>}
    {screen && <div className="surface surface-top"><div>
      <h2 className="section-title">Applied screener filters</h2><p>{screenDescription(screen)}</p>
    </div>{session.data && <a className="text-link" href="#indicators">View indicator results</a>}</div>}
    {session.data ? <>
      <div className="surface-top" id="analysis"><span>{settings ? "Custom dashboard weights and rules" : "Default dashboard weights and rules"}</span>
        <label className="field">Ranking date<input type="date" value={analysisDate}
          max={new Intl.DateTimeFormat("en-CA",{timeZone:"Asia/Kolkata"}).format(new Date())}
          onChange={e=>setAnalysisDate(e.target.value)}/></label></div>
      <AgentAnalysis ticker={ticker} settings={settings} asof={analysisDate || undefined}/>
      <div id="indicators"><StockIndicators ticker={ticker} periods={inputs} screen={screen}/></div>
    </> : !session.isPending && <SignInNotice next={stockHref(ticker,{periods:inputs,rules,settings,asof,screen})}>View the company profile, four agent readings and technical indicators.</SignInNotice>}
    {session.data && <StockProfile ticker={ticker}/>}
    <div className="surface" id="history">
      <div className="surface-top"><h2 className="section-title">Agent score history</h2></div>
      {session.isPending ? <State>Checking your session…</State>
        : !session.data ? <State>Sign in to view historical scores.</State>
        : history.isError ? <State error>{history.error.message}</State>
        : history.data ? <div className="chart-pad"><HistoryChart points={history.data}/></div> : <State>Loading scores…</State>}
    </div>
    </>}
    <LatestStockNews symbol={ticker}/>
    {research && <Derivatives ticker={ticker}/>}
    </> : <State>Loading stock details…</State>}
  </div>;
}
