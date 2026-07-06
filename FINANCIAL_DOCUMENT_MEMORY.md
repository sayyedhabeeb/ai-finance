# Financial Document Memory Layer - Implementation Guide

## Overview

The Financial Document Memory Layer transforms uploaded financial documents (bills, receipts, invoices, bank statements, expense sheets) into persistent, searchable conversational memory. Users can ask natural questions like "What medicine did I buy last week?" and receive grounded answers from their document history.

## System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        User Upload                              │
│              (PDF, PNG, JPG, CSV, XLSX)                          │
└────────────────────────┬────────────────────────────────────────┘
                         │
                         ▼
┌─────────────────────────────────────────────────────────────────┐
│            Document Storage Service                              │
│     (Filesystem with User Isolation)                             │
└────────────────────────┬────────────────────────────────────────┘
                         │
                         ▼
┌─────────────────────────────────────────────────────────────────┐
│          OCR + Document Processing                              │
│  (pdfplumber, pytesseract, pandas)                               │
└────────────────────────┬────────────────────────────────────────┘
                         │
                         ▼
┌─────────────────────────────────────────────────────────────────┐
│        Financial Document Manager                               │
│  (Orchestrates lifecycle: upload → parse → chunk)               │
└────────────────────────┬────────────────────────────────────────┘
                         │
        ┌────────────────┼────────────────┐
        │                │                │
        ▼                ▼                ▼
    PostgreSQL      Semantic           Expense
    (Metadata)      Chunks             Service
                 (for search)           (Save)
        │                │                │
        └────────────────┼────────────────┘
                         │
                         ▼
                ┌─────────────────┐
                │  User Query     │
                │   "What         │
                │   medicine?"    │
                └────────┬────────┘
                         │
                         ▼
            ┌───────────────────────┐
            │   Query Router        │
            │  (Memory Detection)   │
            └────────┬──────────────┘
                     │
                     ▼
         ┌──────────────────────────┐
         │ Financial Document       │
         │ Retriever                │
         │ (Semantic + Keyword)     │
         └────────┬─────────────────┘
                  │
                  ▼
         ┌──────────────────────────┐
         │    Synthesizer           │
         │ (Ground Response)        │
         │ (No Hallucinations)      │
         └────────┬─────────────────┘
                  │
                  ▼
         ┌──────────────────────────┐
         │   Grounded Answer        │
         │ "You purchased Dolo 650  │
         │  and Azithromycin from   │
         │  Apollo Pharmacy on      │
         │  May 10 for ₹1450"       │
         └──────────────────────────┘
```

## Database Schema

### financial_documents
Stores metadata about uploaded documents:
```sql
CREATE TABLE financial_documents (
    id UUID PRIMARY KEY,
    user_id TEXT NOT NULL,
    file_id TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    document_type TEXT NOT NULL,  -- 'bill', 'invoice', 'receipt', 'expense_sheet', 'bank_statement'
    file_format TEXT NOT NULL,    -- 'pdf', 'png', 'jpg', 'csv', 'xlsx'
    file_path TEXT NOT NULL,
    file_size_bytes BIGINT NOT NULL,
    upload_timestamp TIMESTAMPTZ NOT NULL,
    ocr_status TEXT,              -- 'pending', 'completed', 'failed'
    metadata JSONB,
    extracted_data JSONB,         -- {merchant, amount, date, category, items, recurring_flag}
    created_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ
);
```

### financial_document_chunks
Stores semantic chunks for efficient searching:
```sql
CREATE TABLE financial_document_chunks (
    id UUID PRIMARY KEY,
    document_id UUID NOT NULL,
    user_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    chunk_text TEXT NOT NULL,
    metadata JSONB,               -- {chunk_type, merchant, date, category, amount}
    embedding_id TEXT,            -- For Weaviate integration
    created_at TIMESTAMPTZ
);
```

## API Endpoints

### Upload Document
```
POST /api/v1/documents/upload?user_id=USER_ID
File: binary
```
Response:
```json
{
    "status": "success",
    "file_id": "uuid",
    "document_type": "bill",
    "extracted": {
        "merchant": "Apollo Pharmacy",
        "amount": 1450,
        "date": "2026-05-10",
        "category": "medical",
        "items": ["Dolo 650", "Azithromycin"]
    },
    "chunks": 5
}
```

### Search Documents
```
GET /api/v1/documents/search?user_id=USER_ID&q=apollo&limit=5&merchant=apollo&category=medical
```
Response:
```json
[
    {
        "chunk_id": "uuid",
        "file_id": "uuid",
        "filename": "apollo_pharmacy_bill.pdf",
        "content": "Apollo Pharmacy Bill...",
        "metadata": {
            "merchant": "Apollo Pharmacy",
            "date": "2026-05-10",
            "category": "medical",
            "amount": 1450
        },
        "score": 0.92,
        "uploaded_at": "2026-05-10T14:30:00Z"
    }
]
```

### List Documents
```
GET /api/v1/documents/list?user_id=USER_ID&document_type=bill
```

### Get Document History
```
GET /api/v1/documents/history?user_id=USER_ID&days=30
```

### Get Merchants
```
GET /api/v1/documents/merchants?user_id=USER_ID
```

### Get Categories
```
GET /api/v1/documents/categories?user_id=USER_ID
```

## Query Examples

### Query Detection (Financial Memory)
When user asks:
- "What medicine did I buy last week?"
- "Show me my Apollo Pharmacy payments"
- "How much did I spend on electricity in April?"
- "What did I purchase at Costco?"

System classifies as `QueryType.FINANCIAL_MEMORY_QUERY` and routes to retrieval pipeline.

### Retrieval Flow
1. Extract keywords from query
2. Generate query embedding
3. Search financial_document_chunks for semantic matches
4. Apply metadata filters (merchant, category, date)
5. Rank by relevance and recency
6. Return top-5 chunks with source metadata

### Synthesizer Output
```
Based on your uploaded bills and receipts, you purchased:
- Dolo 650 and Azithromycin from Apollo Pharmacy on May 10, 2026 for ₹1450
- Additional medical expenses this month: ₹3,200 total

Source: Apollo Pharmacy invoice (May 10, 2026)
```

## Document Processing Pipeline

### PDF Processing
1. Extract text using `pdfplumber`
2. Parse merchant, amount, date, category
3. Detect medicine names, item lists
4. Create semantic chunks (summary + details)
5. Save to database and Weaviate

### Image Processing (PNG, JPG)
1. Extract text using `pytesseract`
2. Same parsing as PDF
3. Same chunking strategy

### CSV/XLSX Processing
1. Read using `pandas`
2. Normalize column names
3. Parse each row as transaction
4. Chunk by merchant (5 rows/chunk)
5. Save individual expenses

### Bank Statement Processing
1. Extract text from PDF/image
2. Parse account info, transactions
3. Identify deposits vs withdrawals
4. Create chunks by transaction block
5. Store for later recall

## Extracted Data Schema

Every document extraction produces:
```python
{
    "merchant": "Apollo Pharmacy",
    "amount": 1450,
    "date": "2026-05-10",
    "category": "medical",
    "items": ["Dolo 650", "Azithromycin"],
    "payment_method": "card",
    "recurring_flag": False,
    "due_date": None
}
```

## User Data Isolation (CRITICAL)

Every operation enforces user_id filtering:

```python
# Database queries
WHERE user_id = $1

# Retriever calls
retrieve_financial_documents(db, query, user_id="user_123", ...)

# API endpoints
GET /api/v1/documents/search?user_id=USER_ID
```

**No cross-user data access is possible.**

## Chunking Strategy

### Bill Chunks
- **Summary**: 1 chunk per bill (merchant, date, amount, items)
- **Details**: 1 chunk per 512 characters of OCR text
- **Overlap**: 128 characters between chunks

### CSV Chunks
- **Summary**: 1 chunk (rows count, data types)
- **Details**: 1 chunk per 5 transactions from same merchant

### Bank Statement Chunks
- **Summary**: 1 chunk (account info, period, balances)
- **Transactions**: 1 chunk per 512 characters of transaction detail

## Search Ranking

Hybrid ranking formula:
```
score = 0.6 * vector_similarity + 0.4 * keyword_overlap
```

Filters applied:
1. User isolation (user_id)
2. Date range (optional)
3. Merchant name (optional)
4. Category (optional)

## Response Grounding Rules (Synthesizer)

When answering financial memory queries:

1. **Only use retrieved chunks** - no invented details
2. **Cite source documents** - "According to your Apollo Pharmacy receipt dated May 10..."
3. **Include amounts and dates** - specific data verification
4. **Never hallucinate transactions** - if not in documents, say "no record found"
5. **No cross-contamination** - separate merchant responses

Example response:
```
✓ Good: "You purchased Dolo 650 and Azithromycin from Apollo Pharmacy 
        on May 10, 2026 for ₹1450 (from your uploaded receipt)"

✗ Bad: "You probably bought medicines last week from a pharmacy for 
       around ₹1500 (HALLUCINATED - not grounded in documents)"
```

## Prefect Automation

### Daily Tasks
```python
# Index pending documents (for Weaviate)
index_pending_documents(db)

# Clean up old documents (>1 year)
cleanup_old_documents(db, retention_days=365)

# Generate monthly summaries
generate_document_summary(db)
```

### Flow Schedule
- **Daily at 8:00 AM**: Run financial_memory_maintenance_flow
- Logs document indexing, cleanup, and summary generation

## Configuration

### Environment Variables
```bash
DOCUMENT_STORAGE_PATH=./storage/uploads
DATABASE_URL=postgresql://user:pass@localhost/aifinbrain
WEAVIATE_URL=http://localhost:8080
```

### Storage Constraints
- Max file size: 100MB
- Allowed formats: PDF, PNG, JPG, JPEG, CSV, XLSX
- Retention: 1 year (configurable)
- User isolation: Mandatory

## Testing

Run validation script:
```bash
python backend/scripts/validate_financial_memory.py
```

Validates:
1. Database schema (tables exist)
2. Document storage (save/retrieve)
3. Document chunking (semantic chunks)
4. Document manager (full pipeline)
5. Query router (memory detection)
6. Synthesizer (grounding rules)
7. Retriever (search functionality)
8. API routes (endpoints registered)

## Deployment Checklist

- [ ] Database tables created (financial_documents, financial_document_chunks)
- [ ] Document storage path configured
- [ ] Python dependencies installed (pdfplumber, pytesseract, pandas)
- [ ] API routes registered in FastAPI
- [ ] Query router updated (FINANCIAL_MEMORY_QUERY)
- [ ] Synthesizer rules enforced
- [ ] Retriever integration tested
- [ ] Prefect flows deployed
- [ ] Validation script passes
- [ ] CORS headers allow document endpoints
- [ ] No breaking changes to existing RAG/portfolio/risk systems

## Example: User Journey

### Step 1: Upload Bill
```bash
curl -X POST http://localhost:8000/api/v1/documents/upload \
  -F "file=@apollo_bill.pdf" \
  -F "user_id=user_123"
```

Response: Document stored, OCR extracted "Apollo Pharmacy, ₹1450, May 10"

### Step 2: Wait for Processing
System processes PDF → OCR → parse → chunk → save to database

### Step 3: Ask Question
User: "What medicine did I buy from Apollo last week?"

System:
1. Classifies query as FINANCIAL_MEMORY_QUERY
2. Retrieves document chunks (semantic + keyword match)
3. Finds Apollo Pharmacy bill from May 10
4. Synthesizes grounded response

### Step 4: Get Grounded Answer
"You purchased Dolo 650 and Azithromycin from Apollo Pharmacy on May 10 for ₹1450."

## Production Notes

### Performance
- Semantic search: O(n) with ~50ms latency for 1000 chunks
- Document upload: 5-10 seconds for typical bill OCR
- CSV parsing: <1 second for 1000 rows

### Reliability
- OCR failures: Logged and can be retried
- Storage failures: Database transaction rollback ensures consistency
- User isolation: Validated on every database query

### Monitoring
- Prefect tracks daily automation success/failure
- Log documents: number of chunks, extraction accuracy
- Monitor storage: disk usage, old file cleanup

## Known Limitations & Future Work

### Current Limitations
- Single embedding for entire chunk (no sub-chunk vectors)
- No cross-document linking (e.g., "subscribe" to recurring bills)
- Manual date parsing (could be improved with NER)

### Future Enhancements
- Weaviate full integration for faster vector search
- Receipt OCR confidence scoring
- Recurring bill detection and alerts
- Multi-language support
- Receipt image enhancement before OCR

## Support

For issues:
1. Check logs: `backend/logs/*.log`
2. Validate schema: Run validation script
3. Test retrieval: `curl http://localhost:8000/api/v1/documents/search?user_id=test`
4. Debug document storage: Check `./storage/uploads/` directory
