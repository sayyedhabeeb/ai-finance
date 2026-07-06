# Setup and Status

## Current verified status

- Docker stack is running: frontend `http://localhost:3000`, backend `http://localhost:8000`, Grafana `http://localhost:3001`, Prometheus `http://localhost:9090`.
- Backend health endpoint is `GET http://localhost:8000/health`.
- `GET /api/v1/health` is not a valid route in this codebase.
- Frontend local env exists at `frontend/.env.local` and points to `http://localhost:8000`.
- Fresh backend virtual environment exists at `.finance` using Python 3.13.
- Python package install passes `pip check`.
- Frontend `npm run type-check`, `npm run lint`, and `npm run build` pass.

## First-time local setup

1. Copy `.env.example` to `.env`.
2. Replace `GROQ_API_KEY` and `JWT_SECRET_KEY` in `.env` with private values.
3. Start Docker Desktop.
4. Start backend dependencies and local backend:

```powershell
.\run_backend.ps1
```

If the Docker backend is already running on port 8000, use the existing service at `http://localhost:8000` or stop that container before starting a local backend.

## Frontend commands

```powershell
cd frontend
npm install
npm run dev
```

## Verification commands

```powershell
.\.finance\Scripts\python.exe -m pip check
cd frontend
npm run type-check
npm run lint
npm run build
```

## Smart next additions

- Add a proper login/user profile flow so uploaded bills, portfolio holdings, goals, and chat memory are tied to a real user account instead of browser-local demo IDs.
- Add a Settings screen for API connection health, current user ID, and model/provider status.
- Upgrade Next.js from `14.2.0` to a patched current 14.x/15.x release after testing, because npm reports security advisories for this pinned version.
- Add a small backend smoke-test script that checks `/health`, `/chat`, expenses, portfolio, and document upload with one command.

## Correct PowerShell commands for this Windows path

Because the username folder contains a space, quote the path:

```powershell
Set-Location "C:\Users\SAYYED HABEEB\Downloads\ai_finance-main-fixed"
.\.finance\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

Use `python -m ...` after activation so PowerShell uses `.finance` Python 3.13, not global Python 3.10.

The Docker backend is already using port `8000`. To test a local backend without stopping Docker, use:

```powershell
python -m uvicorn backend.api.app:app --host 127.0.0.1 --port 8010
```

Then open `http://127.0.0.1:8010/health`.
