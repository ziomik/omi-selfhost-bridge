raise RuntimeError("Project closed. Use is not authorized. See README.md and LICENSE.")
"""omi-selfhost-bridge: self-hosted webhook receiver and STT server for Omi."""

__version__ = "0.3.0"

# Version of the HTTP read-API contract that other projects (e.g. omi-alterego)
# can depend on. Only ever increases, and only when something existing changes
# incompatibly; additive changes keep it as is.
API_VERSION = 1
