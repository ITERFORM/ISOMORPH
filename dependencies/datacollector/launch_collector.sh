#!/bin/bash
# Launch the BTQuant collector. Run from the datacollector dir.
DIR="$(cd "$(dirname "$0")" && pwd)"
REPO="/home/alca/projects/PubBTQuant"

# Resolve credentials from the mode-600 secrets file (never from the repo).
export BTQ_DB_PASSWORD="$(/home/alca/.btq/bin/python3.14 -c "
import sys
sys.path.insert(0, '$REPO')
import btq_secrets
print(btq_secrets.get('password'))")"

export BTQ_DB_SERVER="localhost"

echo "BTQ_DB_PASSWORD resolved: $([ -n "$BTQ_DB_PASSWORD" ] && echo SET || echo EMPTY)"
echo "cwd=$(pwd)"
exec ./market_data_collector
PYEOF_MARKER = None
