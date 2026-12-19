@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PATH=%PATH%;%USERPROFILE%\.local\bin
uv run show.py --laptop 2 %*
echo.
pause
