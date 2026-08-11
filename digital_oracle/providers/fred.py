"""FRED (Federal Reserve Economic Data) provider.

Structured access to 800k+ official economic time series — VIX (``VIXCLS``),
high-yield OAS (``BAMLH0A0HYM2``), curve spreads (``T10Y2Y``), breakeven
inflation (``T10YIE``), CPI (``CPIAUCSL``) and friends — replacing the flaky
web-search fallbacks for these numbers.

Requires a free API key (https://fredaccount.stlouisfed.org/apikeys): pass it
as ``FredProvider(api_key=...)`` or set the ``FRED_API_KEY`` environment
variable. The key is only ever sent as a query parameter to
``api.stlouisfed.org`` and must never be committed to a repository.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from ..http import JsonHttpClient, UrllibJsonClient
from ._coerce import _coerce_float, _coerce_int
from .base import ProviderParseError, SignalProvider

_BASE_URL = "https://api.stlouisfed.org/fred"


@dataclass(frozen=True)
class FredSeriesQuery:
    series_id: str
    observation_start: str | None = None  # YYYY-MM-DD
    observation_end: str | None = None  # YYYY-MM-DD
    limit: int | None = None
    sort_order: str = "desc"  # "asc" or "desc"


@dataclass(frozen=True)
class FredObservation:
    date: str  # YYYY-MM-DD
    value: float


@dataclass
class FredSeries:
    series_id: str
    title: str | None
    frequency: str | None
    units: str | None
    observations: tuple[FredObservation, ...]

    @property
    def latest(self) -> FredObservation | None:
        if not self.observations:
            return None
        return max(self.observations, key=lambda observation: observation.date)


@dataclass(frozen=True)
class FredSearchQuery:
    search_text: str
    limit: int = 20


@dataclass(frozen=True)
class FredSeriesInfo:
    series_id: str
    title: str
    frequency: str | None
    units: str | None
    observation_start: str | None
    observation_end: str | None
    popularity: int | None


class FredProvider(SignalProvider):
    provider_id = "fred"
    display_name = "FRED (Federal Reserve Economic Data)"
    capabilities = ("economic_series", "series_search")

    def __init__(self, api_key: str | None = None, http_client: JsonHttpClient | None = None) -> None:
        key = (api_key or os.environ.get("FRED_API_KEY", "")).strip()
        if not key:
            raise ValueError(
                "FRED requires an API key: pass FredProvider(api_key=...) or set the "
                "FRED_API_KEY environment variable. Free registration: "
                "https://fredaccount.stlouisfed.org/apikeys"
            )
        self.api_key = key
        self.http_client = http_client or UrllibJsonClient()

    def get_series(self, query: FredSeriesQuery, *, include_metadata: bool = True) -> FredSeries:
        payload = self.http_client.get_json(
            f"{_BASE_URL}/series/observations",
            params={
                "series_id": query.series_id,
                "api_key": self.api_key,
                "file_type": "json",
                "observation_start": query.observation_start,
                "observation_end": query.observation_end,
                "limit": query.limit,
                "sort_order": query.sort_order,
            },
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("observations"), list):
            raise ProviderParseError(f"unexpected observations payload for {query.series_id}")

        observations: list[FredObservation] = []
        for row in payload["observations"]:
            if not isinstance(row, dict):
                continue
            date = row.get("date")
            value = _coerce_float(row.get("value"))  # FRED encodes missing values as "."
            if value is None or not isinstance(date, str):
                continue
            observations.append(FredObservation(date=date, value=value))

        title = frequency = units = None
        if include_metadata:
            title, frequency, units = self._series_metadata(query.series_id)

        return FredSeries(
            series_id=query.series_id,
            title=title,
            frequency=frequency,
            units=units,
            observations=tuple(observations),
        )

    def get_latest(self, series_id: str) -> FredObservation | None:
        """Convenience: the most recent non-missing observation of a series."""
        series = self.get_series(
            FredSeriesQuery(series_id=series_id, limit=5, sort_order="desc"),
            include_metadata=False,
        )
        return series.latest

    def search_series(self, query: FredSearchQuery) -> list[FredSeriesInfo]:
        payload = self.http_client.get_json(
            f"{_BASE_URL}/series/search",
            params={
                "search_text": query.search_text,
                "api_key": self.api_key,
                "file_type": "json",
                "limit": query.limit,
            },
        )
        seriess = payload.get("seriess") if isinstance(payload, dict) else None
        if not isinstance(seriess, list):
            raise ProviderParseError("unexpected search payload from FRED")

        results: list[FredSeriesInfo] = []
        for row in seriess:
            if not isinstance(row, dict):
                continue
            series_id = row.get("id")
            title = row.get("title")
            if not isinstance(series_id, str) or not isinstance(title, str):
                continue
            results.append(
                FredSeriesInfo(
                    series_id=series_id,
                    title=title,
                    frequency=row.get("frequency") if isinstance(row.get("frequency"), str) else None,
                    units=row.get("units") if isinstance(row.get("units"), str) else None,
                    observation_start=row.get("observation_start") if isinstance(row.get("observation_start"), str) else None,
                    observation_end=row.get("observation_end") if isinstance(row.get("observation_end"), str) else None,
                    popularity=_coerce_int(row.get("popularity")),
                )
            )
        return results

    def _series_metadata(self, series_id: str) -> tuple[str | None, str | None, str | None]:
        try:
            payload = self.http_client.get_json(
                f"{_BASE_URL}/series",
                params={"series_id": series_id, "api_key": self.api_key, "file_type": "json"},
            )
        except Exception:  # noqa: BLE001 — metadata is best-effort; observations stand alone
            return (None, None, None)
        seriess = payload.get("seriess") if isinstance(payload, dict) else None
        if not isinstance(seriess, list) or not seriess or not isinstance(seriess[0], dict):
            return (None, None, None)
        meta = seriess[0]
        return (
            meta.get("title") if isinstance(meta.get("title"), str) else None,
            meta.get("frequency") if isinstance(meta.get("frequency"), str) else None,
            meta.get("units") if isinstance(meta.get("units"), str) else None,
        )
