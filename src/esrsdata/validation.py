from __future__ import annotations

from collections.abc import Mapping


def validate_limit(limit: int | None) -> None:
    if limit is not None and limit <= 0:
        raise ValueError("limit must be positive")


def validate_fiscal_year(fiscal_year: int | list[int] | None) -> None:
    if fiscal_year is not None:
        years = [fiscal_year] if isinstance(fiscal_year, int) else fiscal_year
        for y in years:
            if not (1900 <= y <= 2200):
                raise ValueError(f"{y} is not a valid fiscal year (must be between 1900 and 2200)")


def validate_country(country: str | list[str] | None) -> None:
    if country is not None:
        countries = [country] if isinstance(country, str) else country
        for c in countries:
            if not c.isalpha() or len(c) != 2:
                raise ValueError(f"{c!r} is not a valid ISO 3166-1 alpha-2 country code")


def validate_lei(lei: str | list[str] | None) -> None:
    if lei is not None:
        from esrsdata.sources.base import is_valid_lei

        leis = [lei] if isinstance(lei, str) else lei
        for lei_code in leis:
            if not is_valid_lei(lei_code):
                raise ValueError(f"{lei_code!r} is not a valid LEI")


def validate_source(source: str, sources_dict: Mapping[str, object]) -> None:
    if source not in sources_dict:
        raise ValueError(f"unknown source {source!r}; known sources: {sorted(sources_dict)}")


def validate_max_workers(max_workers: int) -> None:
    if max_workers <= 0:
        raise ValueError("max_workers must be positive")


def validate_min_confidence(min_confidence: float) -> None:
    if not (0.0 <= min_confidence <= 1.0):
        raise ValueError("min_confidence must be between 0.0 and 1.0")


def validate_backend(backend: str) -> None:
    if backend != "rules":
        raise ValueError("only the deterministic 'rules' backend is implemented")


def validate_model(model: str | None) -> None:
    if model is not None:
        raise ValueError("model is only valid for an LLM backend, which is not implemented")
