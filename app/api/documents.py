import asyncio
import logging

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import select, update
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

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/documents", tags=["Documents"])

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB, so one huge file cannot exhaust memory


@router.post("/upload", response_model=DocumentUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not file.filename or not file.filename.lower().endswith((".pdf", ".txt")):
        raise HTTPException(status_code=400, detail="Only .pdf and .txt files are supported")

    file_bytes = await file.read()
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large (max 10 MB)")

    # PDF parsing is CPU-bound, so it runs in a worker thread. Otherwise it would freeze the
    # event loop and block every other request while this file is being read.
    try:
        pages = await asyncio.to_thread(extract_pages_from_file, file.filename, file_bytes)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        logger.exception("Could not read uploaded file %s", file.filename)
        raise HTTPException(status_code=400, detail="Could not read this file (corrupt or unsupported)")

    if not pages:
        raise HTTPException(status_code=400, detail="No readable text found in document")

    # 1. Save the Document first with status "processing". If anything below fails we can
    #    then record status "failed" instead of losing every trace of the upload.
    doc = Document(filename=file.filename, org_id=current_user.org_id, status="processing")
    db.add(doc)
    await db.commit()
    doc_id = doc.id
    org_id = current_user.org_id

    try:
        # 2. Chunk the text (keeping page numbers) and compute 384-dim embeddings.
        #    Embedding is the slowest, most CPU-heavy step, so it also runs in a worker thread.
        chunked_items = chunk_pages(pages)
        chunk_texts = [text for _, text in chunked_items]
        embeddings = await asyncio.to_thread(generate_embeddings, chunk_texts)

        # 3. Store chunks with org_id copied onto each row, so tenant filtering needs no join.
        chunk_records = [
            DocumentChunk(
                document_id=doc_id,
                org_id=org_id,
                chunk_index=idx,
                page_number=page_num,
                content=text,
                embedding=vector,
            )
            for idx, ((page_num, text), vector) in enumerate(zip(chunked_items, embeddings))
        ]
        db.add_all(chunk_records)
        await db.execute(update(Document).where(Document.id == doc_id).values(status="completed"))
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("Ingestion failed for document %s", doc_id)
        await db.execute(update(Document).where(Document.id == doc_id).values(status="failed"))
        await db.commit()
        raise HTTPException(status_code=500, detail="Document processing failed")

    # 4. New content means old cached answers may be stale: bump this org's cache version.
    await bump_org_doc_version(org_id)

    return DocumentUploadResponse(
        document_id=doc_id,
        filename=file.filename,
        status="completed",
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
