import ast
import tempfile
import unittest
import zipfile
from pathlib import Path

from core import ConvertOptions, analyze_txt, convert_txt_to_epub, validate_epub


class CoreConversionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def write_txt(self, name, content, encoding="utf-8"):
        path = self.root / name
        path.write_bytes(content.encode(encoding))
        return path

    def test_utf8_text_encoding_and_chapter(self):
        path = self.write_txt("UTF8书籍.txt", "第一章 开始\n第一段内容")
        result = analyze_txt(path)
        self.assertEqual(result.encoding, "utf-8")
        self.assertEqual(result.chapter_count, 1)
        self.assertEqual(result.chapter_titles, ["第一章 开始"])

    def test_gbk_text(self):
        text = "第一章 序幕\n这是 GBK 编码的正文。"
        path = self.write_txt("GBK书籍.txt", text, "gbk")
        result = analyze_txt(path)
        self.assertIn(result.encoding.lower().replace("_", "-"), {"gb18030", "gbk", "gb2312"})
        self.assertIn("GBK 编码", "\n".join(result.chapters[0].content))

    def test_gb18030_text_with_extended_character(self):
        text = "第一章 序幕\n扩展字符𠀀仍可正确读取。"
        path = self.write_txt("GB18030书籍.txt", text, "gb18030")
        result = analyze_txt(path)
        self.assertIn(result.encoding.lower().replace("_", "-"), {"gb18030", "gbk", "gb2312"})
        self.assertIn("𠀀", "\n".join(result.chapters[0].content))

    def test_standard_first_chapter(self):
        path = self.write_txt("标准.txt", "第一章 开端\n正文")
        result = analyze_txt(path)
        self.assertEqual(result.chapters[0].title, "第一章 开端")

    def test_numeric_chapters(self):
        path = self.write_txt(
            "数字章节.txt",
            "1. 破晓\n第一段内容\n\n2. 黄昏\n第二段内容",
        )
        result = analyze_txt(path)
        self.assertEqual(
            [chapter.title for chapter in result.chapters],
            ["1. 破晓", "2. 黄昏"],
        )

    def test_body_numbered_list_is_not_misidentified(self):
        path = self.write_txt(
            "列表.txt",
            "使用说明\n1. 打开设置\n2. 点击保存\n这些是正文中的操作步骤。",
        )
        result = analyze_txt(path)
        self.assertEqual(result.chapter_count, 1)
        self.assertEqual(result.chapters[0].title, "简介")

    def test_text_without_chapters_uses_existing_fallback(self):
        path = self.write_txt("无章节.txt", "普通正文第一行\n普通正文第二行")
        result = analyze_txt(path)
        self.assertEqual(result.chapter_count, 1)
        self.assertEqual(result.chapters[0].title, "简介")
        self.assertIn("普通正文第一行", result.chapters[0].content)

    def test_long_novel_with_5000_chapters(self):
        text = "\n".join(
            line
            for index in range(1, 5001)
            for line in (f"第{index}章 标题", f"正文内容第{index}")
        )
        path = self.write_txt("长篇.txt", text)
        result = analyze_txt(path, max_preview_chapters=100)
        self.assertEqual(result.chapter_count, 5000)
        self.assertEqual(len(result.chapter_titles), 100)
        self.assertEqual(result.chapter_titles[0], "第1章 标题")
        self.assertEqual(result.chapter_titles[-1], "第100章 标题")

    def test_conversion_creates_openable_valid_epub(self):
        source = self.write_txt(
            "测试书-作者.txt",
            "第一章 开始\n正文第一段\n\n第二段\n第二章 继续\n正文第二章",
        )
        analysis = analyze_txt(source)
        self.assertEqual(analysis.title, "测试书")
        self.assertEqual(analysis.author, "作者")
        output = self.root / "result.epub"
        progress = []
        result = convert_txt_to_epub(
            source,
            output,
            ConvertOptions(title="测试书", author="作者"),
            progress_callback=lambda percent, message: progress.append((percent, message)),
        )

        self.assertGreater(result.file_size, 0)
        self.assertGreater(output.stat().st_size, 0)
        self.assertEqual(result.chapter_count, 2)
        self.assertTrue(progress)
        self.assertTrue(all(isinstance(percent, int) for percent, _ in progress))
        self.assertTrue(all(0 <= percent <= 100 for percent, _ in progress))
        self.assertEqual(progress[-1][0], 100)

        with zipfile.ZipFile(output, "r") as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.namelist()[0], "mimetype")
            self.assertEqual(archive.read("mimetype"), b"application/epub+zip")
            self.assertIn("META-INF/container.xml", archive.namelist())
            cover = archive.read("OEBPS/cover.xhtml").decode("utf-8")
            self.assertIn("<h1>测试书</h1>", cover)
        self.assertTrue(validate_epub(output)["zip_valid"])

    def test_filename_author_only_when_tail_looks_like_a_name(self):
        from core import extract_metadata

        cases = {
            "测试书-作者.txt": ("测试书", "作者"),
            "斗破苍穹_天蚕土豆.txt": ("斗破苍穹", "天蚕土豆"),
            "no_chapters.txt": ("no_chapters", "佚名"),
            "三体-第2部.txt": ("三体-第2部", "佚名"),
            "书名-这一段明显太长了不可能是作者名.txt": ("书名-这一段明显太长了不可能是作者名", "佚名"),
            "-作者.txt": ("-作者", "佚名"),
            "The Hobbit - Tolkien.txt": ("The Hobbit", "Tolkien"),
            "没有分隔符.txt": ("没有分隔符", "佚名"),
        }
        for name, (title, author) in cases.items():
            with self.subTest(name=name):
                meta = extract_metadata(Path(name))
                self.assertEqual((meta["title"], meta["author"]), (title, author))

    def test_core_imports_are_platform_independent(self):
        forbidden = {"kivy", "android", "jnius", "PySide6", "PyQt5", "PyQt6", "tkinter"}
        core_dir = Path(__file__).resolve().parents[1] / "core"
        for source_path in core_dir.glob("*.py"):
            tree = ast.parse(source_path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    roots = {alias.name.split(".")[0] for alias in node.names}
                elif isinstance(node, ast.ImportFrom) and node.module:
                    roots = {node.module.split(".")[0]}
                else:
                    continue
                self.assertFalse(
                    roots & forbidden,
                    f"{source_path.name} imports a platform UI/API: {roots & forbidden}",
                )


if __name__ == "__main__":
    unittest.main()