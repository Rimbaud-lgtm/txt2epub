import re


class TextPurifier:
    """文本净化器：基础净化安全，小说水印只匹配高置信度模板。"""

    DEFAULT_RULES = [
        {'name': '不可见非法控制字符', 'regex': r'[\x00-\x08\x0b-\x0c\x0e-\x1f]', 'replace': ''},
        {'name': '连续乱码符号', 'regex': r'[□■◆▲▼★☆]{2,}', 'replace': ''},
        {
            'name': '高置信度广告括号',
            'regex': r'【[^】]*(?:广告|推广|最新章节|首发|求月票|推荐票)\s*[:：][^】]*】',
            'replace': ''
        },
        {
            'name': '高置信度小说水印',
            'regex': r'(?:www\.[a-zA-Z0-9\-]+\.(?:com|net|org|cn)|看书网|笔趣阁|顶点小说|飞卢小说)',
            'replace': ''
        },
    ]

    NOVEL_RULES = [
        {
            'name': '小说下载推广',
            'regex': r'(?i)^.*(?:下载|扫码|安装).*(?:APP|app|客户端).*$',
            'replace': ''
        },
        {
            'name': '小说网址推广',
            'regex': r'(?i)^.*(?:推广|广告|首发|最新章节|书友群).*(?:https?://\S+).*$',
            'replace': ''
        },
    ]

    def __init__(self, custom_rules=None, novel_mode=True):
        self.rules = list(custom_rules) if custom_rules else []
        self.rules.extend(self.DEFAULT_RULES)
        if novel_mode:
            self.rules.extend(self.NOVEL_RULES)
        # Compile once instead of paying the re module cache lookup on every
        # purify() call. Same patterns, same IGNORECASE flag, same order.
        self._compiled_rules = [
            (re.compile(rule['regex'], re.IGNORECASE), rule['replace'])
            for rule in self.rules
        ]

    def purify(self, text: str) -> str:
        for pattern, replacement in self._compiled_rules:
            text = pattern.sub(replacement, text)
        return text
