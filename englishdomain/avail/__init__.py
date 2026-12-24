"""Availability & storage: staged availability funnel and the 'everything ever seen' store."""
from __future__ import annotations

from .checker import StagedChecker
from .settings import AvailSettings
from .store import SqliteStore, backfill_seen, export_csv, migrate

__all__ = ["get_checker", "get_store", "AvailSettings", "StagedChecker", "SqliteStore", "migrate",
           "backfill_seen", "export_csv"]


def get_checker(cfg, http, db) -> StagedChecker:
    """AvailabilityChecker (cache -> DNS -> RDAP) for the given config, Http client and Database."""
    return StagedChecker(cfg, http, db)


def get_store(db) -> SqliteStore:
    """Store (seen names, feedback, hunt checkpoints). Runs the idempotent additive migration first."""
    migrate(db)
    return SqliteStore(db)
