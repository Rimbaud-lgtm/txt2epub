import zipfile

import pytest

from app.epub_validation import (
    EPUBProductionValidationError,
    validate_epub_production,
)


CONTAINER_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf"
    media-type="application/oebps-package+xml"/></rootfiles>
</container>"""


def package_xml(href="toc.xhtml"):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<manifest><item id="nav" href="{}" media-type="application/xhtml+xml" '
        'properties="nav"/></manifest>'
        '<spine><itemref idref="nav"/></spine></package>'
    ).format(href).encode("utf-8")


def make_archive(path, opf=None, toc=b"<html><body>toc</body></html>"):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "mimetype",
            b"application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        archive.writestr("META-INF/container.xml", CONTAINER_XML)
        archive.writestr("OEBPS/content.opf", opf or package_xml())
        if toc is not None:
            archive.writestr("OEBPS/toc.xhtml", toc)


def test_production_epub_validation_parses_xml_and_manifest(tmp_path):
    path = tmp_path / "valid.epub"
    make_archive(path)
    assert validate_epub_production(path) == {
        "xml_valid": True,
        "manifest_resources_valid": True,
    }


def test_production_epub_validation_rejects_malformed_xhtml(tmp_path):
    path = tmp_path / "broken.epub"
    make_archive(path, toc=b"<html><body>unfinished")
    with pytest.raises(EPUBProductionValidationError):
        validate_epub_production(path)


def test_production_epub_validation_rejects_missing_manifest_resource(tmp_path):
    path = tmp_path / "missing.epub"
    make_archive(path, toc=None)
    with pytest.raises(EPUBProductionValidationError):
        validate_epub_production(path)


def test_production_epub_validation_rejects_manifest_path_traversal(tmp_path):
    path = tmp_path / "traversal.epub"
    make_archive(path, opf=package_xml("../outside.xhtml"))
    with pytest.raises(EPUBProductionValidationError):
        validate_epub_production(path)
