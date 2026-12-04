"""The compliance year.

CarbonX's paper version follows the Indian convention used by the CEA CO2 Baseline Database and the Carbon Credit Trading Scheme
(CCTS): a compliance year runs April to March and is named by the year it ENDS in, so year 2026 = FY 2025-26 = 1 April 2025 to
31 March 2026. CARBONX_YEAR_START_MONTH chooses the first month (default 4); 1 gives calendar years, the behaviour of the main line.

Periods are stored as 'YYYY' (a whole year) or 'YYYY-MM' (one month):
  * 'YYYY'    is already a compliance year and is read as the year it names (CEA convention: '2026' = FY 2025-26);
  * 'YYYY-MM' belongs to the compliance year that contains that month (with April starts, 2025-04 .. 2026-03 -> 2026).

The setting is read on every call, so tests and administrators can change it without a restart; existing data needs no migration
because years are derived from periods, never stored per month.
"""
import datetime
import os

GRACE_DAYS = 30                       # companies may still surrender for a year this many days after it ends


def start_month():
    try:
        m = int(os.environ.get("CARBONX_YEAR_START_MONTH", "4"))
    except ValueError:
        m = 4
    return m if 1 <= m <= 12 else 4


def is_calendar():
    return start_month() == 1


def year_of_month(year, month):
    """The compliance year a calendar month belongs to."""
    year, month = int(year), int(month)
    return year + 1 if start_month() > 1 and month >= start_month() else year


def year_of_period(period):
    """'2026' -> 2026; '2025-04' -> 2026 (April starts); None for anything else."""
    p = str(period or "").strip()
    if is_calendar():                              # the main line's rule: the first four characters, whatever follows
        return int(p[:4]) if len(p) >= 4 and p[:4].isdigit() else None
    if len(p) >= 4 and p[:4].isdigit():
        if len(p) >= 7 and p[4] == "-" and p[5:7].isdigit() and 1 <= int(p[5:7]) <= 12:
            return year_of_month(p[:4], p[5:7])
        if len(p) == 4:
            return int(p)
    return None


def prefixes(year):
    """The 4-character period prefixes that can belong to a compliance year. Narrow a query with
    SUBSTR(period, 1, 4) IN (...) and then keep the rows for which in_year() is true: no SQL casts, so free-text periods
    can never make a query fail on PostgreSQL."""
    y = int(year)
    return (str(y),) if is_calendar() else (str(y - 1), str(y))


def in_year(period, year):
    return year_of_period(period) == int(year)


def periods(year):
    """Every exact period string that belongs to a compliance year (fiscal mode): 'YYYY' plus its twelve 'YYYY-MM' months."""
    first, _ = bounds(year)
    out, y, m = [str(int(year))], first.year, first.month
    for _ in range(12):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def sql_filter(year, col="period"):
    """(sql, params) selecting the rows of a compliance year; exact and DB-safe (no casts), so it can sit inside paginated queries.
    Calendar mode keeps the main line's prefix rule."""
    try:
        year = int(year)
    except (TypeError, ValueError):
        return "1 = 0", []                         # not a year: matches nothing (the main line matched nothing too)
    if is_calendar():
        return f"SUBSTR({col}, 1, 4) = ?", [str(year)]
    ps = periods(year)
    return f"{col} IN ({','.join('?' * len(ps))})", ps


def bounds(year):
    """First and last day of a compliance year."""
    year, m = int(year), start_month()
    if m == 1:
        return datetime.date(year, 1, 1), datetime.date(year, 12, 31)
    first = datetime.date(year - 1, m, 1)
    last = datetime.date(year, m, 1) - datetime.timedelta(days=1)
    return first, last


def end(year):
    return bounds(year)[1]


def deadline(year):
    return end(year) + datetime.timedelta(days=GRACE_DAYS)


def current(today):
    """The compliance year a date falls in."""
    return year_of_month(today.year, today.month)


def label(year):
    """2026 -> 'FY 2025-26' (or '2026' in calendar mode)."""
    y = int(year)
    if is_calendar():
        return str(y)
    if start_month() == 4:
        return f"FY {y - 1}-{y % 100:02d}"
    first, last = bounds(y)
    return f"{first:%b %Y} - {last:%b %Y}"


def describe():
    """One sentence for pages and the methodology."""
    if is_calendar():
        return f"Compliance years are calendar years; the deadline is {GRACE_DAYS} days after 31 December."
    first, last = bounds(2026)
    return (f"Compliance years run {first:%B} to {last:%B} and are named by the year they end in "
            f"(2026 = {label(2026)}); the deadline is {GRACE_DAYS} days after the year ends ({deadline(2026):%d %B}).")
