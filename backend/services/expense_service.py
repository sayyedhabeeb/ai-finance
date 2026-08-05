import hashlib
import logging
import re
import time
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from backend.models.expense import ExpenseCreate
from backend.observability.metrics import OCR_FAILURES_TOTAL, WEAVIATE_QUERY_LATENCY_SECONDS
from backend.services.document_storage import DocumentStorageService

logger = logging.getLogger(__name__)

class ExpenseService:
    def __init__(self, db):
        self.db = db

    async def _ensure_user_exists(self, user_id: str) -> None:
        """Create a lightweight user row for a new local identity."""
        await self.db.execute(
            """
            INSERT INTO users (id, email, name, risk_profile)
            VALUES ($1, $2, $3, 'moderate')
            ON CONFLICT (id) DO NOTHING
            """,
            user_id,
            f"{user_id}@local.aifinbrain",
            "Local User",
        )

    async def add_expense(self, expense: ExpenseCreate) -> str:
        await self._ensure_user_exists(expense.user_id)
        expense_id = uuid.uuid4()
        await self.db.execute(
            """
            INSERT INTO expenses (
                id, user_id, merchant, amount, category, frequency, due_date, recurring_flag, status, raw_data, created_at, updated_at
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, NOW(), NOW())
            """,
            expense_id, expense.user_id, expense.merchant, expense.amount, expense.category,
            expense.frequency, expense.due_date, expense.recurring_flag, expense.status, expense.raw_data
        )
        return str(expense_id)

    async def get_expenses(self, user_id: str) -> list[dict[str, Any]]:
        rows = await self.db.fetch_all(
            """
            SELECT e.*,
                   (
                     SELECT fd.file_id
                     FROM financial_documents fd
                     WHERE fd.user_id = e.user_id
                       AND (
                         fd.extracted_data->>'expense_id' = e.id::text
                         OR (e.raw_data IS NOT NULL
                             AND e.raw_data->>'file_hash' IS NOT NULL
                             AND fd.file_hash = e.raw_data->>'file_hash')
                       )
                     ORDER BY fd.upload_timestamp DESC
                     LIMIT 1
                   ) AS doc_file_id
            FROM expenses e
            WHERE e.user_id = $1
            ORDER BY e.due_date ASC
            """,
            user_id
        )
        results = []
        for row in rows:
            item = dict(row)
            doc_file_id = item.pop("doc_file_id", None)
            raw_data = item.get("raw_data")
            if raw_data is not None and isinstance(raw_data, dict):
                raw_data = dict(raw_data)
                if not raw_data.get("file_id") and doc_file_id:
                    raw_data["file_id"] = doc_file_id
                item["raw_data"] = raw_data
            elif doc_file_id:
                item["raw_data"] = {"file_id": doc_file_id}
            results.append(item)
        return results

    async def update_expense(self, user_id: str, expense_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        """Update expense fields (merchant, amount, category, status) after verifying ownership."""
        row = await self.db.fetch_one(
            "SELECT id, user_id, raw_data FROM expenses WHERE id::text = $1",
            expense_id,
        )
        if not row:
            # Check financial_documents by file_id
            doc_row = await self.db.fetch_one(
                "SELECT id, user_id, extracted_data FROM financial_documents WHERE file_id = $1",
                expense_id,
            )
            if not doc_row:
                raise KeyError("Expense not found")
            if str(doc_row["user_id"]) != str(user_id):
                raise PermissionError("Access denied")

            data = dict(doc_row["extracted_data"] or {})
            data.update(updates)
            await self.db.execute(
                "UPDATE financial_documents SET extracted_data = $1, updated_at = NOW() WHERE id = $2",
                data,
                doc_row["id"],
            )
            # If linked expense_id exists in extracted_data
            if data.get("expense_id"):
                set_clauses = ["updated_at = NOW()"]
                params = []
                param_idx = 1
                if "merchant" in updates:
                    set_clauses.append(f"merchant = ${param_idx}")
                    params.append(updates["merchant"])
                    param_idx += 1
                if "amount" in updates:
                    set_clauses.append(f"amount = ${param_idx}")
                    params.append(Decimal(str(updates["amount"])))
                    param_idx += 1
                if "category" in updates:
                    set_clauses.append(f"category = ${param_idx}")
                    params.append(updates["category"])
                    param_idx += 1
                if "status" in updates:
                    set_clauses.append(f"status = ${param_idx}")
                    params.append(updates["status"])
                    param_idx += 1

                params.append(str(data["expense_id"]))
                await self.db.execute(
                    f"UPDATE expenses SET {', '.join(set_clauses)} WHERE id = ${param_idx}::uuid OR id::text = ${param_idx}",
                    *params,
                )
            return {"id": expense_id, **updates}

        if str(row["user_id"]) != str(user_id):
            raise PermissionError("Access denied")

        set_clauses = ["updated_at = NOW()"]
        params = []
        param_idx = 1
        if "merchant" in updates:
            set_clauses.append(f"merchant = ${param_idx}")
            params.append(updates["merchant"])
            param_idx += 1
        if "amount" in updates:
            set_clauses.append(f"amount = ${param_idx}")
            params.append(Decimal(str(updates["amount"])))
            param_idx += 1
        if "category" in updates:
            set_clauses.append(f"category = ${param_idx}")
            params.append(updates["category"])
            param_idx += 1
        if "status" in updates:
            set_clauses.append(f"status = ${param_idx}")
            params.append(updates["status"])
            param_idx += 1

        params.append(row["id"])
        await self.db.execute(
            f"UPDATE expenses SET {', '.join(set_clauses)} WHERE id = ${param_idx}",
            *params,
        )

        try:
            doc_row = await self.db.fetch_one(
                "SELECT id, extracted_data FROM financial_documents WHERE user_id = $1 AND (file_id = $2 OR extracted_data->>'expense_id' = $2)",
                user_id,
                str(row["id"]),
            )
            if doc_row and doc_row["extracted_data"]:
                data = dict(doc_row["extracted_data"])
                data.update(updates)
                await self.db.execute(
                    "UPDATE financial_documents SET extracted_data = $1, updated_at = NOW() WHERE id = $2",
                    data,
                    doc_row["id"],
                )
        except Exception as exc:
            logger.warning("Could not sync updates to financial_documents: %s", exc)

        return {"id": str(row["id"]), **updates}

    async def update_expense_status(self, user_id: str, expense_id: str, new_status: str) -> dict[str, Any]:
        """Backward-compatible alias for status updates."""
        return await self.update_expense(user_id, expense_id, {"status": new_status})

    async def delete_expense(self, user_id: str, expense_id: str) -> bool:
        """Delete expense after verifying ownership."""
        row = await self.db.fetch_one(
            "SELECT id, user_id FROM expenses WHERE id::text = $1",
            expense_id,
        )
        if not row:
            doc_row = await self.db.fetch_one(
                "SELECT id, user_id, file_id FROM financial_documents WHERE file_id = $1",
                expense_id,
            )
            if not doc_row:
                raise KeyError("Expense not found")
            if str(doc_row["user_id"]) != str(user_id):
                raise PermissionError("Access denied")
            DocumentStorageService().delete_document(user_id=user_id, file_id=doc_row["file_id"])
            await self.db.execute("DELETE FROM financial_documents WHERE id = $1", doc_row["id"])
            return True

        if str(row["user_id"]) != str(user_id):
            raise PermissionError("Access denied")

        try:
            doc_row = await self.db.fetch_one(
                "SELECT id, file_id FROM financial_documents WHERE user_id = $1 AND (file_id = $2 OR extracted_data->>'expense_id' = $2)",
                user_id,
                str(row["id"]),
            )
            if doc_row:
                DocumentStorageService().delete_document(user_id=user_id, file_id=doc_row["file_id"])
                await self.db.execute("DELETE FROM financial_documents WHERE id = $1", doc_row["id"])
        except Exception as exc:
            logger.warning("Could not delete linked financial document: %s", exc)

        await self.db.execute("DELETE FROM expenses WHERE id = $1", row["id"])
        return True

    async def get_uploaded_bills(self, user_id: str) -> list[dict[str, Any]]:
        """Return uploaded bill/document metadata plus legacy expense uploads."""
        documents = []

        try:
            rows = await self.db.fetch_all(
                """
                SELECT file_id, original_filename, document_type, file_format,
                       file_size_bytes, upload_timestamp, ocr_status,
                       extracted_data, file_hash
                FROM financial_documents
                WHERE user_id = $1 AND document_type IN ('bill', 'invoice', 'receipt')
                ORDER BY upload_timestamp DESC
                """,
                user_id,
            )
            for row in rows:
                item = dict(row)
                item["filename"] = item.pop("original_filename")
                item["upload_timestamp"] = (
                    item["upload_timestamp"].isoformat()
                    if item.get("upload_timestamp") else None
                )
                documents.append(item)
        except Exception as exc:
            logger.warning("Could not list financial_documents: %s", exc)

        seen_hashes = {doc.get("file_hash") for doc in documents if doc.get("file_hash")}
        try:
            legacy_rows = await self.db.fetch_all(
                """
                SELECT id, raw_data, merchant, amount, category, created_at
                FROM expenses
                WHERE user_id = $1
                  AND raw_data IS NOT NULL
                  AND raw_data->>'filename' IS NOT NULL
                ORDER BY created_at DESC
                """,
                user_id,
            )
            for row in legacy_rows:
                raw_data = row["raw_data"] or {}
                file_hash = raw_data.get("file_hash")
                if file_hash and file_hash in seen_hashes:
                    continue
                documents.append({
                    "file_id": str(row["id"]),
                    "filename": raw_data.get("filename", "uploaded bill"),
                    "document_type": "bill",
                    "file_format": raw_data.get("file_format"),
                    "file_size_bytes": raw_data.get("file_size_bytes"),
                    "upload_timestamp": row["created_at"].isoformat() if row["created_at"] else None,
                    "ocr_status": "completed",
                    "file_hash": file_hash,
                    "extracted_data": {
                        "merchant": row["merchant"],
                        "amount": float(row["amount"] or 0),
                        "category": row["category"],
                    },
                })
        except Exception as exc:
            logger.warning("Could not list legacy uploaded bills: %s", exc)

        return documents

    async def get_expense_summary(self, user_id: str) -> dict[str, Any]:
        """Get expense summary: monthly, by category, recurring vs one-time."""
        expenses = await self.get_expenses(user_id)

        if not expenses:
            return {
                "total_monthly": Decimal("0.00"),
                "by_category": {},
                "recurring_total": Decimal("0.00"),
                "one_time_total": Decimal("0.00"),
                "upcoming_count": 0,
            }

        # Calculate totals
        total_monthly = Decimal("0.00")
        by_category = {}
        recurring_total = Decimal("0.00")
        one_time_total = Decimal("0.00")
        upcoming_count = 0

        today = date.today()

        for exp in expenses:
            amount = Decimal(str(exp["amount"]))
            category = exp.get("category", "Uncategorized")
            frequency = exp.get("frequency", "one-time")
            due_date = exp.get("due_date")
            recurring_flag = exp.get("recurring_flag", False)

            # Category rollup
            if category not in by_category:
                by_category[category] = Decimal("0.00")

            # Annualize based on frequency
            if frequency == "monthly":
                by_category[category] += amount
                total_monthly += amount
            elif frequency == "yearly":
                by_category[category] += amount / 12
                total_monthly += amount / 12
            elif frequency == "weekly":
                by_category[category] += amount * 4.33  # ~4.33 weeks per month
                total_monthly += amount * 4.33
            elif frequency == "daily":
                by_category[category] += amount * 30
                total_monthly += amount * 30
            else:
                by_category[category] += amount

            # Recurring vs one-time
            if recurring_flag or frequency != "one-time":
                recurring_total += amount
            else:
                one_time_total += amount

            # Upcoming count
            if due_date and due_date >= today:
                upcoming_count += 1

        return {
            "total_monthly": float(total_monthly),
            "by_category": {k: float(v) for k, v in by_category.items()},
            "recurring_total": float(recurring_total),
            "one_time_total": float(one_time_total),
            "upcoming_count": upcoming_count,
        }

    async def process_bill_upload(
        self,
        user_id: str,
        file_content: bytes,
        filename: str,
        weaviate_client: Any = None,
    ) -> dict[str, Any]:
        """
        Process bill/invoice upload with OCR and intelligent parsing.
        Supports: PDF, PNG, JPG, JPEG
        """
        await self._ensure_user_exists(user_id)
        safe_filename = filename or "uploaded-bill"
        file_ext = safe_filename.split(".")[-1].lower()
        file_hash = hashlib.sha256(file_content).hexdigest()

        existing_bill = await self._find_uploaded_bill(user_id, file_hash)
        if existing_bill:
            logger.info("Duplicate bill upload detected user_id=%s filename=%s", user_id, safe_filename)
            return {
                "status": "duplicate",
                "already_uploaded": True,
                "message": "already uploaded bill",
                "bill": existing_bill,
            }

        try:
            # Extract text using OCR
            if file_ext == "pdf":
                text = await self._extract_text_from_pdf(file_content)
            elif file_ext in ["png", "jpg", "jpeg"]:
                text = await self._extract_text_from_image(file_content)
            else:
                OCR_FAILURES_TOTAL.labels(source="expenses", reason="unsupported_format").inc()
                logger.warning("Unsupported bill upload format user_id=%s file_ext=%s", user_id, file_ext)
                return {
                    "status": "error",
                    "message": f"Unsupported file format: {file_ext}. Use PDF, PNG, JPG, or JPEG."
                }

            legacy_duplicate = await self._find_legacy_uploaded_bill(user_id, safe_filename, text)
            if legacy_duplicate:
                logger.info("Duplicate legacy bill upload detected user_id=%s filename=%s", user_id, safe_filename)
                return {
                    "status": "duplicate",
                    "already_uploaded": True,
                    "message": "already uploaded bill",
                    "bill": legacy_duplicate,
                }

            logger.warning("OCR extracted text for user_id=%s: %r", user_id, text)
            # Parse extracted text
            extracted_data = await self._parse_bill_text(text)

            if not extracted_data:
                OCR_FAILURES_TOTAL.labels(source="expenses", reason="empty_extraction").inc()
                logger.warning("Could not extract expense data user_id=%s filename=%s", user_id, safe_filename)
                return {
                    "status": "error",
                    "message": "Could not extract expense data from document. Please verify the image quality."
                }

            storage_result = DocumentStorageService().store_document(
                user_id=user_id,
                filename=safe_filename,
                file_content=file_content,
                document_type="bill",
            )

            # Save to database
            expense = ExpenseCreate(
                user_id=user_id,
                merchant=extracted_data.get("merchant", "Unknown Merchant"),
                amount=Decimal(str(extracted_data.get("amount", 0))),
                category=extracted_data.get("category"),
                frequency=extracted_data.get("frequency", "one-time"),
                due_date=extracted_data.get("due_date"),
                recurring_flag=extracted_data.get("recurring_flag", False),
                status=extracted_data.get("status", "paid"),
                raw_data={
                    "file_id": storage_result["file_id"],
                    "filename": safe_filename,
                    "file_hash": file_hash,
                    "file_format": file_ext,
                    "file_size_bytes": len(file_content),
                    "ocr_text": text[:1000],
                }
            )

            expense_id = await self.add_expense(expense)
            document_record = await self._record_uploaded_bill(
                user_id=user_id,
                filename=safe_filename,
                file_format=file_ext,
                file_size_bytes=len(file_content),
                file_hash=file_hash,
                file_id=storage_result["file_id"],
                file_path=storage_result["file_path"],
                extracted_data={
                    **extracted_data,
                    "expense_id": expense_id,
                    "amount": float(extracted_data.get("amount", 0)),
                    "due_date": (
                        extracted_data["due_date"].isoformat()
                        if extracted_data.get("due_date") else None
                    ),
                },
            )
            await self._index_bill_text(
                user_id=user_id,
                document_id=document_record["document_id"],
                file_id=document_record["file_id"],
                text=text,
                extracted_data=extracted_data,
                weaviate_client=weaviate_client,
            )

            return {
                "status": "success",
                "id": expense_id,
                "file_id": document_record["file_id"],
                "extracted": {
                    "merchant": extracted_data.get("merchant"),
                    "amount": float(extracted_data.get("amount", 0)),
                    "category": extracted_data.get("category"),
                    "due_date": str(extracted_data.get("due_date")) if extracted_data.get("due_date") else None,
                    "frequency": extracted_data.get("frequency", "one-time"),
                    "recurring_flag": extracted_data.get("recurring_flag", False),
                },
                "confidence": "medium",  # Could be enhanced with LLM confidence scores
            }

        except Exception as e:
            OCR_FAILURES_TOTAL.labels(source="expenses", reason=type(e).__name__).inc()
            logger.exception("Bill upload processing failed user_id=%s filename=%s", user_id, safe_filename)
            return {
                "status": "error",
                "message": f"Processing failed: {str(e)}"
            }

    async def _find_uploaded_bill(self, user_id: str, file_hash: str) -> dict[str, Any] | None:
        row = await self.db.fetch_one(
            """
            SELECT file_id, original_filename, document_type, file_format,
                   file_size_bytes, upload_timestamp, ocr_status,
                   extracted_data, file_hash
            FROM financial_documents
            WHERE user_id = $1 AND file_hash = $2
            LIMIT 1
            """,
            user_id,
            file_hash,
        )
        if not row:
            row = await self.db.fetch_one(
                """
                SELECT id AS file_id, raw_data->>'filename' AS original_filename,
                       raw_data->>'file_format' AS file_format,
                       raw_data->>'file_size_bytes' AS file_size_bytes,
                       created_at AS upload_timestamp, raw_data->>'file_hash' AS file_hash,
                       jsonb_build_object('merchant', merchant, 'amount', amount, 'category', category) AS extracted_data
                FROM expenses
                WHERE user_id = $1 AND raw_data->>'file_hash' = $2
                LIMIT 1
                """,
                user_id,
                file_hash,
            )
        if not row:
            return None

        bill = dict(row)
        bill["filename"] = bill.pop("original_filename", None) or "uploaded bill"
        bill["document_type"] = bill.get("document_type") or "bill"
        bill["ocr_status"] = bill.get("ocr_status") or "completed"
        bill["upload_timestamp"] = (
            bill["upload_timestamp"].isoformat()
            if bill.get("upload_timestamp") else None
        )
        return bill

    async def _find_legacy_uploaded_bill(
        self,
        user_id: str,
        filename: str,
        ocr_text: str,
    ) -> dict[str, Any] | None:
        if not ocr_text:
            return None

        row = await self.db.fetch_one(
            """
            SELECT id AS file_id, raw_data->>'filename' AS original_filename,
                   created_at AS upload_timestamp,
                   jsonb_build_object('merchant', merchant, 'amount', amount, 'category', category) AS extracted_data
            FROM expenses
            WHERE user_id = $1
              AND raw_data->>'filename' = $2
              AND LEFT(raw_data->>'ocr_text', 500) = $3
            LIMIT 1
            """,
            user_id,
            filename,
            ocr_text[:500],
        )
        if not row:
            return None

        bill = dict(row)
        bill["filename"] = bill.pop("original_filename", None) or filename
        bill["document_type"] = "bill"
        bill["ocr_status"] = "completed"
        bill["upload_timestamp"] = (
            bill["upload_timestamp"].isoformat()
            if bill.get("upload_timestamp") else None
        )
        return bill

    async def _record_uploaded_bill(
        self,
        user_id: str,
        filename: str,
        file_format: str,
        file_size_bytes: int,
        file_hash: str,
        file_id: str,
        file_path: str,
        extracted_data: dict[str, Any],
    ) -> dict[str, str]:
        row = await self.db.fetch_one(
            """
            INSERT INTO financial_documents (
                user_id, file_id, original_filename, document_type,
                file_format, file_path, file_size_bytes, ocr_status,
                metadata, extracted_data, file_hash
            )
            VALUES ($1, $2, $3, 'bill', $4, $5, $6, 'completed', $7, $8, $9)
            ON CONFLICT (user_id, file_hash) WHERE file_hash IS NOT NULL DO NOTHING
            RETURNING id, file_id
            """,
            user_id,
            file_id,
            filename,
            file_format,
            file_path,
            file_size_bytes,
            {"source": "expenses_upload"},
            extracted_data,
            file_hash,
        )
        if row:
            return {"document_id": str(row["id"]), "file_id": row["file_id"]}

        row = await self.db.fetch_one(
            """
            SELECT id, file_id
            FROM financial_documents
            WHERE user_id = $1 AND file_hash = $2
            LIMIT 1
            """,
            user_id,
            file_hash,
        )
        return {"document_id": str(row["id"]), "file_id": row["file_id"]}

    async def _index_bill_text(
        self,
        user_id: str,
        document_id: str,
        file_id: str,
        text: str,
        extracted_data: dict[str, Any],
        weaviate_client: Any = None,
    ) -> None:
        """Persist bill OCR chunks and best-effort index them in Weaviate."""
        if not text:
            return

        chunk_text = text[:3000]
        metadata = {
            "file_id": file_id,
            "merchant": extracted_data.get("merchant"),
            "amount": float(extracted_data.get("amount") or 0),
            "category": extracted_data.get("category"),
            "date": str(extracted_data.get("due_date")) if extracted_data.get("due_date") else None,
            "source": "expenses_upload",
        }
        checksum = hashlib.sha256(chunk_text.encode("utf-8")).hexdigest()
        metadata["checksum"] = checksum
        chunk_id = str(uuid.uuid4())
        await self.db.execute(
            """
            INSERT INTO financial_document_chunks (
                id, document_id, user_id, chunk_index, chunk_text, metadata, checksum
            )
            VALUES ($1, $2, $3, 0, $4, $5, $6)
            ON CONFLICT DO NOTHING
            """,
            chunk_id,
            uuid.UUID(document_id),
            user_id,
            chunk_text,
            metadata,
            checksum,
        )

        if weaviate_client is None:
            logger.warning("Weaviate client unavailable - skipping financial document indexing")
            return

        try:
            start = time.perf_counter()
            # Use the new FinancialWeaviateClient for proper schema and error handling
            from backend.rag.financial.weaviate_client import FinancialWeaviateClient

            if weaviate_client is None:
                logger.warning("Weaviate client unavailable - skipping financial document indexing")
                return

            financial_client = FinancialWeaviateClient()
            financial_client._client = weaviate_client

            # Insert chunk with proper metadata
            financial_client.insert_chunk(
                user_id=user_id,
                document_id=document_id,
                chunk_id=chunk_id,
                text=chunk_text,
                vector=None,  # Vector will be computed by RAG pipeline if needed
                metadata={
                    "merchant": metadata.get("merchant", ""),
                    "amount": float(metadata.get("amount") or 0.0),
                    "category": metadata.get("category", ""),
                    "document_type": metadata.get("document_type", "bill"),
                    "source_type": metadata.get("source_type", "upload"),
                    "document_date": metadata.get("document_date", ""),
                    "file_id": file_id,
                    "checksum": metadata.get("checksum", ""),
                }
            )
            await self.db.execute(
                "UPDATE financial_document_chunks SET embedding_id = $1 WHERE id = $2",
                chunk_id,
                chunk_id,
            )
            WEAVIATE_QUERY_LATENCY_SECONDS.labels(
                operation="index",
                collection="FinancialDocumentChunk",
                status="success",
            ).observe(time.perf_counter() - start)
            logger.info(
                "Indexed financial document chunk in Weaviate chunk_id=%s document_id=%s user_id=%s",
                chunk_id,
                document_id,
                user_id,
            )
        except Exception as exc:
            WEAVIATE_QUERY_LATENCY_SECONDS.labels(
                operation="index",
                collection="FinancialDocumentChunk",
                status="failure",
            ).observe(time.perf_counter() - start if "start" in locals() else 0)
            logger.error(
                "Failed to index financial document in Weaviate: %s",
                exc,
                exc_info=True,
            )

    async def _extract_text_from_pdf(self, file_content: bytes) -> str:
        """Extract text from PDF using PyPDF2 or pdfplumber."""
        try:
            import os
            import tempfile

            import pdfplumber

            # Write to temporary file
            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
                tmp.write(file_content)
                tmp_path = tmp.name

            try:
                text = ""
                with pdfplumber.open(tmp_path) as pdf:
                    for page in pdf.pages:
                        text += page.extract_text() or ""
                return text
            finally:
                os.unlink(tmp_path)
        except ImportError:
            OCR_FAILURES_TOTAL.labels(source="expenses_pdf", reason="missing_pdfplumber").inc()
            logger.warning("pdfplumber not installed, using fallback")
            return ""

    async def _extract_text_from_image(self, file_content: bytes) -> str:
        """Extract text from image using Tesseract OCR."""
        try:
            import os

            import pytesseract
            tesseract_path = os.getenv("TESSERACT_PATH")
            if tesseract_path:
                pytesseract.pytesseract.tesseract_cmd = tesseract_path
            import io

            from PIL import Image

            # Load image
            image = Image.open(io.BytesIO(file_content))

            # Run OCR
            text = pytesseract.image_to_string(image)
            return text
        except ImportError:
            OCR_FAILURES_TOTAL.labels(source="expenses_image", reason="missing_ocr_dependency").inc()
            logger.warning("pytesseract/PIL not installed, using fallback")
            return ""
        except Exception as exc:
            OCR_FAILURES_TOTAL.labels(source="expenses_image", reason=type(exc).__name__).inc()
            logger.exception("Image OCR extraction failed")
            return ""

    async def _parse_bill_text(self, text: str) -> dict[str, Any] | None:
        """
        Intelligently parse bill text to extract:
        - merchant name
        - total amount
        - line-item amounts
        - category
        - due date
        - recurring frequency
        """
        if not text or len(text) < 10:
            return None

        extracted = {
            "merchant": None,
            "amount": None,
            "category": "Other",
            "due_date": None,
            "frequency": "one-time",
            "recurring_flag": False,
            "status": "paid",
            "line_items": [],
            "amount_details": {},
        }

        def parse_amount(raw_amount: str) -> float | None:
            number_match = re.search(r"\d[\d,]*(?:\.\d{1,2})?", raw_amount)
            if not number_match:
                return None
            try:
                return float(number_match.group(0).replace(",", ""))
            except ValueError:
                return None

        # --- Priority constants for total-keyword matching ---
        PRIORITY_HIGH = 3   # "grand total"
        PRIORITY_MED  = 2   # "net total", "total amount", "total payable", etc.
        PRIORITY_LOW  = 1   # bare "total" (standalone)

        def _has_sub_prefix(line: str, match_start: int) -> bool:
            """Check if 'sub' appears as a whole word before the matched 'total'.

            Looks at the text preceding the match position, strips everything
            except letters, and checks if the remaining text ends with 'sub'.
            This rejects 'Sub Total', 'Sub  Total', 'SUBTOTAL', 'Sub-Total',
            'sub.total', etc. regardless of whitespace or punctuation separators.
            """
            prefix = line[:match_start]
            # Strip to letters only and check if it ends with 'sub'
            letters_only = re.sub(r"[^a-zA-Z]", "", prefix)
            return letters_only.lower().endswith("sub")

        def _classify_total_match(line: str, match: re.Match) -> int | None:
            """Return the priority level of a total-keyword match, or None if rejected.

            Returns None if the match is a sub-total variant (rejected).
            """
            matched_text = match.group(0).lower()
            match_start = match.start()

            # Always reject if 'sub' precedes 'total' as a word
            if _has_sub_prefix(line, match_start):
                return None

            # Classify by keyword specificity
            if "grand" in matched_text:
                return PRIORITY_HIGH
            if any(kw in matched_text for kw in (
                "net total", "total amount", "amount paid", "total payable",
                "net payable", "amount due", "balance due", "invoice total",
                "bill total",
            )):
                return PRIORITY_MED
            # Bare "total" (not part of a multi-word phrase above)
            return PRIORITY_LOW

        def is_total_line(line: str) -> bool:
            """Check if a line contains a total-related keyword phrase (for currency_match tagging)."""
            return bool(re.search(
                r"\b(?:grand total|total amount|invoice total|net payable|amount payable|net amount|amount due|balance due|total payable|bill total|amount paid)\b",
                line,
                re.IGNORECASE,
            ))

        def is_bare_total_keyword(line: str) -> bool:
            """Check if a line is a standalone TOTAL keyword (not any sub-total variant).

            Matches bare 'TOTAL', 'TOTAL:', etc. Uses _has_sub_prefix logic
            to reject all sub-total forms regardless of spacing/punctuation.
            """
            m = re.search(r"(?<!\w)total(?:\s*:)?\s*$", line.strip(), re.IGNORECASE)
            if not m:
                return False
            return not _has_sub_prefix(line.strip(), m.start())

        def is_currency_only_line(line: str) -> bool:
            """Check if a line is ONLY a currency symbol/prefix with no number."""
            return bool(re.match(
                r"^(?:₹|Rs\.?|INR|\$)\s*:?\s*$",
                line.strip(),
                re.IGNORECASE,
            ))

        def extract_number_from_line(line: str) -> float | None:
            """Try to extract a plain number from a line (no keyword required)."""
            num_match = re.match(r"^\s*([\d,]+(?:\.\d{1,2})?)\s*$", line.strip())
            if num_match:
                return parse_amount(num_match.group(1))
            return None

        def lookahead_for_amount(lines_list: list[str], start_idx: int, max_ahead: int = 3) -> float | None:
            """Scan forward up to max_ahead lines for the FIRST valid number.

            Skips currency-only lines. Includes ‰ (garbled ₹) since this is
            only called from a confirmed total-line context.
            """
            for offset in range(1, max_ahead + 1):
                ahead_idx = start_idx + offset
                if ahead_idx >= len(lines_list):
                    break
                ahead_line = lines_list[ahead_idx]

                # Skip currency-only lines (e.g. "Rs." alone) and keep looking
                if is_currency_only_line(ahead_line):
                    continue

                # Check for currency-prefixed number (including ‰, \x89, %, * as garbled ₹ in total context)
                currency_num = re.search(
                    r"(?:₹|‰|\x89|%|\*|Rs\.?|INR|\$)\s*([\d,]+(?:\.\d{1,2})?)",
                    ahead_line,
                    re.IGNORECASE,
                )
                if currency_num:
                    return parse_amount(currency_num.group(1))

                # Check for plain number on this line
                plain_num = extract_number_from_line(ahead_line)
                if plain_num is not None:
                    return plain_num

                # If this line has text but no number, stop looking
                break
            return None

        text_lower = text.lower()
        lines = [line.strip() for line in text.split("\n") if line.strip()]

        # Collect prioritised total matches: (priority, line_index, amount)
        prioritised_totals: list[tuple[int, int, float]] = []
        amount_candidates = []

        for i, line in enumerate(lines):
            # --- SINGLE-LINE TOTAL MATCH ---
            # Matches multi-word phrases AND bare TOTAL with a number on the same line.
            # Includes ‰, \x89, %, * (garbled ₹) ONLY in this total-context character class.
            total_match = re.search(
                r"(?:"
                r"grand\s*total|net\s*total|total\s*amount|amount\s*paid|"
                r"total\s*payable|net\s*payable|amount\s*due|balance\s*due|"
                r"invoice\s*total|bill\s*total|"
                r"(?<!\w)total"
                r")[:\s]*[₹‰\x89%\*Rs\.:\s]*([\d,]+(?:\.\d{1,2})?)",
                line,
                re.IGNORECASE,
            )
            if total_match:
                priority = _classify_total_match(line, total_match)
                if priority is not None:
                    amount = parse_amount(total_match.group(1))
                    if amount is not None:
                        prioritised_totals.append((priority, i, amount))
            else:
                # --- Multi-line total scanning ---
                if is_bare_total_keyword(line) or is_total_line(line):
                    has_number_on_line = re.search(r"\d[\d,]*(?:\.\d{1,2})?", line)
                    if not has_number_on_line:
                        lookahead_amount = lookahead_for_amount(lines, i)
                        if lookahead_amount is not None:
                            # Determine priority from the keyword line itself
                            line_lower = line.lower()
                            if "grand" in line_lower:
                                prio = PRIORITY_HIGH
                            elif any(kw in line_lower for kw in (
                                "net total", "total amount", "amount paid",
                                "total payable", "net payable", "amount due",
                                "balance due", "invoice total", "bill total",
                            )):
                                prio = PRIORITY_MED
                            else:
                                prio = PRIORITY_LOW
                            prioritised_totals.append((prio, i, lookahead_amount))

                # --- EXISTING CURRENCY MATCH (general context) ---
                currency_match = re.search(
                    r"(?:₹|Rs\.?|INR|\$)\s*([\d,]+(?:\.\d{1,2})?)",
                    line,
                    re.IGNORECASE,
                )
                if currency_match:
                    amount = parse_amount(currency_match.group(1))
                    if amount is not None:
                        amount_candidates.append((line, amount, is_total_line(line)))

            item_match = re.match(
                r"^(.{3,120}?)\s+(?:₹|Rs\.?|INR|\$)?\s*([\d,]+(?:\.\d{1,2})?)\s*$",
                line,
                re.IGNORECASE,
            )
            if item_match:
                label = item_match.group(1).strip()
                item_amount = parse_amount(item_match.group(2))
                if item_amount is not None:
                    extracted["line_items"].append(
                        {"label": label, "amount": item_amount, "source_line": line}
                    )

        # --- SELECT BEST TOTAL ---
        # Pick highest priority; within same priority, last occurrence (later in document)
        if prioritised_totals:
            prioritised_totals.sort(key=lambda t: (t[0], t[1]))  # sort by priority ASC, then line ASC
            best = prioritised_totals[-1]  # highest priority, last line index
            extracted["amount"] = best[2]
        elif amount_candidates:
            extracted["amount"] = max(a for _, a, _ in amount_candidates)

        if extracted["amount"] is None:
            extracted["amount"] = 0.0

        extracted["amount"] = float(extracted["amount"])
        if extracted["line_items"]:
            extracted["amount_details"] = {
                "total": extracted["amount"],
                "items": extracted["line_items"],
                "subtotal": float(sum(item["amount"] for item in extracted["line_items"])),
            }
        else:
            extracted["amount_details"] = {"total": extracted["amount"]}

        category_keywords = {
            "Utilities": ["electricity", "water", "gas", "power", "utility"],
            "Subscription": ["subscription", "premium", "monthly", "annual", "prime"],
            "Telecom": ["phone", "mobile", "airtel", "jio", "vodafone", "telecom"],
            "Internet": ["internet", "broadband", "wifi", "isp"],
            "Food": ["restaurant", "food", "zomato", "swiggy", "groceries", "pizza"],
            "Healthcare": ["pharmacy", "medical", "hospital", "clinic", "apollo", "medicine"],
            "Shopping": ["amazon", "flipkart", "shopping", "store", "retail"],
            "Travel": ["uber", "ola", "taxi", "travel", "flight", "hotel"],
            "Entertainment": ["movie", "cinema", "netflix", "prime", "hotstar"],
        }

        for category, keywords in category_keywords.items():
            if any(kw in text_lower for kw in keywords):
                extracted["category"] = category
                break

        recurring_keywords = ["subscription", "monthly", "yearly", "annual", "recurring", "auto-pay"]
        if any(kw in text_lower for kw in recurring_keywords):
            extracted["recurring_flag"] = True
            if "monthly" in text_lower or "month" in text_lower:
                extracted["frequency"] = "monthly"
            elif "yearly" in text_lower or "annual" in text_lower:
                extracted["frequency"] = "yearly"
            else:
                extracted["frequency"] = "monthly"

        generic_heading_words = {"invoice", "tax invoice", "bill", "receipt", "payment receipt"}
        for line in lines[:10]:
            line_lower = line.lower()
            if line_lower in generic_heading_words:
                continue
            label_match = re.match(r"^(?:from|bill from|issued by)\s*:\s*(.+)$", line, re.IGNORECASE)
            if label_match:
                line = label_match.group(1).strip()
            if len(line) > 3 and len(line) < 50 and not any(c.isdigit() for c in line[:5]):
                extracted["merchant"] = line
                break

        if not extracted["merchant"]:
            company_patterns = [
                r"(?:FROM|BILL FROM)[\s:]+([A-Z][A-Za-z\s]+)",
                r"(?:ISSUED BY)[\s:]+([A-Z][A-Za-z\s]+)",
            ]
            for pattern in company_patterns:
                match = re.search(pattern, text, re.IGNORECASE)
                if match:
                    extracted["merchant"] = match.group(1).strip()
                    break

        if not extracted["merchant"] and lines:
            for line in lines:
                if line and len(line) > 3:
                    extracted["merchant"] = line[:50]
                    break

        date_patterns = [
            r"(?:due\s+)?date[:\s]+(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})",
            r"(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})",
        ]
        for pattern in date_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                date_str = match.group(1)
                try:
                    from datetime import datetime
                    for fmt in ["%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y", "%Y-%m-%d"]:
                        try:
                            extracted["due_date"] = datetime.strptime(date_str, fmt).date()
                            break
                        except ValueError:
                            pass
                    if extracted["due_date"]:
                        break
                except Exception:
                    pass

        return extracted if extracted.get("merchant") or extracted.get("amount", 0) > 0 else None
