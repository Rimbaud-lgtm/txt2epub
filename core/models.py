"""Platform-independent data models used by the TXT→EPUB core."""
from dataclasses import dataclass
from typing import Callable, List, Optional


@dataclass
class Chapter:
    """A parsed chapter and its source lines."""
    index: int
    title: str
    content: List[str]


@dataclass
class AnalyzeResult:
    """Metadata and parsed content returned by analyze_txt()."""
    title: str
    author: str
    description: str
    encoding: str
    chapter_count: int
    chapter_titles: List[str]
    chapters: List[Chapter]
    total_lines: int
    total_words: int

    def to_legacy_dict(self):
        """Return the mapping consumed by the existing preview interface."""
        return {
            "title": self.title,
            "author": self.author,
            "description": self.description,
            "encoding": self.encoding,
            "chapters": self.chapters,
            "total_lines": self.total_lines,
            "total_words": self.total_words,
        }


@dataclass
class ConvertOptions:
    title: Optional[str] = None
    author: Optional[str] = None
    cover_path: Optional[str] = None
    purify: bool = True
    encoding: str = "auto"


@dataclass
class ConvertResult:
    output_path: str
    title: str
    author: str
    encoding: str
    chapter_count: int
    file_size: int


ProgressCallback = Callable[[int, str], None]