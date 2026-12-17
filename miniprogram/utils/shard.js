// 大文件分片：按换行边界切分，不切断行，也不依赖文本编码。
//
// 只寻找 0x0A（\n）作为切点。UTF-8 / GBK / Big5 / UTF-16LE 的多字节序列里
// 都不会出现 0x0A，所以对任何编码都是安全的切点——不需要先解码就能切。
// 每一片都以整行为单位，交给云函数后由云函数自己做编码探测与章节识别。

var NEWLINE = 0x0A;

// 从 end 往前找最近的一个换行，返回该换行之后的位置（下一行的起点）。
// 找不到就返回 -1，调用方退回硬切，保证不会死循环。
function findLineBoundary(bytes, start, end) {
  for (var i = end; i > start; i--) {
    if (bytes[i - 1] === NEWLINE) return i;
  }
  return -1;
}

// 把 buffer 切成若干片，每片不超过 maxBytes（单行超长时允许硬切）。
function splitByLines(buffer, maxBytes) {
  var bytes = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer);
  var total = bytes.length;
  var limit = Math.max(1, Math.floor(maxBytes));
  var shards = [];
  var start = 0;
  while (start < total) {
    var end = Math.min(start + limit, total);
    if (end < total) {
      var cut = findLineBoundary(bytes, start, end);
      if (cut > start) end = cut;
    }
    shards.push(bytes.subarray(start, end));
    start = end;
  }
  return shards;
}

// 超过单片上限才需要分片。
function shouldShard(size, maxBytes) {
  return Number(size) > Number(maxBytes);
}

// 分片后的显示名：书名（1/6）
function shardLabel(name, index, total) {
  if (total <= 1) return name;
  return name + "（" + (index + 1) + "/" + total + "）";
}

module.exports = {
  splitByLines: splitByLines,
  shouldShard: shouldShard,
  shardLabel: shardLabel
};
