from html import escape

from .models import Candidate, ScreeningResult


def render_text(result: ScreeningResult) -> str:
    mode_label = "竞价自动" if result.mode == "auto" else "盘中实时"
    lines = [
        f"A 股人气选股｜{result.trade_date.isoformat()}｜{mode_label}",
        f"执行时间：{result.started_at:%Y-%m-%d %H:%M:%S %Z}",
        f"耗时：{(result.finished_at - result.started_at).total_seconds():.2f} 秒",
        f"榜单获取时间：{result.started_at:%H:%M:%S}（榜单源未提供生成时间）",
        "规则：双人气榜前100并集、沪深主板、最新有效价格严格小于50元",
        "评分：竞价量价30% + 板块效应25% + 近期走势20% + 流动性15% + 热度10%",
        "",
    ]
    if result.skipped_reason:
        lines.append(f"已跳过：{result.skipped_reason}")
        return "\n".join(lines)
    if result.fatal_error:
        lines.extend(
            [
                _no_advice(result.mode),
                f"原因：{result.fatal_error}",
                "本次数据不完整，未生成选股排名。",
            ]
        )
        return "\n".join(lines)
    if not result.primary:
        lines.append(_no_advice(result.mode))
    for index, candidate in enumerate(result.candidates):
        label = "首选" if index == 0 else f"备选 {index}"
        lines.extend(_candidate_lines(label, candidate, result.mode))
    if result.warnings:
        lines.extend(["", "数据警示：", *(f"- {item}" for item in result.warnings)])
    if result.exclusions:
        lines.extend(
            [
                "",
                "过滤统计："
                + "；".join(f"{key} {value} 只" for key, value in result.exclusions.items()),
            ]
        )
    if result.candidates:
        lines.extend(
            [
                "",
                "数据验证：入选股票的最新价、昨收、今开已由东方财富与腾讯交叉验证；榜单来自东方财富和同花顺。",
                "参与条件仅为观察触发条件，不是无条件买入指令；任一放弃条件出现即取消观察。",
            ]
        )
    lines.extend(["", "风险提示：本结果仅为量化研究，不构成收益承诺或个性化投资建议。"])
    return "\n".join(lines)


def _candidate_lines(label: str, candidate: Candidate, mode: str) -> list[str]:
    quote = candidate.quote
    ranks = "、".join(f"{source}第{rank}名" for source, rank in candidate.ranks.items())
    times = "、".join(f"{source} {stamp:%H:%M:%S}" for source, stamp in quote.source_times.items())
    amount_label = "盘中累计成交额" if mode == "manual" else "竞价成交额"
    amount_text = f"{amount_label} {quote.amount / 10000:.2f} 万元"
    volume_text = f"成交量 {quote.volume / 10000:.2f} 万股"
    concept_text = "、".join(candidate.concepts) if candidate.concepts else "同花顺未提供概念标签"
    linked_text = (
        "、".join(candidate.linked_stocks) if candidate.linked_stocks else "人气池内暂无有效联动股"
    )
    strengths = sorted(candidate.scores.items(), key=lambda item: item[1], reverse=True)[:2]
    reason = "、".join(f"{name} {score:.2f} 分" for name, score in strengths)
    lines = [
        "",
        f"【{label}】{quote.name}（{quote.code}）｜综合 {candidate.total_score:.2f} 分",
        f"分项：{'；'.join(f'{key} {value:.2f}' for key, value in candidate.scores.items())}",
        f"入选理由：{reason}，且全部硬性门槛与双源行情验证通过",
        f"热度：{ranks}",
        (
            f"行情：现价 {quote.price:.2f} 元，涨幅 {quote.gap_percent:+.2f}%，"
            f"今开 {quote.open:.2f}，昨收 {quote.previous_close:.2f}，"
            f"涨停/跌停 {quote.limit_up:.2f}/{quote.limit_down:.2f}"
        ),
        (
            f"{amount_text}，{volume_text}，"
            f"量比 {quote.volume_ratio:.2f}，换手率 {quote.turnover:.2f}%"
        ),
        (
            f"盘口：买一 {quote.bid1_price:.2f} 元/{quote.bid1_volume / 10000:.2f} 万股，"
            f"卖一 {quote.ask1_price:.2f} 元/{quote.ask1_volume / 10000:.2f} 万股"
        ),
        f"行情时间：{times}",
        f"板块：{candidate.sector_summary}",
        f"概念：{concept_text}",
        f"联动股：{linked_text}",
        "参与条件：",
        *(f"  {index}. {text}" for index, text in enumerate(candidate.participation, 1)),
        "放弃条件：",
        *(f"  {index}. {text}" for index, text in enumerate(candidate.abandonment, 1)),
    ]
    return lines


def render_html(result: ScreeningResult) -> str:
    text = escape(render_text(result))
    color = "#b42318" if not result.primary else "#175cd3"
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>A 股人气选股</title></head>
<body style="margin:0;background:#f5f7fb;color:#182230;
font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif">
<main style="max-width:860px;margin:24px auto;background:white;
border:1px solid #e4e7ec;border-top:4px solid {color};border-radius:12px;padding:24px">
<pre style="white-space:pre-wrap;word-break:break-word;margin:0;
font:14px/1.75 -apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif"
>{text}</pre>
</main></body></html>"""


def _no_advice(mode: str) -> str:
    return "今天不建议开盘追入" if mode == "auto" else "当前不建议追入"
