@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PATH=%PATH%;%USERPROFILE%\.local\bin
where uv >nul 2>nul || (
  echo Не найден uv. Выполните шаг 1 из файла УСТАНОВКА.txt и запустите этот файл снова.
  pause
  exit /b 1
)
uv sync && uv run playwright install chromium
echo.
pause
