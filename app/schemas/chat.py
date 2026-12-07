from uuid import UUID
from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=1000, description="User question")
    top_k: int = Field(default=3, ge=1, le=5, description="Number of chunks to retrieve (1-5)")


class SourceCitation(BaseModel):
    document_id: UUID
    filename: str
    page_number: int | None
    chunk_index: int
    snippet: str


class AskResponse(BaseModel):
    question: str
    answer: str
    cached: bool = False
    latency_ms: float
    sources: list[SourceCitation]
