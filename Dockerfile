FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STATE_DIR=/data \
    WORK_DIR=/work \
    DELME_DIR=/delme \
    PLEX_MOVIES_DIR=/media/movies \
    PLEX_ANIME_DIR=/media/anime \
    WEB_PORT=8080 \
    HF_HOME=/data/models

# ffmpeg/ffprobe pour la vidéo et l'audio ; mkvmerge (mkvtoolnix) pour la fusion MKV.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg mkvtoolnix \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY static ./static

EXPOSE 8080

CMD ["python", "-m", "app"]
