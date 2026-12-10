"""Render the Quantora trading-day crossover digest in HTML and plain text."""
from datetime import date, datetime
from html import escape
from zoneinfo import ZoneInfo


def render_report(session: date, captured_at: datetime, members: int, buy_rows, sell_rows, rule_note: str):
    """Return subject, plain text and HTML from the two verified strategy scan row lists."""
    if captured_at.tzinfo is None:
        raise ValueError("Capture time must include a timezone.")
    local = captured_at.astimezone(ZoneInfo("Asia/Kolkata"))
    if local.date() != session:
        raise ValueError("Capture and report sessions must match.")
    day = session.strftime("%d %b %Y").lstrip("0")
    clock = local.strftime("%I:%M").lstrip("0") + (" a.m." if local.hour < 12 else " p.m.")
    title = f"Quantora | Nifty 500 crossover signals | {day}"
    summary = (f"The Nifty 500 scan found {len(buy_rows)} buy and {len(sell_rows)} sell signals across "
               f"{members} stocks using provisional Angel One prices captured at {clock} IST.")
    headings = ("Signal", "Stock", "EMA crossover", "MACD crossover")
    plain = [title, summary, "", " | ".join(headings)]
    body = []
    for side, rows, ink, background in (("Buy", buy_rows, "#00664c", "#e2f4ed"),
                                        ("Sell", sell_rows, "#ac1644", "#fce9ef")):
        values = []
        for row in rows:
            dates = []
            for key in ("ema_crossover_date", "macd_crossover_date"):
                value = row[key]
                dates.append(date.fromisoformat(str(value)).strftime("%d %b").lstrip("0") if value else "—")
            values.append((row["ticker"], *dates))
        for ticker, ema, macd in values or [("No matches", "—", "—")]:
            plain.append(" | ".join((side, ticker, ema, macd)))
            cells = (f'<b style="background:{background};color:{ink};padding:3px 8px">{side}</b>',
                     f"<b>{escape(ticker)}</b>", ema, macd)
            body.append("<tr>" + "".join(
                f'<td style="border-bottom:1px solid #d8e1eb;padding:12px 9px">{cell}</td>'
                for cell in cells) + "</tr>")
    note = (rule_note.strip() + " Dates are NSE trading dates.").strip()
    headers = "".join(f'<th align="left" style="background:#edf2f6;padding:12px 9px">{h}</th>' for h in headings)
    html = (f'<html><body style="margin:0;background:#fff"><div style="max-width:620px;margin:0 auto;'
            f'padding:20px 12px;font:15px/1.5 Arial,sans-serif;color:#132a44">'
            f'<div style="color:#4b6179">QUANTORA &nbsp;|&nbsp; {day.upper()}</div>'
            f'<h2 style="font-size:22px;margin:18px 0">Nifty 500 crossover signals</h2><p>{summary}</p>'
            f'<table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;font-size:14px">'
            f'<thead><tr>{headers}</tr></thead><tbody>{"".join(body)}</tbody></table>'
            f'<p style="font-size:13px;color:#465f79">{escape(note)}</p></div></body></html>')
    return title, "\n".join([*plain, "", note]), html
