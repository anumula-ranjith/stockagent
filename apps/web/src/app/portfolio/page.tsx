import { Suspense } from "react";
import Link from "next/link";
import { PageTitle, State } from "@/components/presentation";
import { PortfolioWorkspace } from "./portfolio-workspace";

export const metadata = {title:"My portfolios"};
export default function PortfolioPage() {
  return <div className="shell workspace"><PageTitle section="Personal workspace" title="My portfolios">
    Track NSE trades, cash and FIFO profit and loss with Angel One prices.
  </PageTitle><Link className="text-link" href="/dashboard?tab=daily">Daily paper portfolio ↗</Link><Suspense fallback={<State>Loading portfolio…</State>}><PortfolioWorkspace/></Suspense></div>;
}
