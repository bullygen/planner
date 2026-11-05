"""Data identity for the unchanged external ARIADNA model; no scientific implementation."""

from importlib.resources import files

UPSTREAM_COMMIT = "1eb9cb7688c433254627fb32331122c5ac2b3c6a"


def catalogue_directory():
    """Return the catalogue snapshot distributed with this upstream revision."""
    return files(__package__).joinpath("catalogs")
