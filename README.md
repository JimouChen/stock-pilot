# Stock Pilot

基于东方财富、同花顺人气榜前 100 的 A 股集合竞价/盘中选股工具。使用 Python 3.11+ 与 `httpx` 异步并发，支持终端实时执行、GitHub Actions 定时执行及 QQ 邮箱通知。

> 仅用于量化研究，不构成收益承诺或个性化投资建议。参与条件是观察触发条件，不是无条件买入指令。

## 核心规则

- 股票池：东方财富人气榜前 100 与同花顺人气榜前 100 取并集、去重。
- 范围：仅沪深主板（`600/601/603/605/000/001/002/003`）。
- 价格：**最新有效价格必须严格小于 50 元**，`50.00` 元即淘汰。
- 硬性排除：ST、`*ST`、退市整理、停牌、上市不足 60 天、涨停封单不可买、历史数据不足、竞价成交额不足、20 日流动性不足、流通市值不足。
- 数据门槛：最新价、昨收、今开由东方财富和腾讯逐只交叉验证；过期、缺失或冲突的股票不参与排名。
- 联动门槛：有效联动股不足 2 只时不输出为候选。
- 输出：首选 1 只、备选最多 2 只；不足时按实际数量输出，不强行凑数。
- 无合格标的：竞价模式输出“今天不建议开盘追入”，盘中模式输出“当前不建议追入”。

## 评分口径

各分项先转换为 0～100 分，再加权：

| 维度 | 权重 | 计算内容 |
| --- | ---: | --- |
| 竞价量价 | 30% | 竞价/当前涨幅、成交额占近 20 日均额比例、量比；高开过多会降分 |
| 板块效应 | 25% | 行业涨跌幅、行业上涨家数占比、人气池同行业及概念联动 |
| 近期走势 | 20% | MA5/10/20 结构、5/20 日收益、相对上证指数强弱；过热和连续加速降分 |
| 流动性 | 15% | 20 日平均成交额、流通市值、换手率 |
| 市场热度 | 10% | 双榜排名及双榜重合加分 |

默认要求综合分不低于 60、竞价量价不低于 45、板块效应不低于 40。盘中 9:30 后使用最新实时价量，成交额评分区间自动切换为盘中口径。

行业数据采用两级策略：

1. 优先通过东方财富全市场分页快照，按个股原始行业字段聚合，避免行业名称映射误差。
2. 若全市场接口不可用，降级为同花顺热门行业前 20，并获取各行业全部成分股计算 breadth。结果会明确标注降级；未覆盖行业的股票直接淘汰，不将局部数据冒充全市场。

## 安装

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
```

默认配置文件为 [config.json](config.json)。也可通过 `--config` 指定其他 JSON 文件。

## 盘中手动执行

```bash
.venv/bin/stock-pilot --mode manual --config config.json
```

程序每次都会重新请求榜单和行情，不复用早盘邮件结果。非交易时段或行情超过有效时间时，不生成选股排名。

手动发送邮件：

```bash
export SMTP_USERNAME="你的QQ号@qq.com"
export SMTP_PASSWORD="QQ邮箱SMTP授权码"
.venv/bin/stock-pilot --mode manual --config config.json --email
```

可选环境变量：

| 变量 | 默认值 |
| --- | --- |
| `SMTP_HOST` | `smtp.qq.com` |
| `SMTP_PORT` | `465` |
| `EMAIL_FROM` | `SMTP_USERNAME` |
| `EMAIL_TO` | `neaya1024@qq.com` |

`SMTP_PASSWORD` 应使用 QQ 邮箱 SMTP 授权码，不是 QQ 密码。不要把授权码写入配置、代码或日志。

## 交易日自动邮件

工作流位于 [.github/workflows/screen.yml](.github/workflows/screen.yml)：

- Cron：`26 1 * * 1-5`（UTC），对应北京时间周一至周五 9:26。
- 周末和法定节假日直接跳过，不发送邮件。
- 交易日数据异常会发送无合格标的及失败原因，工作流返回失败状态。
- 触发晚于北京时间 9:29:30 时，不将延迟结果冒充竞价选股。
- GitHub 定时任务可能延迟，实际执行时间会写入报告。

在仓库中配置：

### Secrets

- `SMTP_USERNAME`：发件 QQ 邮箱。
- `SMTP_PASSWORD`：QQ 邮箱 SMTP 授权码。

### 可选 Variables

- `SMTP_HOST`：默认 `smtp.qq.com`。
- `SMTP_PORT`：默认 `465`。
- `EMAIL_FROM`：默认与 `SMTP_USERNAME` 相同。

收件地址在工作流中固定为 `neaya1024@qq.com`。可使用 `workflow_dispatch` 手动触发，但非竞价时段会被时间保护逻辑拒绝。

## 主要配置

| 配置项 | 默认值 | 含义 |
| --- | ---: | --- |
| `rank_size` | 100 | 每个榜单要求的完整排名数量 |
| `max_price_exclusive` | 50 | 价格上界，不包含该值 |
| `min_auction_amount` | 5000000 | 最低竞价成交额，元 |
| `min_average_amount_20d` | 50000000 | 近 20 个完整交易日最低平均成交额，元 |
| `min_float_market_cap` | 1000000000 | 最低流通市值，元 |
| `min_total_score` | 60 | 最低综合分 |
| `min_auction_score` | 45 | 最低竞价量价评分 |
| `min_sector_score` | 40 | 最低板块效应分 |
| `history_concurrency` | 12 | 历史行情最大并发数 |
| `manual_max_quote_age_seconds` | 120 | 盘中行情最大年龄，秒 |

## 测试与检查

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m pip install ruff
.venv/bin/ruff check src tests
```

当前包含 13 项测试，覆盖严格 50 元过滤、ST/退市、涨停封单、过期及未验证行情、竞价时点、评分权重、双榜并集、空结果提示和完整首选/备选流程。

已实测双榜、东方财富/腾讯行情解析、日 K 和同花顺行业降级聚合。真实集合竞价时段的完整选股及 SMTP 实际投递，需要配置授权码后在交易日验证；未执行的验证不视为已通过。

## 代码结构

```text
src/stock_pilot/
├── providers.py   # 异步数据源、重试、解析、交叉行情
├── service.py     # 股票池、硬性过滤、交易日及执行编排
├── scoring.py     # 纯函数评分和参与/放弃条件
├── report.py      # 终端文本与邮件 HTML
├── emailer.py     # SMTP SSL 邮件
└── cli.py         # auto/manual 统一入口
```

公开网页接口可能调整或触发限流。发生关键数据异常时，本工具选择明确失败或不推荐，不使用缓存旧数据补齐结果。
