#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT_DIR/scripts/lib/pelagia_stack_runtime.sh"
RUN_DIR="${PELAGIA_RUN_DIR:-$ROOT_DIR/.pelagia/run}"
PID_DIR="$RUN_DIR/pids"
LOG_DIR="$RUN_DIR/logs"

PELAGIA_DATABASE_DSN="${PELAGIA_DATABASE_DSN:-postgresql://postgres:postgres@127.0.0.1:5432/pelagia}"
PELAGIA_DATABASE_SCHEMA="${PELAGIA_DATABASE_SCHEMA:-pelagia}"
PELAGIA_COLD_STORAGE_ENDPOINT="${PELAGIA_COLD_STORAGE_ENDPOINT:-http://127.0.0.1:7788}"
PELAGIA_HOT_STORAGE_ENDPOINT="${PELAGIA_HOT_STORAGE_ENDPOINT:-$PELAGIA_COLD_STORAGE_ENDPOINT}"
PELAGIA_COLD_STORAGE_TOKEN="${PELAGIA_COLD_STORAGE_TOKEN:-${SKERRY_TOKEN:-}}"
PELAGIA_HOT_STORAGE_TOKEN="${PELAGIA_HOT_STORAGE_TOKEN:-$PELAGIA_COLD_STORAGE_TOKEN}"
PELAGIA_COLD_STORAGE_TIMEOUT_SECONDS="${PELAGIA_COLD_STORAGE_TIMEOUT_SECONDS:-30}"
PELAGIA_HOT_STORAGE_TIMEOUT_SECONDS="${PELAGIA_HOT_STORAGE_TIMEOUT_SECONDS:-$PELAGIA_COLD_STORAGE_TIMEOUT_SECONDS}"
SKERRY_BIN="${SKERRY_BIN:-skerry}"
SKERRY_COLD_ROOT="${SKERRY_COLD_ROOT:-$ROOT_DIR/data/skerry-cold}"
SKERRY_HOT_ROOT="${SKERRY_HOT_ROOT:-$ROOT_DIR/data/skerry-hot}"
PELAGIA_API_HOST="${PELAGIA_API_HOST:-127.0.0.1}"
PELAGIA_API_PORT="${PELAGIA_API_PORT:-8000}"
PELAGIA_WORKER_STAGES="${PELAGIA_WORKER_STAGES:-extract_frames,source_discovery,interchange_create,telemetry_import,background_frames,preprocess_frames,segment,classify,feature_space_analysis,export_bundle,registry_load,registry_export}"
PELAGIA_WORKER_ID_PREFIX="${PELAGIA_WORKER_ID_PREFIX:-pelagia}"
PELAGIA_WORKER_COUNT="${PELAGIA_WORKER_COUNT:-1}"
PELAGIA_WORKER_COUNTS="${PELAGIA_WORKER_COUNTS:-}"
PELAGIA_ML_WORKER_COUNT="${PELAGIA_ML_WORKER_COUNT:-1}"
PELAGIA_IDLE_SLEEP_SECONDS="${PELAGIA_IDLE_SLEEP_SECONDS:-2.0}"
PELAGIA_REQUEUE_INTERVAL_SECONDS="${PELAGIA_REQUEUE_INTERVAL_SECONDS:-30.0}"
PELAGIA_INIT_ON_START="${PELAGIA_INIT_ON_START:-auto}"
PELAGIA_INIT_STATEMENT_TIMEOUT_MS="${PELAGIA_INIT_STATEMENT_TIMEOUT_MS:-0}"
PELAGIA_CPU_VENV="${PELAGIA_CPU_VENV:-$ROOT_DIR/.venv}"
PELAGIA_START_V2_WEB="${PELAGIA_START_V2_WEB:-0}"
PELAGIA_WEB_PORT="${PELAGIA_WEB_PORT:-5173}"

mkdir -p "$PID_DIR" "$LOG_DIR"

cd "$ROOT_DIR"

venv_python() {
    local venv_path="$1"
    local label="$2"
    if [[ ! -x "$venv_path/bin/python" ]]; then
        echo "$label virtual environment must contain an executable bin/python: $venv_path" >&2
        return 2
    fi
    echo "$venv_path/bin/python"
}

CPU_PYTHON="$(venv_python "$PELAGIA_CPU_VENV" "CPU")"

worker_runtime_for_stage() {
    printf 'cpu|%s|%s\n' "$CPU_PYTHON" "$PELAGIA_CPU_VENV"
}

is_running() {
    local pid_file="$1"
    if [[ ! -f "$pid_file" ]]; then
        return 1
    fi
    local pid kill_output
    pid="$(cat "$pid_file")"
    if [[ -z "$pid" ]]; then
        return 1
    fi
    if kill_output="$(kill -0 "$pid" 2>&1)"; then
        return 0
    fi
    [[ "$kill_output" == *"Operation not permitted"* ]]
}

start_process() {
    local name="$1"
    shift
    local pid_file="$PID_DIR/$name.pid"
    local log_file="$LOG_DIR/$name.log"
    if is_running "$pid_file"; then
        echo "$name already running with pid $(cat "$pid_file")"
        return
    fi
    nohup "$@" >"$log_file" 2>&1 &
    echo "$!" >"$pid_file"
    sleep 0.3
    if ! is_running "$pid_file"; then
        rm -f "$pid_file"
        echo "failed to start $name; log follows:"
        tail -80 "$log_file" || true
        return 1
    fi
    echo "started $name pid=$(cat "$pid_file") log=$log_file"
}

stop_pid_file() {
    local name="$1"
    local pid_file="$PID_DIR/$name.pid"
    if ! is_running "$pid_file"; then
        rm -f "$pid_file"
        echo "$name is not running"
        return
    fi
    local pid
    pid="$(cat "$pid_file")"
    kill "$pid" 2>/dev/null || true
    for _ in {1..20}; do
        if ! kill -0 "$pid" 2>/dev/null; then
            rm -f "$pid_file"
            echo "stopped $name"
            return
        fi
        sleep 0.25
    done
    kill -9 "$pid" 2>/dev/null || true
    rm -f "$pid_file"
    echo "force-stopped $name"
}

cleanup_stale_pid_files() {
    local pid_file name
    for pid_file in "$PID_DIR"/*.pid; do
        [[ -e "$pid_file" ]] || return 0
        if ! is_running "$pid_file"; then
            name="$(basename "$pid_file" .pid)"
            rm -f "$pid_file"
            echo "removed stale pid file for $name"
        fi
    done
}

is_positive_integer() {
    [[ "$1" =~ ^[1-9][0-9]*$ ]]
}

worker_count_for_stage() {
    local stage="$1"
    local count="$PELAGIA_WORKER_COUNT"
    # Oracle/GPU admission has its own pool, independent of CPU concurrency.
    if [[ "$stage" == "classify" ]]; then count="$PELAGIA_ML_WORKER_COUNT"; fi
    if [[ -n "$PELAGIA_WORKER_COUNTS" ]]; then
        local entries raw_entry entry entry_stage entry_count
        IFS=',' read -r -a entries <<<"$PELAGIA_WORKER_COUNTS"
        for raw_entry in "${entries[@]}"; do
            entry="$(echo "$raw_entry" | xargs)"
            [[ -z "$entry" ]] && continue
            if [[ "$entry" != *=* ]]; then
                echo "invalid PELAGIA_WORKER_COUNTS entry '$entry'; expected stage=count" >&2
                return 2
            fi
            entry_stage="$(echo "${entry%%=*}" | xargs)"
            entry_count="$(echo "${entry#*=}" | xargs)"
            if [[ "$entry_stage" == "$stage" ]]; then
                count="$entry_count"
            fi
        done
    fi
    if ! is_positive_integer "$count"; then
        echo "worker count for stage '$stage' must be a positive integer, got '$count'" >&2
        return 2
    fi
    echo "$count"
}

worker_name_for_stage() {
    local stage="$1"
    local index="$2"
    echo "$PELAGIA_WORKER_ID_PREFIX-${stage//_/-}-$index"
}

storage_is_ready() {
    "$CPU_PYTHON" -m Pelagia.cli.app check-system \
        --database-dsn "$PELAGIA_DATABASE_DSN" \
        --schema "$PELAGIA_DATABASE_SCHEMA" \
        >"$LOG_DIR/storage-check.log" 2>&1
}

skerry_endpoint_listen_address() {
    local endpoint="$1"
    endpoint="${endpoint#http://}"
    endpoint="${endpoint#https://}"
    endpoint="${endpoint%%/*}"
    printf '%s\n' "$endpoint"
}

start_skerry_store() {
    local name="$1" endpoint="$2" root="$3" token="$4"
    local listen
    listen="$(skerry_endpoint_listen_address "$endpoint")"
    if [[ "$endpoint" != http://127.0.0.1:* && "$endpoint" != http://localhost:* ]]; then
        echo "not launching $name because its endpoint is externally managed: $endpoint"
        return
    fi
    if ! command -v "$SKERRY_BIN" >/dev/null 2>&1; then
        echo "SkerryKV executable not found: $SKERRY_BIN (set SKERRY_BIN or install skerry)" >&2
        return 2
    fi
    if [[ ! -f "$root/config.toml" ]]; then
        mkdir -p "$root"
        "$SKERRY_BIN" init --path "$root" >"$LOG_DIR/$name.init.log" 2>&1
    fi
    start_process "$name" env "SKERRY_LISTEN=$listen" "SKERRY_ROOT=$root/data" "SKERRY_TOKEN=$token" \
        "$SKERRY_BIN" serve --config "$root/config.toml"
    for _ in {1..240}; do
        if SKERRY_TOKEN="$token" "$SKERRY_BIN" status --connect "$endpoint" >/dev/null 2>&1; then
            return
        fi
        sleep 0.5
    done
    echo "$name did not become ready at $endpoint" >&2
    return 1
}

start_skerry_stores() {
    start_skerry_store skerry-cold "$PELAGIA_COLD_STORAGE_ENDPOINT" "$SKERRY_COLD_ROOT" "$PELAGIA_COLD_STORAGE_TOKEN"
    if [[ "$PELAGIA_HOT_STORAGE_ENDPOINT" == "$PELAGIA_COLD_STORAGE_ENDPOINT" ]]; then
        return
    fi
    start_skerry_store skerry-hot "$PELAGIA_HOT_STORAGE_ENDPOINT" "$SKERRY_HOT_ROOT" "$PELAGIA_HOT_STORAGE_TOKEN"
}

initialize_system() {
    local log_file="$LOG_DIR/init-system.log"
    case "$PELAGIA_INIT_ON_START" in
        never)
            echo "skipping storage initialization because PELAGIA_INIT_ON_START=never"
            return
            ;;
        auto)
            if storage_is_ready; then
                echo "storage already initialized"
                return
            fi
            ;;
        always)
            ;;
        *)
            echo "PELAGIA_INIT_ON_START must be one of: auto, always, never"
            return 2
            ;;
    esac

    echo "initializing storage..."
    if ! PELAGIA_DB_STATEMENT_TIMEOUT_MS="$PELAGIA_INIT_STATEMENT_TIMEOUT_MS" "$CPU_PYTHON" -m Pelagia.cli.app init-system \
        --database-dsn "$PELAGIA_DATABASE_DSN" \
        --schema "$PELAGIA_DATABASE_SCHEMA" >"$log_file" 2>&1; then
        echo "failed to initialize storage; log follows:"
        tail -120 "$log_file" || true
        return 1
    fi
    echo "initialized storage log=$log_file"
}

prepare_web() {
    if is_running "$PID_DIR/web.pid"; then
        return
    fi
    if [[ "$PELAGIA_WEB_PORT" == "$PELAGIA_API_PORT" ]]; then
        echo "Pelagia web and API need different ports (set PELAGIA_WEB_PORT or PELAGIA_API_PORT)" >&2
        return 2
    fi
    pelagia_require_available_tcp_port 127.0.0.1 "$PELAGIA_WEB_PORT" "Pelagia web" "$CPU_PYTHON"
    local program
    for program in node npm curl; do
        if ! command -v "$program" >/dev/null 2>&1; then
            echo "Pelagia web requires $program on PATH" >&2
            return 2
        fi
    done
    if ! web_vite_executable >/dev/null || [[ ! -f node_modules/.package-lock.json || package-lock.json -nt node_modules/.package-lock.json ]]; then
        npm ci --include=dev
    fi
}

web_vite_executable() {
    local executable
    for executable in "$ROOT_DIR/apps/web/node_modules/.bin/vite" "$ROOT_DIR/node_modules/.bin/vite"; do
        if [[ -x "$executable" ]]; then
            printf '%s\n' "$executable"
            return
        fi
    done
    return 1
}

start_web() {
    local web_url="http://127.0.0.1:$PELAGIA_WEB_PORT"
    local api_url="${PELAGIA_DEV_API:-http://127.0.0.1:$PELAGIA_API_PORT}"
    local vite
    # Launch Vite directly so the PID file tracks the server rather than npm.
    (
        cd "$ROOT_DIR/apps/web"
        vite="$(web_vite_executable)"
        start_process web env "PELAGIA_DEV_API=$api_url" "$vite" \
            dev --host 127.0.0.1 --port "$PELAGIA_WEB_PORT" --strictPort
    )
    for _ in {1..60}; do
        if ! is_running "$PID_DIR/web.pid" || ! is_running "$PID_DIR/api.pid"; then
            break
        fi
        if curl --noproxy 127.0.0.1 --fail --silent --max-time 1 "$web_url/" >/dev/null &&
            curl --noproxy 127.0.0.1 --fail --silent --max-time 1 "$web_url/api/health/postgres" >/dev/null; then
            echo "web url=$web_url"
            return
        fi
        sleep 0.5
    done
    echo "Pelagia web or its API proxy did not become ready. See $LOG_DIR/web.log and $LOG_DIR/api.log" >&2
    return 1
}

start_stack() {
    cleanup_stale_pid_files
    if ! is_running "$PID_DIR/api.pid"; then
        pelagia_require_available_tcp_port "$PELAGIA_API_HOST" "$PELAGIA_API_PORT" "Pelagia API" "$CPU_PYTHON"
    fi
    if [[ "$PELAGIA_START_V2_WEB" == 1 ]]; then
        prepare_web
    fi
    start_skerry_stores
    initialize_system

    export PELAGIA_DATABASE_DSN
    export PELAGIA_DATABASE_SCHEMA
    export PELAGIA_COLD_STORAGE_ENDPOINT PELAGIA_COLD_STORAGE_TOKEN PELAGIA_COLD_STORAGE_TIMEOUT_SECONDS
    export PELAGIA_HOT_STORAGE_ENDPOINT PELAGIA_HOT_STORAGE_TOKEN PELAGIA_HOT_STORAGE_TIMEOUT_SECONDS

    start_process api \
        "$CPU_PYTHON" -m uvicorn Pelagia.api.app:create_app \
        --factory \
        --host "$PELAGIA_API_HOST" \
        --port "$PELAGIA_API_PORT"

    IFS=',' read -r -a stages <<<"$PELAGIA_WORKER_STAGES"
    for raw_stage in "${stages[@]}"; do
        stage="$(echo "$raw_stage" | xargs)"
        if [[ -z "$stage" ]]; then
            continue
        fi
        local runtime
        if ! runtime="$(worker_runtime_for_stage "$stage")"; then
            return 2
        fi
        IFS='|' read -r runtime_profile worker_python worker_venv <<<"$runtime"
        worker_count="$(worker_count_for_stage "$stage")"
        for ((worker_index = 1; worker_index <= worker_count; worker_index++)); do
            worker_id="$(worker_name_for_stage "$stage" "$worker_index")"
            if [[ -n "$worker_venv" ]]; then
                start_process "$worker_id" \
                    env "VIRTUAL_ENV=$worker_venv" "PATH=$worker_venv/bin:$PATH" "PELAGIA_WORKER_PROFILE=$runtime_profile" \
                    "$worker_python" -m Pelagia.cli.app worker_run \
                    --database-dsn "$PELAGIA_DATABASE_DSN" \
                    --schema "$PELAGIA_DATABASE_SCHEMA" \
                    --worker-id "$worker_id" \
                    --stages "$stage" \
                    --idle-sleep-seconds "$PELAGIA_IDLE_SLEEP_SECONDS" \
                    --requeue-interval-seconds "$PELAGIA_REQUEUE_INTERVAL_SECONDS"
            else
                start_process "$worker_id" \
                    env "PELAGIA_WORKER_PROFILE=$runtime_profile" \
                    "$worker_python" -m Pelagia.cli.app worker_run \
                    --database-dsn "$PELAGIA_DATABASE_DSN" \
                    --schema "$PELAGIA_DATABASE_SCHEMA" \
                    --worker-id "$worker_id" \
                    --stages "$stage" \
                    --idle-sleep-seconds "$PELAGIA_IDLE_SLEEP_SECONDS" \
                    --requeue-interval-seconds "$PELAGIA_REQUEUE_INTERVAL_SECONDS"
            fi
        done
    done

    echo "api url=http://$PELAGIA_API_HOST:$PELAGIA_API_PORT"
    echo "logs=$LOG_DIR"
    echo "pids=$PID_DIR"
    if [[ "$PELAGIA_START_V2_WEB" == 1 ]]; then
        start_web
    fi
}

stop_stack() {
    if [[ "$PELAGIA_START_V2_WEB" == 1 ]]; then
        stop_pid_file web
    fi
    IFS=',' read -r -a stages <<<"$PELAGIA_WORKER_STAGES"
    for raw_stage in "${stages[@]}"; do
        stage="$(echo "$raw_stage" | xargs)"
        if [[ -z "$stage" ]]; then
            continue
        fi
        worker_count="$(worker_count_for_stage "$stage")"
        for ((worker_index = 1; worker_index <= worker_count; worker_index++)); do
            worker_id="$(worker_name_for_stage "$stage" "$worker_index")"
            if [[ "$PELAGIA_START_V2_WEB" == 1 ]] && ! is_running "$PID_DIR/$worker_id.pid"; then
                continue
            fi
            "$CPU_PYTHON" -m Pelagia.cli.app worker_shutdown "$worker_id" \
                --database-dsn "$PELAGIA_DATABASE_DSN" \
                --schema "$PELAGIA_DATABASE_SCHEMA" \
                --reason "dev stack stop" >"$LOG_DIR/$worker_id.shutdown.log" 2>&1 || true
            stop_pid_file "$worker_id"
        done
    done
    # Workers added with a previous count override still belong to this stack.
    # Use the recorded inventory so a later stop cannot leave them processing.
    for pid_file in "$PID_DIR/$PELAGIA_WORKER_ID_PREFIX"-*.pid; do
        [[ -f "$pid_file" ]] || continue
        is_running "$pid_file" || continue
        worker_id="$(basename "$pid_file" .pid)"
        "$CPU_PYTHON" -m Pelagia.cli.app worker_shutdown "$worker_id" \
            --database-dsn "$PELAGIA_DATABASE_DSN" \
            --schema "$PELAGIA_DATABASE_SCHEMA" \
            --reason "dev stack stop" >"$LOG_DIR/$worker_id.shutdown.log" 2>&1 || true
        stop_pid_file "$worker_id"
    done
    stop_pid_file api
    stop_pid_file skerry-hot
    stop_pid_file skerry-cold
}

status_stack() {
    cleanup_stale_pid_files
    for pid_file in "$PID_DIR"/*.pid; do
        [[ -e "$pid_file" ]] || {
            echo "no pid files in $PID_DIR"
            return
        }
        name="$(basename "$pid_file" .pid)"
        if is_running "$pid_file"; then
            echo "$name running pid=$(cat "$pid_file")"
        else
            echo "$name stopped stale_pid=$(cat "$pid_file")"
        fi
    done
}

case "${1:-start}" in
    start)
        start_stack
        ;;
    stop)
        stop_stack
        ;;
    restart)
        stop_stack
        start_stack
        ;;
    status)
        status_stack
        ;;
    *)
        echo "usage: $0 [start|stop|restart|status]"
        exit 2
        ;;
esac
