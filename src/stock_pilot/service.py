import asyncio
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import date, datetime, time
from statistics import mean

import chinese_calendar

from .config import Settings
from .models import Candidate, Quote, RankEntry, ScreeningResult
from .providers import SHANGHAI, DataSourceError, MarketDataProvider
from .scoring import completed_bars, score_stock

MAIN_BOARD_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003")
MODES = ("auto", "manual", "review", "replay")


class StockPilot:
    def __init__(
        self, settings: Settings | None = None, clock: Callable[[], datetime] | None = None
    ) -> None:
        self.settings = settings or Settings()
        self.clock = clock or (lambda: datetime.now(SHANGHAI))

    async def screen(self, mode: str = "manual") -> ScreeningResult:
        if mode not in MODES:
            raise ValueError(f"mode 必须是 {'、'.join(MODES)}")
        started_at = self.clock()
        result = ScreeningResult(
            mode=mode,
            started_at=started_at,
            finished_at=started_at,
            trade_date=started_at.date(),
            primary=None,
            alternatives=[],
        )
        try:
            if mode == "auto":
                if started_at.time() < time(9, 25):
                    result.fatal_error = "集合竞价尚未结束"
                    return result
                if started_at.time() > self.settings.auto_latest_quote_time:
                    result.fatal_error = "任务触发晚于 09:29:30，不将延迟结果冒充竞价选股"
                    return result
                if started_at.weekday() >= 5 or chinese_calendar.is_holiday(started_at.date()):
                    result.skipped_reason = "周末或法定节假日休市"
                    return result
            if mode == "review":
                if started_at.time() < self.settings.review_earliest_time:
                    result.fatal_error = "收盘复盘需在 15:00 收盘后执行，不使用盘中数据回算"
                    return result
                if started_at.weekday() >= 5 or chinese_calendar.is_holiday(started_at.date()):
                    result.skipped_reason = "周末或法定节假日休市"
                    return result
            async with MarketDataProvider(self.settings) as provider:
                east, ths, index_history, industries = await asyncio.gather(
                    provider.eastmoney_ranks(),
                    provider.tonghuashun_ranks(),
                    provider.fetch_index_history(),
                    provider.fetch_industries(auction=mode == "replay"),
                )
                if any("热门行业前20" in stats.source for stats in industries.values()):
                    result.warnings.append(
                        "东方财富全市场行业数据不可用，板块评分已降级为同花顺热门行业前20；"
                        "覆盖之外的股票不参与排名"
                        + ("，且回放时使用的是收盘涨跌而非竞价涨跌" if mode == "replay" else "")
                    )
                if mode != "replay" and (
                    not index_history or index_history[-1].date != started_at.date()
                ):
                    if mode == "auto":
                        result.fatal_error = "交易日指数行情尚未发布，无法确认当日数据"
                    elif mode == "review":
                        result.fatal_error = "交易日收盘行情尚未发布，无法进行收盘复盘"
                    else:
                        result.skipped_reason = "非 A 股交易日或当日行情尚未发布"
                    return result
                if not index_history:
                    result.skipped_reason = "指数行情为空，无法确定最近交易日"
                    return result
                result.trade_date = index_history[-1].date
                if provider.history_source == "tencent":
                    result.warnings.append(
                        "东方财富历史行情不可用，已改用腾讯日线；历史成交额为按当日均价的估算值"
                    )
                if mode == "replay":
                    result.warnings.append(
                        f"回放日期 {result.trade_date.isoformat()}：竞价行情取自分时首笔，"
                        "人气榜排名为当前排名而非当日早盘排名"
                    )

                ranks, names, concepts = self._merge_universe(east, ths)
                result.universe_size = len(ranks)
                main_codes = [code for code in ranks if code.startswith(MAIN_BOARD_PREFIXES)]
                result.exclusions["非沪深主板"] = len(ranks) - len(main_codes)
                if mode == "replay":
                    quotes = await provider.fetch_auction_snapshots(main_codes)
                    eligible = self._replay_filter(quotes, main_codes, result.trade_date, result)
                else:
                    quotes = await provider.fetch_quotes(main_codes)
                    eligible = self._prefilter(quotes, main_codes, started_at, mode, result)
                if not eligible:
                    result.warnings.append("行情过滤后无合格标的")
                    return result

                histories = await self._fetch_histories(provider, list(eligible))
                candidates: list[Candidate] = []
                peer_by_industry: dict[str, list[Quote]] = defaultdict(list)
                for quote in eligible.values():
                    peer_by_industry[quote.industry].append(quote)
                for code, quote in eligible.items():
                    history = histories.get(code)
                    if isinstance(history, Exception) or not history:
                        self._exclude(result, "历史行情缺失")
                        continue
                    previous = completed_bars(history, quote)
                    if len(previous) < self.settings.min_history_days:
                        self._exclude(result, "历史数据不足")
                        continue
                    average_amount = mean(
                        bar.amount for bar in previous[-self.settings.min_history_days :]
                    )
                    if average_amount < self.settings.min_average_amount_20d:
                        self._exclude(result, "20日流动性不足")
                        continue
                    if mode == "replay":
                        per_minute = mean(bar.volume for bar in previous[-5:]) / 240
                        quote.volume_ratio = quote.volume / per_minute if per_minute > 0 else 0.0
                    industry = industries.get(_normalize_industry(quote.industry))
                    if industry is None:
                        self._exclude(result, "行业数据未覆盖或无法匹配")
                        continue
                    concept_peers = [
                        other
                        for other_code, other in eligible.items()
                        if other_code != code and set(concepts[code]) & set(concepts[other_code])
                    ]
                    candidate = score_stock(
                        quote=quote,
                        history=history,
                        ranks=ranks[code],
                        concepts=concepts[code],
                        industry=industry,
                        peers=peer_by_industry[quote.industry],
                        concept_peers=concept_peers,
                        index_history=index_history,
                        intraday=mode == "review"
                        or (mode == "manual" and started_at.time() >= time(9, 30)),
                    )
                    rejection = self._score_rejection(candidate)
                    if rejection:
                        self._exclude(result, rejection)
                        result.rejected.append(
                            (
                                candidate.total_score,
                                f"{quote.name}（{quote.code}）",
                                rejection,
                                dict(candidate.scores),
                            )
                        )
                        continue
                    candidates.append(candidate)
                candidates.sort(key=lambda item: item.total_score, reverse=True)
                if candidates:
                    result.primary = candidates[0]
                    result.alternatives = candidates[1:3]
                result.exclusions = {
                    key: value for key, value in result.exclusions.items() if value > 0
                }
        except (DataSourceError, TimeoutError) as exc:
            result.fatal_error = str(exc)
        finally:
            result.finished_at = self.clock()
        return result

    def _prefilter(
        self,
        quotes: dict[str, Quote],
        codes: list[str],
        now: datetime,
        mode: str,
        result: ScreeningResult,
    ) -> dict[str, Quote]:
        eligible: dict[str, Quote] = {}
        validation_warnings = []
        for code in codes:
            quote = quotes.get(code)
            if quote is None:
                self._exclude(result, "行情缺失")
                continue
            reason = self._quote_rejection(quote, now, mode)
            if reason:
                self._exclude(result, reason)
                if reason == "交叉验证失败":
                    validation_warnings.append(
                        f"{code} {quote.name}: {'；'.join(quote.verification_errors)}"
                    )
                continue
            eligible[code] = quote
        if validation_warnings:
            result.warnings.extend(validation_warnings[:10])
            if len(validation_warnings) > 10:
                result.warnings.append(f"其余 {len(validation_warnings) - 10} 条验证异常未展开")
        return eligible

    def _replay_filter(
        self,
        quotes: dict[str, Quote],
        codes: list[str],
        trade_date: date,
        result: ScreeningResult,
    ) -> dict[str, Quote]:
        eligible: dict[str, Quote] = {}
        for code in codes:
            quote = quotes.get(code)
            if quote is None:
                self._exclude(result, "行情缺失")
                continue
            reason = self._basic_rejection(quote, trade_date)
            if reason is None and quote.open >= quote.limit_up - 0.001:
                reason = "一字涨停"
            if reason:
                self._exclude(result, reason)
                continue
            eligible[code] = quote
        return eligible

    def _quote_rejection(self, quote: Quote, now: datetime, mode: str) -> str | None:
        if quote.verification_errors:
            return "交叉验证失败"
        if mode == "auto" and any(
            stamp.time() < time(9, 25) for stamp in quote.source_times.values()
        ):
            return "竞价数据未更新"
        if mode == "review" and any(
            stamp.time() < time(14, 55) for stamp in quote.source_times.values()
        ):
            return "收盘行情未更新"
        if any(
            stamp.date() != now.date() or (now - stamp).total_seconds() < -30
            for stamp in quote.source_times.values()
        ) or any(
            abs((now - stamp).total_seconds()) > self._max_quote_age(mode)
            for stamp in quote.source_times.values()
        ):
            return "行情过期或时间异常"
        if len(quote.source_times) < 2:
            return "交叉验证失败"
        if (
            quote.price >= quote.limit_up - 0.001
            and quote.open >= quote.limit_up - 0.001
            and quote.bid1_price >= quote.limit_up - 0.001
            and quote.bid1_volume > 0
        ):
            return "涨停封单不可买"
        return self._basic_rejection(quote, now.date())

    def _basic_rejection(self, quote: Quote, trade_date: date) -> str | None:
        if quote.verification_errors:
            return "交叉验证失败"
        upper_name = quote.name.upper()
        if "ST" in upper_name or "退" in quote.name:
            return "ST或退市整理"
        if quote.price <= 0 or quote.previous_close <= 0:
            return "停牌或无效行情"
        if quote.price >= self.settings.max_price_exclusive:
            return "价格不低于50元"
        if (
            quote.listing_date
            and (trade_date - quote.listing_date).days < self.settings.min_listing_days
        ):
            return "上市时间不足"
        if quote.amount < self.settings.min_auction_amount:
            return "竞价成交额不足"
        if quote.amount <= 0 or quote.volume <= 0:
            return "停牌或流动性不足"
        if quote.float_market_cap < self.settings.min_float_market_cap:
            return "流通市值不足"
        return None

    def _max_quote_age(self, mode: str) -> int:
        if mode == "manual":
            return self.settings.manual_max_quote_age_seconds
        if mode == "review":
            return 12 * 60 * 60
        return 360

    def _score_rejection(self, candidate: Candidate) -> str | None:
        if candidate.total_score < self.settings.min_total_score:
            return "综合分不足"
        if candidate.scores["竞价量价"] < self.settings.min_auction_score:
            return "竞价评分不足"
        if candidate.scores["板块效应"] < self.settings.min_sector_score:
            return "板块效应不足"
        if len(candidate.linked_stocks) < 2:
            return "板块联动不足"
        quote = candidate.quote
        support = (
            max(quote.previous_close, quote.price * 0.98)
            if quote.gap_percent >= 0
            else quote.price * 0.98
        )
        upper = min(quote.price * 1.02, quote.limit_up - 0.01)
        if upper <= support:
            return "无有效参与区间"
        return None

    async def _fetch_histories(
        self, provider: MarketDataProvider, codes: list[str]
    ) -> dict[str, object]:
        semaphore = asyncio.Semaphore(self.settings.history_concurrency)

        async def fetch(code: str) -> object:
            async with semaphore:
                try:
                    return await provider.fetch_history(code)
                except DataSourceError as exc:
                    return exc

        return dict(zip(codes, await asyncio.gather(*(fetch(code) for code in codes)), strict=True))

    @staticmethod
    def _merge_universe(
        east: list[RankEntry], ths: list[RankEntry]
    ) -> tuple[dict[str, dict[str, int]], dict[str, str], dict[str, tuple[str, ...]]]:
        ranks: dict[str, dict[str, int]] = defaultdict(dict)
        names: dict[str, str] = {}
        concepts: dict[str, tuple[str, ...]] = defaultdict(tuple)
        for row in east:
            ranks[row.code]["东方财富"] = row.rank
        for row in ths:
            ranks[row.code]["同花顺"] = row.rank
            names[row.code] = row.name
            concepts[row.code] = row.concepts
        return ranks, names, concepts

    @staticmethod
    def _exclude(result: ScreeningResult, reason: str) -> None:
        counts = Counter(result.exclusions)
        counts[reason] += 1
        result.exclusions = dict(counts)


def _normalize_industry(name: str) -> str:
    return re.sub(r"[ⅠⅡⅢ]", "", name).strip()
