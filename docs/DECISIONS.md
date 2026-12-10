# Decisions
- D1 Model: Qwen2.5-0.5B-Instruct, GGUF Q5_K_M candidate (compare Q4_K_M). User said "0.6B"; Qwen2.5 smallest is 0.5B (Qwen3-0.6B is a different model) - confirm.
- D2 Server: stdlib Python, no pip (low-end PC). FastAPI only if needed later.
- D3 Memory: SQLite+FTS5, no embeddings until RAM measured.
- D4 Voice Phase 1: browser STT/TTS placeholder; offline whisper.cpp + Piper in Phase 3.
- D5 J3710 lacks AVX: use no-AVX llama.cpp build.
## Benchmark results (fill in)
| Model | load s | peak RAM | prompt tok/s | gen tok/s |
