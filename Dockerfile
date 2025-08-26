FROM python:3.11-slim

# System deps (ffmpeg for yt-dlp audio/video processing)
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt /app/
RUN pip install --no-cache-dir -r requirements.txt

COPY . /app

# FastAPI will listen on $PORT (Render provides it). Default 8000 for local.
ENV PORT=8000
EXPOSE 8000

# Start the ASGI server
CMD ["uvicorn", "web:app", "--host", "0.0.0.0", "--port", "8000"]
