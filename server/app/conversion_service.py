"""Shared request-independent analysis and conversion services over Core."""
from dataclasses import dataclass
from pathlib import Path

from core import analyze_txt, convert_txt_to_epub, validate_epub
from core.models import AnalyzeResult, ConvertOptions, ConvertResult

from .config import Settings
from .epub_validation import validate_epub_production
from .errors import APIError, ErrorCode


@dataclass(frozen=True)
class ConversionOutput:
    result: ConvertResult
    size_bytes: int


def _invalid_xml10_character(character):
    codepoint = ord(character)
    return not (
        codepoint in (0x9, 0xA, 0xD)
        or 0x20 <= codepoint <= 0xD7FF
        or 0xE000 <= codepoint <= 0xFFFD
        or 0x10000 <= codepoint <= 0x10FFFF
    )


def _validate_user_metadata(title, author, settings):
    if title is not None and len(title) > settings.max_title_chars:
        raise APIError(ErrorCode.INVALID_REQUEST, "书名长度超出限制", 400)
    if author is not None and len(author) > settings.max_author_chars:
        raise APIError(ErrorCode.INVALID_REQUEST, "作者长度超出限制", 400)
    for value in (title, author):
        if value is not None and any(_invalid_xml10_character(ch) for ch in value):
            raise APIError(
                ErrorCode.EPUB_TEXT_INVALID,
                "书名或作者包含 EPUB 不支持的控制字符",
                400,
            )


def _validate_book_xml_text(result, title_override=None, author_override=None):
    values = [
        title_override if title_override else result.title,
        author_override if author_override else result.author,
        result.description,
    ]
    for value in values:
        if any(_invalid_xml10_character(ch) for ch in value or ""):
            raise APIError(
                ErrorCode.EPUB_TEXT_INVALID,
                "TXT 元数据包含 EPUB 不支持的控制字符",
                422,
            )
    for chapter in result.chapters:
        if any(_invalid_xml10_character(ch) for ch in chapter.title or ""):
            raise APIError(
                ErrorCode.EPUB_TEXT_INVALID,
                "TXT 章节标题包含 EPUB 不支持的控制字符",
                422,
            )
        for line in chapter.content:
            if any(_invalid_xml10_character(ch) for ch in line):
                raise APIError(
                    ErrorCode.EPUB_TEXT_INVALID,
                    "TXT 正文包含 EPUB 不支持的控制字符",
                    422,
                )


def analyze_path(path, settings, *, purify=True, encoding="auto", preview_limit=0):
    """Analyze one staged TXT and enforce the configured chapter limit."""
    try:
        result = analyze_txt(
            path,
            purify=purify,
            max_preview_chapters=preview_limit,
            encoding=encoding,
        )
    except (LookupError, UnicodeError) as exc:
        raise APIError(
            ErrorCode.TXT_DECODE_FAILED,
            "TXT 编码读取失败，请检查编码选项",
            422,
        ) from exc
    if result.chapter_count > settings.max_chapters:
        raise APIError(
            ErrorCode.CHAPTER_LIMIT_EXCEEDED,
            "章节数量超过允许上限",
            422,
        )
    return result


def _build_epub(txt_path, output_path, options):
    try:
        return convert_txt_to_epub(
            txt_path=txt_path,
            output_path=output_path,
            options=options,
            progress_callback=None,
        )
    except (LookupError, UnicodeError) as exc:
        raise APIError(
            ErrorCode.TXT_DECODE_FAILED,
            "TXT 编码读取失败，请检查编码选项",
            422,
        ) from exc
    except Exception as exc:
        raise APIError(
            ErrorCode.EPUB_BUILD_FAILED,
            "EPUB 生成失败",
            500,
        ) from exc


def convert_path(
    txt_path,
    output_path,
    settings,
    *,
    title=None,
    author=None,
    cover_path=None,
    purify=True,
    encoding="auto",
):
    """Run the shared Core conversion and server production validation."""
    _validate_user_metadata(title, author, settings)
    preflight = analyze_path(
        txt_path,
        settings,
        purify=purify,
        encoding=encoding,
        preview_limit=0,
    )
    _validate_book_xml_text(preflight, title, author)
    del preflight

    options = ConvertOptions(
        title=title or None,
        author=author or None,
        cover_path=str(cover_path) if cover_path else None,
        purify=purify,
        encoding=encoding,
    )
    result = _build_epub(txt_path, output_path, options)

    if result.chapter_count > settings.max_chapters:
        raise APIError(
            ErrorCode.CHAPTER_LIMIT_EXCEEDED,
            "章节数量超过允许上限",
            422,
        )
    output = Path(output_path)
    if not output.exists():
        raise APIError(
            ErrorCode.EPUB_BUILD_FAILED,
            "EPUB 文件未生成",
            500,
        )
    size_bytes = output.stat().st_size
    if size_bytes <= 0:
        raise APIError(
            ErrorCode.EPUB_BUILD_FAILED,
            "EPUB 文件为空",
            500,
        )
    if size_bytes > settings.max_epub_bytes:
        raise APIError(
            ErrorCode.EPUB_TOO_LARGE,
            "生成的 EPUB 超过允许大小",
            413,
        )
    try:
        validate_epub(output)
        validate_epub_production(output)
    except Exception as exc:
        raise APIError(
            ErrorCode.EPUB_VALIDATION_FAILED,
            "生成的 EPUB 结构校验失败",
            500,
        ) from exc
    return ConversionOutput(result=result, size_bytes=size_bytes)
