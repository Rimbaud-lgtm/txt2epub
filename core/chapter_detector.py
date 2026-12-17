import re
from typing import List, Optional

from .models import Chapter


class ChapterDetector:
    """智能章节识别器：候选标题过滤 + 正则匹配 + 保守兜底。"""

    DEFAULT_PATTERNS = [
        {'name': '标准章节', 'regex': r'^第[0-9零一二三四五六七八九十百千万两〇○]+章\s*(.+)?$', 'weight': 100},
        {'name': '卷章', 'regex': r'^卷[一二三四五六七八九十0-9]+[·\.\s]+第[一二三四五六七八九十0-9]+章\s*(.+)?$', 'weight': 95},
        {'name': '回目', 'regex': r'^第[0-9零一二三四五六七八九十百千万]+回\s*(.+)?$', 'weight': 90},
        {'name': '节/集/卷', 'regex': r'^第[0-9零一二三四五六七八九十百千万]+[节集卷部篇]\s*(.+)?$', 'weight': 85},
        {'name': '简写章', 'regex': r'^章[0-9一二三四五六七八九十]+\s*(.+)?$', 'weight': 80},
        {'name': '纯中文数字', 'regex': r'^[一二三四五六七八九十百千万]+\s*[\.、\s]\s*(.+)$', 'weight': 70},
        {'name': '单字中文数字章节', 'regex': r'^[一二三四五六七八九]$', 'weight': 68},
        {'name': '数字章节', 'regex': r'^[0-9]{1,5}\s*[\.、]\s*(.+)$', 'weight': 65},
        {'name': '英文字章', 'regex': r'(?i)^chapter\s+[0-9ivxlcdm]+\s*[:\-]?\s*(.+)?$', 'weight': 60},
        {'name': '英文Part', 'regex': r'(?i)^part\s+[0-9ivxlcdm]+\s*[:\-]?\s*(.+)?$', 'weight': 55},
        {'name': '特殊符号标记', 'regex': r'^[\=\-\*#]{3,}\s*(.+?)\s*[\=\-\*#]{3,}$', 'weight': 50},
    ]

    def __init__(self, patterns=None):
        self.patterns = patterns or self.DEFAULT_PATTERNS

    def _looks_like_numbered_list(self, index, lines):
        text = lines[index].strip()
        match = re.match(r'^([0-9]{1,5})\s*[\.、]\s*(.+)$', text)
        if not match:
            return False

        number = int(match.group(1))
        body = match.group(2)
        list_words = (
            '点击', '打开', '选择', '输入', '保存', '安装', '设置',
            '步骤', '然后', '确认', '返回', '下载', '文件', '按钮',
            '进入', '退出', '目录', '方法', '注意'
        )
        if number <= 20 and any(word in body for word in list_words):
            return True

        def is_numbered(candidate):
            return bool(re.match(r'^[0-9]{1,5}\s*[\.、]\s*.+$', candidate.strip()))

        previous = lines[index - 1] if index > 0 else ''
        following = lines[index + 1] if index + 1 < len(lines) else ''
        if number == 1 and is_numbered(following):
            return True
        if number > 1 and is_numbered(previous):
            return True
        return False

    def match_chapter(self, line, index, lines):
        stripped = line.strip()
        if not stripped or len(stripped) > 60:
            return None

        for pattern in self.patterns:
            if pattern.get('name') == '数字章节' and self._looks_like_numbered_list(index, lines):
                continue
            if re.match(pattern['regex'], stripped):
                return pattern
        return None

    def detect(self, lines: List[str]) -> List[Chapter]:
        chapters: List[Chapter] = []
        current_chapter: Optional[Chapter] = None
        intro_lines: List[str] = []

        for index, line in enumerate(lines):
            matched = self.match_chapter(line, index, lines)
            if matched:
                if current_chapter:
                    chapters.append(current_chapter)
                current_chapter = Chapter(
                    index=len(chapters) + 1,
                    title=line.strip(),
                    content=[]
                )
                continue

            if current_chapter:
                current_chapter.content.append(line)
            elif line.strip():
                intro_lines.append(line)

        if current_chapter:
            chapters.append(current_chapter)

        if intro_lines:
            chapters.insert(0, Chapter(index=0, title='简介', content=intro_lines))

        if not chapters:
            chapters = [Chapter(index=1, title='正文', content=lines)]

        return chapters
