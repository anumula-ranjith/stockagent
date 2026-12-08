"use client";

import { useQuery } from "@tanstack/react-query";
import { State } from "@/components/presentation";
import { api } from "@/lib/api";
import type { components } from "@/lib/api-types";
import type { Periods } from "@/lib/stock-context";
import { defaultScreen, intradayLabel, type ScreenFilters } from "@/lib/screen-filters";
import { dateLabel, rupees } from "@/lib/utils";
import styles from "./stock-indicators.module.css";

type Report = components["schemas"]["StockIndicators"];
type Reading = [string, string];
const usd = new Intl.NumberFormat("en-US", {style:"currency", currency:"USD"});
const numbers = {us:new Intl.NumberFormat("en-US", {maximumFractionDigits:2}), india:new Intl.NumberFormat("en-IN", {maximumFractionDigits:2})};
function cross(event: string | null, date: string | null) {
  if (!event || !date) return "Unavailable";
  const label = event === "up" ? "Crossed above" : event === "down" ? "Crossed below" : "No crossover";
  return label + " · " + dateLabel(date);
}

export function StockIndicators({ticker, periods, screen, market = "india"}: {ticker: string; periods: Periods; screen?: ScreenFilters; market?: "india" | "us"}) {
  function format(value: number | null | undefined, unit = "") {
    if (value == null || !Number.isFinite(value)) return "Unavailable";
    return unit === "price" ? (market === "us" ? usd : rupees).format(value) : numbers[market].format(value) + unit;
  }
  const settings = screen ?? defaultScreen;
  const parameters = {...periods, sma_period: settings.sma_period, rsi_period: settings.rsi_period,
    atr_period: settings.atr_period, adx_period: settings.adx_period, bb_period: settings.bb_period,
    bb_std: settings.bb_std, stoch_period: settings.stoch_period, stoch_smooth: settings.stoch_smooth,
    roc_period: settings.roc_period, volume_period: settings.volume_period};
  const query = useQuery({queryKey: ["stock-indicators", market, ticker, parameters],
    queryFn: ({signal}) => api<Report>((market === "us" ? "/us/indicators/" : "/screener/stock/") + encodeURIComponent(ticker), {
      method: "POST", signal, body: JSON.stringify(parameters),
    })});
  const report = query.data;
  const v = report?.values;
  const indicator = (key: string, unit = "") => format(v?.technical?.[key], unit);
  const groups: [string, Reading[]][] = !v || !report ? [] : [
    ["Trend", [
      [`EMA (${periods.ema_fast})`, format(v.ema_fast,"price")], [`EMA (${periods.ema_slow})`, format(v.ema_slow,"price")],
      ["EMA crossover", cross(v.ema_cross, report.ema_date)],
      [`SMA (${settings.sma_period})`, indicator("sma","price")], ["SMA (50)", indicator("sma_50","price")], ["SMA (200)", indicator("sma_200","price")],
      [`ADX (${settings.adx_period})`, indicator("adx")], ["+DI", indicator("plus_di")], ["−DI", indicator("minus_di")],
    ]],
    ["Momentum", [
      [`RSI (${settings.rsi_period})`, indicator("rsi")], [`Rate of change (${settings.roc_period})`, indicator("roc","%")],
      [`MACD (${periods.macd_fast}, ${periods.macd_slow})`, format(v.macd)], [`Signal (${periods.macd_signal})`, format(v.macd_signal)],
      ["MACD histogram", format(v.macd_hist)], ["MACD crossover", cross(v.macd_cross,report.macd_date)],
      [`Stochastic %K (${settings.stoch_period})`, indicator("stoch_k")], [`Stochastic %D (${settings.stoch_smooth})`, indicator("stoch_d")],
      [`Williams %R (${settings.stoch_period})`, indicator("williams_r")],
    ]],
    ["Volatility", [
      [`ATR (${settings.atr_period})`, indicator("atr","price")], ["ATR / close", indicator("atr_pct","%")],
      ["Bollinger upper", indicator("bb_upper","price")], ["Bollinger middle", indicator("bb_middle","price")],
      ["Bollinger lower", indicator("bb_lower","price")], ["Bollinger %B", indicator("bb_pct","%")], ["Bollinger bandwidth", indicator("bb_width","%")],
    ]],
    ["Volume", [["On-balance volume", indicator("obv"," shares")], [`Volume / prior ${settings.volume_period}-session mean`, indicator("volume_ratio","×")]]],
    ["52-week range", [["Low", format(v.low_52w,"price")], ["High",format(v.high_52w,"price")],
      ["Above low",format(v.above_low_pct,"%")], ["Below high",format(v.below_high_pct,"%")]]],
  ];
  return <section className="surface" aria-label="Technical indicators">
    <div className="surface-top"><h2 className="section-title">Technical indicators · {ticker}</h2>
      {report?.asof && <span className="subtle">{[dateLabel(report.asof), intradayLabel(report)].filter(Boolean).join(" · ")}</span>}</div>
    <div className={styles.body}>{query.isError ? <State error>{query.error.message}</State> : !report ? <State>Calculating indicators…</State>
      : !v ? <State>No daily price observations are available for {ticker}.</State>
      : <div className={styles.readings}>{groups.map(([title, rows]) => <article key={title}><h3>{title}</h3>
        <dl className={styles.indicatorList}>{rows.map(([label,value],index) => <div key={index}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
      </article>)}</div>}</div>
  </section>;
}
