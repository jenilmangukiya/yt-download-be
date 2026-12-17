# YouTube Downloader Backend

FastAPI API using yt-dlp and FFmpeg. Use only for videos you are authorized to download; it does not bypass access restrictions.

## Requirements

- Python 3.10+
- FFmpeg on `PATH`
- Deno 2 on `PATH` for current YouTube JavaScript challenges

## Run locally

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload
```

The API exposes `POST /formats` and `POST /download`. Set `FRONTEND_ORIGIN` to the deployed frontend origin to allow browser requests from it; it defaults to `http://localhost:5173`.
