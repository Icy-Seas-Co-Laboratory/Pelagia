#!/usr/bin/env bash
set -euo pipefail

base_url="${1:-http://127.0.0.1:8081}"
base_url="${base_url%/}"
api_base="${2:-$base_url/api}"
api_base="${api_base%/}"

if ! command -v curl >/dev/null 2>&1; then
    echo "curl is required to run the Pelagia v2 web smoke check" >&2
    exit 2
fi

page="$(curl --fail --silent --show-error --location --max-time 10 "$base_url/")"
# The Node server renders a session shell until the browser restores its session.
if [[ "$page" != *'aria-label="Pelagia session"'* && "$page" != *"Sign in to Pelagia"* ]]; then
    echo "the Pelagia v2 workspace was not returned by $base_url" >&2
    exit 1
fi

capabilities="$(curl --fail --silent --show-error --location --max-time 10 "$api_base/v2/capabilities")"
if [[ ! "$capabilities" =~ \"version\"[[:space:]]*:[[:space:]]*2[[:space:]]*[,}] ]] ||
    [[ "$capabilities" != *"versioned_roi_refinement.v1"* ]]; then
    echo "the API at $api_base did not return Pelagia v2 capabilities" >&2
    exit 1
fi

echo "Pelagia v2 web is available at $base_url and its API at $api_base"
