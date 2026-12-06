"""Run the scheduler until the application shuts down."""

import logging
import threading

import httpx

from ..config.settings import POLL_INTERVAL_SECONDS, REQUEST_TIMEOUT_SECONDS
from ..repositories.jobs import JobRepository
from ..services.jobs import process_one

logger = logging.getLogger(__name__)


def run_worker(repository: JobRepository, stop: threading.Event) -> None:
    """Poll until shutdown; unexpected failures are logged rather than hidden."""
    with httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS, follow_redirects=False) as client:
        while not stop.is_set():
            try:
                found = process_one(repository, client)
            except Exception:
                # A claimed job stays running if its outcome cannot be persisted.
                logger.exception("Unexpected worker error")
                found = False
            if not found:
                stop.wait(POLL_INTERVAL_SECONDS)
