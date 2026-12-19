"""Console entry points."""

from __future__ import annotations

import asyncio
import logging

from .config import get_settings


def _setup_logging() -> None:
    logging.basicConfig(
        level=get_settings().log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def run_api() -> None:
    """Start the webhook API (``omi-bridge-api``)."""
    import uvicorn

    from .app import create_app

    _setup_logging()
    settings = get_settings()
    # Access logs are off on purpose: webhook URLs carry ?token=..., which
    # would otherwise be written to the log in clear text.
    uvicorn.run(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
        access_log=False,
    )


def run_stt() -> None:
    """Start the streaming STT server (``omi-bridge-stt``)."""
    from .stt.server import run

    _setup_logging()
    try:
        asyncio.run(run(get_settings()))
    except KeyboardInterrupt:
        pass
