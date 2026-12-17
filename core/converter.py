"""Public platform-independent TXT analysis and EPUB conversion APIs."""
import zipfile
from os import PathLike
from pathlib import Path
from typing import Dict, Optional, Union

from .chapter_detector import ChapterDetector
from .encoding_detector import detect_encoding
from .epub_generator import PureEPUBGenerator
from .metadata import extract_metadata
from .models import AnalyzeResult, ConvertOptions, ConvertResult, ProgressCallback
from .preprocessor import TextPreprocessor
from .purifier import TextPurifier


def _report(progress_callback: Optional[ProgressCallback], percent: int, message: str) -> None:
    if progress_callback is not None:
        progress_callback(max(0, min(100, int(percent))), message)


def analyze_txt(
    txt_path: Union[str, PathLike],
    purify: bool = True,
    max_preview_chapters: int = 100,
    encoding: str = "auto",
) -> AnalyzeResult:
    """Detect encoding, metadata, and chapter structure without creating an EPUB.

    chapter_titles is limited to max_preview_chapters while chapters retains
    the full parse for callers that need to inspect chapter contents.
    """
    path = Path(txt_path)
    selected_encoding = detect_encoding(path, encoding)
    with path.open("r", encoding=selected_encoding, errors="ignore") as stream:
        text = stream.read()

    if purify:
        text = TextPurifier().purify(text)
    lines = TextPreprocessor.preprocess(text.split("\n"))
    chapters = ChapterDetector().detect(lines)
    metadata = extract_metadata(path, chapters)
    total_words = sum(len(line) for chapter in chapters for line in chapter.content)
    preview_limit = max(0, int(max_preview_chapters))
    return AnalyzeResult(
        title=metadata["title"],
        author=metadata["author"],
        description=metadata["description"],
        encoding=selected_encoding,
        chapter_count=len(chapters),
        chapter_titles=[chapter.title for chapter in chapters[:preview_limit]],
        chapters=chapters,
        total_lines=len(lines),
        total_words=total_words,
    )


def validate_epub(epub_path: Union[str, PathLike]) -> Dict[str, object]:
    """Verify a non-empty EPUB ZIP and its required package entries."""
    path = Path(epub_path)
    if not path.exists() or path.stat().st_size <= 0:
        raise ValueError("EPUB 文件不存在或大小为 0 字节")

    with zipfile.ZipFile(path, "r") as archive:
        entries = archive.infolist()
        if not entries or entries[0].filename != "mimetype":
            raise ValueError("EPUB 的 mimetype 必须是 ZIP 中的第一个文件")
        if entries[0].compress_type != zipfile.ZIP_STORED:
            raise ValueError("EPUB 的 mimetype 不能压缩")
        if archive.testzip() is not None:
            raise ValueError("EPUB ZIP 校验失败")

        names = {entry.filename for entry in entries}
        if "mimetype" not in names:
            raise ValueError("EPUB 缺少 mimetype")
        if archive.read("mimetype") != b"application/epub+zip":
            raise ValueError("EPUB mimetype 错误")
        if "META-INF/container.xml" not in names:
            raise ValueError("EPUB 缺少 META-INF/container.xml")
        if "OEBPS/content.opf" not in names:
            raise ValueError("EPUB 缺少 OEBPS/content.opf")

    return {
        "zip_valid": True,
        "mimetype": "application/epub+zip",
        "container": True,
        "size": path.stat().st_size,
    }


def convert_txt_to_epub(
    txt_path: Union[str, PathLike],
    output_path: Union[str, PathLike],
    options: Optional[ConvertOptions] = None,
    progress_callback: Optional[ProgressCallback] = None,
) -> ConvertResult:
    """Analyze and write a validated EPUB; callback percentages are integers 0–100."""
    options = options or ConvertOptions()
    _report(progress_callback, 3, "正在读取与分析文本...")
    analyzed = analyze_txt(
        txt_path,
        purify=options.purify,
        max_preview_chapters=0,
        encoding=options.encoding,
    )
    _report(
        progress_callback,
        10,
        "✓ TXT 解析完成：{} 章，编码={}".format(
            analyzed.chapter_count, analyzed.encoding
        ),
    )

    title = options.title or analyzed.title
    author = options.author or analyzed.author
    metadata = {
        "title": title,
        "author": author,
        "description": analyzed.description,
        "language": "zh-CN",
    }

    def report_generation(percent, message):
        # EPUB generation retains its established 10%–96% progress allocation.
        mapped = 10 + int(round(max(0, min(100, percent)) * 0.86))
        _report(progress_callback, mapped, message)

    result_path = PureEPUBGenerator().generate(
        chapters=analyzed.chapters,
        metadata=metadata,
        output_path=str(output_path),
        cover_path=options.cover_path,
        progress_callback=report_generation,
    )
    result_path = Path(result_path)
    if not result_path.exists():
        raise RuntimeError("临时 EPUB 未生成")
    structure = validate_epub(result_path)
    _report(
        progress_callback,
        100,
        "✓ EPUB 生成并校验完成：{:,} bytes".format(structure["size"]),
    )
    return ConvertResult(
        output_path=str(result_path),
        title=title,
        author=author,
        encoding=analyzed.encoding,
        chapter_count=analyzed.chapter_count,
        file_size=structure["size"],
    )