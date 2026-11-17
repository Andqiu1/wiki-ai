#!/bin/bash
# Run a command with no internet at all (Linux only): a fresh network namespace with only the loopback
# interface, and no proxy settings. Needs unshare (util-linux) and permission to create namespaces.
#   devtools/offline.sh python -m pytest -q tests
#   devtools/offline.sh python devtools/e2e_check.py
HERE="$(cd "$(dirname "$0")" && pwd)"
exec unshare -n bash -c 'python3 "$0"/lo_up.py >/dev/null && exec env -u HTTPS_PROXY -u HTTP_PROXY -u https_proxy -u http_proxy -u ALL_PROXY -u all_proxy "${@}"' "$HERE" "$@"
