"""Two local minute-bar mappings, deterministic complete-hour feature windows."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from math import isfinite
from pathlib import Path
from time import perf_counter

import numpy as np
from reflex.core.models.features import EventWindowFeatures

START = datetime(2020, 10, 1, tzinfo=UTC)
SELECT = datetime(2020, 12, 1, tzinfo=UTC)
CALIBRATE = datetime(2020, 12, 16, tzinfo=UTC)
TEST = datetime(2021, 1, 18, tzinfo=UTC)
END = datetime(2021, 2, 1, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
EUR_HEADER = b"Date;Time;High;Low;Open;Close;Volume"
BTC_HEADER = b"unix,date,symbol,open,high,low,close,Volume BTC,Volume USDT,tradecount"
EUR = "EUR/USD (source clock)"
BTC = "BTC/USDT (UTC)"
FEATURES = ("observed_rv_bps", "context_rv_bps", "context_move_bps", "context_area_bps")
FEATURE_METADATA = (
    {"name": FEATURES[0], "label": "Price variability in second half-hour", "unit": "bp",
     "description": "Square root of sum of squared 29 close-to-close one-minute log returns wholly inside the second half-hour; not annualized.",
     "source_recipe": "1e4 * sqrt(sum(diff(log(closes of minutes 31–60))**2))"},
    {"name": FEATURES[1], "label": "Price variability in first half-hour", "unit": "bp",
     "description": "Same realized variability measure during the earlier, disjoint half-hour.",
     "source_recipe": "1e4 * sqrt(sum(diff(log(closes of minutes 1–30))**2))"},
    {"name": FEATURES[2], "label": "First half-hour net price move", "unit": "bp",
     "description": "Signed cumulative log price change from the first close to the 30th close.",
     "source_recipe": "1e4 * log(close of minute 30 / close of minute 1)"},
    {"name": FEATURES[3], "label": "First half-hour path shape", "unit": "bp",
     "description": "Signed time-price antisymmetric level-two signature area, measured in normalized time times log-price basis points.",
     "source_recipe": "piecewise linear path (j/29, 1e4*log(close_j/first_close)); area = (S_time,price - S_price,time)/2; use first half only"},
)


@dataclass(frozen=True)
class MinuteBar:
    time: datetime
    close: float
    evidence: str


def block(at: datetime) -> str:
    if START <= at < SELECT:
        return "fit"
    if SELECT <= at < CALIBRATE:
        return "selection"
    if CALIBRATE <= at < TEST:
        return "calibration"
    if TEST <= at < END:
        return "heldback"
    raise ValueError("hour outside the declared study interval")


def _parse_eur(line: bytes):
    d, t, high, low, op, cl, _ = line.strip().split(b";")
    # The source gives no timezone or bar timestamp definition. Attach UTC
    # only as an order-preserving source-clock label, not a claim of UTC time.
    at = datetime.strptime((d+b" "+t).decode(), "%d/%m/%Y %H:%M:%S").replace(tzinfo=UTC)
    return at, float(op), float(high), float(low), float(cl)


def _parse_btc(line: bytes):
    unix, label, symbol, op, high, low, cl, *_ = line.strip().split(b",")
    if symbol != b"BTC/USDT":
        raise ValueError("unexpected crypto symbol")
    at = datetime.fromtimestamp(int(unix)/1000, UTC)
    if at != datetime.strptime(label.decode(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC):
        raise ValueError("BTC unix and date fields disagree")
    return at, float(op), float(high), float(low), float(cl)


def read_bars(path: Path, series: str) -> tuple[list[MinuteBar], dict]:
    """One bounded-memory source scan; full bytes hashed, only chosen dates decoded."""
    started = perf_counter()
    digest = sha256()
    valid, malformed, duplicates = {}, 0, 0
    total = selected = 0
    direction_errors = 0
    declared_ohlc_violations = alternative_ohlc_valid = 0
    first_label = last_label = None
    previous_selected = None
    invalid_labels: set[datetime] = set()
    seen_labels: set[datetime] = set()
    with path.open("rb") as stream:
        first = stream.readline(); digest.update(first)
        if series == EUR:
            if first.strip() != EUR_HEADER:
                raise ValueError("unexpected EUR minute-bar header")
        elif series == BTC:
            if first.strip() != b"https://www.CryptoDataDownload.com":
                raise ValueError("unexpected BTC file provenance header")
            header = stream.readline(); digest.update(header)
            if header.strip() != BTC_HEADER:
                raise ValueError("unexpected BTC minute-bar header")
        else:
            raise ValueError("unsupported market series")
        # Predeclared calendar interval; compare sortable day keys before
        # parsing numbers so the large EUR file never becomes a large frame.
        start_day = START.strftime("%Y%m%d").encode()
        end_day = END.strftime("%Y%m%d").encode()
        for line in stream:
            digest.update(line); total += 1
            if series == EUR:
                day = line[6:10]+line[3:5]+line[:2]
                label = line[:19].decode(errors="replace")
            else:
                _, _, remainder = line.partition(b",")
                day = remainder[:10].replace(b"-", b"")
                label = remainder[:19].decode(errors="replace")
            if first_label is None:
                first_label = label
            last_label = label
            if not start_day <= day < end_day:
                continue
            selected += 1
            try:
                at, op, hi, lo, cl = (_parse_eur(line) if series == EUR else _parse_btc(line))
            except (ValueError, OverflowError):
                malformed += 1
                continue
            if not START <= at < END or at.second or at.microsecond:
                malformed += 1
                continue
            if previous_selected is not None and (
                    at < previous_selected if series == EUR else at > previous_selected):
                direction_errors += 1
            previous_selected = at
            if at in seen_labels:
                duplicates += 1
                invalid_labels.add(at); valid.pop(at, None)
                continue
            seen_labels.add(at)
            # Profile the declared OHLC meanings, but use only the unambiguous
            # Close column in both scanners. EUR positions 3/4/5 appear
            # inconsistent with the header; do not infer a corrected mapping.
            declared_valid = (all(isfinite(x) and x > 0 for x in (op,hi,lo,cl))
                              and hi >= max(op,cl) and lo <= min(op,cl) and hi >= lo)
            declared_ohlc_violations += int(not declared_valid)
            if series == EUR:
                alternative_ohlc_valid += int(all(isfinite(x) and x > 0 for x in (op,hi,lo,cl))
                    and lo >= max(hi,cl) and op <= min(hi,cl) and lo>=op)
            if not isfinite(cl) or cl <= 0:
                malformed += 1
                invalid_labels.add(at)
                continue
            valid[at] = cl
    if not valid:
        raise ValueError("no usable selected source rows")
    if direction_errors:
        raise ValueError("selected source rows violate declared ordering; inspect source before fitting")
    fingerprint = digest.hexdigest()
    rows = [MinuteBar(at, cl, f"minute/{fingerprint[:16]}/{series}/{at.isoformat()}")
            for at, cl in sorted(valid.items())]
    gaps = [int((b.time-a.time)/MINUTE)-1 for a, b in zip(rows, rows[1:]) if b.time-a.time > MINUTE]
    profile = {"series": series, "file": path.name, "source_sha256": fingerprint,
               "source_bytes": path.stat().st_size, "source_data_rows": total,
               "first_source_label": first_label, "last_source_label": last_label,
               "selected_raw_rows": selected, "usable_selected_rows": len(rows),
               "invalid_selected_rows": malformed, "duplicate_timestamp_rows": duplicates,
               "invalidated_timestamp_count": len(invalid_labels),
               "selected_first": rows[0].time.isoformat(), "selected_last": rows[-1].time.isoformat(),
               "declared_ohlc_order_violation_rows": declared_ohlc_violations,
               "alternative_positional_ohlc_consistent_rows": alternative_ohlc_valid if series == EUR else None,
               "mapping_policy": "Close column only; no OHLC relabel or volume interpretation",
               "source_order": "ascending" if series == EUR else "descending, normalized ascending",
               "order_errors": direction_errors, "gaps_over_one_minute": len(gaps),
               "missing_minutes_between_valid_bars": sum(gaps), "largest_gap_missing_minutes": max(gaps, default=0),
               "gap_interpretation": ("FX weekend/session closures and missing records not distinguished; never fill" if series == EUR
                                      else "Crypto calendar is continuous; gaps reflect absent records, never fill"),
               "timestamp_meaning": ("source-local labels with timezone not verified; tagged UTC for ordering only" if series == EUR
                                      else "UTC epoch matches timestamp label; score no earlier than final minute label plus one minute"),
               "seconds_source_scan": perf_counter()-started}
    return rows, profile


def half_features(bars: list[MinuteBar], *, signature: bool) -> tuple[float,float,float]:
    """Non-overlapping close-to-close returns exclude the inter-half boundary."""
    if len(bars) != 30:
        raise ValueError("half-hour requires 30 bars")
    prices = np.array([bar.close for bar in bars], dtype=float)
    x = 1e4 * np.log(prices / prices[0])
    dx = np.diff(x)
    rv = float(np.sqrt(np.dot(dx, dx)))
    area = 0.
    if signature:
        # Level-2 antisymmetric signature of time-augmented piecewise linear
        # log-price path: the half-segment products cancel in S_tx - S_xt.
        dt = 1./29
        area = .5 * float(np.dot(np.arange(29)*dt, dx) - dt*np.sum(x[:-1]))
    return rv, float(x[-1]), area


def complete_hours(rows: list[MinuteBar], series: str, *, signature: bool = True) -> tuple[list[EventWindowFeatures], dict]:
    grouped: dict[datetime,list[MinuteBar]] = {}
    for row in rows:
        start = row.time.replace(minute=0, second=0, microsecond=0)
        grouped.setdefault(start, []).append(row)
    result = []
    incomplete = 0
    for start, bars in sorted(grouped.items()):
        if (len(bars) != 60 or any(bar.time != start+i*MINUTE for i, bar in enumerate(bars))):
            incomplete += 1
            continue
        observed, _, _ = half_features(bars[30:], signature=False)
        context, movement, area = half_features(bars[:30], signature=signature)
        result.append(EventWindowFeatures(subject=series, window_start=start, window_end=start+HOUR,
            feature_values=dict(zip(FEATURES,(observed, context, movement, area),strict=True)),
            supporting_event_ids=tuple(bar.evidence for bar in bars), event_count=60, cohort=series))
    return result, {"hours_with_bars": len(grouped), "incomplete_hours_excluded": incomplete,
                    "complete_review_windows": len(result), "no_bar_hours_not_scored": int((END-START)/HOUR)-len(grouped)}
