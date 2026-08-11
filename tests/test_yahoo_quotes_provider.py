import unittest

from digital_oracle import (
    QuoteSnapshotQuery,
    YahooQuoteProvider,
)
from digital_oracle.providers.base import ProviderParseError


def chart_payload(
    symbol,
    price,
    prev_close=None,
    chart_prev_close=None,
    market_open=None,
    bar_opens=None,
    high=None,
    low=None,
    volume=None,
    market_time=None,
):
    meta = {"symbol": symbol, "currency": "USD", "exchangeName": "NMS"}
    meta["regularMarketPrice"] = price
    if prev_close is not None:
        meta["previousClose"] = prev_close
    if chart_prev_close is not None:
        meta["chartPreviousClose"] = chart_prev_close
    if market_open is not None:
        meta["regularMarketOpen"] = market_open
    if high is not None:
        meta["regularMarketDayHigh"] = high
    if low is not None:
        meta["regularMarketDayLow"] = low
    if volume is not None:
        meta["regularMarketVolume"] = volume
    if market_time is not None:
        meta["regularMarketTime"] = market_time
    result = {"meta": meta}
    if bar_opens is not None:
        result["indicators"] = {"quote": [{"open": bar_opens}]}
    return {"chart": {"result": [result], "error": None}}


class FakeChartClient:
    def __init__(self, payloads):
        # payloads: mapping of URL-encoded symbol -> payload (or Exception)
        self.payloads = payloads
        self.calls = []

    def get_json(self, url, *, params=None):
        self.calls.append((url, dict(params or {})))
        encoded_symbol = url.rsplit("/", 1)[-1]
        payload = self.payloads.get(encoded_symbol)
        if payload is None:
            raise AssertionError(f"unexpected symbol URL: {url}")
        if isinstance(payload, Exception):
            raise payload
        return payload


class YahooQuoteProviderTest(unittest.TestCase):
    def test_parses_full_snapshot(self):
        client = FakeChartClient(
            {
                "SPY": chart_payload(
                    "SPY",
                    price=772.965,
                    prev_close=773.26,
                    market_open=772.60,
                    high=775.03,
                    low=771.89,
                    volume=27666177,
                    market_time=1786391230,
                )
            }
        )
        provider = YahooQuoteProvider(http_client=client)
        snapshot = provider.get_snapshot("SPY")

        self.assertEqual(snapshot.symbol, "SPY")
        self.assertEqual(snapshot.price, 772.965)
        self.assertEqual(snapshot.previous_close, 773.26)
        self.assertEqual(snapshot.open, 772.60)
        self.assertEqual(snapshot.day_high, 775.03)
        self.assertEqual(snapshot.market_time_unix, 1786391230)
        self.assertEqual(snapshot.currency, "USD")
        self.assertAlmostEqual(snapshot.change_from_close(), 772.965 / 773.26 - 1)
        self.assertAlmostEqual(snapshot.change_from_open(), 772.965 / 772.60 - 1)
        _, params = client.calls[0]
        self.assertEqual(params, {"interval": "1d", "range": "1d"})

    def test_falls_back_to_chart_previous_close_and_bar_open(self):
        client = FakeChartClient(
            {
                "MSFT": chart_payload(
                    "MSFT",
                    price=504.575,
                    chart_prev_close=499.99,
                    bar_opens=[None, 503.44, 504.0],
                )
            }
        )
        provider = YahooQuoteProvider(http_client=client)
        snapshot = provider.get_snapshot("MSFT")

        self.assertEqual(snapshot.previous_close, 499.99)
        self.assertEqual(snapshot.open, 503.44)  # first non-null bar open

    def test_missing_optional_fields_become_none(self):
        client = FakeChartClient({"SGOV": chart_payload("SGOV", price=100.49)})
        provider = YahooQuoteProvider(http_client=client)
        snapshot = provider.get_snapshot("SGOV")

        self.assertIsNone(snapshot.previous_close)
        self.assertIsNone(snapshot.open)
        self.assertIsNone(snapshot.volume)
        self.assertIsNone(snapshot.change_from_close())
        self.assertIsNone(snapshot.change_from_open())

    def test_index_symbols_are_url_encoded(self):
        client = FakeChartClient({"%5EVIX": chart_payload("^VIX", price=15.44, chart_prev_close=14.90)})
        provider = YahooQuoteProvider(http_client=client)
        snapshot = provider.get_snapshot("^VIX")

        self.assertEqual(snapshot.symbol, "^VIX")
        url, _ = client.calls[0]
        self.assertTrue(url.endswith("/%5EVIX"))

    def test_batch_partial_failure_isolated_per_symbol(self):
        client = FakeChartClient(
            {
                "SPY": chart_payload("SPY", price=772.965, prev_close=773.26),
                "BROKEN": RuntimeError("host unreachable"),
            }
        )
        provider = YahooQuoteProvider(http_client=client)
        batch = provider.get_snapshots(QuoteSnapshotQuery(symbols=("SPY", "BROKEN")))

        self.assertFalse(batch.ok)
        self.assertEqual(batch.get("SPY").price, 772.965)
        self.assertIsNone(batch.get("BROKEN"))
        self.assertIn("host unreachable", batch.errors["BROKEN"])

    def test_batch_dedupes_and_strips_symbols(self):
        client = FakeChartClient({"SPY": chart_payload("SPY", price=772.965)})
        provider = YahooQuoteProvider(http_client=client)
        batch = provider.get_snapshots(QuoteSnapshotQuery(symbols=(" SPY", "SPY", "")))

        self.assertTrue(batch.ok)
        self.assertEqual(list(batch.quotes), ["SPY"])
        self.assertEqual(len(client.calls), 1)

    def test_missing_price_raises_parse_error(self):
        payload = {"chart": {"result": [{"meta": {"symbol": "XXXX"}}], "error": None}}
        client = FakeChartClient({"XXXX": payload})
        provider = YahooQuoteProvider(http_client=client)
        with self.assertRaises(ProviderParseError):
            provider.get_snapshot("XXXX")

    def test_chart_error_raises_parse_error(self):
        payload = {"chart": {"result": None, "error": {"code": "Not Found"}}}
        client = FakeChartClient({"BAD": payload})
        provider = YahooQuoteProvider(http_client=client)
        with self.assertRaises(ProviderParseError):
            provider.get_snapshot("BAD")


if __name__ == "__main__":
    unittest.main()
