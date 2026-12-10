@echo off
REM Missu launcher (Windows). Needs: Python 3.10+, llama.cpp "llama-server.exe" in .\bin, a GGUF in .\models (or use the installed app: it downloads everything).
REM Missu itself starts llama-server (model load) and stops it again when you close this window or press Ctrl+C (model unload).
cd /d "%~dp0"
if not exist bin\llama-server.exe (echo Put llama-server.exe in bin\ - see docs\SETUP.md & pause & exit /b 1)
start "" http://127.0.0.1:8080
python server\missu_server.py
