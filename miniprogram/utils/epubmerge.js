/**
 * 把多个 EPUB 合并成一个 EPUB（纯客户端，零网络）。
 *
 * 输入：若干本由同一套生成器产出的 EPUB（分片转换的产物），按顺序给出。
 * 输出：一本合并后的 EPUB 字节。
 *
 * 合并规则：
 *  1. 章节按分片顺序首尾相接，重新连续编号。
 *  2. 第 2 片及以后的「第一章节」是分片边界处被截断的半章（生成器把它标成「简介」），
 *     把它接回上一章末尾并去掉这一条目录项——章节数因此精确还原成整本的数目。
 *  3. 只保留第 1 片的封面、样式、元数据；OPF / NCX / nav 目录按合并结果重建。
 *
 * 不重新解析 TXT，也不重新做章节检测，只在 ZIP 层面搬运 + 拼接。
 */

var fflate = require("./vendor/fflate.js");

var MIME_TYPE = "application/epub+zip";
var CONTAINER_XML =
  '<?xml version="1.0" encoding="UTF-8"?>\n' +
  '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n' +
  "    <rootfiles>\n" +
  '        <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>\n' +
  "    </rootfiles>\n" +
  "</container>\n";

function strToU8(s) {
  return fflate.strToU8(s);
}

function u8ToStr(u8) {
  return fflate.strFromU8(u8);
}

function xmlEscape(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function xmlUnescape(s) {
  return String(s == null ? "" : s)
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&amp;/g, "&");
}

function uuid4() {
  var hex = "0123456789abcdef";
  var out = "";
  for (var i = 0; i < 32; i++) {
    out += hex[Math.floor(Math.random() * 16)];
  }
  return (
    out.slice(0, 8) + "-" + out.slice(8, 12) + "-4" + out.slice(13, 16) + "-" +
    "a" + out.slice(17, 20) + "-" + out.slice(20)
  );
}

/** 解析一行标签里的属性（不依赖属性顺序）。 */
function attrsOf(tag) {
  var out = {};
  var re = /([A-Za-z_:][-A-Za-z0-9_:.]*)\s*=\s*"([^"]*)"/g;
  var m;
  while ((m = re.exec(tag)) !== null) {
    out[m[1]] = xmlUnescape(m[2]);
  }
  return out;
}

function firstText(xml, tag) {
  var m = new RegExp("<" + tag + "[^>]*>([\\s\\S]*?)</" + tag + ">").exec(xml);
  return m ? xmlUnescape(m[1]) : "";
}

/** 找到 OPF 的路径：优先 container.xml，其次任意 .opf。 */
function findOpfPath(zip) {
  var names = Object.keys(zip);
  var container = null;
  for (var i = 0; i < names.length; i++) {
    if (names[i] === "META-INF/container.xml") {
      container = names[i];
      break;
    }
  }
  if (container) {
    var xml = u8ToStr(zip[container]);
    var m = /full-path\s*=\s*"([^"]+)"/.exec(xml);
    if (m && zip[m[1]]) {
      return m[1];
    }
  }
  for (var j = 0; j < names.length; j++) {
    if (/\.opf$/i.test(names[j])) {
      return names[j];
    }
  }
  return null;
}

function dirOf(path) {
  var i = path.lastIndexOf("/");
  return i < 0 ? "" : path.slice(0, i + 1);
}

/** 从一本 EPUB 的条目表里抽出合并需要的东西。 */
function readPart(zip) {
  var opfPath = findOpfPath(zip);
  if (!opfPath) {
    throw new Error("EPUB_OPF_MISSING");
  }
  var opf = u8ToStr(zip[opfPath]);
  var base = dirOf(opfPath);

  var manifest = {};
  var itemRe = /<item\s[^>]*\/?>/g;
  var m;
  while ((m = itemRe.exec(opf)) !== null) {
    var a = attrsOf(m[0]);
    if (a.id) {
      manifest[a.id] = { href: a.href, mediaType: a["media-type"], properties: a.properties };
    }
  }

  var spine = [];
  var spineRe = /<itemref\s[^>]*\/?>/g;
  while ((m = spineRe.exec(opf)) !== null) {
    var sa = attrsOf(m[0]);
    if (sa.idref) {
      spine.push(sa.idref);
    }
  }

  // 目录顺序：NCX 的 navPoint 就是阅读顺序（生成器写的是扁平 navMap）
  var ncxId = null;
  var tocId = null;
  var cssId = null;
  var coverId = null;
  Object.keys(manifest).forEach(function (id) {
    var it = manifest[id];
    if (it.mediaType === "application/x-dtbncx+xml") {
      ncxId = id;
    } else if (it.properties && it.properties.indexOf("nav") >= 0) {
      tocId = id;
    } else if (it.mediaType === "text/css") {
      cssId = id;
    } else if (it.mediaType === "application/xhtml+xml" && /cover/i.test(it.href)) {
      coverId = id;
    }
  });

  var navPoints = [];
  if (ncxId && manifest[ncxId]) {
    var ncxPath = base + manifest[ncxId].href;
    if (zip[ncxPath]) {
      var ncx = u8ToStr(zip[ncxPath]);
      var npRe =
        /<navLabel>\s*<text>([\s\S]*?)<\/text>\s*<\/navLabel>\s*<content\s+src="([^"]*)"/g;
      while ((m = npRe.exec(ncx)) !== null) {
        navPoints.push({ title: xmlUnescape(m[1]), src: m[2] });
      }
    }
  }

  // 兜底：没有 NCX 时按 spine 顺序走
  if (!navPoints.length) {
    spine.forEach(function (id) {
      var it = manifest[id];
      if (it && it.mediaType === "application/xhtml+xml" && !/cover/i.test(it.href)) {
        navPoints.push({ title: "", src: it.href });
      }
    });
  }

  var chapters = [];
  for (var i = 0; i < navPoints.length; i++) {
    var np = navPoints[i];
    var p = base + np.src;
    if (!zip[p]) {
      continue;
    }
    var html = u8ToStr(zip[p]);
    chapters.push({
      title: np.title || firstText(html, "title"),
      html: html,
      file: np.src,
    });
  }

  var meta = {
    title: firstText(opf, "dc:title"),
    author: firstText(opf, "dc:creator"),
    language: firstText(opf, "dc:language") || "zh-CN",
    description: firstText(opf, "dc:description"),
    identifier: firstText(opf, "dc:identifier"),
  };

  return {
    opfPath: opfPath,
    base: base,
    manifest: manifest,
    spine: spine,
    chapters: chapters,
    meta: meta,
    css: cssId && manifest[cssId] ? zip[base + manifest[cssId].href] : null,
    cssHref: cssId && manifest[cssId] ? manifest[cssId].href : null,
    coverHtml: coverId && manifest[coverId] ? zip[base + manifest[coverId].href] : null,
    coverHref: coverId && manifest[coverId] ? manifest[coverId].href : null,
  };
}

function bodyInner(html) {
  var i = html.indexOf("<body>");
  var j = html.lastIndexOf("</body>");
  if (i < 0 || j < 0) {
    return "";
  }
  return html.slice(i + "<body>".length, j);
}

function stripHeading(inner) {
  return inner.replace(/<h1[\s\S]*?<\/h1>/, "");
}

/** 取出章节正文容器里的内容：去掉 <h1>，也去掉那一层包装 div，只留正文本身。 */
function innerOf(html) {
  var b = stripHeading(bodyInner(html));
  var i = b.indexOf("<div");
  var j = b.lastIndexOf("</div>");
  if (i >= 0 && j > i) {
    var gt = b.indexOf(">", i);
    if (gt >= 0 && gt < j) {
      return b.slice(gt + 1, j);
    }
  }
  return b;
}

/** 去掉分片标题后缀，例如「鸣龙（1/6）」→「鸣龙」。 */
function stripShardLabel(title) {
  return String(title || "").replace(/[（(]\s*\d+\s*\/\s*\d+\s*[)）]\s*$/, "");
}

function buildChapterHtml(title, inner) {
  return (
    '<?xml version="1.0" encoding="utf-8"?>\n' +
    "<!DOCTYPE html>\n" +
    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-CN">\n' +
    "<head>\n" +
    '    <meta charset="utf-8"/>\n' +
    "    <title>" + xmlEscape(title) + "</title>\n" +
    (cssRelHref ? '    <link rel="stylesheet" type="text/css" href="' + cssRelHref + '"/>\n' : "") +
    "</head>\n" +
    "<body>\n" +
    "    <h1>" + xmlEscape(title) + "</h1>\n" +
    '    <div class="chapter-body">\n' + inner + "    </div>\n" +
    "</body>\n" +
    "</html>\n"
  );
}

var cssRelHref = "style/nav.css";

/**
 * 核心：把多本 EPUB 的字节合并成一本。
 * @param {Array<Uint8Array|ArrayBuffer>} buffers 按分片顺序
 * @param {{title?:string, author?:string}} [options]
 * @returns {Uint8Array} 合并后的 EPUB 字节
 */
function mergeEpubBuffers(buffers, options) {
  options = options || {};
  if (!buffers || !buffers.length) {
    throw new Error("EPUB_MERGE_NO_INPUT");
  }

  var parts = [];
  for (var i = 0; i < buffers.length; i++) {
    var b = buffers[i];
    var u8 = b instanceof Uint8Array ? b : new Uint8Array(b);
    parts.push(readPart(fflate.unzipSync(u8)));
  }

  var firstTitle = parts[0].chapters.length ? parts[0].chapters[0].title : "";

  // 1) 拼接章节；分片边界处的半章接回上一章
  var merged = [];
  for (var k = 0; k < parts.length; k++) {
    var chs = parts[k].chapters;
    for (var c = 0; c < chs.length; c++) {
      var isBoundaryFragment = k > 0 && c === 0 && chs[c].title === firstTitle;
      if (isBoundaryFragment && merged.length) {
        merged[merged.length - 1].inner += innerOf(chs[c].html);
        continue;
      }
      var inner = innerOf(chs[c].html);
      merged.push({ title: chs[c].title, inner: inner });
    }
  }

  // 2) 重新连续编号
  var files = {};
  files["mimetype"] = [strToU8(MIME_TYPE), { level: 0 }];
  files["META-INF/container.xml"] = strToU8(CONTAINER_XML);

  if (parts[0].css && parts[0].cssHref) {
    files["OEBPS/" + parts[0].cssHref] = parts[0].css;
  }

  var title =
    options.title || stripShardLabel(parts[0].meta.title) || "合并本";
  var author = options.author != null ? options.author : parts[0].meta.author;

  // 封面：沿用第一片的封面页，标题换成合并后的书名
  if (parts[0].coverHtml && parts[0].coverHref) {
    var cover = u8ToStr(parts[0].coverHtml).replace(
      /<h1>[\s\S]*?<\/h1>/,
      "<h1>" + xmlEscape(title) + "</h1>"
    );
    files["OEBPS/" + parts[0].coverHref] = strToU8(cover);
  }

  var chapterFiles = [];
  for (var n = 0; n < merged.length; n++) {
    var name = "chapter_" + ("0000" + n).slice(-4) + ".xhtml";
    files["OEBPS/" + name] = strToU8(buildChapterHtml(merged[n].title, merged[n].inner));
    chapterFiles.push(name);
  }

  // 3) 重建 NCX
  var uid = parts[0].meta.identifier || "urn:uuid:" + uuid4();
  var ncx =
    '<?xml version="1.0" encoding="UTF-8"?>\n' +
    '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n' +
    "    <head>\n" +
    '        <meta name="dtb:uid" content="' + xmlEscape(uid) + '"/>\n' +
    '        <meta name="dtb:depth" content="1"/>\n' +
    '        <meta name="dtb:totalPageCount" content="0"/>\n' +
    '        <meta name="dtb:maxPageNumber" content="0"/>\n' +
    "    </head>\n" +
    "    <docTitle><text>" + xmlEscape(title) + "</text></docTitle>\n" +
    "    <docAuthor><text>" + xmlEscape(author) + "</text></docAuthor>\n" +
    "    <navMap>\n";
  for (var p = 0; p < merged.length; p++) {
    ncx +=
      '        <navPoint id="navPoint-' + (p + 1) + '" playOrder="' + (p + 1) + '">\n' +
      "            <navLabel><text>" + xmlEscape(merged[p].title) + "</text></navLabel>\n" +
      '            <content src="' + chapterFiles[p] + '"/>\n' +
      "        </navPoint>\n";
  }
  ncx += "    </navMap>\n</ncx>\n";
  files["OEBPS/toc.ncx"] = strToU8(ncx);

  // 4) 重建 nav 目录
  var toc =
    '<?xml version="1.0" encoding="utf-8"?>\n' +
    "<!DOCTYPE html>\n" +
    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-CN">\n' +
    "<head>\n" +
    '    <meta charset="utf-8"/>\n' +
    "    <title>目录 - " + xmlEscape(title) + "</title>\n" +
    '    <link rel="stylesheet" type="text/css" href="style/nav.css"/>\n' +
    "</head>\n" +
    "<body>\n" +
    '    <nav epub:type="toc" id="toc">\n' +
    "        <h1>目录</h1>\n" +
    '        <ol class="toc">\n';
  for (var q = 0; q < merged.length; q++) {
    toc +=
      '        <li><a href="' + chapterFiles[q] + '">' +
      xmlEscape(merged[q].title) + "</a></li>\n";
  }
  toc += "        </ol>\n    </nav>\n</body>\n</html>\n";
  files["OEBPS/toc.xhtml"] = strToU8(toc);

  // 5) 重建 OPF
  var opf =
    '<?xml version="1.0" encoding="utf-8"?>\n' +
    '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="BookId">\n' +
    '    <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">\n' +
    '        <dc:identifier id="BookId">' + xmlEscape(uid) + "</dc:identifier>\n" +
    "        <dc:title>" + xmlEscape(title) + "</dc:title>\n" +
    "        <dc:creator>" + xmlEscape(author) + "</dc:creator>\n" +
    "        <dc:language>" + xmlEscape(parts[0].meta.language) + "</dc:language>\n" +
    (parts[0].meta.description
      ? "        <dc:description>" + xmlEscape(parts[0].meta.description) + "</dc:description>\n"
      : "") +
    "    </metadata>\n" +
    "    <manifest>\n" +
    '        <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>\n' +
    '        <item id="toc" href="toc.xhtml" media-type="application/xhtml+xml" properties="nav"/>\n' +
    '        <item id="css" href="style/nav.css" media-type="text/css"/>\n';
  if (parts[0].coverHtml && parts[0].coverHref) {
    opf +=
      '        <item id="cover-html" href="' + parts[0].coverHref +
      '" media-type="application/xhtml+xml"/>\n';
  }
  for (var r = 0; r < chapterFiles.length; r++) {
    opf +=
      '        <item id="chapter_' + ("0000" + r).slice(-4) + '" href="' + chapterFiles[r] +
      '" media-type="application/xhtml+xml"/>\n';
  }
  opf += "    </manifest>\n" + '    <spine toc="ncx">\n';
  if (parts[0].coverHtml && parts[0].coverHref) {
    opf += '        <itemref idref="cover-html"/>\n';
  }
  opf += '        <itemref idref="toc"/>\n';
  for (var s = 0; s < chapterFiles.length; s++) {
    opf += '        <itemref idref="chapter_' + ("0000" + s).slice(-4) + '"/>\n';
  }
  opf += "    </spine>\n</package>\n";
  files["OEBPS/content.opf"] = strToU8(opf);

  return fflate.zipSync(files, { level: 6 });
}

/* ------------------------- 小程序侧的文件包装 ------------------------- */

/**
 * 把若干本本地 EPUB 合并成一本，写到小程序用户目录。
 * @param {string[]} paths 本地 EPUB 路径，按分片顺序
 * @param {{title?:string, author?:string}} [options]
 * @returns {{filePath:string, bytes:number, chapterCount:number}}
 */
function mergeEpubFiles(paths, options) {
  var fs = wx.getFileSystemManager();
  var buffers = paths.map(function (p) {
    return new Uint8Array(fs.readFileSync(p));
  });
  var out = mergeEpubBuffers(buffers, options);
  var filePath =
    wx.env.USER_DATA_PATH + "/merged_" + Date.now() + ".epub";
  fs.writeFileSync(filePath, out.buffer ? out.buffer : out);
  return { filePath: filePath, bytes: out.length };
}

module.exports = {
  mergeEpubBuffers: mergeEpubBuffers,
  mergeEpubFiles: mergeEpubFiles,
  stripShardLabel: stripShardLabel,
};
