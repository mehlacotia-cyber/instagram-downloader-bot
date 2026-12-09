
import os
import re
import asyncio
import tempfile
import logging
from urllib.parse import urlparse

import yt_dlp
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TOKEN = os.environ["BOT_TOKEN"]
HOST = os.environ["RENDER_EXTERNAL_HOSTNAME"]
PORT = int(os.environ.get("PORT", "10000"))
SECRET = os.environ["WEBHOOK_SECRET"]

app = Application.builder().token(TOKEN).build()


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "سلام! 👋\n\n"
        "لینک ریلز یا پست عمومی اینستاگرام رو بفرست.\n"
        "📥 محتوای قابل‌دسترسی رو برات دریافت می‌کنم."
    )


def download(url, folder):
    options = {
        "outtmpl": os.path.join(folder, "%(id)s.%(ext)s"),
        "format": "best",
        "noplaylist": False,
        "playlistend": 10,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 30,
        "retries": 2,
    }

    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([url])

    return [
        os.path.join(folder, name)
        for name in os.listdir(folder)
        if os.path.isfile(os.path.join(folder, name))
        and not name.endswith((".part", ".ytdl"))
    ]


async def handle_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    url = update.message.text.strip()
    parsed = urlparse(url)

    allowed = {"instagram.com", "www.instagram.com",
               "instagr.am", "www.instagr.am"}

    if parsed.scheme not in ("http", "https") or parsed.hostname not in allowed:
        await update.message.reply_text("لطفاً لینک معتبر اینستاگرام بفرست.")
        return

    status = await update.message.reply_text("⏳ در حال دریافت محتوا...")

    try:
        with tempfile.TemporaryDirectory() as folder:
            files = await asyncio.to_thread(download, url, folder)

            if not files:
                await status.edit_text(
                    "❌ محتوای قابل‌دسترسی پیدا نشد."
                )
                return

            sent = 0

            for path in files[:10]:
                if os.path.getsize(path) > 49 * 1024 * 1024:
                    continue

                with open(path, "rb") as file:
                    await update.message.reply_document(
                        document=file,
                        filename=os.path.basename(path),
                        read_timeout=120,
                        write_timeout=120,
                    )
                sent += 1

            if sent:
                await status.edit_text("✅ ارسال فایل‌ها انجام شد.")
            else:
                await status.edit_text("❌ حجم فایل‌ها بیش از حد مجاز است.")

    except Exception:
        logger.exception("Download failed")
        await status.edit_text(
            "❌ دانلود ناموفق بود. ممکن است پست خصوصی یا محدود شده باشد."
        )


app.add_handler(CommandHandler("start", start))
app.add_handler(
    MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link)
)

if __name__ == "__main__":
    app.run_webhook(
        listen="0.0.0.0",
        port=PORT,
        url_path="telegram",
        webhook_url=f"https://{HOST}/telegram",
        secret_token=SECRET,
        drop_pending_updates=True,
    )
