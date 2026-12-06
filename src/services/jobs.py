"""Send due jobs and decide whether an unsuccessful attempt can be retried."""

import logging
from datetime import datetime, timedelta, timezone
from typing import Callable

import httpx

from ..config.settings import BASE_DELAY_SECONDS, MAX_RETRIES
from ..repositories.jobs import JobRepository

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def process_one(
    repository: JobRepository,
    client: httpx.Client,
    clock: Callable[[], datetime] = utc_now,
) -> bool:
    """Process at most one due job; return False when there was no work."""
    job = repository.claim_due(clock())
    if job is None:
        return False

    error = None
    retryable = False
    try:
        response = client.post(job["url"], json=job["payload"])
        if not 200 <= response.status_code < 300:
            error = f"HTTP {response.status_code}"
            retryable = response.status_code == 429 or 500 <= response.status_code < 600
    except httpx.TimeoutException:
        error = "Request timed out"
        retryable = True
    except httpx.NetworkError:
        error = "Network error"
        retryable = True
    except httpx.RequestError as exc:
        # Invalid protocol or request construction is not a transient failure.
        error = f"Request error: {type(exc).__name__}"

    now = clock()
    if error is None:
        repository.finish(job["id"], "completed", now)
        logger.info("Job %s completed on attempt %s", job["id"], job["attempts"])
    elif not retryable:
        repository.finish(job["id"], "failed", now, last_error=error)
        logger.warning("Job %s failed: %s", job["id"], error)
    elif job["attempts"] > MAX_RETRIES:
        repository.finish(job["id"], "dead", now, last_error=error)
        logger.warning("Job %s exhausted retries: %s", job["id"], error)
    else:
        delay = BASE_DELAY_SECONDS * (2 ** (job["attempts"] - 1))
        repository.finish(
            job["id"], "pending", now, now + timedelta(seconds=delay), error
        )
        logger.info("Job %s will retry in %s seconds: %s", job["id"], delay, error)
    return True
