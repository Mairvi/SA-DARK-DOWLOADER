# SAHIL OFFICIAL DOWNLOADER

Production-ready Telegram Video Downloader Bot built with **Python 3.11+**, **aiogram 3.x**, **yt-dlp**, **FFmpeg**, and **SQLite (`aiosqlite`)**.

## Features

- **TikTok Downloader**: Download public TikTok videos **without watermark**, **with watermark**, or extract **MP3 audio**.
- **YouTube & Shorts Downloader**: Supports standard YouTube videos and YouTube Shorts in **360p, 480p, 720p, and 1080p MP4** (when available) plus **192kbps MP3** audio extraction with embedded metadata and thumbnails.
- **Automatic URL Detection**: Validates URLs, classifies TikTok vs YouTube/Shorts, and blocks private/local network addresses.
- **Real-Time Progress & Queueing**: Displays live progress bars, download speed, ETA, FFmpeg processing status, concurrency limits, per-user rate limiting, and instant `/cancel` support.
- **Automatic Cleanup**: Every download uses an isolated temporary folder deleted immediately after Telegram delivery, backed by startup and periodic orphan sweeps.
- **Complete Admin Panel**: Total/active users, download analytics (TikTok, YouTube, MP3, data served), broadcast composer with throttling, user ban/unban, and persistent maintenance mode.

---

## Project Structure

```text
.
├── main.py                  # Async bot entrypoint, Dispatcher & lifecycle
├── config.py                # Environment configuration & validation
├── requirements.txt         # Python dependencies
├── .env.example             # Environment variable template
├── README.md                # Setup & VPS deployment guide
├── database/
│   ├── __init__.py
│   └── db.py                # Async SQLite schema & queries (aiosqlite)
├── handlers/
│   ├── __init__.py
│   ├── middlewares.py       # User upsert, ban enforcement, maintenance guard
│   ├── start.py             # /start, /help, /stats, /cancel commands
│   ├── callbacks.py         # Inline menu buttons & cancel button
│   ├── download.py          # URL inspection, quality selection & delivery
│   └── admin.py             # Admin panel, broadcast, ban/unban, maintenance
├── keyboards/
│   ├── __init__.py
│   └── inline.py            # Inline keyboards & CallbackData factories
├── services/
│   ├── __init__.py
│   ├── downloader.py        # yt-dlp + FFmpeg async media engine
│   └── queue_manager.py     # Concurrency semaphore & active job registry
├── utils/
│   ├── __init__.py
│   ├── validators.py        # Strict TikTok/YouTube URL validation
│   ├── formatters.py        # HTML escaping, sizes, durations, progress bar
│   ├── rate_limiter.py      # Sliding per-user request cooldown
│   ├── cleanup.py           # Temp folder & stale directory cleanup
│   └── logger.py            # Structured console logging
└── tests/
    └── test_bot_workflow.py # Automated workflow & SQLite/FFmpeg test suite
```

---

## 1. Obtaining & Connecting Your Telegram Bot Token

1. Open Telegram and message **[@BotFather](https://t.me/BotFather)**.
2. Send `/newbot` and follow the prompts:
   - Display name: `SAHIL OFFICIAL DOWNLOADER`
   - Username: e.g. `SahilOfficialDownloaderBot` (must end in `bot`).
3. Copy the HTTP API Token returned by BotFather.
4. Find your numeric Telegram User ID by messaging **[@userinfobot](https://t.me/userinfobot)**.
5. Create `.env` from `.env.example`:
   ```bash
   cp .env.example .env
   ```
6. Edit `.env` and fill in your token and admin credentials:
   ```env
   BOT_TOKEN="YOUR_TELEGRAM_BOT_TOKEN_HERE"
   ADMIN_IDS="7666927782"
   ADMIN_USERNAMES="sahilmairvi"
   ```

---

## 2. Local Installation (Ubuntu / Debian / macOS)

### Install System Dependencies (Python 3.11+ & FFmpeg)

```bash
sudo apt update && sudo apt install -y python3 python3-venv python3-pip ffmpeg git
```

### Set Up Virtual Environment & Python Packages

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

### Run the Bot

```bash
python main.py
```

---

## 3. Production VPS Deployment (Systemd Service)

1. Create a dedicated system user and clone/upload the project to `/opt/sahil-downloader`:
   ```bash
   sudo useradd --system --create-home --shell /bin/bash botuser
   sudo mkdir -p /opt/sahil-downloader
   sudo chown -R botuser:botuser /opt/sahil-downloader
   ```

2. Install dependencies as `botuser`:
   ```bash
   sudo -u botuser -H bash -c '
     cd /opt/sahil-downloader &&
     python3 -m venv .venv &&
     .venv/bin/pip install --upgrade pip &&
     .venv/bin/pip install -r requirements.txt
   '
   ```

3. Create `/opt/sahil-downloader/.env` with strict permissions:
   ```bash
   sudo chmod 600 /opt/sahil-downloader/.env
   sudo chown botuser:botuser /opt/sahil-downloader/.env
   ```

4. Create `/etc/systemd/system/sahil-downloader.service`:
   ```ini
   [Unit]
   Description=SAHIL OFFICIAL DOWNLOADER Telegram Bot
   After=network-online.target
   Wants=network-online.target

   [Service]
   Type=simple
   User=botuser
   Group=botuser
   WorkingDirectory=/opt/sahil-downloader
   ExecStart=/opt/sahil-downloader/.venv/bin/python /opt/sahil-downloader/main.py
   Restart=always
   RestartSec=5
   EnvironmentFile=/opt/sahil-downloader/.env

   [Install]
   WantedBy=multi-user.target
   ```

5. Enable and start the service:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now sahil-downloader
   sudo journalctl -u sahil-downloader -f
   ```

### Keeping `yt-dlp` Up to Date

TikTok and YouTube extractors change frequently. Update `yt-dlp` regularly:
```bash
/opt/sahil-downloader/.venv/bin/pip install -U yt-dlp
sudo systemctl restart sahil-downloader
```

### Optional: Raising the 50 MB Upload Limit to 2000 MB

Standard Telegram Bot API limits uploads to **50 MB**. If you self-host a [Telegram Local Bot API Server](https://github.com/tdlib/telegram-bot-api), set these in `.env`:
```env
MAX_FILE_SIZE_MB="2000"
TELEGRAM_LOCAL_API_URL="http://127.0.0.1:8081"
```

---

## 4. Running Tests

```bash
python3 -m unittest discover -s tests -v
```
