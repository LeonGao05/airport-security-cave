#!/bin/bash
# Double-click: starts the server and opens the example scene in the editor. Keep this window open while you work.
cd "$(dirname "$0")"
if command -v python3 >/dev/null 2>&1 && python3 -c "import sys" >/dev/null 2>&1; then
  python3 server.py &
  SERVER=$!
  sleep 2
  open "https://localhost:8443/?project=rain_is_coming_key.json"
  wait $SERVER
else
  echo ""
  echo "Python 3 is not installed on this Mac."
  echo "Install it from https://www.python.org/downloads/ (the macOS installer), then double-click this file again."
  open "https://www.python.org/downloads/"
fi
echo ""
read -p "Press Enter to close this window."
