#!/usr/bin/env bash
# Compatibility entry point; execution approval and systemd supervision are required.
set -euo pipefail
exec /usr/bin/python3 -IB "$(dirname "$0")/disk_saturation.py" "$@"
