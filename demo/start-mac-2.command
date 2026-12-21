#!/bin/bash
# Второй ноутбук: показ через сайт, строка базы берётся из снимка
cd "$(dirname "$0")" || exit 1
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin"
uv run show.py --laptop 2 --db snapshot "$@"
echo
read -r -p "Нажмите Enter, чтобы закрыть окно."
