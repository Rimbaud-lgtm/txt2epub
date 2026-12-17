"""Book metadata extraction from the source filename and parsed introduction."""
import re
from pathlib import Path

AUTHOR_MAX_CHARS = 10


def _looks_like_author(text):
    """后半段像人名才当作者：不超过 10 个字、没有数字，也不是全小写的英文单词。"""
    if not text or len(text) > AUTHOR_MAX_CHARS:
        return False
    if any(ch.isdigit() for ch in text):
        return False
    # no_chapters、my-notes 这种是普通英文词，不是作者名
    if text.isascii() and text.islower():
        return False
    return True


def extract_metadata(file_path, chapters=None):
    """Extract title, author, and description using the existing filename rules."""
    chapters = chapters or []
    name = Path(file_path).stem
    title, author = name.strip(), "佚名"
    parts = re.split(r"[-_—]", name, maxsplit=1)
    if len(parts) == 2:
        head, tail = parts[0].strip(), parts[1].strip()
        if head and _looks_like_author(tail):
            title, author = head, tail

    description = ""
    if chapters and chapters[0].title == "简介":
        description = "\n".join(
            line.strip() for line in chapters[0].content[:8]
        )
    return {
        "title": title,
        "author": author,
        "description": description,
    }