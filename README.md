# Retry Scheduler

A small service that accepts jobs, sends their payloads to a URL and retries
temporary failures. Jobs are stored in SQLite, so their state is available
after a restart.

## Run locally

You need Python 3.10 or later. From the project folder:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[test]"
python -m uvicorn retry_scheduler.main:app --host 127.0.0.1 --port 8000
```

The service creates `jobs.sqlite3` in the current folder. Keep this file if
you want to keep the jobs. You can also set `RETRY_DATABASE` to use another
database file; its parent folder must already exist.

The interactive API documentation is at `http://127.0.0.1:8000/docs`.

## Create and check a job

Send a `POST` to `/jobs/`:

```json
{
  "url": "https://example.com/webhook",
  "payload": {
    "payment_id": "pay_123",
    "status": "failed"
  }
}
```

The API returns HTTP 201 and a job ID:

```json
{ "id": "job_...", "status": "pending" }
```

Use that ID with `GET /jobs/{id}/` to check its current state:

```json
{
  "id": "job_...",
  "status": "pending",
  "attempts": 2,
  "next_retry_at": "2026-07-27T14:30:02.000000Z",
  "last_error": "HTTP 503",
  "created_at": "2026-07-27T14:29:59.000000Z",
  "updated_at": "2026-07-27T14:30:00.000000Z"
}
```

`next_retry_at` is in UTC and is `null` when no further attempt is scheduled.
An unknown job returns 404; invalid input returns 422.

## How it works

The API stores each new job, and a background worker sends its JSON payload
as an HTTP POST. The job moves through these states:

- `pending`: waiting for an attempt.
- `running`: an attempt is in progress.
- `completed`: the endpoint returned a 2xx response.
- `failed`: the request failed with an error that is not retried.
- `dead`: a temporary error used up all retries.

The worker retries HTTP 429 and 5xx responses, as well as connection errors
and timeouts. Other responses, including redirects and other 4xx responses,
are not retried. There are three retries after the first attempt, with delays
of 1, 2 and 4 seconds. `attempts` includes the first attempt, so the maximum
is four. The worker checks for due jobs regularly, so a retry may start a
little later than its scheduled time.

To prevent two workers from taking the same pending job, the selection and
change to `running` happen together in a SQLite transaction. This also works
for multiple processes using the same local database file. For multiple
machines, I would use a shared database or queue designed for that setup.

## Tests

```powershell
python -m pytest -q
```

The eight tests cover creating and reading a persistent job, successful
delivery, retry delays, exhausted retries, a permanent error, competing
workers, invalid input and a request through the running worker. The retry
tests use a fixed clock, so they do not have to wait for the backoff delays.

## Assumptions and trade-offs

- The payload is a JSON object and the destination is an HTTP or HTTPS URL.
- SQLite and one worker per application process keep local setup simple.
- A retry can send the same request more than once. If repeating the action
  matters, the destination needs a way to recognise duplicate requests.
- If the application stops while a job is `running`, the job stays in that
  state and requires manual review; it is not automatically retried on restart.

With more time, I would add a safe recovery process for interrupted jobs and a
way to review and replay dead jobs.
