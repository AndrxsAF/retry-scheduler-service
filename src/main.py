"""HTTP API and application lifecycle."""

import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from .config.settings import DEFAULT_DATABASE
from .repositories.jobs import JobRepository
from .routers.jobs import router
from .worker.runner import run_worker


def create_app(database_path: str | Path, start_worker: bool = True) -> FastAPI:
    repository = JobRepository(database_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        repository.initialize()
        stop = threading.Event()
        thread = None
        if start_worker:
            thread = threading.Thread(
                target=run_worker, args=(repository, stop), name="retry-worker"
            )
            thread.start()
        try:
            yield
        finally:
            stop.set()
            if thread is not None:
                thread.join()

    app = FastAPI(title="Retry Scheduler", lifespan=lifespan)
    app.state.repository = repository
    app.include_router(router)
    return app


logging.basicConfig(level=logging.INFO)
app = create_app(os.environ.get("RETRY_DATABASE", DEFAULT_DATABASE))
