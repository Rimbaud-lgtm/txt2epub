const config = require("../../config");
const support = require("../../utils/support");
const shard = require("../../utils/shard");
const epubmerge = require("../../utils/epubmerge.js");

const LIMITS = support.LIMITS;
const COVER_EXTENSIONS = ["jpg", "jpeg", "png"];

Page({
  data: {
    step: 1,
    running: false,
    sessionPassed: false,
    ownerId: "",
    status: "正在校验平台身份…",

    fileName: "",
    fileSizeText: "",
    txtUsage: "",
    txtFileID: "",
    shardCount: 0,
    outputs: [],
    mergedSizeText: "",
    mergedReady: false,

    encoding: "",
    chapterCount: 0,
    totalLines: 0,
    totalWords: 0,
    title: "",
    author: "",
    chapterTitles: [],

    coverName: "",
    coverFileID: "",
    coverUsage: "",

    outputFileID: "",
    outputFileName: "",
    outputFileSizeText: "",
    epubUsage: "",
    savedPath: "",

    limitsText: "",
    errorText: ""
  },

  onLoad() {
    this.setData({
      limitsText:
        "单次限制：TXT ≤ " +
        support.formatBytes(LIMITS.txtBytes) +
        "，封面 ≤ " +
        support.formatBytes(LIMITS.coverBytes) +
        "，书名 ≤ " +
        LIMITS.titleChars +
        " 字，作者 ≤ " +
        LIMITS.authorChars +
        " 字，章节 ≤ " +
        LIMITS.chapters +
        "，EPUB ≤ " +
        support.formatBytes(LIMITS.epubBytes)
    });
    this.startSession();
  },

  onOpenPrivacy() {
    support.track("privacy_open");
    wx.navigateTo({ url: "/pages/privacy/privacy" });
  },

  readError(error) {
    if (error && error.server) return support.describeServer(error.server);
    if (error && error.raw) return support.describeClient(error.raw, "云函数调用失败");
    return support.describeClient(error);
  },

  async startSession() {
    const startedAt = Date.now();
    support.track("session_start");
    this.setData({
      running: true,
      sessionPassed: false,
      ownerId: "",
      status: "正在校验平台身份…",
      errorText: ""
    });
    try {
      const response = await wx.cloud.callFunction({
        name: config.functionName,
        data: { action: "session" }
      });
      const result = response && response.result;
      if (!result || !result.success || !result.ownerId) {
        throw { server: (result && result.error) || null, raw: response };
      }
      getApp().globalData.ownerId = result.ownerId;
      support.track("session_ok", { ms: Date.now() - startedAt });
      this.setData({
        sessionPassed: true,
        ownerId: result.ownerId,
        status: "身份校验通过，可以选取 TXT"
      });
    } catch (error) {
      support.track("session_fail", {
        ms: Date.now() - startedAt,
        code: (error && error.server && error.server.code) || "CLIENT"
      });
      this.setData({
        sessionPassed: false,
        status: "身份校验失败",
        errorText: this.readError(error)
      });
    } finally {
      this.setData({ running: false });
    }
  },

  async onChooseTxt() {
    if (this.data.running || !this.data.sessionPassed) return;
    this.setData({ errorText: "" });
    try {
      const selection = await wx.chooseMessageFile({
        count: 1,
        type: "file",
        extension: ["txt"]
      });
      const file = selection && selection.tempFiles && selection.tempFiles[0];
      if (!file || !file.path) throw new Error("没有选中有效的 TXT 文件");
      const size = Number(file.size) || 0;
      if (size <= 0) throw new Error("选中的 TXT 为空文件");
      if (size > LIMITS.txtBytes) {
        throw new Error("TXT 超过单次上限 " + support.formatBytes(LIMITS.txtBytes));
      }
      this.pendingTxt = { path: file.path, name: file.name || "source.txt", size };
      support.track("txt_chosen", { bytes: size });
      this.setData({
        step: 2,
        fileName: file.name || "source.txt",
        fileSizeText: support.formatBytes(size),
        txtUsage: support.ratioText(size, LIMITS.txtBytes),
        txtFileID: "",
        encoding: "",
        chapterCount: 0,
        totalLines: 0,
        totalWords: 0,
        title: "",
        author: "",
        chapterTitles: [],
        coverName: "",
        coverFileID: "",
        coverUsage: "",
        outputFileID: "",
        outputFileName: "",
        outputFileSizeText: "",
        epubUsage: "",
        savedPath: "",
        status: "已选择 TXT，点“上传并分析”继续"
      });
    } catch (error) {
      if (support.isCancel(error)) {
        this.setData({ status: "已取消选择" });
        return;
      }
      this.setData({ status: "选取失败", errorText: support.describeClient(error, "选取失败") });
    }
  },

  async onUploadAndAnalyze() {
    if (this.data.running || !this.data.sessionPassed) return;
    if (!this.pendingTxt) {
      this.setData({ status: "请先选择 TXT 文件" });
      return;
    }
    const startedAt = Date.now();
    support.track("analyze_start", { bytes: this.pendingTxt.size });
    this.setData({
      running: true,
      status: "上传 TXT 到云存储…",
      errorText: "",
      chapterTitles: [],
      outputs: [],
      shardCount: 0
    });
    try {
      const maxBytes = config.shardMaxBytes;
      const pieces = shard.shouldShard(this.pendingTxt.size, maxBytes)
        ? shard.splitByLines(
            wx.getFileSystemManager().readFileSync(this.pendingTxt.path),
            maxBytes
          )
        : [null];
      const uploaded = [];
      for (let i = 0; i < pieces.length; i++) {
        let filePath = this.pendingTxt.path;
        if (pieces[i]) {
          filePath = wx.env.USER_DATA_PATH + "/shard-" + Date.now() + "-" + i + ".txt";
          wx.getFileSystemManager().writeFileSync(filePath, pieces[i].slice().buffer, "");
        }
        const cloudPath =
          "users/" + this.data.ownerId + "/uploads/" + support.newObjectId() + ".txt";
        const upload = await wx.cloud.uploadFile({ cloudPath, filePath: filePath });
        if (!upload || !upload.fileID) throw new Error("上传没有返回 fileID");
        uploaded.push(upload.fileID);
        if (pieces.length > 1) {
          this.setData({ status: "正在上传分片 " + (i + 1) + "/" + pieces.length + "…" });
        }
      }
      support.track("upload_ok", {
        bytes: this.pendingTxt.size,
        shards: uploaded.length,
        ms: Date.now() - startedAt
      });

      const analyzed = [];
      for (let i = 0; i < uploaded.length; i++) {
        analyzed.push(
          await this.runTask({
            action: "analyze",
            txtFileID: uploaded[i],
            encoding: "auto",
            purify: true
          })
        );
        if (uploaded.length > 1) {
          this.setData({ status: "正在分析分片 " + (i + 1) + "/" + uploaded.length + "…" });
        }
      }
      const first = analyzed[0] || {};
      let chapterCount = 0;
      let totalLines = 0;
      let totalWords = 0;
      for (let i = 0; i < analyzed.length; i++) {
        const stat = analyzed[i].statistics || {};
        chapterCount += analyzed[i].chapterCount || 0;
        totalLines += stat.totalLines || 0;
        totalWords += stat.totalWords || 0;
      }
      const titles = Array.isArray(first.chapterTitles)
        ? first.chapterTitles.slice(0, config.previewLimit)
        : [];
      this.shards = uploaded;
      support.track("analyze_ok", {
        ms: Date.now() - startedAt,
        chapters: chapterCount,
        encoding: first.encoding || "",
        shards: uploaded.length
      });
      this.setData({
        encoding: first.encoding || "",
        chapterCount: chapterCount,
        totalLines: totalLines,
        totalWords: totalWords,
        title: first.title || "",
        author: first.author || "",
        chapterTitles: titles,
        txtFileID: uploaded[0],
        shardCount: uploaded.length,
        status:
          uploaded.length > 1
            ? "分析完成（已按换行切为 " + uploaded.length + " 片），可修改书名 / 作者后开始转换"
            : "分析完成，可修改书名 / 作者后开始转换"
      });
    } catch (error) {
      support.track("analyze_fail", {
        ms: Date.now() - startedAt,
        code: (error && error.server && error.server.code) || "CLIENT"
      });
      this.setData({ status: "分析失败", errorText: this.readError(error) });
    } finally {
      this.setData({ running: false });
    }
  },

  // 小文件继续走原来的同步云函数，行为与改动前完全一致。
  async callSyncTask(payload) {
    const response = await wx.cloud.callFunction({
      name: config.functionName,
      data: payload
    });
    const result = response && response.result;
    if (!result || !result.success) {
      throw { server: (result && result.error) || null, raw: response };
    }
    return result;
  },

  // 大文件走异步函数：调用立即返回，再轮询 task_status 取结果。
  async callAsyncTask(payload) {
    const taskId = support.newObjectId();
    const submittedAt = Date.now();
    await wx.cloud.callFunction({
      name: config.asyncFunctionName,
      data: Object.assign({}, payload, { taskId: taskId })
    });
    support.track("async_submitted", { action: payload.action });
    this.setData({ status: "大文件处理中，请稍候…" });

    const deadline = Date.now() + config.asyncPollTimeoutMs;
    let delay = config.asyncPollIntervalMs;
    for (;;) {
      const response = await wx.cloud.callFunction({
        name: config.functionName,
        data: { action: "task_status", taskId: taskId }
      });
      const envelope = response && response.result;
      if (!envelope || !envelope.success) {
        throw { server: (envelope && envelope.error) || null, raw: response };
      }
      const task = envelope.task || {};
      if (task.status === "success") {
        support.track("async_ok", { ms: Date.now() - submittedAt });
        return task.result;
      }
      if (task.status === "failed") {
        throw { server: task.error || null, raw: response };
      }
      if (Date.now() >= deadline) {
        throw {
          server: { code: "INTERNAL_ERROR", message: "文件较大，处理仍在继续，请稍后重试" },
          raw: response
        };
      }
      this.setData({
        status: "大文件处理中…已等待 " + Math.round((Date.now() - submittedAt) / 1000) + " 秒"
      });
      await new Promise(function (resolve) {
        setTimeout(resolve, delay);
      });
      delay = Math.min(delay * 2, config.asyncPollMaxIntervalMs);
    }
  },

  useAsyncPath() {
    const size = (this.pendingTxt && this.pendingTxt.size) || 0;
    return Boolean(config.asyncFunctionName) && size > config.asyncThresholdBytes;
  },

  // 冷启动会让某一次云函数调用撞满 3 秒上限（免费档拿不掉：预置并发要付费、
  // 定时保活要建触发器）。失败的那一次重试一遍即可——重试时容器已经热了，
  // 实测 1.0-1.6 秒必然通过。重试会让 convert 多出一个 epub（每次 jobId 不同，
  // 不幂等），但比整批中断可接受。
  async runTask(payload) {
    let lastError = null;
    for (let attempt = 0; attempt <= config.taskRetryCount; attempt++) {
      try {
        if (this.useAsyncPath()) return await this.callAsyncTask(payload);
        return await this.callSyncTask(payload);
      } catch (error) {
        lastError = error;
        if (attempt >= config.taskRetryCount || !this.isTimeoutError(error)) throw error;
        support.track("task_retry", { action: payload.action, attempt: attempt + 1 });
        await new Promise(function (resolve) {
          setTimeout(resolve, config.taskRetryDelayMs);
        });
      }
    }
    throw lastError;
  },

  // 只对「撞超时」这一种失败重试；业务错误（编码失败、章节解析失败等）重试没有意义。
  isTimeoutError(error) {
    if (!error) return false;
    const code = String(error.errCode || "");
    const msg = String(error.errMsg || error.message || "");
    const serverCode = String((error.server && error.server.code) || "");
    if (code === "-504003") return true;
    if (serverCode === "FUNCTIONS_TIME_LIMIT_EXCEEDED") return true;
    if (msg.indexOf("TIME_LIMIT") >= 0) return true;
    if (msg.indexOf("-504003") >= 0) return true;
    if (msg.indexOf("timeout") >= 0 || msg.indexOf("\u8d85\u65f6") >= 0) return true;
    return false;
  },

  onTitleInput(event) {
    this.setData({ title: event.detail.value });
  },

  onAuthorInput(event) {
    this.setData({ author: event.detail.value });
  },

  async onChooseCover() {
    if (this.data.running || !this.data.sessionPassed) return;
    this.setData({ errorText: "" });
    try {
      const selection = await wx.chooseMedia({
        count: 1,
        mediaType: ["image"],
        sourceType: ["album", "camera"]
      });
      const media = selection && selection.tempFiles && selection.tempFiles[0];
      if (!media || !media.tempFilePath) throw new Error("没有选中有效图片");
      const size = Number(media.size) || 0;
      if (size <= 0) throw new Error("选中的图片为空");
      if (size > LIMITS.coverBytes) {
        throw new Error("封面超过单次上限 " + support.formatBytes(LIMITS.coverBytes));
      }
      const suffix = support.suffixOf(media.tempFilePath);
      if (COVER_EXTENSIONS.indexOf(suffix) < 0) {
        throw new Error("封面仅支持 jpg / jpeg / png");
      }
      this.setData({ status: "上传封面…" });
      const cloudPath =
        "users/" + this.data.ownerId + "/uploads/" + support.newObjectId() + "." + suffix;
      const upload = await wx.cloud.uploadFile({
        cloudPath,
        filePath: media.tempFilePath
      });
      if (!upload || !upload.fileID) throw new Error("封面上传没有返回 fileID");
      support.track("cover_ok", { bytes: size, suffix });
      this.setData({
        coverFileID: upload.fileID,
        coverName: suffix.toUpperCase() + " · " + support.formatBytes(size),
        coverUsage: support.ratioText(size, LIMITS.coverBytes),
        status: "封面已就绪"
      });
    } catch (error) {
      if (support.isCancel(error)) {
        this.setData({ status: "已取消选择封面" });
        return;
      }
      this.setData({ status: "封面选择失败", errorText: support.describeClient(error, "封面失败") });
    }
  },

  onClearCover() {
    support.track("cover_cleared");
    this.setData({ coverFileID: "", coverName: "", coverUsage: "", errorText: "" });
  },

  async onConvert() {
    if (this.data.running || !this.data.txtFileID) return;
    const title = String(this.data.title || "").trim();
    const author = String(this.data.author || "").trim();
    if (support.charCount(title) > LIMITS.titleChars) {
      this.setData({ errorText: "书名超过 " + LIMITS.titleChars + " 字，请缩短后再转换" });
      return;
    }
    if (support.charCount(author) > LIMITS.authorChars) {
      this.setData({ errorText: "作者超过 " + LIMITS.authorChars + " 字，请缩短后再转换" });
      return;
    }
    const startedAt = Date.now();
    support.track("convert_start", { hasCover: Boolean(this.data.coverFileID) });
    this.setData({
      running: true,
      status: "正在转换…",
      errorText: "",
      outputFileID: "",
      outputFileName: "",
      outputFileSizeText: "",
      epubUsage: "",
      savedPath: "",
      outputs: [],
      mergedReady: false
    });
    try {
      const targets =
        this.shards && this.shards.length ? this.shards : [this.data.txtFileID];
      const outputs = [];
      let lastResult = null;
      for (let i = 0; i < targets.length; i++) {
        const payload = {
          action: "convert",
          txtFileID: targets[i],
          encoding: "auto",
          purify: true
        };
        if (title) {
          payload.title =
            targets.length > 1 ? shard.shardLabel(title, i, targets.length) : title;
        }
        if (author) payload.author = author;
        if (this.data.coverFileID) payload.coverFileID = this.data.coverFileID;

        lastResult = await this.runTask(payload);
        outputs.push({
          fileID: lastResult.outputFileID || "",
          fileName: lastResult.outputFileName || "output.epub",
          sizeText: support.formatBytes(lastResult.outputFileSize)
        });
        if (targets.length > 1) {
          this.setData({ status: "正在转换 " + (i + 1) + "/" + targets.length + "…" });
        }
      }
      support.track("convert_ok", {
        ms: Date.now() - startedAt,
        bytes: lastResult.outputFileSize || 0,
        chapters: lastResult.chapterCount || 0,
        shards: outputs.length
      });
      if (outputs.length === 1) {
        this.setData({
          step: 3,
          outputs: outputs,
          outputFileID: outputs[0].fileID,
          outputFileName: outputs[0].fileName,
          outputFileSizeText: outputs[0].sizeText,
          epubUsage: support.ratioText(lastResult.outputFileSize, LIMITS.epubBytes),
          status: "转换完成，可以保存或分享 EPUB"
        });
      } else {
        this.setData({
          step: 3,
          outputs: outputs,
          outputFileID: outputs[0].fileID,
          outputFileName: outputs[0].fileName,
          outputFileSizeText: outputs.length + " 个 EPUB",
          epubUsage: "",
          status: "转换完成，共 " + outputs.length + " 个 EPUB，可逐个保存 / 分享"
        });
      }
    } catch (error) {
      support.track("convert_fail", {
        ms: Date.now() - startedAt,
        code: (error && error.server && error.server.code) || "CLIENT"
      });
      this.setData({ status: "转换失败", errorText: this.readError(error) });
    } finally {
      this.setData({ running: false });
    }
  },

  async onSaveOrShare() {
    if (this.data.running || !this.data.outputFileID) return;
    const startedAt = Date.now();
    support.track("download_start");
    this.setData({
      running: true,
      status: "正在取回 EPUB…",
      errorText: "",
      savedPath: ""
    });
    try {
      const list =
        this.data.outputs && this.data.outputs.length
          ? this.data.outputs
          : [{ fileID: this.data.outputFileID, fileName: this.data.outputFileName }];
      let savedPath = "";
      for (let i = 0; i < list.length; i++) {
        const item = list[i];
        if (list.length > 1) {
          this.setData({ status: "正在取回 EPUB " + (i + 1) + "/" + list.length + "…" });
        }
        const download = await wx.cloud.downloadFile({ fileID: item.fileID });
        const tempFilePath = download && download.tempFilePath;
        if (!tempFilePath) throw new Error("下载没有返回本地路径");
        const fileName = item.fileName || "output.epub";
        if (typeof wx.shareFileMessage === "function") {
          await wx.shareFileMessage({ filePath: tempFilePath, fileName });
          support.track("share_ok", { ms: Date.now() - startedAt, index: i });
          this.setData({
            status:
              list.length > 1
                ? "已调起分享 " + (i + 1) + "/" + list.length + "，请选择好友或“文件传输助手”"
                : "已调起分享，请选择好友或“文件传输助手”"
          });
        } else if (typeof wx.saveFileToDisk === "function") {
          await wx.saveFileToDisk({ filePath: tempFilePath });
          support.track("save_disk_ok", { ms: Date.now() - startedAt, index: i });
          this.setData({
            status:
              list.length > 1
                ? "已调起“保存到电脑” " + (i + 1) + "/" + list.length
                : "已调起“保存到电脑”"
          });
        } else {
          savedPath = wx
            .getFileSystemManager()
            .saveFileSync(tempFilePath, wx.env.USER_DATA_PATH + "/" + fileName);
          support.track("save_local_ok", { ms: Date.now() - startedAt, index: i });
        }
      }
      if (savedPath) {
        this.setData({ savedPath: savedPath, status: "已保存到小程序文件目录" });
      }
    } catch (error) {
      support.track("download_fail", {
        ms: Date.now() - startedAt,
        code: support.isCancel(error) ? "CANCEL" : "CLIENT"
      });
      if (support.isCancel(error)) {
        this.setData({ status: "已取消" });
        return;
      }
      this.setData({ status: "保存 / 分享失败", errorText: support.describeClient(error, "导出失败") });
    } finally {
      this.setData({ running: false });
    }
  },

  async onMerge() {
    if (this.data.running) return;
    const list = this.data.outputs || [];
    if (list.length < 2) return;
    const startedAt = Date.now();
    support.track("merge_start", { shards: list.length });
    this.setData({ running: true, status: "正在取回分片…", errorText: "", savedPath: "", mergedSizeText: "" });
    try {
      const paths = [];
      for (let i = 0; i < list.length; i++) {
        this.setData({ status: "正在取回分片 " + (i + 1) + "/" + list.length + "…" });
        const download = await wx.cloud.downloadFile({ fileID: list[i].fileID });
        const tempFilePath = download && download.tempFilePath;
        if (!tempFilePath) throw new Error("下载没有返回本地路径");
        paths.push(tempFilePath);
      }
      const title = epubmerge.stripShardLabel(String(this.data.title || "").trim());
      const author = String(this.data.author || "").trim();
      this.setData({ status: "正在合并 " + paths.length + " 个 EPUB…" });
      const merged = epubmerge.mergeEpubFiles(paths, {
        title: title || undefined,
        author: author
      });
      support.track("merge_ok", { ms: Date.now() - startedAt, bytes: merged.bytes });
      this.setData({
        mergedSizeText: support.formatBytes(merged.bytes),
        status: "合并完成，正在导出…"
      });
      const fileName = (title || "merged") + ".epub";
      // wx.shareFileMessage 必须由用户点击手势直接触发；异步合并结束后手势已失效，
      // 所以这里只把合并结果落地，真正的导出交给 onExportMerged 里那一次点击。
      let localPath = merged.filePath;
      try {
        localPath = wx
          .getFileSystemManager()
          .saveFileSync(merged.filePath, wx.env.USER_DATA_PATH + "/" + fileName);
      } catch (saveError) {
        localPath = merged.filePath;
      }
      this.mergedExport = { filePath: localPath, fileName: fileName };
      support.track("merge_ready", { ms: Date.now() - startedAt, merged: 1 });
      this.setData({
        mergedSizeText: support.formatBytes(merged.bytes),
        mergedReady: true,
        status: "合并完成，点「保存 / 分享合并后的 EPUB」导出"
      });
    } catch (error) {
      support.track("merge_fail", {
        ms: Date.now() - startedAt,
        code: support.isCancel(error) ? "CANCEL" : "CLIENT"
      });
      if (support.isCancel(error)) {
        this.setData({ status: "已取消" });
        return;
      }
      this.setData({ status: "合并失败", errorText: support.describeClient(error, "合并失败") });
    } finally {
      this.setData({ running: false });
    }
  },

  // 导出必须由用户点击直接触发：wx.shareFileMessage 要求调用发生在 tap 手势里，
  // 因此这里不做任何 await，第一句就调接口。
  onExportMerged() {
    const item = this.mergedExport;
    if (!item) {
      this.setData({ status: "请先合并分片" });
      return;
    }
    if (typeof wx.shareFileMessage === "function") {
      wx.shareFileMessage({
        filePath: item.filePath,
        fileName: item.fileName,
        success: () => {
          support.track("share_ok", { merged: 1 });
          this.setData({ status: "已调起分享，请选择好友或文件传输助手" });
        },
        fail: (error) => {
          support.track("share_fail", { merged: 1 });
          this.setData({
            status: "分享失败",
            errorText: support.describeClient(error, "分享失败")
          });
        }
      });
    } else if (typeof wx.saveFileToDisk === "function") {
      wx.saveFileToDisk({ filePath: item.filePath });
      this.setData({ status: "已调起保存到电脑" });
    } else {
      this.setData({ savedPath: item.filePath, status: "已保存到小程序文件目录" });
    }
  },

  onReset() {
    support.track("reset");
    this.pendingTxt = null;
    this.shards = null;
    this.mergedExport = null;
    this.setData({
      step: 1,
      shardCount: 0,
      outputs: [],
      mergedSizeText: "",
      mergedReady: false,
      status: "可以选取 TXT",
      errorText: "",
      fileName: "",
      fileSizeText: "",
      txtUsage: "",
      txtFileID: "",
      encoding: "",
      chapterCount: 0,
      totalLines: 0,
      totalWords: 0,
      title: "",
      author: "",
      chapterTitles: [],
      coverName: "",
      coverFileID: "",
      coverUsage: "",
      outputFileID: "",
      outputFileName: "",
      outputFileSizeText: "",
      epubUsage: "",
      savedPath: ""
    });
  }
});
