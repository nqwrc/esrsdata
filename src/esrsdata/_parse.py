import functools
from datetime import date, datetime
from typing import Any, cast

import pandas as pd

__all__ = [
    "parse_date",
    "parse_datetime",
    "parse_int",
    "parse_str",
]


def parse_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def parse_int(value: Any) -> int | None:
    return None if value is None or pd.isna(value) else int(value)


@functools.singledispatch
def parse_date(value: Any) -> date | None:
    if value is None or pd.isna(value):
        return None
    return pd.Timestamp(value).date()


@parse_date.register
def _(value: date) -> date | None:
    # pd.NaT subclasses datetime, so it lands here rather than in the fallback;
    # the pandas stubs do not know that, hence the cast.
    if pd.isna(cast(Any, value)):
        return None
    return value


@parse_date.register
def _(value: str) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def parse_datetime(value: Any) -> datetime | None:
    if not (isinstance(value, str) and value):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
