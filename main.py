import os
import re
import subprocess
import uuid
from typing import List, Union
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
import yt_dlp

app = FastAPI(title="SoheilClipper Shorts Renderer API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

WORK_DIR = "work_temp"
OUTPUT_DIR = "rendered_shorts"
os.makedirs(WORK_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

app.mount("/files", StaticFiles(directory=OUTPUT_DIR), name="files")


class ClipRange(BaseModel):
    start: Union[str, float, int] = Field(..., description="زمان شروع، مثل '00:01:15' یا 75")
    end: Union[str, float, int] = Field(..., description="زمان پایان، مثل '00:01:55' یا 115")
    title: str = Field(default="short_clip", description="عنوان کوتاه برای نام فایل")


class RenderRequest(BaseModel):
    youtube_url: str
    clips: List[ClipRange]
    mode: str = Field(default="crop_center", description="'crop_center' یا 'blur_bg'")


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r"[^\w\s-]", "", name, flags=re.UNICODE).strip()
    cleaned = re.sub(r"[-\s]+", "_", cleaned)
    return cleaned[:40] or "short_clip"


def parse_time_to_seconds(val: Union[str, float, int]) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    parts = s.split(":")
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    raise ValueError(f"فرمت تایم‌کد نامعتبر است: {val}")


def download_youtube_video(url: str, job_dir: str) -> str:
    output_template = os.path.join(job_dir, "source.%(ext)s")
    ydl_opts = {
        "format": "bv*[height<=1080]+ba/b[height<=1080]/b",
        "outtmpl": output_template,
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])

    for fname in os.listdir(job_dir):
        if fname.startswith("source."):
            return os.path.join(job_dir, fname)
    raise RuntimeError("فایل دانلودشده پیدا نشد.")


def render_vertical_short(
    source_path: str,
    out_path: str,
    start_sec: float,
    end_sec: float,
    mode: str = "crop_center",
) -> None:
    if end_sec <= start_sec:
        raise ValueError("زمان پایان باید بزرگ‌تر از زمان شروع باشد.")
    duration = end_sec - start_sec

    if mode == "blur_bg":
        vf = (
            "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,boxblur=20:5[bg];"
            "[0:v]scale=1080:-2:force_original_aspect_ratio=decrease[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            str(start_sec),
            "-t",
            str(duration),
            "-i",
            source_path,
            "-filter_complex",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "23",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            out_path,
        ]
    else:
        vf = (
            "scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,"
            "format=yuv420p"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            str(start_sec),
            "-t",
            str(duration),
            "-i",
            source_path,
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "23",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            out_path,
        ]

    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


@app.get("/")
def health_check():
    return {"status": "ok", "message": "SoheilClipper backend is running"}


@app.post("/render-shorts")
def render_shorts_endpoint(payload: RenderRequest, request: Request):
    if not payload.clips:
        raise HTTPException(status_code=400, detail="حداقل یک بازه زمانی (clip) ارسال کنید.")

    job_id = str(uuid.uuid4())[:8]
    job_dir = os.path.join(WORK_DIR, job_id)
    job_out_dir = os.path.join(OUTPUT_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)
    os.makedirs(job_out_dir, exist_ok=True)

    try:
        source_video = download_youtube_video(payload.youtube_url, job_dir)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"خطا در دریافت ویدئو از یوتیوب: {str(e)}")

    base_url = str(request.base_url).rstrip("/")
    results = []

    for idx, clip in enumerate(payload.clips, start=1):
        try:
            start_sec = parse_time_to_seconds(clip.start)
            end_sec = parse_time_to_seconds(clip.end)
            safe_title = sanitize_filename(clip.title)
            filename = f"{idx:02d}_{safe_title}.mp4"
            out_file = os.path.join(job_out_dir, filename)

            render_vertical_short(
                source_path=source_video,
                out_path=out_file,
                start_sec=start_sec,
                end_sec=end_sec,
                mode=payload.mode,
            )

            results.append(
                {
                    "index": idx,
                    "title": clip.title,
                    "start": clip.start,
                    "end": clip.end,
                    "download_url": f"{base_url}/files/{job_id}/{filename}",
                }
            )
        except Exception as e:
            results.append(
                {
                    "index": idx,
                    "title": clip.title,
                    "start": clip.start,
                    "end": clip.end,
                    "error": str(e),
                }
            )

    return {
        "job_id": job_id,
        "youtube_url": payload.youtube_url,
        "shorts": results,
    }
