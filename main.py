import json
import logging
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import yt_dlp
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

APP_DIR = Path(__file__).resolve().parent
WORK_DIR = Path(os.getenv("WORK_DIR", APP_DIR / "studio-data" / "work"))
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", APP_DIR / "studio-data" / "renders"))
UPLOAD_DIR = WORK_DIR / "uploads"
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(1024 * 1024 * 1024)))
MAX_CLIPS_PER_JOB = 10
MAX_CLIP_SECONDS = 58
ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm"}

for directory in (WORK_DIR, OUTPUT_DIR, UPLOAD_DIR):
    directory.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="SoheilClipper Studio API", version="1.0.0")
logger = logging.getLogger(__name__)
allowed_origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)
app.mount("/files", StaticFiles(directory=str(OUTPUT_DIR)), name="files")


class ClipRange(BaseModel):
    start: str | float | int = Field(description="زمان شروع، مثل 00:01:15 یا 75")
    end: str | float | int = Field(description="زمان پایان، مثل 00:01:55 یا 115")
    title: str = Field(default="کلیپ کوتاه", max_length=100)
    hook: str = Field(default="", max_length=180)
    reason: str = Field(default="", max_length=300)


class RenderRequest(BaseModel):
    source_id: str | None = None
    youtube_url: str | None = None
    clips: list[ClipRange] = Field(min_length=1, max_length=MAX_CLIPS_PER_JOB)
    mode: Literal["crop_center", "blur_bg"] = "crop_center"


class AnalyzeRequest(BaseModel):
    source_id: str | None = None
    youtube_url: str | None = None
    min_seconds: int = Field(default=25, ge=5, le=58)
    max_seconds: int = Field(default=58, ge=5, le=58)
    max_clips: int = Field(default=5, ge=1, le=MAX_CLIPS_PER_JOB)


class YoutubeImportRequest(BaseModel):
    youtube_url: str


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r"[^\w\s-]", "", name, flags=re.UNICODE).strip()
    cleaned = re.sub(r"[-\s]+", "_", cleaned)
    return cleaned[:40] or "short_clip"


def parse_time_to_seconds(value: str | float | int) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    parts = text.split(":")
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    raise ValueError(f"فرمت تایم‌کد نامعتبر است: {value}")


def validate_youtube_url(url: str) -> str:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    allowed_hosts = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
    if parsed.scheme not in {"http", "https"} or host not in allowed_hosts:
        raise HTTPException(
            status_code=400, detail="فقط لینک ویدئوی عمومی YouTube پذیرفته می‌شود."
        )
    return url.strip()


def youtube_download_error_message(error: Exception) -> str:
    message = str(error).casefold()
    if "not a bot" in message or "sign in to confirm" in message:
        return (
            "YouTube دریافت خودکار این ویدئو را مسدود کرده است. "
            "برای ادامه، فایل اصلی ویدئو یا نسخه‌ای را که مجاز به استفاده از آن هستید "
            "از دستگاه خود بارگذاری کنید. برنامه از ورود به حساب یا دورزدن محدودیت "
            "YouTube پشتیبانی نمی‌کند."
        )
    return f"دریافت ویدئو انجام نشد: {str(error)[:250]}"


def get_uploaded_source(source_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9-]{36}", source_id):
        raise HTTPException(status_code=400, detail="شناسه فایل معتبر نیست.")
    source_dir = UPLOAD_DIR / source_id
    candidates = [
        path
        for path in source_dir.iterdir()
        if path.is_file() and path.suffix.lower() in ALLOWED_VIDEO_EXTENSIONS
    ] if source_dir.is_dir() else []
    if not candidates:
        raise HTTPException(status_code=404, detail="فایل ویدئو پیدا نشد.")
    return candidates[0]


def download_youtube_video(url: str, job_dir: Path) -> Path:
    safe_url = validate_youtube_url(url)
    output_template = str(job_dir / "source.%(ext)s")
    options = {
        "format": "bv*[height<=1080]+ba/b[height<=1080]/b",
        "outtmpl": output_template,
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "max_filesize": MAX_UPLOAD_BYTES,
        "socket_timeout": 30,
    }
    with yt_dlp.YoutubeDL(options) as downloader:
        downloader.download([safe_url])
    files = sorted(job_dir.glob("source.*"))
    if not files:
        raise RuntimeError("فایل دانلودشده پیدا نشد.")
    return files[0]


def probe_video(path: Path) -> dict:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:format_tags=title:stream=codec_type,width,height",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    data = json.loads(result.stdout)
    duration = float(data.get("format", {}).get("duration", 0))
    video_stream = next(
        (stream for stream in data.get("streams", []) if stream.get("codec_type") == "video"),
        {},
    )
    if duration <= 0 or not video_stream:
        raise ValueError("فایل، ویدئوی قابل پردازش نیست.")
    return {
        "duration": duration,
        "width": video_stream.get("width"),
        "height": video_stream.get("height"),
        "title": data.get("format", {}).get("tags", {}).get("title", path.stem),
    }


def resolve_source(source_id: str | None, youtube_url: str | None, job_dir: Path) -> Path:
    if bool(source_id) == bool(youtube_url):
        raise HTTPException(
            status_code=400, detail="یک فایل بارگذاری‌شده یا لینک YouTube وارد کنید."
        )
    if source_id:
        return get_uploaded_source(source_id)
    try:
        return download_youtube_video(youtube_url or "", job_dir)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=youtube_download_error_message(exc),
        ) from exc


def analyze_with_gemini(path: Path, request: AnalyzeRequest) -> list[dict]:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(
            status_code=503,
            detail="برای تحلیل هوشمند، GEMINI_API_KEY را در محیط سرور تنظیم کنید.",
        )
    try:
        from google import genai
    except ImportError as exc:
        raise HTTPException(
            status_code=503,
            detail="وابستگی Gemini نصب نیست؛ requirements.txt را نصب کنید.",
        ) from exc

    client = genai.Client(api_key=api_key)
    prompt = f"""
Analyze this video and return only a JSON object with a "clips" array containing up to
{request.max_clips} distinct, compelling short-video moments. Each clip must be
between {request.min_seconds} and {request.max_seconds} seconds, use seconds from the
original video, avoid overlap, and contain: start (number), end (number), title
(Persian, concise), hook (Persian opening line grounded in the actual footage), and
reason (short Persian explanation). Prefer clear, complete ideas and avoid claims not
supported by the video. Do not invent speech, quotations, or events.
"""
    uploaded_file = None
    try:
        uploaded_file = client.files.upload(file=str(path))
        deadline = time.monotonic() + 300
        while getattr(getattr(uploaded_file, "state", None), "name", "") == "PROCESSING":
            if time.monotonic() >= deadline:
                raise TimeoutError("آماده‌سازی فایل ویدئو برای Gemini بیش از حد طول کشید.")
            time.sleep(2)
            uploaded_file = client.files.get(name=uploaded_file.name)
        if getattr(getattr(uploaded_file, "state", None), "name", "") == "FAILED":
            raise RuntimeError("Gemini نتوانست فایل ویدئو را آماده کند.")
        response = client.models.generate_content(
            model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
            contents=[uploaded_file, prompt],
            config={"response_mime_type": "application/json"},
        )
        response_text = response.text or ""
        payload = json.loads(response_text)
        clips = payload.get("clips")
        if not isinstance(clips, list):
            raise ValueError("Gemini did not return a clips array.")
        duration = probe_video(path)["duration"]
        valid = []
        for clip in clips[: request.max_clips]:
            start = float(clip["start"])
            end = float(clip["end"])
            if (
                start < 0
                or end <= start
                or end > duration
                or end - start < request.min_seconds
                or end - start > request.max_seconds
            ):
                continue
            valid.append(
                {
                    "start": round(start, 2),
                    "end": round(end, 2),
                    "title": str(clip.get("title", "کلیپ کوتاه"))[:100],
                    "hook": str(clip.get("hook", ""))[:180],
                    "reason": str(clip.get("reason", ""))[:300],
                }
            )
        if not valid:
            raise ValueError("مدل کلیپ معتبری در بازه زمانی انتخاب‌شده برنگرداند.")
        return valid
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"تحلیل Gemini موفق نبود: {str(exc)[:300]}",
        ) from exc
    finally:
        if uploaded_file is not None:
            try:
                client.files.delete(name=uploaded_file.name)
            except Exception as exc:
                logger.warning("Could not remove temporary Gemini upload: %s", exc)


def render_vertical_short(
    source_path: Path,
    output_path: Path,
    start_seconds: float,
    end_seconds: float,
    mode: str,
) -> None:
    if start_seconds < 0 or end_seconds <= start_seconds:
        raise ValueError("زمان شروع و پایان معتبر نیست.")
    duration = end_seconds - start_seconds
    if duration > MAX_CLIP_SECONDS:
        raise ValueError(f"مدت هر کلیپ نمی‌تواند بیشتر از {MAX_CLIP_SECONDS} ثانیه باشد.")
    if mode == "blur_bg":
        filter_complex = (
            "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,boxblur=20:5[bg];"
            "[0:v]scale=1080:-2:force_original_aspect_ratio=decrease[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p"
        )
        filters = ["-filter_complex", filter_complex]
    else:
        filters = [
            "-vf",
            "scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,format=yuv420p",
        ]
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        str(start_seconds),
        "-i",
        str(source_path),
        "-t",
        str(duration),
        *filters,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    subprocess.run(
        command, check=True, capture_output=True, text=True, timeout=600
    )


@app.get("/api/health")
def health_check():
    return {"status": "ok", "service": "SoheilClipper Studio API"}


@app.post("/api/videos/upload")
async def upload_video(video: UploadFile = File(...)):
    extension = Path(video.filename or "").suffix.lower()
    if extension not in ALLOWED_VIDEO_EXTENSIONS:
        raise HTTPException(
            status_code=415, detail="فرمت مجاز: MP4، MOV، MKV یا WebM."
        )
    source_id = str(uuid.uuid4())
    source_dir = UPLOAD_DIR / source_id
    source_dir.mkdir(parents=True)
    target_path = source_dir / f"source{extension}"
    total_bytes = 0
    try:
        with target_path.open("wb") as target:
            while chunk := await video.read(1024 * 1024):
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413, detail="حجم فایل از سقف یک گیگابایت بیشتر است."
                    )
                target.write(chunk)
        metadata = probe_video(target_path)
    except HTTPException:
        shutil.rmtree(source_dir, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(source_dir, ignore_errors=True)
        raise HTTPException(
            status_code=400,
            detail=f"فایل ویدئو قابل خواندن نیست: {str(exc)[:200]}",
        ) from exc
    finally:
        await video.close()
    return {
        "source_id": source_id,
        "filename": video.filename,
        "size_bytes": total_bytes,
        **metadata,
    }


@app.post("/api/videos/import")
def import_youtube_video(payload: YoutubeImportRequest):
    source_id = str(uuid.uuid4())
    source_dir = UPLOAD_DIR / source_id
    download_dir = source_dir / "download"
    download_dir.mkdir(parents=True)
    try:
        downloaded = download_youtube_video(payload.youtube_url, download_dir)
        source_path = source_dir / f"video{downloaded.suffix.lower()}"
        shutil.move(str(downloaded), source_path)
        shutil.rmtree(download_dir, ignore_errors=True)
        metadata = probe_video(source_path)
    except HTTPException:
        shutil.rmtree(source_dir, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(source_dir, ignore_errors=True)
        raise HTTPException(
            status_code=502, detail=youtube_download_error_message(exc)
        ) from exc
    return {"source_id": source_id, **metadata}


@app.get("/api/videos/{source_id}/preview")
def preview_source_video(source_id: str):
    path = get_uploaded_source(source_id)
    media_types = {
        ".mp4": "video/mp4",
        ".mov": "video/quicktime",
        ".mkv": "video/x-matroska",
        ".webm": "video/webm",
    }
    return FileResponse(path, media_type=media_types[path.suffix.lower()])


@app.post("/api/videos/info")
def video_info(payload: AnalyzeRequest):
    if payload.source_id:
        path = get_uploaded_source(payload.source_id)
        try:
            return probe_video(path)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not payload.youtube_url:
        raise HTTPException(status_code=400, detail="لینک ویدئو یا فایل را وارد کنید.")
    safe_url = validate_youtube_url(payload.youtube_url)
    options = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            info = downloader.extract_info(safe_url, download=False)
        return {
            "title": info.get("title", ""),
            "duration": info.get("duration"),
            "thumbnail": info.get("thumbnail"),
            "width": info.get("width"),
            "height": info.get("height"),
        }
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail=f"اطلاعات ویدئو دریافت نشد: {str(exc)[:250]}"
        ) from exc


@app.post("/api/videos/analyze")
def analyze_video(payload: AnalyzeRequest):
    if payload.min_seconds > payload.max_seconds:
        raise HTTPException(
            status_code=422, detail="حداقل مدت باید کمتر یا برابر حداکثر مدت باشد."
        )
    job_dir = WORK_DIR / str(uuid.uuid4())
    job_dir.mkdir(parents=True, exist_ok=True)
    try:
        source = resolve_source(payload.source_id, payload.youtube_url, job_dir)
        metadata = probe_video(source)
        clips = analyze_with_gemini(source, payload)
        return {"video": metadata, "clips": clips}
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)


@app.post("/api/videos/render")
def render_video(payload: RenderRequest, request: Request):
    job_id = str(uuid.uuid4())
    job_dir = WORK_DIR / job_id
    output_dir = OUTPUT_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        source = resolve_source(payload.source_id, payload.youtube_url, job_dir)
        metadata = probe_video(source)
    except Exception as exc:
        shutil.rmtree(job_dir, ignore_errors=True)
        shutil.rmtree(output_dir, ignore_errors=True)
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(status_code=400, detail=f"ویدئو معتبر نیست: {exc}") from exc

    results = []
    for index, clip in enumerate(payload.clips, start=1):
        try:
            start = parse_time_to_seconds(clip.start)
            end = parse_time_to_seconds(clip.end)
            if end > metadata["duration"]:
                raise ValueError("زمان پایان از مدت ویدئو بیشتر است.")
            filename = f"{index:02d}_{sanitize_filename(clip.title)}.mp4"
            output_path = output_dir / filename
            render_vertical_short(source, output_path, start, end, payload.mode)
            results.append(
                {
                    "index": index,
                    "title": clip.title,
                    "start": start,
                    "end": end,
                    "hook": clip.hook,
                    "download_url": f"{str(request.base_url).rstrip('/')}/files/{job_id}/{filename}",
                }
            )
        except Exception as exc:
            results.append(
                {
                    "index": index,
                    "title": clip.title,
                    "start": clip.start,
                    "end": clip.end,
                    "error": str(exc)[:250],
                }
            )

    shutil.rmtree(job_dir, ignore_errors=True)
    if not any("download_url" in item for item in results):
        shutil.rmtree(output_dir, ignore_errors=True)
        raise HTTPException(status_code=422, detail={"clips": results})
    return {"job_id": job_id, "video": metadata, "clips": results}


@app.post("/render-shorts")
def legacy_render_shorts(payload: RenderRequest, request: Request):
    if not payload.youtube_url:
        raise HTTPException(status_code=400, detail="لینک YouTube لازم است.")
    return render_video(payload, request)


@app.get("/")
def root():
    frontend = APP_DIR / "web" / "dist"
    if frontend.joinpath("index.html").is_file():
        return FileResponse(frontend / "index.html")
    return {"status": "ok", "message": "SoheilClipper backend is running"}


frontend_dist = APP_DIR / "web" / "dist"
if frontend_dist.is_dir():
    app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")
