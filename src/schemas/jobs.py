"""Validate job requests and describe API responses."""

from typing import Any

from pydantic import BaseModel, ConfigDict, HttpUrl


class CreateJob(BaseModel):
    """Accept an HTTP(S) destination and a JSON object."""

    model_config = ConfigDict(extra="forbid")

    url: HttpUrl
    payload: dict[str, Any]


class CreatedJob(BaseModel):
    id: str
    status: str


class JobStatus(BaseModel):
    id: str
    status: str
    attempts: int
    next_retry_at: str | None
    last_error: str | None
    created_at: str
    updated_at: str
