# Multi-Tenant RAG Backend

A backend where each organization (tenant) uploads its own PDF/TXT documents and asks questions that are answered **only from those documents**, with source citations (file name, page, snippet). Many organizations share one deployment, and each can only see its own data.

**Status:** working prototype. Core features work and pass an end-to-end smoke test; reliability features (background queue, automated tests, migrations) are on the roadmap below.

## Features

- **Authentication:** signup (creates an organization and its admin user), login with JWT, `GET /auth/me`. Passwords are hashed with bcrypt.
- **Tenant isolation:** every document and chunk row carries an `org_id`, and every query filters by the logged-in user's `org_id`.
- **Document ingestion:** `.pdf` and `.txt` uploads (max 10 MB). Text is split into overlapping chunks (500 characters, 50 overlap) with page numbers kept, embedded locally, and stored in PostgreSQL with pgvector. Document status moves `processing` -> `completed` or `failed`.
- **Grounded Q&A:** the question is embedded, the closest chunks are found with cosine similarity, and Gemini answers using only those chunks. The response includes the sources. If the LLM is unavailable, the API returns the top matching excerpt instead (Fallback Mode).
- **Redis answer cache:** answers are cached per organization for 1 hour. Uploading a new document bumps a per-organization version number, which invalidates that organization's old cache entries in O(1) without scanning keys.
- **Rate limiting:** sliding window per user (10 questions per 60 seconds) using a Redis sorted set. Over the limit returns `429` with a `Retry-After` header.
- **Test UI:** a simple single-page interface at `/` and interactive API docs at `/docs`.

## Architecture

```mermaid
flowchart LR
    U[Client / Browser] -->|JWT| API[FastAPI]
    API --> PG[(PostgreSQL + pgvector)]
    API --> R[(Redis: cache + rate limit)]
    API --> EMB[Local embedding model<br/>all-MiniLM-L6-v2]
    API --> LLM[Gemini API]
```

**Upload flow:** validate file type and size -> extract text (worker thread) -> save `Document` as `processing` -> chunk -> embed (worker thread) -> save chunks with `org_id` -> mark `completed` (or `failed` on error) -> bump the organization's cache version.

**Ask flow:** check rate limit -> look up cache (key includes `org_id`, document version, question, `top_k`) -> on a miss: embed question -> vector search filtered by `org_id` -> deduplicate chunks -> Gemini answer -> cache it (not cached if Fallback Mode).

## Tech stack

| Area | Choice |
|---|---|
| API | FastAPI, async SQLAlchemy, Pydantic |
| Database | PostgreSQL 16 with pgvector (384-dimension vectors) |
| Cache / rate limit | Redis 7 |
| Embeddings | `sentence-transformers/all-MiniLM-L6-v2`, run locally (no API cost) |
| LLM | Google Gemini via `google-genai` |
| Auth | JWT (`python-jose`), bcrypt (`passlib`) |
| Local infrastructure | Docker Compose (PostgreSQL and Redis) |

## API overview

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/health` | no | Checks database and Redis connectivity |
| POST | `/auth/signup` | no | Creates an organization and its admin user |
| POST | `/auth/login` | no | Form fields `username` (email) and `password`; returns a JWT |
| GET | `/auth/me` | yes | Current user |
| POST | `/documents/upload` | yes | Upload `.pdf` or `.txt` (max 10 MB) |
| GET | `/documents/` | yes | List your organization's documents |
| POST | `/chat/ask` | yes | Body: `question`, `top_k` (1 to 5); returns answer and sources |

Full interactive documentation is available at `/docs` while the server is running.

## Project structure

```
app/
  api/        auth.py, documents.py, chat.py, deps.py   (routes and dependencies)
  core/       config.py, security.py, redis.py          (settings, JWT/hashing, cache and rate limit)
  db/         base.py, session.py                       (async engine and sessions)
  models/     tenant.py, document.py                    (organizations, users, documents, chunks)
  schemas/    auth.py, document.py, chat.py             (request and response models)
  services/   ingestion.py, rag.py                      (chunking, embeddings, retrieval, LLM call)
  main.py                                               (app setup, CORS, health, frontend)
static/index.html                                       (test UI)
docker-compose.yml                                      (PostgreSQL + pgvector, Redis)
smoke_test.py                                           (end-to-end check of a running server)
.env.example                                            (settings template)
```

## Getting started

Prerequisites: Python 3.11 or newer, Docker Desktop.

1. **Start PostgreSQL (pgvector) and Redis**
   ```powershell
   docker compose up -d
   ```
2. **Create and activate a virtual environment, then install dependencies**
   ```powershell
   python -m venv venv
   Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
   .\venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
3. **Create your `.env`** by copying `.env.example` and filling in the values:
   ```
   DATABASE_URL=postgresql+asyncpg://rag_user:rag_password@localhost:5435/rag_db
   REDIS_URL=redis://localhost:6379/0
   SECRET_KEY=<a long random value>
   GEMINI_API_KEY=<your key, optional>
   ```
   Generate a secret with: `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Without `GEMINI_API_KEY` the API still works and returns the top matching excerpt (Fallback Mode).
4. **Start the server**
   ```powershell
   fastapi dev app/main.py --port 8001
   ```
5. **Open** `http://127.0.0.1:8001/docs` (API docs) or `http://127.0.0.1:8001/` (test UI).

Settings are read when the server starts, so restart the server after changing `.env`.

### Run the smoke test

With the server running, in a second terminal (virtual environment active):

```powershell
python smoke_test.py
```

It creates two throw-away organizations and checks: login, upload and its error cases (corrupt PDF, file over 10 MB, unsupported type), answers with sources, cache hits, **tenant isolation** (organization B cannot see organization A's document), and rate limiting (`429` after 10 requests). Run it at most once per minute, because it uses up the rate limit on purpose.

## Design decisions

- **`org_id` is stored on every chunk,** not only on the document, so tenant filtering during vector search needs no join.
- **Versioned cache keys** instead of deleting keys: bumping one counter per organization invalidates all of its cached answers without a `KEYS` scan.
- **Sliding-window rate limiter on a sorted set:** a new request is added first and then counted. If the user is over the limit, that request is removed again, so rejected requests do not extend the lockout.
- **Local embeddings:** zero API cost and no rate limits while developing. The LLM call sits in one place (`services/rag.py`), so the provider can be swapped.
- **CPU-heavy work in worker threads** (`asyncio.to_thread`) so PDF parsing and embedding do not freeze the event loop.
- **Failures are logged on the server,** and the client only gets a generic message. Exception text is never returned to API users.

## Measured results

From a single run on a local development laptop (not a benchmark):

| Measurement | Result |
|---|---|
| Uncached question (embed + vector search + Gemini) | about 1.6 s |
| Same question, served from Redis | about 5 ms |
| End-to-end smoke test | 20 of 20 checks passed |

A proper load test and a retrieval-quality evaluation are on the roadmap.

## Known limitations

- Ingestion runs inside the upload request. There is no background queue, retry, or dead-letter handling yet, so large files make the upload request slow.
- No automated test suite or CI yet. Behavior is checked with the manual `smoke_test.py` script.
- Roles (`admin`, `member`) are stored but not enforced, and there is no way to add a second user to an existing organization.
- No refresh tokens. Tables are created at startup instead of through Alembic migrations.
- Retrieval uses vector search only. Short acronyms and exact names can be missed, and there is no similarity threshold or vector index yet.
- Re-uploading the same file stores duplicate chunks. There is no document delete endpoint.
- Not deployed. Latency under load has not been measured.

## Roadmap

- [ ] pytest suite and CI (tenant isolation, auth, rate limit, upload errors)
- [ ] Background ingestion with a worker, retries with backoff, and a dead-letter queue
- [ ] Hybrid retrieval (vector + keyword), HNSW index, duplicate-upload detection
- [ ] Enforced roles, invite users to an organization, refresh tokens
- [ ] Alembic migrations and a Dockerfile for the API
- [ ] Retrieval evaluation (question set and hit-rate, before and after changes)
- [ ] Deployment or demo video, plus load-test numbers

## Errors I hit and how I fixed them

- **Port conflicts (5432, 5433, 8000).** An old local app and a local PostgreSQL were already using them. Fix: mapped Docker PostgreSQL to `5435:5432` in `docker-compose.yml`, updated `DATABASE_URL`, and ran FastAPI on port 8001.
- **Docker credentials not updating.** Changing credentials in `docker-compose.yml` does not reset an existing volume. Fix: `docker compose down -v`, then `docker compose up -d`. This deletes the stored data.
- **PowerShell blocked the virtual environment, and `pip install` went to the global Python.** Fix: `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned`, and activate `venv` before installing.
- **`DNS_PROBE_FINISHED_NXDOMAIN`.** Fix: switched secure DNS to Cloudflare (`1.1.1.1`) and ran `ipconfig /flushdns`.
- **`ERR_CONNECTION_REFUSED` on `/docs`.** The containers were up but the FastAPI server was not started.
- **`401` in Swagger login.** The OAuth2 form sends the email in the `username` field. Fix: look the user up by email in `POST /auth/login`.
- **Startup `ValidationError` after adding `GEMINI_API_KEY` to `.env`.** Fix: declared the setting in `config.py` and set `extra="ignore"`.
- **Gemini `404` / `504`, duplicate citations, blocked event loop.** Fix: used a current model with a 20 s timeout on a single shared client, moved the synchronous call to a worker thread, and deduplicated chunks in retrieval.
- **Upload accepted a 10 MB+ file and returned `500` on a corrupt PDF** (found with the smoke test). Fix: size limit with `413`, parsing errors return `400`, embedding moved off the event loop, and failures mark the document `failed`.
