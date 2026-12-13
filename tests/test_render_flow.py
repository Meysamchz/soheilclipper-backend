import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

import main


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg is required for the render integration test",
)
def test_upload_render_and_download_short(tmp_path):
    source_path = tmp_path / "source.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x240:rate=15",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=800:duration=2",
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(source_path),
        ],
        check=True,
        capture_output=True,
    )

    client = TestClient(main.app)
    with source_path.open("rb") as source_file:
        upload = client.post(
            "/api/videos/upload",
            files={"video": ("source.mp4", source_file, "video/mp4")},
        )
    assert upload.status_code == 200, upload.text
    source_id = upload.json()["source_id"]
    source_preview = client.get(f"/api/videos/{source_id}/preview")
    assert source_preview.status_code == 200
    assert source_preview.headers["content-type"] == "video/mp4"

    render = client.post(
        "/api/videos/render",
        json={
            "source_id": source_id,
            "mode": "crop_center",
            "clips": [{"start": 0, "end": 2, "title": "تست خروجی"}],
        },
    )
    assert render.status_code == 200, render.text
    clip = render.json()["clips"][0]
    assert "download_url" in clip

    download = client.get(clip["download_url"])
    assert download.status_code == 200
    assert download.headers["content-type"] == "video/mp4"
    assert len(download.content) > 1000
    rendered_path = tmp_path / "rendered.mp4"
    rendered_path.write_bytes(download.content)
    rendered_metadata = main.probe_video(rendered_path)
    assert (rendered_metadata["width"], rendered_metadata["height"]) == (1080, 1920)

    source_dir = main.UPLOAD_DIR / source_id
    shutil.rmtree(source_dir, ignore_errors=True)
    shutil.rmtree(main.OUTPUT_DIR / render.json()["job_id"], ignore_errors=True)
