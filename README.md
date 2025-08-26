# Telegram YouTube Downloader Bot (Webhook + Docker)

Готовый проект бота для Telegram, который принимает ссылку на YouTube и отдаёт видео (MP4) или аудио (M4A). 
Заточен под деплой на **Render (Free Web Service)**: вебхук, Dockerfile, healthcheck.

## Команды
- Просто пришлите ссылку YouTube — бот вернёт **видео (MP4)**.
- `/audio <ссылка>` — бот вернёт **аудио (M4A)**.

## Быстрый старт локально
```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # заполните BOT_TOKEN и WEBHOOK_SECRET
uvicorn web:app --reload
```
Откройте публичный URL (например, через ngrok) и зарегистрируйте вебхук:
```bash
curl "https://api.telegram.org/bot$BOT_TOKEN/setWebhook?url=$PUBLIC_URL/webhook/$WEBHOOK_SECRET"
```

## Деплой на Render
1. Создайте новый **Web Service** → подключите репозиторий с этим проектом.
2. Выберите **Free** план.
3. В Environment добавьте переменные `BOT_TOKEN`, `WEBHOOK_SECRET`.
4. Render заполнит `RENDER_EXTERNAL_URL` (например, `https://your-app.onrender.com`).
5. Во время старта приложение само зарегистрирует/обновит вебхук на `<RENDER_EXTERNAL_URL>/webhook/<WEBHOOK_SECRET>`.

## Лимиты
- Free-инстанс Render «засыпает» через ~15 минут без трафика и просыпается на входящий HTTP.
- Ограничение размера файла в Telegram для ботов ~2 ГБ; бот предупредит, если итоговый файл больше.
# youtube-bot
