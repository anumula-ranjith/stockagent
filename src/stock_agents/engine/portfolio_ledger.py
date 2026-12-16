"""Deterministic FIFO accounting for user-entered INR equity transactions."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

ZERO = Decimal("0")
EPS = Decimal("0.000001")


class LedgerError(ValueError):
    pass


@dataclass
class Lot:
    quantity: Decimal
    unit_cost: Decimal
    bought: date


def daily_basis(lots: list[Lot], session: date | None, previous_close: float | None) -> float | None:
    if not session:
        return None
    total = 0.0
    for lot in lots:
        if lot.bought > session:
            return None
        price = float(lot.unit_cost) if lot.bought == session else previous_close
        if price is None:
            return None
        total += float(lot.quantity) * price
    return total


def calculate(entries: list[dict]) -> dict:
    cash = ZERO
    contributions = ZERO
    realized = ZERO
    lots: dict[str, list[Lot]] = defaultdict(list)
    for entry in sorted(entries, key=lambda row: (row["trade_date"], row["created_at"], str(row["id"]))):
        kind = entry["kind"]
        ticker = entry.get("ticker")
        quantity = Decimal(entry.get("quantity") or 0)
        price = Decimal(entry.get("price") or 0)
        fees = Decimal(entry.get("fees") or 0)
        amount = Decimal(entry.get("amount") or 0)
        if kind == "deposit":
            cash += amount
            contributions += amount
        elif kind == "withdrawal":
            cash -= amount
            contributions -= amount
        elif kind == "buy":
            cash -= quantity * price + fees
            lots[ticker].append(Lot(quantity, (quantity * price + fees) / quantity, entry["trade_date"]))
        elif kind == "sell":
            remaining = quantity
            basis = ZERO
            for lot in lots[ticker]:
                take = min(lot.quantity, remaining)
                lot.quantity -= take
                remaining -= take
                basis += take * lot.unit_cost
                if remaining <= EPS:
                    break
            if remaining > EPS:
                raise LedgerError(f"Insufficient {ticker} shares on {entry['trade_date']}.")
            lots[ticker] = [lot for lot in lots[ticker] if lot.quantity > EPS]
            proceeds = quantity * price - fees
            cash += proceeds
            realized += proceeds - basis
        else:
            raise LedgerError("Unsupported transaction type.")
        if cash < -EPS:
            raise LedgerError(f"Insufficient cash on {entry['trade_date']}.")
    holdings = {}
    for ticker, ticker_lots in lots.items():
        quantity = sum((lot.quantity for lot in ticker_lots), ZERO)
        if quantity > EPS:
            holdings[ticker] = {
                "quantity": quantity,
                "cost_basis": sum((lot.quantity * lot.unit_cost for lot in ticker_lots), ZERO),
                "lots": ticker_lots,
            }
    return {"cash": cash, "net_contributions": contributions, "realized_pnl": realized, "holdings": holdings}
