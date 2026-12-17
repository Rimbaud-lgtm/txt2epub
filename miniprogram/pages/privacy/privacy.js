const support = require("../../utils/support");

Page({
  data: {
    limitsText: ""
  },

  onLoad() {
    support.track("privacy_view");
    this.setData({
      limitsText:
        "TXT ≤ " +
        support.formatBytes(support.LIMITS.txtBytes) +
        "，封面 ≤ " +
        support.formatBytes(support.LIMITS.coverBytes) +
        "，书名 ≤ " +
        support.LIMITS.titleChars +
        " 字，作者 ≤ " +
        support.LIMITS.authorChars +
        " 字，章节 ≤ " +
        support.LIMITS.chapters +
        "，EPUB ≤ " +
        support.formatBytes(support.LIMITS.epubBytes)
    });
  },

  onBack() {
    wx.navigateBack();
  }
});
