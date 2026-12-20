import unittest

from stock_pilot.models import RankEntry
from stock_pilot.providers import MarketDataProvider
from stock_pilot.service import StockPilot


class ProviderParsingTests(unittest.TestCase):
    def test_tencent_quote_parsing(self) -> None:
        fields = ["51", "平安银行", "000001", "10.0", "9.8", "10.0"]
        fields += ["0"] * 43
        fields[9] = "9.99"
        fields[10] = "1000"
        fields[30] = "20261221092601"
        fields[47] = "10.78"
        fields[48] = "8.82"
        raw = f'v_sz000001="{"~".join(fields)}";'.encode("gb18030")
        parsed = MarketDataProvider._parse_tencent(raw)
        self.assertEqual(parsed["000001"]["price"], 10.0)
        self.assertEqual(parsed["000001"]["limit_up"], 10.78)
        self.assertEqual(parsed["000001"]["timestamp"].hour, 9)
        self.assertEqual(parsed["000001"]["timestamp"].minute, 26)

    def test_universe_is_union_with_both_ranks_and_concepts(self) -> None:
        east = [
            RankEntry("000001", "", 1, "东方财富"),
            RankEntry("600000", "", 2, "东方财富"),
        ]
        ths = [
            RankEntry("000001", "平安银行", 3, "同花顺", ("银行",)),
            RankEntry("000002", "万科A", 4, "同花顺", ("地产",)),
        ]
        ranks, names, concepts = StockPilot._merge_universe(east, ths)
        self.assertEqual(set(ranks), {"000001", "600000", "000002"})
        self.assertEqual(ranks["000001"], {"东方财富": 1, "同花顺": 3})
        self.assertEqual(names["000001"], "平安银行")
        self.assertEqual(concepts["000001"], ("银行",))


if __name__ == "__main__":
    unittest.main()
