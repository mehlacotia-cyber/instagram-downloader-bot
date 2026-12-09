
import os
import asyncio
import tempfile
import logging
import subprocess
from urllib.parse import urlparse

import requests
import yt_dlp
import imageio_ffmpeg

from telegram import (
    Update,
    ReplyKeyboardMarkup,
    KeyboardButton,
)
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

MAX_DOWNLOAD_SIZE = 500 * 1024 * 1024
MAX_TELEGRAM_SIZE = 49 * 1024 * 1024

app = Application.builder().token(TOKEN).build()

# دکمه‌های اصلی
BTN_INSTAGRAM = "📸 اینستاگرام"
BTN_YOUTUBE = "▶️ یوتیوب"

# دکمه‌های اینستاگرام
BTN_IG_DOWNLOAD = "📥 دانلود اینستاگرام"
BTN_IG_MUSIC = "🔎 تشخیص آهنگ"

# دکمه‌های یوتیوب
BTN_YT_VIDEO = "🎬 دانلود ویدئو"
BTN_YT_MP3 = "🎵 دانلود MP3"
BTN_YT_MUSIC = "🔎 تشخیص آهنگ"

BTN_BACK = "🔙 بازگشت"

MAIN_MENU = ReplyKeyboardMarkup(
    [
        [KeyboardButton(BTN_INSTAGRAM)],
        [KeyboardButton(BTN_YOUTUBE)],
    ],
    resize_keyboard=True,
    is_persistent=True,
)

INSTAGRAM_MENU = ReplyKeyboardMarkup(
    [
        [KeyboardButton(BTN_IG_DOWNLOAD)],
        [KeyboardButton(BTN_IG_MUSIC)],
        [KeyboardButton(BTN_BACK)],
    ],
    resize_keyboard=True,
)

YOUTUBE_MENU = ReplyKeyboardMarkup(
    [
        [KeyboardButton(BTN_YT_VIDEO)],
        [KeyboardButton(BTN_YT_MP3)],
        [KeyboardButton(BTN_YT_MUSIC)],
        [KeyboardButton(BTN_BACK)],
    ],
    resize_keyboard=True,
)


def is_owner(update):
    return (
        update.effective_user is not None
        and update.effective_user.id == OWNER_ID
    )


async def unauthorized(update):
    if update.effective_message:
        await update.effective_message.reply_text(
            "⛔️ اجازه استفاده از این ربات را نداری."
        )


def valid_instagram_url(url):
    try:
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
    except Exception:
        return False


def valid_youtube_url(url):
    try:
        parsed = urlparse(url)
        allowed = {
            "youtube.com",
            "www.youtube.com",
            "m.youtube.com",
            "music.youtube.com",
            "youtu.be",
            "www.youtube-nocookie.com",
        }
        return (
            parsed.scheme in ("http", "https")
            and parsed.hostname in allowed
        )
    except Exception:
        return False


def size_limit_hook(data):
    if data.get("status") != "downloading":
        return

    size = data.get("downloaded_bytes", 0)
    total = data.get("total_bytes") or data.get(
        "total_bytes_estimate", 0
    )

    if size > MAX_DOWNLOAD_SIZE or total > MAX_DOWNLOAD_SIZE:
        raise yt_dlp.utils.DownloadError(
            "حجم فایل بیشتر از ۵۰۰ مگابایت است."
        )


def base_download_options(folder):
    return {
        "outtmpl": os.path.join(
            folder, "%(title).80s-%(id)s.%(ext)s"
        ),
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 30,
        "retries": 2,
        "max_filesize": MAX_DOWNLOAD_SIZE,
        "progress_hooks": [size_limit_hook],
    }


def download_instagram(url, folder):
    options = base_download_options(folder)
    options.update({
        "format": "best",
        "noplaylist": False,
        "playlistend": 10,
    })

    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([url])

    return [
        os.path.join(folder, name)
        for name in os.listdir(folder)
        if os.path.isfile(os.path.join(folder, name))
        and not name.endswith((".part", ".ytdl"))
    ]


def download_youtube(url, folder, audio=False):
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

    options = base_download_options(folder)
    options["ffmpeg_location"] = ffmpeg
    options["noplaylist"] = True

    if audio:
        options["format"] = "bestaudio/best"
    else:
        options["format"] = (
            "best[height<=720][ext=mp4]/"
            "best[height<=720]/best"
        )

    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=True)
        title = info.get("title", "YouTube")

    files = [
        os.path.join(folder, name)
        for name in os.listdir(folder)
        if os.path.isfile(os.path.join(folder, name))
        and not name.endswith((".part", ".ytdl"))
    ]

    if audio and files:
        source = files[0]
        output = os.path.join(folder, "audio.mp3")

        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-i", source,
                "-vn",
                "-ac", "2",
                "-b:a", "192k",
                output,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=180,
            check=True,
        )

        files = [output]

    return files, title


def recognize_music(url, folder):
    if not AUDD_TOKEN:
        raise RuntimeError("AUDD_API_TOKEN تنظیم نشده است.")

    if valid_instagram_url(url):
        files = download_instagram(url, folder)
    elif valid_youtube_url(url):
        files, _ = download_youtube(url, folder)
    else:
        raise RuntimeError("لینک پشتیبانی نمی‌شود.")

    video_extensions = (
        ".mp4", ".webm", ".mkv", ".mov", ".m4v"
    )

    video = next(
        (
            p for p in files
            if p.lower().endswith(video_extensions)
        ),
        None,
    )

    if not video:
        raise RuntimeError("ویدئو پیدا نشد.")

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    audio_path = os.path.join(folder, "sample.mp3")

    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-i", video,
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

    if os.path.getsize(audio_path) > 10 * 1024 * 1024:
        raise RuntimeError("نمونه صوتی بیش از حد مجاز است.")

    with open(audio_path, "rb") as audio:
        response = requests.post(
            "https://api.audd.io/",
            data={"api_token": AUDD_TOKEN},
            files={
                "file": ("sample.mp3", audio, "audio/mpeg")
            },
            timeout=60,
        )

    response.raise_for_status()
    data = response.json()

    if data.get("status") != "success":
        raise RuntimeError("خطا در سرویس تشخیص آهنگ.")

    return data.get("result")


async def send_file(update, path, title, status):
    size = os.path.getsize(path)

    if size > MAX_DOWNLOAD_SIZE:
        await status.edit_text(
            "❌ حجم فایل بیشتر از ۵۰۰ مگابایت است."
        )
        return

    if size > MAX_TELEGRAM_SIZE:
        await status.edit_text(
            "⚠️ فایل دریافت شد، اما حجم آن از محدودیت ارسال "
            "مستقیم تلگرام بیشتر است."
        )
        return

    with open(path, "rb") as file:
        await update.message.reply_document(
            document=file,
            filename=os.path.basename(path),
            caption=title[:900],
            read_timeout=180,
            write_timeout=180,
        )

    await status.edit_text("✅ ارسال فایل انجام شد.")


async def process_youtube(update, url, audio=False):
    if not valid_youtube_url(url):
        await update.message.reply_text(
            "❌ لینک معتبر یوتیوب بفرست."
        )
        return

    mode = "MP3" if audio else "ویدئو"

    status = await update.message.reply_text(
        f"⏳ در حال دریافت {mode}..."
    )

    try:
        with tempfile.TemporaryDirectory() as folder:
            files, title = await asyncio.to_thread(
                download_youtube, url, folder, audio
            )

            if not files:
                await status.edit_text("❌ فایلی پیدا نشد.")
                return

            await send_file(
                update,
                files[0],
                f"🎵 {title}" if audio else f"🎬 {title}",
                status,
            )

    except Exception:
        logger.exception("YouTube download failed")
        await status.edit_text(
            "❌ دانلود ناموفق بود. ممکن است ویدئو محدود باشد "
            "یا حجم آن از ۵۰۰ مگابایت بیشتر باشد."
        )


async def process_instagram(update, url):
    if not valid_instagram_url(url):
        await update.message.reply_text(
            "❌ لینک معتبر اینستاگرام بفرست."
        )
        return

    status = await update.message.reply_text(
        "⏳ در حال دریافت محتوای اینستاگرام..."
    )

    try:
        with tempfile.TemporaryDirectory() as folder:
            files = await asyncio.to_thread(
                download_instagram, url, folder
            )

            if not files:
                await status.edit_text("❌ محتوایی پیدا نشد.")
                return

            sent = 0

            for path in files[:10]:
                size = os.path.getsize(path)

                if size > MAX_DOWNLOAD_SIZE:
                    continue

                if size > MAX_TELEGRAM_SIZE:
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
                    "❌ فایل قابل ارسال پیدا نشد یا حجم آن "
                    "بیش از محدودیت تلگرام است."
                )

    except Exception:
        logger.exception("Instagram download failed")
        await status.edit_text(
            "❌ دانلود ناموفق بود. ممکن است پست خصوصی یا محدود باشد "
            "یا حجم فایل بیش از حد مجاز باشد."
        )


async def process_music(update, url):
    if not valid_instagram_url(url) and not valid_youtube_url(url):
        await update.message.reply_text(
            "❌ لینک اینستاگرام یا یوتیوب بفرست."
        )
        return

    status = await update.message.reply_text(
        "🔎 در حال شناسایی آهنگ..."
    )

    try:
        with tempfile.TemporaryDirectory() as folder:
            result = await asyncio.to_thread(
                recognize_music, url, folder
            )

            if not result:
                await status.edit_text(
                    "🔎 آهنگی شناسایی نشد. ممکن است موسیقی "
                    "در ابتدای ویدئو نباشد."
                )
                return

            title = result.get("title", "نامشخص")
            artist = result.get("artist", "نامشخص")
            album = result.get("album")
            link = result.get("song_link")

            message = (
                "🎵 آهنگ پیدا شد!\n\n"
                f"🎧 نام آهنگ: {title}\n"
                f"🎤 خواننده: {artist}"
            )

            if album:
                message += f"\n💿 آلبوم: {album}"

            if link:
                message += f"\n\n🔗 لینک آهنگ:\n{link}"

            await status.edit_text(message)

    except Exception:
        logger.exception("Music recognition failed")
        await status.edit_text(
            "❌ تشخیص آهنگ ناموفق بود. ممکن است صدا واضح نباشد "
            "یا سرویس محدودیت داشته باشد."
        )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update):
        await unauthorized(update)
        return

    context.user_data.pop("mode", None)

    await update.message.reply_text(
        "سلام! 👋 خوش اومدی.\n\n"
        "یکی از سرویس‌های زیر رو انتخاب کن:",
        reply_markup=MAIN_MENU,
    )


async def handle_text(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not is_owner(update):
        await unauthorized(update)
        return

    text = update.message.text.strip()

    # انتخاب بخش اینستاگرام
    if text == BTN_INSTAGRAM:
        context.user_data.pop("mode", None)
        await update.message.reply_text(
            "📸 بخش اینستاگرام\n\n"
            "یکی از گزینه‌ها رو انتخاب کن:",
            reply_markup=INSTAGRAM_MENU,
        )
        return

    # انتخاب بخش یوتیوب
    if text == BTN_YOUTUBE:
        context.user_data.pop("mode", None)
        await update.message.reply_text(
            "▶️ بخش یوتیوب\n\n"
            "یکی از گزینه‌ها رو انتخاب کن:",
            reply_markup=YOUTUBE_MENU,
        )
        return

    # بازگشت به منوی اصلی
    if text == BTN_BACK:
        context.user_data.pop("mode", None)
        await update.message.reply_text(
            "🏠 منوی اصلی:",
            reply_markup=MAIN_MENU,
        )
        return

    # انتخاب عملیات
    modes = {
        BTN_IG_DOWNLOAD: (
            "instagram",
            "📸 لینک پست یا ریلز اینستاگرام رو بفرست.",
        ),
        BTN_IG_MUSIC: (
            "music",
            "🔎 لینک ویدئوی اینستاگرام رو بفرست.",
        ),
        BTN_YT_VIDEO: (
            "video",
            "🎬 لینک ویدئوی یوتیوب رو بفرست.",
        ),
        BTN_YT_MP3: (
            "mp3",
            "🎵 لینک یوتیوب رو برای دانلود MP3 بفرست.",
        ),
        BTN_YT_MUSIC: (
            "music",
            "🔎 لینک ویدئوی یوتیوب رو بفرست.",
        ),
    }

    if text in modes:
        mode, prompt = modes[text]
        context.user_data["mode"] = mode

        keyboard = (
            INSTAGRAM_MENU
            if text in (BTN_IG_DOWNLOAD, BTN_IG_MUSIC)
            else YOUTUBE_MENU
        )

        await update.message.reply_text(
            prompt,
            reply_markup=keyboard,
        )
        return

    # دریافت لینک
    mode = context.user_data.pop("mode", None)

    # تشخیص خودکار لینک در صورت ارسال مستقیم
    if mode is None:
        if valid_instagram_url(text):
            mode = "instagram"
        elif valid_youtube_url(text):
            mode = "video"
        else:
            await update.message.reply_text(
                "لطفاً ابتدا اینستاگرام یا یوتیوب رو انتخاب کن.",
                reply_markup=MAIN_MENU,
            )
            return

    if mode == "video":
        await process_youtube(update, text, audio=False)

    elif mode == "mp3":
        await process_youtube(update, text, audio=True)

    elif mode == "instagram":
        await process_instagram(update, text)

    elif mode == "music":
        await process_music(update, text)


app.add_handler(CommandHandler("start", start))
app.add_handler(
    MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text)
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
