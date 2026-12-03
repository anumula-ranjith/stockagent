import { PageTitle } from "@/components/presentation";
import { Strategies } from "./strategies";

export const metadata = {title:"Strategies"};
export default function StrategiesPage() {
  return <div className="shell workspace">
    <PageTitle section="Equity research" title="Strategies">Find fresh EMA and MACD crossovers, combine their signals, and follow companies in your portfolio.</PageTitle>
    <Strategies/>
  </div>;
}
