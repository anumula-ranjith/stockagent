import { StrategyBuilder } from "./strategy-builder";

export const metadata = { title: "Strategy Builder" };

export default async function StrategyBuilderPage({searchParams}:{searchParams:Promise<{strategy?:string}>}) {
  const {strategy} = await searchParams;
  return <div className="shell workspace"><StrategyBuilder initialId={strategy??""}/></div>;
}
