"""catalog: Necsora component."""

from importlib.metadata import PackageNotFoundError, version

COMPONENT = "catalog"
DESCRIPTION = (
    "Catalog of Necsora components: discover, inspect and compose them through REST and MCP"
)
SCHEMA = "catalog"
MULTI_TENANT = False

try:
    __version__ = version(COMPONENT)
except PackageNotFoundError:  # running from a source checkout without installation
    __version__ = "0.0.0"
