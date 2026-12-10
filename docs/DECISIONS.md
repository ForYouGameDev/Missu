# Decisions
- D1 Model: Qwen2.5-0.5B-Instruct, GGUF Q5_K_M candidate (compare Q4_K_M). User said "0.6B"; Qwen2.5 smallest is 0.5B (Qwen3-0.6B is a different model) - confirm.
- D2 Server: stdlib Python, no pip (low-end PC). FastAPI only if needed later.
- D3 Memory: SQLite+FTS5, no embeddings until RAM measured.
- D4 Voice Phase 1: browser STT/TTS placeholder; offline whisper.cpp + Piper in Phase 3.
- D5 J3710 lacks AVX: use no-AVX llama.cpp build.
## Benchmark results (fill in)
| Model | load s | peak RAM | prompt tok/s | gen tok/s |
- D6 Unload: stop = terminate -> kill tree -> verify (pid gone, port closed, RAM freed) and show proof; external llama-server (bat) is adopted and stopped too; `closing` flag blocks late restarts.
- D7 Models: Qwen3.5 GGUF from bartowski (thinking disabled via chat_template_kwargs); 9B on 8 GB only as IQ3_XXS experiment.
- D8 Voice: Piper (hi_IN priyamvada, en_US amy) + pitch-lift via WAV sample rate (stdlib) = "anime" preset; whisper.cpp server for STT, unloaded on idle; browser TTS/STT fallback. Roman-Hindi text is read by the English voice; Devanagari replies (setting) use the Hindi voice.
