"""Tests for the main job lifecycle."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from fastapi.testclient import TestClient

from retry_scheduler.main import create_app
from retry_scheduler.repositories.jobs import JobRepository
from retry_scheduler.services.jobs import process_one


START = datetime(2026, 7, 27, 14, 30, tzinfo=timezone.utc)


@pytest.fixture
def repository(tmp_path):
    repo = JobRepository(tmp_path / "jobs.sqlite3")
    repo.initialize()
    return repo


def test_create_and_read_persistent_job(tmp_path):
    # A job can still be found after the application is restarted.
    path = tmp_path / "jobs.sqlite3"
    with TestClient(create_app(path, start_worker=False)) as client:
        response = client.post(
            "/jobs/", json={"url": "https://example.com/webhook", "payload": {"id": 123}}
        )
        assert response.status_code == 201
        job = response.json()
        assert job["status"] == "pending"
        result = client.get(f"/jobs/{job['id']}/")
        assert result.status_code == 200
        assert result.json()["attempts"] == 0
        assert result.json()["next_retry_at"] is not None

    with TestClient(create_app(path, start_worker=False)) as client:
        assert client.get(f"/jobs/{job['id']}/").json()["status"] == "pending"


def test_successful_delivery(repository):
    # A successful request sends the payload once and completes the job.
    job_id = repository.create("https://example.com/webhook", {"value": 7}, START)
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(204)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert process_one(repository, client, lambda: START)
        assert not process_one(repository, client, lambda: START)

    job = repository.get(job_id)
    assert job["status"] == "completed"
    assert job["attempts"] == 1
    assert job["next_retry_at"] is None
    assert len(requests) == 1
    assert requests[0].method == "POST"
    assert json.loads(requests[0].content) == {"value": 7}


def test_temporary_failure_schedules_retry(repository):
    # The errors in the exercise schedule a retry after one second.
    for code in (429, 500, 503):
        job_id = repository.create("https://example.com/", {}, START)
        responses = iter([httpx.Response(code), httpx.Response(200)])
        with httpx.Client(
            transport=httpx.MockTransport(lambda request: next(responses))
        ) as client:
            assert process_one(repository, client, lambda: START)
            job = repository.get(job_id)
            assert job["status"] == "pending"
            assert job["attempts"] == 1
            assert job["last_error"] == f"HTTP {code}"
            assert job["next_retry_at"] == "2026-07-27T14:30:01.000000Z"
            assert not process_one(repository, client, lambda: START)
            assert not process_one(
                repository, client, lambda: START + timedelta(seconds=1, microseconds=-1)
            )
            assert process_one(repository, client, lambda: START + timedelta(seconds=1))
        job = repository.get(job_id)
        assert job["status"] == "completed"
        assert job["attempts"] == 2
        assert job["last_error"] is None


def test_exhausted_retries_become_dead(repository):
    # The retry delays grow exponentially, and the fourth failure is final.
    job_id = repository.create("https://example.com/", {}, START)
    current = START
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(503))
    ) as client:
        for attempt, delay in enumerate((1, 2, 4), start=1):
            assert process_one(repository, client, lambda: current)
            job = repository.get(job_id)
            assert job["status"] == "pending"
            assert job["attempts"] == attempt
            expected = (current + timedelta(seconds=delay)).isoformat(
                timespec="microseconds"
            ).replace("+00:00", "Z")
            assert job["next_retry_at"] == expected
            assert not process_one(repository, client, lambda: current)
            current += timedelta(seconds=delay)

        assert process_one(repository, client, lambda: current)
        assert not process_one(repository, client, lambda: current + timedelta(days=1))
    job = repository.get(job_id)
    assert job["status"] == "dead"
    assert job["attempts"] == 4
    assert job["next_retry_at"] is None
    assert job["last_error"] == "HTTP 503"


def test_permanent_failure_is_not_retried(repository):
    # A client error such as HTTP 400 is marked as failed immediately.
    job_id = repository.create("https://example.com/", {}, START)
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(400))
    ) as client:
        assert process_one(repository, client, lambda: START)
        assert not process_one(repository, client, lambda: START + timedelta(days=1))
    job = repository.get(job_id)
    assert job["status"] == "failed"
    assert job["attempts"] == 1
    assert job["next_retry_at"] is None


def test_workers_do_not_claim_the_same_job(repository):
    # Two workers competing for one job must not both claim it.
    local_time = START.astimezone(timezone(timedelta(hours=2)))
    job_id = repository.create("https://example.com/", {}, local_time)
    barrier = threading.Barrier(2)

    def claim():
        barrier.wait()
        return repository.claim_due(START)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(claim) for _ in range(2)]
        claimed = [job for job in (future.result() for future in futures) if job]
    assert len(claimed) == 1
    assert claimed[0]["id"] == job_id
    assert repository.get(job_id)["status"] == "running"
    assert repository.get(job_id)["attempts"] == 1


def test_invalid_input_and_unknown_job(tmp_path):
    # Invalid requests are rejected and missing IDs return 404.
    with TestClient(create_app(tmp_path / "jobs.sqlite3", start_worker=False)) as client:
        for body in (
            {"url": "not a url", "payload": {}},
            {"url": "ftp://example.com", "payload": {}},
            {"url": "https://example.com", "payload": []},
            {"url": "https://example.com"},
            {"url": "https://example.com", "payload": {}, "unexpected": True},
        ):
            assert client.post("/jobs/", json=body).status_code == 422
        for value in ("NaN", "Infinity", '"\\ud800"'):
            response = client.post(
                "/jobs/",
                content='{"url":"https://example.com","payload":{"value":' + value + "}}",
                headers={"content-type": "application/json"},
            )
            assert response.status_code == 422
        assert client.get("/jobs/missing/").status_code == 404


def test_worker_delivers_a_job(tmp_path):
    # A real local HTTP endpoint checks the API and worker together.
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(204)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server_thread = threading.Thread(target=server.serve_forever)
    server_thread.start()
    try:
        with TestClient(create_app(tmp_path / "jobs.sqlite3")) as client:
            response = client.post(
                "/jobs/",
                json={
                    "url": f"http://127.0.0.1:{server.server_port}/webhook",
                    "payload": {"hello": "world"},
                },
            )
            assert response.status_code == 201
            job_id = response.json()["id"]
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                job = client.get(f"/jobs/{job_id}/").json()
                if job["status"] == "completed":
                    break
                time.sleep(0.05)
            assert job["status"] == "completed"
            assert job["attempts"] == 1
            assert len(received) == 1
            assert json.loads(received[0]) == {"hello": "world"}
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join()
