# Architecture (Phase 1)
Browser UI (web/index.html) -> missu_server.py (stdlib, 127.0.0.1:8080) -> llama-server (127.0.0.1:8081, Qwen2.5-0.5B GGUF)
Storage: data/missu.db (SQLite WAL + FTS5) on SSD: speakers, messages (ONE timeline), memories (owner/guest/shared), settings, audit.
Flow: select speaker -> (owner PIN token if set; else least-privilege "unknown") -> retrieve permitted memories + recent turns -> prompt -> stream reply -> persist.
Rules: one inference at a time (lock); history capped by chars (ctx 2048); memory written only via explicit "yaad rakho:" / "remember:" ("shared:" prefix for shared); unknown speaker cannot write; guest-private never visible to owner; non-owners only see own turns in context; Origin check; loopback only.
v0.2: + server/voice.py (Piper TTS per sentence, whisper-server STT on demand), /api/mem (live RAM), /api/unload|load, /api/tts, /api/stt, web/voice.js|voice.html, hardware.html live meter. Close flow: app.on_closing -> missuClosing() overlay -> shutdown_models() -> window.destroy().
