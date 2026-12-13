#!/usr/bin/env bash
set -euo pipefail
# One supervised cycle per active camera; cap CPU-heavy concurrent pipelines.
exec python -m detection.scheduler
