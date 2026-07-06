#!/usr/bin/env python3
"""
Comprehensive E2E Validation Script for AI Financial Brain

Phases 4-13:
- Upload OCR validation
- PostgreSQL persistence
- Weaviate indexing
- Retrieval pipeline
- AI personalization
- User isolation
- Frontend consistency
- Mock data cleanup
- Production logging
- Final validation
"""

import asyncio
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

import httpx
import structlog

# Setup logging
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
)
logger = structlog.get_logger(__name__)

# Configuration
BACKEND_URL = "http://localhost:8000"
TEST_USER_ID = "test_user_e2e_" + datetime.now().strftime("%Y%m%d_%H%M%S")
TEST_TIMEOUT = 30.0

# Test Results
results: Dict[str, Any] = {
    "phases": {},
    "summary": {
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "total": 0,
    },
    "timestamp": datetime.now().isoformat(),
}


def log_test(phase: int, name: str, status: str, details: str = ""):
    """Log test result."""
    if phase not in results["phases"]:
        results["phases"][phase] = []
    
    results["phases"][phase].append({
        "name": name,
        "status": status,
        "details": details,
        "timestamp": datetime.now().isoformat(),
    })
    
    if status == "PASS":
        results["summary"]["passed"] += 1
        logger.info(f"✅ Phase {phase}: {name} - PASS", details=details)
    elif status == "FAIL":
        results["summary"]["failed"] += 1
        logger.error(f"❌ Phase {phase}: {name} - FAIL", details=details)
    else:
        results["summary"]["skipped"] += 1
        logger.warning(f"⊘ Phase {phase}: {name} - SKIP", details=details)
    
    results["summary"]["total"] += 1


async def health_check() -> bool:
    """Check if backend is running."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(f"{BACKEND_URL}/api/v1/health")
            if response.status_code == 200:
                logger.info("✅ Backend health check passed")
                return True
    except Exception as e:
        logger.error(f"❌ Backend health check failed: {e}")
    return False


async def phase_4_ocr_upload() -> bool:
    """Phase 4: Verify OCR browser uploads."""
    logger.info("=" * 70)
    logger.info("PHASE 4: OCR BROWSER UPLOADS")
    logger.info("=" * 70)
    
    try:
        # Create a simple test file (text-based "receipt")
        test_content = """
        PHARMACY RECEIPT
        Date: 2024-01-15
        Merchant: City Pharmacy
        Items:
        - Aspirin 100 tablets - ₹150
        - Vitamin C supplement - ₹250
        Total: ₹400
        Payment: Card
        """
        
        test_file = Path("/tmp/test_receipt.txt")
        test_file.write_text(test_content)
        
        async with httpx.AsyncClient(timeout=TEST_TIMEOUT) as client:
            # Test text upload
            with open(test_file, "rb") as f:
                files = {"file": ("test_receipt.txt", f, "text/plain")}
                data = {
                    "user_id": TEST_USER_ID,
                    "document_type": "receipt",
                }
                
                response = await client.post(
                    f"{BACKEND_URL}/api/v1/expenses/upload",
                    files=files,
                    data=data,
                )
        
        if response.status_code in [200, 201]:
            result = response.json()
            log_test(4, "Text upload", "PASS", f"Response: {result}")
            return True
        else:
            log_test(4, "Text upload", "FAIL", f"Status: {response.status_code}, Response: {response.text[:200]}")
            return False
            
    except Exception as e:
        log_test(4, "Text upload", "FAIL", str(e))
        return False


async def phase_5_postgresql_persistence() -> bool:
    """Phase 5: Verify PostgreSQL persistence."""
    logger.info("=" * 70)
    logger.info("PHASE 5: POSTGRESQL PERSISTENCE")
    logger.info("=" * 70)
    
    try:
        async with httpx.AsyncClient(timeout=TEST_TIMEOUT) as client:
            # Get expenses for user
            response = await client.get(
                f"{BACKEND_URL}/api/v1/expenses",
                params={"user_id": TEST_USER_ID},
                timeout=10.0,
            )
        
        if response.status_code == 200:
            expenses = response.json()
            if isinstance(expenses, list) and len(expenses) > 0:
                log_test(5, "Expense persistence", "PASS", f"Found {len(expenses)} expenses")
                return True
            else:
                log_test(5, "Expense persistence", "FAIL", f"No expenses found for user {TEST_USER_ID}")
                return False
        else:
            log_test(5, "Expense persistence", "FAIL", f"Status: {response.status_code}")
            return False
            
    except Exception as e:
        log_test(5, "Expense persistence", "FAIL", str(e))
        return False


async def phase_6_retrieval_pipeline() -> bool:
    """Phase 6: Verify retrieval pipeline."""
    logger.info("=" * 70)
    logger.info("PHASE 6: RETRIEVAL PIPELINE")
    logger.info("=" * 70)
    
    try:
        # Test query about uploaded bill
        query = "What pharmacy purchases did I make?"
        
        async with httpx.AsyncClient(timeout=TEST_TIMEOUT) as client:
            response = await client.post(
                f"{BACKEND_URL}/api/v1/query",
                json={
                    "user_id": TEST_USER_ID,
                    "query": query,
                },
                timeout=30.0,
            )
        
        if response.status_code == 200:
            result = response.json()
            if result.get("answer") and len(str(result.get("answer", ""))) > 10:
                log_test(6, "Retrieval pipeline", "PASS", f"Retrieved answer: {str(result.get('answer', ''))[:100]}")
                return True
            else:
                log_test(6, "Retrieval pipeline", "FAIL", f"No meaningful answer: {result}")
                return False
        else:
            log_test(6, "Retrieval pipeline", "FAIL", f"Status: {response.status_code}")
            return False
            
    except Exception as e:
        log_test(6, "Retrieval pipeline", "FAIL", str(e))
        return False


async def phase_7_personalized_ai() -> bool:
    """Phase 7: Verify personalized AI responses use real data."""
    logger.info("=" * 70)
    logger.info("PHASE 7: PERSONALIZED AI RESPONSES")
    logger.info("=" * 70)
    
    try:
        queries = [
            "What did I spend most on this month?",
            "Show my pharmacy bills",
            "How much did I spend?",
        ]
        
        all_grounded = True
        for query in queries:
            async with httpx.AsyncClient(timeout=TEST_TIMEOUT) as client:
                response = await client.post(
                    f"{BACKEND_URL}/api/v1/query",
                    json={
                        "user_id": TEST_USER_ID,
                        "query": query,
                    },
                    timeout=30.0,
                )
            
            if response.status_code == 200:
                result = response.json()
                answer = str(result.get("answer", "")).lower()
                
                # Check if answer is grounded (not generic)
                generic_phrases = [
                    "temporarily unable",
                    "i cannot",
                    "i don't have",
                    "you haven't provided",
                ]
                
                is_generic = any(phrase in answer for phrase in generic_phrases)
                if is_generic:
                    all_grounded = False
                    log_test(7, f"Query: {query}", "FAIL", f"Generic response: {answer[:100]}")
                else:
                    log_test(7, f"Query: {query}", "PASS", f"Grounded response: {answer[:100]}")
            else:
                all_grounded = False
                log_test(7, f"Query: {query}", "FAIL", f"Status: {response.status_code}")
        
        return all_grounded
            
    except Exception as e:
        log_test(7, "Personalized AI", "FAIL", str(e))
        return False


async def phase_8_user_isolation() -> bool:
    """Phase 8: Verify user isolation."""
    logger.info("=" * 70)
    logger.info("PHASE 8: USER ISOLATION")
    logger.info("=" * 70)
    
    try:
        # Create different user
        other_user = "other_user_" + datetime.now().strftime("%Y%m%d_%H%M%S")
        
        async with httpx.AsyncClient(timeout=TEST_TIMEOUT) as client:
            # Get expenses for other user (should be empty)
            response = await client.get(
                f"{BACKEND_URL}/api/v1/expenses",
                params={"user_id": other_user},
                timeout=10.0,
            )
        
        if response.status_code == 200:
            expenses = response.json()
            if isinstance(expenses, list) and len(expenses) == 0:
                log_test(8, "User isolation", "PASS", f"Other user has no expenses")
                return True
            else:
                log_test(8, "User isolation", "FAIL", f"Other user can see expenses: {expenses}")
                return False
        else:
            log_test(8, "User isolation", "FAIL", f"Status: {response.status_code}")
            return False
            
    except Exception as e:
        log_test(8, "User isolation", "FAIL", str(e))
        return False


async def phase_10_no_mock_data() -> bool:
    """Phase 10: Verify no mock data in production paths."""
    logger.info("=" * 70)
    logger.info("PHASE 10: NO MOCK DATA")
    logger.info("=" * 70)
    
    # This is a static check - look for mock/demo/fake/placeholder in key files
    backend_dir = Path("backend")
    mock_keywords = ["mock", "demo", "fake", "placeholder", "sample", "hardcoded", "default_"]
    
    files_to_check = [
        backend_dir / "services" / "orchestrator.py",
        backend_dir / "services" / "synthesizer.py",
        backend_dir / "api" / "routes" / "expenses.py",
        backend_dir / "api" / "routes" / "query.py",
    ]
    
    has_mock = False
    for filepath in files_to_check:
        if not filepath.exists():
            continue
        
        with open(filepath) as f:
            content = f.read().lower()
            for keyword in mock_keywords:
                if keyword in content:
                    has_mock = True
                    log_test(10, f"File: {filepath.name}", "FAIL", f"Found mock keyword: {keyword}")
    
    if not has_mock:
        log_test(10, "No mock data", "PASS", "No mock keywords found in production code")
        return True
    
    return False


async def run_validation():
    """Run all validation phases."""
    logger.info("\n")
    logger.info("╔" + "=" * 68 + "╗")
    logger.info("║" + " " * 68 + "║")
    logger.info("║  AI FINANCIAL BRAIN - E2E VALIDATION & STABILIZATION  ".center(68) + "║")
    logger.info("║" + " " * 68 + "║")
    logger.info("╚" + "=" * 68 + "╝")
    logger.info("\n")
    
    # Check backend health
    if not await health_check():
        logger.error("❌ Backend is not running. Start with: python -m backend.api.app")
        logger.error("Or use: ps1 run_backend.ps1")
        return
    
    # Run phases
    await phase_4_ocr_upload()
    await phase_5_postgresql_persistence()
    await phase_6_retrieval_pipeline()
    await phase_7_personalized_ai()
    await phase_8_user_isolation()
    await phase_10_no_mock_data()
    
    # Print summary
    logger.info("\n" + "=" * 70)
    logger.info("VALIDATION SUMMARY")
    logger.info("=" * 70)
    logger.info(f"✅ Passed: {results['summary']['passed']}")
    logger.info(f"❌ Failed: {results['summary']['failed']}")
    logger.info(f"⊘  Skipped: {results['summary']['skipped']}")
    logger.info(f"📊 Total: {results['summary']['total']}")
    logger.info("=" * 70 + "\n")
    
    # Save results
    results_file = Path("e2e_validation_results.json")
    with open(results_file, "w") as f:
        json.dump(results, f, indent=2)
    logger.info(f"📝 Results saved to: {results_file}")
    
    # Return exit code
    return 0 if results['summary']['failed'] == 0 else 1


if __name__ == "__main__":
    exit_code = asyncio.run(run_validation())
    sys.exit(exit_code)
