#!/bin/bash
# Двойной щелчок: показ без интернета, через http://localhost
cd "$(dirname "$0")" || exit 1
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin"
# пароль локального стенда опубликован в README; у сайта пароль другой
export DEMO_PASSWORD="${DEMO_PASSWORD:-Demo12345!}"
uv run show.py --laptop 1 --local "$@"
echo
read -r -p "Нажмите Enter, чтобы закрыть окно."
