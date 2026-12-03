import { PriceRefresh } from "./price-refresh";

export const metadata = { title: "Indian stock price refresh" };

export default function OperationsPage() {
  return <div className="shell workspace">
    <h1>Indian stock price refresh</h1>
    <p className="subtle">Today&apos;s Angel One quotes for the Nifty 500 and NSE F&amp;O universe. Times are in IST.</p>
    <PriceRefresh/>
  </div>;
}
