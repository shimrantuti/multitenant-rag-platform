import time
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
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

    matches = await retrieve_relevant_chunks(
        question=payload.question,
        org_id=current_user.org_id,
        db=db,
        top_k=payload.top_k,
    )

    contexts = [chunk.content for chunk, _ in matches]
    answer = await generate_grounded_answer(payload.question, contexts)

    latency_ms = round((time.perf_counter() - start_time) * 1000, 2)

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

    return AskResponse(
        question=payload.question,
        answer=answer,
        latency_ms=latency_ms,
        sources=sources,
    )
