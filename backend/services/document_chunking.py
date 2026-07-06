"""Document Chunking Service — transforms OCR text into semantic chunks."""

import json
import logging
import re
from datetime import datetime
from typing import Any, Dict, List

logger = logging.getLogger(__name__)


class DocumentChunkingService:
    """Converts OCR/CSV/structured text into semantic chunks for embedding."""

    def __init__(self, chunk_size: int = 512, chunk_overlap: int = 128):
        """
        Initialize chunking service.

        Args:
            chunk_size: Target characters per chunk
            chunk_overlap: Overlap between consecutive chunks for context
        """
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

    def chunk_bill_text(
        self,
        ocr_text: str,
        extracted_data: Dict[str, Any],
        document_metadata: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Create semantic chunks from bill OCR text.

        Preserves key entities (merchant, amount, dates, medicine names, etc.)
        """
        chunks = []
        lines = ocr_text.split("\n")

        # Build contextual header with key data
        merchant = extracted_data.get("merchant", "Unknown")
        amount = extracted_data.get("amount")
        bill_date = extracted_data.get("date", "Unknown")
        category = extracted_data.get("category", "Uncategorized")
        items = extracted_data.get("items", [])

        amount_text = (
            f"Rs.{amount}"
            if isinstance(amount, (int, float))
            else "an amount that was not confidently extracted"
        )
        header = f"Financial Document: Bill from {merchant} dated {bill_date} for {amount_text} in {category} category. "

        # Create summary chunk with key information
        summary_lines = [header]
        if items:
            summary_lines.append(f"Items purchased: {', '.join(items[:10])}")  # First 10 items

        if extracted_data.get("line_items"):
            line_item_summaries = []
            for item in extracted_data["line_items"][:8]:
                label = item.get("label") or "item"
                amount = item.get("amount")
                if amount is not None:
                    line_item_summaries.append(f"{label} ₹{amount}")
            if line_item_summaries:
                summary_lines.append(f"Line items: {', '.join(line_item_summaries)}")

        if extracted_data.get("payment_method"):
            summary_lines.append(f"Payment: {extracted_data['payment_method']}")
        if extracted_data.get("recurring_flag"):
            summary_lines.append("This is a recurring expense.")

        summary_chunk = " ".join(summary_lines)

        chunks.append(
            {
                "chunk_index": 0,
                "chunk_text": summary_chunk,
                "metadata": {
                    "chunk_type": "summary",
                    "merchant": merchant,
                    "amount": float(amount) if isinstance(amount, (int, float)) else None,
                    "amount_details": extracted_data.get("amount_details") or {},
                    "date": bill_date,
                    "category": category,
                    "file_id": document_metadata.get("file_id"),
                },
            }
        )

        # Create detail chunks from OCR lines
        chunk_buffer = []
        buffer_length = 0

        for line in lines:
            line = line.strip()
            if not line:
                continue

            # Add line to buffer
            chunk_buffer.append(line)
            buffer_length += len(line) + 1  # +1 for newline

            # Check if buffer should be flushed
            if buffer_length >= self.chunk_size:
                chunk_text = "\n".join(chunk_buffer)
                chunks.append(
                    {
                        "chunk_index": len(chunks),
                        "chunk_text": chunk_text,
                        "metadata": {
                            "chunk_type": "detail",
                            "merchant": merchant,
                            "date": bill_date,
                            "category": category,
                            "file_id": document_metadata.get("file_id"),
                        },
                    }
                )

                # Reset buffer with overlap
                if buffer_length > self.chunk_overlap:
                    # Keep last ~chunk_overlap chars worth of lines
                    overlap_text = " ".join(chunk_buffer[max(0, len(chunk_buffer) - 2) :])
                    chunk_buffer = [overlap_text] if overlap_text else []
                    buffer_length = len(overlap_text)
                else:
                    chunk_buffer = []
                    buffer_length = 0

        # Final chunk
        if chunk_buffer:
            chunk_text = "\n".join(chunk_buffer)
            chunks.append(
                {
                    "chunk_index": len(chunks),
                    "chunk_text": chunk_text,
                    "metadata": {
                        "chunk_type": "detail",
                        "merchant": merchant,
                        "date": bill_date,
                        "category": category,
                        "file_id": document_metadata.get("file_id"),
                    },
                }
            )

        logger.info(f"Created {len(chunks)} chunks from bill: {merchant}")
        return chunks

    def chunk_csv_expenses(
        self,
        parsed_rows: List[Dict[str, Any]],
        document_metadata: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Create chunks from parsed CSV expense data.

        Each row becomes a concise semantic chunk.
        """
        chunks = []

        # Summary chunk
        chunks.append(
            {
                "chunk_index": 0,
                "chunk_text": (
                    f"Expense spreadsheet with {len(parsed_rows)} entries. "
                    "Contains financial transactions with date, merchant, amount, and category information."
                ),
                "metadata": {
                    "chunk_type": "summary",
                    "file_type": "expense_sheet",
                    "row_count": len(parsed_rows),
                    "file_id": document_metadata.get("file_id"),
                },
            }
        )

        # Group rows by merchant and date for semantic chunks
        merchants = {}
        for row in parsed_rows:
            merchant = row.get("merchant", "Unknown")
            if merchant not in merchants:
                merchants[merchant] = []
            merchants[merchant].append(row)

        chunk_idx = 1

        # Create chunks grouped by merchant
        for merchant, rows in merchants.items():
            for i in range(0, len(rows), 5):  # 5 rows per chunk
                batch = rows[i : i + 5]
                amount_total = sum(float(r.get("amount", 0)) for r in batch)

                chunk_lines = [f"Transactions from {merchant}:"]
                for row in batch:
                    date_str = row.get("date", "Unknown")
                    amount = row.get("amount", 0)
                    category = row.get("category", "Other")
                    desc = row.get("description", "")

                    line = f"  {date_str}: ₹{amount} ({category})"
                    if desc:
                        line += f" - {desc}"
                    chunk_lines.append(line)

                chunk_text = "\n".join(chunk_lines)
                chunks.append(
                    {
                        "chunk_index": chunk_idx,
                        "chunk_text": chunk_text,
                        "metadata": {
                            "chunk_type": "detail",
                            "merchant": merchant,
                            "amount_total": amount_total,
                            "transaction_count": len(batch),
                            "file_id": document_metadata.get("file_id"),
                        },
                    }
                )
                chunk_idx += 1

        logger.info(f"Created {len(chunks)} chunks from {len(parsed_rows)} CSV rows")
        return chunks

    def chunk_bank_statement(
        self,
        ocr_text: str,
        extracted_data: Dict[str, Any],
        document_metadata: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Create chunks from bank statement OCR.

        Focuses on transactions and account summary.
        """
        chunks = []

        # Summary chunk with account information
        account_type = extracted_data.get("account_type", "Bank Account")
        bank_name = extracted_data.get("bank_name", "Unknown Bank")
        statement_period = extracted_data.get("period", "Unknown")

        summary_text = f"Bank statement from {bank_name} for {account_type} ({statement_period}). "

        if extracted_data.get("opening_balance"):
            summary_text += f"Opening balance: ₹{extracted_data['opening_balance']}. "
        if extracted_data.get("closing_balance"):
            summary_text += f"Closing balance: ₹{extracted_data['closing_balance']}. "
        if extracted_data.get("total_credits"):
            summary_text += f"Total credits: ₹{extracted_data['total_credits']}. "
        if extracted_data.get("total_debits"):
            summary_text += f"Total debits: ₹{extracted_data['total_debits']}. "

        chunks.append(
            {
                "chunk_index": 0,
                "chunk_text": summary_text,
                "metadata": {
                    "chunk_type": "summary",
                    "document_type": "bank_statement",
                    "bank": bank_name,
                    "period": statement_period,
                    "file_id": document_metadata.get("file_id"),
                },
            }
        )

        # Create chunks for transaction detail sections
        lines = ocr_text.split("\n")
        chunk_buffer = []
        buffer_length = 0

        for line in lines:
            line = line.strip()
            if not line:
                continue

            chunk_buffer.append(line)
            buffer_length += len(line) + 1

            if buffer_length >= self.chunk_size:
                chunk_text = "\n".join(chunk_buffer)
                chunks.append(
                    {
                        "chunk_index": len(chunks),
                        "chunk_text": chunk_text,
                        "metadata": {
                            "chunk_type": "transaction",
                            "document_type": "bank_statement",
                            "bank": bank_name,
                            "file_id": document_metadata.get("file_id"),
                        },
                    }
                )

                if buffer_length > self.chunk_overlap:
                    overlap_text = " ".join(chunk_buffer[max(0, len(chunk_buffer) - 2) :])
                    chunk_buffer = [overlap_text] if overlap_text else []
                    buffer_length = len(overlap_text)
                else:
                    chunk_buffer = []
                    buffer_length = 0

        # Final chunk
        if chunk_buffer:
            chunks.append(
                {
                    "chunk_index": len(chunks),
                    "chunk_text": "\n".join(chunk_buffer),
                    "metadata": {
                        "chunk_type": "transaction",
                        "document_type": "bank_statement",
                        "bank": bank_name,
                        "file_id": document_metadata.get("file_id"),
                    },
                }
            )

        logger.info(f"Created {len(chunks)} chunks from bank statement")
        return chunks

    def create_chunks(
        self,
        content: str | Dict[str, Any],
        document_type: str,
        extracted_data: Dict[str, Any],
        document_metadata: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Route to appropriate chunking strategy based on document type.

        Args:
            content: OCR text or parsed data
            document_type: "bill", "bank_statement", "csv", etc.
            extracted_data: Structured extracted fields
            document_metadata: File metadata

        Returns:
            List of semantic chunks with metadata.
        """
        if document_type in ("bill", "invoice", "receipt"):
            if isinstance(content, str):
                return self.chunk_bill_text(content, extracted_data, document_metadata)

        elif document_type == "expense_sheet":
            if isinstance(content, list):
                return self.chunk_csv_expenses(content, document_metadata)

        elif document_type == "bank_statement":
            if isinstance(content, str):
                return self.chunk_bank_statement(content, extracted_data, document_metadata)

        # Fallback: generic text chunking
        if isinstance(content, str):
            return self._generic_chunk_text(content, document_type, document_metadata)

        logger.warning(f"Could not chunk document type: {document_type}")
        return []

    def _generic_chunk_text(
        self,
        text: str,
        document_type: str,
        document_metadata: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Generic text chunking fallback."""
        chunks = []
        lines = text.split("\n")
        chunk_buffer = []
        buffer_length = 0

        for line in lines:
            line = line.strip()
            if not line:
                continue

            chunk_buffer.append(line)
            buffer_length += len(line) + 1

            if buffer_length >= self.chunk_size:
                chunk_text = "\n".join(chunk_buffer)
                chunks.append(
                    {
                        "chunk_index": len(chunks),
                        "chunk_text": chunk_text,
                        "metadata": {
                            "chunk_type": "generic",
                            "document_type": document_type,
                            "file_id": document_metadata.get("file_id"),
                        },
                    }
                )

                if buffer_length > self.chunk_overlap:
                    overlap_text = " ".join(chunk_buffer[max(0, len(chunk_buffer) - 2) :])
                    chunk_buffer = [overlap_text] if overlap_text else []
                    buffer_length = len(overlap_text)
                else:
                    chunk_buffer = []
                    buffer_length = 0

        if chunk_buffer:
            chunks.append(
                {
                    "chunk_index": len(chunks),
                    "chunk_text": "\n".join(chunk_buffer),
                    "metadata": {
                        "chunk_type": "generic",
                        "document_type": document_type,
                        "file_id": document_metadata.get("file_id"),
                    },
                }
            )

        logger.info(f"Created {len(chunks)} generic chunks from {document_type}")
        return chunks
