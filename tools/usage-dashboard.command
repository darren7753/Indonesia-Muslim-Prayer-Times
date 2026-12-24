#!/bin/zsh
# Double-click to open the usage dashboard. Close the Terminal window to stop it.
# If it is already running, this only opens the page.
cd "${0:A:h}/.." || exit 1
path=(/opt/homebrew/bin /usr/local/bin ~/.local/bin $path)
port=8517
url="http://localhost:$port"

if curl -sf "$url/_stcore/health" >/dev/null; then
  open "$url"
  exit
fi

echo "Starting the dashboard. Close this window to stop it."
exec uv run --with streamlit streamlit run tools/usage_dashboard.py --server.port $port
