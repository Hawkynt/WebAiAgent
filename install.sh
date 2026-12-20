#!/usr/bin/env bash
# Installs WebAiAgent from this folder: a virtual environment in .venv, and the `webaiagent` command
# linked into ~/.local/bin, so `webaiagent` starts it from anywhere.
#
#   ./install.sh              install or update
#   ./install.sh --service    also run it as a systemd user service: started at login, restarted
#                             whenever it ends (S5.2a); WEBAIAGENT_PARALLEL sets --parallel (5)
#   ./install.sh --uninstall  remove the link and the service (the folder and .venv stay)
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bin="${XDG_BIN_HOME:-$HOME/.local/bin}"
link="$bin/webaiagent"
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
unit="$units/webaiagent.service"

if [[ "${1:-}" == "--uninstall" ]]; then
  if [[ -f "$unit" ]]; then
    systemctl --user disable --now webaiagent.service 2>/dev/null || true
    rm "$unit"
    systemctl --user daemon-reload 2>/dev/null || true
    echo "removed $unit"
  fi
  if [[ -L "$link" ]]; then rm "$link"; echo "removed $link"; else echo "no link at $link"; fi
  exit 0
fi
service=""
if [[ "${1:-}" == "--service" ]]; then service=1; shift; fi
if [[ $# -gt 0 ]]; then
  echo "usage: $0 [--service | --uninstall]" >&2
  exit 2
fi

python=""
for candidate in python3.14 python3.13 python3.12 python3; do
  if command -v "$candidate" >/dev/null 2>&1 &&
     "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
    python="$(command -v "$candidate")"
    break
  fi
done
if [[ -z "$python" ]]; then
  echo "WebAiAgent needs Python 3.12 or newer; none found." >&2
  exit 1
fi

if [[ ! -x "$here/.venv/bin/python" ]]; then
  echo "creating $here/.venv with $python"
  "$python" -m venv "$here/.venv"
fi
echo "installing WebAiAgent into $here/.venv"
if "$here/.venv/bin/python" -m pip --version >/dev/null 2>&1; then
  "$here/.venv/bin/python" -m pip install --quiet --disable-pip-version-check --editable "$here"
elif command -v uv >/dev/null 2>&1; then  # a .venv made by uv has no pip
  uv pip install --quiet --python "$here/.venv/bin/python" --editable "$here"
else
  "$here/.venv/bin/python" -m ensurepip --upgrade >/dev/null
  "$here/.venv/bin/python" -m pip install --quiet --disable-pip-version-check --editable "$here"
fi

mkdir -p "$bin"
if [[ -e "$link" && ! -L "$link" ]]; then
  echo "$link exists and is not a link; left alone. Start WebAiAgent with $here/.venv/bin/webaiagent" >&2
else
  ln -sfn "$here/.venv/bin/webaiagent" "$link"
  echo "linked $link"
fi

case ":$PATH:" in
  *":$bin:"*) ;;
  *) echo "note: $bin is not on your PATH; add it, or start $link directly" ;;
esac

command -v gh >/dev/null 2>&1 || echo "note: gh (GitHub CLI) is not installed; WebAiAgent needs it, logged in as you"

if [[ -n "$service" ]]; then
  mkdir -p "$units"
  cat > "$unit" <<UNIT
[Unit]
Description=WebAiAgent: works GitHub issues to pull requests through your chat sessions
After=network-online.target

[Service]
ExecStart=$here/.venv/bin/webaiagent ui --no-open --parallel ${WEBAIAGENT_PARALLEL:-5}
Environment=PYTHONUNBUFFERED=1
Environment=PATH=$bin:/usr/local/bin:/usr/bin:/bin
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
UNIT
  systemctl --user daemon-reload
  systemctl --user enable --now webaiagent.service
  systemctl --user restart webaiagent.service
  echo "service running: http://127.0.0.1:8766/  (log: journalctl --user -u webaiagent -f)"
  exit 0
fi

echo
echo "Done. Start it with:  webaiagent --parallel 5"
echo "Check the setup with: webaiagent doctor"
