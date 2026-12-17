import io
from dataclasses import replace
import logging
from pathlib import Path
import zipfile

import asyncio
import httpx

from app.config import Settings
from app.errors import ErrorCode
from app.main import create_app


class SyncASGITestClient:
    """Synchronous test helper over httpx ASGITransport, without TestClient."""

    def __init__(self, app):
        self.app = app

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def _request(self, method, url, **kwargs):
        async def send():
            transport = httpx.ASGITransport(app=self.app, raise_app_exceptions=False)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                return await client.request(method, url, **kwargs)
        return asyncio.run(send())

    def get(self, url, **kwargs):
        return self._request("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self._request("POST", url, **kwargs)


def make_client(tmp_path, **overrides):
    settings = Settings(work_root=tmp_path / "work", enable_local_multipart=True)
    if overrides:
        settings = replace(settings, **overrides)
    app = create_app(settings)
    return SyncASGITestClient(app), settings.work_root


def txt_upload(text, filename="Book-Author.txt"):
    return {"file": (filename, text.encode("utf-8"), "text/plain")}


def assert_no_job_directories(root):
    if root.exists():
        assert list(root.iterdir()) == []


def test_health(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "service": "txt2epub-api"}


def test_analyze_returns_summary_only_and_caps_titles_at_100(tmp_path):
    source = "\n".join(
        line
        for index in range(1, 106)
        for line in (f"第{index}章 标题", f"正文 SECRET_BODY_{index}")
    )
    client, work_root = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/analyze",
            files=txt_upload(source),
            data={"encoding": "auto", "purify": "true"},
        )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "title", "author", "encoding", "chapterCount", "statistics", "chapterTitles"
    }
    assert body["title"] == "Book"
    assert body["author"] == "Author"
    assert body["chapterCount"] == 105
    assert len(body["chapterTitles"]) == 100
    assert "SECRET_BODY" not in response.text
    assert "chapters" not in body
    assert body["statistics"]["totalLines"] > 0
    assert_no_job_directories(work_root)


def test_analyze_gbk_upload_uses_core_decoder(tmp_path):
    source = "第一章 序幕\n这是 GBK 编码的正文。".encode("gbk")
    client, work_root = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/analyze",
            files={"file": ("Book.txt", source, "text/plain")},
            data={"encoding": "auto"},
        )
    assert response.status_code == 200
    assert response.json()["chapterCount"] == 1
    assert response.json()["encoding"].lower().replace("_", "-") in {
        "gb18030", "gbk", "gb2312"
    }
    assert_no_job_directories(work_root)


def test_empty_txt_has_uniform_error_and_cleans_workspace(tmp_path):
    client, work_root = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/analyze",
            files={"file": ("empty.txt", b"", "text/plain")},
        )
    assert response.status_code == 422
    assert response.json() == {
        "success": False,
        "code": ErrorCode.TXT_EMPTY.value,
        "message": "TXT 文件为空",
    }
    assert_no_job_directories(work_root)


def test_txt_size_limit_is_configurable_and_cleans_workspace(tmp_path):
    client, work_root = make_client(tmp_path, max_txt_bytes=32)
    with client:
        response = client.post(
            "/api/analyze",
            files=txt_upload("x" * 33),
        )
    assert response.status_code == 413
    assert response.json()["code"] == ErrorCode.FILE_TOO_LARGE.value
    assert_no_job_directories(work_root)


def test_invalid_txt_extension_is_rejected(tmp_path):
    client, work_root = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/analyze",
            files={"file": ("source.pdf", b"not text", "application/pdf")},
        )
    assert response.status_code == 400
    assert response.json()["code"] == ErrorCode.INVALID_REQUEST.value
    assert_no_job_directories(work_root)


def test_chapter_limit_is_enforced_by_configuration(tmp_path):
    client, work_root = make_client(tmp_path, max_chapters=1)
    source = "第一章 一\n正文一\n第二章 二\n正文二"
    with client:
        response = client.post(
            "/api/analyze",
            files=txt_upload(source),
        )
    assert response.status_code == 422
    assert response.json()["code"] == ErrorCode.CHAPTER_LIMIT_EXCEEDED.value
    assert_no_job_directories(work_root)


def test_convert_chapter_limit_is_enforced_before_epub_build(tmp_path, monkeypatch):
    import app.conversion_service as service_module

    def should_not_build(*_args, **_kwargs):
        raise AssertionError("EPUB generation must not run above chapter limit")

    monkeypatch.setattr(service_module, "convert_txt_to_epub", should_not_build)
    client, work_root = make_client(tmp_path, max_chapters=1)
    source = "第一章 一\n正文一\n第二章 二\n正文二"
    with client:
        response = client.post(
            "/api/convert",
            files=txt_upload(source),
        )
    assert response.status_code == 422
    assert response.json()["code"] == ErrorCode.CHAPTER_LIMIT_EXCEEDED.value
    assert_no_job_directories(work_root)
def test_convert_streams_valid_epub_and_cleans_workspace(tmp_path):
    client, work_root = make_client(tmp_path)
    source = "第一章 开始\n正文一\n第二章 继续\n正文二"
    with client:
        response = client.post(
            "/api/convert",
            files=txt_upload(source),
            data={"title": "书名", "author": "作者", "encoding": "auto"},
        )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/epub+zip")
    assert response.headers["x-chapter-count"] == "2"
    assert int(response.headers["x-output-file-size"]) == len(response.content)
    with zipfile.ZipFile(io.BytesIO(response.content), "r") as archive:
        assert archive.testzip() is None
        assert archive.namelist()[0] == "mimetype"
        assert archive.read("mimetype") == b"application/epub+zip"
        assert "META-INF/container.xml" in archive.namelist()
        assert "OEBPS/content.opf" in archive.namelist()
    assert "attachment;" in response.headers["content-disposition"]
    assert_no_job_directories(work_root)


def test_convert_rejects_oversized_cover_and_cleans_workspace(tmp_path):
    client, work_root = make_client(tmp_path, max_cover_bytes=16)
    source = "第一章 开始\n正文"
    with client:
        response = client.post(
            "/api/convert",
            files={
                "file": ("book.txt", source.encode("utf-8"), "text/plain"),
                "cover": ("cover.png", b"x" * 17, "image/png"),
            },
        )
    assert response.status_code == 413
    assert response.json()["code"] == ErrorCode.FILE_TOO_LARGE.value
    assert_no_job_directories(work_root)


def test_convert_rejects_cover_content_that_does_not_match_extension(tmp_path):
    client, work_root = make_client(tmp_path)
    source = "第一章 开始\n正文"
    with client:
        response = client.post(
            "/api/convert",
            files={
                "file": ("book.txt", source.encode("utf-8"), "text/plain"),
                "cover": ("cover.png", b"not a PNG", "image/png"),
            },
        )
    assert response.status_code == 422
    assert response.json()["code"] == ErrorCode.COVER_INVALID.value
    assert_no_job_directories(work_root)


def test_epub_size_limit_is_enforced(tmp_path):
    client, work_root = make_client(tmp_path, max_epub_bytes=128)
    with client:
        response = client.post(
            "/api/convert",
            files=txt_upload("第一章 标题\n" + ("正文" * 1000)),
        )
    assert response.status_code == 413
    assert response.json()["code"] == ErrorCode.EPUB_TOO_LARGE.value
    assert_no_job_directories(work_root)


def test_server_calls_existing_epub_validator_before_success(tmp_path, monkeypatch):
    import app.conversion_service as service_module

    def reject_epub(_path):
        raise ValueError("SENSITIVE_EPUB_DIAGNOSTIC")

    monkeypatch.setattr(service_module, "validate_epub", reject_epub)
    client, work_root = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/convert",
            files=txt_upload("第一章 标题\n正文"),
        )
    assert response.status_code == 500
    assert response.json()["code"] == ErrorCode.EPUB_VALIDATION_FAILED.value
    assert "SENSITIVE_EPUB_DIAGNOSTIC" not in response.text
    assert_no_job_directories(work_root)


def test_unhandled_error_does_not_return_or_log_exception_text(
    tmp_path, monkeypatch, caplog
):
    import app.conversion_service as service_module

    def fail_analysis(*_args, **_kwargs):
        raise RuntimeError("SECRET_NOVEL_BODY_AND_TOKEN")

    monkeypatch.setattr(service_module, "analyze_txt", fail_analysis)
    client, work_root = make_client(tmp_path)
    with caplog.at_level(logging.ERROR, logger="txt2epub.server"):
        with client:
            response = client.post(
                "/api/analyze",
                files=txt_upload("第一章 标题\n正文"),
            )
    assert response.status_code == 500
    assert response.json()["code"] == ErrorCode.INTERNAL_ERROR.value
    assert "SECRET_NOVEL_BODY_AND_TOKEN" not in response.text
    assert "Traceback" not in response.text
    assert "SECRET_NOVEL_BODY_AND_TOKEN" not in caplog.text
    assert_no_job_directories(work_root)


def test_server_imports_installed_not_vendored_chardet():
    import chardet
    import app.main as main_module

    vendored = (main_module.PROJECT_ROOT / "chardet").resolve()
    imported = Path(chardet.__file__).resolve()
    assert imported != vendored
    assert vendored not in imported.parents
    assert chardet.__version__ == "5.2.0"



def test_convert_holds_job_slot_until_epub_stream_finishes(tmp_path, monkeypatch):
    import app.main as main_module

    client, work_root = make_client(tmp_path)
    original_stream = main_module._stream_epub
    slot_was_held_during_stream = []

    def observe_stream(path, finalizer, chunk_bytes):
        slot_was_held_during_stream.append(
            not client.app.state.job_slots.acquire(blocking=False)
        )
        yield from original_stream(path, finalizer, chunk_bytes)

    monkeypatch.setattr(main_module, "_stream_epub", observe_stream)
    with client:
        response = client.post(
            "/api/convert",
            files=txt_upload("第一章 标题\n正文"),
        )
    assert response.status_code == 200
    assert slot_was_held_during_stream == [True]
    assert client.app.state.job_slots.acquire(blocking=False)
    client.app.state.job_slots.release()
    assert_no_job_directories(work_root)


def test_convert_decodes_valid_png_cover(tmp_path):
    from PIL import Image

    image = io.BytesIO()
    Image.new("RGB", (12, 12), color=(40, 80, 120)).save(image, format="PNG")
    client, work_root = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/convert",
            files={
                "file": txt_upload("第一章 标题\n正文")["file"],
                "cover": ("cover.png", image.getvalue(), "image/png"),
            },
        )
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content), "r") as archive:
        assert "OEBPS/images/cover.png" in archive.namelist()
    assert_no_job_directories(work_root)


def test_convert_rejects_truncated_image_with_valid_png_signature(tmp_path):
    broken_png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDRtruncated"
    client, work_root = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/convert",
            files={
                "file": txt_upload("第一章 标题\n正文")["file"],
                "cover": ("cover.png", broken_png, "image/png"),
            },
        )
    assert response.status_code == 422
    assert response.json()["code"] == ErrorCode.COVER_INVALID.value
    assert_no_job_directories(work_root)


def test_convert_rejects_xml_control_character_in_explicit_metadata(tmp_path):
    client, work_root = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/convert",
            files=txt_upload("第一章 标题\n正文"),
            data={"title": "坏\x01书名"},
        )
    assert response.status_code == 400
    assert response.json()["code"] == ErrorCode.EPUB_TEXT_INVALID.value
    assert_no_job_directories(work_root)


def test_convert_rejects_xml_control_character_in_book_text(tmp_path):
    client, work_root = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/convert",
            files=txt_upload("第一章 标题\n正文\x01内容"),
            data={"purify": "false"},
        )
    assert response.status_code == 422
    assert response.json()["code"] == ErrorCode.EPUB_TEXT_INVALID.value
    assert_no_job_directories(work_root)


def test_convert_rejects_cover_above_configured_pixel_limit(tmp_path):
    from PIL import Image

    image = io.BytesIO()
    Image.new("RGB", (11, 10), color=(1, 2, 3)).save(image, format="PNG")
    client, work_root = make_client(tmp_path, max_cover_pixels=100)
    with client:
        response = client.post(
            "/api/convert",
            files={
                "file": txt_upload("第一章 标题\n正文")["file"],
                "cover": ("cover.png", image.getvalue(), "image/png"),
            },
        )
    assert response.status_code == 422
    assert response.json()["code"] == ErrorCode.COVER_INVALID.value
    assert_no_job_directories(work_root)


def test_local_multipart_routes_are_disabled_by_default_before_body_parsing(tmp_path):
    settings = Settings(work_root=tmp_path / "work")
    app = create_app(settings)
    client = SyncASGITestClient(app)
    with client:
        health = client.get("/health")
        response = client.post(
            "/api/analyze",
            files=txt_upload("第一章 标题\n正文"),
        )
    assert health.status_code == 200
    assert response.status_code == 404
    assert response.json()["code"] == ErrorCode.LOCAL_API_DISABLED.value
    assert not settings.work_root.exists()


def test_settings_default_local_multipart_and_input_deletion_off():
    settings = Settings()
    assert settings.enable_local_multipart is False
    assert settings.delete_inputs_after_success is False

def test_local_cover_validation_runs_in_worker_thread(tmp_path, monkeypatch):
    import threading
    from PIL import Image
    import app.main as main_module

    main_thread_id = threading.get_ident()
    worker_calls = []

    def observe_worker(_path, _suffix, _max_pixels):
        worker_calls.append(threading.get_ident())
        assert worker_calls[-1] != main_thread_id

    image = io.BytesIO()
    Image.new("RGB", (8, 8), color=(9, 8, 7)).save(image, format="PNG")
    monkeypatch.setattr(main_module, "validate_cover_file", observe_worker)
    client, work_root = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/convert",
            files={
                "file": txt_upload("第一章 标题\n正文")["file"],
                "cover": ("cover.png", image.getvalue(), "image/png"),
            },
        )
    assert response.status_code == 200
    assert worker_calls
    assert_no_job_directories(work_root)

def test_settings_from_env_parses_hardening_flags(monkeypatch):
    from app.config import Settings

    monkeypatch.delenv("TXT2EPUB_CLOUDBASE_ENV_ID", raising=False)
    monkeypatch.delenv("TXT2EPUB_CLOUDBASE_API_KEY", raising=False)
    monkeypatch.setenv("TXT2EPUB_ENABLE_LOCAL_MULTIPART", "true")
    monkeypatch.setenv("TXT2EPUB_DELETE_INPUTS_AFTER_SUCCESS", "false")
    settings = Settings.from_env()
    assert settings.enable_local_multipart is True
    assert settings.delete_inputs_after_success is False


def test_settings_from_env_rejects_invalid_hardening_flag(monkeypatch):
    import pytest
    from app.config import Settings

    monkeypatch.delenv("TXT2EPUB_CLOUDBASE_ENV_ID", raising=False)
    monkeypatch.delenv("TXT2EPUB_CLOUDBASE_API_KEY", raising=False)
    monkeypatch.setenv("TXT2EPUB_ENABLE_LOCAL_MULTIPART", "sometimes")
    with pytest.raises(ValueError, match="TXT2EPUB_ENABLE_LOCAL_MULTIPART"):
        Settings.from_env()
