"""Server-side production checks for XML-based EPUB package resources."""
import posixpath
import zipfile
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET


class EPUBProductionValidationError(ValueError):
    pass


_CONTAINER_NS = "{urn:oasis:names:tc:opendocument:xmlns:container}"
_OPF_NS = "{http://www.idpf.org/2007/opf}"


def _safe_archive_path(path):
    if not path or "\\" in path or path.startswith("/"):
        raise EPUBProductionValidationError("invalid archive path")
    parts = path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise EPUBProductionValidationError("invalid archive path")
    return path


def _resolve_manifest_href(package_path, href):
    parsed = urlsplit(href)
    if parsed.scheme or parsed.netloc or not parsed.path:
        raise EPUBProductionValidationError("invalid OPF resource reference")
    decoded = unquote(parsed.path)
    if "\\" in decoded or decoded.startswith("/"):
        raise EPUBProductionValidationError("invalid OPF resource reference")
    resolved = posixpath.normpath(
        posixpath.join(posixpath.dirname(package_path), decoded)
    )
    if resolved == ".." or resolved.startswith("../") or resolved.startswith("/"):
        raise EPUBProductionValidationError("OPF resource escapes the package")
    return _safe_archive_path(resolved)


def _parse_xml_stream(archive, name):
    try:
        with archive.open(name, "r") as stream:
            parser = ET.XMLPullParser(events=("end",))
            while True:
                chunk = stream.read(64 * 1024)
                if not chunk:
                    break
                parser.feed(chunk)
                for _event, element in parser.read_events():
                    element.clear()
            parser.close()
    except (ET.ParseError, KeyError, OSError, zipfile.BadZipFile) as exc:
        raise EPUBProductionValidationError("malformed EPUB XML") from exc


def validate_epub_production(path):
    """Parse package XML and require every OPF manifest target to exist."""
    try:
        with zipfile.ZipFile(path, "r") as archive:
            entries = archive.infolist()
            names_list = [entry.filename for entry in entries]
            names = set(names_list)
            if len(names) != len(names_list):
                raise EPUBProductionValidationError("duplicate ZIP entry")
            for name in names_list:
                if name != "mimetype":
                    _safe_archive_path(name)

            try:
                container = ET.fromstring(archive.read("META-INF/container.xml"))
            except (ET.ParseError, KeyError, OSError, zipfile.BadZipFile) as exc:
                raise EPUBProductionValidationError("invalid EPUB container XML") from exc
            rootfiles = container.findall(".//{}rootfile".format(_CONTAINER_NS))
            if not rootfiles:
                raise EPUBProductionValidationError("EPUB container has no rootfile")
            package_path = _safe_archive_path(rootfiles[0].get("full-path", ""))
            if package_path not in names:
                raise EPUBProductionValidationError("EPUB package document is missing")

            try:
                package = ET.fromstring(archive.read(package_path))
            except (ET.ParseError, KeyError, OSError, zipfile.BadZipFile) as exc:
                raise EPUBProductionValidationError("invalid EPUB package XML") from exc
            manifest = package.find("{}manifest".format(_OPF_NS))
            spine = package.find("{}spine".format(_OPF_NS))
            if manifest is None or spine is None:
                raise EPUBProductionValidationError("EPUB package lacks manifest or spine")

            manifest_by_id = {}
            for item in manifest.findall("{}item".format(_OPF_NS)):
                item_id = item.get("id")
                href = item.get("href")
                if not item_id or item_id in manifest_by_id or not href:
                    raise EPUBProductionValidationError("invalid EPUB manifest item")
                target = _resolve_manifest_href(package_path, href)
                if target not in names:
                    raise EPUBProductionValidationError("EPUB manifest resource is missing")
                manifest_by_id[item_id] = (item, target)

            for itemref in spine.findall("{}itemref".format(_OPF_NS)):
                idref = itemref.get("idref")
                if not idref or idref not in manifest_by_id:
                    raise EPUBProductionValidationError("EPUB spine references an unknown item")

            xml_suffixes = {".xhtml", ".xml", ".opf", ".ncx"}
            for name in names_list:
                if posixpath.splitext(name)[1].lower() in xml_suffixes:
                    _parse_xml_stream(archive, name)
    except EPUBProductionValidationError:
        raise
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        raise EPUBProductionValidationError("invalid EPUB archive") from exc
    return {"xml_valid": True, "manifest_resources_valid": True}
