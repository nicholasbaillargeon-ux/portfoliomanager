#!/usr/bin/env bash
# Start Grandpa's Stock Portfolio Manager by hand, for testing changes.
#
# The always-on copy runs as the `grandpa-app` systemd service on port 8100, so
# this script uses 8101 to avoid fighting with it. Both read the same
# portfolio.db, so anything you enter here shows up in the live app too.
#
#   ./run.sh              -> http://localhost:8101
#   PORT=9000 ./run.sh    -> http://localhost:9000
set -euo pipefail
cd "$(dirname "$0")"

PORT="${PORT:-8101}"

echo "Starting Stock Portfolio Manager on http://localhost:${PORT}"
echo "(also reachable on this network at http://$(hostname -I 2>/dev/null | awk '{print $1}'):${PORT})"
echo "Press Ctrl-C to stop."
echo

exec uv run uvicorn app:app --host 0.0.0.0 --port "${PORT}"
