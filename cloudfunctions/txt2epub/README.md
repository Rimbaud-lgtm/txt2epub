# txt2epub 普通事件云函数（ZC-2A）

这是 CloudBase 普通事件函数包，入口 index.main，目标配置：

- name: txt2epub
- runtime: Python 3.11
- handler: index.main
- memory: 512 MB
- timeout: 60 秒
- event / 普通云函数；无 HTTP trigger、无预置并发

本目录和构建脚本不会创建或部署任何云端资源。

## Action

- session：只使用平台注入的 event.userInfo.openId，返回 ownerId。
- analyze：从 Storage 下载 owner-scoped TXT，复用现有 analyze_path/Core，最多返回 100 个章节标题，不返回章节正文。
- convert：复用现有 convert_path/Core 和生产 EPUB 校验，上传到 users/{owner}/outputs/{jobId}.epub。默认保留输入 TXT/封面。

失败时返回统一的 success=false/error.code/error.message，不返回 traceback。日志只记录 allowlisted action 和异常类型，不记录 event、小说正文或凭证。

## 工作区与权限

- Linux 云函数工作区固定为 /tmp/txt2epub/{jobId}/，finally 清理。
- 服务端沿用现有限制：TXT 30 MiB、cover 10 MiB、20,000 章、EPUB 100 MiB。
- 输入对象只能在 users/{owner}/uploads/；输出对象只能在 users/{owner}/outputs/。
- Storage adapter 继续执行 owner scope 检查；Cloud Storage 权限保持“仅创建者可读写”。
- TXT2EPUB_DELETE_INPUTS_AFTER_SUCCESS 始终保持 false。

## 依赖与锁定

直接依赖：

    chardet==5.2.0
    httpx==0.28.1
    Pillow==12.3.0

requirements-lock.txt 固定本次 Python 3.11 CI 实际解析出的全部直接/传递依赖。完整包不包含 FastAPI、Uvicorn、Pydantic 或 python-multipart。构建器验证 vendor/ 中的版本集合必须与 lock 完全一致。

## 构建产物

在 Python 3.11 Linux x86_64 环境执行：

    python cloudfunctions/txt2epub/build_function.py

生成：

- build/txt2epub-function/ — 解压目录
- build/txt2epub-function.zip — ZIP 根目录直接包含 index.py、handler.py、core/、server/ 和 vendor/
- build/txt2epub-function.zip.sha256 — ZIP SHA256 sidecar

构建会使用 requirements-lock.txt，检查 Python import graph、已安装版 chardet、禁止依赖、ZIP CRC/结构，并输出 package size、ZIP size 和 SHA256。CI 在所有检查通过后上传与该次成功运行对应的 ZIP+SHA256 artifact（保留 7 天）；ZC-2A 必须使用这个 artifact，不能另行重建。

Windows 或非 Python 3.11 环境可用 --source-only 检查纯源码布局；该模式不生成可部署 ZIP：

    python cloudfunctions/txt2epub/build_function.py --source-only

对已有 ZIP 单独复核结构和 SHA256：

    python cloudfunctions/txt2epub/build_function.py --verify-zip

## Storage Auth Gate

函数运行时优先用 TENCENTCLOUD_SECRETID / TENCENTCLOUD_SECRETKEY / TENCENTCLOUD_SESSIONTOKEN 生成 TC3 HTTP API Authorization；缺少运行时临时凭证时，才读取已有的 TXT2EPUB_CLOUDBASE_API_KEY 或 CLOUDBASE_APIKEY 作为兼容回退。不会创建、输出或写入任何 API Key。

CI 使用 Fake Storage，不证明真实运行角色权限、免费环境可用性或 Storage HTTP API 实际接受临时凭证。任何 ACTION_FORBIDDEN、STORAGE_EXCEED_AUTHORITY、AUTH 错误或付费提示都必须停止 ZC-2A；不创建 API Key，不修改 Storage 规则，不启用付费。

## 本地测试

    python -m pytest -q cloudfunctions/txt2epub/tests
    python -m unittest discover -s tests -p "test_*.py" -v
    python -m pytest -q server/tests

这些自动测试不部署、不连接真实 CloudBase，也不包含小说正文或凭证。

在 session 成功日志中只记录 TCB_ENV 与三项 TENCENTCLOUD 临时凭证的 present/missing 标记，不记录变量值；小程序响应只返回 success 和 ownerId。
