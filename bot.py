#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════╗
║          TERABOX & DOCUMENT DOWNLOADER BOT v2.0             ║
║          Full Featured | Admin Panel | Multi-DL              ║
╚══════════════════════════════════════════════════════════════╝
"""

import os
import re
import json
import time
import math
import asyncio
import logging
import aiohttp
import aiofiles
import tempfile
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from collections import defaultdict

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    InputMediaDocument, BotCommand, ChatMember
)
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters
)
from telegram.constants import ParseMode, ChatAction
from telegram.error import TelegramError

# ──────────────────────────────────────────────
#                  CONFIGURATION
# ──────────────────────────────────────────────
from config import (
    BOT_TOKEN, ADMIN_IDS, FORCE_JOIN_CHANNEL, FORCE_JOIN_CHANNEL_ID,
    DAILY_LIMIT, DB_FILE, MAX_FILE_SIZE_MB, TEMP_DIR,
    LOG_CHANNEL_ID, BOT_NAME, BOT_VERSION
)

# ──────────────────────────────────────────────
#                  LOGGING SETUP
# ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler("bot.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────
#                  DATABASE (JSON-based)
# ──────────────────────────────────────────────

def load_db() -> dict:
    if os.path.exists(DB_FILE):
        with open(DB_FILE, "r") as f:
            return json.load(f)
    return {"users": {}, "stats": {"total_downloads": 0, "total_bytes": 0}}

def save_db(db: dict):
    with open(DB_FILE, "w") as f:
        json.dump(db, f, indent=2)

def get_user(db: dict, user_id: int) -> dict:
    uid = str(user_id)
    if uid not in db["users"]:
        db["users"][uid] = {
            "downloads_today": 0,
            "last_reset": str(datetime.now().date()),
            "total_downloads": 0,
            "total_bytes": 0,
            "banned": False,
            "vip": False,
            "joined_at": str(datetime.now()),
            "username": "",
            "name": ""
        }
    return db["users"][uid]

def reset_daily_if_needed(user: dict):
    today = str(datetime.now().date())
    if user["last_reset"] != today:
        user["downloads_today"] = 0
        user["last_reset"] = today

# ──────────────────────────────────────────────
#                FORCE JOIN CHECK
# ──────────────────────────────────────────────

async def check_force_join(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not FORCE_JOIN_CHANNEL:
        return True
    user_id = update.effective_user.id
    try:
        member = await context.bot.get_chat_member(FORCE_JOIN_CHANNEL_ID, user_id)
        return member.status not in [ChatMember.LEFT, ChatMember.BANNED]
    except Exception:
        return False

async def send_join_message(update: Update):
    channel = FORCE_JOIN_CHANNEL
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("📢 Join Channel", url=f"https://t.me/{channel.lstrip('@')}"),
        InlineKeyboardButton("✅ Joined", callback_data="check_join")
    ]])
    await update.effective_message.reply_text(
        f"╔══════════════════════════╗\n"
        f"║  🔒 <b>ACCESS RESTRICTED</b>  ║\n"
        f"╚══════════════════════════╝\n\n"
        f"Bot use karne ke liye pehle hamare\n"
        f"channel ko <b>JOIN</b> karna hoga!\n\n"
        f"➡️ Channel: {channel}\n\n"
        f"Join karne ke baad <b>✅ Joined</b> button dabao.",
        parse_mode=ParseMode.HTML,
        reply_markup=kb
    )

# ──────────────────────────────────────────────
#              PROGRESS BAR UTILITY
# ──────────────────────────────────────────────

def make_progress_bar(current: int, total: int, width: int = 10) -> str:
    if total == 0:
        return "░" * width
    filled = int(width * current / total)
    bar = "█" * filled + "░" * (width - filled)
    percent = current * 100 / total
    return f"[{bar}] {percent:.1f}%"

def human_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024**2:
        return f"{size_bytes/1024:.1f} KB"
    elif size_bytes < 1024**3:
        return f"{size_bytes/1024**2:.1f} MB"
    else:
        return f"{size_bytes/1024**3:.2f} GB"

def human_speed(speed: float) -> str:
    return human_size(int(speed)) + "/s"

def eta_str(remaining: int, speed: float) -> str:
    if speed <= 0:
        return "∞"
    secs = int(remaining / speed)
    if secs < 60:
        return f"{secs}s"
    elif secs < 3600:
        return f"{secs//60}m {secs%60}s"
    else:
        return f"{secs//3600}h {(secs%3600)//60}m"

# ──────────────────────────────────────────────
#           TERABOX LINK PARSER / DOWNLOADER
# ──────────────────────────────────────────────

TERABOX_DOMAINS = [
    "terabox.com", "teraboxapp.com", "nephobox.com", "4funbox.co",
    "mirrobox.com", "momerybox.com", "tibibox.com", "terabox.fun"
]

def is_terabox_link(url: str) -> bool:
    return any(d in url for d in TERABOX_DOMAINS)

def is_supported_link(url: str) -> bool:
    supported = [
        # Video platforms
        "youtube.com", "youtu.be", "vimeo.com", "dailymotion.com",
        "facebook.com", "fb.watch", "instagram.com", "twitter.com",
        "x.com", "tiktok.com", "reddit.com",
        # File hosts
        "drive.google.com", "dropbox.com", "mediafire.com",
        "mega.nz", "pixeldrain.com", "gofile.io",
        # Direct links
        ".pdf", ".docx", ".zip", ".mp4", ".mp3",
    ] + TERABOX_DOMAINS
    return any(s in url for s in supported)

async def resolve_terabox(url: str, session: aiohttp.ClientSession) -> Optional[dict]:
    """
    Resolve TeraBox link to direct download URL.
    Uses multiple API fallbacks.
    """
    apis = [
        f"https://terabox.hnn.workers.dev/?url={url}",
        f"https://terabox-dl.qtcloud.workers.dev/api?link={url}",
        f"https://api.terabox.app/api/get-info?link={url}",
    ]
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://terabox.com/"
    }
    for api in apis:
        try:
            async with session.get(api, headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status == 200:
                    data = await r.json(content_type=None)
                    if data.get("ok") or data.get("status") == "success":
                        return data
        except Exception as e:
            logger.warning(f"TeraBox API {api} failed: {e}")
            continue
    return None

# ──────────────────────────────────────────────
#             DOWNLOAD ENGINE
# ──────────────────────────────────────────────

active_downloads = {}  # user_id -> task

async def download_file_with_progress(
    url: str,
    dest_path: str,
    message,
    session: aiohttp.ClientSession,
    filename: str = "file"
) -> bool:
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=3600)) as r:
            if r.status != 200:
                return False
            total = int(r.headers.get("Content-Length", 0))
            downloaded = 0
            start_time = time.time()
            last_update = 0

            async with aiofiles.open(dest_path, "wb") as f:
                async for chunk in r.content.iter_chunked(1024 * 256):  # 256KB chunks
                    await f.write(chunk)
                    downloaded += len(chunk)
                    now = time.time()

                    # Update progress every 2 seconds
                    if now - last_update >= 2:
                        elapsed = now - start_time
                        speed = downloaded / elapsed if elapsed > 0 else 0
                        remaining = total - downloaded
                        bar = make_progress_bar(downloaded, total)
                        eta = eta_str(remaining, speed)

                        text = (
                            f"⬇️ <b>Downloading...</b>\n"
                            f"📄 <code>{filename[:40]}</code>\n\n"
                            f"{bar}\n"
                            f"📦 {human_size(downloaded)} / {human_size(total) if total else '?'}\n"
                            f"🚀 Speed: <b>{human_speed(speed)}</b>\n"
                            f"⏳ ETA: <b>{eta}</b>"
                        )
                        try:
                            await message.edit_text(text, parse_mode=ParseMode.HTML)
                        except Exception:
                            pass
                        last_update = now
        return True
    except Exception as e:
        logger.error(f"Download error: {e}")
        return False

async def upload_file_with_progress(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    file_path: str,
    progress_msg,
    caption: str = "",
    as_document: bool = True
):
    filename = os.path.basename(file_path)
    file_size = os.path.getsize(file_path)
    start_time = time.time()
    last_update = [0]

    async def progress_callback(current, total):
        now = time.time()
        if now - last_update[0] >= 2:
            elapsed = now - start_time
            speed = current / elapsed if elapsed > 0 else 0
            bar = make_progress_bar(current, total)
            eta = eta_str(total - current, speed)
            text = (
                f"⬆️ <b>Uploading to Telegram...</b>\n"
                f"📄 <code>{filename[:40]}</code>\n\n"
                f"{bar}\n"
                f"📦 {human_size(current)} / {human_size(total)}\n"
                f"🚀 Speed: <b>{human_speed(speed)}</b>\n"
                f"⏳ ETA: <b>{eta}</b>"
            )
            try:
                await progress_msg.edit_text(text, parse_mode=ParseMode.HTML)
            except Exception:
                pass
            last_update[0] = now

    try:
        with open(file_path, "rb") as f:
            if as_document:
                await context.bot.send_document(
                    chat_id=chat_id,
                    document=f,
                    filename=filename,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    write_timeout=300,
                    read_timeout=300,
                )
            else:
                await context.bot.send_video(
                    chat_id=chat_id,
                    video=f,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    write_timeout=300,
                    read_timeout=300,
                )
        return True
    except Exception as e:
        logger.error(f"Upload error: {e}")
        return False

# ──────────────────────────────────────────────
#              YOUTUBE-DL INTEGRATION
# ──────────────────────────────────────────────

async def get_yt_info(url: str) -> Optional[dict]:
    cmd = ["yt-dlp", "--dump-json", "--no-playlist", url]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, _ = await proc.communicate()
        if proc.returncode == 0:
            return json.loads(stdout.decode())
    except Exception as e:
        logger.error(f"yt-dlp info error: {e}")
    return None

async def get_playlist_info(url: str) -> list:
    cmd = ["yt-dlp", "--dump-json", "--flat-playlist", url]
    results = []
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, _ = await proc.communicate()
        for line in stdout.decode().splitlines():
            try:
                results.append(json.loads(line))
            except Exception:
                pass
    except Exception as e:
        logger.error(f"Playlist fetch error: {e}")
    return results

async def download_with_ytdlp(url: str, dest_dir: str, quality: str = "best") -> Optional[str]:
    output_template = os.path.join(dest_dir, "%(title)s.%(ext)s")
    fmt = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best" if quality == "best" \
        else f"bestvideo[height<={quality}]+bestaudio/best[height<={quality}]"
    cmd = [
        "yt-dlp", "-f", fmt, "-o", output_template,
        "--no-playlist", "--merge-output-format", "mp4", url
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    await proc.communicate()
    # Find downloaded file
    for f in Path(dest_dir).iterdir():
        if f.is_file():
            return str(f)
    return None

# ──────────────────────────────────────────────
#              COMMAND HANDLERS
# ──────────────────────────────────────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db = load_db()
    user = get_user(db, update.effective_user.id)
    user["username"] = update.effective_user.username or ""
    user["name"] = update.effective_user.full_name or ""
    save_db(db)

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📥 Download File", switch_inline_query_current_chat=""),
         InlineKeyboardButton("ℹ️ Help", callback_data="help")],
        [InlineKeyboardButton("📊 My Stats", callback_data="mystats"),
         InlineKeyboardButton("⚙️ Settings", callback_data="settings")],
        [InlineKeyboardButton("📢 Updates Channel", url=f"https://t.me/{FORCE_JOIN_CHANNEL.lstrip('@')}")]
    ])
    await update.message.reply_text(
        f"<b>🤖 {BOT_NAME} v{BOT_VERSION}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👋 Welcome, <b>{update.effective_user.first_name}</b>!\n\n"
        f"🌟 <b>Kya kar sakta hoon main?</b>\n"
        f"  ├ 📦 TeraBox links download\n"
        f"  ├ 🎬 YouTube / Instagram / TikTok\n"
        f"  ├ 📄 Direct file links (PDF, ZIP, etc.)\n"
        f"  ├ 📋 Playlist download (multiple videos)\n"
        f"  ├ 🔗 Multiple links ek saath\n"
        f"  └ 📤 Telegram par upload with progress\n\n"
        f"📤 <b>Simply link bhejo, baaki main karunga!</b>\n\n"
        f"📅 Daily Limit: <b>{DAILY_LIMIT} downloads/day</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=kb
    )

async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        f"<b>📖 {BOT_NAME} — Help Guide</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"<b>🔗 Supported Links:</b>\n"
        f"  • TeraBox / TeraboxApp\n"
        f"  • YouTube (video + playlist)\n"
        f"  • Instagram (reel/post)\n"
        f"  • Facebook, TikTok, Twitter/X\n"
        f"  • Vimeo, Dailymotion\n"
        f"  • Google Drive, Dropbox\n"
        f"  • MediaFire, PixelDrain\n"
        f"  • Direct PDF/ZIP/MP4 links\n\n"
        f"<b>📜 Commands:</b>\n"
        f"  /start — Bot start karo\n"
        f"  /help — Yeh message\n"
        f"  /stats — Apni stats dekho\n"
        f"  /cancel — Current download cancel\n"
        f"  /playlist — Playlist download mode\n"
        f"  /batch — Multiple links ek saath\n"
        f"  /settings — Bot settings\n\n"
        f"<b>👑 Admin Commands:</b>\n"
        f"  /admin — Admin panel\n"
        f"  /broadcast — Sab users ko message\n"
        f"  /ban [user_id] — User ban\n"
        f"  /unban [user_id] — User unban\n"
        f"  /addvip [user_id] — VIP add\n"
        f"  /seelimit [user_id] — Limit check\n"
        f"  /setlimit [user_id] [n] — Limit set\n"
        f"  /dbstats — Database stats\n\n"
        f"<b>⚡ Tips:</b>\n"
        f"  • VIP users ka unlimited download hota\n"
        f"  • Daily limit midnight ko reset hoti hai\n"
        f"  • Large files mein progress bar dikhega"
    )
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)

async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db = load_db()
    user = get_user(db, update.effective_user.id)
    reset_daily_if_needed(user)
    vip = "⭐ VIP" if user["vip"] else "👤 Normal"
    limit_text = "∞ Unlimited" if user["vip"] else f"{DAILY_LIMIT - user['downloads_today']} remaining"
    await update.message.reply_text(
        f"<b>📊 Your Statistics</b>\n"
        f"━━━━━━━━━━━━━━━━━\n\n"
        f"🆔 User ID: <code>{update.effective_user.id}</code>\n"
        f"👤 Status: <b>{vip}</b>\n\n"
        f"📅 <b>Today:</b>\n"
        f"  ├ Downloads: {user['downloads_today']}/{DAILY_LIMIT}\n"
        f"  └ Limit Left: <b>{limit_text}</b>\n\n"
        f"📈 <b>All Time:</b>\n"
        f"  ├ Downloads: {user['total_downloads']}\n"
        f"  └ Data: {human_size(user['total_bytes'])}\n\n"
        f"📆 Joined: {user['joined_at'][:10]}",
        parse_mode=ParseMode.HTML
    )

async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid in active_downloads:
        active_downloads[uid].cancel()
        del active_downloads[uid]
        await update.message.reply_text("❌ <b>Download cancel kar diya gaya!</b>", parse_mode=ParseMode.HTML)
    else:
        await update.message.reply_text("⚠️ Koi active download nahi hai.")

# ──────────────────────────────────────────────
#              PLAYLIST HANDLER
# ──────────────────────────────────────────────

async def cmd_playlist(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "📋 <b>Playlist Download</b>\n\n"
            "Usage: <code>/playlist [YouTube Playlist URL]</code>\n\n"
            "Example:\n<code>/playlist https://youtube.com/playlist?list=xxx</code>",
            parse_mode=ParseMode.HTML
        )
        return

    if not await check_force_join(update, context):
        await send_join_message(update)
        return

    url = context.args[0]
    msg = await update.message.reply_text("🔍 <b>Playlist info fetch ho rahi hai...</b>", parse_mode=ParseMode.HTML)
    items = await get_playlist_info(url)

    if not items:
        await msg.edit_text("❌ Playlist nahi mili ya empty hai.")
        return

    text = f"📋 <b>Playlist Found!</b>\n\n🎬 Total Videos: <b>{len(items)}</b>\n\n"
    for i, item in enumerate(items[:10], 1):
        text += f"  {i}. {item.get('title', 'Unknown')[:50]}\n"
    if len(items) > 10:
        text += f"  ... aur {len(items)-10} aur videos\n"

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("⬇️ Sab Download Karo", callback_data=f"pl_all|{url}"),
         InlineKeyboardButton("📝 Select Karo", callback_data=f"pl_select|{url}")],
        [InlineKeyboardButton("❌ Cancel", callback_data="cancel_pl")]
    ])
    await msg.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)

# ──────────────────────────────────────────────
#              BATCH DOWNLOAD
# ──────────────────────────────────────────────

user_batch_mode = {}  # uid -> list of links

async def cmd_batch(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not await check_force_join(update, context):
        await send_join_message(update)
        return

    user_batch_mode[uid] = []
    await update.message.reply_text(
        "📦 <b>Batch Download Mode ON!</b>\n\n"
        "Ab ek ek karke links bhejo.\n"
        "Jab sab ho jaye, /batchstart likhao.",
        parse_mode=ParseMode.HTML
    )

async def cmd_batchstart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    links = user_batch_mode.get(uid, [])
    if not links:
        await update.message.reply_text("⚠️ Koi link nahi mila batch mein.")
        return
    del user_batch_mode[uid]
    msg = await update.message.reply_text(
        f"🚀 <b>Batch Download Start!</b>\n"
        f"📋 Total Links: <b>{len(links)}</b>\n"
        f"Processing...",
        parse_mode=ParseMode.HTML
    )
    for i, link in enumerate(links, 1):
        await msg.edit_text(
            f"📦 <b>Batch Download</b>\n"
            f"📋 {i}/{len(links)} processing...\n"
            f"🔗 <code>{link[:50]}</code>",
            parse_mode=ParseMode.HTML
        )
        fake_update = update
        await process_download(fake_update, context, link)

# ──────────────────────────────────────────────
#              MAIN DOWNLOAD PROCESSOR
# ──────────────────────────────────────────────

async def process_download(update: Update, context: ContextTypes.DEFAULT_TYPE, url: str):
    uid = update.effective_user.id
    chat_id = update.effective_chat.id

    db = load_db()
    user = get_user(db, uid)
    reset_daily_if_needed(user)

    # Ban check
    if user["banned"]:
        await update.effective_message.reply_text("🚫 Aap banned hain. Admin se contact karo.")
        return

    # Daily limit check
    if not user["vip"] and user["downloads_today"] >= DAILY_LIMIT:
        await update.effective_message.reply_text(
            f"⛔ <b>Daily Limit Reached!</b>\n\n"
            f"Aapki aaj ki limit ({DAILY_LIMIT}) khatam ho gayi.\n"
            f"🕛 Limit midnight ko reset hogi.\n\n"
            f"💡 VIP ke liye admin se contact karo: unlimited downloads!",
            parse_mode=ParseMode.HTML
        )
        return

    # Active download check
    if uid in active_downloads and not active_downloads[uid].done():
        await update.effective_message.reply_text(
            "⚠️ Ek download already chal raha hai!\n"
            "/cancel se band karo pehle."
        )
        return

    msg = await update.effective_message.reply_text(
        f"🔍 <b>Link Analyze Ho Raha Hai...</b>\n"
        f"<code>{url[:60]}</code>",
        parse_mode=ParseMode.HTML
    )

    task = asyncio.create_task(_do_download(update, context, url, msg, db, user))
    active_downloads[uid] = task
    try:
        await task
    except asyncio.CancelledError:
        await msg.edit_text("❌ Download cancel ho gaya.")
    finally:
        active_downloads.pop(uid, None)

async def _do_download(update, context, url, msg, db, user):
    uid = update.effective_user.id
    chat_id = update.effective_chat.id
    temp_dir = tempfile.mkdtemp(dir=TEMP_DIR)

    try:
        async with aiohttp.ClientSession() as session:

            # ── TeraBox ──
            if is_terabox_link(url):
                await msg.edit_text("⚙️ <b>TeraBox link process ho raha hai...</b>", parse_mode=ParseMode.HTML)
                data = await resolve_terabox(url, session)
                if not data:
                    await msg.edit_text(
                        "❌ <b>TeraBox link resolve nahi hua!</b>\n\n"
                        "Possible reasons:\n"
                        "• Link expired ho gaya\n"
                        "• Private file hai\n"
                        "• API down hai\n\n"
                        "Thodi der baad try karo.",
                        parse_mode=ParseMode.HTML
                    )
                    return

                direct_url = (
                    data.get("download_link") or
                    data.get("direct_link") or
                    data.get("url") or
                    (data.get("list", [{}])[0].get("dlink") if data.get("list") else None)
                )
                filename = (
                    data.get("filename") or
                    data.get("name") or
                    url.split("/")[-1] or
                    "terabox_file"
                )
                file_size = data.get("size", 0)

                if not direct_url:
                    await msg.edit_text("❌ Direct download URL nahi mila.")
                    return

                if file_size and file_size > MAX_FILE_SIZE_MB * 1024 * 1024:
                    await msg.edit_text(
                        f"❌ File size limit exceed!\n"
                        f"File: {human_size(file_size)}\n"
                        f"Limit: {MAX_FILE_SIZE_MB} MB"
                    )
                    return

                dest = os.path.join(temp_dir, filename)
                await msg.edit_text(
                    f"⬇️ <b>Download Shuru...</b>\n"
                    f"📄 {filename[:40]}\n"
                    f"📦 Size: {human_size(file_size) if file_size else 'Unknown'}",
                    parse_mode=ParseMode.HTML
                )
                ok = await download_file_with_progress(direct_url, dest, msg, session, filename)

            # ── yt-dlp supported ──
            else:
                await msg.edit_text("⚙️ <b>Link info fetch ho rahi hai...</b>", parse_mode=ParseMode.HTML)
                info = await get_yt_info(url)
                if info:
                    filename = f"{info.get('title', 'video')}.mp4"
                    filename = re.sub(r'[\\/*?:"<>|]', "_", filename)
                    dest = os.path.join(temp_dir, filename)
                    await msg.edit_text(
                        f"⬇️ <b>Download Shuru...</b>\n"
                        f"📄 {filename[:40]}\n"
                        f"⏱ Duration: {info.get('duration_string', '?')}",
                        parse_mode=ParseMode.HTML
                    )
                    result = await download_with_ytdlp(url, temp_dir)
                    dest = result
                    ok = dest is not None
                else:
                    # Try direct download
                    filename = url.split("/")[-1].split("?")[0] or "file"
                    dest = os.path.join(temp_dir, filename)
                    ok = await download_file_with_progress(url, dest, msg, session, filename)

            if not ok or not dest or not os.path.exists(dest):
                await msg.edit_text(
                    "❌ <b>Download fail ho gaya!</b>\n\n"
                    "• Link check karo\n"
                    "• Thodi der baad try karo",
                    parse_mode=ParseMode.HTML
                )
                return

            file_size = os.path.getsize(dest)
            filename = os.path.basename(dest)

            # Upload to Telegram
            await msg.edit_text(
                f"✅ <b>Download Complete!</b>\n"
                f"📦 {human_size(file_size)}\n\n"
                f"⬆️ Telegram par upload ho raha hai...",
                parse_mode=ParseMode.HTML
            )

            caption = (
                f"📄 <b>{filename}</b>\n"
                f"📦 Size: {human_size(file_size)}\n"
                f"🔗 Source: <code>{url[:60]}</code>\n\n"
                f"⚡ <i>Downloaded via {BOT_NAME}</i>"
            )

            ext = os.path.splitext(filename)[1].lower()
            as_video = ext in [".mp4", ".mkv", ".avi", ".mov", ".webm"]

            upload_ok = await upload_file_with_progress(
                context, chat_id, dest, msg, caption, as_document=not as_video
            )

            if upload_ok:
                # Update stats
                user["downloads_today"] += 1
                user["total_downloads"] += 1
                user["total_bytes"] += file_size
                db["stats"]["total_downloads"] += 1
                db["stats"]["total_bytes"] += file_size
                save_db(db)

                await msg.edit_text(
                    f"✅ <b>Done! Successfully uploaded!</b>\n"
                    f"📦 {human_size(file_size)}\n"
                    f"📊 Aaj ke downloads: {user['downloads_today']}/{DAILY_LIMIT}",
                    parse_mode=ParseMode.HTML
                )

                # Log to channel
                if LOG_CHANNEL_ID:
                    try:
                        await context.bot.send_message(
                            LOG_CHANNEL_ID,
                            f"📥 New Download\n"
                            f"👤 User: {update.effective_user.full_name} [{uid}]\n"
                            f"📄 File: {filename}\n"
                            f"📦 Size: {human_size(file_size)}\n"
                            f"🔗 URL: {url[:80]}"
                        )
                    except Exception:
                        pass
            else:
                await msg.edit_text("❌ Upload fail ho gaya. Dobara try karo.")

    except Exception as e:
        logger.error(f"Download error for {uid}: {e}", exc_info=True)
        await msg.edit_text(f"❌ Error: <code>{str(e)[:100]}</code>", parse_mode=ParseMode.HTML)
    finally:
        # Cleanup temp files
        import shutil
        try:
            shutil.rmtree(temp_dir, ignore_errors=True)
        except Exception:
            pass

# ──────────────────────────────────────────────
#              MESSAGE HANDLER
# ──────────────────────────────────────────────

URL_PATTERN = re.compile(
    r"https?://[^\s<>\"{}|\\^`\[\]]+"
)

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return

    uid = update.effective_user.id
    text = update.message.text.strip()

    # Batch mode: collect links
    if uid in user_batch_mode:
        urls = URL_PATTERN.findall(text)
        if urls:
            user_batch_mode[uid].extend(urls)
            await update.message.reply_text(
                f"✅ {len(urls)} link(s) batch mein add hua.\n"
                f"Total: {len(user_batch_mode[uid])}\n"
                f"Sab ho jaye to /batchstart likho."
            )
        return

    urls = URL_PATTERN.findall(text)
    if not urls:
        return

    # Force join check
    if not await check_force_join(update, context):
        await send_join_message(update)
        return

    # Multiple links
    if len(urls) > 1:
        await update.message.reply_text(
            f"🔗 <b>{len(urls)} links mili!</b>\n"
            f"Ek ek karke download karenge...",
            parse_mode=ParseMode.HTML
        )
        for url in urls[:5]:  # max 5 at a time
            await process_download(update, context, url)
    else:
        await process_download(update, context, urls[0])

# ──────────────────────────────────────────────
#              CALLBACK HANDLERS
# ──────────────────────────────────────────────

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data == "check_join":
        if await check_force_join(update, context):
            await query.edit_message_text(
                "✅ <b>Channel join ho gaya!</b>\n\n"
                "Ab bot use kar sakte ho. Link bhejo!",
                parse_mode=ParseMode.HTML
            )
        else:
            await query.answer("❌ Abhi join nahi kiya!", show_alert=True)

    elif data == "help":
        await cmd_help(update, context)

    elif data == "mystats":
        await cmd_stats(update, context)

    elif data == "settings":
        uid = update.effective_user.id
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔔 Notifications: ON", callback_data="toggle_notif")],
            [InlineKeyboardButton("📁 Default: Document", callback_data="toggle_format")],
            [InlineKeyboardButton("🔙 Back", callback_data="back_main")]
        ])
        await query.edit_message_text(
            "⚙️ <b>Settings</b>\n\n"
            "Apni preferences set karo:",
            parse_mode=ParseMode.HTML,
            reply_markup=kb
        )

    elif data.startswith("pl_all|"):
        url = data.split("|", 1)[1]
        await query.edit_message_text("🚀 Playlist download shuru ho rahi hai...")
        items = await get_playlist_info(url)
        for i, item in enumerate(items):
            item_url = item.get("url") or item.get("webpage_url", "")
            if item_url:
                await query.message.reply_text(f"⬇️ Downloading {i+1}/{len(items)}: {item.get('title', '')[:40]}")
                await process_download(update, context, item_url)

    elif data == "cancel_pl":
        await query.edit_message_text("❌ Playlist download cancel.")

# ──────────────────────────────────────────────
#              ADMIN PANEL
# ──────────────────────────────────────────────

def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS

async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("🚫 Admin only!")
        return

    db = load_db()
    total_users = len(db["users"])
    total_dl = db["stats"]["total_downloads"]
    total_bytes = db["stats"]["total_bytes"]
    banned = sum(1 for u in db["users"].values() if u.get("banned"))
    vips = sum(1 for u in db["users"].values() if u.get("vip"))

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("👥 Users List", callback_data="adm_users"),
         InlineKeyboardButton("📊 Full Stats", callback_data="adm_stats")],
        [InlineKeyboardButton("📢 Broadcast", callback_data="adm_broadcast"),
         InlineKeyboardButton("🚫 Banned List", callback_data="adm_banned")],
        [InlineKeyboardButton("⭐ VIP List", callback_data="adm_vip"),
         InlineKeyboardButton("🔧 Bot Settings", callback_data="adm_settings")],
    ])

    await update.message.reply_text(
        f"<b>👑 Admin Panel</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📊 <b>Overview:</b>\n"
        f"  👥 Total Users: <b>{total_users}</b>\n"
        f"  📥 Total Downloads: <b>{total_dl}</b>\n"
        f"  📦 Total Data: <b>{human_size(total_bytes)}</b>\n"
        f"  🚫 Banned: <b>{banned}</b>\n"
        f"  ⭐ VIP: <b>{vips}</b>\n\n"
        f"<b>Commands:</b>\n"
        f"  /ban [id] — Ban user\n"
        f"  /unban [id] — Unban\n"
        f"  /addvip [id] — VIP add\n"
        f"  /removevip [id] — VIP remove\n"
        f"  /setlimit [id] [n] — Custom limit\n"
        f"  /broadcast [msg] — Sab ko msg\n"
        f"  /dbstats — DB stats",
        parse_mode=ParseMode.HTML,
        reply_markup=kb
    )

async def cmd_ban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Usage: /ban [user_id]")
        return
    target = int(context.args[0])
    db = load_db()
    user = get_user(db, target)
    user["banned"] = True
    save_db(db)
    await update.message.reply_text(f"🚫 User <code>{target}</code> banned!", parse_mode=ParseMode.HTML)

async def cmd_unban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Usage: /unban [user_id]")
        return
    target = int(context.args[0])
    db = load_db()
    user = get_user(db, target)
    user["banned"] = False
    save_db(db)
    await update.message.reply_text(f"✅ User <code>{target}</code> unbanned!", parse_mode=ParseMode.HTML)

async def cmd_addvip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Usage: /addvip [user_id]")
        return
    target = int(context.args[0])
    db = load_db()
    user = get_user(db, target)
    user["vip"] = True
    save_db(db)
    await update.message.reply_text(f"⭐ User <code>{target}</code> VIP ban gaya!", parse_mode=ParseMode.HTML)
    try:
        await context.bot.send_message(target, "⭐ Congratulations! Aapko VIP access mil gaya! Unlimited downloads!")
    except Exception:
        pass

async def cmd_removevip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Usage: /removevip [user_id]")
        return
    target = int(context.args[0])
    db = load_db()
    user = get_user(db, target)
    user["vip"] = False
    save_db(db)
    await update.message.reply_text(f"User <code>{target}</code> VIP remove!", parse_mode=ParseMode.HTML)

async def cmd_setlimit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if len(context.args) < 2:
        await update.message.reply_text("Usage: /setlimit [user_id] [limit]")
        return
    target = int(context.args[0])
    limit = int(context.args[1])
    db = load_db()
    user = get_user(db, target)
    user["custom_limit"] = limit
    save_db(db)
    await update.message.reply_text(f"✅ User <code>{target}</code> ka limit {limit} set!", parse_mode=ParseMode.HTML)

async def cmd_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Usage: /broadcast [message]")
        return
    text = " ".join(context.args)
    db = load_db()
    sent = 0
    failed = 0
    msg = await update.message.reply_text(f"📢 Broadcasting to {len(db['users'])} users...")
    for uid_str in db["users"]:
        try:
            await context.bot.send_message(
                int(uid_str),
                f"📢 <b>Message from Admin:</b>\n\n{text}",
                parse_mode=ParseMode.HTML
            )
            sent += 1
            await asyncio.sleep(0.05)
        except Exception:
            failed += 1
    await msg.edit_text(f"✅ Broadcast done!\n📨 Sent: {sent}\n❌ Failed: {failed}")

async def cmd_dbstats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    db = load_db()
    total_users = len(db["users"])
    active_today = sum(
        1 for u in db["users"].values()
        if u.get("last_reset") == str(datetime.now().date()) and u.get("downloads_today", 0) > 0
    )
    await update.message.reply_text(
        f"<b>🗃️ Database Stats</b>\n\n"
        f"👥 Total Users: {total_users}\n"
        f"📅 Active Today: {active_today}\n"
        f"📥 Total Downloads: {db['stats']['total_downloads']}\n"
        f"📦 Total Data Served: {human_size(db['stats']['total_bytes'])}",
        parse_mode=ParseMode.HTML
    )

# ──────────────────────────────────────────────
#              DOCUMENT / FILE RECEIVED
# ──────────────────────────────────────────────

async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle documents sent to bot (re-upload with info)"""
    if not await check_force_join(update, context):
        await send_join_message(update)
        return
    doc = update.message.document
    if doc:
        await update.message.reply_text(
            f"📄 <b>Document received!</b>\n"
            f"Name: <code>{doc.file_name}</code>\n"
            f"Size: {human_size(doc.file_size)}\n\n"
            f"Agar aap isko download karke rakhna chahte ho,\n"
            f"to direct link bhejo.",
            parse_mode=ParseMode.HTML
        )

# ──────────────────────────────────────────────
#              BOT SETUP & RUN
# ──────────────────────────────────────────────

async def post_init(app: Application):
    await app.bot.set_my_commands([
        BotCommand("start", "Bot start karo"),
        BotCommand("help", "Help guide"),
        BotCommand("stats", "Apni stats dekho"),
        BotCommand("cancel", "Current download cancel"),
        BotCommand("playlist", "Playlist download"),
        BotCommand("batch", "Multiple links batch download"),
        BotCommand("batchstart", "Batch download shuru karo"),
        BotCommand("admin", "Admin panel"),
    ])
    logger.info(f"✅ {BOT_NAME} v{BOT_VERSION} started!")

def main():
    os.makedirs(TEMP_DIR, exist_ok=True)

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    # Command handlers
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("cancel", cmd_cancel))
    app.add_handler(CommandHandler("playlist", cmd_playlist))
    app.add_handler(CommandHandler("batch", cmd_batch))
    app.add_handler(CommandHandler("batchstart", cmd_batchstart))

    # Admin commands
    app.add_handler(CommandHandler("admin", cmd_admin))
    app.add_handler(CommandHandler("ban", cmd_ban))
    app.add_handler(CommandHandler("unban", cmd_unban))
    app.add_handler(CommandHandler("addvip", cmd_addvip))
    app.add_handler(CommandHandler("removevip", cmd_removevip))
    app.add_handler(CommandHandler("setlimit", cmd_setlimit))
    app.add_handler(CommandHandler("broadcast", cmd_broadcast))
    app.add_handler(CommandHandler("dbstats", cmd_dbstats))

    # Message handlers
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))

    # Callback
    app.add_handler(CallbackQueryHandler(callback_handler))

    logger.info(f"🚀 Starting {BOT_NAME}...")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
