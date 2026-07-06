# AI Financial Brain - Stabilization Phase Startup Guide

## Prerequisites

### Environment Variables Required
```bash
# Groq API
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=llama-3.1-8b-instant
LLM_PROVIDER=groq

# Database
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/ai_financial_brain

# Weaviate
WEAVIATE_URL=http://localhost:8080

# Redis (optional)
REDIS_URL=redis://localhost:6379

# Application
DEBUG=true
LOG_LEVEL=DEBUG
APP_ENV=development
```

## Startup Checklist

### 1. Database Setup
```bash
# Ensure PostgreSQL is running
# Create database if needed
createdb ai_financial_brain

# Run migrations
python -m backend.database.verify_and_seed
```

### 2. Weaviate Setup
```bash
# Start Weaviate locally (Docker)
docker run -p 8080:8080 -p 50051:50051 semitechnologies/weaviate:latest

# Verify it's running
curl http://localhost:8080/v1/.well-known/ready
```

### 3. Backend Startup
```bash
# Activate virtual environment
.\.finance\Scripts\Activate.ps1  # Windows PowerShell

# Install dependencies
pip install -r backend/requirements.txt

# Start backend
python -m uvicorn backend.api.app:app --host 0.0.0.0 --port 8000 --reload

# Or use provided script
.\run_backend.ps1
```

### 4. Frontend Setup (in separate terminal)
```bash
# Navigate to frontend
cd frontend

# Install dependencies
npm install

# Start Next.js dev server
npm run dev

# Access at http://localhost:3000
```

## Validation Checklist

### Critical Checks Before E2E Test
- [ ] `GROQ_API_KEY` is set in environment
- [ ] PostgreSQL is running and accessible
- [ ] Weaviate is running on port 8080
- [ ] Backend starts without errors (check for LLM initialization logging)
- [ ] Frontend loads without 500 errors
- [ ] Health endpoints respond:
  - [ ] `GET http://localhost:8000/api/v1/health`
  - [ ] `GET http://localhost:3000`

### Phase 1 Verification (Chat Runtime)
- [ ] Chat messages don't return "temporarily unable to generate a full answer"
- [ ] Check logs for: `synthesize_response_node.llm_invoke_failed` if there are issues
- [ ] Verify retry logic in logs: look for `llm_service.rate_limit_hit`

### Phase 2 Verification (LLM Provider)
- [ ] On startup, see: `llm_initialized provider=groq model=llama-3.1-8b-instant`
- [ ] If GROQ_API_KEY missing: `llm_initialization_failed reason=GROQ_API_KEY not configured`

### Phase 3 Verification (Weaviate Financial Memory)
- [ ] On startup, see: `FinancialDocumentChunk collection initialized`
- [ ] No errors about "Cannot get collection" or "schema missing"

### Phase 4-10 E2E Test
```bash
# Run comprehensive validation
python tests/e2e_validation.py

# This will:
# 1. Check backend health
# 2. Test OCR upload
# 3. Verify PostgreSQL persistence
# 4. Test retrieval pipeline
# 5. Verify personalized AI responses
# 6. Check user isolation
# 7. Verify no mock data
```

## Key Logs to Monitor

### Success Indicators
```
✅ llm_initialized provider=groq model=llama-3.1-8b-instant
✅ FinancialDocumentChunk collection initialized
✅ Indexed financial document chunk in Weaviate
✅ synthesize_response_node.llm_response_success response_length=250
```

### Error Indicators (will trigger fallbacks)
```
❌ synthesize_response_node.llm_invoke_failed error_type=TimeoutError
❌ llm_service.rate_limit_hit attempt=1 retry_wait_seconds=1.0
❌ GROQ_API_KEY missing or not loaded from environment
```

## Troubleshooting

### Backend won't start
- Check Python version: `python --version` (should be 3.10+)
- Verify virtual environment: `.\.finance\Scripts\Activate.ps1`
- Check logs for missing imports

### Groq API fails
- Verify `GROQ_API_KEY` is set: `echo $GROQ_API_KEY`
- Check API key is valid at https://console.groq.com
- Look for rate limiting: `429` error codes

### Weaviate connection fails
- Start Weaviate: `docker run -p 8080:8080 -p 50051:50051 semitechnologies/weaviate:latest`
- Check if running: `curl http://localhost:8080/v1/.well-known/ready`

### Upload fails
- Check file permissions in `/tmp` or upload directory
- Verify OCR dependencies: `python -c "import pytesseract; print('OK')"`
- Check database schema: `psql ai_financial_brain -c "SELECT * FROM financial_documents LIMIT 1;"`

## Performance Benchmarks

### Expected Response Times
- Health check: < 100ms
- Chat query: 3-8 seconds (includes Groq API call)
- Upload (with OCR): 5-15 seconds
- Retrieval: < 500ms

### Expected Throughput
- 100+ concurrent chat connections
- 50+ simultaneous uploads
- 1000+ expense queries per minute

## Next Steps

1. **Run E2E validation** (`python tests/e2e_validation.py`)
2. **Monitor logs** for any failures
3. **Fix failures** if any occur
4. **Generate validation report** (`e2e_validation_results.json`)
5. **Review report** against success criteria in Phase 13

## Success Criteria

✅ All E2E tests pass
✅ No "temporarily unable" errors
✅ Uploads persist after refresh
✅ Retrieval returns uploaded documents
✅ AI responses use real financial data
✅ User data is isolated
✅ Logs show no silent failures
