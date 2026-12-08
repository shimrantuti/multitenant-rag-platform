import time
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.redis import (
    build_rag_cache_key,
    enforce_sliding_window_rate_limit,
    get_cached_rag_response,
    get_org_doc_version,
    set_cached_rag_response,
)
from app.db.session import get_db
from app.models.tenant import User
from app.schemas.chat import AskRequest, AskResponse, SourceCitation
from app.services.rag import generate_grounded_answer, retrieve_relevant_chunks

router = APIRouter(prefix="/chat", tags=["RAG Q&A"])


@router.post("/ask", response_model=AskResponse)
async def ask_question(
    payload: AskRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    start_time = time.perf_counter()

    # 1. Sliding-window rate limit check (10 req / 60s)
    await enforce_sliding_window_rate_limit(current_user.org_id, current_user.id)

    # 2. Tenant-isolated + versioned Redis cache lookup
    doc_version = await get_org_doc_version(current_user.org_id)
    cache_key = build_rag_cache_key(
        org_id=current_user.org_id,
        doc_version=doc_version,
        question=payload.question,
        top_k=payload.top_k,
    )

    cached_data = await get_cached_rag_response(cache_key)
    if cached_data:
        latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
        return AskResponse(
            question=cached_data["question"],
            answer=cached_data["answer"],
            cached=True,
            latency_ms=latency_ms,
            sources=[SourceCitation(**src) for src in cached_data["sources"]],
        )

    # 3. Cache miss -> run vector search + Gemini generation
    matches = await retrieve_relevant_chunks(
        question=payload.question,
        org_id=current_user.org_id,
        db=db,
        top_k=payload.top_k,
    )

    contexts = [chunk.content for chunk, _ in matches]
    answer = await generate_grounded_answer(payload.question, contexts)

    sources = [
        SourceCitation(
            document_id=chunk.document_id,
            filename=filename,
            page_number=chunk.page_number,
            chunk_index=chunk.chunk_index,
            snippet=chunk.content[:150] + "...",
        )
        for chunk, filename in matches
    ]

    # 4. Save clean (non-fallback) answers in Redis cache
    if not answer.startswith("[Fallback Mode"):
        await set_cached_rag_response(
            cache_key,
            {
                "question": payload.question,
                "answer": answer,
                "sources": [s.model_dump(mode="json") for s in sources],
            },
        )

    latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
    return AskResponse(
        question=payload.question,
        answer=answer,
        cached=False,
        latency_ms=latency_ms,
        sources=sources,
    )
