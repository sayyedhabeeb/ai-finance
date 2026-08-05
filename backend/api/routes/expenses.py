"""
API Routes - Expense endpoints.

All endpoints now require a valid session token (see
backend/api/middleware/auth.py::get_current_user). The user_id used for
every database read/write is taken from that verified token, never from
a client-supplied query/form/body value. Upload routes (multipart forms)
still carry a user_id field for backward compatibility, but it's checked
against the authenticated user and rejected with 403 if it doesn't match.
"""

import logging
from typing import Any

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile, status

from backend.api.middleware.auth import get_current_user
from backend.api.upload_validation import (
    ALLOWED_DOCUMENT_CONTENT_TYPES,
    ALLOWED_SPREADSHEET_CONTENT_TYPES,
    validate_upload,
)
from backend.models.expense import ExpenseCreate
from backend.observability.metrics import OCR_UPLOADS_TOTAL, UPLOADS_TOTAL
from backend.services.expense_service import ExpenseService
from backend.services.financial_document_manager import FinancialDocumentManager

router = APIRouter(prefix="/api/v1/expenses", tags=["expenses"])
logger = logging.getLogger(__name__)

async def _get_expense_service(request: Request):
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return ExpenseService(db)


def _verify_ownership(current_user: dict[str, Any], requested_user_id: str) -> str:
    """Ensure the authenticated user only ever acts on their own data."""
    authenticated_user_id = current_user["user_id"]
    if requested_user_id != authenticated_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You may only access your own resources.",
        )
    return authenticated_user_id


@router.get("/", response_model=list[dict[str, Any]])
async def get_expenses(
    current_user: dict[str, Any] = Depends(get_current_user),
    service: ExpenseService = Depends(_get_expense_service),
):
    return await service.get_expenses(current_user["user_id"])

@router.get("/summary", summary="Get expense summary and insights")
async def get_expense_summary(
    current_user: dict[str, Any] = Depends(get_current_user),
    service: ExpenseService = Depends(_get_expense_service),
):
    return await service.get_expense_summary(current_user["user_id"])

@router.get("/uploaded-bills", summary="List uploaded bill files")
async def get_uploaded_bills(
    current_user: dict[str, Any] = Depends(get_current_user),
    service: ExpenseService = Depends(_get_expense_service),
):
    return await service.get_uploaded_bills(current_user["user_id"])

@router.post("/", summary="Add a new expense manually")
async def add_expense(
    expense: ExpenseCreate,
    current_user: dict[str, Any] = Depends(get_current_user),
    service: ExpenseService = Depends(_get_expense_service),
):
    _verify_ownership(current_user, expense.user_id)
    return {"id": await service.add_expense(expense)}

@router.patch("/{expense_id}", summary="Update expense details")
async def update_expense(
    expense_id: str,
    payload: dict[str, Any] = Body(...),
    current_user: dict[str, Any] = Depends(get_current_user),
    service: ExpenseService = Depends(_get_expense_service),
):
    allowed_fields = {"merchant", "amount", "category", "status"}
    forbidden = set(payload.keys()) - allowed_fields
    if forbidden:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Field(s) {sorted(list(forbidden))} cannot be updated via this endpoint.",
        )

    updates: dict[str, Any] = {}

    if "merchant" in payload:
        merchant = payload["merchant"]
        if not isinstance(merchant, str) or not merchant.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Merchant name cannot be empty.",
            )
        updates["merchant"] = merchant.strip()

    if "amount" in payload:
        amount = payload["amount"]
        try:
            val = float(amount)
            if val <= 0:
                raise ValueError
            updates["amount"] = val
        except (ValueError, TypeError):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Amount must be a positive number.",
            )

    if "category" in payload:
        category = payload["category"]
        if not isinstance(category, str) or not category.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Category cannot be empty.",
            )
        updates["category"] = category.strip()

    if "status" in payload:
        new_status = payload["status"]
        allowed_statuses = {"pending", "paid", "overdue"}
        if not isinstance(new_status, str) or new_status.lower() not in allowed_statuses:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid status '{new_status}'. Allowed values: {sorted(allowed_statuses)}",
            )
        updates["status"] = new_status.lower()

    if not updates:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No valid fields provided to update.",
        )

    try:
        res = await service.update_expense(
            current_user["user_id"], expense_id, updates
        )
        return {"success": True, **res}
    except KeyError:
        raise HTTPException(status_code=404, detail="Expense not found")
    except PermissionError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You may only access your own resources.",
        )

@router.delete("/{expense_id}", summary="Delete an expense")
async def delete_expense(
    expense_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    service: ExpenseService = Depends(_get_expense_service),
):
    try:
        await service.delete_expense(current_user["user_id"], expense_id)
        return {"success": True, "message": "Expense deleted successfully"}
    except KeyError:
        raise HTTPException(status_code=404, detail="Expense not found")
    except PermissionError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You may only access your own resources.",
        )

@router.post("/upload", summary="Upload a bill/invoice for OCR")
async def upload_bill(
    request: Request,
    file: UploadFile = File(...),
    user_id: str = Form(...),
    current_user: dict[str, Any] = Depends(get_current_user),
    service: ExpenseService = Depends(_get_expense_service),
):
    uid = _verify_ownership(current_user, user_id)
    content = await file.read()
    validate_upload(file, content, ALLOWED_DOCUMENT_CONTENT_TYPES)
    weaviate_client = getattr(request.app.state, "weaviate", None)
    result = await service.process_bill_upload(
        uid,
        content,
        file.filename,
        weaviate_client=weaviate_client,
    )
    upload_status = result.get("status", "error")
    UPLOADS_TOTAL.labels(route="expenses.upload", status=upload_status).inc()
    OCR_UPLOADS_TOTAL.labels(
        source="expenses",
        document_type="bill",
        status=upload_status,
    ).inc()
    return result


@router.post("/upload-bill")
async def upload_bill_memory(
    request: Request,
    file: UploadFile = File(...),
    user_id: str = Form(...),
    current_user: dict[str, Any] = Depends(get_current_user),
    service: ExpenseService = Depends(_get_expense_service),
):
    """Compatibility alias for the persistent OCR bill upload."""
    uid = _verify_ownership(current_user, user_id)
    try:
        file_bytes = await file.read()
        validate_upload(file, file_bytes, ALLOWED_DOCUMENT_CONTENT_TYPES)
        filename = file.filename or ""
        result = await service.process_bill_upload(
            uid,
            file_bytes,
            filename,
            weaviate_client=getattr(request.app.state, "weaviate", None),
        )
        if result.get("status") not in {"success", "duplicate"}:
            UPLOADS_TOTAL.labels(route="expenses.upload_bill", status="failure").inc()
            OCR_UPLOADS_TOTAL.labels(source="expenses_legacy", document_type="bill", status="failure").inc()
            return {
                "success": False,
                "error": result.get("message", "Could not parse bill"),
                "message": result.get("message", "Could not parse bill - try a clearer photo"),
            }

        upload_status = result.get("status", "success")
        UPLOADS_TOTAL.labels(route="expenses.upload_bill", status=upload_status).inc()
        OCR_UPLOADS_TOTAL.labels(source="expenses_legacy", document_type="bill", status=upload_status).inc()
        return {
            "success": True,
            "expense": result.get("extracted", {}),
            "file_id": result.get("file_id"),
            "message": result.get("message", "Bill saved successfully"),
        }
    except HTTPException:
        raise
    except HTTPException:
        # Let validation errors (413/415) propagate with their real status
        # code instead of being swallowed into a disguised 200 response.
        raise
    except Exception as exc:
        UPLOADS_TOTAL.labels(route="expenses.upload_bill", status="failure").inc()
        OCR_UPLOADS_TOTAL.labels(source="expenses_legacy", document_type="bill", status="failure").inc()
        logger.exception("expenses.upload_bill_failed user_id=%s", uid)
        return {"success": False, "error": str(exc), "message": "Bill upload failed"}


@router.post("/upload-csv")
async def upload_csv(
    request: Request,
    file: UploadFile = File(...),
    user_id: str = Form(...),
    current_user: dict[str, Any] = Depends(get_current_user),
):
    """Upload a bank statement CSV or Excel file and import all transactions."""
    uid = _verify_ownership(current_user, user_id)
    try:
        file_bytes = await file.read()
        validate_upload(file, file_bytes, ALLOWED_SPREADSHEET_CONTENT_TYPES)
        filename = file.filename or "statement.csv"

        db = getattr(request.app.state, "db", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Database unavailable")
        result = await FinancialDocumentManager(
            db,
            getattr(request.app.state, "weaviate", None),
        ).upload_financial_document(uid, filename, file_bytes)
        if result.get("status") not in {"success", "duplicate"}:
            UPLOADS_TOTAL.labels(route="expenses.upload_csv", status="failure").inc()
            return {
                "success": False,
                "error": result.get("error", "No transactions found in file"),
                "message": result.get("error", "File could not be parsed - check column format"),
            }

        upload_status = result.get("status", "success")
        UPLOADS_TOTAL.labels(route="expenses.upload_csv", status=upload_status).inc()
        return {
            "success": True,
            "saved_count": result.get("extracted", {}).get("expenses_saved", 0),
            "file_id": result.get("file_id"),
            "message": result.get("message", f"Successfully imported transactions from {filename}"),
        }
    except HTTPException:
        # Let validation errors (413/415) propagate with their real status
        # code instead of being swallowed into a disguised 200 response.
        raise
    except HTTPException:
        raise
    except Exception as exc:
        UPLOADS_TOTAL.labels(route="expenses.upload_csv", status="failure").inc()
        logger.exception("expenses.upload_csv_failed user_id=%s", uid)
        return {"success": False, "error": str(exc), "message": "CSV import failed"}


@router.get("/history")
async def get_expense_history(
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
    query: str | None = None,
    category: str | None = None,
    days_back: int = 90,
):
    """Search past expenses with optional keyword and category filtering."""
    uid = current_user["user_id"]
    try:
        db = getattr(request.app.state, "db", None)
        if not db:
            return {"success": False, "expenses": [], "total": 0, "error": "Database not connected"}

        params = [uid, days_back]
        where = ["user_id = $1", "created_at >= NOW() - ($2::int * INTERVAL '1 day')"]
        if query:
            params.append(f"%{query}%")
            where.append(f"(merchant ILIKE ${len(params)} OR raw_data::text ILIKE ${len(params)})")
        if category:
            params.append(category)
            where.append(f"category = ${len(params)}")

        rows = await db.fetch_all(
            f"""
            SELECT id, user_id, merchant, amount, category, frequency,
                   due_date::text, status, raw_data, created_at
            FROM expenses
            WHERE {' AND '.join(where)}
            ORDER BY created_at DESC
            LIMIT 50
            """,
            *params,
        )
        expenses = [dict(row) for row in rows]
        return {
            "success": True,
            "expenses": expenses,
            "total": len(expenses),
            "query": query,
            "category": category,
            "days_back": days_back,
        }
    except Exception as exc:
        logger.exception("expenses.history_failed user_id=%s", uid)
        return {"success": False, "expenses": [], "total": 0, "error": str(exc)}


@router.get("/spending-summary")
async def get_spending_summary(
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
    days_back: int = 30,
):
    """Get spending summary by category for the given number of days."""
    uid = current_user["user_id"]
    try:
        db = getattr(request.app.state, "db", None)
        if not db:
            return {"success": False, "error": "Database not connected"}
        summary = await ExpenseService(db).get_expense_summary(uid)
        return {"success": True, **summary}
    except Exception as exc:
        logger.exception("expenses.spending_summary_failed user_id=%s", uid)
        return {"success": False, "error": str(exc)}
