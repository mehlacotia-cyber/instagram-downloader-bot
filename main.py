
import os
import re
import asyncio
import tempfile
import logging
import subprocess

from urllib.parse import urlparse

import yt_dlp
import imageio_ffmpeg
import instaloader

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

app = Application.builder().token(TOKEN).build()

# -------------------- BUTTONS --------------------

BTN_INSTAGRAM = "📸 اینستاگرام"
BTN_YOUTUBE = "▶️ یوتیوب"

BTN_IG_DOWNLOAD = "📥 دانلود ریلز و پست"
BTN_IG_PROFILE = "👤 اطلاعات پیج و استوری"
BTN_IG_STORY_LINK = "🔗 دانلود استوری با لینک"

BTN_YT_VIDEO = "🎬 دانلود ویدئو"
BTN_BACK = "🔙 بازگشت"

MAIN_MENU = ReplyKeyboardMarkup(
    [
        [
            KeyboardButton(BTN_INSTAGRAM),
            KeyboardButton(BTN_YOUTUBE),
        ]
    ],
    resize_keyboard=True,
    is_persistent=True,
)

INSTAGRAM_MENU = ReplyKeyboardMarkup(
    [
        [KeyboardButton(BTN_IG_DOWNLOAD)],
        [
            KeyboardButton(BTN_IG_PROFILE),
            KeyboardButton(BTN_IG_STORY_LINK),
        ],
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


# -------------------- ACCESS --------------------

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


# -------------------- VALIDATION --------------------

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


def valid_story_url(url):
    if not valid_instagram_url(url):
        return False

    try:
        return "/stories/" in urlparse(url).path.lower()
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


def clean_username(value):
    value = value.strip()

    if value.startswith("@"):
        value = value[1:]

    if "instagram.com/" in value:
        parsed = urlparse(
            value if value.startswith("http") else "https://" + value
        )
        value = parsed.path.strip("/").split("/")[0]

    if not re.fullmatch(r"[A-Za-z0-9._]{1,30}", value):
        raise ValueError("آیدی پیج معتبر نیست.")

    return value


# -------------------- DOWNLOAD SETTINGS --------------------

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


# -------------------- INSTAGRAM DOWNLOAD --------------------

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


# -------------------- YOUTUBE DOWNLOAD --------------------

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

    extensions = (
        ".mp4", ".webm", ".mkv", ".mov", ".m4v"
    )

    videos = [
        path for path in files
        if path.lower().endswith(extensions)
    ]

    return videos, title


# -------------------- VIDEO CONVERSION --------------------

def prepare_video_for_telegram(source, folder, output_name):
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    output = os.path.join(folder, output_name)

    command = [
        ffmpeg,
        "-y",
        "-fflags", "+genpts",
        "-i", source,
        "-map", "0:v:0",
        "-map", "0:a?",
        "-sn",
        "-dn",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "23",
        "-pix_fmt", "yuv420p",
        "-fps_mode", "cfr",
        "-c:a", "aac",
        "-b:a", "128k",
        "-ar", "44100",
        "-movflags", "+faststart",
        "-avoid_negative_ts", "make_zero",
        "-max_muxing_queue_size", "1024",
        output,
    ]

    result = subprocess.run(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=600,
    )

    if result.returncode != 0:
        error = result.stderr.decode(
            "utf-8", errors="ignore"
        )[-2000:]

        raise RuntimeError(error)

    if not os.path.exists(output):
        raise RuntimeError("فایل خروجی ساخته نشد.")

    if os.path.getsize(output) > MAX_DOWNLOAD_SIZE:
        raise RuntimeError(
            "حجم ویدئو بیشتر از ۵۰۰ مگابایت است."
        )

    return output


# -------------------- TELEGRAM SENDING --------------------

async def send_video(update, path, title):
    with open(path, "rb") as video:
        await update.message.reply_video(
            video=video,
            caption=title[:900],
            supports_streaming=True,
            read_timeout=600,
            write_timeout=600,
            connect_timeout=120,
            pool_timeout=120,
        )

    return True


async def send_media_file(update, path, caption=""):
    ext = os.path.splitext(path)[1].lower()

    if ext in (
        ".mp4", ".mov", ".m4v", ".webm", ".mkv"
    ):
        if ext != ".mp4":
            with tempfile.TemporaryDirectory() as folder:
                prepared = await asyncio.to_thread(
                    prepare_video_for_telegram,
                    path,
                    folder,
                    "story.mp4",
                )
                return await send_video(
                    update, prepared, caption
                )

        return await send_video(update, path, caption)

    if ext in (".jpg", ".jpeg", ".png"):
        with open(path, "rb") as photo:
            await update.message.reply_photo(
                photo=photo,
                caption=caption[:900],
            )
        return True

    return False


# -------------------- YOUTUBE PROCESS --------------------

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
                "youtube_video.mp4",
            )

            await status.edit_text(
                "📤 در حال ارسال ویدئو..."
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
            "❌ دانلود یا ارسال ناموفق بود.\n"
            "ممکن است ویدئو محدود باشد یا سرویس خطا داده باشد."
        )


# -------------------- INSTAGRAM PROCESS --------------------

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

            extensions = (
                ".mp4", ".webm", ".mkv", ".mov", ".m4v"
            )

            videos = [
                path for path in files
                if path.lower().endswith(extensions)
            ]

            if not videos:
                await status.edit_text(
                    "❌ ویدئویی پیدا نشد."
                )
                return

            sent = 0

            for index, source in enumerate(videos[:10]):
                await status.edit_text(
                    f"⚙️ آماده‌سازی ویدئو {index + 1}..."
                )

                prepared = await asyncio.to_thread(
                    prepare_video_for_telegram,
                    source,
                    folder,
                    f"instagram_video_{index + 1}.mp4",
                )

                if await send_video(
                    update,
                    prepared,
                    f"📸 اینستاگرام | ویدئو {index + 1}",
                ):
                    sent += 1

            await status.edit_text(
                f"✅ {sent} ویدئو ارسال شد."
                if sent else
                "❌ ویدئوی قابل ارسال پیدا نشد."
            )

    except Exception:
        logger.exception("Instagram download failed")

        await status.edit_text(
            "❌ دانلود ناموفق بود.\n"
            "ممکن است پیج خصوصی باشد یا دسترسی محدود شده باشد."
        )


# -------------------- PROFILE AND STORIES --------------------

def get_profile_and_stories(username, folder):
    loader = instaloader.Instaloader(
        dirname_pattern=folder,
        filename_pattern="{date_utc}_UTC",
        download_pictures=False,
        download_videos=True,
        download_video_thumbnails=False,
        save_metadata=False,
        compress_json=False,
        quiet=True,
    )

    profile = instaloader.Profile.from_username(
        loader.context,
        username,
    )

    info = {
        "username": profile.username,
        "full_name": profile.full_name,
        "biography": profile.biography,
        "followers": profile.followers,
        "following": profile.followees,
        "posts": profile.mediacount,
        "private": profile.is_private,
        "verified": profile.is_verified,
        "picture": profile.profile_pic_url,
        "userid": profile.userid,
    }

    story_error = None

    try:
        for story in loader.get_stories(
            userids=[profile.userid]
        ):
            for item in story.get_items():
                target = os.path.join(
                    folder,
                    f"story_{item.mediaid}",
                )

                loader.download_storyitem(
                    item,
                    filename_target=target,
                )

    except Exception as error:
        story_error = str(error)

    files = get_downloaded_files(folder)

    return info, files, story_error


async def process_profile(update, username):
    try:
        username = clean_username(username)
    except ValueError:
        await update.message.reply_text(
            "❌ آیدی پیج درست نیست.\nمثال: @instagram"
        )
        return

    status = await update.message.reply_text(
        "🔎 در حال بررسی پیج عمومی..."
    )

    try:
        with tempfile.TemporaryDirectory() as folder:
            info, files, story_error = await asyncio.to_thread(
                get_profile_and_stories,
                username,
                folder,
            )

            verification = (
                "بله ✅" if info["verified"] else "خیر"
            )

            private = (
                "خصوصی" if info["private"] else "عمومی"
            )

            bio = info["biography"] or "بدون بیو"

            if len(bio) > 500:
                bio = bio[:500] + "..."

            result = (
                f"👤 اطلاعات پیج\n\n"
                f"نام: {info['full_name'] or '-'}\n"
                f"آیدی: @{info['username']}\n"
                f"وضعیت: {private}\n"
                f"تأییدشده: {verification}\n"
                f"دنبال‌کننده: {info['followers']:,}\n"
                f"دنبال‌شونده: {info['following']:,}\n"
                f"تعداد پست: {info['posts']:,}\n\n"
                f"📝 بیو:\n{bio}\n"
            )

            await status.edit_text(result)

            if info["picture"]:
                try:
                    await update.message.reply_photo(
                        photo=info["picture"],
                        caption=f"📸 پروفایل @{info['username']}",
                    )
                except Exception:
                    logger.warning(
                        "Profile picture could not be sent"
                    )

            if files:
                await update.message.reply_text(
                    f"📥 {len(files)} فایل استوری پیدا شد؛ "
                    "در حال ارسال..."
                )

                sent = 0

                for path in files[:20]:
                    try:
                        if await send_media_file(
                            update,
                            path,
                            f"📱 استوری @{username}",
                        ):
                            sent += 1
                    except Exception:
                        logger.exception(
                            "Could not send story file"
                        )

                await update.message.reply_text(
                    f"✅ تعداد {sent} استوری ارسال شد."
                    if sent else
                    "⚠️ ارسال فایل‌های استوری موفق نبود."
                )

            elif story_error:
                await update.message.reply_text(
                    "⚠️ اطلاعات پیج دریافت شد، اما اینستاگرام "
                    "اجازه دریافت استوری بدون ورود را نداد.\n\n"
                    "می‌توانی لینک مستقیم استوری را هم امتحان کنی."
                )
            else:
                await update.message.reply_text(
                    "ℹ️ در حال حاضر استوری قابل‌دسترسی پیدا نشد."
                )

    except Exception:
        logger.exception("Profile lookup failed")

        await status.edit_text(
            "❌ دریافت اطلاعات پیج ناموفق بود.\n"
            "ممکن است آیدی اشتباه باشد یا اینستاگرام "
            "دسترسی بدون ورود را مسدود کرده باشد."
        )


# -------------------- STORY LINK DOWNLOAD --------------------

async def process_story_link(update, url):
    if not valid_story_url(url):
        await update.message.reply_text(
            "❌ لینک استوری معتبر بفرست.\n"
            "مثال:\n"
            "https://www.instagram.com/stories/username/..."
        )
        return

    status = await update.message.reply_text(
        "⏳ در حال بررسی لینک استوری..."
    )

    try:
        with tempfile.TemporaryDirectory() as folder:
            options = base_download_options(folder)

            options.update({
                "format": "best",
                "noplaylist": True,
            })

            def run_download():
                with yt_dlp.YoutubeDL(options) as ydl:
                    ydl.download([url])

            await asyncio.to_thread(run_download)

            files = get_downloaded_files(folder)

            if not files:
                await status.edit_text(
                    "❌ استوری قابل‌دسترسی پیدا نشد.\n"
                    "ممکن است لینک منقضی شده باشد یا اینستاگرام "
                    "دسترسی بدون ورود را مسدود کرده باشد."
                )
                return

            sent = 0

            for path in files[:5]:
                try:
                    if await send_media_file(
                        update,
                        path,
                        "📱 استوری اینستاگرام",
                    ):
                        sent += 1
                except Exception:
                    logger.exception(
                        "Story link sending failed"
                    )

            await status.edit_text(
                f"✅ {sent} فایل استوری ارسال شد."
                if sent else
                "❌ فایل قابل ارسال پیدا نشد."
            )

    except Exception:
        logger.exception("Story link download failed")

        await status.edit_text(
            "❌ دریافت استوری ناموفق بود.\n"
            "لینک ممکن است منقضی شده باشد یا نیاز به ورود داشته باشد."
        )


# -------------------- START --------------------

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


# -------------------- MESSAGE HANDLER --------------------

async def handle_text(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not is_owner(update):
        await unauthorized(update)
        return

    text = update.message.text.strip()

    if text == BTN_INSTAGRAM:
        context.user_data.pop("mode", None)

        await update.message.reply_text(
            "📸 بخش اینستاگرام",
            reply_markup=INSTAGRAM_MENU,
        )
        return

    if text == BTN_YOUTUBE:
        context.user_data.pop("mode", None)

        await update.message.reply_text(
            "▶️ بخش یوتیوب",
            reply_markup=YOUTUBE_MENU,
        )
        return

    if text == BTN_BACK:
        context.user_data.pop("mode", None)

        await update.message.reply_text(
            "🏠 منوی اصلی:",
            reply_markup=MAIN_MENU,
        )
        return

    if text == BTN_IG_DOWNLOAD:
        context.user_data["mode"] = "instagram"

        await update.message.reply_text(
            "📸 لینک پست یا ریلز اینستاگرام رو بفرست.",
            reply_markup=INSTAGRAM_MENU,
        )
        return

    if text == BTN_IG_PROFILE:
        context.user_data["mode"] = "ig_profile"

        await update.message.reply_text(
            "👤 آیدی پیج عمومی رو بفرست.\n\n"
            "مثال: @instagram",
            reply_markup=INSTAGRAM_MENU,
        )
        return

    if text == BTN_IG_STORY_LINK:
        context.user_data["mode"] = "ig_story_link"

        await update.message.reply_text(
            "🔗 لینک مستقیم استوری اینستاگرام رو بفرست.",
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

    mode = context.user_data.get("mode")

    if mode is None:
        if valid_instagram_url(text):
            mode = (
                "ig_story_link"
                if valid_story_url(text)
                else "instagram"
            )

        elif valid_youtube_url(text):
            mode = "youtube"

        else:
            await update.message.reply_text(
                "لطفاً ابتدا یکی از سرویس‌ها رو انتخاب کن.",
                reply_markup=MAIN_MENU,
            )
            return

    context.user_data.pop("mode", None)

    if mode == "instagram":
        await process_instagram(update, text)

    elif mode == "youtube":
        await process_youtube(update, text)

    elif mode == "ig_profile":
        await process_profile(update, text)

    elif mode == "ig_story_link":
        await process_story_link(update, text)


# -------------------- REGISTER HANDLERS --------------------

app.add_handler(
    CommandHandler("start", start)
)

app.add_handler(
    MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        handle_text,
    )
)


# -------------------- WEBHOOK --------------------

if __name__ == "__main__":
    app.run_webhook(
        listen="0.0.0.0",
        port=PORT,
        url_path="telegram",
        webhook_url=f"https://{HOST}/telegram",
        secret_token=SECRET,
        drop_pending_updates=True,
    )
