# DealNest

DealNest is a web application project. The repository is organized into a Python backend, a frontend, and project documentation.

## Project structure

- `backend/app/` — application entry point and API, service, repository, model, schema, database, ingestion, and core packages
- `backend/tests/` — backend tests
- `frontend/` — frontend application
- `docs/` — project documentation

## Backend quick start

From the repository root, create and activate a virtual environment, then install the backend dependencies:

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r backend/requirements.txt
uvicorn app.main:app --reload --app-dir backend
```

The API health endpoint is available at `http://127.0.0.1:8000/health`, and the interactive API docs are at `http://127.0.0.1:8000/docs`.
