"""EPUB cover document helpers; the default cover is generated as XHTML/CSS."""
from typing import Callable


def generate_text_cover_html(title: str, escape_xml: Callable[[str], str]) -> str:
    """Build the existing white page with a centered black book title."""
    safe_title = escape_xml(title)
    return f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml">
<head>
    <title>封面</title>
    <link rel="stylesheet" type="text/css" href="style/nav.css"/>
</head>
<body class="cover text-cover">
    <div class="cover-content">
        <h1>{safe_title}</h1>
    </div>
</body>
</html>'''