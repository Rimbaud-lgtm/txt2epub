"""Encoding detection preserving the existing TXT converter's detection order."""
try:
    import chardet
except ImportError:
    chardet = None


def detect_encoding(file_path, specified_encoding="auto"):
    """Detect or return the explicitly selected text encoding."""
    if specified_encoding != "auto" and specified_encoding:
        return specified_encoding

    # A BOM is the strongest signal and must be checked before statistical detection.
    try:
        with open(file_path, "rb") as stream:
            prefix = stream.read(4)
        if prefix.startswith(b"\xff\xfe\x00\x00") or prefix.startswith(b"\x00\x00\xfe\xff"):
            return "utf-32"
        if prefix.startswith(b"\xff\xfe") or prefix.startswith(b"\xfe\xff"):
            return "utf-16"
        if prefix.startswith(b"\xef\xbb\xbf"):
            return "utf-8-sig"
    except OSError:
        return "utf-8"

    # Strict UTF-8 validation precedes the statistical detector.
    try:
        with open(file_path, "rb") as stream:
            raw = stream.read()
        raw.decode("utf-8")
        return "utf-8"
    except (OSError, UnicodeDecodeError):
        pass

    if chardet is not None:
        try:
            with open(file_path, "rb") as stream:
                raw = stream.read(300000)
                result = chardet.detect(raw)
                encoding = result.get("encoding")
                confidence = float(result.get("confidence") or 0)
                normalized = (encoding or "").lower().replace("_", "-")
                trusted_encodings = {
                    "utf-8", "utf-16", "utf-32", "gb2312", "gbk",
                    "gb18030", "big5", "big5-hkscs",
                }
                if normalized in trusted_encodings and confidence >= 0.55:
                    if normalized in ("gb2312", "gbk"):
                        return "gb18030"
                    return encoding
        except Exception:
            pass

    # Strict decoding fallbacks match the existing converter.
    for candidate in ["gb18030", "big5", "utf-16", "utf-32"]:
        try:
            with open(file_path, "r", encoding=candidate) as stream:
                stream.read(5000)
            return candidate
        except (UnicodeDecodeError, UnicodeError):
            continue

    return "utf-8"