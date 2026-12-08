"use client";
import {useState} from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

import issuerDescriptions from "./issuer-descriptions.json";

type Description = {description: string; source: string; source_url?: string};
const issuerProfiles: Record<string, Description> = issuerDescriptions;

export function CompanyDescription({ticker, market, compact=false}: {ticker: string; market: "india" | "us"; compact?: boolean}) {
  const [expanded,setExpanded]=useState(false);
  const issuer = market === "india" ? issuerProfiles[ticker] : undefined;
  const query = useQuery({

    queryKey: ["company-description", market, ticker],
    queryFn: ({signal}) => api<Description | string | null>(`/company-description/${market}/${encodeURIComponent(ticker)}?include_source=true`, {signal}),
    staleTime: 24 * 60 * 60 * 1000,
  });
  const profile = (typeof query.data === "string" ? {description: query.data, source: "EODHD", source_url: ""} : query.data) ?? issuer;
  return <section aria-label="Company description" style={{maxWidth: "80ch", paddingBlock: "1rem"}}>
    {!compact && <h3 className="section-title">About the company</h3>}
    <p className={compact && !expanded ? "companyExcerpt":undefined}>{profile?.description || (query.isError ? "Could not load the company description. Refresh to retry." : query.isPending ? "Loading company description…" : "Company description unavailable.")}</p>
    {compact && (profile?.description?.length ?? 0)>360 && <button className="text-link" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>{expanded?"Read less":"Read more"}</button>}
    {profile && <small className="subtle">Source: {profile.source_url ? <a href={profile.source_url}>{profile.source}</a> : profile.source}</small>}
  </section>;
}
