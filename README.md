# Multi-Tenant Enterprise RAG Backend Platform

A production-grade document Q&A backend built with **FastAPI**, **Async SQLAlchemy**, **PostgreSQL (`pgvector`)**, **Redis**, and **Docker**. Multiple organizations (tenants) can upload private documents and query them safely with strict data isolation and verifiable citations.

---

## Architecture & Progress (Steps 1â€“5)

### Step 1 & 2: Infrastructure & Multi-Tenant Database Layer (`docker-compose.yml`, `app/db/`, `app/models/`)
- **Containerized Services:** Runs PostgreSQL 16 (with `pgvector` for semantic vector search) on host port `5435` and Redis 7 on port `6379` using persistent named volumes.
- **Async Database Engine:** Uses `asyncpg` and SQLAlchemy async sessions so concurrent requests execute without blocking.
- **Multi-Tenant Schema:**
  - `organizations` & `users`: Stores tenants and users with UUIDv4 primary keys, roles (`admin`, `member`), and `org_id` isolation.
  - `documents` & `document_chunks`: Tracks uploaded files (`pending` -> `completed`) and stores overlapping text chunks alongside `page_number`, `chunk_index`, and `384`-dimensional vectors. `org_id` is denormalized onto `document_chunks` for fast, join-free vector filtering.
- **Health Check (`app/main.py`):** Automatically enables `pgvector` and initializes tables on startup, exposing `GET /health` to verify database connectivity.

### Step 3: Authentication & Tenant Authorization (`app/api/auth.py`, `app/api/deps.py`, `app/core/security.py`)
- Built `POST /auth/signup`, `POST /auth/login`, and `GET /auth/me` using `bcrypt` password hashing and `JWT` access tokens.
- Every protected request resolves `current_user` and `org_id` from the JWT token so organizations can only access their own documents and chunks.
- Configured CORS middleware for seamless frontend integration.

### Step 4: Document Ingestion & Embedding Pipeline (`app/services/ingestion.py`, `app/api/documents.py`)
- Built `POST /documents/upload` and `GET /documents/` supporting `.pdf` (page-by-page extraction via `pypdf`) and `.txt` files.
- Splits extracted text into overlapping chunks (`chunk_size=500`, `overlap=50`) while preserving exact page metadata.
- Converts chunks into 384-dimensional embeddings locally using `sentence-transformers/all-MiniLM-L6-v2` (zero external API cost) and stores them in `pgvector`.

### Step 5: Grounded RAG Q&A Engine (`app/schemas/chat.py`, `app/services/rag.py`, `app/api/chat.py`)
- **Strict Input/Output Contracts:** Validated `AskRequest` (`question` length `2â€“1000`, `top_k` capped `1â€“5`) and `AskResponse` (`question`, `answer`, `latency_ms`, and verifiable `sources` with `filename`, `page_number`, `chunk_index`, and `snippet`).
- **Tenant-Isolated Vector Retrieval & Deduplication:** Encodes user questions into 384-dim embeddings and queries `pgvector` using cosine distance (`<=>`), pre-filtered with `WHERE org_id = current_user.org_id`, with chunk-level deduplication to prevent repeated citations.
- **Production LLM Integration (`google-genai` / `gemini-3.5-flash-lite`):** Configured with a synthesis-enabled grounding prompt (allows cross-chunk comparison/summarization strictly from retrieved context while blocking outside hallucinations), `temperature=0.2`, and `max_output_tokens=512` to control token usage.
- **Resiliency & Non-Blocking Concurrency:** Added `latency_ms` telemetry (`time.perf_counter()`), a `20s` HTTP timeout, worker-thread offloading via `asyncio.to_thread()`, and a 2-level graceful fallback returning the top document excerpt if the LLM API is unavailable or unconfigured.

---

## Engineering Impact (Why It Matters)

- **Zero Cross-Tenant Data Leakage:** Pre-filtering vectors by `org_id` in SQL guarantees organizations never retrieve another tenant's data.
- **Verifiable & Grounded Answers:** Low temperature (`0.2`), strict context-bound prompting, and exact page citations keep answers auditable (~1.0s end-to-end latency).
- **Cost & Abuse Control:** Bounding `top_k` (`1â€“5`) and `max_output_tokens` (`512`) prevents runaway token consumption.
- **High Availability:** External LLM errors, timeouts, or missing API keys degrade gracefully into Fallback Mode instead of throwing `500 Internal Server Error`.
- **Non-Blocking Event Loop:** Offloading CPU-bound embedding inference and synchronous LLM calls to worker threads keeps FastAPI responsive under concurrent load.

---

## Errors Faced & How I Fixed Them (Step-by-Step)

### 1. `[Step 1]` Port Conflicts (`5432`, `5433`, and `8000`)
- **Problem:** Port `8000` opened an old local app, port `5432` failed authentication against a local PostgreSQL service, and port `5433` was already allocated.
- **Fix:** Mapped Docker PostgreSQL to host port `5435:5432` in `docker-compose.yml`, updated `DATABASE_URL` in `.env`, and ran FastAPI on port `8001`.

### 2. `[Step 1]` Docker Database Credentials Not Updating
- **Problem:** Updating credentials in `docker-compose.yml` did not reset an existing PostgreSQL data volume.
- **Fix:** Ran `docker compose down -v` followed by `docker compose up -d` to reinitialize the database volume cleanly.

### 3. `[Step 1 & Step 5]` Windows PowerShell Execution Policy & Virtual Environment
- **Problem:** PowerShell blocked `.\venv\Scripts\Activate.ps1`, and running `pip install` in a new terminal installed packages globally instead of inside `venv`.
- **Fix:** Ran `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned` and activated `.\venv\Scripts\Activate.ps1` before installing dependencies and updating `requirements.txt`.

### 4. `[Step 2 & Step 4]` DNS Resolution Issue (`DNS_PROBE_FINISHED_NXDOMAIN`)
- **Problem:** `github.com` and external model downloads failed to resolve despite an active internet connection.
- **Fix:** Switched browser Secure DNS to Cloudflare (`1.1.1.1`) and ran `ipconfig /flushdns`.

### 5. `[Step 3]` `ERR_CONNECTION_REFUSED` on `127.0.0.1:8001/docs`
- **Problem:** Docker containers were running, but the FastAPI server had not been started yet.
- **Fix:** Activated `(venv)` and started the server with `fastapi dev app/main.py --port 8001`.

### 6. `[Step 3]` `401 Unauthorized` in Swagger UI OAuth2 Login
- **Problem:** Swagger's Authorize modal sends credentials in a `username` form field, causing login failures when entering an organization name or mismatched email.
- **Fix:** Mapped `form_data.username` to email lookup in `POST /auth/login` and authenticated with the registered email (`shimran2025@gmail.com`).

### 7. `[Step 5]` Pydantic `extra_forbidden` on `.env` API Key
- **Problem:** Adding `GEMINI_API_KEY` to `.env` raised `ValidationError: Extra inputs are not permitted` at startup.
- **Fix:** Declared `GEMINI_API_KEY: str | None = None` and configured `extra="ignore"` in `app/core/config.py`.

### 8. `[Step 5]` Deprecated / Timed-Out Gemini Models, Duplicate Citations & Cold-Start Blocking
- **Problem:** Deprecated/heavy model names caused `404 NOT_FOUND` or `504 DEADLINE_EXCEEDED`, re-uploading the same PDF returned duplicate source chunks, and synchronous calls blocked the event loop.
- **Fix:** Switched to `gemini-3.5-flash-lite` with a `20000 ms` timeout on a singleton client, offloaded sync calls via `asyncio.to_thread()`, and added chunk-level deduplication in `retrieve_relevant_chunks()`.

---

## How to Run Locally

1. **Start PostgreSQL (`pgvector`) & Redis:**
   ```powershell
   docker compose up -d

2  Create & Activate Virtual Environment:

PowerShell

python -m venv venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt

3 Create .env File in Project Root:

Code snippet

DATABASE_URL=postgresql+asyncpg://rag_user:rag_password@localhost:5435/rag_db
REDIS_URL=redis://localhost:6379/0
SECRET_KEY=your_secret_key_here
GEMINI_API_KEY=your_gemini_api_key_here

4  Start the FastAPI Server:

PowerShell

fastapi dev app/main.py --port 8001

Verify & Test:

Health check: http://127.0.0.1:8001/health

Interactive API docs: http://127.0.0.1:8001/docs

---

### Step 6: Redis Caching & Sliding-Window Rate Limiting (`app/core/redis.py`, `app/api/chat.py`, `app/api/documents.py`)
- **Tenant-Isolated & Versioned Query Cache:** Caches grounded Q&A responses in Redis (`TTL = 1 hour`) keyed by `rag:cache:{org_id}:v{doc_version}:{sha256_hash}` so repeated queries bypass embedding and LLM calls (`~3460 ms` -> `~15 ms`, **220x faster** at zero token cost).
- **Automatic Cache Invalidation (`O(1)`):** Increments `rag:org_version:{org_id}` whenever a tenant uploads a new document (`POST /documents/upload`), invalidating stale answers instantly without expensive Redis `KEYS` scans.
- **Sliding-Window Rate Limiter (`ZSET`):** Enforces a `10 requests / 60 seconds` per-user limit using atomic Redis pipelines (`ZREMRANGEBYSCORE`, `ZCARD`, `ZADD`, `EXPIRE`), returning `429 Too Many Requests` with a `Retry-After` header under burst traffic.
