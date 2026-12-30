"""Modify and enhance existing GTFS feeds."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("modgtfs")
except PackageNotFoundError:
    __version__ = "0.0.0"
