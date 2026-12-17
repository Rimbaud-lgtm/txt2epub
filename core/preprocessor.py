import re
from typing import List

# Module-level precompiled patterns. The original called re.sub twice per line
# with string patterns; these are the same patterns with the same flags, so the
# result is identical character for character.
_LEADING_BLANK_RE = re.compile('^[ \t\u3000]+')
_TRAILING_BLANK_RE = re.compile('[ \t\u3000]+$')


class TextPreprocessor:
    """Text preprocessor: normalises blank lines, keeps one paragraph break."""

    @staticmethod
    def preprocess(lines: List[str]) -> List[str]:
        processed = []
        pending_blank = False

        for line in lines:
            cleaned = _LEADING_BLANK_RE.sub('', line)
            cleaned = _TRAILING_BLANK_RE.sub('', cleaned)
            cleaned = cleaned.replace('\r', '')

            if not cleaned:
                if processed and not pending_blank:
                    processed.append('')
                pending_blank = True
                continue

            processed.append(cleaned)
            pending_blank = False

        while processed and processed[-1] == '':
            processed.pop()
        return processed
