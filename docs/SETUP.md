# Missu — Setup (Windows, Pentium J3710 / 8 GB / SSD)

1. Install Python 3.10+ (no pip packages needed — server is stdlib only).
2. Get `llama-server.exe` (llama.cpp releases) into `bin\`.
   - **Pentium J3710 has no AVX/AVX2.** If llama-server crashes instantly ("illegal instruction"), use a no-AVX build or compile with:
     `cmake -B build -DGGML_AVX=OFF -DGGML_AVX2=OFF -DGGML_FMA=OFF -DGGML_F16C=OFF` then `cmake --build build --config Release`.
3. Get `Qwen2.5-0.5B-Instruct` GGUF **Q5_K_M** from the official Qwen repo/HF; save as `models\qwen2.5-0.5b-instruct-q5_k_m.gguf`.
   Keep the FP16 master separately (outside this folder). Also download Q4_K_M and benchmark both.
4. Double-click `start_missu.bat` (opens http://127.0.0.1:8080).
5. Run `scripts\check_hardware.ps1` and `python scripts\benchmark.py`; record results in `docs\DECISIONS.md`.

Without the model the UI still works: chat is stored, memory works, replies say "model offline".
Voice: browser STT/TTS (Chrome/Edge, STT needs internet). Offline whisper.cpp + local TTS = Phase 3.
Data: `data\missu.db` (SQLite, on SSD). Back it up by copying the file while the server is stopped.
