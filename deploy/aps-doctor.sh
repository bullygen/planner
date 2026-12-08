#!/usr/bin/env bash
set -euo pipefail
APS_CHECKOUT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$APS_CHECKOUT_ROOT/src/app/backend/deploy/doctor.py" "$@"
