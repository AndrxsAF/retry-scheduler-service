"""Create jobs and expose their current state."""

import json

from fastapi import APIRouter, HTTPException, Request, status

from ..schemas.jobs import CreateJob, CreatedJob, JobStatus
from ..services.jobs import utc_now

router = APIRouter()


@router.post("/jobs/", response_model=CreatedJob, status_code=status.HTTP_201_CREATED)
def create_job(body: CreateJob, request: Request) -> CreatedJob:
    try:
        # HTTPX requires finite JSON numbers and UTF-8-encodable text.
        json.dumps(body.payload, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid JSON payload") from exc
    job_id = request.app.state.repository.create(str(body.url), body.payload, utc_now())
    return CreatedJob(id=job_id, status="pending")


@router.get("/jobs/{job_id}/", response_model=JobStatus)
def get_job(job_id: str, request: Request) -> JobStatus:
    job = request.app.state.repository.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobStatus(**job)
