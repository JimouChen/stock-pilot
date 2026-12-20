import unittest
from unittest.mock import patch

from test_scoring import NOW, make_history, make_quote

from stock_pilot.models import IndustryStats, RankEntry
from stock_pilot.service import StockPilot


class FakeProvider:
    def __init__(self, settings) -> None:
        self.quotes = {
            "000001": make_quote(),
            "000002": make_quote(
                code="000002",
                name="万科A",
                price=10.2,
                previous_close=10.0,
                open=10.2,
                limit_up=11.0,
                limit_down=9.0,
                amount=25_000_000,
            ),
            "600000": make_quote(
                code="600000",
                name="浦发银行",
                price=50.0,
                previous_close=49.0,
                open=50.0,
                limit_up=53.9,
                limit_down=44.1,
            ),
            "600001": make_quote(
                code="600001",
                name="弱势测试",
                price=9.0,
                previous_close=9.8,
                open=9.0,
                low=9.0,
            ),
        }

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def eastmoney_ranks(self):
        return [RankEntry(code, "", rank, "东方财富") for rank, code in enumerate(self.quotes, 1)]

    async def tonghuashun_ranks(self):
        return [
            RankEntry(code, quote.name, rank, "同花顺", ("金融科技",))
            for rank, (code, quote) in enumerate(self.quotes.items(), 1)
        ]

    async def fetch_index_history(self):
        history = make_history(self.quotes["000001"])
        current = make_history(self.quotes["000001"], 1)[0]
        return history + [type(current)(NOW.date(), 9.8, 9.8, 9.9, 9.7, 100, 100_000_000, 2, 1)]

    async def fetch_industries(self):
        return {"银行": IndustryStats("银行", 2.0, 30, 10, 2)}

    async def fetch_quotes(self, codes):
        return {code: self.quotes[code] for code in codes}

    async def fetch_history(self, code):
        quote = self.quotes[code]
        history = make_history(quote)
        sample = history[-1]
        current = type(sample)(
            NOW.date(),
            quote.open,
            quote.price,
            quote.high,
            quote.low,
            quote.volume,
            quote.amount,
            quote.gap_percent,
            quote.turnover,
        )
        return history + [current]


class FullFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_full_flow_returns_primary_and_alternative(self) -> None:
        pilot = StockPilot(clock=lambda: NOW)
        with patch("stock_pilot.service.MarketDataProvider", FakeProvider):
            result = await pilot.screen("auto")
        self.assertIsNone(result.fatal_error)
        self.assertIsNotNone(result.primary)
        self.assertEqual(len(result.alternatives), 1)
        self.assertEqual(result.exclusions["价格不低于50元"], 1)
        self.assertTrue(all(item.quote.price < 50 for item in result.candidates))
        self.assertTrue(all(len(item.quote.source_times) == 2 for item in result.candidates))


if __name__ == "__main__":
    unittest.main()
