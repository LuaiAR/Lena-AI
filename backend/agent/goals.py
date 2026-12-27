"""P01 - JobEngine: the async heartbeat over the approved goals/jobs schema.

Storage lives in ``core.goals_db`` (exact approved DDL). This module adds only
the always-on loop that the engineering spec requires for P01:

* periodic recovery of stale leases (crashed workers re-queue their jobs),
* a place for P02+ to attach real job execution.

Nothing here touches llama-server, the GPU, the network or credentials, so
tests can exercise it without a model (VRAM-constrained dev machine).
"""

import asyncio
import time

from loguru import logger

from core.goals_db import GoalsDB, JobError

SWEEP_INTERVAL_SECS = 10.0


class JobEngine:
    """Thin supervisor over GoalsDB. P01 scope: migration + stale-lease
    recovery loop. Job *execution* is P02 and plugs in via ``handlers``."""

    def __init__(self, db: GoalsDB | None = None, *, sweep_interval: float = SWEEP_INTERVAL_SECS):
        self.db = db or GoalsDB()
        self.sweep_interval = sweep_interval
        self.task = None
        self.handlers: dict = {}
        self._closed = False
        self.last_sweep = None
        self.marked = 0
        self.recovered = 0

    # ---- lifecycle ---------------------------------------------------------
    async def start(self):
        """Migrate the schema (backup + idempotent), then run the sweeper."""
        await asyncio.to_thread(_migrate_quiet, self.db)
        if self.task is None and not self._closed:
            self.task = asyncio.create_task(self.loop())

    async def close(self):
        self._closed = True
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    # ---- work --------------------------------------------------------------
    async def sweep(self):
        """One recovery pass: re-queue jobs whose leases expired."""
        marked, requeued = await asyncio.to_thread(self.db.recover_stale)
        self.last_sweep = time.monotonic()
        self.marked += marked
        self.recovered += requeued
        if requeued:
            logger.info("P01 engine recovered {} stale job(s)", requeued)
        return marked, requeued

    async def loop(self):
        while not self._closed:
            try:
                await self.sweep()
            except JobError:
                logger.exception("P01 engine sweep refused (schema guard)")
                raise
            except Exception:
                logger.exception("P01 engine sweep failed")
            await asyncio.sleep(self.sweep_interval)


def _migrate_quiet(db: GoalsDB):
    """migrate() logs at INFO; keep first-start noise down but surface errors."""
    from core.goals_db import migrate
    applied = migrate(db.path)
    if applied:
        logger.info("P01 goal/job engine storage ready at {}", db.path)
