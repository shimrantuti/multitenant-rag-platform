from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from app.db.session import get_db, engine
from app.db.base import Base
from app.models import tenant, document  # Models ko import karna zaroori hai taaki Base unhe pehchane

@asynccontextmanager
async def lifespan(app: FastAPI):
    # App start hote hi pgvector extension on karega aur saari tables banayega
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
    yield

app = FastAPI(title="Multi-Tenant RAG Platform", lifespan=lifespan)

@app.get("/health")
async def health_check(db: AsyncSession = Depends(get_db)):
    await db.execute(text("SELECT 1"))
    return {"status": "healthy", "database": "connected"}