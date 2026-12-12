from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputMediaVideo,
    FSInputFile,
    Message,
)

from app.extractor import (
    MAX_UPLOAD_BYTES,
    ExtractionError,
    download_url,
    inspect_url,
)
from app.security import validate_social_url

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("downloader")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
MAX_CONCURRENT_DOWNLOADS = max(1, int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "2")))
RATE_LIMIT_COUNT = max(1, int(os.getenv("RATE_LIMIT_COUNT", "6")))
RATE_LIMIT_WINDOW = max(10, int(os.getenv("RATE_LIMIT_WINDOW", "60")))
JOB_TTL = max(60, int(os.getenv("JOB_TTL_SECONDS", "900")))
DOWNLOAD_ROOT = Path(os.getenv("DOWNLOAD_DIR", "/app/downloads"))

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN belum diisi. Salin .env.example menjadi .env dan isi token.")

bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()
download_semaphore = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)
active_users: set[int] = set()
user_hits: dict[int, deque[float]] = defaultdict(deque)

@dataclass
class DownloadJob:
    owner_id: int
    chat_id: int
    url: str
    platform: str
    title: str
    is_video: bool
    qualities: list[int]
    created_at: float

jobs: dict[str, DownloadJob] = {}

def _cleanup_jobs() -> None:
    now = time.time()
    expired = [key for key, job in jobs.items() if now - job.created_at > JOB_TTL]
    for key in expired:
        jobs.pop(key, None)

def _rate_limited(user_id: int) -> bool:
    now = time.time()
    hits = user_hits[user_id]
    while hits and now - hits[0] > RATE_LIMIT_WINDOW:
        hits.popleft()
    if len(hits) >= RATE_LIMIT_COUNT:
        return True
    hits.append(now)
    return False

def _quality_keyboard(job_id: str, job: DownloadJob) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if not job.is_video:
        rows.append([InlineKeyboardButton(
            text="📥 Download media",
            callback_data=f"dl:{job_id}:0",
        )])
    else:
        rows.append([InlineKeyboardButton(
            text="⭐ Best available",
            callback_data=f"dl:{job_id}:0",
        )])
        buttons = [
            InlineKeyboardButton(
                text=f"{height}p",
                callback_data=f"dl:{job_id}:{height}",
            )
            for height in job.qualities
        ]
        for index in range(0, len(buttons), 2):
            rows.append(buttons[index:index + 2])
    return InlineKeyboardMarkup(inline_keyboard=rows)

@dp.message(CommandStart())
async def start_handler(message: Message) -> None:
    await message.answer(
        "<b>Multi Downloader</b>\n\n"
        "Kirim link publik dari TikTok, Instagram, Threads, atau X/Twitter.\n"
        "Bot akan memeriksa media dan menampilkan pilihan kualitas jika tersedia.\n\n"
        "<i>Gunakan hanya untuk media yang boleh kamu akses dan unduh.</i>\n"
        "Perintah: /help"
    )

@dp.message(Command("help"))
async def help_handler(message: Message) -> None:
    await message.answer(
        "<b>Cara menggunakan</b>\n"
        "1. Kirim URL post/reel/video.\n"
        "2. Tunggu metadata diperiksa.\n"
        "3. Pilih kualitas.\n"
        "4. Bot mengirim media ke chat ini.\n\n"
        "Platform: TikTok, Instagram, Threads, X.\n"
        "Batas Bot API saat ini: 48 MiB per file. Maksimal 10 item per post."
    )

@dp.message(F.text)
async def url_handler(message: Message) -> None:
    user = message.from_user
    if not user:
        return

    text = (message.text or "").strip()
    if text.startswith("/"):
        return

    # Accept one URL only; do not scrape arbitrary text or multiple links.
    candidates = [part for part in text.split() if part.startswith(("https://", "http://"))]
    if len(candidates) != 1:
        await message.reply("Kirim satu link HTTPS TikTok, Instagram, Threads, atau X.")
        return

    url = candidates[0].strip("<>()[]{}.,")
    valid, platform, _ = validate_social_url(url)
    if not valid:
        await message.reply("Link tidak valid atau platform belum didukung.")
        return

    if _rate_limited(user.id):
        await message.reply("Terlalu banyak permintaan. Coba lagi sebentar.")
        return

    status = await message.reply(f"🔎 Memeriksa link <b>{platform}</b>...")
    try:
        metadata = await asyncio.to_thread(inspect_url, url)
    except ExtractionError as exc:
        await status.edit_text(f"❌ {exc}")
        return
    except Exception:
        log.exception("Unexpected metadata error")
        await status.edit_text("❌ Terjadi kesalahan saat memeriksa media.")
        return

    _cleanup_jobs()
    job_id = uuid.uuid4().hex[:10]
    job = DownloadJob(
        owner_id=user.id,
        chat_id=message.chat.id,
        url=url,
        platform=metadata["platform"],
        title=metadata["title"],
        is_video=metadata["is_video"],
        qualities=metadata["qualities"],
        created_at=time.time(),
    )
    jobs[job_id] = job

    kind = "Video" if job.is_video else "Foto / media"
    if metadata["is_album"]:
        kind += f" · hingga {metadata['item_count']} item"
    summary = (
        f"✅ <b>{job.platform}</b>\n"
        f"<b>{kind}</b>\n"
        f"<i>{_escape(job.title)}</i>\n\n"
        "Pilih kualitas:"
        if job.is_video else
        f"✅ <b>{job.platform}</b>\n"
        f"<b>{kind}</b>\n"
        f"<i>{_escape(job.title)}</i>\n\n"
        "Siap mengunduh media:"
    )
    await status.edit_text(summary, reply_markup=_quality_keyboard(job_id, job))

@dp.callback_query(F.data.startswith("dl:"))
async def download_callback(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.message:
        await callback.answer()
        return

    try:
        _, job_id, raw_height = (callback.data or "").split(":", 2)
        height = int(raw_height)
    except (ValueError, AttributeError):
        return

    job = jobs.get(job_id)
    if not job or time.time() - job.created_at > JOB_TTL:
        jobs.pop(job_id, None)
        await callback.answer("Permintaan sudah kedaluwarsa.", show_alert=True)
        await callback.message.edit_text("Permintaan sudah kedaluwarsa. Kirim link lagi.")
        return
    if callback.from_user.id != job.owner_id:
        await callback.answer("Tombol ini bukan milikmu.", show_alert=True)
        return
    if callback.from_user.id in active_users:
        await callback.answer("Kamu masih punya download yang berjalan.", show_alert=True)
        return

    await callback.answer("Download dimulai.")
    active_users.add(callback.from_user.id)
    await callback.message.edit_text("⏬ Menyiapkan download...")
    workdir = Path(tempfile.mkdtemp(prefix="job-", dir=DOWNLOAD_ROOT))
    try:
        async with download_semaphore:
            await callback.message.edit_text("⏬ Mengunduh media...")
            paths = await asyncio.to_thread(download_url, job.url, workdir, height or None)
            await callback.message.edit_text("📤 Mengirim media ke Telegram...")
            await send_downloaded_media(job.chat_id, paths, job.title)
        await callback.message.edit_text("✅ Selesai. File sementara sudah dibersihkan.")
    except ExtractionError as exc:
        await callback.message.edit_text(f"❌ {exc}")
    except Exception:
        log.exception("Unexpected download/send error")
        await callback.message.edit_text(
            "❌ Gagal mengirim hasil. File mungkin melebihi batas Telegram atau koneksi sedang bermasalah."
        )
    finally:
        active_users.discard(callback.from_user.id)
        jobs.pop(job_id, None)
        shutil.rmtree(workdir, ignore_errors=True)

async def send_downloaded_media(chat_id: int, paths: list[Path], title: str) -> None:
    if not paths:
        raise ExtractionError("Tidak ada file untuk dikirim.")

    # Albums support 2-10 photos/videos. Fall back to individual sends for
    # uncommon formats or images above Telegram's photo upload limit.
    supported_album = all(
        p.suffix.lower() in {".jpg", ".jpeg", ".png", ".mp4"}
        and p.stat().st_size <= MAX_UPLOAD_BYTES
        and (p.suffix.lower() == ".mp4" or p.stat().st_size <= 10 * 1024 * 1024)
        for p in paths
    )

    if len(paths) == 1:
        path = paths[0]
        await _send_one(chat_id, path, title)
        return

    if supported_album:
        for offset in range(0, len(paths), 10):
            chunk = paths[offset:offset + 10]
            if len(chunk) == 1:
                await _send_one(chat_id, chunk[0], title)
                continue
            media = []
            for index, path in enumerate(chunk):
                caption = title[:900] if offset == 0 and index == 0 else None
                upload = FSInputFile(path)
                if path.suffix.lower() == ".mp4":
                    media.append(InputMediaVideo(media=upload, caption=caption, supports_streaming=True))
                else:
                    media.append(InputMediaPhoto(media=upload, caption=caption))
            await bot.send_media_group(chat_id=chat_id, media=media)
        return

    for path in paths:
        await _send_one(chat_id, path, title)

async def _send_one(chat_id: int, path: Path, title: str) -> None:
    upload = FSInputFile(path)
    caption = title[:900]
    suffix = path.suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png"} and path.stat().st_size <= 10 * 1024 * 1024:
        await bot.send_photo(chat_id, upload, caption=caption)
    elif suffix == ".mp4":
        await bot.send_video(chat_id, upload, caption=caption, supports_streaming=True)
    else:
        await bot.send_document(chat_id, upload, caption=caption)

def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )

async def main() -> None:
    DOWNLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    log.info("Starting Telegram downloader polling")
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())

if __name__ == "__main__":
    asyncio.run(main())
