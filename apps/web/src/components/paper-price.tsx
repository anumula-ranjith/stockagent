"use client";

import { useQuery } from "@tanstack/react-query";
import { api, type NSEListing } from "@/lib/api";
import { inr } from "@/lib/personal-types";

export function PaperPrice({ticker, onSelect}: {ticker:string; onSelect:(value:string)=>void}) {
  const {data} = useQuery({queryKey:["nse-directory"], refetchInterval:300000,
    queryFn:({signal})=>api<NSEListing[]>("/universe?all_nse=true",{signal})});
  const row = data?.find(r=>r.ticker===ticker.trim().toUpperCase());
  if (!row) return null;
  const price = row.live_price;
  if (!price) return <small className="subtle">No live trade today. Enter a paper price manually.</small>;
  return <button className="text-link" type="button" onClick={()=>onSelect(String(price))}>
    Use {inr.format(price)} · Angel One · {row.live_time?.slice(11,19)} IST
  </button>;
}
