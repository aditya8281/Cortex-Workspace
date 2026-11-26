#!/usr/bin/env bash

# ==============================================================================
# CORTEX - Zero-Friction Startup Pipeline
# ==============================================================================
# Automates EVERYTHING: downloads missing dependencies, finds free ports,
# starts services, runs migrations, launches backend + frontend.
#
# Dependencies handled (no Docker required):
#   - uv (Python pkg mgr)   → auto-downloads if missing
#   - Qdrant (vector DB)    → auto-downloads native binary if missing
#   - Redis (cache/queue)   → auto-compiles from source if missing
#   - PostgreSQL            → finds system binary, falls back to Docker
#   - Node.js               → checks, gives install instructions if missing
#
# All ports are dynamic — if 5435/6333/8000/3000 are taken, it picks the
# next available. Running instances on those ports are also detected and
# reused (no duplicate process).
# ==============================================================================

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

export PYTHONPATH="."
BOOTSTRAP_DIR=".cortex_bootstrap"
LOCAL_BIN="$ROOT_DIR/CortexMemory/.bin"

mkdir -p "$BOOTSTRAP_DIR" "$LOCAL_BIN"

# Text formatting
BOLD="\033[1m"; GREEN="\033[32m"; BLUE="\033[34m"
YELLOW="\033[33m"; CYAN="\033[36m"; RED="\033[31m"; RESET="\033[0m"

header()  { echo -e "\n${BOLD}${CYAN}$1${RESET}"; }
ok()      { echo -e "${GREEN}[✓] $1${RESET}"; }
warn()    { echo -e "${YELLOW}[!] $1${RESET}"; }
fail()    { echo -e "${RED}[!] $1${RESET}"; }

# ── Single-instance guard ───────────────────────────────────────────────
# Two concurrent instances share one Postgres data dir and rewrite .env /
# frontend/.env.local, which makes the running instance proxy to a dead
# backend port. Refuse to start a second instance while one is alive.
LOCK_FILE="$BOOTSTRAP_DIR/start.lock"
if [ -f "$LOCK_FILE" ]; then
    lock_pid=$(head -1 "$LOCK_FILE" 2>/dev/null || echo "")
    if [ -n "$lock_pid" ] && kill -0 "$lock_pid" 2>/dev/null; then
        echo -e "\n${BOLD}${RED}  CORTEX is already running (PID $lock_pid).${RESET}"
        if [ -f "$BOOTSTRAP_DIR/ports.env" ]; then
            # shellcheck disable=SC1091
            . "$BOOTSTRAP_DIR/ports.env"
            echo -e "${CYAN}  Frontend UI:    ${BOLD}http://localhost:${FRONTEND_PORT:-?}${RESET}"
            echo -e "${CYAN}  Backend API:    ${BOLD}http://localhost:${BACKEND_PORT:-?}${RESET}"
        fi
        echo -e "${YELLOW}  Stop the running instance first, then retry.${RESET}\n"
        exit 1
    fi
    rm -f "$LOCK_FILE"
fi
echo "$$" > "$LOCK_FILE"

echo -e "${BOLD}${BLUE}══════════════════════════════════════${RESET}"
echo -e "${BOLD}${CYAN}           CORTEX WORKSPACE            ${RESET}"
echo -e "${BOLD}${BLUE}══════════════════════════════════════${RESET}"
echo -e "Starting local development services...\n"

# ── Helpers ────────────────────────────────────────────────────────────

# Add local bin to PATH if not already
case ":$PATH:" in
  *":$LOCAL_BIN:"*) ;;
  *) export PATH="$LOCAL_BIN:$PATH" ;;
esac

# Read a key from .env (last assignment wins)
env_value() {
    local key="$1"
    [ -f "$ROOT_DIR/.env" ] || return 0
    sed -n "s/^${key}=//p" "$ROOT_DIR/.env" | tail -1
}

# Read the port out of a URL-style env value (redis://host:port/db, postgresql://...)
url_port() {
    echo "$1" | sed -nE 's#.*:([0-9]+)(/.*)?$#\1#p' | head -1
}

# Find an available port starting from $1
find_port() {
    local start="${1:-}"
    [ -z "$start" ] && { echo "5432"; return 1; }
    local port="$start"
    while [ "$port" -lt $((start + 100)) ]; do
        if ! ss -tlnp 2>/dev/null | grep -qF ":$port " && \
           ! lsof -ti ":$port" >/dev/null 2>&1; then
            echo "$port"
            return 0
        fi
        port=$((port + 1))
    done
    echo "$start"
    return 1
}

# Update a key=value in .env (creates .env from .env.example if missing)
update_env() {
    local key="$1" value="$2"
    if ! grep -q "^${key}=" .env 2>/dev/null; then
        echo "${key}=${value}" >> .env
    else
        if [[ "$OSTYPE" == "darwin"* ]]; then
            sed -i '' "s|^${key}=.*|${key}=${value}|" .env
        else
            sed -i "s|^${key}=.*|${key}=${value}|" .env
        fi
    fi
}

# ── Phase 0a: uv (Python Package Manager) ──────────────────────────────
ensure_uv() {
    header "[Phase 0a/5] Checking uv (Python package manager)..."
    if command -v uv >/dev/null 2>&1; then
        ok "uv found at $(which uv)"
        return 0
    fi

    warn "uv not found — downloading..."
    if curl -LsSf https://astral.sh/uv/install.sh | sh 2>&1; then
        # uv install.sh adds to PATH but we may need to find it
        export UV_BIN="$HOME/.local/bin"
        case ":$PATH:" in *":$UV_BIN:"*) ;; *) export PATH="$UV_BIN:$PATH" ;; esac
        if command -v uv >/dev/null 2>&1; then
            ok "uv installed at $(which uv)"
            return 0
        fi
    fi

    fail "uv install failed. Install manually: curl -LsSf https://astral.sh/uv/install.sh | sh"
    exit 1
}
ensure_uv

# ── Phase 0b: PostgreSQL ───────────────────────────────────────────────

CORTEX_PG_DIR="$ROOT_DIR/CortexMemory/postgres"
CORTEX_PG_DATA="$CORTEX_PG_DIR/data"
CORTEX_PG_LOG="$CORTEX_PG_DIR/pg.log"
CORTEX_PG_SOCKET="$CORTEX_PG_DIR"
CORTEX_PG_USER="cortex"
CORTEX_PG_PASS="cortex"
CORTEX_PG_DB="cortex"
CORTEX_PG_PORT=$(find_port 5435)

find_pg_bin() {
    command -v pg_ctl >/dev/null 2>&1 && {
        PG_BIN_DIR="$(dirname "$(command -v pg_ctl)")"
        return 0
    }
    for dir in /usr/lib/postgresql/*/bin; do
        [ -x "$dir/pg_ctl" ] && { PG_BIN_DIR="$dir"; return 0; }
    done
    for dir in /opt/homebrew/opt/postgresql@*/bin /usr/local/opt/postgresql@*/bin; do
        [ -x "$dir/pg_ctl" ] && { PG_BIN_DIR="$dir"; return 0; }
    done
    return 1
}

ensure_postgres() {
    header "[Phase 0b/5] Setting up PostgreSQL..."

    if find_pg_bin; then
        ok "PostgreSQL binaries found: $PG_BIN_DIR"
        _start_pg_native
    else
        fail "PostgreSQL not found."
        fail "Install: sudo apt install postgresql (Linux)"
        fail "   or: brew install postgresql@16 (macOS)"
        fail "   or: docker run -d --name cortex-pg -e POSTGRES_PASSWORD=cortex -p 5432:5432 postgres:16"
        exit 1
    fi
}

_pg_psql() {
    "$PG_BIN_DIR/psql" -h 127.0.0.1 -p "$CORTEX_PG_PORT" -U postgres -d postgres "$@" 2>/dev/null
}

_start_pg_native() {
    mkdir -p "$CORTEX_PG_DIR"

    # Init if needed
    if [ ! -d "$CORTEX_PG_DATA/base" ]; then
        warn "Initializing database cluster..."
        "$PG_BIN_DIR/initdb" -D "$CORTEX_PG_DATA" --username=postgres --auth=trust --no-instructions > "$CORTEX_PG_LOG" 2>&1
        ok "Database cluster initialized."
    fi

    # If .env already points at a healthy database, keep using it.
    _pg_env_port=$(url_port "$(env_value DATABASE_URL)")
    if [ -n "$_pg_env_port" ] && \
       "$PG_BIN_DIR/pg_isready" -h 127.0.0.1 -p "$_pg_env_port" -q 2>/dev/null; then
        CORTEX_PG_PORT="$_pg_env_port"
    fi

    # A PostgreSQL that owns our data dir and is still healthy is serving a
    # running instance — reuse it instead of stopping it. Killing it left the
    # app without a database and pointed .env at a port nothing listened on.
    local old_pid="" old_port=""
    [ -f "$CORTEX_PG_DATA/postmaster.pid" ] && \
        old_pid=$(head -1 "$CORTEX_PG_DATA/postmaster.pid" 2>/dev/null || echo "")
    if [ -n "$old_pid" ] && kill -0 "$old_pid" 2>/dev/null; then
        old_port=$(tr '\0' ' ' < "/proc/$old_pid/cmdline" 2>/dev/null | \
            grep -oE '\-p ?[0-9]+' | head -1 | grep -oE '[0-9]+')
        if [ -n "$old_port" ] && \
           "$PG_BIN_DIR/pg_isready" -h 127.0.0.1 -p "$old_port" -q 2>/dev/null; then
            ok "PostgreSQL already running on port $old_port (owns our data dir) — reusing it."
            CORTEX_PG_PORT="$old_port"
            return 0
        fi
        warn "Stopping stale PostgreSQL (PID $old_pid) owning our data dir..."
        "$PG_BIN_DIR/pg_ctl" -D "$CORTEX_PG_DATA" stop -m fast > /dev/null 2>&1 || true
        # Wait for actual stop
        for i in $(seq 1 10); do
            kill -0 "$old_pid" 2>/dev/null || break
            sleep 0.3
        done
        ok "Stopped."
    fi
    if [ -z "$old_pid" ] || ! kill -0 "$old_pid" 2>/dev/null; then
        rm -f "$CORTEX_PG_DATA/postmaster.pid"
        rm -f "$CORTEX_PG_SOCKET"/.s.PGSQL."${CORTEX_PG_PORT}" \
              "$CORTEX_PG_SOCKET"/.s.PGSQL."${CORTEX_PG_PORT}".lock
    fi

    # Check if already running on our port
    if "$PG_BIN_DIR/pg_isready" -h 127.0.0.1 -p "$CORTEX_PG_PORT" -q 2>/dev/null; then
        ok "PostgreSQL already running on port $CORTEX_PG_PORT."
    else
        # Try the configured port; if busy, fall forward
        warn "Starting PostgreSQL on port $CORTEX_PG_PORT..."
        "$PG_BIN_DIR/pg_ctl" -D "$CORTEX_PG_DATA" -l "$CORTEX_PG_LOG" \
            -o "-p $CORTEX_PG_PORT -h 127.0.0.1 -k $CORTEX_PG_SOCKET" start > /dev/null 2>&1

        for i in $(seq 1 20); do
            "$PG_BIN_DIR/pg_isready" -h 127.0.0.1 -p "$CORTEX_PG_PORT" -q 2>/dev/null && break
            sleep 0.5
        done

        if ! "$PG_BIN_DIR/pg_isready" -h 127.0.0.1 -p "$CORTEX_PG_PORT" -q 2>/dev/null; then
            fail "PostgreSQL failed to start. Log: $CORTEX_PG_LOG"
            tail -10 "$CORTEX_PG_LOG"
            exit 1
        fi
        ok "PostgreSQL started on port $CORTEX_PG_PORT."
    fi

    # Create role + database
    if ! _pg_psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='${CORTEX_PG_USER}'" | grep -q 1; then
        _pg_psql -c "CREATE ROLE ${CORTEX_PG_USER} WITH LOGIN PASSWORD '${CORTEX_PG_PASS}' SUPERUSER;" > /dev/null
        ok "Role '${CORTEX_PG_USER}' created."
    fi
    if ! _pg_psql -tAc "SELECT 1 FROM pg_database WHERE datname='${CORTEX_PG_DB}'" | grep -q 1; then
        _pg_psql -c "CREATE DATABASE ${CORTEX_PG_DB} OWNER ${CORTEX_PG_USER};" > /dev/null
        ok "Database '${CORTEX_PG_DB}' created."
    fi

    ok "PostgreSQL ready (port $CORTEX_PG_PORT)."
}

# PostgreSQL is intentionally NOT stopped on shutdown — .env points at it and
# the cluster holds the user's data. The next start.sh reuses it.

ensure_postgres

# ── Phase 0c: Qdrant Vector Database ───────────────────────────────────

QDRANT_PORT=$(find_port 6333)
_qdrant_env_port=$(env_value QDRANT_PORT)
if [ -n "$_qdrant_env_port" ] && \
   curl -sf "http://127.0.0.1:${_qdrant_env_port}/healthz" >/dev/null 2>&1; then
    QDRANT_PORT="$_qdrant_env_port"
fi
QDRANT_DIR="$ROOT_DIR/CortexMemory/qdrant"
QDRANT_PID=""

ensure_qdrant() {
    header "[Phase 0c/5] Setting up Qdrant vector database..."

    # Already running?
    if curl -sf "http://127.0.0.1:${QDRANT_PORT}/healthz" >/dev/null 2>&1; then
        ok "Qdrant already running on port $QDRANT_PORT."
        return 0
    fi

    # Try native binary
    if command -v qdrant >/dev/null 2>&1; then
        ok "Qdrant binary found: $(which qdrant)"
        _start_qdrant_native && return 0
    fi

    # Download native binary
    warn "Qdrant not found — downloading..."
    _download_qdrant && _start_qdrant_native && return 0

    # Fall back to Docker
    if command -v docker >/dev/null 2>&1; then
        warn "Trying Docker for Qdrant..."
        _start_qdrant_docker && return 0
    fi

    warn "Qdrant unavailable — vector search degraded. App will still work."
    return 1
}

_download_qdrant() {
    local arch
    arch=$(uname -m)
    local os
    os=$(uname -s | tr '[:upper:]' '[:lower:]')

    # Map arch: arm64/aarch64 → aarch64, x86_64 → x86_64
    case "$arch" in
        x86_64|amd64) arch="x86_64" ;;
        aarch64|arm64) arch="aarch64" ;;
        *) fail "Unsupported arch: $arch (try Docker instead)"; return 1 ;;
    esac

    local version="1.13.6"
    local url="https://github.com/qdrant/qdrant/releases/download/v${version}/qdrant-${arch}-unknown-${os}-gnu.tar.gz"

    warn "Downloading Qdrant ${version} for ${arch}/${os}..."
    if curl -sL -o /tmp/qdrant.tar.gz "$url"; then
        tar xzf /tmp/qdrant.tar.gz -C "$LOCAL_BIN" 2>/dev/null && chmod +x "$LOCAL_BIN/qdrant" && rm -f /tmp/qdrant.tar.gz
        if command -v qdrant >/dev/null 2>&1; then
            ok "Qdrant $(qdrant --version) downloaded to ${LOCAL_BIN}/qdrant"
            return 0
        fi
    fi

    # macOS suffix
    os="macos"
    url="https://github.com/qdrant/qdrant/releases/download/v${version}/qdrant-${arch}-apple-darwin.tar.gz"
    warn "Retrying with macOS binary..."
    if curl -sL -o /tmp/qdrant.tar.gz "$url"; then
        tar xzf /tmp/qdrant.tar.gz -C "$LOCAL_BIN" 2>/dev/null && chmod +x "$LOCAL_BIN/qdrant" && rm -f /tmp/qdrant.tar.gz
        if command -v qdrant >/dev/null 2>&1; then
            ok "Qdrant $(qdrant --version) downloaded"
            return 0
        fi
    fi

    fail "Qdrant download failed."
    return 1
}

_start_qdrant_native() {
    mkdir -p "$QDRANT_DIR"
    warn "Starting Qdrant on port $QDRANT_PORT..."
    QDRANT__SERVICE__HTTP_PORT="$QDRANT_PORT" \
    QDRANT__SERVICE__GRPC_PORT="$((QDRANT_PORT + 1))" \
    QDRANT__STORAGE__STORAGE_PATH="$QDRANT_DIR" \
    nohup qdrant > "$QDRANT_DIR/qdrant.log" 2>&1 &
    QDRANT_PID=$!

    for i in $(seq 1 20); do
        if curl -sf "http://127.0.0.1:${QDRANT_PORT}/healthz" >/dev/null 2>&1; then
            ok "Qdrant running on port $QDRANT_PORT (native, PID $QDRANT_PID)."
            return 0
        fi
        sleep 0.5
    done
    fail "Qdrant failed to start. Log: $QDRANT_DIR/qdrant.log"
    tail -5 "$QDRANT_DIR/qdrant.log"
    QDRANT_PID=""
    return 1
}

_start_qdrant_docker() {
    local dport="$QDRANT_PORT"
    local grpc_port="$((dport + 1))"
    docker run -d --name cortex-qdrant \
        --restart unless-stopped \
        -p "127.0.0.1:${dport}:6333" \
        -p "127.0.0.1:${grpc_port}:6334" \
        -v cortex-qdrant:/qdrant/storage \
        qdrant/qdrant:v1.18.0 2>/dev/null || {
        docker start cortex-qdrant 2>/dev/null || true
    }

    for i in $(seq 1 20); do
        if curl -sf "http://127.0.0.1:${dport}/healthz" >/dev/null 2>&1; then
            ok "Qdrant running on port $dport (Docker)."
            QDRANT_PORT="$dport"
            return 0
        fi
        sleep 0.5
    done
    return 1
}

ensure_qdrant || true

# ── Phase 0d: Redis ──────────────────────────────────────────────────

REDIS_PORT=$(find_port 6379)
_redis_env_port=$(url_port "$(env_value REDIS_URL)")
if [ -n "$_redis_env_port" ] && \
   redis-cli -p "$_redis_env_port" ping 2>/dev/null | grep -q PONG; then
    REDIS_PORT="$_redis_env_port"
fi
REDIS_DIR="$ROOT_DIR/CortexMemory/redis"
REDIS_PID=""

ensure_redis() {
    header "[Phase 0d/5] Setting up Redis..."

    # Already running on our port?
    if redis-cli -p "$REDIS_PORT" ping 2>/dev/null | grep -q PONG; then
        ok "Redis already running on port $REDIS_PORT."
        return 0
    fi

    # Try native binary
    if command -v redis-server >/dev/null 2>&1; then
        ok "Redis binary found: $(which redis-server)"
        _start_redis_native && return 0
    fi

    # Try package manager (fastest on Ubuntu/Debian)
    if command -v apt-get >/dev/null 2>&1; then
        warn "Trying apt install for Redis..."
        if sudo apt-get update -qq >/dev/null 2>&1 && \
           sudo apt-get install -y -qq redis-server >/dev/null 2>&1; then
            ok "Redis installed via apt."
            _start_redis_native && return 0
        fi
    fi

    # Try Docker (fast — no compile needed)
    if command -v docker >/dev/null 2>&1; then
        warn "Trying Docker for Redis..."
        _start_redis_docker && return 0
    fi

    # Fall back to compiling from source
    if command -v gcc >/dev/null 2>&1; then
        warn "Redis not found — compiling from source..."
        _download_redis && _start_redis_native && return 0
    fi

    warn "Redis unavailable — caching/rate-limiting degraded. App will still work."
    return 1
}

_download_redis() {
    local arch
    arch=$(uname -m)
    local os
    os=$(uname -s | tr '[:upper:]' '[:lower:]')

    # Map arch to GitHub release naming
    local gh_arch
    case "$arch" in
        x86_64|amd64)  gh_arch="x86_64" ;;
        aarch64|arm64) gh_arch="aarch64" ;;
        *) fail "Unsupported arch: $arch (try Docker instead)"; return 1 ;;
    esac

    # Detect glibc vs musl (Alpine uses musl)
    local libc_tag=""
    if ldd --version 2>&1 | grep -q musl; then
        libc_tag="-musl"
    fi

    local version="7.2.7"
    local url="https://github.com/redis/redis/archive/refs/tags/${version}.tar.gz"

    warn "Downloading Redis ${version} (${gh_arch})..."
    if curl -sL -o /tmp/redis-src.tar.gz "$url"; then
        # Extract, compile (fast — single file) and install to local bin
        local build_dir="/tmp/redis-build-$$"
        mkdir -p "$build_dir"
        tar xzf /tmp/redis-src.tar.gz -C "$build_dir" --strip-components=1 2>/dev/null
        if make -C "$build_dir" -j"$(nproc)" BUILD_TLS=no 2>/dev/null; then
            cp "$build_dir/src/redis-server" "$LOCAL_BIN/redis-server" 2>/dev/null
            chmod +x "$LOCAL_BIN/redis-server" 2>/dev/null
            cp "$build_dir/src/redis-cli" "$LOCAL_BIN/redis-cli" 2>/dev/null
            chmod +x "$LOCAL_BIN/redis-cli" 2>/dev/null
            rm -rf "$build_dir" /tmp/redis-src.tar.gz
            if command -v redis-server >/dev/null 2>&1; then
                ok "Redis $(redis-server --version | grep -oP 'v=\K[0-9.]+') compiled and installed."
                return 0
            fi
        fi
        rm -rf "$build_dir" /tmp/redis-src.tar.gz
    fi

    fail "Redis download/compile failed."
    return 1
}

_start_redis_native() {
    mkdir -p "$REDIS_DIR"

    # Check if already running on our port
    if redis-cli -p "$REDIS_PORT" ping 2>/dev/null | grep -q PONG; then
        ok "Redis already running on port $REDIS_PORT."
        return 0
    fi

    warn "Starting Redis on port $REDIS_PORT..."
    nohup redis-server --port "$REDIS_PORT" --daemonize no \
        --dir "$REDIS_DIR" --logfile "$REDIS_DIR/redis.log" \
        --save "" --appendonly no \
        --bind 127.0.0.1 \
        > "$REDIS_DIR/redis.log" 2>&1 &
    REDIS_PID=$!

    for i in $(seq 1 20); do
        if redis-cli -p "$REDIS_PORT" ping 2>/dev/null | grep -q PONG; then
            ok "Redis running on port $REDIS_PORT (PID $REDIS_PID)."
            return 0
        fi
        sleep 0.3
    done
    fail "Redis failed to start. Log: $REDIS_DIR/redis.log"
    tail -5 "$REDIS_DIR/redis.log"
    REDIS_PID=""
    return 1
}

_start_redis_docker() {
    local dport="$REDIS_PORT"
    # Try without sudo first, then with sudo
    local docker_cmd="docker"
    if ! docker info >/dev/null 2>&1 && command -v sudo >/dev/null 2>&1; then
        docker_cmd="sudo docker"
    fi

    $docker_cmd run -d --name cortex-redis \
        --restart unless-stopped \
        -p "127.0.0.1:${dport}:6379" \
        -v cortex-redis:/data \
        redis:7-alpine redis-server --port 6379 --save "" --appendonly no \
        2>/dev/null || {
        $docker_cmd start cortex-redis 2>/dev/null || true
    }

    for i in $(seq 1 20); do
        if redis-cli -p "$dport" ping 2>/dev/null | grep -q PONG; then
            ok "Redis running on port $dport (Docker)."
            REDIS_PORT="$dport"
            return 0
        fi
        sleep 0.3
    done
    return 1
}

ensure_redis || true

# ── Write .env with dynamic ports ──────────────────────────────────────
header "[Phase 0d/5] Configuring environment..."
if [ ! -f .env ]; then
    [ -f .env.example ] && cp .env.example .env || touch .env
    # Generate SECRET_KEY
    sk=$(command -v openssl >/dev/null && openssl rand -hex 32 || echo "cortex_sk_$(date +%s)_$RANDOM")
    update_env "SECRET_KEY" "$sk"
fi

update_env "DATABASE_URL" "postgresql+psycopg2://${CORTEX_PG_USER}:${CORTEX_PG_PASS}@127.0.0.1:${CORTEX_PG_PORT}/${CORTEX_PG_DB}"
update_env "QDRANT_HOST" "127.0.0.1"
update_env "QDRANT_PORT" "$QDRANT_PORT"
update_env "QDRANT_PREFER_GRPC" "false"
update_env "REDIS_URL" "redis://127.0.0.1:${REDIS_PORT}/0"
ok "Environment configured."

# ── Phase 1: Python dependencies ───────────────────────────────────────
header "[Phase 1/5] Installing Python dependencies (uv sync)..."
if [ ! -f "$BOOTSTRAP_DIR/uv-sync.stamp" ] || \
   [ pyproject.toml -nt "$BOOTSTRAP_DIR/uv-sync.stamp" ] || \
   [ uv.lock -nt "$BOOTSTRAP_DIR/uv-sync.stamp" ]; then
    uv sync
    touch "$BOOTSTRAP_DIR/uv-sync.stamp"
    ok "Python dependencies synchronized."
else
    ok "Python dependencies already up to date."
fi

# ── Phase 2: Database migrations ───────────────────────────────────────
header "[Phase 2/5] Applying database migrations..."
if ! "$PG_BIN_DIR/psql" -h 127.0.0.1 -p "$CORTEX_PG_PORT" -U postgres -d postgres -tAc "SELECT 1" >/dev/null 2>&1; then
    fail "Cannot connect to PostgreSQL on port $CORTEX_PG_PORT."
    fail "Check $CORTEX_PG_LOG — the data dir may be owned by another process."
    exit 1
fi
uv run alembic upgrade head
ok "Migrations applied."

# ── Phase 3: Frontend dependencies ─────────────────────────────────────
header "[Phase 3/5] Checking frontend dependencies..."
if [ -d "frontend" ]; then
    if command -v npm >/dev/null 2>&1; then
        if [ ! -d "frontend/node_modules" ] || \
           [ ! -f "frontend/node_modules/.package-lock.json" ] || \
           [ "frontend/package-lock.json" -nt "frontend/node_modules/.package-lock.json" ]; then
            warn "Installing frontend dependencies..."
            (cd frontend && npm install --no-audit --no-fund)
            ok "Frontend dependencies installed."
        else
            ok "Frontend node_modules verified."
        fi
    else
        fail "npm not found. Install Node.js: https://nodejs.org/"
        exit 1
    fi
else
    warn "frontend/ directory not found — skipping."
fi

# ── Phase 4: Find available ports for dev servers ──────────────────────
header "[Phase 4/5] Finding available ports for dev servers..."

# ── Backend health helpers ───────────────────────────────────────────────
# "alive" only means the HTTP server answers. A backend whose database is
# unreachable answers /health/live with 200 while every real request fails
# with 500 — that is exactly the "frontend and backend not connected" state.
# Adoption therefore requires READINESS (database reachable), not liveness.
backend_live() {
    curl -fsS --max-time 3 "http://localhost:$1/api/v1/health/live" >/dev/null 2>&1
}

backend_ready() {
    curl -fsS --max-time 5 "http://localhost:$1/api/v1/health/ready" >/dev/null 2>&1
}

# Stop whatever process listens on a port (used to replace a broken backend).
stop_port_listener() {
    local port="$1"
    local pids=""
    if command -v lsof >/dev/null 2>&1; then
        pids=$(lsof -ti ":$port" 2>/dev/null || true)
    fi
    if [ -z "$pids" ] && command -v fuser >/dev/null 2>&1; then
        pids=$(fuser -n tcp "$port" 2>/dev/null || true)
    fi
    [ -z "$pids" ] && return 0
    # shellcheck disable=SC2086
    kill $pids 2>/dev/null || true
    for _i in $(seq 1 20); do
        ss -tln 2>/dev/null | grep -qF ":$port " || return 0
        sleep 0.25
    done
    # shellcheck disable=SC2086
    kill -9 $pids 2>/dev/null || true
    sleep 0.5
}

# Adopt a *healthy* backend that is already running instead of starting a
# second one on another port. Two backends with different DSNs (one stale,
# pointing at a dead database) is how the UI ends up proxying to a backend
# that answers 500s or drops the connection.
ADOPTED_BACKEND=0
BACKEND_PORT=""
for _candidate in 8000 8001 8002 8003; do
    if ! ss -tln 2>/dev/null | grep -qF ":${_candidate} "; then
        continue
    fi
    if ! backend_live "$_candidate"; then
        continue  # not a Cortex backend — leave it alone
    fi
    if backend_ready "$_candidate"; then
        BACKEND_PORT="$_candidate"
        ADOPTED_BACKEND=1
        break
    fi
    # A Cortex backend that cannot reach its database is useless: every
    # request answers 500. Replace it instead of proxying the UI to it.
    warn "Backend on :${_candidate} is running but not ready (database unreachable) — restarting it"
    stop_port_listener "$_candidate"
done

if [ "$ADOPTED_BACKEND" -eq 1 ]; then
    ok "Adopting the healthy backend already running on :${BACKEND_PORT}"
else
    BACKEND_PORT=$(find_port 8000)
fi

# Adopt a frontend dev server that is already running, so the browser keeps
# talking to the same origin.
ADOPTED_FRONTEND=0
for _candidate in 3000 3001 3002 3003; do
    if ss -tln 2>/dev/null | grep -qF ":${_candidate} " &&
        curl -fsS --max-time 3 "http://localhost:${_candidate}/auth" >/dev/null 2>&1; then
        FRONTEND_PORT="$_candidate"
        ADOPTED_FRONTEND=1
        break
    fi
done

if [ "$ADOPTED_FRONTEND" -eq 1 ]; then
    # An adopted frontend keeps the backend URL it was started with. Verify
    # its proxy actually reaches the ready backend, otherwise restart it.
    if curl -fsS --max-time 5 "http://localhost:${FRONTEND_PORT}/api/v1/health/ready" >/dev/null 2>&1; then
        ok "Adopting the frontend already running on :${FRONTEND_PORT}"
    else
        warn "Frontend on :${FRONTEND_PORT} proxies to a dead backend — restarting it"
        stop_port_listener "$FRONTEND_PORT"
        ADOPTED_FRONTEND=0
    fi
fi

if [ "$ADOPTED_FRONTEND" -eq 0 ]; then
    FRONTEND_PORT=$(find_port 3000)
fi
ok "Backend port: $BACKEND_PORT | Frontend port: $FRONTEND_PORT"

# Write backend URL for frontend proxy. The proxy route reads this per
# request, so a running dev server follows the change without a restart.
mkdir -p frontend
echo "CORTEX_BACKEND_URL=http://localhost:${BACKEND_PORT}" > frontend/.env.local

# Record ports for the single-instance guard message
cat > "$BOOTSTRAP_DIR/ports.env" <<EOF
BACKEND_PORT=${BACKEND_PORT}
FRONTEND_PORT=${FRONTEND_PORT}
EOF

# ── Launch ─────────────────────────────────────────────────────────────
echo -e "\n${BOLD}${GREEN}══════════════════════════════════════════════${RESET}"
echo -e "${BOLD}${GREEN}  ✓ All services ready! Launching servers…     ${RESET}"
echo -e "${BOLD}${GREEN}══════════════════════════════════════════════${RESET}"
echo -e "${CYAN}Backend API:    ${BOLD}http://localhost:${BACKEND_PORT}${RESET}"
echo -e "${CYAN}Frontend UI:    ${BOLD}http://localhost:${FRONTEND_PORT}${RESET}"
echo -e "${YELLOW}Press Ctrl+C to stop all services.${RESET}\n"

# ── Cleanup ────────────────────────────────────────────────────────────
cleanup() {
    echo -e "\n\n${YELLOW}[+] Shutting down Cortex services...${RESET}"
    kill "${BACKEND_PID:-}" 2>/dev/null || true
    kill "${FRONTEND_PID:-}" 2>/dev/null || true
    [ -n "$QDRANT_PID" ] && kill "$QDRANT_PID" 2>/dev/null || true
    [ -n "$REDIS_PID" ] && kill "$REDIS_PID" 2>/dev/null || true
    if docker ps --format '{{.Names}}' 2>/dev/null | grep -q '^cortex-qdrant$'; then
        docker stop cortex-qdrant >/dev/null 2>&1 || true
    fi
    if docker ps --format '{{.Names}}' 2>/dev/null | grep -q '^cortex-redis$'; then
        docker stop cortex-redis >/dev/null 2>&1 || true
    fi
    # PostgreSQL is intentionally left running: .env points at it, and
    # stopping it turns every later start into "database unreachable" →
    # 500s across the whole app. The next start.sh reuses the same cluster.
    echo -e "${GREEN}[✓] PostgreSQL still running on port ${CORTEX_PG_PORT}.${RESET}"
    rm -f "$LOCK_FILE" "$BOOTSTRAP_DIR/ports.env"
    echo -e "${GREEN}[✓] All services stopped. Goodbye!${RESET}"
    exit 0
}

trap cleanup SIGINT SIGTERM EXIT

# Start backend
if [ "$ADOPTED_BACKEND" -eq 0 ]; then
    uv run uvicorn backend.app.main:app --host 0.0.0.0 --port "$BACKEND_PORT" \
        > >(tee "$BOOTSTRAP_DIR/backend.log") 2>&1 &
    BACKEND_PID=$!

    # Do not announce success before the backend can actually serve traffic.
    # A backend without a database answers every request with 500.
    ok "Waiting for the backend to become ready..."
    _backend_ready=0
    for _i in $(seq 1 90); do
        if backend_ready "$BACKEND_PORT"; then
            _backend_ready=1
            break
        fi
        if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
            break
        fi
        sleep 1
    done
    if [ "$_backend_ready" -ne 1 ]; then
        fail "Backend never became ready on port ${BACKEND_PORT}."
        fail "Last backend log lines:"
        tail -30 "$BOOTSTRAP_DIR/backend.log" 2>/dev/null || true
        exit 1
    fi
    ok "Backend ready on :${BACKEND_PORT}"
fi

# Start frontend
if [ -d "frontend" ] && [ "$ADOPTED_FRONTEND" -eq 0 ]; then
    (cd frontend && PORT="$FRONTEND_PORT" npm run dev) &
    FRONTEND_PID=$!

    ok "Waiting for the frontend to come up..."
    _frontend_ready=0
    for _i in $(seq 1 90); do
        if curl -fsS --max-time 3 "http://localhost:${FRONTEND_PORT}/auth" >/dev/null 2>&1; then
            _frontend_ready=1
            break
        fi
        if ! kill -0 "$FRONTEND_PID" 2>/dev/null; then
            break
        fi
        sleep 1
    done
    if [ "$_frontend_ready" -ne 1 ]; then
        fail "Frontend never came up on port ${FRONTEND_PORT}."
        exit 1
    fi
    ok "Frontend ready on :${FRONTEND_PORT}"
fi

# End-to-end connectivity check: the browser talks to the frontend, the
# frontend proxies to the backend. Verify that path actually works.
if curl -fsS --max-time 10 "http://localhost:${FRONTEND_PORT}/api/v1/health/ready" >/dev/null 2>&1; then
    ok "Frontend → backend proxy verified."
else
    fail "Frontend cannot reach the backend through its proxy."
    fail "Frontend: http://localhost:${FRONTEND_PORT}  Backend: http://localhost:${BACKEND_PORT}"
    exit 1
fi

wait
