import math
from statistics import mean

from .models import Bar, Candidate, IndustryStats, Quote


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def range_score(
    value: float, low: float, ideal_low: float, ideal_high: float, high: float
) -> float:
    """ideal_high 等于 high 时，超过 ideal_high 的值按满分封顶，不再回落。"""
    if value <= low or (value >= high and ideal_high < high):
        return 0.0
    if value < ideal_low:
        return (value - low) / (ideal_low - low) * 100
    if value <= ideal_high or ideal_high >= high:
        return 100.0
    return (high - value) / (high - ideal_high) * 100


def logarithmic_score(value: float, minimum: float, target: float) -> float:
    if value <= minimum:
        return 0.0
    return clamp(math.log(value / minimum) / math.log(target / minimum) * 100)


def completed_bars(history: list[Bar], quote: Quote) -> list[Bar]:
    if history and history[-1].date >= quote.timestamp.date():
        return history[:-1]
    return history


def score_stock(
    quote: Quote,
    history: list[Bar],
    ranks: dict[str, int],
    concepts: tuple[str, ...],
    industry: IndustryStats | None,
    peers: list[Quote],
    concept_peers: list[Quote],
    index_history: list[Bar],
    intraday: bool = False,
) -> Candidate:
    previous = completed_bars(history, quote)
    recent = previous[-20:]
    closes = [bar.close for bar in recent] + [quote.price]
    ma5, ma10, ma20 = (mean(closes[-window:]) for window in (5, 10, 20))
    return_5d = (quote.price / previous[-5].close - 1) * 100
    return_20d = (quote.price / previous[-20].close - 1) * 100
    index_return_5d = _index_return(index_history, quote)
    relative_5d = return_5d - index_return_5d

    structure = (
        (15 if quote.price >= ma5 else 0) + (20 if ma5 >= ma10 else 0) + (20 if ma10 >= ma20 else 0)
    )
    trend = (
        structure
        + 15 * range_score(return_5d, -12, 0, 12, 35) / 100
        + 15 * range_score(return_20d, -25, -2, 25, 60) / 100
        + 15 * range_score(relative_5d, -15, 0, 10, 30) / 100
    )
    if return_20d > 40:
        trend -= 20
    if sum(bar.change_percent >= 9.5 for bar in previous[-3:]) >= 2:
        trend -= 15

    average_amount = mean(bar.amount for bar in recent)
    auction_ratio = quote.amount / average_amount if average_amount > 0 else 0
    amount_score = (
        range_score(auction_ratio, 0.03, 0.20, 1.50, 3.0)
        if intraday
        else 20 * range_score(auction_ratio, 0, 0.02, 0.12, 0.12)
        + 25 * logarithmic_score(quote.amount, 10_000_000, 100_000_000)
    )
    volume_score = (
        range_score(quote.volume_ratio, 0, 1, 5, 20)
        if intraday
        else range_score(quote.volume_ratio, 0, 1, 5, 5)
    )
    volume_weight = 20 if intraday else 10
    auction = (
        45 * range_score(quote.gap_percent, -4, 1, 5, 9) / 100
        + amount_score / 100
        + volume_weight * volume_score / 100
    )
    if quote.gap_percent > 7:
        auction -= 20
    if quote.gap_percent < -5:
        auction -= 20

    liquidity = (
        50 * logarithmic_score(average_amount, 50_000_000, 1_000_000_000) / 100
        + 30 * logarithmic_score(quote.float_market_cap, 1_000_000_000, 20_000_000_000) / 100
        + 20 * range_score(quote.turnover, 0, 0.5, 8, 30) / 100
    )

    rank_values = [101 - rank for rank in ranks.values()]
    heat = (mean(rank_values) if rank_values else 0.0) + (10 if len(ranks) == 2 else 0)

    sector, sector_summary = _sector_score(quote, industry, peers, concept_peers)
    scores = {
        "竞价量价": round(clamp(auction), 2),
        "板块效应": round(clamp(sector), 2),
        "近期走势": round(clamp(trend), 2),
        "流动性": round(clamp(liquidity), 2),
        "市场热度": round(clamp(heat), 2),
    }
    total = (
        scores["竞价量价"] * 0.30
        + scores["板块效应"] * 0.25
        + scores["近期走势"] * 0.20
        + scores["流动性"] * 0.15
        + scores["市场热度"] * 0.10
    )
    linked = sorted({peer.name for peer in (*peers, *concept_peers) if peer.code != quote.code})[:5]
    participation, abandonment = _trading_conditions(quote, industry)
    return Candidate(
        quote=quote,
        history=history,
        ranks=ranks,
        concepts=concepts,
        scores=scores,
        total_score=round(total, 2),
        sector_summary=sector_summary,
        linked_stocks=linked,
        participation=participation,
        abandonment=abandonment,
    )


def _index_return(history: list[Bar], quote: Quote) -> float:
    previous = completed_bars(history, quote)
    if len(previous) < 5:
        return 0.0
    current = (
        history[-1].close
        if history and history[-1].date == quote.timestamp.date()
        else previous[-1].close
    )
    return (current / previous[-5].close - 1) * 100


def _sector_score(
    quote: Quote,
    industry: IndustryStats | None,
    peers: list[Quote],
    concept_peers: list[Quote],
) -> tuple[float, str]:
    if industry is None or industry.total == 0:
        return 0.0, f"{quote.industry}：行业数据缺失或无法匹配"
    breadth = industry.advancing / industry.total * 100
    industry_score = range_score(industry.change_percent, -5, 0, 3, 8)
    peer_change = mean(peer.gap_percent for peer in peers) if peers else -5.0
    peer_score = range_score(peer_change, -5, 0, 3, 10)
    concept_change = mean(peer.gap_percent for peer in concept_peers) if concept_peers else -5.0
    concept_score = range_score(concept_change, -5, 0, 3, 10)
    score = industry_score * 0.45 + breadth * 0.30 + peer_score * 0.15 + concept_score * 0.10
    summary = (
        f"{industry.name} {industry.change_percent:+.2f}%，"
        f"上涨/下跌/平盘 {industry.advancing}/{industry.declining}/{industry.unchanged}；"
        f"人气池同行业 {len(peers)} 只，概念联动 {len(concept_peers)} 只；"
        f"来源：{industry.source}"
    )
    return score, summary


def _trading_conditions(
    quote: Quote, industry: IndustryStats | None
) -> tuple[list[str], list[str]]:
    support = (
        max(quote.previous_close, quote.price * 0.98)
        if quote.gap_percent >= 0
        else quote.price * 0.98
    )
    upper = min(quote.price * 1.02, quote.limit_up - 0.01)
    industry_floor = max(0.0, (industry.change_percent if industry else 0.0) - 1.0)
    participation = [
        f"价格不高于 {upper:.2f} 元，且回踩不破 {support:.2f} 元后才列入观察",
        f"{quote.industry}涨幅维持在 {industry_floor:.2f}% 以上，至少 2 只联动股保持上涨",
        "开盘后量能持续且买卖盘口未明显恶化；以上条件需同时满足",
    ]
    abandonment = [
        f"跌破 {support:.2f} 元，或价格超过 {upper:.2f} 元后不再追价",
        "所属行业转跌、联动股快速减少，或出现放量冲高回落",
        "实时行情无法复核、数据时间过期或关键行情源出现明显冲突",
    ]
    return participation, abandonment
