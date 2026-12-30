#!/usr/bin/env bash
set -Eeuo pipefail

ARIA2C=${1:-aria2c}
SERVICE_CORES=${2:-}
CPU_LIMIT=${3:-20}
SABNZBDPLUS=${4:-}
USE_VARNO=${USE_VARNO:-false}
VARNO_BIN=${VARNO_BIN:-varno}
APP_DIR="$(pwd)"

log() {
    printf '[services] %s\n' "$*"
}

fail() {
    log "ERROR: $*"
    exit 1
}

require_binary() {
    command -v "$1" >/dev/null 2>&1 || fail "Required binary '$1' is not installed or not in PATH."
}

run_with_affinity() {
    if [ -n "$SERVICE_CORES" ]; then
        taskset -c "$SERVICE_CORES" "$@"
    else
        "$@"
    fi
}

wait_for_tcp() {
    local host="$1"
    local port="$2"
    local name="$3"
    local attempt
    for attempt in $(seq 1 30); do
        if nc -z "$host" "$port" >/dev/null 2>&1; then
            log "$name is listening on $host:$port."
            return 0
        fi
        sleep 1
    done
    fail "$name did not listen on $host:$port within 30 seconds."
}

wait_for_aria2_rpc() {
    local payload='{"jsonrpc":"2.0","id":"wzml-health","method":"aria2.getVersion"}'
    if [ "${USE_VARNO}" = "true" ] && [ -n "${VARNO_RPC_SECRET:-}" ]; then
        payload="{\"jsonrpc\":\"2.0\",\"id\":\"wzml-health\",\"method\":\"aria2.getVersion\",\"params\":[\"token:${VARNO_RPC_SECRET}\"]}"
    fi
    local attempt
    for attempt in $(seq 1 30); do
        if curl -fsS \
            -H 'Content-Type: application/json' \
            --data "$payload" \
            http://127.0.0.1:6800/jsonrpc >/dev/null 2>&1; then
            log "download RPC (${1:-aria2}) is ready."
            return 0
        fi
        sleep 1
    done
    fail "download RPC did not become ready on http://127.0.0.1:6800/jsonrpc."
}

mkdir -p downloads download-temp logs configs/ac configs/sabnzbd

require_binary curl
require_binary nc

if [ "${USE_VARNO}" = "true" ] && command -v "${VARNO_BIN}" >/dev/null 2>&1; then
    if [ -z "${VARNO_RPC_SECRET:-}" ]; then
        if [ -f "configs/ac/varno.secret" ]; then
            VARNO_RPC_SECRET="$(cat configs/ac/varno.secret)"
        else
            VARNO_RPC_SECRET="$(head -c 24 /dev/urandom | base64 | tr -d '/+=\n')"
            umask 077
            printf '%s' "${VARNO_RPC_SECRET}" > configs/ac/varno.secret
        fi
    fi
    export VARNO_RPC_SECRET
    if pgrep -x aria2c >/dev/null 2>&1; then
        log "Stopping legacy aria2c before starting Varno."
        pkill -x aria2c || true
    fi
    if pgrep -x "$(basename "${VARNO_BIN}")" >/dev/null 2>&1; then
        log "Stopping previous varno process before restart."
        pkill -x "$(basename "${VARNO_BIN}")" || true
        sleep 0.5
    fi
    touch "${APP_DIR}/configs/ac/varno.session"
    log "Starting Varno Rust download engine on 127.0.0.1:6800."
    "${VARNO_BIN}" \
        --no-conf=true \
        --no-netrc=true \
        --quiet=true \
        --enable-rpc=true \
        -D=true \
        --rpc-listen-port=6800 \
        --dir="${APP_DIR}/downloads" \
        --input-file="${APP_DIR}/configs/ac/varno.session" \
        --save-session="${APP_DIR}/configs/ac/varno.session" \
        --file-allocation=none \
        --disk-cache=16M \
        -x16 -s16 -k1M
    wait_for_tcp 127.0.0.1 6800 varno
    wait_for_aria2_rpc varno
else
    require_binary "$ARIA2C"
    if pgrep -x "$ARIA2C" >/dev/null 2>&1; then
        log "Stopping previous aria2 process before restart."
        pkill -x "$ARIA2C" || true
    fi

    tracker_list=""
    if tracker_list=$(curl -fsSL --max-time 20 https://ngosang.github.io/trackerslist/trackers_all_http.txt | awk 'NF' | paste -sd, -); then
        log "Loaded HTTP-only public tracker list for aria2."
    else
        log "Tracker list download failed; starting aria2 without extra trackers."
        tracker_list=""
    fi

    aria2_args=(
        --conf-path=configs/ac/ac.conf
        --daemon=true
        --rpc-listen-all=true
        --rpc-listen-port=6800
        --dir="${APP_DIR}/downloads"
        --input-file="${APP_DIR}/configs/ac/aria2.session"
        --save-session="${APP_DIR}/configs/ac/aria2.session"
        --log="${APP_DIR}/logs/aria2.log"
        --log-level=notice
    )

    if [ -n "$tracker_list" ]; then
        aria2_args+=(--bt-tracker="$tracker_list")
    fi

    touch "${APP_DIR}/configs/ac/aria2.session"
    log "Starting aria2."
    run_with_affinity "$ARIA2C" "${aria2_args[@]}"
    wait_for_tcp 127.0.0.1 6800 aria2
    wait_for_aria2_rpc aria2
fi

if [ -n "$SABNZBDPLUS" ]; then
    require_binary "$SABNZBDPLUS"
    require_binary cpulimit
    sab_process_name=$(basename "$SABNZBDPLUS")
    sab_config="configs/sabnzbd/SABnzbd.ini"

    if [ ! -f "$sab_config" ]; then
        fail "SABnzbd config '$sab_config' is missing. Restore configs/sabnzbd/SABnzbd.ini or disable NZB support."
    fi

    if pgrep -x "$sab_process_name" >/dev/null 2>&1; then
        log "Stopping previous SABnzbd process before restart."
        pkill -x "$sab_process_name" || true
    fi

    log "Starting SABnzbd."
    if [ -n "$SERVICE_CORES" ]; then
        sab_cmd=(taskset -c "$SERVICE_CORES" cpulimit -l "$CPU_LIMIT" -- "$SABNZBDPLUS" -f "$sab_config" -s 0.0.0.0:8070 -b 0 -d -c -l 0 --console)
    else
        sab_cmd=(cpulimit -l "$CPU_LIMIT" -- "$SABNZBDPLUS" -f "$sab_config" -s 0.0.0.0:8070 -b 0 -d -c -l 0 --console)
    fi
    log "SABnzbd command: ${sab_cmd[*]}"
    if ! "${sab_cmd[@]}"; then
        fail "SABnzbd failed to launch. component=SABnzbd command='${sab_cmd[*]}' config='$sab_config'. Check the config file and port 8070."
    fi
    wait_for_tcp 127.0.0.1 8070 SABnzbd
fi
