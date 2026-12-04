"""Email layout for the historical crossover rows selected in Strategies."""
from email.message import EmailMessage
from html import escape


def selected_signals_message(name, matches, recipient):
    title = " ".join(name.splitlines())
    count = len(matches)
    summary = f"{count} crossover signal{'s' if count != 1 else ''}"
    message = EmailMessage()
    message["To"] = str(recipient)
    message["Subject"] = f"{title} | {summary}"
    text = [title, summary]
    cards = []
    for day, row in matches:
        company = row.get("company_name") or row["ticker"]
        ticker = row["ticker"]
        extreme = row["signal"].startswith("extreme_")
        label = row["signal"].replace("_", " ").title()
        ema = str(row.get("ema_crossover_date") or "—")
        macd = str(row.get("macd_crossover_date") or "—")
        session = day.isoformat()
        text.extend(["", f"{company} ({ticker}) — {label}", f"Session: {session}",
                     f"EMA crossover: {ema}    MACD crossover: {macd}"])
        badge = "#d7f3e8" if extreme else "#e6effb"
        if row["signal"].endswith("sell"):
            badge = "#fae0e4" if extreme else "#f9ebe6"
        cards.append(f"""
          <tr><td style="padding:18px 0;border-top:1px solid #dee7e4">
            <div style="font-size:12px;color:#526761">Session &middot; {session}</div>
            <h2 style="margin:6px 0;font-size:19px;color:#142f29">{escape(company)}</h2>
            <p style="margin:0 0 14px;font-size:13px;color:#405751"><b>{escape(ticker)}</b> &nbsp;
              <span style="display:inline-block;padding:3px 9px;background:{badge};color:#193d35;border-radius:12px">{label}</span></p>
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
              <td width="50%" style="font-size:12px;color:#526761">EMA crossover<br><strong style="font-size:14px;color:#203e37">{escape(ema)}</strong></td>
              <td width="50%" style="font-size:12px;color:#526761">MACD crossover<br><strong style="font-size:14px;color:#203e37">{escape(macd)}</strong></td>
            </tr></table>
          </td></tr>""")
    message.set_content("\n".join(text))
    message.add_alternative(f"""<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width, initial-scale=1"></head>
      <body style="margin:0;padding:16px 8px;background:#f2f6f4;font-family:Arial,Helvetica,sans-serif">
        <table role="presentation" align="center" width="100%" cellpadding="0" cellspacing="0" style="max-width:580px;background:white;border-radius:16px">
          <tr><td style="background:#153f35;color:white;padding:22px 24px;border-radius:16px 16px 0 0">
            <div style="font-size:12px;letter-spacing:2px;font-weight:bold;color:#b9e9d4">QUANTORA</div>
            <h1 style="margin:12px 0 5px;font-size:24px;overflow-wrap:anywhere">{escape(title)}</h1>
            <div style="font-size:14px;color:#e2f4eb">{summary} selected</div>
          </td></tr>
          <tr><td style="padding:2px 24px 8px"><table role="presentation" width="100%" cellspacing="0" cellpadding="0">{''.join(cards)}</table></td></tr>
        </table>
      </body></html>""", subtype="html")
    return message
