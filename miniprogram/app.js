const config = require("./config");

App({
  globalData: {
    ownerId: ""
  },

  onLaunch() {
    if (!wx.cloud) {
      console.error("当前基础库不支持云开发，请在微信开发者工具中升级调试基础库版本");
      return;
    }
    wx.cloud.init({
      env: config.envId,
      traceUser: true
    });
  }
});
