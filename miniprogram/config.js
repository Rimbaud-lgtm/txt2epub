// EnvId 使用占位符；本地联调时再临时替换为真实值，切勿提交真实值。
module.exports = {
  envId: "REPLACE_WITH_YOUR_CLOUDBASE_ENV_ID",
  functionName: "txt2epub",
  // 异步路径已停用（代码保留，随时可启用）。
  // 原因（已在控制台核实）：CloudBase 免费体验版新建函数时没有「异步执行」入口，
  // 且已部署函数的「执行超时」被锁死为 3 秒（该项带「个人版」标记，输入框 disabled 不可编辑）。
  // 因此 asyncFunctionName 仅作占位，阈值设为永不触发，全部请求都走同步路径。
  asyncFunctionName: "txt2epub-async",
  asyncThresholdBytes: Number.MAX_SAFE_INTEGER,
  asyncPollIntervalMs: 1000,
  asyncPollMaxIntervalMs: 5000,
  asyncPollTimeoutMs: 180000,
  // 大文件分片：免费档云函数约 0.1 vCPU（实测比本机慢约 20 倍），单次调用能吃下的量很小。
  // 超过就按换行边界切片，逐片调用同一个 convert，每片产出一个独立 epub。
  // 不做合并——合并要重新打包全书，折算约 9.5 秒，在 3 秒上限下必然超时。
  //
  // 768KB 是实测调出来的：真机跑 8.75MB 时，1.5MB/片在热态是 2031-2592ms，
  // 余量只剩 13.6%；而转换阶段第一次调用遇到冷启动，直接撞满 3000ms 失败（433）。
  // 降到 768KB 后热态约 1.3 秒、冷启动约 1.7-2.0 秒，冷启动也留得住余量。
  shardMaxBytes: 768 * 1024,
  // 冷启动会让某一次云函数调用撞满 3 秒上限。失败后自动重试一次——重试时容器已热，
  // 实测 1.0-1.6 秒必过。重试会让 convert 多出一个 epub（convert 不幂等），可接受。
  taskRetryCount: 1,
  taskRetryDelayMs: 1200,
  previewLimit: 100
};
