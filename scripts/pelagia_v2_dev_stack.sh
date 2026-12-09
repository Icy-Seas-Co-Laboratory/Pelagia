#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

case "${1:-start}" in
    start|stop|restart|status) ;;
    -h|--help)
        echo "usage: $0 [start|stop|restart|status]"
        exit 0
        ;;
    *)
        echo "usage: $0 [start|stop|restart|status]" >&2
        exit 2
        ;;
esac

cd "$ROOT_DIR"
export PELAGIA_START_V2_WEB=1
export PELAGIA_RUN_DIR="${PELAGIA_RUN_DIR:-$ROOT_DIR/.pelagia/run/v2}"
export PELAGIA_WORKER_ID_PREFIX=pelagia-v2
export PELAGIA_WORKER_STAGES="${PELAGIA_WORKER_STAGES:-extract_frames,source_discovery,background_frames,preprocess_frames,segment,versioned_roi_refinement,classify}"
exec "$ROOT_DIR/scripts/pelagia_dev_stack.sh" "$@"
