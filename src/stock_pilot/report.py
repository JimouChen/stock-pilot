from html import escape

from .models import Candidate, ScreeningResult

MODE_LABELS = {
    "auto": "竞价自动",
    "manual": "盘中实时",
    "review": "收盘复盘",
    "replay": "竞价回放",
}
PRICE_SCORE_LABELS = {
    "auto": "竞价量价",
    "manual": "竞价量价",
    "review": "当日量价",
    "replay": "竞价量价",
}
NO_PARTICIPATION_MODES = ("review", "replay")
NO_PARTICIPATION_NOTES = {
    "review": "复盘说明：以上为收盘数据回算结果，排名不代表次日可参与机会，"
    "故不输出参与条件与放弃条件。",
    "replay": "回放说明：以上为用当日竞价成交回放的结果，仅用于核对选股逻辑，"
    "不输出参与条件与放弃条件。",
}
RANK_LABELS = {"review": "复盘第 {n} 名", "replay": "回放第 {n} 名"}


def render_text(result: ScreeningResult) -> str:
    mode_label = MODE_LABELS[result.mode]
    price_label = PRICE_SCORE_LABELS[result.mode]
    lines = [
        f"A 股人气选股｜{result.trade_date.isoformat()}｜{mode_label}",
        f"执行时间：{result.started_at:%Y-%m-%d %H:%M:%S %Z}",
        f"耗时：{(result.finished_at - result.started_at).total_seconds():.2f} 秒",
        f"榜单获取时间：{result.started_at:%H:%M:%S}（榜单源未提供生成时间）",
        "规则：双人气榜前100并集、沪深主板、最新有效价格严格小于50元",
        f"评分：{price_label}30% + 板块效应25% + 近期走势20% + 流动性15% + 热度10%",
    ]
    if result.mode == "review":
        lines.append("口径：收盘后用全天数据回算，仅用于复盘，不附带参与条件或放弃条件")
    if result.mode == "replay":
        lines.append("口径：用最近交易日 9:25 竞价成交（分时首笔）回放早盘选股，仅供核对选股逻辑")
    lines.append("")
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
        label = RANK_LABELS.get(result.mode, "首选" if index == 0 else "备选 {n}")
        lines.extend(_candidate_lines(label.format(n=index + 1), candidate, result.mode))
    if result.warnings:
        lines.extend(["", "数据警示：", *(f"- {item}" for item in result.warnings)])
    if result.rejected:
        lines.extend(["", "评分未达标（按综合分排序，最多 8 只）："])
        for score, label, reason, scores in sorted(
            result.rejected, key=lambda item: item[0], reverse=True
        )[:8]:
            detail = "；".join(
                f"{PRICE_SCORE_LABELS[result.mode] if key == '竞价量价' else key} {value:.0f}"
                for key, value in scores.items()
            )
            lines.append(f"- {label} 综合 {score:.2f}，{reason}：{detail}")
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
                _advice_note(result.mode),
            ]
        )
    lines.extend(["", "风险提示：本结果仅为量化研究，不构成收益承诺或个性化投资建议。"])
    return "\n".join(lines)


def _candidate_lines(label: str, candidate: Candidate, mode: str) -> list[str]:
    quote = candidate.quote
    ranks = "、".join(f"{source}第{rank}名" for source, rank in candidate.ranks.items())
    times = "、".join(f"{source} {stamp:%H:%M:%S}" for source, stamp in quote.source_times.items())
    amount_labels = {
        "auto": "竞价成交额",
        "manual": "盘中累计成交额",
        "review": "全天成交额",
        "replay": "竞价成交额",
    }
    price_labels = {"auto": "现价", "manual": "现价", "review": "收盘价", "replay": "竞价价"}
    amount_text = f"{amount_labels[mode]} {quote.amount / 10000:.2f} 万元"
    volume_text = f"成交量 {quote.volume / 10000:.2f} 万股"
    price_label = price_labels[mode]
    score_items = [
        (PRICE_SCORE_LABELS[mode] if key == "竞价量价" else key, value)
        for key, value in candidate.scores.items()
    ]
    score_text = "；".join(f"{key} {value:.2f}" for key, value in score_items)
    concept_text = "、".join(candidate.concepts) if candidate.concepts else "同花顺未提供概念标签"
    linked_text = (
        "、".join(candidate.linked_stocks) if candidate.linked_stocks else "人气池内暂无有效联动股"
    )
    strengths = sorted(score_items, key=lambda item: item[1], reverse=True)[:2]
    reason = "、".join(f"{name} {score:.2f} 分" for name, score in strengths)
    lines = [
        "",
        f"【{label}】{quote.name}（{quote.code}）｜综合 {candidate.total_score:.2f} 分",
        f"分项：{score_text}",
        f"入选理由：{reason}，且全部硬性门槛与双源行情验证通过",
        f"热度：{ranks}",
        (
            f"行情：{price_label} {quote.price:.2f} 元，涨幅 {quote.gap_percent:+.2f}%，"
            f"今开 {quote.open:.2f}，昨收 {quote.previous_close:.2f}，"
            f"涨停/跌停 {quote.limit_up:.2f}/{quote.limit_down:.2f}"
        ),
        (
            f"{amount_text}，{volume_text}，"
            f"量比 {quote.volume_ratio:.2f}，换手率 {quote.turnover:.2f}%"
        ),
    ]
    if mode != "replay":
        lines.append(
            f"盘口：买一 {quote.bid1_price:.2f} 元/{quote.bid1_volume / 10000:.2f} 万股，"
            f"卖一 {quote.ask1_price:.2f} 元/{quote.ask1_volume / 10000:.2f} 万股"
        )
    lines.extend(
        [
            f"行情时间：{times}",
            f"板块：{candidate.sector_summary}",
            f"概念：{concept_text}",
            f"联动股：{linked_text}",
        ]
    )
    if mode in NO_PARTICIPATION_MODES:
        lines.append(NO_PARTICIPATION_NOTES[mode])
        return lines
    lines.extend(
        [
            "参与条件：",
            *(f"  {index}. {text}" for index, text in enumerate(candidate.participation, 1)),
            "放弃条件：",
            *(f"  {index}. {text}" for index, text in enumerate(candidate.abandonment, 1)),
        ]
    )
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
    messages = {
        "auto": "今天不建议开盘追入",
        "manual": "当前不建议追入",
        "review": "收盘复盘：当日无满足评分门槛的标的",
        "replay": "竞价回放：当日无满足评分门槛的标的",
    }
    return messages[mode]


def _advice_note(mode: str) -> str:
    if mode == "review":
        return "复盘结果仅用于检验评分口径，不构成次日参与建议。"
    if mode == "replay":
        return "回放结果仅用于核对选股逻辑，不构成参与建议。"
    return "参与条件仅为观察触发条件，不是无条件买入指令；任一放弃条件出现即取消观察。"
