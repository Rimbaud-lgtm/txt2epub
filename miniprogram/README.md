# TXT2EPUB 微信小程序（Phase 4）

Phase 4 的正式流程页：选取 TXT → 上传云存储 → analyze 预览 → 编辑元数据 → convert → 下载/分享 EPUB。

## 流程

1. 打开页面先调用 `action=session` 取回平台身份（ownerId）；页面不显示完整 OPENID。
2. 选取一个 TXT（`wx.chooseMessageFile`，仅 .txt），上传到 `users/{ownerId}/uploads/{uuid}.txt`。
3. 只调用 `action=analyze`，展示书名、作者、编码、章节数、统计和最多 100 个章节标题。
4. 书名、作者可在页面内修改；可选一张封面（jpg/jpeg/png，≤10MB，≤40,000,000 像素）。
5. 点“开始转换”调用 `action=convert`，拿回 `outputFileID`、文件名和大小。
6. 点“保存 / 分享 EPUB”，用 `wx.cloud.downloadFile` 取回文件，再通过 `wx.shareFileMessage` 发给微信好友或自己，用阅读器打开。

小说正文只经过云存储，不通过 `callFunction` 传输；错误面板只显示原始 errCode/errMsg 供排查。

## 使用前

1. 把 `config.js` 里的 `envId` 改成目标 CloudBase 环境 ID（改完不要提交）。
2. 在微信开发者工具导入本目录，并把 `project.config.json` 里的 `touristappid` 换成已关联该环境的小程序 AppID。
3. 云函数须使用成功 GitHub Actions run 的 ZIP artifact 部署；CI 失败时不要部署。
4. 不要改动“仅创建者可读写”的 Storage 规则，也不要确认任何付费/升级提示。

## 服务端限制（与 server/app/config.py 一致）

| 项 | 限制 |
|---|---|
| TXT | ≤ 30 MiB |
| 封面 | ≤ 10 MiB，≤ 40,000,000 像素，仅 jpg/jpeg/png |
| 章节数 | ≤ 20,000 |
| EPUB | ≤ 100 MiB |
| 书名 / 作者 | ≤ 120 字 / ≤ 80 字 |
| 章节标题预览 | ≤ 100 条 |

本目录不包含真实 EnvId、AppID、AppSecret 或 Storage 凭证。


## 目录结构

```
miniprogram/
  app.js                  云开发初始化
  app.json                页面注册与窗口配置
  config.js               envId / functionName / previewLimit（envId 为占位符）
  sitemap.json            索引规则
  project.config.json     项目配置（appid 为占位符）
  utils/support.js        限额常量、错误码→中文映射、轻量埋点
  pages/index/            主流程页
  pages/privacy/          隐私说明页
```

## 前端行为说明（Phase 5）

- **限额前置校验**：选文件时即比对单次上限（TXT 30 MiB、封面 10 MiB、封面仅 jpg/jpeg/png），超限不发请求。
- **错误提示映射**：云函数返回的 `error.code` 映射为中文提示，并保留错误码便于排查；用户取消选择不显示为错误。
- **用量展示**：选中文件、封面、生成的 EPUB 均显示「已用 / 上限（百分比）」，便于判断余量。
- **埋点**：仅在关键节点记录事件名、状态码、文件大小与耗时，经 `wx.getRealtimeLogManager` 上报；不记录小说正文、openid、fileID 或任何密钥。
- **隐私说明**：主页右上角入口，页面内说明数据种类、存放位置、日志范围、保留策略与单次限制。
- **不自动删除**：转换成功后上传的 TXT 与封面不会被删除，当前也没有过期清理策略。
