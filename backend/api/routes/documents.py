"""Financial Document Memory API Routes."""

import logging
from typing import Any, Dict, List
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Query, UploadFile, HTTPException, Request, Body, Path, status

from backend.database.connection import get_db
from backend.observability.metrics import OCR_UPLOADS_TOTAL, UPLOADS_TOTAL
from backend.services.document_storage import DocumentStorageService
from backend.services.financial_document_manager import FinancialDocumentManager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])


@router.post("/upload", response_model=Dict[str, Any])
async def upload_document(
    request: Request,
    user_id: str = Query(..., min_length=1, description="User ID for document isolation"),
    file: UploadFile = File(...),
    db=Depends(get_db),
) -> Dict[str, Any]:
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
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")

    try:
        # Read file content
        content = await file.read()

        if not content:
            UPLOADS_TOTAL.labels(route="documents.upload", status="failure").inc()
            raise HTTPException(status_code=400, detail="File is empty")

        if len(content) > 100 * 1024 * 1024:
            UPLOADS_TOTAL.labels(route="documents.upload", status="failure").inc()
            raise HTTPException(status_code=413, detail="File exceeds 100MB limit")

        # Process document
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

    except HTTPException:
        raise
    except Exception as exc:
        UPLOADS_TOTAL.labels(route="documents.upload", status="failure").inc()
        OCR_UPLOADS_TOTAL.labels(
            source="documents",
            document_type="unknown",
            status="failure",
        ).inc()
        logger.exception("Document upload failed for user %s", user_id)
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/list", response_model=List[Dict[str, Any]])
async def list_documents(
    user_id: str = Query(..., min_length=1, description="User ID"),
    document_type: str = Query(None, description="Filter by document type (bill, invoice, expense_sheet, etc.)"),
    db=Depends(get_db),
) -> List[Dict[str, Any]]:
    """
    List all uploaded financial documents for a user.

    Returns:
        List of document metadata with upload timestamps.
    """
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")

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


@router.get("/search", response_model=List[Dict[str, Any]])
async def search_documents(
    user_id: str = Query(..., min_length=1, description="User ID"),
    q: str = Query(..., description="Search query (e.g., 'Apollo Pharmacy', 'medicine', 'April')"),
    merchant: str = Query(None, description="Filter by merchant name"),
    category: str = Query(None, description="Filter by category (medical, groceries, etc.)"),
    limit: int = Query(5, ge=1, le=50),
    db=Depends(get_db),
) -> List[Dict[str, Any]]:
    """
    Search financial document chunks with semantic matching.

    Returns:
        List of relevant document chunks with metadata and relevance scores.
    """
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")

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


@router.get("/history", response_model=Dict[str, Any])
async def get_document_history(
    user_id: str = Query(..., min_length=1, description="User ID"),
    document_type: str = Query(None, description="Filter by type"),
    days: int = Query(30, ge=1, le=365, description="Days of history to retrieve"),
    db=Depends(get_db),
) -> Dict[str, Any]:
    """
    Get aggregated document history and statistics for a user.

    Returns:
        {
            "total_documents": count,
            "by_type": {type: count, ...},
            "by_merchant": {merchant: count, ...},
            "by_category": {category: total_amount, ...},
            "latest_documents": [...]
        }
    """
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")

    try:
        from datetime import datetime, timedelta, timezone

        cutoff_date = datetime.now(timezone.utc) - timedelta(days=days)

        # Get document statistics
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

        # Get latest documents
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


@router.get("/merchants", response_model=List[str])
async def get_merchants(
    user_id: str = Query(..., min_length=1, description="User ID"),
    db=Depends(get_db),
) -> List[str]:
    """
    Get list of unique merchants from all uploaded documents.

    Returns:
        List of merchant names sorted by frequency.
    """
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")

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


@router.get("/categories", response_model=List[str])
async def get_categories(
    user_id: str = Query(..., min_length=1, description="User ID"),
    db=Depends(get_db),
) -> List[str]:
    """
    Get list of unique expense categories from all uploaded documents.

    Returns:
        List of categories.
    """
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")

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


@router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    file_id: str = Path(..., description="Unique file ID of the uploaded document"),
    user_id: str = Query(..., min_length=1, description="User ID"),
    db=Depends(get_db),
) -> None:
    """Delete an uploaded financial document and its associated semantic chunks."""
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")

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


@router.patch("/{file_id}", response_model=Dict[str, Any])
async def update_document(
    file_id: str = Path(..., description="Unique file ID of the uploaded document"),
    user_id: str = Query(..., min_length=1, description="User ID"),
    extracted_data: Dict[str, Any] | None = Body(None, description="Corrected or updated extracted metadata"),
    db=Depends(get_db),
) -> Dict[str, Any]:
    """Update extracted metadata for an uploaded financial document."""
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")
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
