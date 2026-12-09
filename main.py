
import os
import re
import asyncio
import tempfile
import logging
import yt_dlp

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters
)

logging.basicConfig(level=logging.INFO)
TOKEN = os.environ["BOT_TOKEN"]

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "سلام! 👋\n"
        "لینک پست یا ریلز عمومی اینستاگرام رو بفرست."
    )

def download(url, folder):
    opts = {
        "outtmpl": os.path.join(folder, "%(id)s.%(ext)s"),
        "format": "best",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 30,
        "retries": 2
    }

    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])

    return [
        os.path.join(folder, f)
        for f in os.listdir(folder)
        if os.path.isfile(os.path.join(folder, f))
        and not f.endswith(".part")
    ]

async def handle_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    url = update.message.text.strip()

    if not re.match(
        r"^https?://(www\.)?(instagram\.com|instagr\.am)/",
        url,
        re.I
    ):
        await update.message.reply_text("لطفاً لینک معتبر اینستاگرام بفرست.")
        return

    status = await update.message.reply_text("⏳ در حال دریافت محتوا...")

    try:
        with tempfile.TemporaryDirectory() as folder:
            files = await asyncio.to_thread(download, url, folder)

            if not files:
                await status.edit_text("❌ محتوای قابل دریافت پیدا نشد.")
                return

            for path in files[:10]:
                if os.path.getsize(path) > 49 * 1024 * 1024:
                    continue

                with open(path, "rb") as f:
                    await update.message.reply_document(
                        document=f,
                        filename=os.path.basename(path)
                    )

            await status.edit_text("✅ کار تمام شد!")

    except Exception:
        logging.exception("Download failed")
        await status.edit_text(
            "❌ دریافت ناموفق بود. ممکن است پست خصوصی یا محدود شده باشد."
        )

async def main():
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link)
    )

    await app.initialize()
    await app.start()
    await app.updater.start_polling()

    print("Instagram bot is running")

    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(main())

