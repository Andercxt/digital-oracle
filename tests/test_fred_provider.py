import unittest
from unittest import mock

from digital_oracle import (
    FredProvider,
    FredSearchQuery,
    FredSeriesQuery,
)
from digital_oracle.providers.base import ProviderParseError

SAMPLE_OBSERVATIONS_JSON = {
    "observations": [
        {"date": "2026-04-10", "value": "19.23"},
        {"date": "2026-04-09", "value": "21.05"},
        {"date": "2026-04-08", "value": "."},  # missing value, must be skipped
    ]
}

SAMPLE_SERIES_METADATA_JSON = {
    "seriess": [
        {
            "id": "VIXCLS",
            "title": "CBOE Volatility Index: VIX",
            "frequency": "Daily, Close",
            "units": "Index",
        }
    ]
}

SAMPLE_SEARCH_JSON = {
    "seriess": [
        {
            "id": "VIXCLS",
            "title": "CBOE Volatility Index: VIX",
            "frequency": "Daily, Close",
            "units": "Index",
            "observation_start": "1990-01-02",
            "observation_end": "2026-04-10",
            "popularity": 95,
        },
        {"id": 123, "title": "malformed row is skipped"},
    ]
}


class FakeFredClient:
    def __init__(self, responses):
        # responses: mapping of URL suffix -> payload (or Exception to raise)
        self.responses = responses
        self.calls = []

    def get_json(self, url, *, params=None):
        self.calls.append((url, dict(params or {})))
        for suffix, payload in self.responses.items():
            if url.endswith(suffix):
                if isinstance(payload, Exception):
                    raise payload
                return payload
        raise AssertionError(f"unexpected URL: {url}")


class FredProviderTest(unittest.TestCase):
    def test_get_series_parses_observations_and_skips_missing(self):
        client = FakeFredClient(
            {
                "/series/observations": SAMPLE_OBSERVATIONS_JSON,
                "/series": SAMPLE_SERIES_METADATA_JSON,
            }
        )
        provider = FredProvider(api_key="test-key", http_client=client)
        series = provider.get_series(FredSeriesQuery(series_id="VIXCLS", limit=3))

        self.assertEqual(series.series_id, "VIXCLS")
        self.assertEqual(len(series.observations), 2)  # "." row skipped
        self.assertEqual(series.observations[0].value, 19.23)
        self.assertEqual(series.latest.date, "2026-04-10")
        self.assertEqual(series.title, "CBOE Volatility Index: VIX")
        self.assertEqual(series.units, "Index")

    def test_api_key_and_query_params_are_sent(self):
        client = FakeFredClient(
            {
                "/series/observations": SAMPLE_OBSERVATIONS_JSON,
                "/series": SAMPLE_SERIES_METADATA_JSON,
            }
        )
        provider = FredProvider(api_key="test-key", http_client=client)
        provider.get_series(
            FredSeriesQuery(
                series_id="VIXCLS",
                observation_start="2026-01-01",
                limit=3,
                sort_order="asc",
            )
        )

        url, params = client.calls[0]
        self.assertTrue(url.endswith("/series/observations"))
        self.assertEqual(params["api_key"], "test-key")
        self.assertEqual(params["series_id"], "VIXCLS")
        self.assertEqual(params["file_type"], "json")
        self.assertEqual(params["observation_start"], "2026-01-01")
        self.assertEqual(params["limit"], 3)
        self.assertEqual(params["sort_order"], "asc")

    def test_empty_observations_returns_empty_tuple(self):
        client = FakeFredClient(
            {
                "/series/observations": {"observations": []},
                "/series": SAMPLE_SERIES_METADATA_JSON,
            }
        )
        provider = FredProvider(api_key="test-key", http_client=client)
        series = provider.get_series(FredSeriesQuery(series_id="VIXCLS"))
        self.assertEqual(series.observations, ())
        self.assertIsNone(series.latest)

    def test_metadata_failure_does_not_break_observations(self):
        client = FakeFredClient(
            {
                "/series/observations": SAMPLE_OBSERVATIONS_JSON,
                "/series": RuntimeError("metadata endpoint down"),
            }
        )
        provider = FredProvider(api_key="test-key", http_client=client)
        series = provider.get_series(FredSeriesQuery(series_id="VIXCLS"))
        self.assertEqual(len(series.observations), 2)
        self.assertIsNone(series.title)

    def test_malformed_observations_payload_raises(self):
        client = FakeFredClient({"/series/observations": {"error_message": "Bad Request"}})
        provider = FredProvider(api_key="test-key", http_client=client)
        with self.assertRaises(ProviderParseError):
            provider.get_series(FredSeriesQuery(series_id="VIXCLS"), include_metadata=False)

    def test_get_latest_uses_descending_limit_and_no_metadata(self):
        client = FakeFredClient({"/series/observations": SAMPLE_OBSERVATIONS_JSON})
        provider = FredProvider(api_key="test-key", http_client=client)
        latest = provider.get_latest("VIXCLS")

        self.assertEqual(latest.date, "2026-04-10")
        self.assertEqual(latest.value, 19.23)
        self.assertEqual(len(client.calls), 1)  # metadata endpoint not called
        _, params = client.calls[0]
        self.assertEqual(params["sort_order"], "desc")

    def test_search_series_parses_and_skips_malformed_rows(self):
        client = FakeFredClient({"/series/search": SAMPLE_SEARCH_JSON})
        provider = FredProvider(api_key="test-key", http_client=client)
        results = provider.search_series(FredSearchQuery(search_text="vix", limit=5))

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].series_id, "VIXCLS")
        self.assertEqual(results[0].popularity, 95)
        _, params = client.calls[0]
        self.assertEqual(params["search_text"], "vix")
        self.assertEqual(params["limit"], 5)

    def test_env_var_fallback_for_api_key(self):
        client = FakeFredClient({"/series/observations": {"observations": []}})
        with mock.patch.dict("os.environ", {"FRED_API_KEY": "env-key"}):
            provider = FredProvider(http_client=client)
        self.assertEqual(provider.api_key, "env-key")

    def test_missing_api_key_raises_value_error(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ValueError):
                FredProvider()


if __name__ == "__main__":
    unittest.main()
