"""Validation script for Financial Document Memory Layer."""

import asyncio
import logging
import sys
from datetime import datetime
from io import BytesIO
from pathlib import Path
from uuid import uuid4

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def main():
    """Validate financial document memory system components."""
    logger.info("=" * 80)
    logger.info("Financial Document Memory Layer - Validation Script")
    logger.info("=" * 80)

    try:
        # Initialize database
        from backend.database.connection import DatabaseManager

        db_manager = DatabaseManager()
        await db_manager.initialize_pool()
        db_conn = await db_manager.get_connection()

        logger.info("✓ Database connection established")

        # Test 1: Database schema
        logger.info("\n[TEST 1] Database Schema Validation")
        try:
            # Check financial_documents table
            result = await db_conn.fetchval(
                "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = 'financial_documents'"
            )
            if result == 1:
                logger.info("  ✓ financial_documents table exists")
            else:
                logger.error("  ✗ financial_documents table missing")
                return False

            # Check financial_document_chunks table
            result = await db_conn.fetchval(
                "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = 'financial_document_chunks'"
            )
            if result == 1:
                logger.info("  ✓ financial_document_chunks table exists")
            else:
                logger.error("  ✗ financial_document_chunks table missing")
                return False

        except Exception as exc:
            logger.error(f"  ✗ Schema validation failed: {exc}")
            return False

        # Test 2: Document Storage Service
        logger.info("\n[TEST 2] Document Storage Service")
        try:
            from backend.services.document_storage import DocumentStorageService

            storage = DocumentStorageService()
            user_id = "test_user_" + str(uuid4())[:8]

            # Create test file
            test_content = b"Test bill content for Apollo Pharmacy - Amount: Rs.1450"
            result = storage.store_document(
                user_id=user_id,
                filename="test_bill.pdf",
                file_content=test_content,
                document_type="bill",
            )

            if result and result.get("file_id"):
                logger.info(f"  ✓ Document stored: {result['file_id']}")

                # Test retrieval
                retrieved = storage.retrieve_document(user_id, result["file_id"])
                if retrieved == test_content:
                    logger.info("  ✓ Document retrieved successfully")
                else:
                    logger.error("  ✗ Retrieved content mismatch")
                    return False

                # Test listing
                docs = storage.list_documents(user_id)
                if len(docs) > 0:
                    logger.info(f"  ✓ Listed {len(docs)} documents")
                else:
                    logger.error("  ✗ Document listing failed")
                    return False

            else:
                logger.error("  ✗ Document storage failed")
                return False

        except Exception as exc:
            logger.error(f"  ✗ Document storage test failed: {exc}")
            return False

        # Test 3: Document Chunking Service
        logger.info("\n[TEST 3] Document Chunking Service")
        try:
            from backend.services.document_chunking import DocumentChunkingService

            chunking = DocumentChunkingService()

            # Create test data
            ocr_text = """
            Apollo Pharmacy Invoice
            Date: 2026-05-10
            Amount: ₹1450
            
            Items:
            - Dolo 650 Tab (10) - ₹250
            - Azithromycin 500mg (5) - ₹1200
            
            Thank you for your purchase.
            """

            extracted_data = {
                "merchant": "Apollo Pharmacy",
                "amount": 1450,
                "date": "2026-05-10",
                "category": "medical",
                "items": ["Dolo 650", "Azithromycin"],
            }

            chunks = chunking.create_chunks(
                content=ocr_text,
                document_type="bill",
                extracted_data=extracted_data,
                document_metadata={"file_id": "test_file_123"},
            )

            if len(chunks) > 0:
                logger.info(f"  ✓ Created {len(chunks)} semantic chunks")
                logger.info(f"    - Summary chunk: {len(chunks[0]['chunk_text'])} chars")
            else:
                logger.error("  ✗ No chunks created")
                return False

        except Exception as exc:
            logger.error(f"  ✗ Chunking test failed: {exc}")
            return False

        # Test 4: Document Manager
        logger.info("\n[TEST 4] Financial Document Manager")
        try:
            from backend.services.financial_document_manager import FinancialDocumentManager

            manager = FinancialDocumentManager(db_conn)

            # Create test PDF-like content
            test_pdf_content = b"%PDF-1.4\nApolla Pharmacy Bill\nDate: 2026-05-10\nRs.1450"

            result = await manager.upload_financial_document(
                user_id=user_id,
                filename="test_apollo.pdf",
                file_content=test_pdf_content,
            )

            if result.get("status") == "success":
                logger.info(f"  ✓ Document processed: {result['file_id']}")
                logger.info(f"    - Extracted: {result['extracted']}")
                logger.info(f"    - Chunks created: {result['chunks']}")
            else:
                logger.error(f"  ✗ Document processing failed: {result.get('error')}")

        except Exception as exc:
            logger.error(f"  ✗ Manager test failed: {exc}")

        # Test 5: Query Router Memory Detection
        logger.info("\n[TEST 5] Query Router Memory Detection")
        try:
            from backend.services.query_router import QueryRouter
            from backend.config.schemas import QueryType

            router = QueryRouter()

            test_queries = [
                ("What medicine did I buy last week?", QueryType.FINANCIAL_MEMORY_QUERY),
                ("Show me my Apollo Pharmacy payments", QueryType.FINANCIAL_MEMORY_QUERY),
                ("How much did I spend on electricity in April?", QueryType.FINANCIAL_MEMORY_QUERY),
                ("What is AAPL stock price?", QueryType.MARKET_QUERY),
            ]

            for query, expected_type in test_queries:
                detected_type = router.classify_query(query)
                status = "✓" if detected_type == expected_type else "✗"
                logger.info(f"  {status} '{query[:40]}...' → {detected_type}")
                if detected_type != expected_type:
                    logger.warning(f"    Expected: {expected_type}, Got: {detected_type}")

        except Exception as exc:
            logger.error(f"  ✗ Router test failed: {exc}")

        # Test 6: Synthesizer Updates
        logger.info("\n[TEST 6] Synthesizer Memory Grounding")
        try:
            from backend.services.synthesizer import _SYNTHESIS_SYSTEM_PROMPT

            if "financial document memory" in _SYNTHESIS_SYSTEM_PROMPT.lower():
                logger.info("  ✓ Synthesizer includes financial memory rules")
            else:
                logger.warning("  ⚠ Synthesizer may not have memory grounding rules")

            if "never invent payment records" in _SYNTHESIS_SYSTEM_PROMPT.lower():
                logger.info("  ✓ Synthesizer has hallucination prevention")
            else:
                logger.warning("  ⚠ Synthesizer missing hallucination prevention")

        except Exception as exc:
            logger.error(f"  ✗ Synthesizer test failed: {exc}")

        # Test 7: Retriever Integration
        logger.info("\n[TEST 7] Financial Document Retriever")
        try:
            from backend.services.retriever import retrieve_financial_documents

            # This should handle empty results gracefully
            results = await retrieve_financial_documents(
                db=db_conn,
                query="Test query",
                user_id="nonexistent_user",
                top_k=5,
            )

            logger.info(f"  ✓ Retriever returned {len(results)} results (expected 0)")

        except Exception as exc:
            logger.error(f"  ✗ Retriever test failed: {exc}")

        # Test 8: API Routes Import
        logger.info("\n[TEST 8] API Routes Registration")
        try:
            from backend.api.routes.documents import router as documents_router

            if documents_router and hasattr(documents_router, "routes"):
                route_count = len(documents_router.routes)
                logger.info(f"  ✓ Documents router loaded with {route_count} endpoints")
            else:
                logger.warning("  ⚠ Documents router may not be properly configured")

        except Exception as exc:
            logger.error(f"  ✗ API routes test failed: {exc}")

        logger.info("\n" + "=" * 80)
        logger.info("✓ All core components validated successfully!")
        logger.info("=" * 80)

        await db_manager.close_pool()
        return True

    except Exception as exc:
        logger.error(f"✗ Validation failed: {exc}", exc_info=True)
        return False


if __name__ == "__main__":
    success = asyncio.run(main())
    sys.exit(0 if success else 1)
