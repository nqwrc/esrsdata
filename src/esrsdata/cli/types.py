from __future__ import annotations

import argparse

from esrsdata.validation import validate_country, validate_fiscal_year, validate_limit


def _positive_int(value: str) -> int:
    try:
        ivalue = int(value)
    except ValueError as err:
        raise argparse.ArgumentTypeError(f"{value!r} is not an integer") from err
    try:
        validate_limit(ivalue)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err
    return ivalue


def _iso_country(value: str) -> str:
    try:
        validate_country(value)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err
    return value.upper()


def _fiscal_year(value: str) -> int:
    try:
        ivalue = int(value)
    except ValueError as err:
        raise argparse.ArgumentTypeError(f"{value!r} is not an integer") from err
    try:
        validate_fiscal_year(ivalue)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err
    return ivalue
