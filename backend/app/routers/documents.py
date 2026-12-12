"""Document upload and RAG listing endpoints (store-isolated)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from app.auth.dependencies import get_current_user
from app.models import User
from app.rag.chunker import chunk_text
from app.rag.document_loader import load_document_text
from app.rag.vector_store import add_document_chunks, list_store_documents

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    supplier_id: str | None = Form(default=None),
    current_user: User = Depends(get_current_user),
):
    """Upload a PDF/DOCX/TXT document into the authenticated store's isolated FAISS index."""
    if not file.filename:
        raise HTTPException(status_code=422, detail="Missing filename")

    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=422, detail="Uploaded file is empty")

    try:
        text = load_document_text(file.filename, raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    chunks = chunk_text(text, chunk_tokens=512, overlap_tokens=50)
    if not chunks:
        raise HTTPException(status_code=422, detail="No extractable text found in document")

    res = add_document_chunks(
        store_id=str(current_user.store_id),
        chunks=chunks,
        supplier_id=supplier_id,
        filename=file.filename,
    )
    return {
        "doc_id": res["doc_id"],
        "filename": file.filename,
        "store_id": str(current_user.store_id),
        "chunks_added": res["chunks_added"],
    }


@router.get("")
def list_documents(current_user: User = Depends(get_current_user)):
    docs = list_store_documents(str(current_user.store_id))
    return {"store_id": str(current_user.store_id), "documents": docs}
