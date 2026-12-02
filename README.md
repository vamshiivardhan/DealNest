# DealNest

DealNest compares online grocery listings. The React/Vite frontend reads current
listings from a FastAPI API backed by PostgreSQL.

## Repository layout

```text
backend/
  api/         FastAPI application
  db/          Database connection and SQLAlchemy models
  bigbasket/   BigBasket sync, cookie, and seed scripts plus sample data
  dmart/       DMart sync and category list
frontend/      React/Vite application
```

## Run locally on macOS

Start each service in its own Terminal tab. PostgreSQL only needs to be started
once per reboot. The commands below use the Homebrew PostgreSQL 18 installation
and the system Python already set up on this Mac.

**1. Start PostgreSQL** (skip this if it is already running):

```bash
/opt/homebrew/opt/postgresql@18/bin/pg_ctl -D /opt/homebrew/var/postgresql@18 -l /opt/homebrew/var/postgresql@18/server.log start
```

**2. Start the API** from the repository root:

```bash
cd backend
PYDANTIC_DISABLE_PLUGINS=__all__ /Library/Frameworks/Python.framework/Versions/3.11/bin/python3.11 -m uvicorn api.main:app --reload --host 127.0.0.1 --port 8000
```

**3. Start the frontend** in another Terminal tab:

```bash
cd frontend
npm run dev -- --host 127.0.0.1 --port 5174 --strictPort
```

Open <http://127.0.0.1:5174/>. The frontend calls the API at
<http://127.0.0.1:8000/>; check <http://127.0.0.1:8000/health> if it cannot
load deals. This Mac has `DATABASE_URL` configured in `backend/.env`; for a new
setup, set it to a local PostgreSQL database named `dealnest_db`. API startup
creates missing tables.

From `backend/`, seed sample data with `python3 bigbasket/seed_data.py`. Generate
BigBasket cookies with `python3 bigbasket/cookies.py` and sync listings with
`python3 bigbasket/sync.py`. The cookie pool is kept in
`backend/bigbasket/bb_cookie_pool.txt` and ignored by Git.

Run the DMart Hyderabad sync from `backend/` with
`python3 dmart/sync.py`; use `--limit-categories 2` for a short test sync.

Run the frontend with `npm install` and `npm run dev` from `frontend/`.
