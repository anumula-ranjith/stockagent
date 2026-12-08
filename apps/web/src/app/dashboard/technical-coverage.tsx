"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { api } from "@/lib/api";
import { dateLabel } from "@/lib/utils";
import styles from "./technical-coverage.module.css";

interface IndicatorCoverage {
  key: string;
  label: string;
  available: number;
  pending_tickers: string[];
  pending_reasons: Record<string, string>;
}

interface CoverageReport {
  session: string;
  completed_at: string;
  universe: number;
  complete: number;
  indicators: IndicatorCoverage[];
}

const completionTime = new Intl.DateTimeFormat("en-IN", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata",
});

export function TechnicalCoverage({ userId }: { userId: string }) {
  const query = useQuery({
    queryKey: ["nse-technical-coverage", userId],
    queryFn: ({ signal }) => api<CoverageReport | null>("/screener/technical-coverage", { signal }),
    staleTime: 30_000,
    refetchInterval: 60_000,
  });
  const report = query.data;
  return <details className={styles.panel}>
    <summary>
      <strong>After-close indicator coverage</strong>
      {report && <span>{dateLabel(report.session)} · {report.complete} of {report.universe} stocks complete</span>}
    </summary>
    <div className={styles.body}>
      {query.isPending && <p role="status">Loading the latest coverage report…</p>}
      {query.isError && <p role="alert">Could not refresh indicator coverage.{" "}
        <button type="button" onClick={() => void query.refetch()}>Retry</button></p>}
      {query.isSuccess && !report && <p>No completed after-close coverage report is available yet.</p>}
      {report && <>
        <p>Full Nifty 500 universe · {report.indicators.length} indicators · Completed{" "}
          <time dateTime={report.completed_at}>{completionTime.format(new Date(report.completed_at))} IST</time></p>
        <table className={styles.table}>
          <caption className="sr-only">Technical indicator coverage for the full Nifty 500 on {dateLabel(report.session)}</caption>
          <thead><tr><th scope="col">Indicator</th><th scope="col">Available</th><th scope="col">Pending tickers</th></tr></thead>
          <tbody>{report.indicators.map(indicator => <tr key={indicator.key}>
            <th scope="row">{indicator.label}</th>
            <td>{indicator.available} / {report.universe}</td>
            <td>{indicator.pending_tickers.length ? <details>
              <summary aria-label={indicator.label + ": " + indicator.pending_tickers.length + " pending tickers"}>
                {indicator.pending_tickers.length} pending
              </summary>
              <ul>{indicator.pending_tickers.map(ticker => <li key={ticker}>
                <Link href={"/stocks/" + encodeURIComponent(ticker)}>{ticker}</Link>
                {indicator.pending_reasons[ticker] && <span> · {indicator.pending_reasons[ticker]}</span>}
              </li>)}</ul>
            </details> : "None"}</td>
          </tr>)}</tbody>
        </table>
      </>}
    </div>
  </details>;
}
