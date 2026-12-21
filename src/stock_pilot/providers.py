import asyncio
import json
import random
import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime
from statistics import mean
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .config import Settings
from .models import Bar, IndustryStats, Quote, RankEntry

SHANGHAI = ZoneInfo("Asia/Shanghai")
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


class DataSourceError(RuntimeError):
    pass


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return default if value in (None, "", "-") else float(value)
    except (TypeError, ValueError):
        return default


def _chunks(values: list[str], size: int) -> Iterable[list[str]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def _normalize_industry(name: str) -> str:
    return name.replace("Ⅰ", "").replace("Ⅱ", "").replace("Ⅲ", "").strip()


class MarketDataProvider:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.history_source = "eastmoney"
        self._pace_lock = asyncio.Lock()
        self._next_pace_at = 0.0
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.request_timeout_seconds),
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
            headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
            follow_redirects=True,
        )

    async def __aenter__(self) -> "MarketDataProvider":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.client.aclose()

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        last_error: Exception | None = None
        for attempt in range(self.settings.request_retries + 1):
            try:
                await self._pace(url)
                response = await self.client.request(method, url, **kwargs)
                if response.status_code == 429 or response.status_code >= 500:
                    raise httpx.HTTPStatusError(
                        f"HTTP {response.status_code}", request=response.request, response=response
                    )
                response.raise_for_status()
                return response
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                if attempt >= self.settings.request_retries:
                    break
                await asyncio.sleep((0.25 * 2**attempt) + random.random() * 0.1)
        raise DataSourceError(f"请求失败 {url}: {last_error}") from last_error

    async def _pace(self, url: str) -> None:
        """东方财富对短时间大量请求会直接断连，按固定间隔错开发送。"""
        if "eastmoney.com" not in url:
            return
        async with self._pace_lock:
            now = asyncio.get_running_loop().time()
            delay = self._next_pace_at - now
            wait_until = max(now, self._next_pace_at) + 0.08
            self._next_pace_at = wait_until
        if delay > 0:
            await asyncio.sleep(delay)

    async def _json(self, url: str, method: str = "GET", **kwargs: Any) -> dict[str, Any]:
        try:
            payload = (await self._request(method, url, **kwargs)).json()
        except (ValueError, TypeError) as exc:
            raise DataSourceError(f"数据源返回非 JSON: {url}") from exc
        if not isinstance(payload, dict):
            raise DataSourceError(f"数据源响应格式错误: {url}")
        return payload

    async def eastmoney_ranks(self) -> list[RankEntry]:
        payload = await self._json(
            "https://emappdata.eastmoney.com/stockrank/getAllCurrentList",
            method="POST",
            json={
                "appId": "appId01",
                "globalId": "786e4c21-70dc-435a-93bb-38",
                "marketType": "",
                "pageNo": 1,
                "pageSize": self.settings.rank_size,
            },
            headers={"Content-Type": "application/json"},
        )
        rows = payload.get("data")
        if payload.get("status") != 0 or not isinstance(rows, list):
            raise DataSourceError(f"东方财富人气榜异常: {payload.get('message')}")
        result = [
            RankEntry(
                code=re.sub(r"^(SH|SZ)", "", row["sc"]),
                name="",
                rank=int(row["rk"]),
                source="东方财富",
            )
            for row in rows
            if re.fullmatch(r"(SH|SZ)\d{6}", str(row.get("sc", "")))
        ]
        self._require_complete_ranks("东方财富", result)
        return sorted(result, key=lambda item: item.rank)

    async def tonghuashun_ranks(self) -> list[RankEntry]:
        payload = await self._json(
            "https://dq.10jqka.com.cn/fuyao/hot_list_data/out/hot_list/v1/stock",
            params={"stock_type": "a", "type": "hour", "list_type": "normal"},
            headers={"Referer": "https://eq.10jqka.com.cn/"},
        )
        rows = payload.get("data", {}).get("stock_list")
        if payload.get("status_code") != 0 or not isinstance(rows, list):
            raise DataSourceError(f"同花顺人气榜异常: {payload.get('status_msg')}")
        result = [
            RankEntry(
                code=str(row["code"]),
                name=str(row.get("name", "")),
                rank=int(row["order"]),
                source="同花顺",
                concepts=tuple((row.get("tag") or {}).get("concept_tag") or ()),
                change=_number(row.get("rise_and_fall")),
            )
            for row in rows
        ]
        self._require_complete_ranks("同花顺", result)
        return sorted(result, key=lambda item: item.rank)

    def _require_complete_ranks(self, source: str, rows: list[RankEntry]) -> None:
        codes = {row.code for row in rows}
        if len(rows) < self.settings.rank_size or len(codes) < self.settings.rank_size:
            raise DataSourceError(
                f"{source}人气榜不完整: 期望 {self.settings.rank_size} 条，实际 {len(codes)} 只"
            )

    async def fetch_quotes(self, codes: list[str]) -> dict[str, Quote]:
        batches = list(_chunks(codes, self.settings.quote_batch_size))
        tasks = [self._fetch_quote_batch(batch) for batch in batches]
        quotes: dict[str, Quote] = {}
        for batch_result in await asyncio.gather(*tasks):
            quotes.update(batch_result)
        return quotes

    async def _fetch_quote_batch(self, codes: list[str]) -> dict[str, Quote]:
        secids = [self._secid(code) for code in codes]
        symbols = [self._tencent_symbol(code) for code in codes]
        east_task = self._json(
            "https://push2.eastmoney.com/api/qt/ulist.np/get",
            params={
                "secids": ",".join(secids),
                "fltt": 2,
                "fields": ("f2,f3,f5,f6,f8,f10,f12,f14,f15,f16,f17,f18,f20,f21,f26,f100,f124"),
            },
        )
        tencent_task = self._request(
            "GET",
            "https://qt.gtimg.cn/q=" + ",".join(symbols),
            headers={"Referer": "https://gu.qq.com/"},
        )
        east_payload, tencent_response = await asyncio.gather(east_task, tencent_task)
        east_rows = (east_payload.get("data") or {}).get("diff") or []
        tencent_rows = self._parse_tencent(tencent_response.content)
        result: dict[str, Quote] = {}
        for row in east_rows:
            code = str(row.get("f12", ""))
            if code not in codes:
                continue
            secondary = tencent_rows.get(code)
            quote = self._merge_quote(row, secondary)
            result[code] = quote
        return result

    def _merge_quote(self, row: dict[str, Any], secondary: dict[str, Any] | None) -> Quote:
        code = str(row["f12"])
        primary_time = datetime.fromtimestamp(int(row.get("f124", 0)), SHANGHAI)
        errors: list[str] = []
        if secondary is None:
            errors.append("缺少腾讯交叉验证行情")
            secondary = {}
        price = _number(row.get("f2"))
        previous_close = _number(row.get("f18"))
        open_price = _number(row.get("f17"))
        if secondary:
            for field, primary_value, key in (
                ("最新价", price, "price"),
                ("昨收", previous_close, "previous_close"),
                ("今开", open_price, "open"),
            ):
                secondary_value = _number(secondary.get(key))
                tolerance = max(0.011, primary_value * 0.002)
                if primary_value <= 0 or abs(primary_value - secondary_value) > tolerance:
                    errors.append(f"{field}交叉验证不一致")
        source_times = {"东方财富": primary_time}
        if secondary.get("timestamp"):
            source_times["腾讯"] = secondary["timestamp"]
        listing_raw = str(row.get("f26") or "")
        listing_date = None
        if re.fullmatch(r"\d{8}", listing_raw):
            listing_date = datetime.strptime(listing_raw, "%Y%m%d").date()
        return Quote(
            code=code,
            name=str(secondary.get("name") or row.get("f14") or code),
            price=price,
            previous_close=previous_close,
            open=open_price,
            high=_number(row.get("f15")),
            low=_number(row.get("f16")),
            volume=_number(row.get("f5")) * 100,
            amount=_number(row.get("f6")),
            turnover=_number(row.get("f8")),
            volume_ratio=_number(row.get("f10")),
            float_market_cap=_number(row.get("f21")),
            listing_date=listing_date,
            timestamp=max(source_times.values()),
            industry=str(row.get("f100") or "未知行业"),
            limit_up=_number(secondary.get("limit_up"), round(previous_close * 1.1 + 1e-8, 2)),
            limit_down=_number(secondary.get("limit_down"), round(previous_close * 0.9 + 1e-8, 2)),
            bid1_price=_number(secondary.get("bid1_price")),
            bid1_volume=_number(secondary.get("bid1_volume")) * 100,
            ask1_price=_number(secondary.get("ask1_price")),
            ask1_volume=_number(secondary.get("ask1_volume")) * 100,
            source_times=source_times,
            verification_errors=errors,
        )

    async def fetch_auction_snapshots(self, codes: list[str]) -> dict[str, Quote]:
        """用最近交易日分时首笔（即集合竞价成交）还原竞价行情。"""
        basics = await self.fetch_quotes(codes)
        semaphore = asyncio.Semaphore(10)

        async def fetch(code: str) -> Quote | None:
            basic = basics.get(code)
            if basic is None:
                return None
            symbol = self._tencent_symbol(code)
            east_task = self._json(
                "https://push2his.eastmoney.com/api/qt/stock/trends2/get",
                params={
                    "secid": self._secid(code),
                    "fields1": "f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13",
                    "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
                    "iscr": 0,
                    "ndays": 1,
                },
            )
            tencent_task = self._request(
                "GET",
                "https://web.ifzq.gtimg.cn/appstock/app/minute/query",
                params={"code": symbol},
            )
            async with semaphore:
                east_payload, tencent_response = await asyncio.gather(
                    east_task, tencent_task, return_exceptions=True
                )
            if isinstance(east_payload, BaseException) or isinstance(
                tencent_response, BaseException
            ):
                return None
            try:
                tencent_payload = tencent_response.json()
            except ValueError:
                return None
            return self._merge_auction(basic, symbol, east_payload, tencent_payload)

        snapshots = await asyncio.gather(*(fetch(code) for code in codes))
        return {quote.code: quote for quote in snapshots if quote is not None}

    def _merge_auction(
        self,
        basic: Quote,
        symbol: str,
        east_payload: dict[str, Any],
        tencent_payload: dict[str, Any],
    ) -> Quote | None:
        data = east_payload.get("data") or {}
        trends = data.get("trends") or []
        if not trends:
            return None
        fields = trends[0].split(",")
        try:
            stamp = datetime.strptime(fields[0], "%Y-%m-%d %H:%M").replace(tzinfo=SHANGHAI)
        except ValueError:
            return None
        if stamp.strftime("%H:%M") not in ("09:25", "09:30"):
            return None
        price = _number(fields[1])
        volume = _number(fields[5]) * 100
        amount = _number(fields[6])
        previous_close = _number(data.get("preClose"))
        errors: list[str] = []
        node = (tencent_payload.get("data") or {}).get(symbol) or {}
        rows = (node.get("data") or {}).get("data") or []
        if not rows:
            errors.append("缺少腾讯分时交叉验证")
        else:
            secondary = rows[0].split()
            checks = (
                ("竞价价", price, _number(secondary[1]), 0.011),
                ("竞价成交量", volume, _number(secondary[2]) * 100, volume * 0.01 + 1),
                ("竞价成交额", amount, _number(secondary[3]), amount * 0.01 + 1),
            )
            for label, mine, theirs, tolerance in checks:
                if mine <= 0 or abs(mine - theirs) > tolerance:
                    errors.append(f"{label}交叉验证不一致")
        if previous_close <= 0 or abs(previous_close - basic.previous_close) > 0.011:
            errors.append("昨收交叉验证不一致")
        float_shares = basic.float_market_cap / basic.price if basic.price > 0 else 0
        return Quote(
            code=basic.code,
            name=basic.name,
            price=price,
            previous_close=previous_close,
            open=price,
            high=price,
            low=price,
            volume=volume,
            amount=amount,
            turnover=volume / float_shares * 100 if float_shares > 0 else 0.0,
            volume_ratio=0.0,
            float_market_cap=basic.float_market_cap,
            listing_date=basic.listing_date,
            timestamp=stamp,
            industry=basic.industry,
            limit_up=basic.limit_up,
            limit_down=basic.limit_down,
            bid1_price=0.0,
            bid1_volume=0.0,
            ask1_price=0.0,
            ask1_volume=0.0,
            source_times={"东方财富分时": stamp, "腾讯分时": stamp},
            verification_errors=errors,
        )

    @staticmethod
    def _parse_tencent(content: bytes) -> dict[str, dict[str, Any]]:
        text = content.decode("gb18030", errors="replace")
        result: dict[str, dict[str, Any]] = {}
        for match in re.finditer(r'v_(?:sh|sz)(\d{6})="([^"]+)"', text):
            code, raw = match.groups()
            fields = raw.split("~")
            if len(fields) < 49:
                continue
            try:
                timestamp = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=SHANGHAI)
            except ValueError:
                continue
            result[code] = {
                "name": fields[1],
                "price": _number(fields[3]),
                "previous_close": _number(fields[4]),
                "open": _number(fields[5]),
                "timestamp": timestamp,
                "bid1_price": _number(fields[9]),
                "bid1_volume": _number(fields[10]),
                "ask1_price": _number(fields[19]),
                "ask1_volume": _number(fields[20]),
                "limit_up": _number(fields[47]),
                "limit_down": _number(fields[48]),
            }
        return result

    async def fetch_industries(self, auction: bool = False) -> dict[str, IndustryStats]:
        try:
            return await self._fetch_eastmoney_industries(auction)
        except DataSourceError:
            return await self._fetch_tonghuashun_industries()

    async def _fetch_eastmoney_industries(self, auction: bool = False) -> dict[str, IndustryStats]:
        first_page = await self._fetch_market_page(1)
        first_rows = (first_page.get("data") or {}).get("diff") or []
        total = int(_number((first_page.get("data") or {}).get("total")))
        if not first_rows or total <= 0:
            raise DataSourceError("全市场行业行情为空")
        semaphore = asyncio.Semaphore(8)

        async def fetch_page(page: int) -> list[dict[str, Any]]:
            async with semaphore:
                payload = await self._fetch_market_page(page)
            return (payload.get("data") or {}).get("diff") or []

        page_count = (total + 99) // 100
        remaining = await asyncio.gather(
            *(fetch_page(page) for page in range(2, page_count + 1)), return_exceptions=True
        )
        if any(isinstance(page, Exception) for page in remaining):
            raise DataSourceError("全市场分页行情不完整")
        rows = [*first_rows, *(row for page in remaining for row in page)]
        groups: dict[str, list[float]] = defaultdict(list)
        source = "东方财富全市场快照（开盘价口径）" if auction else "东方财富全市场快照"

        def change_of(row: dict[str, Any]) -> float | None:
            if not auction:
                return _number(row.get("f3")) if row.get("f3") not in (None, "", "-") else None
            opening, previous = _number(row.get("f17")), _number(row.get("f18"))
            if opening <= 0 or previous <= 0:
                return None
            return (opening / previous - 1) * 100

        for row in rows:
            industry = _normalize_industry(str(row.get("f100") or ""))
            change = change_of(row)
            if industry and change is not None:
                groups[industry].append(change)
        if not groups:
            raise DataSourceError("全市场行业聚合结果为空")
        result = {}
        for industry, changes in groups.items():
            result[industry] = IndustryStats(
                name=industry,
                change_percent=round(mean(changes), 4),
                advancing=sum(change > 0 for change in changes),
                declining=sum(change < 0 for change in changes),
                unchanged=sum(change == 0 for change in changes),
                source=source,
            )
        return result

    async def _fetch_tonghuashun_industries(self) -> dict[str, IndustryStats]:
        payload = await self._json(
            "https://dq.10jqka.com.cn/fuyao/hot_list_data/out/hot_list/v1/plate",
            params={"type": "industry"},
        )
        rows = payload.get("data", {}).get("plate_list") or []
        if payload.get("status_code") != 0 or not rows:
            raise DataSourceError("东方财富与同花顺行业数据均不可用")
        semaphore = asyncio.Semaphore(6)

        async def fetch(row: dict[str, Any]) -> IndustryStats:
            async with semaphore:
                code = str(row["code"])
                response = await self._request(
                    "GET",
                    f"https://d.10jqka.com.cn/v2/blockrank/{code}/8/d3000.js",
                    headers={"Referer": "https://q.10jqka.com.cn/"},
                )
            text = response.content.decode("utf-8", errors="strict")
            start, end = text.find("{"), text.rfind(")")
            if start < 0 or end <= start:
                raise DataSourceError(f"同花顺行业成分格式异常: {code}")
            data = json.loads(text[start:end])
            members = data.get("items") or []
            changes = [
                _number(member.get("199112"))
                for member in members
                if member.get("199112") not in (None, "")
            ]
            if not changes:
                raise DataSourceError(f"同花顺行业成分为空: {code}")
            block = data.get("block") or {}
            return IndustryStats(
                name=str(row.get("name") or block.get("name") or code),
                change_percent=_number(block.get("199112"), _number(row.get("rise_and_fall"))),
                advancing=sum(change > 0 for change in changes),
                declining=sum(change < 0 for change in changes),
                unchanged=sum(change == 0 for change in changes),
                source="同花顺热门行业前20及全成分股",
            )

        stats = await asyncio.gather(*(fetch(row) for row in rows))
        return {_normalize_industry(item.name): item for item in stats}

    async def _fetch_market_page(self, page: int) -> dict[str, Any]:
        return await self._json(
            "https://push2.eastmoney.com/api/qt/clist/get",
            params={
                "pn": page,
                "pz": 100,
                "po": 1,
                "np": 1,
                "fltt": 2,
                "invt": 2,
                "fid": "f3",
                "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23",
                "fields": "f12,f14,f3,f17,f18,f100",
            },
        )

    async def fetch_history(self, code: str, limit: int = 35) -> list[Bar]:
        return await self._fetch_history(self._secid(code), limit)

    async def fetch_index_history(self, limit: int = 35) -> list[Bar]:
        return await self._fetch_history("1.000001", limit)

    async def _fetch_history(self, secid: str, limit: int) -> list[Bar]:
        if self.history_source != "eastmoney":
            return await self._tencent_history(secid, limit)
        try:
            return await self._eastmoney_history(secid, limit)
        except DataSourceError:
            self.history_source = "tencent"
            return await self._tencent_history(secid, limit)

    async def _tencent_history(self, secid: str, limit: int) -> list[Bar]:
        market, code = secid.split(".")
        symbol = f"{'sh' if market == '1' else 'sz'}{code}"
        payload = await self._json(
            "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
            params={"param": f"{symbol},day,,,{limit},qfq"},
        )
        node = (payload.get("data") or {}).get(symbol) or {}
        rows = node.get("qfqday") or node.get("day") or []
        if not rows:
            raise DataSourceError(f"腾讯历史行情为空: {symbol}")
        bars: list[Bar] = []
        for values in rows:
            if len(values) < 6:
                continue
            opening, close, high, low = (float(values[index]) for index in range(1, 5))
            volume = float(values[5]) * 100
            average_price = (opening + close + high + low) / 4
            change = (close / bars[-1].close - 1) * 100 if bars else 0.0
            bars.append(
                Bar(
                    date=date.fromisoformat(values[0]),
                    open=opening,
                    close=close,
                    high=high,
                    low=low,
                    volume=volume,
                    amount=volume * average_price,
                    change_percent=change,
                    turnover=0.0,
                )
            )
        if not bars:
            raise DataSourceError(f"腾讯历史行情格式异常: {symbol}")
        return bars

    async def _eastmoney_history(self, secid: str, limit: int) -> list[Bar]:
        payload = await self._json(
            "https://push2his.eastmoney.com/api/qt/stock/kline/get",
            params={
                "secid": secid,
                "klt": 101,
                "fqt": 1,
                "lmt": limit,
                "end": 20500101,
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
            },
        )
        rows = (payload.get("data") or {}).get("klines") or []
        if not rows:
            raise DataSourceError(f"历史行情为空: {secid}")
        bars = []
        for raw in rows:
            values = raw.split(",")
            if len(values) != 11:
                continue
            bars.append(
                Bar(
                    date=date.fromisoformat(values[0]),
                    open=_number(values[1]),
                    close=_number(values[2]),
                    high=_number(values[3]),
                    low=_number(values[4]),
                    volume=_number(values[5]) * 100,
                    amount=_number(values[6]),
                    change_percent=_number(values[8]),
                    turnover=_number(values[10]),
                )
            )
        return bars

    @staticmethod
    def _secid(code: str) -> str:
        return f"{'1' if code.startswith('6') else '0'}.{code}"

    @staticmethod
    def _tencent_symbol(code: str) -> str:
        return f"{'sh' if code.startswith('6') else 'sz'}{code}"
