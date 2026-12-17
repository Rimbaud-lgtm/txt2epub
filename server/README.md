# TXT2EPUB FastAPI 本地服务

本服务保留本地 multipart API，并提供可选的 CloudBase fileID API。两种入口共用项目根目录中的 core 和同一转换服务；不引入数据库、队列或任务表。

## Runtime 与依赖

使用 Python 3.11：

~~~powershell
conda activate txt2epub-server-py311
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
~~~

服务独立安装 chardet 5.2.0。启动时会把项目根目录追加到 Python 搜索路径末尾，优先使用 site-packages 的 chardet；若解析到了 APP/chardet，服务会拒绝启动。

## 临时工作目录

Linux/macOS 默认每个请求写入 /tmp/txt2epub/<jobId>/。Windows 本地开发可以设置可写临时目录：

~~~powershell
$env:TXT2EPUB_WORK_ROOT = "$env:TEMP\txt2epub"
~~~

每个请求使用随机 UUID 子目录。分析在请求结束时清理；转换用分块响应 EPUB，并在响应完成或中断时通过 finally 清理。所有限制都在 app/config.py 中集中定义，可通过 TXT2EPUB_* 环境变量覆盖。

默认限制：TXT 30 MiB、封面 10 MiB、封面 4,000 万像素、20,000 章、EPUB 100 MiB、章节标题预览 100 条。单进程默认同时处理 1 个完整任务；本地转换占用期覆盖 EPUB 流式发送，CloudBase 转换覆盖下载、转换和上传，忙时返回 SERVICE_BUSY。

## 启动

从 server 目录运行，使安装依赖优先于项目根目录 vendored chardet：

~~~powershell
Set-Location E:\txt转epub\APP\server
$env:TXT2EPUB_WORK_ROOT = "$env:TEMP\txt2epub"
$env:TXT2EPUB_ENABLE_LOCAL_MULTIPART = "true"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
~~~

健康检查：

~~~powershell
Invoke-RestMethod http://127.0.0.1:8000/health
~~~

## API

### GET /health

~~~json
{"ok":true,"service":"txt2epub-api"}
~~~

### POST /api/analyze

发送 multipart/form-data：必填 file（.txt），可选 encoding 和 purify。

~~~powershell
curl.exe -X POST http://127.0.0.1:8000/api/analyze -F "file=@.\book.txt" -F "encoding=auto" -F "purify=true"
~~~

成功只返回书名、作者、编码、章节数、统计信息和最多 100 个章节标题；不会返回完整章节对象或正文。

~~~json
{
  "title": "书名",
  "author": "作者",
  "encoding": "utf-8",
  "chapterCount": 2,
  "statistics": {"totalLines": 8, "totalWords": 35},
  "chapterTitles": ["第一章 开始", "第二章 继续"]
}
~~~

### POST /api/convert

发送 multipart/form-data：必填 file（.txt），可选 cover（JPEG/PNG）、title、author、encoding 和 purify。响应体是经过校验的 EPUB 二进制；下载文件名、大小、章节数和编码在响应头中。

~~~powershell
curl.exe -X POST http://127.0.0.1:8000/api/convert -F "file=@.\book.txt" -F "cover=@.\cover.jpg" -F "title=书名" -F "author=作者" -F "encoding=auto" -o .\book.epub
~~~

统一错误格式，不包含异常详情或 traceback：

~~~json
{"success":false,"code":"FILE_TOO_LARGE","message":"上传文件超过允许大小"}
~~~

## 测试

从 server 目录运行：

~~~powershell
python -m pytest -q tests
~~~

## 性能基线

脚本生成 64 KiB、10 MiB、29 MiB 的 UTF-8 TXT，分别含 10、700、2,000 章。每个样本在独立 Python 进程中测量输入字节数、章节数、analyze_txt 耗时、convert_txt_to_epub 耗时、EPUB 字节数和进程峰值工作集/RSS。

~~~powershell
python performance_benchmark.py --output performance/baseline.json
~~~

convert_seconds 覆盖服务端章节预检、core.convert_txt_to_epub() 和服务端再次校验；另列三个阶段的耗时。基线不包含 multipart 上传和 HTTP 往返时间；脚本不复制或修改 core 算法。

## CloudBase Storage adapter（Phase 3A）

CloudBase 入口与本地 multipart 接口分开，Core 算法仍只有一份：

- POST /api/cloud/analyze：JSON txtFileID → 下载到独立 job 工作区 → 调用 core.analyze_txt() → 返回 metadata/statistics 和最多 100 个章节标题。
- POST /api/cloud/convert：JSON txtFileID / 可选 coverFileID → 下载 → 调用共享转换服务与 core.convert_txt_to_epub() → EPUB ZIP/XML/manifest 校验 → 上传到 CloudBase → 返回 outputFileID。
- 本地 POST /api/analyze 和 POST /api/convert 仍是 multipart adapter；本地 convert 仍流式返回 EPUB 二进制。

请求示例：

~~~json
{
  "txtFileID": "cloud://env-id.bucket/users/USER_ID/uploads/book.txt",
  "encoding": "auto",
  "purify": true
}
~~~

CloudBase convert 另外接受：

~~~json
{
  "txtFileID": "cloud://env-id.bucket/users/USER_ID/uploads/book.txt",
  "coverFileID": "cloud://env-id.bucket/users/USER_ID/uploads/cover.png",
  "title": "书名",
  "author": "作者",
  "encoding": "auto",
  "purify": true
}
~~~

成功响应示例：

~~~json
{
  "success": true,
  "jobId": "server-generated-uuid-hex",
  "outputFileID": "cloud://env-id.bucket/users/USER_ID/outputs/server-generated-uuid-hex.epub",
  "outputFileName": "书名.epub",
  "outputFileSize": 123456,
  "chapterCount": 700,
  "encoding": "utf-8"
}
~~~

### 身份与对象归属

CloudBase endpoints require a trusted authentication integration. The default resolver only accepts a Principal placed on request.state.principal by verified server middleware; it ignores user-supplied IDs in JSON, query strings, and headers. Without that verifier, CloudBase API requests fail closed with AUTH_REQUIRED. Tests inject a principal directly.

The trusted principal contains subject and a path-safe storage_owner_id. Client uploads must use:

~~~text
users/{storage_owner_id}/uploads/<unique-name>.txt
users/{storage_owner_id}/uploads/<unique-name>.png
~~~

The server checks every input fileID against the verified owner path before it uses its CloudBase server credential. Outputs are uploaded under users/{storage_owner_id}/outputs/{server-job-id}.epub. Wrong-owner IDs return the same not-found response as missing files.

CloudBase server credentials can access storage beyond a client’s security rules, so those rules do not replace this application-level ownership check. The API key must remain in the server environment and must not be sent to the Mini Program, logged, or added to GitHub Actions. See [CloudBase Storage security rules](https://docs.cloudbase.net/storage/security-rules) and [CloudBase AccessToken](https://docs.cloudbase.net/http-api/basic/access-token).

### CloudBase configuration

Set both variables to enable the adapter; leave both unset for local-only development:

~~~powershell
$env:TXT2EPUB_CLOUDBASE_ENV_ID = "your-environment-id"
$env:TXT2EPUB_CLOUDBASE_API_KEY = "<server-side API key from secret storage>"
$env:TXT2EPUB_ENABLE_LOCAL_MULTIPART = "false"
$env:TXT2EPUB_DELETE_INPUTS_AFTER_SUCCESS = "false"
~~~


Safe deployment defaults:

- Local development explicitly sets TXT2EPUB_ENABLE_LOCAL_MULTIPART=true.
- Production leaves TXT2EPUB_ENABLE_LOCAL_MULTIPART=false. The middleware rejects /api/analyze and /api/convert before multipart parsing; /health and the CloudBase JSON routes are unaffected.
- TXT2EPUB_DELETE_INPUTS_AFTER_SUCCESS defaults to false. Enable it only after a real Mini Program download test confirms the outputFileID is readable by its owner.
- For a Mini Program-only CloudRun service, disable Public Network Access in CloudBase service settings. CloudBase documents that callContainer remains available after public access is disabled: [CloudBase service settings](https://docs.cloudbase.net/run/deploy/service-setting), [Mini Program callContainer access](https://docs.cloudbase.net/run/develop/access/mini).
Optional storage timeout:

~~~powershell
$env:TXT2EPUB_STORAGE_TIMEOUT_SECONDS = "120"
~~~

The adapter implements the classic/traditional CloudBase Storage HTTP API used by the original design brief (/v1/storages/get-objects-download-info and /v1/storages/get-objects-upload-info). It uses short-lived signed COS transfer details returned by CloudBase. The CI and tests use fake/mock storage; no real CloudBase environment or credentials have been configured.

Local TXT, cover, and EPUB files are removed with the per-job workspace in finally. CloudBase TXT/cover objects are deleted after a successful EPUB upload; delete failures are best-effort and logged without file IDs or content. CloudBase output objects are not automatically expired in Phase 3A; configure input/output lifecycle cleanup before production deployment.

## Server hardening in Phase 3A

- Pillow fully decodes JPEG/PNG covers and enforces the configured pixel ceiling; file signatures alone are insufficient.
- Unknown analyzer exceptions become generic INTERNAL_ERROR 500 responses; known encoding errors remain 422.
- Explicit metadata and parsed book text are checked for XML 1.0-invalid control characters before EPUB generation.
- The server validates generated container/OPF/XHTML/NCX XML, manifest target existence, and spine references after the Core ZIP validator.


### 可信身份与客户端存储规则补充

CloudBase 路由要求接入可信身份认证。默认解析器只接受由已验证服务端中间件写入 request.state.principal 的 Principal，不读取 JSON、查询参数或普通请求头里的用户 ID。未接入认证器时，CloudBase 路由默认返回 AUTH_REQUIRED。测试通过依赖注入提供 principal。

推荐限制普通客户端只读写自己的 CloudBase 文件：

~~~json
{
  "read": "auth != null && (resource.openid == auth.openid || resource.openid == auth.uid)",
  "write": "auth != null && (resource.openid == auth.openid || resource.openid == auth.uid)"
}
~~~

CloudBase 服务端凭证能访问超出客户端安全规则范围的对象，因此规则不能替代本服务的归属校验。API Key 必须只放在服务端环境中，不能发给小程序、写入日志或添加到 GitHub Actions。详见 [CloudBase 云存储安全规则](https://docs.cloudbase.net/storage/security-rules) 和 [CloudBase AccessToken](https://docs.cloudbase.net/http-api/basic/access-token)。

适配器实现原方案使用的 CloudBase 传统模式云存储 HTTP API（/v1/storages/get-objects-download-info、/v1/storages/get-objects-upload-info），通过 CloudBase 返回的签名 COS 地址传输对象。CI 和自动测试使用 Fake/HTTP mock；没有配置真实 CloudBase 环境或凭证。

TXT、封面和本地 EPUB 都会在 finally 中随 job 工作区清理。Phase 3A 不会自动过期删除 CloudBase 输出对象，生产部署前必须配置输出保留/生命周期清理。管理员身份上传的 outputFileID 能否被小程序按当前存储权限直接下载，尚未经过真实环境验证；Phase 3B 需要测试，必要时再增加短时下载 URL。

默认保留 CloudBase 源 TXT 和封面。只有设置 TXT2EPUB_DELETE_INPUTS_AFTER_SUCCESS=true，且 EPUB 上传成功后，服务才会在同一可信 owner 范围内删除它们。删除失败时只记录 jobId、文件角色和异常类型，不记录 fileID/正文；转换仍返回 outputFileID。启用删除前必须在真实环境验证小程序可读取 outputFileID。Phase 3B 仍需配置 CloudBase 输入/输出对象生命周期清理和输出保留时长。
