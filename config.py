# ══════════════════════════════════════════════
#          BOT CONFIGURATION FILE
#  Railway deploy: Variables tab mein set karo
#  Local test: Seedha values daal sakte ho
# ══════════════════════════════════════════════

import os

# ─── BOT TOKEN ───────────────────────────────
BOT_TOKEN = os.environ.get("BOT_TOKEN", "8738741454:AAGZUMlrXi9HbwUS5dVwVf1nFUH2i0dJPG8")

# ─── BOT INFO ────────────────────────────────
BOT_NAME = os.environ.get("BOT_NAME", "TeraBox Downloader Bot")
BOT_VERSION = "2.0"

# ─── ADMIN IDs ───────────────────────────────
# Railway mein: ADMIN_IDS = "123456789,987654321"
_admin_raw = os.environ.get("ADMIN_IDS", "7655186901")
ADMIN_IDS = [int(x.strip()) for x in _admin_raw.split(",") if x.strip().isdigit()]

# ─── FORCE JOIN CHANNEL ──────────────────────
FORCE_JOIN_CHANNEL = os.environ.get("FORCE_JOIN_CHANNEL", "@Kira_Bots_Creator")
FORCE_JOIN_CHANNEL_ID = int(os.environ.get("FORCE_JOIN_CHANNEL_ID", "-1003934687048"))

# ─── DAILY DOWNLOAD LIMIT ────────────────────
DAILY_LIMIT = int(os.environ.get("DAILY_LIMIT", "5"))

# ─── FILE SIZE LIMIT (MB) ────────────────────
MAX_FILE_SIZE_MB = int(os.environ.get("MAX_FILE_SIZE_MB", "1900"))

# ─── TEMP DIRECTORY ──────────────────────────
TEMP_DIR = os.environ.get("TEMP_DIR", "/tmp/bot_downloads")

# ─── DATABASE FILE ───────────────────────────
DB_FILE = os.environ.get("DB_FILE", "/app/bot_database.json")

# ─── LOG CHANNEL ─────────────────────────────
_log_ch = os.environ.get("LOG_CHANNEL_ID", "")
LOG_CHANNEL_ID = int(_log_ch) if _log_ch.lstrip("-").isdigit() else None
