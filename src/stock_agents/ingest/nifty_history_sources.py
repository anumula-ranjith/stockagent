from __future__ import annotations

import csv
import io
import json
import math
import os
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from stock_agents.sources.nse import EQUITY_SERIES, NSE_ARCHIVE


def atomic_bytes(path: Path, payload: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(payload)
            f.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def csv_report(path, columns, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    atomic_bytes(path, stream.getvalue().encode("utf-8"))


def positive(x):
    return isinstance(x, (int, float)) and math.isfinite(x) and x > 0


def valid_bar(o, h, low, c, v):
    return (
        all(positive(x) for x in (o, h, low, c, v))
        and int(v) == v
        and low <= min(o, c) <= max(o, c) <= h
    )


def archive_url(day):
    if day >= date(2024, 7, 8):
        return NSE_ARCHIVE + f"/content/cm/BhavCopy_NSE_CM_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"
    month = day.strftime("%b").upper()
    return (
        NSE_ARCHIVE
        + f"/content/historical/EQUITIES/{day.year}/{month}/cm{day.day:02}{month}{day.year}bhav.csv.zip"
    )


class ExchangeBars(dict):
    """Verified traded records plus identities explicitly present in the exchange file."""

    def __init__(self):
        super().__init__()
        self.reported = set()
        self.no_trade = set()


def exchange_bars(payload, day):
    """Group by exact ISIN, including renamed trading symbols. Reject ambiguous share classes."""
    by_isin = ExchangeBars()
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        files = [name for name in archive.namelist() if name.lower().endswith(".csv")]
        if len(files) != 1:
            raise ValueError("Expected one NSE CSV")
        with archive.open(files[0]) as stream:
            reader = csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8-sig"))
            fields = (
                "TckrSymb SctySrs ISIN OpnPric HghPric LwPric ClsPric TtlTradgVol LastPric TradDt"
                if day >= date(2024, 7, 8)
                else "SYMBOL SERIES ISIN OPEN HIGH LOW CLOSE TOTTRDQTY LAST TIMESTAMP"
            ).split()
            if not set(fields) <= set(reader.fieldnames or []):
                raise ValueError("Unexpected NSE file columns")
            stamp = str(day) if day >= date(2024, 7, 8) else day.strftime("%d-%b-%Y").upper()
            for row in reader:
                symbol, series, isin, *val, dated = [row[key].strip() for key in fields]
                if dated.upper() != stamp:
                    raise ValueError("Incorrect NSE file date")
                if series not in EQUITY_SERIES or len(isin) != 12:
                    continue
                by_isin.reported.add(isin)
                try:
                    o, h, low, close = map(float, val[:4])
                    vol = int(val[4])
                    last = float(val[5]) if val[5] else None
                except (ValueError, OverflowError):
                    continue
                if vol == 0:
                    by_isin.no_trade.add(isin)
                if valid_bar(o, h, low, close, vol):
                    by_isin.setdefault(isin, []).append(
                        (o, h, low, close, vol, last, symbol, series)
                    )
    if not by_isin:
        raise ValueError("No traded NSE equity records")
    return by_isin


def archive_for(nse, cache, day, required_isins=()):
    def validate(payload):
        bars = exchange_bars(payload, day)
        # A structurally valid but truncated CSV must not replace the last verified report.
        if (
            required_isins
            and len(bars.reported.intersection(required_isins)) < len(required_isins) * 0.90
        ):
            raise ValueError(
                "NSE final archive contains fewer than 90% of expected constituent ISINs"
            )
        return bars

    path = cache / "bhavcopy" / f"{day}.zip"
    cached = None
    if path.is_file():
        try:
            cached = validate(path.read_bytes())
            if not required_isins or set(required_isins) <= cached.reported:
                return cached
        except (ValueError, KeyError, zipfile.BadZipFile, UnicodeError):
            pass  # Re-fetch a corrupt cache entry and replace only after validating.
    try:
        payload = nse._get(archive_url(day)).content
        bars = validate(payload)
    except Exception:
        if cached is None:
            raise
        return cached  # Still report its missing identities and retry on the next run.
    if cached is not None and not cached.reported.intersection(required_isins) <= bars.reported:
        return cached
    atomic_bytes(path, payload)
    return bars


def directory_dates(payload):
    rows = csv.DictReader(io.StringIO(payload.decode("utf-8-sig")))
    required = {"SYMBOL", "ISIN NUMBER", "DATE OF LISTING"}
    if not required <= {x.strip() for x in rows.fieldnames or []}:
        raise ValueError("Unexpected NSE equity directory")
    dates = {}
    for item in rows:
        row = {k.strip(): v.strip() for k, v in item.items() if k and v}
        try:
            dates[row["ISIN NUMBER"]] = datetime.strptime(row["DATE OF LISTING"], "%d-%b-%Y").date()
        except (KeyError, ValueError):
            continue
    if not dates:
        raise ValueError("Empty NSE listing directory")
    return dates


def listing_dates(nse, cache, day, errors):
    path = cache / "EQUITY_L.csv"
    if path.is_file() and datetime.fromtimestamp(path.stat().st_mtime).date() >= day:
        return directory_dates(path.read_bytes())
    try:
        payload = nse._get(NSE_ARCHIVE + "/content/equities/EQUITY_L.csv").content
        dates = directory_dates(payload)
        atomic_bytes(path, payload)
        return dates
    except Exception as exc:
        errors.append(f"NSE equity directory: {type(exc).__name__}")
        if path.is_file():
            return directory_dates(path.read_bytes())
        return {}


def benchmark_sessions(eod, cache, start, day, errors):
    """Re-use completed benchmark sessions, requesting only the missing tail plus overlap."""
    path = cache / "nsei-sessions.json"
    saved = set()
    earliest = None
    if path.is_file():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            earliest = date.fromisoformat(state["from"])
            saved = {date.fromisoformat(x) for x in state["sessions"]}
        except (ValueError, KeyError, TypeError):
            pass
    if not saved or earliest is None or start < earliest or max(saved) < day:
        fetch_from = (
            max(start, max(saved) - timedelta(days=7))
            if saved and earliest and start >= earliest
            else start
        )
        try:
            rows = eod().eod("NSEI.INDX", fetch_from, day)
            days = {date.fromisoformat(r["date"]) for r in rows if positive(r["close"])}
            if not days or min(days) < fetch_from or max(days) > day:
                raise ValueError("Missing or incorrectly dated NSEI benchmark")
            saved |= days
            earliest = min(fetch_from, earliest or fetch_from)
            atomic_bytes(
                path,
                json.dumps({"from": str(earliest), "sessions": sorted(map(str, saved))}).encode(),
            )
        except Exception as exc:
            errors.append(f"EODHD NSEI trading sessions: {type(exc).__name__}")
    return {d for d in saved if start <= d <= day}


def verified_factor(nse, vendor):
    """Require the same share/volume basis. NSE final close and last trade can differ."""
    if not vendor or not all(
        k in vendor for k in ("open", "high", "low", "close", "volume", "adjusted_close")
    ):
        return None
    o, h, low, close, volume = [vendor[k] for k in ("open", "high", "low", "close", "volume")]
    if not valid_bar(o, h, low, close, volume) or not positive(vendor["adjusted_close"]):
        return None
    if volume != nse[4] or any(
        abs(a - b) > 0.011 for a, b in zip((o, h, low), nse[:3], strict=True)
    ):
        return None
    if not any(positive(raw) and abs(raw - close) <= 0.011 for raw in (nse[3], nse[5])):
        return None
    return vendor["adjusted_close"] / close


def predecessor_isin(successor, before, after):
    """Verify a same-class ISIN transition on the two sides of a confirmed split."""
    new_bars = after.get(successor, ())
    if not successor.startswith("INE") or len(new_bars) != 1 or successor in before.reported:
        return None
    symbol = new_bars[0][6]
    possible = [
        isin
        for isin, bars in before.items()
        if len(bars) == 1
        and bars[0][6] == symbol
        and isin[:9] == successor[:9]
        and isin not in after.reported
    ]
    return possible[0] if len(possible) == 1 else None


def bracketed_factor(day, close, bases, events):
    """Interpolate only within two agreeing, independent, action-free traded anchors."""
    before = max((d for d in bases if d < day), default=None)
    after = min((d for d in bases if d > day), default=None)
    if not before or not after or any(before < action <= after for action in events):
        return None
    a, b = bases[before], bases[after]
    if abs((a - b) * close) > 0.01 or abs(a / b - 1) > 0.00015:
        return None
    return (a + b) / 2
