"use client";
import { FundamentalMetrics } from "@/components/fundamental-metrics";
import { CompanyDescription } from "@/components/company-description";

import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { SignInNotice, State } from "@/components/presentation";
import { useSession } from "@/components/providers";
import { api, ApiError } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { dateLabel, rupees } from "@/lib/utils";
import styles from "./stock-profile.module.css";

type Profile = components["schemas"]["Profile"];
type Metric = Profile["fundamentals"][number];

const names: Record<string, string> = {
  corporate_actions: "Corporate actions", angel_one: "Angel One", eodhd: "EODHD", nse_indices: "NSE Indices", nse: "NSE", nse_bhavcopy: "NSE Bhavcopy",
  nse_fo: "NSE F&O", seed_csv: "Local security directory",
};
const decimal = new Intl.NumberFormat("en-IN", {maximumFractionDigits: 2});

const money = (n: number | null) => n == null ? "—" : rupees.format(n);
const from = (source: string, date: string) => `${names[source] ?? source} · ${dateLabel(date)}`;
export function metricValue(m: Metric) {
  if (m.unit === "INR") return `₹${decimal.format(m.value / 10_000_000)} cr`;
  if (m.unit === "INR/share") return rupees.format(m.value);
  if (m.unit === "fraction") return `${decimal.format(100 * m.value)}%`;
  if (m.unit === "multiple") return `${decimal.format(m.value)}×`;
  return decimal.format(m.value);
}
function Detail({label, children, note}: {label: string; children: ReactNode; note?: string}) {
  return <div className={styles.item}><dt>{label}</dt><dd>{children}{note && <small>{note}</small>}</dd></div>;
}
function metricGroup(key:string) {
  if (key.includes("growth")) return "Growth";
  if (key.includes("margin") || ["eps_ttm","roe_ttm","roa_ttm"].includes(key)) return "Profitability";
  if (key.includes("dividend")) return "Income";
  return "Valuation";
}
export function fundamentalSources(profile:Profile) {
  const observations=new Map<string,string[]>();
  for (const m of [...profile.fundamentals,...profile.analyst]) {
    const dates=observations.get(m.source)??[];
    dates.push(m.asof);
    observations.set(m.source,dates);
  }
  return Array.from(observations,([source,dates])=>{
    dates.sort();
    const first=dates[0], last=dates[dates.length-1];
    return (names[source]??source)+" · "+dateLabel(first)+(first===last?"":" – "+dateLabel(last));
  }).join(" | ");
}
function ProfileData({data: p, company}: {data: Profile; company: boolean}) {
  if (company) return <section id="about" className="reportBlock"><h2>About the company</h2><div className="card companyCard">
    <CompanyDescription ticker={p.ticker} market="india" compact/>
    <div className={styles.block}>
      <dl className={styles.grid}>
        <Detail label="Industry" note={p.classification_source && p.classification_date ? from(p.classification_source,p.classification_date) : undefined}>{p.industry ?? "Unavailable"}</Detail>
        {p.sector && p.sector !== p.industry && <Detail label="Sector">{p.sector}</Detail>}
        <Detail label="Index size segment">{p.cap_segment ? p.cap_segment[0].toUpperCase() + p.cap_segment.slice(1) + " cap" : "Unclassified"}</Detail>
        <Detail label="Directory status">{p.active ? "Active" : "Inactive"}</Detail>
      </dl>
      {!!p.memberships.length && <div className={styles.members}>
        <span>Index and F&O membership</span><ul>{p.memberships.map(m =>
          <li key={m.code} title={`Observed ${dateLabel(m.observed_on)}`}>{m.name}</li>)}</ul>
      </div>}
    </div>
  </div></section>;
  return <section className="reportBlock" id="fundamentals"><h2>Fundamentals and estimates</h2>
    <div className="estimateGrid">{p.analyst.map(m=><article className="card" key={m.key}>
      <small>{m.label}</small><strong>{metricValue(m)}</strong></article>)}</div>
    {!p.analyst.length && <p>No shareable analyst estimates are available.</p>}
    <div className="reportPair"><div className="card reports"><h3>Reported earnings</h3>
      {!p.earnings.length ? <p className={styles.empty}>No earnings reports are available.</p> :
        <div className="table-scroll"><table><caption className={styles.caption}>The earnings feed omits the EPS reporting currency.</caption><thead><tr><th>Period end</th><th>Reported EPS</th><th>Consensus EPS</th><th>Surprise</th><th>Reported</th></tr></thead>
          <tbody>{p.earnings.map(e => <tr key={e.fiscal_period}><td>{e.fiscal_period}</td><td>{e.reported == null ? "—" : decimal.format(e.reported)}</td><td>{e.estimate == null ? "—" : decimal.format(e.estimate)}</td>
            <td>{e.surprise_pct == null ? "—" : decimal.format(e.surprise_pct) + "%"}</td><td>{dateLabel(e.report_date)}</td></tr>)}</tbody></table></div>}
    </div>
    <div className="card reports"><h3>Dividend history</h3><div className="divBars">{p.actions.filter(a=>a.kind.toLowerCase().includes("dividend") && a.value!=null).slice(0,5).reverse().map((a,i,items)=><div key={a.ex_date+i}><b>{money(a.value)}</b><i style={{height:Math.max(2,85*(a.value??0)/Math.max(1,...items.map(d=>d.value??0)))}}/><small>{a.ex_date.slice(0,4)}</small></div>)}</div><details><summary>All corporate actions</summary>
      {!p.actions.length ? <p className={styles.empty}>No corporate actions are available.</p> :
        <div className="table-scroll"><table><thead><tr><th>Ex-date</th><th>Action</th><th>Amount or ratio</th></tr></thead>
          <tbody>{p.actions.map(a => <tr key={a.ex_date+a.kind}><td>{dateLabel(a.ex_date)}</td><td className={styles.capitalize}>{a.kind}</td>
            <td>{a.value == null ? "—" : a.unit.startsWith("INR/") ? money(a.value) + "/" + a.unit.slice(4) : `${decimal.format(a.value)} ${a.unit}`}</td>
            </tr>)}</tbody></table></div>}
    </details></div></div>
    {p.fundamentals.length>0 && <FundamentalMetrics metrics={p.fundamentals.map(m=>({label:m.label,value:metricValue(m),group:metricGroup(m.key)}))}/>}
  </section>;
}

export function StockProfile({ticker,company=false}: {ticker: string;company?:boolean}) {
  const session = useSession();
  const encoded = encodeURIComponent(ticker);
  const query = useQuery({queryKey: ["stock-profile",ticker,session.data?.id], enabled: !!session.data,
    queryFn: ({signal}) => api<Profile>(`/stock-profile/${encoded}`,{signal})});
  if (session.isPending) return <State>Checking your session…</State>;
  if (session.isError) return <State error>{session.error.message}</State>;
  if (!session.data || query.error instanceof ApiError && query.error.status === 401)
    return <SignInNotice next={`/stocks/${encoded}`}>Sign in to view the company profile.</SignInNotice>;
  if (query.isError) return query.error instanceof ApiError && query.error.status === 404
    ? <State>No company profile is available for {ticker}.</State> : <State error>{query.error.message}</State>;
  if (!query.data) return <State>Loading company profile…</State>;
  return <ProfileData data={query.data} company={company}/>;
}
