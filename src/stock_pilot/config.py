import json
from dataclasses import dataclass
from datetime import time
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Settings:
    rank_size: int = 100
    max_price_exclusive: float = 50.0
    min_history_days: int = 20
    min_listing_days: int = 60
    min_auction_amount: float = 50_000_000
    min_average_amount_20d: float = 50_000_000
    min_float_market_cap: float = 1_000_000_000
    min_total_score: float = 60.0
    min_auction_score: float = 45.0
    min_sector_score: float = 40.0
    request_timeout_seconds: float = 8.0
    request_retries: int = 2
    history_concurrency: int = 12
    quote_batch_size: int = 80
    manual_max_quote_age_seconds: int = 120
    auto_latest_quote_time: time = time(9, 29, 30)
    auction_run_time: time = time(9, 26, 0)
    review_earliest_time: time = time(15, 0)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Settings":
        if path is None:
            return cls()
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if "auto_latest_quote_time" in raw:
            raw["auto_latest_quote_time"] = time.fromisoformat(raw["auto_latest_quote_time"])
        return cls(**raw)
