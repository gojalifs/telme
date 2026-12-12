# Telegram Multi Downloader

Self-hosted Telegram bot for public media links from TikTok, Instagram, Threads, and X/Twitter.

## Current scope

- One URL per message.
- Metadata inspection before download.
- Inline quality choices for video (Best, plus detected quality ceilings up to 1080p).
- Photo/video download and Telegram album sending (up to 10 items).
- Temporary files are removed after each job.
- Public bot with per-user rate limiting and a global download concurrency limit.
- HTTPS and explicit platform-domain allowlist.

Threads is intentionally attempted through yt-dlp in this first version. It is not guaranteed to work; platform extractor support changes over time.

Instagram routing:
- `/p/<shortcode>/` posts and carousels go directly to `gallery-dl`.
- `/reel/<shortcode>/` uses `yt-dlp` first, then falls back to `gallery-dl` if inspection or download fails.
- `gallery-dl` does not expose the same quality selector as `yt-dlp`, so Instagram `/p/` posts use a direct download action.

## Requirements

- Docker Engine and Docker Compose plugin.
- Telegram bot token from [@BotFather](https://t.me/BotFather).
- Outbound HTTPS access to Telegram and the supported platforms.

No inbound port or Traefik router is required. The bot uses Telegram long polling.

## Deploy

```bash
mkdir -p /opt/apps/telegram-multi-downloader
cd /opt/apps/telegram-multi-downloader
# Copy the project files here, then:
cp .env.example .env
nano .env
docker compose up -d --build
docker compose logs -f
```

Set `BOT_TOKEN` in `.env`. Keep `.env` private and do not commit it.

## Useful commands

```bash
docker compose ps
docker compose logs --tail=100 -f
docker compose restart
docker compose up -d --build
docker compose down
```

`docker compose down` keeps the named volume. To remove downloaded temporary leftovers too:

```bash
docker compose down -v
```

## Resource defaults

The Compose file limits the container to 1.5 CPU and 2 GiB RAM, with two concurrent downloads. Adjust `MAX_CONCURRENT_DOWNLOADS` conservatively on a 2-vCPU host.

## Telegram upload limit

The bot uses Telegram's hosted Bot API and conservatively caps files at 48 MiB. Telegram currently documents a 50 MB upload limit for bot video/document uploads. Photos have a lower upload limit, so larger images are sent as documents. See [Telegram Bot API](https://core.telegram.org/bots/api#sending-files).

A self-hosted Local Bot API Server can raise upload limits, but is deliberately out of scope for v1.

## Security notes

- Only HTTPS links on the configured platform domains are accepted.
- Private IP literals, non-HTTPS URLs, custom ports, and unrelated domains are rejected.
- The bot does not accept cookies or attempt to bypass private-account controls, paywalls, DRM, or other access restrictions.
- The allowlist is a first guard, not a complete network sandbox: extractors follow platform redirects and fetch CDN URLs. For a public service, add outbound network controls and monitor abuse.
- Public access can create bandwidth and CPU costs. Keep rate limits and concurrency conservative.
- This is an in-memory v1: pending quality choices and rate-limit counters reset when the container restarts. Run a single replica.

## Known v1 limitations

- Extractor success depends on the platform and yt-dlp version.
- Threads support is experimental and depends on yt-dlp.
- Some posts require authentication or are private; the bot will not bypass those restrictions.
- Quality options are derived from formats reported by the extractor. Actual available output may differ.
- Albums are capped at ten items.
- Progress is shown by stages, not a byte-by-byte percentage.
- No database, admin dashboard, analytics, or persistent queue yet.

## Update yt-dlp

Rebuild periodically to pick up extractor fixes:

```bash
docker compose build --pull --no-cache
docker compose up -d
```

## Run tests locally

```bash
python -m pip install -r requirements.txt pytest
pytest -q
```

Use this bot only for media you own or are authorized to download, and respect each platform's terms and creators' rights.
