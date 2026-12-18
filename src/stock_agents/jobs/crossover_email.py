"""Send the combined daily crossover email and record individual SMTP outcomes."""
import argparse
import smtplib
from datetime import date
from email.message import EmailMessage
from pathlib import Path

from sqlalchemy import text

from stock_agents.common.mail import MailDeliveryError, deliver_message
from stock_agents.jobs.queue import sync_engine

QUANT = "quant@goldenhillsindia.com"
QUANT_START = date(2026, 12, 18)
RECIPIENTS = ("ranjith.a@goldenhillsindia.com", QUANT)


def archive_report(engine, day, subject, plain, html):
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO public.crossover_email_report VALUES (:day,:subject,:plain,:html)
            ON CONFLICT (trade_date) DO NOTHING
        """), dict(day=day, subject=subject, plain=plain, html=html))


def dispatch(engine, day, recipient, *, retry_only=False):
    if recipient not in RECIPIENTS or (recipient == QUANT and day < QUANT_START):
        return "ineligible"
    params = {"day": day, "recipient": recipient}
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:recipient))"), params)
        if conn.execute(text("SELECT paused FROM public.crossover_email_preference WHERE recipient=:recipient"), params).scalar():
            return "paused"
        if retry_only:
            status = conn.execute(text("""
                SELECT status FROM public.crossover_email_delivery
                WHERE trade_date=:day AND recipient=:recipient
            """), params).scalar()
            if status != "failed":
                return "ineligible"
        report = conn.execute(text("""
            SELECT subject, plain, html FROM public.crossover_email_report WHERE trade_date=:day
        """), params).mappings().first()
        if report is None:
            return "unavailable"
        message = EmailMessage()
        message["To"] = recipient
        message["Subject"] = report["subject"]
        message.set_content(report["plain"])
        message.add_alternative(report["html"], subtype="html")
        claimed = conn.execute(text("""
            INSERT INTO public.crossover_email_delivery AS delivery
                (trade_date, recipient, status, attempted_at)
            VALUES (:day, :recipient, 'sending', now())
            ON CONFLICT (trade_date, recipient) DO UPDATE
            SET status='sending', attempted_at=now(), detail=NULL
            WHERE delivery.status='failed'
            RETURNING recipient
        """), params).scalar()
    if not claimed:
        with engine.connect() as conn:
            return conn.execute(text("""
                SELECT status FROM public.crossover_email_delivery
                WHERE trade_date=:day AND recipient=:recipient
            """), params).scalar_one()
    status, detail = "sent", None
    try:
        deliver_message(message)
    except MailDeliveryError as exc:
        cause = exc.__cause__
        if isinstance(cause, smtplib.SMTPRecipientsRefused):
            status, detail = "failed", "Mail server rejected the recipient."
        elif isinstance(cause, smtplib.SMTPResponseException):
            status, detail = "failed", f"Mail server returned SMTP {cause.smtp_code}."
        elif isinstance(cause, (ConnectionRefusedError, ValueError)) or cause is None:
            status, detail = "failed", "Check the sender configuration and SMTP connection."
        else:
            status, detail = "unknown", "SMTP acceptance could not be confirmed. Verify delivery before retrying."
    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE public.crossover_email_delivery SET status=:status, detail=:detail,
                sent_at=CASE WHEN :status='sent' THEN now() END
            WHERE trade_date=:day AND recipient=:recipient AND status='sending'
        """), dict(params, status=status, detail=detail))
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", required=True, type=date.fromisoformat)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--text-file", required=True, type=Path)
    parser.add_argument("--html-file", required=True, type=Path)
    args = parser.parse_args()
    plain = args.text_file.read_text(encoding="utf-8-sig")
    html = args.html_file.read_text(encoding="utf-8-sig")
    if not plain.strip() or not html.strip():
        parser.error("Both report bodies are required.")
    ok = True
    engine = sync_engine()
    archive_report(engine, args.session, args.subject, plain, html)
    for recipient in RECIPIENTS:
        status = dispatch(engine, args.session, recipient)
        print(recipient, status)
        ok = ok and status in {"sent", "paused"}
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
