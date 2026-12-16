import type { PortfolioDetail } from "./personal-types";
import type { Price } from "./use-market-prices";

export function markPortfolio(report: PortfolioDetail, quotes: Record<string, Price>): PortfolioDetail {
  const holdings = report.holdings.map(row => {
    const quote = quotes[row.ticker];
    if (!quote || !quote.trade_date || !Number.isFinite(quote.price) || quote.price <= 0 ||
        quote.trade_date < (row.price_date ?? row.buy_date) || quote.trade_date < row.buy_date) return row;

    const value = quote.price * row.quantity;
    // Same-session purchases use their own cost. Older shares use the previous close.
    let basis = row.live_day_basis;
    if (quote.trade_date !== row.live_date) {
      if (quote.trade_date !== row.price_date) return row;
      basis = row.day_pnl == null || row.market_value == null ? null : row.market_value - row.day_pnl;
    }
    const dayPnl = basis == null ? null : value - basis;
    return {
      ...row, close: quote.price, price_date: quote.trade_date, market_value: value,
      quoteTime: quote.time ?? quote.trade_date, quoteSource: quote.source ?? "snapshot" as const,
      unrealized_pnl: value - row.cost_basis, day_pnl: dayPnl,
      day_return_pct: basis && dayPnl != null ? 100 * dayPnl / basis : null,
    };
  });
  const marketValue = holdings.reduce((sum, row) => sum + (row.market_value ?? 0), 0);
  const equity = report.cash + marketValue;
  return {
    ...report, market_value: marketValue, total_equity: equity,
    holdings: holdings.map(row=>({
      ...row,
      weight_pct: row.market_value != null && marketValue > 0 ? 100 * row.market_value / marketValue : null,
    })),
    total_pnl: equity - report.net_contributions,
    unrealized_pnl: holdings.reduce((sum, row) => sum + (row.unrealized_pnl ?? 0), 0),
    unpriced_count: holdings.filter(row => row.close == null).length,
  };
}
