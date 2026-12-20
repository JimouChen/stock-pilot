import argparse
import asyncio
import sys
from pathlib import Path

from .config import Settings
from .emailer import EmailConfigurationError, send_result_email
from .report import render_text
from .service import StockPilot


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="A 股双人气榜竞价/盘中选股与收盘复盘")
    parser.add_argument("--mode", choices=("auto", "manual", "review"), default="manual")
    parser.add_argument("--config", type=Path, help="JSON 配置文件路径")
    parser.add_argument("--email", action="store_true", help="将本次结果发送到配置邮箱")
    return parser


async def run(args: argparse.Namespace) -> int:
    config_path = args.config
    if config_path is None and Path("config.json").is_file():
        config_path = Path("config.json")
    result = await StockPilot(Settings.load(config_path)).screen(args.mode)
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
