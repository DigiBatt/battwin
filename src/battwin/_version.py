"""The version of battwin, as the metadata of the installed package states it."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("battwin")
except PackageNotFoundError:  # pragma: no cover - a source tree that is not installed
    __version__ = "0+unknown"
