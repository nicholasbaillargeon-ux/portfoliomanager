#!/usr/bin/env bash
# Full benchmark: unit + API + resilience tests, performance, then a real
# browser-DOM pass against a live server.
#
#   ./tests/run_all.sh
#
# Uses a throwaway database on port 8102 — the live app and portfolio.db are
# never touched.
set -uo pipefail
cd "$(dirname "$0")/.."

PORT=8102
DB=$(mktemp -u /tmp/grandpa-bench-XXXXXX.db)
FAILED=0
step() { printf '\n\033[1m=== %s ===\033[0m\n' "$1"; }
verdict() { if [ "$1" -eq 0 ]; then echo "  -> OK"; else echo "  -> FAILED"; FAILED=1; fi; }

step "1/4  Correctness suite (pytest)"
uv run pytest tests/ -q -p no:cacheprovider 2>&1 | grep -vE "StarletteDeprecation|from starlette" | tail -6
verdict "${PIPESTATUS[0]}"

step "2/4  Performance benchmark"
uv run python tests/bench.py --lots 500 2>&1 | grep -vE "StarletteDeprecation|from starlette"
verdict "$?"

step "3/4  Starting a scratch server on :$PORT"
GRANDPA_DB="$DB" uv run uvicorn app:app --host 127.0.0.1 --port "$PORT" >/tmp/grandpa-bench.log 2>&1 &
for _ in $(seq 1 60); do
  curl -sf "http://127.0.0.1:$PORT/api/portfolio" >/dev/null && break
  sleep 0.5
done
SRV=$(ss -ltnp 2>/dev/null | grep ":$PORT" | grep -oP 'pid=\K[0-9]+' | head -1)
if [ -z "$SRV" ]; then echo "  -> server failed to start"; cat /tmp/grandpa-bench.log; exit 1; fi
echo "  server pid $SRV"

# Fixture: one long-term lot partially sold, one short-term lot fully sold.
api() { curl -sf -X POST "http://127.0.0.1:$PORT$1" -H 'Content-Type: application/json' -d "$2" >/dev/null; }
api /api/lots '{"symbol":"AAPL","stock_name":"Apple Inc.","broker":"Fidelity Joint Brokerage","acct_last4":"1234","purchase_date":"2023-03-15","shares":100,"price":150.25,"fee":4.95}'
api /api/lots '{"symbol":"MSFT","stock_name":"Microsoft Corp","broker":"Schwab IRA","acct_last4":"9988","purchase_date":"2026-04-01","shares":50,"price":400,"fee":0}'
api /api/lots/1/sales '{"sale_date":"2026-01-10","shares_sold":40,"sale_price":230,"sale_fee":4.95}'
api /api/lots/2/sales '{"sale_date":"2026-08-01","shares_sold":50,"sale_price":380,"sale_fee":0}'
echo "  seeded 2 lots / 2 sales"

step "4/4  Front-end DOM tests"
if [ ! -d tests/node_modules ]; then
  echo "  installing jsdom..."
  (cd tests && npm install --silent >/dev/null 2>&1)
fi
BASE="http://127.0.0.1:$PORT" node tests/frontend.mjs
verdict "$?"

kill "$SRV" 2>/dev/null
rm -f "$DB" "$DB-wal" "$DB-shm"

printf '\n\033[1m%s\033[0m\n' "$([ $FAILED -eq 0 ] && echo 'ALL BENCHMARKS PASSED' || echo 'SOME BENCHMARKS FAILED')"
exit $FAILED
