import asyncio
import os
import smtplib
import ssl
from email.message import EmailMessage

from .models import ScreeningResult
from .report import render_html, render_text


class EmailConfigurationError(RuntimeError):
    pass


async def send_result_email(result: ScreeningResult) -> None:
    username = os.environ.get("SMTP_USERNAME")
    password = os.environ.get("SMTP_PASSWORD")
    if not username or not password:
        raise EmailConfigurationError("请配置 SMTP_USERNAME 和 SMTP_PASSWORD 环境变量")
    message = EmailMessage()
    prefix = "收盘复盘｜" if result.mode == "review" else ""
    outcome = "无合格标的" if not result.primary else "首选 " + result.primary.quote.name
    message["Subject"] = f"[Stock Pilot] {prefix}{result.trade_date} {outcome}"
    message["From"] = os.environ.get("EMAIL_FROM", username)
    message["To"] = os.environ.get("EMAIL_TO", "neaya1024@qq.com")
    message.set_content(render_text(result))
    message.add_alternative(render_html(result), subtype="html")
    await asyncio.to_thread(_send, message, username, password)


def _send(message: EmailMessage, username: str, password: str) -> None:
    host = os.environ.get("SMTP_HOST", "smtp.qq.com")
    port = int(os.environ.get("SMTP_PORT", "465"))
    with smtplib.SMTP_SSL(host, port, timeout=20, context=ssl.create_default_context()) as smtp:
        smtp.login(username, password)
        smtp.send_message(message)
