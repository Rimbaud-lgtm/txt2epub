import os
import uuid
import zipfile
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .cover import generate_text_cover_html
from .models import Chapter


class PureEPUBGenerator:
    """
    纯 Python EPUB 生成器，无需 lxml 或 C 扩展。
    支持 EPUB 3.0 标准及 EPUB 2.0 (NCX) 向下兼容，支持封面与自定义排版
    """
    
    DEFAULT_CSS = '''
    @charset "utf-8";
    body {
        margin: 5% 5%;
        padding: 0;
        font-family: "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", "Heiti SC", sans-serif;
        line-height: 1.8;
        text-align: justify;
        color: #2c3e50;
    }
    h1 {
        text-align: center;
        margin: 1.5em 0 1em;
        font-size: 1.4em;
        font-weight: bold;
        color: #1a252f;
        page-break-before: always;
    }
    h2 {
        text-align: center;
        margin: 1.2em 0 0.8em;
        font-size: 1.2em;
    }
    p {
        text-indent: 2em;
        margin: 0.6em 0;
        word-break: break-word;
    }
    .intro {
        font-style: italic;
        color: #555;
        border-left: 3px solid #3498db;
        padding-left: 1em;
        margin: 1em 0;
    }
    .scene-break {
        height: 0.55em;
        margin: 0;
        padding: 0;
    }
    .cover {
        text-align: center;
        padding: 0;
        margin: 0;
    }
    .cover img {
        max-width: 100%;
        max-height: 100%;
        height: auto;
    }
    .text-cover {
        display: table;
        width: 100%;
        height: 100vh;
        min-height: 100vh;
        background: #ffffff;
        color: #111111;
    }
    .cover-content {
        display: table-cell;
        width: 100%;
        height: 100vh;
        padding: 0 10%;
        margin: 0;
        vertical-align: middle;
        text-align: center;
    }
    .cover-content h1 {
        color: #111111;
        font-size: 2.6em;
        line-height: 1.35;
        margin: 0;
        text-indent: 0;
        font-weight: bold;
        text-align: center;
    }
    ol.toc {
        list-style-type: none;
        padding-left: 0;
        line-height: 2.2;
    }
    ol.toc li {
        border-bottom: 1px dashed #eee;
        padding: 4px 0;
    }
    ol.toc a {
        text-decoration: none;
        color: #2980b9;
    }
    '''
    
    def __init__(self, css: Optional[str] = None):
        self.css = css or self.DEFAULT_CSS
    
    def generate(
        self,
        chapters: List[Chapter],
        metadata: Dict[str, str],
        output_path: str,
        cover_path: Optional[str] = None,
        progress_callback: Optional[Callable[[int, str], None]] = None
    ) -> str:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        
        title = metadata.get('title', '未知书名')
        author = metadata.get('author', '未知作者')
        desc = metadata.get('description', '')
        lang = metadata.get('language', 'zh-CN')
        # 每次生成使用新的 UUID，避免同名/同作者图书被阅读器误判为同一本书。
        book_id = 'urn:uuid:' + str(uuid.uuid4())
        metadata = dict(metadata)
        metadata['_identifier'] = book_id
        
        total_steps = len(chapters) + 5
        current_step = 0
        
        def notify(msg):
            nonlocal current_step
            current_step += 1
            if progress_callback:
                progress_callback(min(int(current_step * 100 / total_steps), 99), msg)
        
        notify("正在创建 EPUB 容器包...")
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zf:
            # 1. mimetype (必须首个写入且不压缩)
            zf.writestr('mimetype', 'application/epub+zip', compress_type=zipfile.ZIP_STORED)
            
            # 2. META-INF/container.xml
            container_xml = '''<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
    <rootfiles>
        <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
    </rootfiles>
</container>'''
            zf.writestr('META-INF/container.xml', container_xml)
            
            # 3. 样式表
            zf.writestr('OEBPS/style/nav.css', self.css)
            
            # 4. 封面：优先使用图片，没有图片时自动生成文字封面。
            cover_info = {
                'html_id': 'cover-html',
                'html_href': 'cover.xhtml'
            }
            if cover_path and os.path.exists(cover_path):
                notify("正在写入图片封面...")
                ext = Path(cover_path).suffix.lower()
                mime_type = 'image/jpeg' if ext in ('.jpg', '.jpeg') else ('image/png' if ext == '.png' else 'image/jpeg')
                with open(cover_path, 'rb') as img_f:
                    zf.writestr(f'OEBPS/images/cover{ext}', img_f.read())

                cover_html = f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml">
<head>
    <title>封面</title>
    <link rel="stylesheet" type="text/css" href="style/nav.css"/>
</head>
<body class="cover">
    <div class="cover">
        <img src="images/cover{ext}" alt="Cover"/>
    </div>
</body>
</html>'''
                cover_info.update({
                    'img_id': 'cover-img',
                    'img_href': f'images/cover{ext}',
                    'mime_type': mime_type
                })
            else:
                notify("正在生成文字封面...")
                cover_html = generate_text_cover_html(title, self._escape_xml)
            zf.writestr('OEBPS/cover.xhtml', cover_html)
            
            # 5. 章节内容写入
            chapter_items = []
            for idx, ch in enumerate(chapters):
                filename = f'chapter_{ch.index:04d}.xhtml'
                html_content = self._create_chapter_html(ch)
                zf.writestr(f'OEBPS/{filename}', html_content)
                chapter_items.append({
                    'id': f'chapter_{ch.index:04d}',
                    'filename': filename,
                    'title': ch.title or f'第 {ch.index} 章'
                })
                if idx % max(1, len(chapters) // 20) == 0:
                    notify(f"正在写入第 {idx + 1}/{len(chapters)} 章...")
            
            # 6. 生成目录页 (EPUB 3 toc.xhtml)
            notify("正在生成目录导航...")
            toc_html = self._create_toc_html(chapter_items, title)
            zf.writestr('OEBPS/toc.xhtml', toc_html)
            
            # 7. 生成 NCX (EPUB 2 / 老旧阅读器兼容)
            ncx_xml = self._create_ncx(metadata, chapter_items)
            zf.writestr('OEBPS/toc.ncx', ncx_xml)
            
            # 8. 生成 content.opf
            notify("正在打包元数据与书脊...")
            opf_xml = self._create_opf(metadata, chapter_items, cover_info)
            zf.writestr('OEBPS/content.opf', opf_xml)
        
        if progress_callback:
            progress_callback(100, "EPUB 生成完毕！")
        return str(out)
    
    def _create_chapter_html(self, chapter: Chapter) -> str:
        lines_html = []
        previous_blank = False
        for line in chapter.content:
            line_str = line.strip()
            if line_str:
                lines_html.append(f'<p>{self._escape_xml(line_str)}</p>')
                previous_blank = False
            elif lines_html and not previous_blank:
                lines_html.append('<p class="scene-break">&#160;</p>')
                previous_blank = True

        content = '\n'.join(lines_html) if lines_html else '<p>（本章无文字内容）</p>'
        cls = 'intro' if chapter.index == 0 else 'chapter-body'
        
        return f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-CN">
<head>
    <meta charset="utf-8"/>
    <title>{self._escape_xml(chapter.title)}</title>
    <link rel="stylesheet" type="text/css" href="style/nav.css"/>
</head>
<body>
    <h1>{self._escape_xml(chapter.title)}</h1>
    <div class="{cls}">
{content}
    </div>
</body>
</html>'''
    
    def _create_toc_html(self, chapter_items: List[Dict], title: str) -> str:
        toc_li = []
        for ch in chapter_items:
            toc_li.append(f'        <li><a href="{ch["filename"]}">{self._escape_xml(ch["title"])}</a></li>')
        toc_body = '\n'.join(toc_li)
        
        return f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-CN">
<head>
    <meta charset="utf-8"/>
    <title>目录 - {self._escape_xml(title)}</title>
    <link rel="stylesheet" type="text/css" href="style/nav.css"/>
</head>
<body>
    <nav epub:type="toc" id="toc">
        <h1>目录</h1>
        <ol class="toc">
{toc_body}
        </ol>
    </nav>
</body>
</html>'''
    
    def _create_ncx(self, metadata: Dict[str, str], chapter_items: List[Dict]) -> str:
        title = metadata.get('title', 'Unknown')
        author = metadata.get('author', 'Unknown')
        book_id = metadata.get('_identifier') or ('urn:uuid:' + str(uuid.uuid4()))
        nav_points = []
        
        for play_order, ch in enumerate(chapter_items, start=1):
            nav_points.append(f'''        <navPoint id="navPoint-{play_order}" playOrder="{play_order}">
            <navLabel><text>{self._escape_xml(ch["title"])}</text></navLabel>
            <content src="{ch["filename"]}"/>
        </navPoint>''')
        
        nav_map = '\n'.join(nav_points)
        return f'''<?xml version="1.0" encoding="UTF-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
    <head>
        <meta name="dtb:uid" content="{book_id}"/>
        <meta name="dtb:depth" content="1"/>
        <meta name="dtb:totalPageCount" content="0"/>
        <meta name="dtb:maxPageNumber" content="0"/>
    </head>
    <docTitle><text>{self._escape_xml(title)}</text></docTitle>
    <docAuthor><text>{self._escape_xml(author)}</text></docAuthor>
    <navMap>
{nav_map}
    </navMap>
</ncx>'''
    
    def _create_opf(self, metadata: Dict[str, str], chapter_items: List[Dict], cover_info: Optional[Dict]) -> str:
        title = metadata.get('title', '未知书名')
        author = metadata.get('author', '未知作者')
        desc = metadata.get('description', '')
        lang = metadata.get('language', 'zh-CN')
        book_id = metadata.get('_identifier') or ('urn:uuid:' + str(uuid.uuid4()))
        
        manifest_entries = [
            '        <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
            '        <item id="toc" href="toc.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
            '        <item id="css" href="style/nav.css" media-type="text/css"/>'
        ]
        spine_entries = [
            '        <itemref idref="toc"/>'
        ]
        
        if cover_info:
            if cover_info.get('img_id'):
                manifest_entries.append(f'        <item id="{cover_info["img_id"]}" href="{cover_info["img_href"]}" media-type="{cover_info["mime_type"]}" properties="cover-image"/>')
            manifest_entries.append(f'        <item id="{cover_info["html_id"]}" href="{cover_info["html_href"]}" media-type="application/xhtml+xml"/>')
            spine_entries.insert(0, f'        <itemref idref="{cover_info["html_id"]}"/>')
        
        for ch in chapter_items:
            manifest_entries.append(f'        <item id="{ch["id"]}" href="{ch["filename"]}" media-type="application/xhtml+xml"/>')
            spine_entries.append(f'        <itemref idref="{ch["id"]}"/>')
        
        manifest_str = '\n'.join(manifest_entries)
        spine_str = '\n'.join(spine_entries)
        
        cover_meta = '<meta name="cover" content="cover-img"/>' if cover_info and cover_info.get('img_id') else ''
        desc_meta = f'<dc:description>{self._escape_xml(desc)}</dc:description>' if desc else ''
        
        return f'''<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="BookId">
    <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
        <dc:identifier id="BookId">{book_id}</dc:identifier>
        <dc:title>{self._escape_xml(title)}</dc:title>
        <dc:creator>{self._escape_xml(author)}</dc:creator>
        <dc:language>{lang}</dc:language>
        {desc_meta}
        {cover_meta}
    </metadata>
    <manifest>
{manifest_str}
    </manifest>
    <spine toc="ncx">
{spine_str}
    </spine>
</package>'''
    
    @staticmethod
    def _escape_xml(text: str) -> str:
        if not text:
            return ''
        return (text
                .replace('&', '&amp;')
                .replace('<', '&lt;')
                .replace('>', '&gt;')
                .replace('"', '&quot;')
                .replace("'", '&apos;'))
