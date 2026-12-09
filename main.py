
import os
import asyncio
import tempfile
import logging
import subprocess

from urllib.parse import urlparse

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

MAX_DOWNLOAD_SIZE = 500 * 1024 * 1024
MAX_TELEGRAM_SIZE = 49 * 1024 * 1024

app = Application.builder().token(TOKEN).build()

# دکمه‌های اصلی
BTN_INSTAGRAM = "📸 اینستاگرام"
BTN_YOUTUBE = "▶️ یوتیوب"

# دکمه‌های داخلی
BTN_IG_DOWNLOAD = "📥 دانلود ریلز و پست"
BTN_YT_VIDEO = "🎬 دانلود ویدئو"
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
        [KeyboardButton(BTN_BACK)],
    ],
    resize_keyboard=True,
)

YOUTUBE_MENU = ReplyKeyboardMarkup(
    [
        [KeyboardButton(BTN_YT_VIDEO)],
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

    total = (
        data.get("total_bytes")
        or data.get("total_bytes_estimate", 0)
    )

    if size > MAX_DOWNLOAD_SIZE or total > MAX_DOWNLOAD_SIZE:
        raise yt_dlp.utils.DownloadError(
            "حجم فایل بیشتر از ۵۰۰ مگابایت است."
        )


def base_download_options(folder):
    return {
        "outtmpl": os.path.join(
            folder,
            "%(title).80s-%(id)s.%(ext)s"
        ),
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 30,
        "retries": 2,
        "max_filesize": MAX_DOWNLOAD_SIZE,
        "progress_hooks": [size_limit_hook],
    }


def get_downloaded_files(folder):
    ignored = (".part", ".ytdl", ".temp")

    return [
        os.path.join(folder, name)
        for name in os.listdir(folder)
        if os.path.isfile(os.path.join(folder, name))
        and not name.endswith(ignored)
    ]


def download_instagram(url, folder):
    options = base_download_options(folder)

    options.update({
        "format": "best",
        "noplaylist": False,
        "playlistend": 10,
    })

    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([url])

    return get_downloaded_files(folder)


def download_youtube(url, folder):
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

    options = base_download_options(folder)

    options.update({
        "ffmpeg_location": ffmpeg,
        "noplaylist": True,
        "format": (
            "best[height<=720][ext=mp4]/"
            "best[height<=720]/best"
        ),
        "merge_output_format": "mp4",
    })

    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=True)
        title = info.get("title", "YouTube")

    files = get_downloaded_files(folder)

    video_extensions = (
        ".mp4",
        ".webm",
        ".mkv",
        ".mov",
        ".m4v",
    )

    videos = [
        path for path in files
        if path.lower().endswith(video_extensions)
    ]

    return videos, title


def prepare_video_for_telegram(source, folder):
    """
    تبدیل ویدئو به MP4 و انتقال اطلاعات پخش
    به ابتدای فایل برای پخش سریع‌تر.
    """

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

    output = os.path.join(
        folder,
        "telegram_video.mp4"
    )

    # ابتدا بدون افت کیفیت، فقط تبدیل ظرف ویدئو
    copy_command = [
        ffmpeg,
        "-y",
        "-i", source,
        "-map", "0:v:0",
        "-map", "0:a?",
        "-c", "copy",
        "-movflags", "+faststart",
        output,
    ]

    result = subprocess.run(
        copy_command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=300,
    )

    # اگر فرمت ویدئو سازگار نبود، تبدیل به H.264 و AAC
    if result.returncode != 0 or not os.path.exists(output):
        if os.path.exists(output):
            os.remove(output)

        convert_command = [
            ffmpeg,
            "-y",
            "-i", source,
            "-map", "0:v:0",
            "-map", "0:a?",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "23",
            "-c:a", "aac",
            "-b:a", "128k",
            "-movflags", "+faststart",
            output,
        ]

        subprocess.run(
            convert_command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=600,
            check=True,
        )

    if not os.path.exists(output):
        raise RuntimeError("تبدیل ویدئو ناموفق بود.")

    if os.path.getsize(output) > MAX_DOWNLOAD_SIZE:
        raise RuntimeError(
            "حجم ویدئوی آماده‌شده بیشتر از ۵۰۰ مگابایت است."
        )

    return output


async def send_video(update, path, title):
    size = os.path.getsize(path)

    if size > MAX_TELEGRAM_SIZE:
        await update.message.reply_text(
            "⚠️ ویدئو آماده شد، اما حجم آن بیشتر از "
            "محدودیت ارسال مستقیم تلگرام است."
        )
        return

    with open(path, "rb") as video:
        await update.message.reply_video(
            video=video,
            caption=title[:900],
            supports_streaming=True,
            read_timeout=180,
            write_timeout=180,
            connect_timeout=60,
        )


async def process_youtube(update, url):
    if not valid_youtube_url(url):
        await update.message.reply_text(
            "❌ لینک معتبر یوتیوب بفرست."
        )
        return

    status = await update.message.reply_text(
        "⏳ در حال دریافت ویدئوی یوتیوب..."
    )

    try:
        with tempfile.TemporaryDirectory() as folder:

            videos, title = await asyncio.to_thread(
                download_youtube,
                url,
                folder,
            )

            if not videos:
                await status.edit_text(
                    "❌ ویدئویی پیدا نشد."
                )
                return

            prepared = await asyncio.to_thread(
                prepare_video_for_telegram,
                videos[0],
                folder,
            )

            await status.edit_text(
                "📤 ویدئو آماده شد؛ در حال ارسال..."
            )

            await send_video(
                update,
                prepared,
                f"🎬 {title}",
            )

            await status.edit_text(
                "✅ ارسال ویدئو انجام شد."
            )

    except Exception:
        logger.exception("YouTube download failed")

        await status.edit_text(
            "❌ دانلود ناموفق بود.\n"
            "ممکن است ویدئو محدود باشد یا حجم آن زیاد باشد."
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
                download_instagram,
                url,
                folder,
            )

            video_extensions = (
                ".mp4",
                ".webm",
                ".mkv",
                ".mov",
                ".m4v",
            )

            videos = [
                path for path in files
                if path.lower().endswith(video_extensions)
            ]

            if not videos:
                await status.edit_text(
                    "❌ ویدئویی پیدا نشد."
                )
                return

            sent = 0

            for index, source in enumerate(videos[:10]):

                await status.edit_text(
                    f"⚙️ آماده‌سازی ویدئو {index + 1} از "
                    f"{min(len(videos), 10)}..."
                )

                prepared = await asyncio.to_thread(
                    prepare_video_for_telegram,
                    source,
                    folder,
                )

                if os.path.getsize(prepared) > MAX_TELEGRAM_SIZE:
                    continue

                await send_video(
                    update,
                    prepared,
                    f"📸 اینستاگرام | ویدئو {index + 1}",
                )

                sent += 1

                # برای جلوگیری از جایگزین شدن فایل قبلی
                # در ویدئوهای چندتایی، نام خروجی عوض می‌شود.
                new_output = os.path.join(
                    folder,
                    f"telegram_video_{index + 1}.mp4"
                )
                os.replace(prepared, new_output)

            if sent:
                await status.edit_text(
                    f"✅ {sent} ویدئو با موفقیت ارسال شد."
                )
            else:
                await status.edit_text(
                    "❌ ویدئوی قابل ارسال پیدا نشد یا حجم آن "
                    "بیشتر از محدودیت تلگرام است."
                )

    except Exception:
        logger.exception("Instagram download failed")

        await status.edit_text(
            "❌ دانلود ناموفق بود.\n"
            "ممکن است پست خصوصی باشد یا حجم فایل زیاد باشد."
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

    # بخش اینستاگرام
    if text == BTN_INSTAGRAM:
        context.user_data.pop("mode", None)

        await update.message.reply_text(
            "📸 بخش اینستاگرام\n\n"
            "برای دانلود، دکمه زیر رو بزن:",
            reply_markup=INSTAGRAM_MENU,
        )
        return

    # بخش یوتیوب
    if text == BTN_YOUTUBE:
        context.user_data.pop("mode", None)

        await update.message.reply_text(
            "▶️ بخش یوتیوب\n\n"
            "برای دانلود، دکمه زیر رو بزن:",
            reply_markup=YOUTUBE_MENU,
        )
        return

    # بازگشت
    if text == BTN_BACK:
        context.user_data.pop("mode", None)

        await update.message.reply_text(
            "🏠 منوی اصلی:",
            reply_markup=MAIN_MENU,
        )
        return

    # انتخاب دانلود
    if text == BTN_IG_DOWNLOAD:
        context.user_data["mode"] = "instagram"

        await update.message.reply_text(
            "📸 لینک پست یا ریلز اینستاگرام رو بفرست.",
            reply_markup=INSTAGRAM_MENU,
        )
        return

    if text == BTN_YT_VIDEO:
        context.user_data["mode"] = "youtube"

        await update.message.reply_text(
            "🎬 لینک ویدئوی یوتیوب رو بفرست.",
            reply_markup=YOUTUBE_MENU,
        )
        return

    # دریافت لینک
    mode = context.user_data.pop("mode", None)

    # تشخیص خودکار لینک
    if mode is None:
        if valid_instagram_url(text):
            mode = "instagram"

        elif valid_youtube_url(text):
            mode = "youtube"

        else:
            await update.message.reply_text(
                "لطفاً ابتدا اینستاگرام یا یوتیوب رو انتخاب کن.",
                reply_markup=MAIN_MENU,
            )
            return

    if mode == "instagram":
        await process_instagram(update, text)

    elif mode == "youtube":
        await process_youtube(update, text)


app.add_handler(CommandHandler("start", start))

app.add_handler(
    MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        handle_text
    )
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
