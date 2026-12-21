import unittest
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from stock_pilot.config import Settings
from stock_pilot.models import Bar, IndustryStats, Quote
from stock_pilot.scoring import completed_bars, range_score, score_stock
from stock_pilot.service import StockPilot

TZ = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 12, 21, 9, 26, tzinfo=TZ)


def make_quote(**overrides) -> Quote:
    values = dict(
        code="000001",
        name="平安银行",
        price=10.0,
        previous_close=9.8,
        open=10.0,
        high=10.1,
        low=9.9,
        volume=2_000_000,
        amount=100_000_000,
        turnover=1.0,
        volume_ratio=3.0,
        float_market_cap=5_000_000_000,
        listing_date=date(2000, 1, 1),
        timestamp=NOW,
        industry="银行",
        limit_up=10.78,
        limit_down=8.82,
        bid1_price=9.99,
        bid1_volume=100_000,
        ask1_price=10.01,
        ask1_volume=80_000,
        source_times={"东方财富": NOW, "腾讯": NOW},
    )
    values.update(overrides)
    return Quote(**values)


def make_history(quote: Quote, days: int = 21) -> list[Bar]:
    start = quote.timestamp.date() - timedelta(days=days * 2)
    return [
        Bar(
            date=start + timedelta(days=index),
            open=9.5,
            close=9.5 + index * 0.01,
            high=9.6 + index * 0.01,
            low=9.4 + index * 0.01,
            volume=10_000_000,
            amount=100_000_000,
            change_percent=0.5,
            turnover=1.0,
        )
        for index in range(days)
    ]


class FilterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pilot = StockPilot(Settings())

    def test_price_must_be_strictly_below_50(self) -> None:
        self.assertIsNone(self.pilot._quote_rejection(make_quote(price=49.99), NOW, "auto"))
        self.assertEqual(
            self.pilot._quote_rejection(make_quote(price=50.0), NOW, "auto"),
            "价格不低于50元",
        )

    def test_st_and_delisting_are_rejected(self) -> None:
        self.assertEqual(
            self.pilot._quote_rejection(make_quote(name="*ST测试"), NOW, "auto"),
            "ST或退市整理",
        )
        self.assertEqual(
            self.pilot._quote_rejection(make_quote(name="退市测试"), NOW, "auto"),
            "ST或退市整理",
        )

    def test_sealed_limit_up_is_rejected(self) -> None:
        quote = make_quote(
            price=10.78,
            open=10.78,
            bid1_price=10.78,
            bid1_volume=1_000_000,
        )
        self.assertEqual(self.pilot._quote_rejection(quote, NOW, "auto"), "涨停封单不可买")

    def test_stale_or_unverified_quote_is_rejected(self) -> None:
        stale = NOW - timedelta(minutes=5)
        quote = make_quote(source_times={"东方财富": stale, "腾讯": stale})
        self.assertEqual(self.pilot._quote_rejection(quote, NOW, "manual"), "行情过期或时间异常")
        quote = make_quote(verification_errors=["最新价交叉验证不一致"])
        self.assertEqual(self.pilot._quote_rejection(quote, NOW, "auto"), "交叉验证失败")

    def test_auto_requires_post_auction_timestamps(self) -> None:
        early = NOW.replace(hour=9, minute=24, second=59)
        quote = make_quote(source_times={"东方财富": early, "腾讯": early})
        self.assertEqual(self.pilot._quote_rejection(quote, NOW, "auto"), "竞价数据未更新")


class ScoringTests(unittest.TestCase):
    def test_range_score_has_no_division_error_at_boundaries(self) -> None:
        self.assertEqual(range_score(-4, -4, 1, 5, 9), 0)
        self.assertEqual(range_score(3, -4, 1, 5, 9), 100)
        self.assertEqual(range_score(9, -4, 1, 5, 9), 0)

    def test_range_score_caps_when_no_upper_decay_is_configured(self) -> None:
        self.assertEqual(range_score(54, 0, 1, 5, 5), 100)
        self.assertEqual(range_score(0.48, 0, 0.02, 0.12, 0.12), 100)
        self.assertEqual(range_score(0.01, 0, 0.02, 0.12, 0.12), 50)

    def test_small_auction_amount_scores_below_large_one(self) -> None:
        small = score_stock(
            make_quote(amount=18_000_000), make_history(make_quote()), {}, (), None, [], [], []
        )
        large = score_stock(
            make_quote(amount=180_000_000), make_history(make_quote()), {}, (), None, [], [], []
        )
        self.assertLess(small.scores["竞价量价"], 85)
        self.assertEqual(large.scores["竞价量价"], 100)
        self.assertLess(small.scores["竞价量价"], large.scores["竞价量价"])

    def test_current_partial_bar_is_excluded_from_historical_average(self) -> None:
        quote = make_quote()
        history = make_history(quote)
        current = Bar(NOW.date(), 10, 10, 10, 10, 100, 20_000_000, 2, 1)
        self.assertEqual(completed_bars(history + [current], quote), history)

    def test_total_score_uses_requested_weights(self) -> None:
        quote = make_quote()
        candidate = score_stock(
            quote=quote,
            history=make_history(quote),
            ranks={"东方财富": 2, "同花顺": 3},
            concepts=("金融科技",),
            industry=IndustryStats("银行", 2.0, 30, 10, 2),
            peers=[quote],
            concept_peers=[quote],
            index_history=make_history(quote),
        )
        expected = (
            candidate.scores["竞价量价"] * 0.30
            + candidate.scores["板块效应"] * 0.25
            + candidate.scores["近期走势"] * 0.20
            + candidate.scores["流动性"] * 0.15
            + candidate.scores["市场热度"] * 0.10
        )
        self.assertAlmostEqual(candidate.total_score, expected, places=2)
        self.assertTrue(all(0 <= score <= 100 for score in candidate.scores.values()))


if __name__ == "__main__":
    unittest.main()
