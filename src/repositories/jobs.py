"""Job persistence and atomic claims."""

import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from ..database.connection import Database


def timestamp(value: datetime) -> str:
    """Keep UTC dates in a consistent order for SQLite comparisons."""
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class JobRepository:
    """Persist jobs and their state transitions in SQLite."""

    def __init__(self, path: str | Path):
        self.database = Database(path)

    def initialize(self) -> None:
        self.database.initialize()

    def create(self, url: str, payload: dict, now: datetime) -> str:
        job_id = f"job_{uuid4().hex}"
        current = timestamp(now)
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO jobs
                    (id, url, payload, status, next_retry_at, created_at, updated_at)
                VALUES (?, ?, ?, 'pending', ?, ?, ?)
                """,
                (job_id, url, json.dumps(payload), current, current, current),
            )
        return job_id

    def get(self, job_id: str) -> dict | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM jobs WHERE id = ?", (job_id,)
            ).fetchone()
        if row is None:
            return None
        job = dict(row)
        job["payload"] = json.loads(job["payload"])
        return job

    def claim_due(self, now: datetime) -> dict | None:
        current = timestamp(now)
        with self.database.connect() as connection:
            # The write lock covers selection and transition across all processes.
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT * FROM jobs
                WHERE status = 'pending' AND next_retry_at <= ?
                ORDER BY next_retry_at, created_at, id
                LIMIT 1
                """,
                (current,),
            ).fetchone()
            if row is None:
                return None
            connection.execute(
                """
                UPDATE jobs SET status = 'running', attempts = attempts + 1,
                    next_retry_at = NULL, updated_at = ?
                WHERE id = ?
                """,
                (current, row["id"]),
            )
            job = dict(row)
            job["status"] = "running"
            job["attempts"] += 1
            job["payload"] = json.loads(job["payload"])
            return job

    def finish(
        self,
        job_id: str,
        status: str,
        now: datetime,
        next_retry_at: datetime | None = None,
        last_error: str | None = None,
    ) -> None:
        with self.database.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE jobs SET status = ?, next_retry_at = ?, last_error = ?,
                    updated_at = ?
                WHERE id = ? AND status = 'running'
                """,
                (
                    status,
                    timestamp(next_retry_at) if next_retry_at else None,
                    last_error,
                    timestamp(now),
                    job_id,
                ),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(f"Cannot finish job {job_id}: it is not running")
