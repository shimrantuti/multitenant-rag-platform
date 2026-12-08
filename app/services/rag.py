import asyncio
import logging
from uuid import UUID
from google import genai
from google.genai import types
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.document import Document, DocumentChunk
from app.services.ingestion import embedding_model

logger = logging.getLogger(__name__)

_gemini_client = (
    genai.Client(
        api_key=settings.GEMINI_API_KEY.strip(),
        http_options=types.HttpOptions(timeout=20000),  # 20-second hard timeout
    )
    if settings.GEMINI_API_KEY
    else None
)


async def retrieve_relevant_chunks(
    question: str,
    org_id: UUID,
    db: AsyncSession,
    top_k: int = 3,
):
    query_vector = await asyncio.to_thread(
        lambda: embedding_model.encode(question, convert_to_numpy=True).tolist()
    )

    stmt = (
        select(DocumentChunk, Document.filename)
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(DocumentChunk.org_id == org_id)
        .order_by(DocumentChunk.embedding.cosine_distance(query_vector))
        .limit(top_k * 3)
    )
    result = await db.execute(stmt)
    rows = result.all()

    # Deduplicate identical chunks (in case the same PDF was uploaded multiple times)
    unique_matches = []
    seen_texts = set()
    for chunk, filename in rows:
        normalized_text = chunk.content.strip()
        if normalized_text not in seen_texts:
            seen_texts.add(normalized_text)
            unique_matches.append((chunk, filename))
        if len(unique_matches) == top_k:
            break

    return unique_matches


def _call_gemini_sync(question: str, contexts: list[str]) -> str:
    if not contexts:
        return "I could not find any relevant information in your organization's uploaded documents."

    joined_context = "\n\n---\n\n".join(contexts)

    if not _gemini_client:
        return (
            "[Fallback Mode - GEMINI_API_KEY not set] Top matching excerpt from your document:\n\n"
            + contexts[0]
        )

    prompt = f"""You are a helpful enterprise assistant. Answer the user's question ONLY using the provided context below.
If the answer is not present in the context, reply exactly: "I cannot find the answer in the uploaded documents."
Do not make up any facts outside the context.

Context:
{joined_context}

Question: {question}
Answer:"""

    try:
        response = _gemini_client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(
                max_output_tokens=512,
                temperature=0.2,
            ),
        )
        return (response.text or "").strip() or "No answer generated."
    except Exception:
        # Log the real error on the server only; do not send exception text to the client.
        logger.exception("Gemini call failed, returning fallback excerpt")
        return (
            "[Fallback Mode - LLM unavailable] "
            f"Top matching excerpt from your document:\n\n{contexts[0]}"
        )


async def generate_grounded_answer(question: str, contexts: list[str]) -> str:
    return await asyncio.to_thread(_call_gemini_sync, question, contexts)
