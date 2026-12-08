"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { indiaDay, quoteTime, type ProvisionalQuote } from "@/lib/provisional-prices";
import { dateLabel, rupees } from "@/lib/utils";

export function useProvisionalStockQuote(ticker: string, user?: string) {
  return useQuery({
    queryKey: ["provisional-stock-quote", ticker, user],
    enabled: !!user,
    queryFn: ({signal}) => api<ProvisionalQuote | null>(`/market-feed/provisional/${encodeURIComponent(ticker)}`, {signal}),
    refetchInterval: 30_000,
    refetchOnWindowFocus: "always",
    staleTime: 20_000,
  });
}

export function ProvisionalStockQuote({quote}: {quote: ReturnType<typeof useProvisionalStockQuote>}) {
  const data = quote.data;
  if (!data) return quote.isError
    ? <p role="status" className="candleNotice">Provisional Angel One prices are unavailable. Complete EOD data remains displayed.</p>
    : null;
  const today = data.trade_date === indiaDay();
  return <section className="surface" aria-label="Provisional Angel One quote">
    <div className="surface-top"><div>
      <h2 className="section-title">{today ? "Today’s" : dateLabel(data.trade_date)} Angel One quote · Provisional</h2>
      <p>Pending a complete NSE EOD publication. Research scores use the published dataset.</p>
    </div></div>
    <div className="hero-stats">
      <div className="hs"><div className="l">Provisional price</div><div className="v">{rupees.format(data.price)}</div></div>
      <div className="hs"><div className="l">Session volume</div><div className="v">{data.volume.toLocaleString("en-IN")}</div></div>
      <div className="hs"><div className="l">Last exchange trade</div><div className="v">{quoteTime(data.time)}</div></div>
    </div>
    {(!today || quote.isError) && <p role="status" className="candleNotice">{quote.isError ? "Refresh failed. Keeping the last successful provisional quote." : "This is the last successful provisional session; today’s validated capture is not available."}</p>}
  </section>;
}
