// 共享常量、错误映射与轻量埋点。
// 埋点只记录事件名与状态码 / 大小 / 耗时，不记录小说正文、ownerId、fileID 或任何凭证。

const MIB = 1024 * 1024;

// 与 server/app/config.py 的默认值保持一致
const LIMITS = {
  txtBytes: 30 * MIB,
  coverBytes: 10 * MIB,
  coverPixels: 40000000,
  chapters: 20000,
  epubBytes: 100 * MIB,
  titleChars: 120,
  authorChars: 80,
  previewChapters: 100
};

// 服务端 ErrorCode → 给用户看的中文提示
const SERVER_ERROR_TEXT = {
  INVALID_REQUEST: "请求参数不合法，请重试",
  FILE_NOT_FOUND: "云存储里的文件找不到了，请重新选择 TXT",
  FILE_TOO_LARGE: "文件超过单次限制（TXT ≤30 MiB，封面 ≤10 MiB）",
  TXT_EMPTY: "TXT 内容为空或已损坏",
  TXT_DECODE_FAILED: "无法识别 TXT 编码，请换成 UTF-8 或 GBK 编码的文本",
  CHAPTER_PARSE_FAILED: "章节解析失败，请确认是纯文本小说",
  COVER_INVALID: "封面不可用，请换 jpg / jpeg / png，且不超过 4000 万像素",
  EPUB_BUILD_FAILED: "EPUB 生成失败，请稍后重试",
  CLOUD_DOWNLOAD_FAILED: "读取云存储文件失败，请稍后重试",
  CLOUD_UPLOAD_FAILED: "EPUB 上传云存储失败，请稍后重试",
  INTERNAL_ERROR: "服务器处理失败，请稍后重试",
  STORAGE_NOT_FOUND: "云存储文件不存在，请重新上传 TXT",
  AUTH_REQUIRED: "身份校验未通过，请重新进入小程序",
  STORAGE_NOT_CONFIGURED: "云存储服务尚未配置，请联系维护者"
};

const CLIENT_ERROR_TEXT = {
  CHOOSE_CANCEL: "已取消选择",
  UPLOAD_CANCEL: "已取消上传",
  SHARE_UNSUPPORTED: "当前环境不支持分享文件，请稍后重试"
};

function messageOf(error) {
  return String((error && (error.errMsg || error.message)) || "");
}

function codeOf(error) {
  if (!error) return "";
  return String(
    error.errCode || error.code || (error.error && error.error.code) || ""
  );
}

function isCancel(error) {
  return messageOf(error).indexOf("cancel") >= 0;
}

// 服务端返回 {success:false, error:{code, message}} 时使用
function describeServer(envelope) {
  const code = (envelope && envelope.code) || "INTERNAL_ERROR";
  const text =
    SERVER_ERROR_TEXT[code] || (envelope && envelope.message) || "请求失败";
  return text + "（" + code + "）";
}

// wx API 抛出的错误时使用
function describeClient(error, fallback) {
  if (isCancel(error)) return CLIENT_ERROR_TEXT.CHOOSE_CANCEL;
  const code = codeOf(error);
  const text =
    SERVER_ERROR_TEXT[code] || CLIENT_ERROR_TEXT[code] || messageOf(error) || "未知错误";
  return (fallback ? fallback + "：" : "") + text + (code ? "（" + code + "）" : "");
}

function formatBytes(value) {
  const n = Number(value) || 0;
  if (n < 1024) return n + " B";
  if (n < MIB) return (n / 1024).toFixed(1) + " KB";
  return (n / MIB).toFixed(2) + " MB";
}

function ratioText(value, limit) {
  const n = Number(value) || 0;
  const percent = limit > 0 ? Math.round((n / limit) * 100) : 0;
  return formatBytes(n) + " / " + formatBytes(limit) + "（" + percent + "%）";
}

function charCount(value) {
  return Array.from(String(value || "")).length;
}

function newObjectId() {
  return Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 12);
}

function suffixOf(name) {
  const text = String(name || "");
  const dot = text.lastIndexOf(".");
  return dot >= 0 ? text.slice(dot + 1).toLowerCase() : "";
}

let realtime = null;
try {
  if (typeof wx !== "undefined" && typeof wx.getRealtimeLogManager === "function") {
    realtime = wx.getRealtimeLogManager();
  }
} catch (error) {
  realtime = null;
}

// 关键节点埋点；detail 只允许放状态码、大小、耗时等非敏感字段
function track(event, detail) {
  const payload = detail || {};
  try {
    if (realtime) realtime.info(event, payload);
  } catch (error) {
    /* 埋点失败不影响主流程 */
  }
  try {
    console.log("[txt2epub] " + event, payload);
  } catch (error) {
    /* 忽略 */
  }
}

module.exports = {
  LIMITS,
  SERVER_ERROR_TEXT,
  CLIENT_ERROR_TEXT,
  describeServer,
  describeClient,
  isCancel,
  formatBytes,
  ratioText,
  charCount,
  newObjectId,
  suffixOf,
  track
};
