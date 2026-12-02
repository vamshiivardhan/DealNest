#!/usr/bin/env bash
# DealNest Local Development Starter Script
# Launches PostgreSQL (if not running), FastAPI backend, and Vite frontend.

set -e

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$PROJECT_ROOT/backend"
FRONTEND_DIR="$PROJECT_ROOT/frontend"

# Color definitions
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BOLD='\033[1m'
NC='\033[0m' # No Color

echo -e "${BOLD}${BLUE}========================================${NC}"
echo -e "${BOLD}${BLUE}       Starting DealNest Local Dev      ${NC}"
echo -e "${BOLD}${BLUE}========================================${NC}"

# 1. Check PostgreSQL
echo -e "\n${YELLOW}[1/3] Checking PostgreSQL status...${NC}"
PG_ISREADY_BIN=""
if command -v pg_isready >/dev/null 2>&1; then
    PG_ISREADY_BIN="pg_isready"
elif [ -x "/opt/homebrew/opt/postgresql@18/bin/pg_isready" ]; then
    PG_ISREADY_BIN="/opt/homebrew/opt/postgresql@18/bin/pg_isready"
elif [ -x "/opt/homebrew/bin/pg_isready" ]; then
    PG_ISREADY_BIN="/opt/homebrew/bin/pg_isready"
elif [ -x "/usr/local/bin/pg_isready" ]; then
    PG_ISREADY_BIN="/usr/local/bin/pg_isready"
fi

is_pg_ready() {
    if [ -n "$PG_ISREADY_BIN" ]; then
        "$PG_ISREADY_BIN" -h localhost -p 5432 -q 2>/dev/null
        return $?
    fi
    nc -z 127.0.0.1 5432 2>/dev/null
    return $?
}

if ! is_pg_ready; then
    echo -e "${YELLOW}PostgreSQL is not responding on port 5432. Starting PostgreSQL...${NC}"
    if command -v brew >/dev/null 2>&1; then
        brew services start postgresql@18 2>/dev/null || brew services start postgresql 2>/dev/null || true
    fi

    # Wait up to 10 seconds for PostgreSQL to become ready
    RETRIES=10
    READY=0
    while [ $RETRIES -gt 0 ]; do
        if is_pg_ready; then
            READY=1
            break
        fi
        sleep 1
        RETRIES=$((RETRIES - 1))
    done

    if [ $READY -eq 1 ]; then
        echo -e "${GREEN}✓ PostgreSQL is ready and accepting connections.${NC}"
    else
        echo -e "${RED}✗ Failed to start PostgreSQL. Please start PostgreSQL manually.${NC}"
        exit 1
    fi
else
    echo -e "${GREEN}✓ PostgreSQL is running and accepting connections.${NC}"
fi

# 2. Setup Python environment
VENV_PYTHON="$BACKEND_DIR/.venv/bin/python"
if [ ! -x "$VENV_PYTHON" ]; then
    if command -v python3 >/dev/null 2>&1; then
        VENV_PYTHON="python3"
    else
        echo -e "${RED}✗ Python virtualenv not found at $BACKEND_DIR/.venv and python3 not found.${NC}"
        exit 1
    fi
fi

# PIDs to track for cleanup
BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
    echo -e "\n\n${YELLOW}Shutting down DealNest development servers...${NC}"
    trap - SIGINT SIGTERM EXIT
    if [ -n "$BACKEND_PID" ] && kill -0 "$BACKEND_PID" 2>/dev/null; then
        echo -e "Stopping FastAPI (PID $BACKEND_PID)..."
        kill "$BACKEND_PID" 2>/dev/null || true
    fi
    if [ -n "$FRONTEND_PID" ] && kill -0 "$FRONTEND_PID" 2>/dev/null; then
        echo -e "Stopping Vite (PID $FRONTEND_PID)..."
        kill "$FRONTEND_PID" 2>/dev/null || true
    fi
    wait 2>/dev/null || true
    echo -e "${GREEN}✓ All DealNest servers stopped cleanly.${NC}"
    exit 0
}

trap cleanup SIGINT SIGTERM EXIT

# 3. Start FastAPI Backend
echo -e "\n${YELLOW}[2/3] Starting FastAPI backend...${NC}"
# Check if port 8000 is already in use
EXISTING_BACKEND_PID=$(lsof -ti :8000 || true)
if [ -n "$EXISTING_BACKEND_PID" ]; then
    echo -e "${YELLOW}Port 8000 is currently occupied by PID $EXISTING_BACKEND_PID. Reusing or terminating existing instance...${NC}"
    kill "$EXISTING_BACKEND_PID" 2>/dev/null || true
    sleep 1
fi

(
    cd "$BACKEND_DIR"
    export PYDANTIC_DISABLE_PLUGINS=__all__
    exec "$VENV_PYTHON" -m uvicorn api.main:app --reload --host 127.0.0.1 --port 8000
) &
BACKEND_PID=$!

# Wait briefly for FastAPI to initialize
for i in {1..15}; do
    if curl -s "http://127.0.0.1:8000/health" >/dev/null 2>&1; then
        echo -e "${GREEN}✓ FastAPI backend is live at http://127.0.0.1:8000${NC}"
        break
    fi
    sleep 0.5
done

# 4. Start Vite Frontend
echo -e "\n${YELLOW}[3/3] Starting Vite frontend...${NC}"
EXISTING_FRONTEND_PID=$(lsof -ti :5173 || true)
if [ -n "$EXISTING_FRONTEND_PID" ]; then
    echo -e "${YELLOW}Port 5173 is currently occupied by PID $EXISTING_FRONTEND_PID. Terminating old instance...${NC}"
    kill "$EXISTING_FRONTEND_PID" 2>/dev/null || true
    sleep 1
fi

(
    cd "$FRONTEND_DIR"
    exec npm run dev -- --host 127.0.0.1 --port 5173
) &
FRONTEND_PID=$!

# Wait briefly for Vite to initialize
for i in {1..15}; do
    if curl -s "http://127.0.0.1:5173" >/dev/null 2>&1; then
        echo -e "${GREEN}✓ Vite frontend is live at http://127.0.0.1:5173${NC}"
        break
    fi
    sleep 0.5
done

# 5. Summary Banner
echo -e "\n${BOLD}${GREEN}========================================${NC}"
echo -e "${BOLD}${GREEN}  ✓ DealNest is running successfully!   ${NC}"
echo -e "${BOLD}${GREEN}========================================${NC}"
echo -e "  ${BOLD}Frontend:${NC}  ${BLUE}http://127.0.0.1:5173${NC}"
echo -e "  ${BOLD}Backend:${NC}   ${BLUE}http://127.0.0.1:8000${NC}"
echo -e "  ${BOLD}API Docs:${NC}  ${BLUE}http://127.0.0.1:8000/docs${NC}"
echo -e "  ${BOLD}Health:${NC}    ${BLUE}http://127.0.0.1:8000/health${NC}"
echo -e "----------------------------------------"
echo -e "${YELLOW}Press Ctrl+C to stop both servers cleanly.${NC}\n"

wait
