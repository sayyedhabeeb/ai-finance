"""Financial Document Manager — orchestrates document lifecycle."""

import logging
import hashlib
import time
from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import uuid4

import pdfplumber
import pytesseract
import os
from PIL import Image
from io import BytesIO

# Configure Tesseract Path on Windows/etc. if provided in environment
tesseract_path = os.getenv("TESSERACT_PATH")
if tesseract_path:
    pytesseract.pytesseract.tesseract_cmd = tesseract_path


from backend.services.document_storage import DocumentStorageService
from backend.services.document_chunking import DocumentChunkingService
from backend.services.expense_service import ExpenseService
from backend.observability.metrics import OCR_FAILURES_TOTAL, WEAVIATE_QUERY_LATENCY_SECONDS

logger = logging.getLogger(__name__)


class FinancialDocumentManager:
    """Manages complete lifecycle of financial documents: upload, OCR, parse, chunk."""

    def __init__(self, db, weaviate_client=None):
        """Initialize with database connection and optional Weaviate client."""
        self.db = db
        self.weaviate = weaviate_client
        self.storage = DocumentStorageService()
        self.chunking = DocumentChunkingService()
        self.expense_service = ExpenseService(db)

    async def upload_financial_document(
        self,
        user_id: str,
        filename: str,
        file_content: bytes,
    ) -> Dict[str, Any]:
        """
        Upload and process a financial document.

        Supports: PDF, PNG, JPG, JPEG, CSV, XLSX

        Returns:
            {
                "status": "success" | "error",
                "file_id": unique file identifier,
                "document_type": detected or inferred type,
                "extracted": extracted structured data,
                "chunks": number of semantic chunks created,
                "error": error message if failed
            }
        """
        try:
            # Determine file type
            file_ext = filename.split(".")[-1].lower()

            if file_ext == "pdf":
                document_type = "bill"  # Default for PDFs
                ocr_status = "pending"
            elif file_ext in ("png", "jpg", "jpeg"):
                document_type = "bill"  # Default for images
                ocr_status = "pending"
            elif file_ext in ("csv", "xlsx"):
                document_type = "expense_sheet"
                ocr_status = "pending"
            else:
                OCR_FAILURES_TOTAL.labels(
                    source="financial_document_manager",
                    reason="unsupported_format",
                ).inc()
                logger.warning(
                    "Unsupported financial document format user_id=%s filename=%s file_ext=%s",
                    user_id,
                    filename,
                    file_ext,
                )
                return {
                    "status": "error",
                    "error": f"Unsupported file format: {file_ext}",
                }

            file_hash = hashlib.sha256(file_content).hexdigest()
            existing = await self.db.fetch_one(
                """
                SELECT file_id, original_filename, upload_timestamp
                FROM financial_documents
                WHERE user_id = $1 AND file_hash = $2
                LIMIT 1
                """,
                user_id,
                file_hash,
            )
            if existing:
                logger.info("Duplicate financial document upload user_id=%s filename=%s", user_id, filename)
                return {
                    "status": "duplicate",
                    "error": "already uploaded bill",
                    "message": "already uploaded bill",
                    "file_id": existing["file_id"],
                    "filename": existing["original_filename"],
                    "upload_timestamp": (
                        existing["upload_timestamp"].isoformat()
                        if existing["upload_timestamp"] else None
                    ),
                }

            await self.expense_service._ensure_user_exists(user_id)

            # Store file
            storage_result = self.storage.store_document(
                user_id=user_id,
                filename=filename,
                file_content=file_content,
                document_type=document_type,
            )

            file_id = storage_result["file_id"]

            # Save document metadata to database
            doc_id = await self._save_document_metadata(
                user_id=user_id,
                file_id=file_id,
                filename=filename,
                document_type=document_type,
                file_format=file_ext,
                file_path=storage_result["file_path"],
                file_size_bytes=storage_result["file_size_bytes"],
                ocr_status=ocr_status,
                file_hash=file_hash,
            )

            # Process document based on type
            if file_ext == "pdf":
                return await self._process_pdf(
                    user_id, doc_id, file_id, file_content, filename
                )
            elif file_ext in ("png", "jpg", "jpeg"):
                return await self._process_image(
                    user_id, doc_id, file_id, file_content, filename
                )
            elif file_ext in ("csv", "xlsx"):
                return await self._process_spreadsheet(
                    user_id, doc_id, file_id, file_content, filename, file_ext
                )

        except Exception as exc:
            OCR_FAILURES_TOTAL.labels(source="financial_document_manager", reason=type(exc).__name__).inc()
            logger.exception("Failed to upload document for user %s", user_id)
            return {"status": "error", "error": str(exc)}

    async def _process_pdf(
        self,
        user_id: str,
        doc_id: str,
        file_id: str,
        file_content: bytes,
        filename: str,
    ) -> Dict[str, Any]:
        """Extract text from PDF using pdfplumber."""
        try:
            ocr_text = ""

            with pdfplumber.open(BytesIO(file_content)) as pdf:
                for page in pdf.pages:
                    ocr_text += (page.extract_text() or "") + "\n"
            if not ocr_text.strip():
                raise ValueError("PDF did not contain readable text")

            # Parse bill text
            extracted_data = self._parse_bill_text(ocr_text)

            # Save OCR status and extracted data
            await self.db.execute(
                """
                UPDATE financial_documents
                SET ocr_status = $1, extracted_data = $2, updated_at = NOW()
                WHERE id = $3
                """,
                "completed",
                extracted_data,
                doc_id,
            )

            # Create chunks
            chunks = self.chunking.create_chunks(
                content=ocr_text,
                document_type="bill",
                extracted_data=extracted_data,
                document_metadata={"file_id": file_id},
            )

            # Save chunks to database and Weaviate
            chunk_count = await self._save_chunks(user_id, doc_id, chunks)

            # Save as expense if valid
            if extracted_data.get("merchant") and extracted_data.get("amount"):
                await self._save_as_expense(user_id, extracted_data, file_id)

            logger.info(
                f"Processed PDF: {filename}, created {chunk_count} chunks, "
                f"extracted: {extracted_data.get('merchant')}"
            )

            return {
                "status": "success",
                "file_id": file_id,
                "document_type": "bill",
                "extracted": extracted_data,
                "chunks": chunk_count,
            }

        except Exception as exc:
            OCR_FAILURES_TOTAL.labels(source="financial_document_pdf", reason=type(exc).__name__).inc()
            logger.exception("Failed to process PDF file_id=%s filename=%s", file_id, filename)
            await self.db.execute(
                "UPDATE financial_documents SET ocr_status = $1, updated_at = NOW() WHERE id = $2",
                "failed",
                doc_id,
            )
            return {"status": "error", "error": f"PDF processing failed: {exc}"}

    async def _process_image(
        self,
        user_id: str,
        doc_id: str,
        file_id: str,
        file_content: bytes,
        filename: str,
    ) -> Dict[str, Any]:
        """Extract text from image using pytesseract."""
        try:
            # Extract text using pytesseract
            image = Image.open(BytesIO(file_content))
            ocr_text = pytesseract.image_to_string(image)
            if not ocr_text.strip():
                raise ValueError("OCR did not extract readable text")

            # Parse bill text
            extracted_data = self._parse_bill_text(ocr_text)

            # Save OCR status
            await self.db.execute(
                """
                UPDATE financial_documents
                SET ocr_status = $1, extracted_data = $2, updated_at = NOW()
                WHERE id = $3
                """,
                "completed",
                extracted_data,
                doc_id,
            )

            # Create chunks
            chunks = self.chunking.create_chunks(
                content=ocr_text,
                document_type="bill",
                extracted_data=extracted_data,
                document_metadata={"file_id": file_id},
            )

            # Save chunks
            chunk_count = await self._save_chunks(user_id, doc_id, chunks)

            # Save as expense
            if extracted_data.get("merchant") and extracted_data.get("amount"):
                await self._save_as_expense(user_id, extracted_data, file_id)

            logger.info(
                f"Processed image: {filename}, created {chunk_count} chunks, "
                f"extracted: {extracted_data.get('merchant')}"
            )

            return {
                "status": "success",
                "file_id": file_id,
                "document_type": "bill",
                "extracted": extracted_data,
                "chunks": chunk_count,
            }

        except Exception as exc:
            OCR_FAILURES_TOTAL.labels(source="financial_document_image", reason=type(exc).__name__).inc()
            logger.exception("Failed to process image file_id=%s filename=%s", file_id, filename)
            await self.db.execute(
                "UPDATE financial_documents SET ocr_status = $1, updated_at = NOW() WHERE id = $2",
                "failed",
                doc_id,
            )
            return {"status": "error", "error": f"Image processing failed: {exc}"}

    async def _process_spreadsheet(
        self,
        user_id: str,
        doc_id: str,
        file_id: str,
        file_content: bytes,
        filename: str,
        file_ext: str,
    ) -> Dict[str, Any]:
        """Parse CSV or XLSX expense spreadsheet."""
        try:
            import pandas as pd

            # Read spreadsheet
            if file_ext == "csv":
                df = pd.read_csv(BytesIO(file_content))
            else:  # xlsx
                df = pd.read_excel(BytesIO(file_content))

            # Normalize columns
            rows = self._normalize_spreadsheet_rows(df)

            # Update document status
            await self.db.execute(
                """
                UPDATE financial_documents
                SET ocr_status = $1, extracted_data = $2, updated_at = NOW()
                WHERE id = $3
                """,
                "completed",
                {"rows_parsed": len(rows)},
                doc_id,
            )

            # Create chunks
            chunks = self.chunking.create_chunks(
                content=rows,
                document_type="expense_sheet",
                extracted_data={"rows": len(rows)},
                document_metadata={"file_id": file_id},
            )

            # Save chunks
            chunk_count = await self._save_chunks(user_id, doc_id, chunks)

            # Save individual expenses
            expense_count = 0
            for row in rows:
                try:
                    await self._save_as_expense(user_id, row, file_id)
                    expense_count += 1
                except Exception as exc:
                    logger.warning(f"Failed to save row as expense: {exc}")

            logger.info(
                f"Processed spreadsheet: {filename}, "
                f"created {chunk_count} chunks, saved {expense_count} expenses"
            )

            return {
                "status": "success",
                "file_id": file_id,
                "document_type": "expense_sheet",
                "extracted": {"rows_parsed": len(rows), "expenses_saved": expense_count},
                "chunks": chunk_count,
            }

        except Exception as exc:
            OCR_FAILURES_TOTAL.labels(source="financial_document_spreadsheet", reason=type(exc).__name__).inc()
            logger.exception("Failed to process spreadsheet file_id=%s filename=%s", file_id, filename)
            await self.db.execute(
                "UPDATE financial_documents SET ocr_status = $1, updated_at = NOW() WHERE id = $2",
                "failed",
                doc_id,
            )
            return {"status": "error", "error": f"Spreadsheet processing failed: {exc}"}

    def _parse_bill_text(self, text: str) -> Dict[str, Any]:
        """Parse OCR bill text to extract structured data."""
        import re

        def parse_amount(raw_amount: str) -> float | None:
            match = re.search(r"\d[\d,]*(?:\.\d{1,2})?", raw_amount)
            if not match:
                return None
            try:
                return float(match.group(0).replace(",", ""))
            except ValueError:
                return None

        lines = [line.strip() for line in text.split("\n") if line.strip()]
        data = {
            "merchant": None,
            "amount": None,
            "date": None,
            "category": "uncategorized",
            "items": [],
            "payment_method": None,
            "recurring_flag": False,
            "line_items": [],
            "amount_details": {},
        }

        def is_total_line(line: str) -> bool:
            return bool(re.search(
                r"\b(?:grand total|total amount|invoice total|net payable|amount payable|net amount|amount due|balance due|total payable|bill total|amount paid)\b",
                line,
                re.IGNORECASE,
            ))

        amount_candidates = []
        for line in lines:
            total_match = re.search(
                r"(?:grand\s*total|net\s*total|total\s*amount|amount\s*paid|total\s*payable|net\s*payable|amount\s*due|balance\s*due|invoice\s*total|bill\s*total)[:\s]*[₹Rs\.:\s]*([\d,]+(?:\.\d{1,2})?)",
                line,
                re.IGNORECASE,
            )
            if total_match:
                amount = parse_amount(total_match.group(1))
                if amount is not None:
                    data["amount"] = amount
                    amount_candidates.append((line, amount, True))
            else:
                match = re.search(
                    r"(?:₹|Rs\.?|INR|\$)\s*([\d,]+(?:\.\d{1,2})?)",
                    line,
                    re.IGNORECASE,
                )
                if match:
                    amount = parse_amount(match.group(1))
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
                    data["line_items"].append(
                        {"label": label, "amount": item_amount, "source_line": line}
                    )

        if data["amount"] is None and amount_candidates:
            data["amount"] = max(amount for _, amount, _ in amount_candidates)

        if data["amount"] is None:
            data["amount"] = 0.0

        if data["line_items"]:
            data["amount_details"] = {
                "total": float(data["amount"]),
                "items": data["line_items"],
                "subtotal": float(sum(item["amount"] for item in data["line_items"])),
            }
        else:
            data["amount_details"] = {"total": float(data["amount"])}

        date_match = re.search(r"(\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4})", text)
        if date_match:
            data["date"] = date_match.group(1)

        merchant_keywords = [
            "invoice to", "bill from", "merchant:", "retailer:",
            "store:", "supplier:", "vendor:"
        ]
        for keyword in merchant_keywords:
            pattern = re.compile(rf"{keyword}\s*([^\n]+)", re.IGNORECASE)
            match = pattern.search(text)
            if match:
                data["merchant"] = match.group(1).strip()[:100]
                break

        if not data["merchant"]:
            for line in lines[:10]:
                if 5 < len(line) < 100:
                    data["merchant"] = line
                    break

        text_lower = text.lower()
        category_keywords = {
            "medical": ["pharmacy", "apollo", "hospital", "doctor", "medicine"],
            "groceries": ["supermarket", "grocery", "mart", "store"],
            "utilities": ["electricity", "water", "gas", "power"],
            "subscription": ["netflix", "prime", "spotify", "subscription"],
            "restaurant": ["restaurant", "cafe", "food", "pizza"],
            "travel": ["uber", "taxi", "travel", "flight"],
        }
        for category, keywords in category_keywords.items():
            if any(kw in text_lower for kw in keywords):
                data["category"] = category
                break

        recurring_keywords = ["monthly", "recurring", "subscription", "renewal"]
        data["recurring_flag"] = any(kw in text_lower for kw in recurring_keywords)

        return data

    def _normalize_spreadsheet_rows(self, df) -> List[Dict[str, Any]]:
        """Normalize spreadsheet column names and convert to list of dicts."""
        import pandas as pd

        # Common column name mappings
        column_mapping = {
            "date": ["date", "Date", "transaction_date", "Transaction Date", "bill_date"],
            "merchant": ["merchant", "Merchant", "vendor", "Vendor", "store", "Store"],
            "amount": ["amount", "Amount", "value", "Value", "total", "Total"],
            "category": ["category", "Category", "type", "Type", "expense_type"],
            "description": ["description", "Description", "notes", "Notes"],
        }

        # Rename columns
        normalized_df = df.copy()
        for target, sources in column_mapping.items():
            for source in sources:
                if source in normalized_df.columns:
                    normalized_df.rename(columns={source: target}, inplace=True)
                    break

        # Convert to list of dicts
        rows = normalized_df.fillna("").to_dict("records")
        return rows

    async def _save_document_metadata(
        self,
        user_id: str,
        file_id: str,
        filename: str,
        document_type: str,
        file_format: str,
        file_path: str,
        file_size_bytes: int,
        ocr_status: str,
        file_hash: str,
    ) -> str:
        """Save document metadata to database."""
        doc_id = str(uuid4())

        await self.db.execute(
            """
            INSERT INTO financial_documents (
                id, user_id, file_id, original_filename, document_type,
                file_format, file_path, file_size_bytes, ocr_status, file_hash
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            """,
            doc_id,
            user_id,
            file_id,
            filename,
            document_type,
            file_format,
            file_path,
            file_size_bytes,
            ocr_status,
            file_hash,
        )

        return doc_id

    async def _save_chunks(
        self,
        user_id: str,
        doc_id: str,
        chunks: List[Dict[str, Any]],
    ) -> int:
        """Save document chunks to database."""
        for chunk in chunks:
            chunk_id = str(uuid4())
            checksum = hashlib.sha256(chunk["chunk_text"].encode("utf-8")).hexdigest()
            metadata = {**chunk["metadata"], "checksum": checksum}

            await self.db.execute(
                """
                INSERT INTO financial_document_chunks (
                    id, document_id, user_id, chunk_index, chunk_text, metadata, checksum
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7)
                """,
                chunk_id,
                doc_id,
                user_id,
                chunk["chunk_index"],
                chunk["chunk_text"],
                metadata,
                checksum,
            )
            chunk["metadata"] = metadata

            # TODO: Add to Weaviate when integrated
            if self.weaviate:
                try:
                    start = time.perf_counter()
                    await self._index_chunk_in_weaviate(
                        user_id, chunk_id, chunk, doc_id
                    )
                    WEAVIATE_QUERY_LATENCY_SECONDS.labels(
                        operation="index",
                        collection="FinancialDocumentChunk",
                        status="success",
                    ).observe(time.perf_counter() - start)
                except Exception as exc:
                    WEAVIATE_QUERY_LATENCY_SECONDS.labels(
                        operation="index",
                        collection="FinancialDocumentChunk",
                        status="failure",
                    ).observe(time.perf_counter() - start if "start" in locals() else 0)
                    logger.warning("Failed to index chunk in Weaviate: %s", exc, exc_info=True)

        logger.info(f"Saved {len(chunks)} chunks for document {doc_id}")
        return len(chunks)

    async def _index_chunk_in_weaviate(
        self,
        user_id: str,
        chunk_id: str,
        chunk: Dict[str, Any],
        doc_id: str,
    ) -> None:
        """Index document chunk in Weaviate."""
        if not self.weaviate:
            logger.warning("Weaviate client unavailable - skipping chunk indexing")
            return

        try:
            from backend.rag.financial.weaviate_client import FinancialWeaviateClient
            
            financial_client = FinancialWeaviateClient()
            financial_client._client = self.weaviate
            
            # Extract metadata from chunk
            metadata = chunk.get("metadata", {})
            
            # Insert chunk with proper schema
            financial_client.insert_chunk(
                user_id=user_id,
                document_id=str(doc_id),
                chunk_id=chunk_id,
                text=chunk.get("chunk_text", ""),
                vector=None,  # Vector will be computed by RAG pipeline if needed
                metadata={
                    "merchant": metadata.get("merchant", ""),
                    "amount": float(metadata.get("amount") or 0.0),
                    "category": metadata.get("category", ""),
                    "document_type": metadata.get("document_type", "bill"),
                    "source_type": metadata.get("source_type", "upload"),
                    "document_date": metadata.get("document_date", ""),
                    "file_id": metadata.get("file_id", ""),
                    "checksum": metadata.get("checksum", ""),
                }
            )
            await self.db.execute(
                "UPDATE financial_document_chunks SET embedding_id = $1 WHERE id = $2",
                chunk_id,
                chunk_id,
            )
            logger.debug(
                "Indexed chunk in Weaviate chunk_id=%s document_id=%s user_id=%s",
                chunk_id,
                doc_id,
                user_id,
            )
        except Exception as exc:
            logger.error(
                "Failed to index chunk in Weaviate: %s",
                exc,
                exc_info=True,
            )
            raise

    async def _save_as_expense(
        self,
        user_id: str,
        data: Dict[str, Any],
        file_id: str,
    ) -> None:
        """Save extracted data as an expense entry."""
        from decimal import Decimal

        merchant = data.get("merchant") or "Unknown"
        amount = data.get("amount")

        if not amount:
            logger.warning(f"Skipping expense: no amount found")
            return

        category = data.get("category", "uncategorized")
        date_str = data.get("date")
        recurring_flag = data.get("recurring_flag", False)

        # Insert expense
        expense_id = str(uuid4())
        await self.db.execute(
            """
            INSERT INTO expenses (
                id, user_id, merchant, amount, category, frequency,
                recurring_flag, status, raw_data, created_at, updated_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, NOW(), NOW())
            """,
            expense_id,
            user_id,
            merchant,
            Decimal(str(amount)),
            category,
            "monthly" if recurring_flag else "one-time",
            recurring_flag,
            "pending",
            {"file_id": file_id, "extracted_at": datetime.utcnow().isoformat()},
        )

        logger.info(f"Saved expense: {merchant} ₹{amount} for user {user_id}")
