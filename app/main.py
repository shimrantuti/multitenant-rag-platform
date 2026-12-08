from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import redis_client
from app.db.session import get_db, engine
from app.db.base import Base
from app.models import tenant, document
from app.api.auth import router as auth_router
from app.api.documents import router as documents_router
from app.api.chat import router as chat_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
    yield
    await redis_client.aclose()


app = FastAPI(title="Multi-Tenant RAG Platform", lifespan=lifespan)

# The frontend is served by this same app, so it is same-origin and needs no CORS at all.
# This list only matters if you later host a separate frontend: add its exact URL here.
# We use Bearer tokens (not cookies), so allow_credentials stays False; "*" together with
# credentials is both invalid in browsers and unsafe.
ALLOWED_ORIGINS = ["http://127.0.0.1:8001", "http://localhost:8001"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(auth_router)
app.include_router(documents_router)
app.include_router(chat_router)
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/", include_in_schema=False)
async def serve_frontend():
    return FileResponse("static/index.html")


@app.get("/health")
async def health_check(db: AsyncSession = Depends(get_db)):
    await db.execute(text("SELECT 1"))
    redis_ok = await redis_client.ping()
    return {
        "status": "healthy",
        "database": "connected",
        "redis": "connected" if redis_ok else "disconnected",
    }
