import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path

from .config import Settings
from .emailer import EmailConfigurationError, send_result_email
from .providers import SHANGHAI
from .report import render_text
from .service import StockPilot


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="A 股双人气榜竞价/盘中选股与收盘复盘")
    parser.add_argument("--mode", choices=("auto", "manual", "review", "replay"), default="manual")
    parser.add_argument("--config", type=Path, help="JSON 配置文件路径")
    parser.add_argument("--email", action="store_true", help="将本次结果发送到配置邮箱")
    parser.add_argument(
        "--wait-for-auction",
        action="store_true",
        help="auto 模式下若早于竞价结束时间，先等待到该时间再执行",
    )
    return parser


async def wait_for_auction(settings: Settings) -> None:
    now = datetime.now(SHANGHAI)
    target = now.replace(
        hour=settings.auction_run_time.hour,
        minute=settings.auction_run_time.minute,
        second=settings.auction_run_time.second,
        microsecond=0,
    )
    remaining = (target - now).total_seconds()
    if remaining > 0:
        print(f"等待竞价结束：{target:%H:%M:%S} 开始选股（还需 {remaining:.0f} 秒）", flush=True)
        await asyncio.sleep(remaining)


async def run(args: argparse.Namespace) -> int:
    config_path = args.config
    if config_path is None and Path("config.json").is_file():
        config_path = Path("config.json")
    settings = Settings.load(config_path)
    if args.wait_for_auction and args.mode == "auto":
        await wait_for_auction(settings)
    result = await StockPilot(settings).screen(args.mode)
    print(render_text(result))
    if result.skipped_reason:
        return 0
    if args.email:
        try:
            await send_result_email(result)
        except (EmailConfigurationError, OSError) as exc:
            print(f"邮件发送失败：{exc}", file=sys.stderr)
            return 1
    return 1 if result.fatal_error else 0


def main() -> None:
    args = build_parser().parse_args()
    try:
        raise SystemExit(asyncio.run(run(args)))
    except KeyboardInterrupt:
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
