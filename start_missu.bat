@echo off
REM Missu launcher (Windows). Needs: Python 3.10+, llama.cpp "llama-server.exe" in .\bin, GGUF in .\models
cd /d "%~dp0"
if not exist bin\llama-server.exe (echo Put llama-server.exe in bin\ - see docs\SETUP.md & pause & exit /b 1)
if not exist models\qwen2.5-0.5b-instruct-q5_k_m.gguf (echo Put the GGUF in models\ - see docs\SETUP.md & pause & exit /b 1)
start "llama" /min bin\llama-server.exe -m models\qwen2.5-0.5b-instruct-q5_k_m.gguf -c 2048 -t 4 --host 127.0.0.1 --port 8081
timeout /t 4 >nul
start "" http://127.0.0.1:8080
python server\missu_server.py
