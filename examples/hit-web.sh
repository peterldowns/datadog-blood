#!/bin/sh
set -eu

base=${1:-http://127.0.0.1:${BLOOD_WEB_PORT:-8080}}
base=${base%/}
response_dir=$(mktemp -d)
trap 'rm -rf "$response_dir"' EXIT
trap 'exit 1' HUP INT TERM

request() {
    route=$1
    expected=$2
    status=$(curl --silent --show-error --max-time 10 \
        --dump-header "$response_dir/headers" --output "$response_dir/body" \
        --write-out '%{http_code}' "$base$route")
    trace_id=$(awk 'tolower($1) == "x-trace-id:" { sub(/\r$/, "", $2); print $2 }' "$response_dir/headers")
    if [ "$status" != "$expected" ] || [ -z "$trace_id" ]; then
        printf 'GET %s returned HTTP %s (expected %s with an exported trace ID)\n' "$route" "$status" "$expected" >&2
        cat "$response_dir/body" >&2
        exit 1
    fi
    printf 'GET %s → %s  trace=%s\n' "$route" "$status" "$trace_id"
}

request /health 200
request /items/notebook 200
request /items/mug 200
request /items/unknown 404
