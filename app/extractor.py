from __future__ import annotations

import json
import logging
import re
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yt_dlp

from app.security import validate_social_url

log = logging.getLogger(__name__)

MAX_ITEMS = 10
MAX_UPLOAD_BYTES = 48 * 1024 * 1024
GALLERY_TIMEOUT = 180


class ExtractionError(Exception):
    pass


def _ydl_base_options() -> dict[str, Any]:
    return {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": False,
        "ignoreerrors": False,
        "socket_timeout": 20,
        "retries": 1,
        "fragment_retries": 1,
        "cachedir": False,
        "restrictfilenames": True,
        "extractor_retries": 1,
        "skip_download": True,
    }


def _entries(info: dict[str, Any]) -> list[dict[str, Any]]:
    entries = info.get("entries")
    if entries:
        return [entry for entry in entries if isinstance(entry, dict)][:MAX_ITEMS]
    return [info]


def _is_video_item(item: dict[str, Any]) -> bool:
    if item.get("duration") is not None:
        return True
    if item.get("vcodec") not in (None, "none"):
        return True
    for fmt in item.get("formats") or []:
        if fmt.get("vcodec") not in (None, "none"):
            return True
    return str(item.get("ext", "")).lower() in {"mp4", "mov", "webm", "mkv", "m4v"}


def _instagram_kind(url: str) -> str | None:
    """Return 'reel' for /reel/ URLs, 'post' for /p/ URLs."""
    path = urlparse(url).path.lower()
    if re.match(r"^/(?:reel|reels)/", path):
        return "reel"
    if re.match(r"^/p/", path):
        return "post"
    return None


def _gallery_json(url: str) -> list[dict[str, Any]]:
    """Ask gallery-dl for item metadata without downloading the media."""
    command = [
        "gallery-dl", "--no-input", "--quiet", "--dump-json", "--no-download", url,
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=GALLERY_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ExtractionError("Pemeriksaan Instagram melewati batas waktu.") from exc
    except FileNotFoundError as exc:
        raise ExtractionError("gallery-dl belum terpasang di container.") from exc

    records: list[dict[str, Any]] = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            records.append(value)

    if result.returncode != 0 or not records:
        detail = (result.stderr or result.stdout or "").strip()[-1200:]
        log.warning("gallery-dl metadata failed (exit=%s): %s", result.returncode, detail)
        raise ExtractionError(_friendly_error(Exception(detail or "gallery-dl metadata extraction failed")))

    return records[:MAX_ITEMS]


def _inspect_with_gallery_dl(url: str, platform: str) -> dict[str, Any]:
    records = _gallery_json(url)
    first = records[0]
    title = str(
        first.get("description")
        or first.get("caption")
        or first.get("title")
        or first.get("post_id")
        or first.get("id")
        or "Instagram post"
    )
    title = re.sub(r"\s+", " ", title).strip()[:180]
    video_exts = {"mp4", "mov", "webm", "mkv", "m4v"}
    has_video = any(str(item.get("extension") or item.get("ext") or "").lower() in video_exts for item in records)
    return {
        "platform": platform,
        "title": title,
        # gallery-dl does not expose the same selectable quality ladder as yt-dlp.
        "is_video": has_video,
        "is_album": len(records) > 1,
        "qualities": [],
        "item_count": len(records),
    }


def _inspect_with_ytdlp(url: str, platform: str) -> dict[str, Any]:
    with yt_dlp.YoutubeDL(_ydl_base_options()) as ydl:
        info = ydl.extract_info(url, download=False)

    if not info:
        raise ExtractionError("Media tidak ditemukan atau tidak dapat diakses.")

    items = _entries(info)
    has_video = any(_is_video_item(item) for item in items)
    heights: set[int] = set()
    for item in items:
        for fmt in item.get("formats") or []:
            height = fmt.get("height")
            if isinstance(height, int) and 144 <= height <= 1080 and fmt.get("vcodec") != "none":
                heights.add(height)
        height = item.get("height")
        if isinstance(height, int) and 144 <= height <= 1080:
            heights.add(height)

    title = str(info.get("title") or info.get("description") or platform or "Social media media")
    title = re.sub(r"\s+", " ", title).strip()[:180]
    return {
        "platform": platform,
        "title": title,
        "is_video": has_video,
        "is_album": bool(info.get("entries")),
        "qualities": sorted(heights, reverse=True)[:6],
        "item_count": len(items),
    }


def inspect_url(url: str) -> dict[str, Any]:
    valid, platform, _ = validate_social_url(url)
    if not valid:
        raise ExtractionError("Link tidak valid atau platform belum didukung.")

    instagram_kind = _instagram_kind(url) if (platform or "").casefold() == "instagram" else None

    # Instagram /p/ is a photo post/carousel: send it straight to gallery-dl.
    if instagram_kind == "post":
        log.info("Instagram /p/ detected; inspecting with gallery-dl")
        return _inspect_with_gallery_dl(url, platform)

    # Instagram /reel/ keeps yt-dlp as primary. gallery-dl is only fallback.
    try:
        metadata = _inspect_with_ytdlp(url, platform)
        if instagram_kind == "reel" and not metadata["is_video"]:
            raise ExtractionError("yt-dlp tidak menemukan format video untuk Reel ini.")
        return metadata
    except Exception as exc:
        log.warning("yt-dlp metadata extraction failed: %s", exc)
        if instagram_kind == "reel":
            log.info("Instagram Reel yt-dlp failed; trying gallery-dl fallback")
            try:
                return _inspect_with_gallery_dl(url, platform)
            except ExtractionError:
                raise
        if isinstance(exc, ExtractionError):
            raise
        raise ExtractionError(_friendly_error(exc)) from exc


def _format_selector(height: int | None) -> str:
    if height is None:
        return "bv*+ba/b"
    return (
        f"best[height<={height}]/"
        f"bestvideo[height<={height}]+bestaudio/"
        f"best[height<={height}]/best"
    )


def _collect_paths(destination: Path) -> list[Path]:
    return sorted(
        p for p in destination.rglob("*")
        if p.is_file()
        and p.name != "README.txt"
        and not p.name.endswith((".part", ".ytdl", ".json"))
    )


def _validate_downloaded_paths(paths: list[Path]) -> list[Path]:
    paths = [p for p in paths if p.stat().st_size > 0][:MAX_ITEMS]
    if not paths:
        raise ExtractionError("Extractor tidak menghasilkan file media.")
    oversized = [p.name for p in paths if p.stat().st_size > MAX_UPLOAD_BYTES]
    paths = [p for p in paths if p.stat().st_size <= MAX_UPLOAD_BYTES]
    if not paths:
        raise ExtractionError("File melebihi batas upload Bot API (48 MiB).")
    if oversized:
        log.info("Skipped oversized files: %s", oversized)
    # Normalize names to a stable numeric order for Telegram albums.
    return sorted(paths, key=lambda p: p.name.lower())


def _download_with_gallery_dl(url: str, destination: Path) -> list[Path]:
    command = [
        "gallery-dl",
        "--no-input",
        "--quiet",
        "--retries", "2",
        "--http-timeout", "25",
        "--filesize-max", "48M",
        "--range", f"1-{MAX_ITEMS}",
        "--directory", str(destination),
        "--filename", "{num:>03}.{extension}",
        url,
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=GALLERY_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ExtractionError("Download Instagram melewati batas waktu.") from exc
    except FileNotFoundError as exc:
        raise ExtractionError("gallery-dl belum terpasang di container.") from exc

    paths = _collect_paths(destination)
    if result.returncode != 0 and not paths:
        detail = (result.stderr or result.stdout or "").strip()[-1200:]
        log.warning("gallery-dl download failed (exit=%s): %s", result.returncode, detail)
        raise ExtractionError(_friendly_error(Exception(detail or "gallery-dl download failed")))
    return _validate_downloaded_paths(paths)


def _download_with_ytdlp(url: str, destination: Path, height: int | None) -> list[Path]:
    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": False,
        "ignoreerrors": False,
        "socket_timeout": 25,
        "retries": 2,
        "fragment_retries": 2,
        "cachedir": False,
        "restrictfilenames": True,
        "format": _format_selector(height),
        "merge_output_format": "mp4",
        "max_filesize": MAX_UPLOAD_BYTES,
        "playlistend": MAX_ITEMS,
        "outtmpl": str(destination / "%(autonumber)03d-%(id)s.%(ext)s"),
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([url])
    return _validate_downloaded_paths(_collect_paths(destination))


def download_url(url: str, destination: Path, height: int | None) -> list[Path]:
    valid, platform, _ = validate_social_url(url)
    if not valid:
        raise ExtractionError("URL tidak lolos validasi keamanan.")

    destination.mkdir(parents=True, exist_ok=True)
    instagram_kind = _instagram_kind(url) if (platform or "").casefold() == "instagram" else None

    # Instagram /p/ always uses gallery-dl, including carousel posts.
    if instagram_kind == "post":
        log.info("Instagram /p/ detected; downloading with gallery-dl")
        return _download_with_gallery_dl(url, destination)

    # Reel/video path: yt-dlp first. If it fails at download time, try gallery-dl.
    try:
        return _download_with_ytdlp(url, destination, height)
    except Exception as exc:
        log.warning("yt-dlp download failed: %s", exc)
        if instagram_kind == "reel":
            log.info("Instagram Reel yt-dlp failed; trying gallery-dl fallback")
            # Remove partial yt-dlp files before the fallback to avoid mixing results.
            for path in destination.iterdir():
                if path.is_file():
                    path.unlink(missing_ok=True)
            return _download_with_gallery_dl(url, destination)
        if isinstance(exc, ExtractionError):
            raise
        raise ExtractionError(_friendly_error(exc)) from exc


def _friendly_error(exc: Exception) -> str:
    raw = str(exc).lower()
    if any(term in raw for term in ("private", "login", "sign in", "authentication", "cookies")):
        return "Konten membutuhkan login atau bersifat privat. Bot hanya memproses konten yang dapat diakses secara sah."
    if any(term in raw for term in ("unsupported url", "no suitable extractor")):
        return "Platform atau jenis link ini belum didukung oleh extractor saat ini."
    if any(term in raw for term in ("not available", "unavailable", "deleted")):
        return "Konten tidak tersedia, sudah dihapus, atau dibatasi oleh platform."
    return "Gagal mengambil media. Platform mungkin mengubah sistemnya atau link tidak dapat diakses."
