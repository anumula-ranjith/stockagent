import "../../stocks/[ticker]/dossier.css";
import {notFound, redirect} from "next/navigation";
import {Screener} from "../../screener/screener";
import {PageTitle} from "@/components/presentation";
import {UsWorkspace} from "../workspace";

export default async function UsPage({params}:{params:Promise<{route?:string[]}>}) {
  if (process.env.NEXT_PUBLIC_HIDE_US_STOCKS === "true") redirect("/dashboard");
  const {route=[]}=await params;
  const [page="dashboard",ticker]=route;
  if (!["dashboard","stocks","screener","watchlist","news"].includes(page) ||
      route.length>2 || (ticker && (page!=="stocks" || !/^[A-Z0-9.-]{1,15}$/.test(ticker)))) notFound();
  if (page === "screener") return <div className="shell workspace">
    <PageTitle section="US equity research" title="S&P 500 screener">Screen S&P 500 stocks by industry, market capitalization, options eligibility, 52-week range and Heikin Ashi candle changes.</PageTitle>
    <Screener us/>
  </div>;
  return <UsWorkspace page={page} ticker={ticker}/>;
}
