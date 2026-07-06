from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, Form, Query
from typing import List, Dict, Any, Optional
import logging
from backend.observability.metrics import OCR_UPLOADS_TOTAL, UPLOADS_TOTAL
from backend.services.expense_service import ExpenseService
from backend.models.expense import Expense, ExpenseCreate
from backend.services.financial_document_manager import FinancialDocumentManager

router = APIRouter(prefix="/api/v1/expenses", tags=["expenses"])
logger = logging.getLogger(__name__)

async def _get_expense_service(request: Request):
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return ExpenseService(db)

@router.get("/", response_model=List[Dict[str, Any]])
async def get_expenses(
    user_id: str = Query(..., min_length=1),
    service: ExpenseService = Depends(_get_expense_service)
):
    return await service.get_expenses(user_id)

@router.get("/summary", summary="Get expense summary and insights")
async def get_expense_summary(
    user_id: str = Query(..., min_length=1),
    service: ExpenseService = Depends(_get_expense_service)
):
    return await service.get_expense_summary(user_id)

@router.get("/uploaded-bills", summary="List uploaded bill files")
async def get_uploaded_bills(
    user_id: str = Query(..., min_length=1),
    service: ExpenseService = Depends(_get_expense_service)
):
    return await service.get_uploaded_bills(user_id)

@router.post("/", summary="Add a new expense manually")
async def add_expense(
    expense: ExpenseCreate,
    service: ExpenseService = Depends(_get_expense_service)
):
    return {"id": await service.add_expense(expense)}

@router.post("/upload", summary="Upload a bill/invoice for OCR")
async def upload_bill(
    request: Request,
    file: UploadFile = File(...),
    user_id: str = Form(...),
    service: ExpenseService = Depends(_get_expense_service)
):
    content = await file.read()
    weaviate_client = getattr(request.app.state, "weaviate", None)
    result = await service.process_bill_upload(
        user_id,
        content,
        file.filename,
        weaviate_client=weaviate_client,
    )
    status = result.get("status", "error")
    UPLOADS_TOTAL.labels(route="expenses.upload", status=status).inc()
    OCR_UPLOADS_TOTAL.labels(
        source="expenses",
        document_type="bill",
        status=status,
    ).inc()
    return result


@router.post("/upload-bill")
async def upload_bill_memory(
    request: Request,
    file: UploadFile = File(...),
    user_id: str = Form(...),
    service: ExpenseService = Depends(_get_expense_service),
):
    """Compatibility alias for the persistent OCR bill upload."""
    try:
        file_bytes = await file.read()
        filename = file.filename or ""
        result = await service.process_bill_upload(
            user_id,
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
    except Exception as exc:
        UPLOADS_TOTAL.labels(route="expenses.upload_bill", status="failure").inc()
        OCR_UPLOADS_TOTAL.labels(source="expenses_legacy", document_type="bill", status="failure").inc()
        logger.exception("expenses.upload_bill_failed user_id=%s", user_id)
        return {"success": False, "error": str(exc), "message": "Bill upload failed"}


@router.post("/upload-csv")
async def upload_csv(
    request: Request,
    file: UploadFile = File(...),
    user_id: str = Form(...),
):
    """Upload a bank statement CSV or Excel file and import all transactions."""
    try:
        file_bytes = await file.read()
        filename = file.filename or "statement.csv"

        db = getattr(request.app.state, "db", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Database unavailable")
        result = await FinancialDocumentManager(
            db,
            getattr(request.app.state, "weaviate", None),
        ).upload_financial_document(user_id, filename, file_bytes)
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
    except Exception as exc:
        UPLOADS_TOTAL.labels(route="expenses.upload_csv", status="failure").inc()
        logger.exception("expenses.upload_csv_failed user_id=%s", user_id)
        return {"success": False, "error": str(exc), "message": "CSV import failed"}


@router.get("/history")
async def get_expense_history(
    request: Request,
    user_id: str = Query(..., min_length=1),
    query: Optional[str] = None,
    category: Optional[str] = None,
    days_back: int = 90,
):
    """Search past expenses with optional keyword and category filtering."""
    try:
        db = getattr(request.app.state, "db", None)
        if not db:
            return {"success": False, "expenses": [], "total": 0, "error": "Database not connected"}

        params = [user_id, days_back]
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
        logger.exception("expenses.history_failed user_id=%s", user_id)
        return {"success": False, "expenses": [], "total": 0, "error": str(exc)}


@router.get("/spending-summary")
async def get_spending_summary(
    request: Request,
    user_id: str = Query(..., min_length=1),
    days_back: int = 30,
):
    """Get spending summary by category for the given number of days."""
    try:
        db = getattr(request.app.state, "db", None)
        if not db:
            return {"success": False, "error": "Database not connected"}
        summary = await ExpenseService(db).get_expense_summary(user_id)
        return {"success": True, **summary}
    except Exception as exc:
        logger.exception("expenses.spending_summary_failed user_id=%s", user_id)
        return {"success": False, "error": str(exc)}
