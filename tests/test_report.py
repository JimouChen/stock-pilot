import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from stock_pilot.models import ScreeningResult
from stock_pilot.report import render_text


class ReportTests(unittest.TestCase):
    def test_empty_auto_result_has_required_message(self) -> None:
        now = datetime(2026, 12, 21, 9, 26, tzinfo=ZoneInfo("Asia/Shanghai"))
        result = ScreeningResult(
            mode="auto",
            started_at=now,
            finished_at=now,
            trade_date=now.date(),
            primary=None,
            alternatives=[],
        )
        self.assertIn("今天不建议开盘追入", render_text(result))

    def test_empty_manual_result_uses_intraday_message(self) -> None:
        now = datetime(2026, 12, 21, 10, 26, tzinfo=ZoneInfo("Asia/Shanghai"))
        result = ScreeningResult(
            mode="manual",
            started_at=now,
            finished_at=now,
            trade_date=now.date(),
            primary=None,
            alternatives=[],
        )
        self.assertIn("当前不建议追入", render_text(result))


if __name__ == "__main__":
    unittest.main()
