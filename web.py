import os
import re
import asyncio
import tempfile
import logging
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import ValidationError

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, Update
from aiogram.exceptions import TelegramRetryAfter, TelegramBadRequest

from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
log = logging.getLogger("web")

BOT_TOKEN = os.environ.get("BOT_TOKEN")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET")  # path segment
PORT = int(os.environ.get("PORT", "8000"))
BASE_URL = os.environ.get("BASE_URL")
RENDER_EXTERNAL_URL = os.environ.get("RENDER_EXTERNAL_URL")  # Render sets this

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is not set")

bot = Bot(BOT_TOKEN, parse_mode="HTML")
dp = Dispatcher()
rt = Router()
dp.include_router(rt)

YOUTUBE_REGEX = re.compile(
    r"""
    (https?://)?(www\.)?(
        youtu\.be/|
        youtube\.com/
    )
    (
        watch\?v=[\w\-]{11}([^\s]*)?|
        shorts/[\w\-]{11}|
        live/[\w\-]{11}|
        playlist\?list=[\w\-]+
    )
    """.replace("\n", ""),
    re.VERBOSE
)

def is_youtube_url(text: str) -> bool:
    return bool(YOUTUBE_REGEX.search(text))

@asynccontextmanager
async def tmpdir(prefix="yt_"):
    d = tempfile.mkdtemp(prefix=prefix)
    try:
        yield d
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)

async def download_with_ytdlp(url: str, kind: str, workdir: str) -> dict:
    import asyncio.subprocess as asp
    import json
    if kind == "video":
        ytdlp_args = [
            "yt-dlp",
            "-f", "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/best",
            "--merge-output-format", "mp4",
            "--recode-video", "mp4",
            "--no-playlist",
            "--no-warnings",
            "--restrict-filenames",
            "-o", "%(title).200B.%(ext)s",
            "--print-json",
            url
        ]
    else:
        ytdlp_args = [
            "yt-dlp",
            "-f", "bestaudio/best",
            "--extract-audio",
            "--audio-format", "m4a",
            "--audio-quality", "0",
            "--no-playlist",
            "--no-warnings",
            "--restrict-filenames",
            "-o", "%(title).200B.%(ext)s",
            "--print-json",
            url
        ]

    proc = await asp.create_subprocess_exec(
        *ytdlp_args, cwd=workdir,
        stdout=asp.PIPE, stderr=asp.PIPE
    )
    out, err = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp failed: {err.decode('utf-8', 'ignore') or out.decode('utf-8','ignore')}")

    meta = None
    for line in out.decode().splitlines():
        try:
            meta = json.loads(line)
        except json.JSONDecodeError:
            continue
    if not meta:
        raise RuntimeError("Failed to parse yt-dlp output JSON.")

    filepath = None
    for key in ("_filename", "filename"):
        if key in meta:
            filepath = os.path.join(workdir, meta[key]) if not os.path.isabs(meta[key]) else meta[key]
            break
    if not filepath or not os.path.exists(filepath):
        candidates = [os.path.join(workdir, f) for f in os.listdir(workdir)]
        candidates = [p for p in candidates if os.path.isfile(p)]
        if not candidates:
            raise RuntimeError("Downloaded file not found.")
        filepath = max(candidates, key=lambda p: os.path.getsize(p))

    stat = os.stat(filepath)
    return {
        "filepath": filepath,
        "title": meta.get("title") or os.path.basename(filepath),
        "duration": meta.get("duration"),
        "filesize": stat.st_size
    }

async def send_with_retry(send_coro_factory, attempts=3):
    last_exc = None
    for _ in range(attempts):
        try:
            return await send_coro_factory()
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
            last_exc = e
        except TelegramBadRequest as e:
            last_exc = e
            break
    if last_exc:
        raise last_exc

# --- Handlers ---
@rt.message(Command("start"))
async def start_cmd(msg: Message):
    await msg.answer(
        "Пришли ссылку на YouTube — я верну медиафайл.\n"
        "• Просто пришли ссылку — пришлю ВИДЕО (MP4)\n"
        "• Используй: <code>/audio &lt;ссылка&gt;</code> — пришлю АУДИО (M4A)\n"
        "Поддерживаются обычные ролики, shorts, live (если есть запись)."
    )

@rt.message(Command("audio"))
async def audio_cmd(msg: Message, command: CommandObject):
    url = (command.args or "").strip()
    if not url or not is_youtube_url(url):
        await msg.answer("Дай корректную ссылку YouTube после команды: <code>/audio https://youtube.com/...</code>")
        return
    await process_url(msg, url, kind="audio")

@rt.message(F.text.func(lambda t: t and is_youtube_url(t)))
async def on_url(msg: Message):
    url = msg.text.strip()
    await process_url(msg, url, kind="video")

@rt.message()
async def fallback(msg: Message):
    await msg.reply("Пришли ссылку на YouTube. Для аудио — команда: <code>/audio &lt;ссылка&gt;</code>")

async def process_url(msg: Message, url: str, kind: str = "video"):
    info = await msg.reply("⏬ Скачиваю…")
    try:
        async with tmpdir() as workdir:
            meta = await download_with_ytdlp(url, kind, workdir)
            path = meta["filepath"]
            size_mb = meta["filesize"] / (1024 * 1024)

            if meta["filesize"] > 1_950_000_000:
                await info.edit_text(
                    f"Файл слишком большой (~{size_mb:.1f} MB). Лимит ботов ~2 ГБ. "
                    f"Попробуй /audio или более короткое видео."
                )
                return

            caption = f"<b>{meta['title']}</b>"
            await info.edit_text("🚚 Отправляю…")

            async def do_send():
                if kind == "video":
                    return await msg.answer_video(
                        video=open(path, "rb"),
                        caption=caption,
                        supports_streaming=True
                    )
                else:
                    try:
                        return await msg.answer_audio(
                            audio=open(path, "rb"),
                            caption=caption,
                            title=meta["title"]
                        )
                    except TelegramBadRequest:
                        return await msg.answer_document(
                            document=open(path, "rb"),
                            caption=caption
                        )

            try:
                await send_with_retry(do_send)
                await info.delete()
            except TelegramBadRequest:
                await msg.answer_document(document=open(path, "rb"), caption=caption)
                await info.delete()

    except Exception as e:
        log.exception("processing failed")
        await info.edit_text("⚠️ Ошибка: <code>%s</code>" % (str(e)[:400]))

# --- FastAPI app & webhook integration ---
app = FastAPI()

@app.get("/healthz", response_class=PlainTextResponse)
async def healthz():
    return "ok"

@app.post("/webhook/{secret}")
async def telegram_webhook(secret: str, request: Request):
    if secret != (WEBHOOK_SECRET or ""):
        raise HTTPException(status_code=403, detail="forbidden")

    try:
        data = await request.json()
        update = Update.model_validate(data)
    except (ValidationError, Exception) as e:
        log.warning("Bad update: %s", e)
        raise HTTPException(status_code=400, detail="bad update") from e

    await dp.feed_update(bot, update)
    return {"status": "ok"}

async def setup_webhook():
    # Determine public base URL
    base = BASE_URL or RENDER_EXTERNAL_URL
    if not base:
        log.warning("No BASE_URL/RENDER_EXTERNAL_URL provided; webhook will not be set automatically.")
        return
    url = base.rstrip("/") + f"/webhook/{WEBHOOK_SECRET}"
    try:
        current = await bot.get_webhook_info()
        if current.url != url:
            await bot.set_webhook(url, drop_pending_updates=True)
            log.info("Webhook set: %s", url)
        else:
            log.info("Webhook already set: %s", url)
    except Exception as e:
        log.error("Failed to set webhook: %s", e)

@app.on_event("startup")
async def on_startup():
    await setup_webhook()
