@'
# Multi-Tenant RAG Backend Platform

A document Q&A backend built with FastAPI, Async SQLAlchemy, PostgreSQL (`pgvector`), Redis, and Docker. Multiple companies (tenants) can use this system safely with their own separate data.

## Progress & Architecture So Far

- **Docker Setup (`docker-compose.yml`):** Runs PostgreSQL 16 (with `pgvector` for AI vector search) and Redis 7 inside Docker containers so they work the same way on any machine.
- **Database Connection (`app/db/`):** Uses `asyncpg` so the server can handle multiple requests smoothly without waiting or blocking.
- **Database Tables (`app/models/`):**
  - `organizations` & `users`: Stores companies and users with unique UUIDs, roles (`admin`, `member`), and `org_id` to keep every company's data completely separate.
  - `documents` & `document_chunks`: Tracks uploaded files (`pending` -> `completed`) and stores text chunks with `page_number` and `384`-dimension vectors for semantic search.
- **Login & Security (`app/api/auth.py`, `app/core/security.py`):**
  - Built signup (`POST /auth/signup`), login (`POST /auth/login`), and profile (`GET /auth/me`) APIs using `bcrypt` password hashing and `JWT` tokens.
  - Whenever a user makes a request, the backend automatically checks their token and finds their `org_id` so they can only access their own company's files.
- **Document Upload & AI Embeddings (`app/services/ingestion.py`, `app/api/documents.py`):**
  - Reads text page-by-page from `.pdf` and `.txt` files using `pypdf` and keeps track of the exact page number.
  - Breaks long text into smaller 500-character pieces (chunks) with a 50-character overlap so sentences don't get cut off mid-meaning.
  - Converts each chunk into a 384-number vector (`all-MiniLM-L6-v2`) and saves it in PostgreSQL with `org_id` so the AI can search by meaning later.
- **Health Check (`app/main.py`):** Automatically enables `pgvector` and creates database tables when the server starts, with a `GET /health` API to check if the database is connected.

## Errors Faced & How I Fixed Them

### 1. Port Conflicts (`5432`, `5433`, and `8000`)
- **Problem:** Port `8000` opened an old Django page, port `5432` gave a database password error, and Docker failed on port `5433` saying port is already allocated.
- **Reason:** Other local services (Django on `8000` and local PostgreSQL on `5432` and `5433`) were already using those ports on my laptop.
- **Fix:** Changed the Docker PostgreSQL port to `5435:5432` in `docker-compose.yml`, updated `.env` to use `5435`, and ran FastAPI on port `8001`.

### 2. Docker Database Password Not Updating
- **Problem:** Even after changing the username and password in `docker-compose.yml`, PostgreSQL kept rejecting the login.
- **Reason:** Docker only sets the username and password the very first time a database volume is created. On restart, it keeps the old volume data.
- **Fix:** Ran `docker compose down -v` to remove the old volume, and then ran `docker compose up -d` to start fresh with the new credentials.

### 3. Windows PowerShell Script Block
- **Problem:** Windows PowerShell blocked activating the Python virtual environment (`.\venv\Scripts\Activate.ps1`) due to security policy rules.
- **Fix:** Allowed scripts for the current terminal window using `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned` before activating `venv`.

### 4. GitHub Not Opening (`DNS_PROBE_FINISHED_NXDOMAIN`)
- **Problem:** `github.com` failed to load in Chrome even though my internet connection was working properly.
- **Reason:** My local Wi-Fi/ISP DNS failed to find the IP address for `github.com`.
- **Fix:** Switched Chrome's Secure DNS setting to Cloudflare (`1.1.1.1`) and flushed the Windows DNS cache using `ipconfig /flushdns`.

### 5. `ERR_CONNECTION_REFUSED` on `127.0.0.1:8001/docs`
- **Problem:** The browser couldn't reach `127.0.0.1:8001/docs` even though Docker Desktop showed PostgreSQL and Redis were running.
- **Reason:** Docker only runs the database and Redis; the FastAPI server itself wasn't started yet in the terminal.
- **Fix:** Activated `(venv)` and started the server manually with `fastapi dev app/main.py --port 8001`.

### 6. `401 Unauthorized` During Swagger UI Login
- **Problem:** Clicking `Authorize` in Swagger UI kept failing with `Auth Error: Unauthorized`.
- **Reason:** Swagger's login popup calls the field `username`, so typing an organization name or a slightly different email (`shimrantuti2025@gmail.com` instead of the registered `shimran2025@gmail.com`) failed login.
- **Fix:** Entered the exact email I signed up with (`shimran2025@gmail.com`) in the `username` box and left `client_id` and `client_secret` blank.

## How to Run This Project Locally

1. **Start PostgreSQL (`pgvector`) & Redis:**
   ```powershell
   docker compose up -d```

2  Create & Activate Virtual Environment:

      PowerShell
      python -m venv venv
      .\venv\Scripts\Activate.ps1
      pip install -r requirements.txt

3  Create .env File:
    
    Code snippet
    DATABASE_URL=postgresql+asyncpg://rag_user:rag_password@localhost:5435/rag_db
    REDIS_URL=redis://localhost:6379/0
    SECRET_KEY=your_secret_key_here
    Start the FastAPI Server:

4  PowerShell

    fastapi dev app/main.py --port 8001


Open [http://127.0.0.1:8001/health](http://127.0.0.1:8001/health) to check database connection, and [http://127.0.0.1:8001/docs](http://127.0.0.1:8001/docs) to test APIs.    