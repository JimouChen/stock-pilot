import unittest
from dataclasses import replace
from unittest.mock import patch

from test_scoring import NOW, make_history, make_quote

from stock_pilot.models import IndustryStats, RankEntry
from stock_pilot.report import render_text
from stock_pilot.service import StockPilot


class FakeProvider:
    history_source = "eastmoney"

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
                amount=120_000_000,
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

    async def fetch_industries(self, auction=False):
        return {"银行": IndustryStats("银行", 2.0, 30, 10, 2)}

    async def fetch_auction_snapshots(self, codes):
        snapshots = {}
        for code in codes:
            quote = self.quotes[code]
            price = quote.open if quote.open > 0 else quote.price
            snapshots[code] = replace(
                quote, price=price, open=price, volume_ratio=5.0, verification_errors=[]
            )
        return snapshots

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


class ReviewProvider(FakeProvider):
    def __init__(self, settings) -> None:
        super().__init__(settings)
        closed_at = NOW.replace(hour=15, minute=3)
        for quote in self.quotes.values():
            quote.source_times = {"东方财富": closed_at, "腾讯": closed_at}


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

    async def _screen_review(self, clock):
        pilot = StockPilot(clock=lambda: clock)
        with patch("stock_pilot.service.MarketDataProvider", ReviewProvider):
            return await pilot.screen("review")

    async def test_review_rejects_intraday_quotes(self) -> None:
        pilot = StockPilot(clock=lambda: NOW.replace(hour=15, minute=10))
        with patch("stock_pilot.service.MarketDataProvider", FakeProvider):
            result = await pilot.screen("review")
        self.assertIsNone(result.primary)
        self.assertEqual(result.exclusions["收盘行情未更新"], 4)

    async def test_replay_uses_auction_snapshots_without_time_guards(self) -> None:
        pilot = StockPilot(clock=lambda: NOW.replace(hour=20, minute=0))
        with patch("stock_pilot.service.MarketDataProvider", FakeProvider):
            result = await pilot.screen("replay")
        self.assertIsNone(result.fatal_error)
        self.assertIn("回放第 1 名", render_text(result))
        self.assertNotIn("参与条件：", render_text(result))
        # 收盘价 50 元的股票在回放中按竞价价（50.00）同样被价格上限淘汰
        self.assertEqual(result.exclusions["价格不低于50元"], 1)
        self.assertTrue(all(item.quote.price < 50 for item in result.candidates))

    async def test_review_after_close_uses_same_filters(self) -> None:
        result = await self._screen_review(NOW.replace(hour=15, minute=10))
        self.assertIsNone(result.fatal_error)
        self.assertIsNotNone(result.primary)
        self.assertNotIn("参与条件：", render_text(result))
        self.assertNotIn("放弃条件：", render_text(result))
        text = render_text(result)
        self.assertIn("复盘第 1 名", text)
        self.assertIn("当日量价", text)
        self.assertNotIn("竞价量价", text)

    async def test_review_before_close_is_rejected(self) -> None:
        result = await self._screen_review(NOW.replace(hour=14, minute=59))
        self.assertEqual(result.fatal_error, "收盘复盘需在 15:00 收盘后执行，不使用盘中数据回算")
        self.assertIsNone(result.primary)


if __name__ == "__main__":
    unittest.main()
