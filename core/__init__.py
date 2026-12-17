"""Portable TXT-to-EPUB conversion core.

Submodules are imported lazily on first attribute access (PEP 562) so that
package import does not pay the full cold-start import cost. Public behaviour
is unchanged: ``from core import analyze_txt`` and ``import core; core.analyze_txt``
both keep working, and submodules stay reachable as ``core.<submodule>``.
"""
from importlib import import_module

__all__ = [
    "AnalyzeResult",
    "Chapter",
    "ConvertOptions",
    "ConvertResult",
    "ProgressCallback",
    "analyze_txt",
    "convert_txt_to_epub",
    "extract_metadata",
    "validate_epub",
]

_NAME_TO_MODULE = {
    "analyze_txt": ".converter",
    "convert_txt_to_epub": ".converter",
    "validate_epub": ".converter",
    "extract_metadata": ".metadata",
    "AnalyzeResult": ".models",
    "Chapter": ".models",
    "ConvertOptions": ".models",
    "ConvertResult": ".models",
    "ProgressCallback": ".models",
}

_SUBMODULES = {
    "chapter_detector",
    "converter",
    "cover",
    "encoding_detector",
    "epub_generator",
    "metadata",
    "models",
    "preprocessor",
    "purifier",
}


def __getattr__(name):
    module_name = _NAME_TO_MODULE.get(name)
    if module_name is not None:
        value = getattr(import_module(module_name, __name__), name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        module = import_module("." + name, __name__)
        globals()[name] = module
        return module
    raise AttributeError("module {!r} has no attribute {!r}".format(__name__, name))


def __dir__():
    return sorted(set(list(globals().keys()) + __all__))
