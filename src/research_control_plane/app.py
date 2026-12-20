"""Wiring: config -> store + backend + service."""

from __future__ import annotations

from .backends.opencode import OpenCodeBackend
from .config import Config
from .service import Service
from .store import Store


def build_service(config: Config | None = None) -> Service:
    config = config or Config.load()
    store = Store(config.db_path)
    backend = OpenCodeBackend(config["opencode"])
    return Service(config, store, backend)
