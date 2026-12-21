import unittest

from stock_pilot.config import Settings
from stock_pilot.providers import DataSourceError, MarketDataProvider


class HistoryFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_tencent_history_estimates_amount_from_average_price(self) -> None:
        payload = {
            "data": {
                "sz002268": {
                    "qfqday": [
                        ["2026-12-18", "27.300", "27.570", "28.600", "26.860", "1920458.000"],
                        ["2026-12-21", "27.880", "29.650", "30.330", "27.150", "2261562.000"],
                    ]
                }
            }
        }

        async def fake_json(url, **kwargs):
            return payload

        provider = MarketDataProvider(Settings())
        provider._json = fake_json
        await provider.client.aclose()
        bars = await provider._tencent_history("0.002268", 2)
        self.assertEqual([bar.close for bar in bars], [27.57, 29.65])
        self.assertAlmostEqual(
            bars[0].amount, 192045800 * (27.3 + 27.57 + 28.6 + 26.86) / 4, places=0
        )
        self.assertEqual(bars[0].change_percent, 0.0)
        self.assertAlmostEqual(bars[1].change_percent, (29.65 / 27.57 - 1) * 100, places=6)

    async def test_eastmoney_failure_switches_history_source(self) -> None:
        provider = MarketDataProvider(Settings())

        async def failing(secid, limit):
            raise DataSourceError("东方财富不可用")

        async def tencent(secid, limit):
            return ["tencent-bar"]

        provider._eastmoney_history = failing
        provider._tencent_history = tencent
        await provider.client.aclose()
        self.assertEqual(await provider._fetch_history("0.002268", 3), ["tencent-bar"])
        self.assertEqual(provider.history_source, "tencent")
        self.assertEqual(await provider._fetch_history("0.002268", 3), ["tencent-bar"])


if __name__ == "__main__":
    unittest.main()
