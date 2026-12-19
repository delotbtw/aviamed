#!/bin/bash
# Двойной щелчок: показ через сайт
cd "$(dirname "$0")" || exit 1
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin"
uv run show.py --laptop 1 "$@"
echo
read -r -p "Нажмите Enter, чтобы закрыть окно."
