# TXT 转 EPUB

把 TXT 小说或文章转成带目录的 EPUB 3 电子书。Windows 和 Android 共用一套 Kivy 界面，转换逻辑也可以作为服务端和云函数使用。

![界面截图：源文件卡片、章节目录和章节预览](docs/screenshot.png)

## 下载

到 [Releases](../../releases) 下载最新版：

- **Windows：** `txt2epub-*-windows.exe`，双击即用。
- **Android：** `txt2epub-*-android.apk`，安装时需要允许"安装未知来源应用"。

## 功能

- **自动识别编码：** UTF-8、GB18030、GBK、Big5、UTF-16，也可以手动指定。
- **自动识别章节：** 「第一章」「第1回」「Chapter 1」「Part 2」、单独一行的「一、二、三……」等格式，转换前可以预览目录和正文。
- **书名和作者：** 从文件名读取，比如「书名-作者.txt」；读不出作者时填「佚名」，也可以手动改。
- **封面：** 可以选 JPG 或 PNG 图片；不选的话自动生成白底黑字的书名封面，书架上也有缩略图。
- **正文清理：** 去掉网址广告、控制字符和多余空行，保留正常内容。
- **不覆盖旧书：** 同名 EPUB 已存在时另存为「书名 (2).epub」。
- **界面：** 叠放卡片，可以上下或左右滑动切换；按钮带弹性动画。Windows 支持把 TXT 直接拖进窗口。

## 从源码运行

需要 Python 3.11。

    python -m pip install -r requirements.txt
    python main.py

### 打包 Windows EXE

    python build_exe.py

输出 `dist/TXT转EPUB.exe`（单文件版）和 `dist_fast/TXT转EPUB快速版/`（文件夹版，启动更快，使用时要保留旁边的 `_internal` 文件夹）。

### 打包 Android APK

在 Linux、WSL2 或 Docker 里：

    buildozer android debug

APK 输出到 `bin/`。第一次构建会下载 Android SDK、NDK 和 Gradle，需要较长时间。

### 自动发布

推送 `v*` 格式的 tag（例如 `v1.2.0`）时，`.github/workflows/release.yml` 会分别打包 Windows EXE 和 Android APK，并附加到同名 Release。也可以在 Actions 页面手动运行，这时只上传构建产物，不创建 Release。

## 项目结构

    main.py                  界面（Windows / Android 共用）
    core/                    转换逻辑：编码探测、章节识别、正文清洗、封面、EPUB 组装
    server/                  FastAPI 服务
    cloudfunctions/          腾讯云 CloudBase 云函数
    miniprogram/             微信小程序前端
    tests/                   核心逻辑单元测试
    assets/icon/             应用图标（SVG 源文件和生成脚本）
    fonts/                   思源黑体（Noto Sans SC）
    chardet/                 内置的 chardet 5.2.0 编码探测库

服务端和云函数的接口与部署说明见 [`server/README.md`](server/README.md) 和 [`cloudfunctions/txt2epub/README.md`](cloudfunctions/txt2epub/README.md)。云函数的凭证和环境 ID 都从环境变量读取，仓库里只有占位符。

## 测试

    python -m unittest discover -s tests -p "test_*.py" -v     # 核心逻辑
    cd server && python -m pytest -q tests                      # 服务端
    python -m pytest -q cloudfunctions/txt2epub/tests           # 云函数

## 许可证

本项目代码使用 [MIT 许可证](LICENSE)。第三方部分各自保留原许可证：`fonts/` 里的思源黑体使用 [SIL Open Font License 1.1](fonts/OFL.txt)，`chardet/` 使用 LGPL 2.1 或更新版本。
