import { PageTitle } from "@/components/presentation";
import { Strategies } from "../strategies";

export const metadata = {title:"Crossover backtest"};
export default function BacktestPage() {
  return <div className="shell workspace">
    <PageTitle section="Strategies · Nifty 500" title="Crossover backtest">
      Buy one share per signal. Exit at the stop-loss, profit target or Sell signal, whichever comes first. Ignore repeat buys while holding.
    </PageTitle>
    <Strategies backtest/>
  </div>;
}
