import { Suspense } from "react";
import { PageTitle, State } from "@/components/presentation";
import { StockTable } from "./stock-table";

export const metadata = { title: "Stocks" };

export default function StocksPage() {
  return <div className="shell workspace">
    <PageTitle section="India" title="NSE stocks">Search main-board and SME companies. Open a stock to see its daily chart and 25 technical indicators.</PageTitle>
    <Suspense fallback={<State>Loading stocks…</State>}><StockTable/></Suspense>
  </div>;
}
