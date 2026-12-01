#!/usr/bin/env bash
set -euo pipefail

repo_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$repo_dir"

for command in initdb pg_ctl; do
    if ! command -v "$command" >/dev/null; then
        echo "Install PostgreSQL and add $command to PATH." >&2
        exit 1
    fi
done
if [[ ! -x .venv/bin/pytest ]]; then
    echo 'Run ./scripts/pelagia_env sync dev to install the test dependencies.' >&2
    exit 1
fi

mkdir -p tmp
test_dir=$(mktemp -d "$repo_dir/tmp/pg.XXXXXXXX")
data_dir="$test_dir/data"

cleanup() {
    if [[ -f "$data_dir/postmaster.pid" ]]; then
        if ! pg_ctl -D "$data_dir" -w -m fast stop >/dev/null; then
            echo "PostgreSQL shutdown failed. Test cluster retained at $test_dir." >&2
            return 1
        fi
    fi
    rm -rf -- "$test_dir"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

initdb -D "$data_dir" --username=pelagia_test --auth=trust --no-locale --encoding=UTF8 >/dev/null
# The random, private directory contains the only listener for this cluster.
if ! pg_ctl -D "$data_dir" -l "$test_dir/postgres.log" \
    -o "-c listen_addresses='' -c unix_socket_directories='..' -c unix_socket_permissions=0700 -p 5432" \
    -w start >/dev/null; then
    cat "$test_dir/postgres.log" >&2
    exit 1
fi

unset PGSERVICE PGHOSTADDR PGOPTIONS
PGHOST="$test_dir" PGPORT=5432 PELAGIA_TEST_DATABASE_DSN='dbname=postgres user=pelagia_test' \
    .venv/bin/pytest --basetemp "$test_dir/pytest" "$@"
