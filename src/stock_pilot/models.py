from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass(frozen=True, slots=True)
class RankEntry:
    code: str
    name: str
    rank: int
    source: str
    concepts: tuple[str, ...] = ()
    change: float | None = None


@dataclass(slots=True)
class Quote:
    code: str
    name: str
    price: float
    previous_close: float
    open: float
    high: float
    low: float
    volume: float
    amount: float
    turnover: float
    volume_ratio: float
    float_market_cap: float
    listing_date: date | None
    timestamp: datetime
    industry: str
    limit_up: float
    limit_down: float
    bid1_price: float
    bid1_volume: float
    ask1_price: float
    ask1_volume: float
    source_times: dict[str, datetime]
    verification_errors: list[str] = field(default_factory=list)

    @property
    def gap_percent(self) -> float:
        if self.previous_close <= 0:
            return 0.0
        return (self.price / self.previous_close - 1) * 100


@dataclass(frozen=True, slots=True)
class Bar:
    date: date
    open: float
    close: float
    high: float
    low: float
    volume: float
    amount: float
    change_percent: float
    turnover: float


@dataclass(frozen=True, slots=True)
class IndustryStats:
    name: str
    change_percent: float
    advancing: int
    declining: int
    unchanged: int
    source: str = "东方财富全市场快照"

    @property
    def total(self) -> int:
        return self.advancing + self.declining + self.unchanged


@dataclass(slots=True)
class Candidate:
    quote: Quote
    history: list[Bar]
    ranks: dict[str, int]
    concepts: tuple[str, ...]
    scores: dict[str, float]
    total_score: float
    sector_summary: str
    linked_stocks: list[str]
    participation: list[str]
    abandonment: list[str]


@dataclass(slots=True)
class ScreeningResult:
    mode: str
    started_at: datetime
    finished_at: datetime
    trade_date: date
    primary: Candidate | None
    alternatives: list[Candidate]
    warnings: list[str] = field(default_factory=list)
    rejected: list[tuple[float, str, str, dict[str, float]]] = field(default_factory=list)
    exclusions: dict[str, int] = field(default_factory=dict)
    universe_size: int = 0
    fatal_error: str | None = None
    skipped_reason: str | None = None

    @property
    def candidates(self) -> list[Candidate]:
        return ([self.primary] if self.primary else []) + self.alternatives
