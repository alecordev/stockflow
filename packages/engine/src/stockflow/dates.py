"""Calendar dates for model time. The solver only knows numbers; dates are for people.

``time.origin`` is the date at time 0. Seconds to weeks have a fixed length. Months, quarters and
years follow the calendar: time 1.5 in months is half-way through the second month.
"""

from __future__ import annotations

import math
import re
from calendar import monthrange
from collections.abc import Iterable
from datetime import date, datetime, timedelta

_SECONDS = {"second": 1, "minute": 60, "hour": 3600, "day": 86_400, "week": 604_800}
_MONTHS = {"month": 1, "quarter": 3, "year": 12}
UNITS = (*_SECONDS, *_MONTHS)


def parse_date(text: str) -> datetime:
    """An ISO date or date with time. Raises :class:`ValueError`."""
    moment = datetime.fromisoformat(text.strip())
    if moment.tzinfo is not None:
        raise ValueError("give dates without a time zone")
    return moment


def write_date(moment: datetime) -> str:
    """The shortest ISO form: ``2024-03-01`` or ``2024-03-01T06:00``."""
    if moment.microsecond:
        moment = (moment + timedelta(microseconds=500_000)).replace(microsecond=0)
    if moment.time() == datetime.min.time():
        return moment.date().isoformat()
    return moment.isoformat(timespec="seconds" if moment.second else "minutes")


def as_text(value: object) -> object:
    """Dates that YAML and TOML read by themselves become text again; the rest is unchanged."""
    if isinstance(value, datetime):
        return value.isoformat()
    return value.isoformat() if isinstance(value, date) else value


def calendar_unit(unit: str) -> str | None:
    """``days`` -> ``day``; None if the unit has no place in a calendar."""
    name = unit.strip().lower()
    short = {"s": "second", "min": "minute", "h": "hour", "d": "day", "yr": "year"}
    name = short.get(name, name)
    for candidate in (name, name.removesuffix("s")):
        if candidate in UNITS:
            return candidate
    return None


def _add_months(origin: datetime, count: float) -> datetime:
    whole = math.floor(count)
    index = origin.year * 12 + origin.month - 1 + whole

    def day_in(month_index: int) -> datetime:
        year, month = divmod(month_index, 12)
        last = monthrange(year, month + 1)[1]
        return origin.replace(year=year, month=month + 1, day=min(origin.day, last))

    start = day_in(index)
    return start + (count - whole) * (day_in(index + 1) - start)


def to_date(value: float, origin: str, unit: str) -> datetime:
    """The date at a model time. Raises :class:`ValueError` beyond the years 1 to 9999."""
    name, start = calendar_unit(unit), parse_date(origin)
    if name is None:
        raise ValueError(f"dates need a time unit such as day, month or year, not '{unit}'")
    try:
        if name in _MONTHS:
            return _add_months(start, value * _MONTHS[name])
        return start + timedelta(seconds=value * _SECONDS[name])
    except (OverflowError, ValueError) as error:
        raise ValueError(f"time {value:g} is outside the calendar") from error


def to_time(moment: datetime, origin: str, unit: str) -> float:
    """The model time of a date; the inverse of :func:`to_date`."""
    name, start = calendar_unit(unit), parse_date(origin)
    if name is None:
        raise ValueError(f"dates need a time unit such as day, month or year, not '{unit}'")
    if name in _SECONDS:
        return (moment - start).total_seconds() / _SECONDS[name]
    whole = (moment.year - start.year) * 12 + moment.month - start.month
    while _add_months(start, whole) > moment:
        whole -= 1
    while _add_months(start, whole + 1) <= moment:
        whole += 1
    first, after = _add_months(start, whole), _add_months(start, whole + 1)
    return (whole + (moment - first) / (after - first)) / _MONTHS[name]


def labels(times: Iterable[float], origin: str, unit: str) -> list[str] | None:
    """ISO dates of model times, or None when some time lies outside the calendar."""
    try:
        return [write_date(to_date(float(t), origin, unit)) for t in times]
    except ValueError:
        return None


_CALL = re.compile(r"\bdate\(\s*(\d{1,4})\s*,\s*(\d{1,2})\s*,\s*(\d{1,2})\s*\)")


def replace_dates(text: str, origin: str | None, unit: str) -> str:
    """Write ``date(2024, 3, 15)`` in an equation as the model time of that day."""

    def number(match: re.Match[str]) -> str:
        if origin is None:
            raise ValueError("date(...) needs time.origin, the date at time 0")
        value = to_time(datetime(*(int(g) for g in match.groups())), origin, unit)  # type: ignore[arg-type]
        return f"({value!r})"

    return _CALL.sub(number, text)
