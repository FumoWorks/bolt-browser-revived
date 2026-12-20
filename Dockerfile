FROM python:3.11-slim

ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONUNBUFFERED=1
ENV BIND_HOST=0.0.0.0
ENV PUBLIC_HOST=127.0.0.1
ENV SOCKET_PORT=1080
ENV HTTP_PORT=8080

COPY --from=denoland/deno:bin /deno /usr/local/bin/deno

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    chromium \
    fonts-dejavu-core \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir pillow yt-dlp

WORKDIR /app
COPY bolt_server.py bolt_fonts.py bolt_desktop.py ./

EXPOSE 1080 8080

CMD ["python", "-u", "bolt_server.py"]
