"""catalog: Necsora component."""

from importlib.metadata import PackageNotFoundError, version

COMPONENT = "necsora-catalog"  # metadata.name of component.yaml: prefix of events, scopes, config
DISTRIBUTION = "catalog"  # name of the Python package
DESCRIPTION = (
    "Catalog of Necsora components: discover, inspect and compose them through REST and MCP"
)
SCHEMA = "catalog"
MULTI_TENANT = False

try:
    __version__ = version(DISTRIBUTION)
except PackageNotFoundError:  # running from a source checkout without installation
    __version__ = "0.0.0"
