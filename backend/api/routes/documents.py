"""
Financial Document Memory API Routes.

All endpoints now require a valid session token (see
backend/api/middleware/auth.py::get_current_user). The user_id used for
every database read/write is taken from that verified token, never from
a client-supplied query parameter. Uploads are validated for size and
content type via backend.api.upload_validation before any OCR/parsing
is attempted.
"""

import logging
from datetime import timezone
from typing import Any

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)

from backend.api.middleware.auth import get_current_user
from backend.api.upload_validation import ALLOWED_DOCUMENT_CONTENT_TYPES, validate_upload
from backend.database.connection import get_db
from backend.observability.metrics import OCR_UPLOADS_TOTAL, UPLOADS_TOTAL
from backend.services.document_storage import DocumentStorageService
from backend.services.financial_document_manager import FinancialDocumentManager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])


@router.post("/upload", response_model=dict[str, Any])
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    current_user: dict[str, Any] = Depends(get_current_user),
    db=Depends(get_db),
) -> dict[str, Any]:
    """
    Upload a financial document (bill, receipt, CSV, etc.).

    Returns:
        {
            "status": "success" | "error",
            "file_id": unique file identifier,
            "document_type": detected type,
            "extracted": extracted data,
            "chunks": number of semantic chunks,
            "error": error message if failed
        }
    """
    user_id = current_user["user_id"]

    try:
        content = await file.read()

        # Validate size + content type BEFORE any OCR/parsing work happens.
        # Raises HTTPException(413) for oversized files, HTTPException(415)
        # for disallowed types — both handled by the except block below.
        validate_upload(file, content, ALLOWED_DOCUMENT_CONTENT_TYPES)

        manager = FinancialDocumentManager(db, getattr(request.app.state, "weaviate", None))
        result = await manager.upload_financial_document(
            user_id=user_id,
            filename=file.filename or "unknown",
            file_content=content,
        )

        if result["status"] == "duplicate":
            UPLOADS_TOTAL.labels(route="documents.upload", status="duplicate").inc()
            OCR_UPLOADS_TOTAL.labels(
                source="documents",
                document_type=result.get("document_type", "unknown"),
                status="duplicate",
            ).inc()
            raise HTTPException(status_code=409, detail=result.get("message", "already uploaded bill"))

        if result["status"] != "success":
            UPLOADS_TOTAL.labels(route="documents.upload", status="failure").inc()
            OCR_UPLOADS_TOTAL.labels(
                source="documents",
                document_type=result.get("document_type", "unknown"),
                status="failure",
            ).inc()
            raise HTTPException(status_code=400, detail=result.get("error", "Upload failed"))

        UPLOADS_TOTAL.labels(route="documents.upload", status="success").inc()
        OCR_UPLOADS_TOTAL.labels(
            source="documents",
            document_type=result.get("document_type", "unknown"),
            status="success",
        ).inc()

        logger.info(
            f"Document uploaded: user={user_id}, file_id={result['file_id']}, "
            f"type={result['document_type']}"
        )

        return result

    except HTTPException as http_exc:
        UPLOADS_TOTAL.labels(route="documents.upload", status="failure").inc()
        raise http_exc
    except Exception as exc:
        UPLOADS_TOTAL.labels(route="documents.upload", status="failure").inc()
        OCR_UPLOADS_TOTAL.labels(
            source="documents",
            document_type="unknown",
            status="failure",
        ).inc()
        logger.exception("Document upload failed for user %s", user_id)
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/list", response_model=list[dict[str, Any]])
async def list_documents(
    current_user: dict[str, Any] = Depends(get_current_user),
    document_type: str = Query(None, description="Filter by document type (bill, invoice, expense_sheet, etc.)"),
    db=Depends(get_db),
) -> list[dict[str, Any]]:
    """List all uploaded financial documents for a user."""
    user_id = current_user["user_id"]

    try:
        sql = """
            SELECT id, file_id, original_filename, document_type, file_format,
                   file_size_bytes, upload_timestamp, ocr_status, extracted_data
            FROM financial_documents
            WHERE user_id = $1
        """
        params = [user_id]

        if document_type:
            sql += " AND document_type = $2"
            params.append(document_type)

        sql += " ORDER BY upload_timestamp DESC"

        rows = await db.fetch_all(sql, *params)

        documents = [
            {
                "file_id": row["file_id"],
                "filename": row["original_filename"],
                "document_type": row["document_type"],
                "file_format": row["file_format"],
                "file_size_bytes": row["file_size_bytes"],
                "upload_timestamp": row["upload_timestamp"].isoformat() if row["upload_timestamp"] else None,
                "ocr_status": row["ocr_status"],
                "extracted_data": row["extracted_data"],
            }
            for row in rows
        ]

        logger.info(f"Listed {len(documents)} documents for user {user_id}")
        return documents

    except Exception as exc:
        logger.error(f"Failed to list documents for user {user_id}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/search", response_model=list[dict[str, Any]])
async def search_documents(
    current_user: dict[str, Any] = Depends(get_current_user),
    q: str = Query(..., description="Search query (e.g., 'Apollo Pharmacy', 'medicine', 'April')"),
    merchant: str = Query(None, description="Filter by merchant name"),
    category: str = Query(None, description="Filter by category (medical, groceries, etc.)"),
    limit: int = Query(5, ge=1, le=50),
    db=Depends(get_db),
) -> list[dict[str, Any]]:
    """Search financial document chunks with semantic matching."""
    user_id = current_user["user_id"]

    if not q or len(q.strip()) < 2:
        raise HTTPException(status_code=400, detail="Search query must be at least 2 characters")

    try:
        from backend.services.retriever import retrieve_financial_documents

        filters = {}
        if merchant:
            filters["merchant"] = merchant
        if category:
            filters["category"] = category

        results = await retrieve_financial_documents(
            db=db,
            query=q,
            user_id=user_id,
            top_k=limit,
            filters=filters if filters else None,
        )

        logger.info(f"Found {len(results)} documents for user {user_id} (query: {q})")

        return results

    except Exception as exc:
        logger.error(f"Document search failed for user {user_id}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/history", response_model=dict[str, Any])
async def get_document_history(
    current_user: dict[str, Any] = Depends(get_current_user),
    document_type: str = Query(None, description="Filter by type"),
    days: int = Query(30, ge=1, le=365, description="Days of history to retrieve"),
    db=Depends(get_db),
) -> dict[str, Any]:
    """Get aggregated document history and statistics for a user."""
    user_id = current_user["user_id"]

    try:
        from datetime import datetime, timedelta

        cutoff_date = datetime.now(timezone.utc) - timedelta(days=days)

        sql = """
            SELECT
                COUNT(*) as total_count,
                COUNT(DISTINCT document_type) as type_count,
                document_type
            FROM financial_documents
            WHERE user_id = $1 AND upload_timestamp >= $2
        """
        params = [user_id, cutoff_date]

        if document_type:
            sql += " AND document_type = $3"
            params.append(document_type)

        sql += " GROUP BY document_type ORDER BY COUNT(*) DESC"

        doc_rows = await db.fetch_all(sql, *params)

        stats_by_type = {row["document_type"]: row["total_count"] for row in doc_rows}
        total_documents = sum(stats_by_type.values())

        latest_sql = """
            SELECT file_id, original_filename, document_type, upload_timestamp, extracted_data
            FROM financial_documents
            WHERE user_id = $1 AND upload_timestamp >= $2
            ORDER BY upload_timestamp DESC
            LIMIT 10
        """
        latest_rows = await db.fetch_all(latest_sql, user_id, cutoff_date)

        latest_documents = [
            {
                "file_id": row["file_id"],
                "filename": row["original_filename"],
                "document_type": row["document_type"],
                "upload_timestamp": row["upload_timestamp"].isoformat() if row["upload_timestamp"] else None,
                "extracted_merchant": row["extracted_data"].get("merchant") if row["extracted_data"] else None,
            }
            for row in latest_rows
        ]

        logger.info(f"Retrieved document history for user {user_id}: {total_documents} docs")

        return {
            "total_documents": total_documents,
            "by_type": stats_by_type,
            "latest_documents": latest_documents,
            "history_days": days,
        }

    except Exception as exc:
        logger.error(f"Failed to get document history for user {user_id}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/merchants", response_model=list[str])
async def get_merchants(
    current_user: dict[str, Any] = Depends(get_current_user),
    db=Depends(get_db),
) -> list[str]:
    """Get list of unique merchants from all uploaded documents."""
    user_id = current_user["user_id"]

    try:
        sql = """
            SELECT DISTINCT
                extracted_data->>'merchant' as merchant
            FROM financial_documents
            WHERE user_id = $1
                AND extracted_data IS NOT NULL
                AND extracted_data->>'merchant' IS NOT NULL
            ORDER BY merchant
        """

        rows = await db.fetch_all(sql, user_id)
        merchants = [row["merchant"] for row in rows if row["merchant"]]

        logger.info(f"Retrieved {len(merchants)} merchants for user {user_id}")
        return merchants

    except Exception as exc:
        logger.error(f"Failed to get merchants for user {user_id}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/categories", response_model=list[str])
async def get_categories(
    current_user: dict[str, Any] = Depends(get_current_user),
    db=Depends(get_db),
) -> list[str]:
    """Get list of unique expense categories from all uploaded documents."""
    user_id = current_user["user_id"]

    try:
        sql = """
            SELECT DISTINCT
                extracted_data->>'category' as category
            FROM financial_documents
            WHERE user_id = $1
                AND extracted_data IS NOT NULL
                AND extracted_data->>'category' IS NOT NULL
            ORDER BY category
        """

        rows = await db.fetch_all(sql, user_id)
        categories = [row["category"] for row in rows if row["category"]]

        logger.info(f"Retrieved {len(categories)} categories for user {user_id}")
        return categories

    except Exception as exc:
        logger.error(f"Failed to get categories for user {user_id}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/{file_id}/file", summary="Retrieve original document file bytes")
async def get_document_file(
    file_id: str = Path(..., description="Unique file ID of the uploaded document"),
    current_user: dict[str, Any] = Depends(get_current_user),
    db=Depends(get_db),
) -> Response:
    """Stream original uploaded bill file (PDF, PNG, JPG) with proper Content-Type."""
    user_id = current_user["user_id"]

    # 1. Verify ownership from financial_documents or expenses table
    doc_row = await db.fetch_one(
        "SELECT user_id, original_filename, file_format FROM financial_documents WHERE file_id = $1",
        file_id,
    )
    filename = "document"
    file_fmt = "png"

    if doc_row:
        if str(doc_row["user_id"]) != str(user_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You may only access your own resources.",
            )
        filename = doc_row["original_filename"] or filename
        file_fmt = (doc_row["file_format"] or "png").lower()
    else:
        exp_row = await db.fetch_one(
            "SELECT user_id, raw_data FROM expenses WHERE id::text = $1",
            file_id,
        )
        if not exp_row:
            raise HTTPException(status_code=404, detail="Document not found")
        if str(exp_row["user_id"]) != str(user_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You may only access your own resources.",
            )
        raw_data = exp_row["raw_data"] or {}
        filename = raw_data.get("filename", filename)
        file_fmt = (raw_data.get("file_format") or filename.split(".")[-1] or "png").lower()

    # 2. Retrieve bytes from storage
    storage = DocumentStorageService()
    content = storage.retrieve_document(user_id=user_id, file_id=file_id)
    if not content:
        raise HTTPException(status_code=404, detail="File content not found on disk")

    # 3. Determine MIME type
    mime_types = {
        "pdf": "application/pdf",
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "csv": "text/csv",
        "txt": "text/plain",
    }
    media_type = mime_types.get(file_fmt, "application/octet-stream")

    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    file_id: str = Path(..., description="Unique file ID of the uploaded document"),
    current_user: dict[str, Any] = Depends(get_current_user),
    db=Depends(get_db),
) -> None:
    """Delete an uploaded financial document and its associated semantic chunks."""
    user_id = current_user["user_id"]

    try:
        row = await db.fetch_one(
            "SELECT id FROM financial_documents WHERE user_id = $1 AND file_id = $2",
            user_id,
            file_id,
        )
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")

        storage = DocumentStorageService()
        storage.delete_document(user_id=user_id, file_id=file_id)

        await db.execute("DELETE FROM financial_documents WHERE id = $1", row["id"])

        logger.info(f"Deleted financial document user={user_id} file_id={file_id}")
        return None

    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to delete document for user {user_id}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.patch("/{file_id}", response_model=dict[str, Any])
async def update_document(
    file_id: str = Path(..., description="Unique file ID of the uploaded document"),
    current_user: dict[str, Any] = Depends(get_current_user),
    extracted_data: dict[str, Any] | None = Body(None, description="Corrected or updated extracted metadata"),
    db=Depends(get_db),
) -> dict[str, Any]:
    """Update extracted metadata for an uploaded financial document."""
    user_id = current_user["user_id"]

    if extracted_data is None:
        raise HTTPException(status_code=400, detail="extracted_data is required")

    try:
        row = await db.fetch_one(
            "SELECT id FROM financial_documents WHERE user_id = $1 AND file_id = $2",
            user_id,
            file_id,
        )
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")

        await db.execute(
            "UPDATE financial_documents SET extracted_data = $1, updated_at = NOW() WHERE id = $2",
            extracted_data,
            row["id"],
        )

        updated_row = await db.fetch_one(
            "SELECT file_id, original_filename, document_type, file_format, file_size_bytes, upload_timestamp, ocr_status, extracted_data FROM financial_documents WHERE id = $1",
            row["id"],
        )

        logger.info(f"Updated extracted metadata for user={user_id} file_id={file_id}")
        return {
            "file_id": updated_row["file_id"],
            "filename": updated_row["original_filename"],
            "document_type": updated_row["document_type"],
            "file_format": updated_row["file_format"],
            "file_size_bytes": updated_row["file_size_bytes"],
            "upload_timestamp": updated_row["upload_timestamp"].isoformat() if updated_row["upload_timestamp"] else None,
            "ocr_status": updated_row["ocr_status"],
            "extracted_data": updated_row["extracted_data"],
        }

    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to update document for user {user_id}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))
