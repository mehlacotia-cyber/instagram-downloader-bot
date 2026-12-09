
import os
import asyncio
import tempfile
import logging
import subprocess
from urllib.parse import urlparse

import requests
import yt_dlp
import imageio_ffmpeg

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

OWNER_ID = 9109914297
AUDD_TOKEN = os.environ.get("AUDD_API_TOKEN")

app = Application.builder().token(TOKEN).build()


def is_owner(update: Update) -> bool:
    return (
        update.effective_user is not None
        and update.effective_user.id == OWNER_ID
    )


async def unauthorized(update: Update):
    if update.effective_message:
        await update.effective_message.reply_text(
            "⛔️ شما اجازه استفاده از این ربات را ندارید."
        )


def valid_instagram_url(url):
    parsed = urlparse(url)
    allowed = {
        "instagram.com",
        "www.instagram.com",
        "instagr.am",
        "www.instagr.am",
    }
    return (
        parsed.scheme in ("http", "https")
        and parsed.hostname in allowed
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update):
        await unauthorized(update)
        return

    await update.message.reply_text(
        "سلام! 👋\n\n"
        "برای دانلود، لینک پست یا ریلز رو بفرست.\n\n"
        "برای تشخیص آهنگ:\n"
        "/music لینک_اینستاگرام\n\n"
        "🎵 اسم آهنگ و خواننده رو پیدا می‌کنم."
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


def recognize_music(url, folder):
    if not AUDD_TOKEN:
        raise RuntimeError("AUDD_API_TOKEN تنظیم نشده است.")

    # دریافت ویدئوی اینستاگرام
    files = download(url, folder)

    video_extensions = (".mp4", ".webm", ".mkv", ".mov", ".m4v")
    video_path = next(
        (p for p in files if p.lower().endswith(video_extensions)),
        None,
    )

    if not video_path:
        raise RuntimeError("ویدئویی برای تشخیص آهنگ پیدا نشد.")

    # استخراج ۱۲ ثانیه صدا
    audio_path = os.path.join(folder, "music_sample.mp3")
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-i", video_path,
            "-t", "12",
            "-vn",
            "-ac", "1",
            "-ar", "44100",
            "-b:a", "96k",
            audio_path,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=90,
        check=True,
    )

    if not os.path.exists(audio_path) or os.path.getsize(audio_path) < 1000:
        raise RuntimeError("صدای قابل‌استفاده‌ای در ویدئو پیدا نشد.")

    if os.path.getsize(audio_path) > 10 * 1024 * 1024:
        raise RuntimeError("حجم نمونه صوتی بیش از حد مجاز است.")

    # ارسال صدا به AudD
    with open(audio_path, "rb") as audio:
        response = requests.post(
            "https://api.audd.io/",
            data={"api_token": AUDD_TOKEN},
            files={"file": ("music_sample.mp3", audio, "audio/mpeg")},
            timeout=60,
        )

    response.raise_for_status()
    data = response.json()

    if data.get("status") != "success":
        error = data.get("error", {})
        raise RuntimeError(
            error.get("error_message", "خطا در سرویس تشخیص آهنگ.")
        )

    return data.get("result")


async def music_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not is_owner(update):
        await unauthorized(update)
        return

    if not context.args:
        await update.message.reply_text(
            "لطفاً لینک ریلز یا پست رو بعد از دستور بنویس:\n"
            "/music https://www.instagram.com/reel/..."
        )
        return

    url = context.args[0].strip()

    if not valid_instagram_url(url):
        await update.message.reply_text("❌ لینک معتبر اینستاگرام بفرست.")
        return

    status = await update.message.reply_text(
        "🎵 در حال بررسی و شناسایی آهنگ...\n"
        "ممکنه کمی طول بکشه."
    )

    try:
        with tempfile.TemporaryDirectory() as folder:
            result = await asyncio.to_thread(
                recognize_music, url, folder
            )

            if not result:
                await status.edit_text(
                    "🔎 آهنگی شناسایی نشد.\n"
                    "ممکنه صدای ویدئو واضح نباشه یا موسیقی در ۱۲ ثانیه اول نباشه."
                )
                return

            title = result.get("title", "نامشخص")
            artist = result.get("artist", "نامشخص")
            album = result.get("album")
            release_date = result.get("release_date")
            song_link = result.get("song_link")

            message = (
                "🎵 آهنگ پیدا شد!\n\n"
                f"🎧 نام آهنگ: {title}\n"
                f"🎤 خواننده: {artist}"
            )

            if album:
                message += f"\n💿 آلبوم: {album}"

            if release_date:
                message += f"\n📅 تاریخ انتشار: {release_date}"

            if song_link:
                message += f"\n\n🔗 لینک آهنگ:\n{song_link}"

            await status.edit_text(message)

    except Exception:
        logger.exception("Music recognition failed")
        await status.edit_text(
            "❌ تشخیص آهنگ ناموفق بود.\n"
            "ممکنه ویدئو صدا نداشته باشه، پست محدود باشه یا سرویس موقتاً خطا داده باشه."
        )


async def handle_link(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not is_owner(update):
        await unauthorized(update)
        return

    url = update.message.text.strip()

    if not valid_instagram_url(url):
        await update.message.reply_text(
            "لطفاً لینک معتبر اینستاگرام بفرست."
        )
        return

    status = await update.message.reply_text(
        "⏳ در حال دریافت محتوا..."
    )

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
                await status.edit_text(
                    "✅ ارسال فایل‌ها انجام شد."
                )
            else:
                await status.edit_text(
                    "❌ حجم فایل‌ها بیش از حد مجاز است."
                )

    except Exception:
        logger.exception("Download failed")
        await status.edit_text(
            "❌ دانلود ناموفق بود. ممکن است پست خصوصی یا محدود شده باشد."
        )


app.add_handler(CommandHandler("start", start))
app.add_handler(CommandHandler("music", music_command))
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
