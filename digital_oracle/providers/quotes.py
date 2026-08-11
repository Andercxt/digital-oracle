"""Batch intraday quote snapshots from Yahoo Finance's chart API.

Zero-dependency (stdlib urllib) alternative to per-symbol ``yfinance`` history
calls for the common portfolio-review need: the current cross-section of last
price, previous regular-session close, today's open, day range, volume and the
quote timestamp for a list of symbols.

Symbols are fetched concurrently with :func:`digital_oracle.concurrent.gather`;
one failing symbol never poisons the rest — it lands in ``errors`` keyed by
symbol, mirroring the project's partial-failure discipline.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping
from urllib.parse import quote as _urlquote

from ..concurrent import gather
from ..http import JsonHttpClient, UrllibJsonClient
from ._coerce import _coerce_float, _coerce_int
from .base import ProviderParseError, SignalProvider

_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"


@dataclass(frozen=True)
class QuoteSnapshotQuery:
    symbols: tuple[str, ...]
    max_workers: int | None = None
    timeout_seconds: float | None = None


@dataclass(frozen=True)
class QuoteSnapshot:
    symbol: str
    price: float
    previous_close: float | None
    open: float | None
    day_high: float | None
    day_low: float | None
    volume: float | None
    market_time_unix: int | None
    currency: str | None
    exchange: str | None

    def change_from_close(self) -> float | None:
        """Fractional change from the previous regular-session close."""
        if self.previous_close is None or self.previous_close == 0:
            return None
        return self.price / self.previous_close - 1

    def change_from_open(self) -> float | None:
        """Fractional change from today's open."""
        if self.open is None or self.open == 0:
            return None
        return self.price / self.open - 1


@dataclass
class QuoteSnapshotBatch:
    quotes: dict[str, QuoteSnapshot] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    def get(self, symbol: str) -> QuoteSnapshot | None:
        return self.quotes.get(symbol)


class YahooQuoteProvider(SignalProvider):
    """Concurrent intraday snapshots for many symbols in one call.

    Uses the same Yahoo v8 chart endpoint for every asset class Yahoo quotes
    (stocks, ETFs, ``^VIX``-style indices, ``GC=F`` futures, ``EURUSD=X`` FX).
    ``previous_close`` prefers ``meta.previousClose`` (previous regular
    session) and falls back to ``meta.chartPreviousClose``; ``open`` prefers
    ``meta.regularMarketOpen`` and falls back to the first non-null bar open.
    """

    provider_id = "yahoo_quotes"
    display_name = "Yahoo Finance Quote Snapshots"
    capabilities = ("quote_snapshot",)

    def __init__(self, http_client: JsonHttpClient | None = None) -> None:
        self.http_client = http_client or UrllibJsonClient()

    def get_snapshot(self, symbol: str) -> QuoteSnapshot:
        cleaned = symbol.strip()
        payload = self.http_client.get_json(
            _CHART_URL.format(symbol=_urlquote(cleaned, safe="")),
            params={"interval": "1d", "range": "1d"},
        )
        return self._parse(cleaned, payload)

    def get_snapshots(self, query: QuoteSnapshotQuery) -> QuoteSnapshotBatch:
        symbols = tuple(dict.fromkeys(s.strip() for s in query.symbols if s.strip()))
        result = gather(
            {symbol: (lambda captured=symbol: self.get_snapshot(captured)) for symbol in symbols},
            max_workers=query.max_workers,
            timeout_seconds=query.timeout_seconds,
        )
        batch = QuoteSnapshotBatch()
        for symbol in symbols:
            if symbol in result.errors:
                batch.errors[symbol] = str(result.errors[symbol])
            else:
                batch.quotes[symbol] = result.results[symbol]
        return batch

    @staticmethod
    def _parse(symbol: str, payload: object) -> QuoteSnapshot:
        if not isinstance(payload, Mapping):
            raise ProviderParseError(f"unexpected chart payload for {symbol}")
        chart = payload.get("chart")
        results = chart.get("result") if isinstance(chart, Mapping) else None
        if not isinstance(results, list) or not results or not isinstance(results[0], Mapping):
            error = chart.get("error") if isinstance(chart, Mapping) else None
            raise ProviderParseError(f"no chart result for {symbol}: {error!r}")
        result = results[0]
        meta = result.get("meta")
        if not isinstance(meta, Mapping):
            raise ProviderParseError(f"missing chart meta for {symbol}")

        price = _coerce_float(meta.get("regularMarketPrice"))
        if price is None:
            raise ProviderParseError(f"missing regularMarketPrice for {symbol}")

        previous_close = _coerce_float(meta.get("previousClose"))
        if previous_close is None:
            previous_close = _coerce_float(meta.get("chartPreviousClose"))

        open_price = _coerce_float(meta.get("regularMarketOpen"))
        if open_price is None:
            open_price = _first_bar_open(result)

        raw_symbol = meta.get("symbol")
        return QuoteSnapshot(
            symbol=raw_symbol if isinstance(raw_symbol, str) and raw_symbol else symbol,
            price=price,
            previous_close=previous_close,
            open=open_price,
            day_high=_coerce_float(meta.get("regularMarketDayHigh")),
            day_low=_coerce_float(meta.get("regularMarketDayLow")),
            volume=_coerce_float(meta.get("regularMarketVolume")),
            market_time_unix=_coerce_int(meta.get("regularMarketTime")),
            currency=meta.get("currency") if isinstance(meta.get("currency"), str) else None,
            exchange=meta.get("exchangeName") if isinstance(meta.get("exchangeName"), str) else None,
        )


def _first_bar_open(result: Mapping) -> float | None:
    indicators = result.get("indicators")
    quotes = indicators.get("quote") if isinstance(indicators, Mapping) else None
    if not isinstance(quotes, list) or not quotes or not isinstance(quotes[0], Mapping):
        return None
    opens = quotes[0].get("open")
    if not isinstance(opens, list):
        return None
    for value in opens:
        coerced = _coerce_float(value)
        if coerced is not None:
            return coerced
    return None
