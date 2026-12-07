from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.redis import bump_org_doc_version
from app.db.session import get_db
from app.models.document import Document, DocumentChunk
from app.models.tenant import User
from app.schemas.document import DocumentUploadResponse
from app.services.ingestion import (
    chunk_pages,
    extract_pages_from_file,
    generate_embeddings,
)

router = APIRouter(prefix="/documents", tags=["Documents"])


@router.post("/upload", response_model=DocumentUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not file.filename or not file.filename.lower().endswith((".pdf", ".txt")):
        raise HTTPException(status_code=400, detail="Only .pdf and .txt files are supported")

    file_bytes = await file.read()
    try:
        pages = extract_pages_from_file(file.filename, file_bytes)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not pages:
        raise HTTPException(status_code=400, detail="No readable text found in document")

    # 1. Create Document record scoped to current user's organization
    doc = Document(
        filename=file.filename,
        org_id=current_user.org_id,
        status="processing",
    )
    db.add(doc)
    await db.flush()

    # 2. Chunk text (keeping page numbers) & compute 384-dim embeddings
    chunked_items = chunk_pages(pages)
    chunk_texts = [text for _, text in chunked_items]
    embeddings = generate_embeddings(chunk_texts)

    # 3. Store chunks with denormalized org_id for strict tenant isolation
    chunk_records = [
        DocumentChunk(
            document_id=doc.id,
            org_id=current_user.org_id,
            chunk_index=idx,
            page_number=page_num,
            content=text,
            embedding=vector,
        )
        for idx, ((page_num, text), vector) in enumerate(zip(chunked_items, embeddings))
    ]
    db.add_all(chunk_records)

    doc.status = "completed"
    await db.commit()

    # 4. Invalidate previous Redis Q&A cache entries for this organization
    await bump_org_doc_version(current_user.org_id)

    return DocumentUploadResponse(
        document_id=doc.id,
        filename=doc.filename,
        status=doc.status,
        chunks_created=len(chunk_records),
    )


@router.get("/")
async def list_documents(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Document).where(Document.org_id == current_user.org_id)
    )
    docs = result.scalars().all()
    return [
        {
            "id": str(d.id),
            "filename": d.filename,
            "status": d.status,
            "created_at": d.created_at,
        }
        for d in docs
    ]
