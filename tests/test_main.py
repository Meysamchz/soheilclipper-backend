import pytest
from fastapi.testclient import TestClient

import main


client = TestClient(main.app)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (75, 75),
        ("75.5", 75.5),
        ("01:15", 75),
        ("01:02:03.5", 3723.5),
    ],
)
def test_parse_time_to_seconds(value, expected):
    assert main.parse_time_to_seconds(value) == expected


def test_parse_time_rejects_invalid_format():
    with pytest.raises(ValueError, match="فرمت تایم‌کد نامعتبر"):
        main.parse_time_to_seconds("1:2:3:4")


def test_filename_sanitization_keeps_persian_and_removes_path_chars():
    assert main.sanitize_filename("../کلیپ: جذاب؟") == "کلیپ_جذاب"


def test_youtube_bot_check_error_explains_direct_upload_alternative():
    message = main.youtube_download_error_message(
        RuntimeError("Sign in to confirm you're not a bot")
    )
    assert "مسدود کرده" in message
    assert "بارگذاری کنید" in message
    assert "دورزدن محدودیت" in message


def test_other_youtube_errors_keep_diagnostic():
    message = main.youtube_download_error_message(RuntimeError("network timeout"))
    assert "network timeout" in message


def test_health_endpoint():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_root_serves_built_rtl_frontend():
    if not (main.APP_DIR / "web" / "dist" / "index.html").is_file():
        pytest.skip("Build the web frontend before checking production static hosting")
    response = client.get("/")
    assert response.status_code == 200
    assert 'lang="fa" dir="rtl"' in response.text
    assert "استودیو کلیپ ویرال سهیل" in response.text


@pytest.mark.parametrize(
    "url",
    [
        "https://youtube.com/watch?v=abc",
        "https://youtu.be/abc",
        "https://www.youtube.com/shorts/abc",
    ],
)
def test_youtube_url_allowlist(url):
    assert main.validate_youtube_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/admin",
        "https://example.com/video",
        "file:///etc/passwd",
    ],
)
def test_youtube_url_rejects_non_youtube_targets(url):
    with pytest.raises(Exception):
        main.validate_youtube_url(url)
