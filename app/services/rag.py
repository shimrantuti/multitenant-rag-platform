from uuid import UUID
from google import genai
from google.genai import types
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.document import Document, DocumentChunk
from app.services.ingestion import embedding_model


async def retrieve_relevant_chunks(
    question: str,
    org_id: UUID,
    db: AsyncSession,
    top_k: int = 3,
):
    query_vector = embedding_model.encode(question, convert_to_numpy=True).tolist()

    stmt = (
        select(DocumentChunk, Document.filename)
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(DocumentChunk.org_id == org_id)
        .order_by(DocumentChunk.embedding.cosine_distance(query_vector))
        .limit(top_k)
    )
    result = await db.execute(stmt)
    return result.all()


def generate_grounded_answer(question: str, contexts: list[str]) -> str:
    if not contexts:
        return "I could not find any relevant information in your organization's uploaded documents."

    joined_context = "\n\n---\n\n".join(contexts)

    if not settings.GEMINI_API_KEY:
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
        client = genai.Client(api_key=settings.GEMINI_API_KEY.strip())
        response = client.models.generate_content(
            model="gemini-3.8-flash",
            contents=prompt,
            config=types.GenerateContentConfig(
                max_output_tokens=512,
                temperature=0.2,
            ),
        )
        return (response.text or "").strip() or "No answer generated."
    except Exception as e:
        return (
            f"[Fallback Mode - {type(e).__name__}: {e}] "
            f"Top matching excerpt from your document:\n\n{contexts[0]}"
        )
